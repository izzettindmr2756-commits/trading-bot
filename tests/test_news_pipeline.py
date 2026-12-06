"""Faz 4 haber hattı zaman damgası, depo izolasyonu ve sinyal veto birim testleri."""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import pandas as pd

from tradingbot.news.news_signals import apply_news_veto_to_signals, build_daily_news_risk
from tradingbot.news.sentiment import build_model_text, classify_catalyst
from tradingbot.news.store import (
    NewsArticleRecord,
    connect_news_db,
    init_news_schema,
    make_article_id,
    upsert_articles,
)
from tradingbot.news.timing import IST_TZ, assign_signal_date, format_utc, parse_hhmm, parse_to_utc


def test_timing_market_close_and_missing_time() -> None:
    trading_dates = [
        "2024-04-08",
        "2024-04-09",  # Arife (yarım gün: 12:40)
        "2024-04-15",  # Bayram sonrası ilk işlem günü
        "2024-04-16",
    ]
    half_days = {"2024-04-09"}
    reg_close = parse_hhmm("18:10")
    half_close = parse_hhmm("12:40")

    # 1) Normal gün 18:09 -> aynı gün (2024-04-08)
    dt1, has_t1 = parse_to_utc("08.04.2024 18:09:00", assume_tz=IST_TZ)
    assert has_t1 is True
    assert assign_signal_date(dt1, trading_dates, half_days, reg_close, half_close) == "2024-04-08"

    # 2) Normal gün 18:11 -> ertesi işlem günü (2024-04-09)
    dt2, _ = parse_to_utc("08.04.2024 18:11:00", assume_tz=IST_TZ)
    assert assign_signal_date(dt2, trading_dates, half_days, reg_close, half_close) == "2024-04-09"

    # 3) Arife 12:45 -> bayram tatilini atlayıp 2024-04-15'e devreder
    dt3, _ = parse_to_utc("09.04.2024 12:45:00", assume_tz=IST_TZ)
    assert assign_signal_date(dt3, trading_dates, half_days, reg_close, half_close) == "2024-04-15"

    # 4) Saati olmayan tarih -> 23:59 varsayılır -> ertesi işlem günü (2024-04-09)
    dt4, has_t4 = parse_to_utc("08.04.2024", assume_tz=IST_TZ)
    assert has_t4 is False
    assert assign_signal_date(dt4, trading_dates, half_days, reg_close, half_close) == "2024-04-09"


def test_store_idempotency_and_isolation(tmp_path: Path) -> None:
    db_file = tmp_path / "test_news.db"
    conn = connect_news_db(db_file)
    try:
        conn.execute("CREATE TABLE ohlcv_daily (date TEXT, symbol TEXT, close REAL)")
        conn.execute("INSERT INTO ohlcv_daily VALUES ('2024-01-02', 'ASELS', 50.0)")
        init_news_schema(conn)

        aid = make_article_id("kap_api", 123456, "02.01.2024 10:00:00", "Başlık", "Özet")
        rec = NewsArticleRecord(
            article_id=aid,
            source="kap_api",
            external_id="123456",
            published_raw="02.01.2024 10:00:00",
            available_at_utc=format_utc(parse_to_utc("02.01.2024 10:00:00", assume_tz=IST_TZ)[0]),
            has_explicit_time=True,
            signal_date="2024-01-02",
            disclosure_class="ODA",
            subject="Yeni İş İlişkisi",
            title="Başlık",
            summary="Özet",
            url="https://www.kap.org.tr/tr/Bildirim/123456",
            raw_json="{}",
            symbols=("ASELS",),
        )
        ins1, _ = upsert_articles(conn, [rec])
        ins2, _ = upsert_articles(conn, [rec])
        assert ins1 == 1
        assert ins2 == 0
        assert conn.execute("SELECT COUNT(*) FROM ohlcv_daily").fetchone()[0] == 1
    finally:
        conn.close()


def test_catalyst_and_zero_leakage_veto() -> None:
    assert classify_catalyst("ODA", "Yeni İş İlişkisi", None, None) == "CONTRACT_ORDER"
    assert classify_catalyst("FR", "Finansal Rapor", None, None) == "FINANCIAL_REPORT"
    assert "[ODA]" in build_model_text("ODA", "Konu", "Başlık", "Özet")

    dates = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08"]
    # Haber 2024-01-04 tarihli; t=2024-01-03'e kesinlikle sızmamalı!
    news_df = pd.DataFrame(
        [
            {
                "symbol": "ASELS",
                "signal_date": "2024-01-04",
                "disclosure_class": "ODA",
                "catalyst_type": "OPERATIONAL_HALT",
                "label": "negative",
                "score_neg": 0.91,
                "score_pos": 0.09,
                "confidence": 0.91,
            }
        ]
    )
    risk = build_daily_news_risk(news_df, ["ASELS"], dates, lookback_days=2, neg_prob_threshold=0.70)
    veto_by_date = dict(zip(risk["date"], risk["neg_veto"]))

    assert veto_by_date["2024-01-02"] is False
    assert veto_by_date["2024-01-03"] is False  # Gelecek sızıntısı yok
    assert veto_by_date["2024-01-04"] is True   # t = 0
    assert veto_by_date["2024-01-05"] is True   # t + 1 (N=2 içinde)
    assert veto_by_date["2024-01-08"] is True   # t + 2 (N=2 içinde)

    sig_df = pd.DataFrame(
        {
            "date": dates,
            "symbol": ["ASELS"] * 5,
            "action": ["BUY", "BUY", "BUY", "BUY", "BUY"],
        }
    )
    vetoed_df, stats = apply_news_veto_to_signals(sig_df, risk, "date", "symbol", mode="window")
    assert vetoed_df["action"].tolist() == ["BUY", "BUY", "HOLD", "HOLD", "HOLD"]
    assert stats["vetoed_days"] == 3