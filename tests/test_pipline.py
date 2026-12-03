# tests/test_pipeline.py
"""Gösterge -> sinyal hattı, veritabanı olmadan (sentetik veri).

Değişmez kural 2 (kesme testi) burada uçtan uca sınanır: veriyi T gününde
keserek baştan çalıştırınca T ve öncesi için her sinyal aynı kalmalıdır.
"""

import numpy as np
import pandas as pd

from tradingbot.indicators import IndicatorParams, compute_features
from tradingbot.signals import technical_signals

WARMUP = IndicatorParams().warmup_bars  # 150


def make_ohlcv(n: int, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0004, 0.014, n)))
    open_ = close * (1.0 + rng.normal(0.0, 0.002, n))
    return pd.DataFrame(
        {
            "symbol": "TEST",
            "trade_date": pd.bdate_range("2020-01-01", periods=n),
            "open": open_,
            "high": np.maximum(open_, close) * (1.0 + rng.uniform(0.001, 0.01, n)),
            "low": np.minimum(open_, close) * (1.0 - rng.uniform(0.001, 0.01, n)),
            "close": close,
            "adj_close": close,
            "volume": rng.lognormal(12.0, 0.4, n),
            "source": "test",
        }
    )


def run(df: pd.DataFrame) -> pd.DataFrame:
    return technical_signals(compute_features(df))


def test_table_invariants():
    out = run(make_ohlcv(500))
    invalid = out["score"].isna()

    assert out["action"].isin(["AL", "SAT", "BEKLE"]).all()
    assert invalid.sum() == WARMUP - 1  # yalnızca ısınma satırları
    assert (out.loc[invalid, "action"] == "BEKLE").all()  # geçersizde sinyal yok
    assert out.loc[~invalid, "score"].between(-1.0, 1.0).all()
    assert out["reasons"].str.len().gt(0).all()  # her satırın gerekçesi var
    # gerçek veride üç eylem de üretilebiliyor mu (sıfır sinyalli sistem bozuktur)
    assert {"AL", "SAT", "BEKLE"} <= set(run(make_ohlcv(1500, seed=5))["action"])


def test_pipeline_cut_test_signals_unchanged_when_data_is_truncated():
    df = make_ohlcv(420, seed=2)
    # düzeltilmemiş bedelsiz (7:1) ve boşluk ekle: kesme testi zor durumda da geçmeli
    post = df.index >= 250
    for col in ["open", "high", "low", "close", "adj_close"]:
        df.loc[post, col] = df.loc[post, col] / 7.0
    df = df.drop(index=range(330, 360)).reset_index(drop=True)

    full = run(df)
    for t in (160, 200, 249, 250, 300, 329, 330, 380, len(df) - 1):
        cut = run(df.iloc[: t + 1])
        pd.testing.assert_frame_equal(full.iloc[: t + 1].reset_index(drop=True), cut)


def test_unadjusted_bonus_issue_blocks_signals_with_visible_reason():
    df = make_ohlcv(420, seed=4)
    post = df.index >= 200
    for col in ["open", "high", "low", "close", "adj_close"]:
        df.loc[post, col] = df.loc[post, col] / 7.0  # 600% bedelsiz, düzeltilmemiş

    out = run(df)
    window = out.iloc[200 : 200 + WARMUP - 1]

    assert (window["action"] == "BEKLE").all()  # sahte -%86 düşüşten SAT çıkmaz
    assert window["score"].isna().all()
    assert window["reasons"].str.contains("veri_kirilmasi").all()  # neden görünür
    assert out["score"].iloc[200 + WARMUP - 1 :].notna().all()  # sonra normale döner


def test_future_dividend_revision_does_not_change_past_scores():
    """yfinance yeni temettüyle geçmiş adj_close'u yeniden hesaplar (resmî kaynak değil).

    Göstergeler ve skor ölçekten bağımsızdır; geçmiş satırların sinyali değişmemeli.
    """
    base = make_ohlcv(400, seed=6)  # temettü henüz bilinmiyor: adj_close == close
    revised = base.copy()
    pre = revised.index < 300
    revised.loc[pre, "adj_close"] = base.loc[pre, "adj_close"] * 0.90  # %10 temettü eklendi

    a = run(base).iloc[:300]
    b = run(revised).iloc[:300]
    cols = ["score", "action", "regime", "entry_blocked", "reasons"]
    pd.testing.assert_frame_equal(a[cols], b[cols])


def test_cancelled_session_candle_never_produces_a_signal():
    """İptal edilen seansın hayalet mumunda sinyal yok, neden görünür; komşu günler etkilenmez."""
    df = make_ohlcv(400, seed=9)
    for col in ["open", "high", "low", "close", "adj_close"]:
        df.loc[300, col] = df.loc[299, "close"] * 0.90
    df.loc[300, "volume"] = 4.0

    feats = compute_features(df)
    out = technical_signals(feats)

    assert out.loc[300, "action"] == "BEKLE"
    assert out.loc[300, "reasons"] == "warmup_veya_eksik_veri|sahte_mum"
    assert feats.index[~feats["tradable"]].tolist() == [300]
    assert out.loc[299, "score"] == out.loc[299, "score"]  # NaN değil: komşu gün geçerli
    assert out.loc[301, "score"] == out.loc[301, "score"]