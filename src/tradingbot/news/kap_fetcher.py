"""Faz 4 KAP JSON API veri çekici ve B Planı kapsama değerlendirme modülü.

Kurallar:
- Doğrulanmış 5 MKK OID ile bölünmesiz aylık pencere sorgusu atar (memberType='IGS').
- test bölmesi kesinlikle kapalıdır (yalnızca 'val' ve 'dev').
- User-Agent rotasyonu veya hız limiti aşma yöntemi kullanmaz; 429'da anında durur.
- HTTP 429 / ağ hatalarını fetch_log tablosuna 'FAILED' (ölçülemedi) olarak yazar;
  B Planı eşik (b) hesabında 'boş' olarak saymaz.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import argparse
import calendar
import json
import random
import re
import time
from datetime import date, datetime, timezone
from typing import Any

import pandas as pd
import requests
import yaml

from tradingbot.config import load_config
from tradingbot.indicators import compute_features
from tradingbot.news.store import (
    NewsArticleRecord,
    connect_news_db,
    fetch_articles_for_period,
    init_news_schema,
    log_fetch_window,
    make_article_id,
    upsert_articles,
)
from tradingbot.news.timing import (
    IST_TZ,
    assign_signal_date,
    format_utc,
    parse_hhmm,
    parse_to_utc,
)
from tradingbot.signals import technical_signals

FIXED_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

SPLIT_RANGES: dict[str, tuple[str, str]] = {
    "dev": ("2020-01-01", "2023-12-31"),
    "val": ("2024-01-01", "2025-06-30"),
    "test": ("2025-07-01", "2026-12-04"),  # Faz 5 on kayit C.1: yalnizca cekim + skorlama
}

_NEWS_TABLES = {"news_article", "news_symbol", "fetch_log", "sentiment_result", "sqlite_sequence"}


def _parse_codes(raw: Any) -> set[str]:
    if raw is None:
        return set()
    if isinstance(raw, list):
        parts = [str(x) for x in raw]
    else:
        parts = re.split(r"[,;|\s]+", str(raw))
    return {p.strip().upper() for p in parts if p.strip() and p.strip().upper() != "NONE"}


def _clean_text(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() == "none":
        return None
    return s


def iter_month_windows(start_iso: str, end_iso: str) -> list[tuple[str, str, str]]:
    """[start_iso, end_iso] aralığını (YYYY-MM, ay_ilk_gun, ay_son_gun) listesine böler."""
    s_date = date.fromisoformat(start_iso)
    e_date = date.fromisoformat(end_iso)
    windows: list[tuple[str, str, str]] = []
    y, m = s_date.year, s_date.month
    while (y, m) <= (e_date.year, e_date.month):
        last_day = calendar.monthrange(y, m)[1]
        w_start = max(s_date, date(y, m, 1))
        w_end = min(e_date, date(y, m, last_day))
        windows.append((f"{y:04d}-{m:02d}", w_start.isoformat(), w_end.isoformat()))
        if m == 12:
            y += 1
            m = 1
        else:
            m += 1
    return windows


def build_kap_payload(from_date: str, to_date: str, oid_list: list[str]) -> dict[str, Any]:
    return {
        "fromDate": from_date,
        "toDate": to_date,
        "memberType": "IGS",
        "mkkMemberOidList": list(oid_list),
        "bdkMemberOidList": [],
        "bdkReview": "",
        "disclosureClass": "",
        "disclosureIndexList": [],
        "fromSrc": False,
        "inactiveMkkMemberOidList": [],
        "index": "",
        "isLate": "",
        "mainSector": "",
        "marketOid": "",
        "period": "",
        "ruleType": "",
        "sector": "",
        "srcCategory": "",
        "subSector": "",
        "subjectList": [],
        "term": "",
        "year": "",
    }


def _resolve_db_path(app_cfg: Any, baseline_path: Path) -> Path:
    for container_attr in ("paths", "database", "storage", "data"):
        sub = getattr(app_cfg, container_attr, None)
        if sub is not None:
            for field in ("db_path", "sqlite_path", "path", "database_path"):
                val = getattr(sub, field, None)
                if val:
                    p = Path(str(val))
                    return p if p.is_absolute() else (REPO_ROOT / p)
    for field in ("db_path", "sqlite_path"):
        val = getattr(app_cfg, field, None)
        if val:
            p = Path(str(val))
            return p if p.is_absolute() else (REPO_ROOT / p)

    with baseline_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    def _find_db(obj: Any) -> str | None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in ("db_path", "sqlite_path", "database_path") and isinstance(v, str):
                    return v
                res = _find_db(v)
                if res:
                    return res
        return None

    found = _find_db(raw)
    if found:
        p = Path(found)
        return p if p.is_absolute() else (REPO_ROOT / p)
    return REPO_ROOT / "data" / "tradingbot.db"


def _find_ohlcv_table(conn: Any) -> tuple[str, str]:
    """Veritabanındaki OHLCV tablo adını ve tarih sütununu döndürür."""
    tables = [
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    ]
    for tbl in tables:
        if tbl in _NEWS_TABLES:
            continue
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
        col_lower = {c.lower(): c for c in cols}
        date_col = next((col_lower[k] for k in ("date", "trade_date", "ts", "timestamp") if k in col_lower), None)
        if date_col and ("close" in col_lower or "adj_close" in col_lower):
            return tbl, date_col
    raise RuntimeError(f"Veritabanında OHLCV tablosu bulunamadı (tablolar: {tables}).")


def load_trading_dates_from_db(conn: Any) -> list[str]:
    """Mevcut OHLCV tablosundan sıralı BIST işlem günlerini okur."""
    tbl, date_col = _find_ohlcv_table(conn)
    rows = conn.execute(
        f"SELECT DISTINCT substr(CAST({date_col} AS TEXT), 1, 10) AS d "
        f"FROM {tbl} WHERE {date_col} IS NOT NULL ORDER BY d ASC"
    ).fetchall()
    dates = [r[0] for r in rows if r[0] and len(r[0]) == 10]
    if len(dates) < 100:
        raise RuntimeError(f"OHLCV tablosunda yetersiz işlem günü: {len(dates)}")
    return dates


def load_verified_oids(oids_path: Path) -> list[str]:
    if not oids_path.exists():
        raise FileNotFoundError(f"Doğrulanmış OID dosyası bulunamadı: {oids_path}")
    with oids_path.open("r", encoding="utf-8") as fh:
        doc = json.load(fh)
    oids = doc.get("mkkMemberOidList")
    if not isinstance(oids, list) or not oids:
        raise ValueError(f"Geçersiz mkkMemberOidList içeriği: {oids_path}")
    return [str(x).strip() for x in oids if str(x).strip()]


def get_completed_windows(conn: Any, split_name: str, source: str) -> set[tuple[str, str]]:
    rows = conn.execute(
        """
        SELECT DISTINCT window_start, window_end
          FROM fetch_log
         WHERE split_name = ? AND source = ? AND status = 'OK'
        """,
        (split_name, source),
    ).fetchall()
    return {(r[0], r[1]) for r in rows}


def _run_features_and_signals_on_df(df: pd.DataFrame, app_cfg: Any) -> pd.DataFrame:
    ind_params = getattr(app_cfg, "indicators", None)
    sig_params = getattr(app_cfg, "signals", None)

    try:
        feat_df = compute_features(df, ind_params) if ind_params is not None else compute_features(df)
    except TypeError:
        feat_df = compute_features(df)

    try:
        sig_df = technical_signals(feat_df, sig_params) if sig_params is not None else technical_signals(feat_df)
    except TypeError:
        sig_df = technical_signals(feat_df)
    return sig_df


def _compute_val_signals_df(conn: Any, app_cfg: Any) -> tuple[pd.DataFrame | None, str]:
    """Hisse bazında gruplayarak compute_features -> technical_signals hattını çalıştırır."""
    raw_db_conn = getattr(conn, "_conn", conn)
    ohlcv_tbl, date_col = _find_ohlcv_table(conn)
    prices_df = pd.read_sql_query(
        f"SELECT * FROM {ohlcv_tbl} ORDER BY {date_col} ASC",
        raw_db_conn,
    )
    cols_lower = {c.lower(): c for c in prices_df.columns}
    sym_col = next((cols_lower[k] for k in ("symbol", "ticker") if k in cols_lower), None)

    errors: list[str] = []

    # 1) Hisse bazında gruplanmış çalıştırma (en güvenli yol)
    if sym_col is not None:
        parts: list[pd.DataFrame] = []
        for sym, grp in prices_df.groupby(sym_col, sort=True):
            grp_sorted = grp.sort_values(date_col).reset_index(drop=True)
            sig_part: pd.DataFrame | None = None
            for parse_dt in (False, True):
                cand = grp_sorted.copy()
                if parse_dt:
                    cand[date_col] = pd.to_datetime(cand[date_col])
                try:
                    sig_part = _run_features_and_signals_on_df(cand, app_cfg)
                    break
                except Exception as exc:
                    errors.append(f"per_symbol(dt={parse_dt}): {type(exc).__name__}: {exc}")

            if sig_part is None:
                parts = []
                break

            out_part = sig_part.copy()
            if date_col not in out_part.columns and len(out_part) == len(grp_sorted):
                out_part[date_col] = grp_sorted[date_col].values
            if sym_col not in out_part.columns:
                out_part[sym_col] = sym
            parts.append(out_part)

        if parts:
            combined = pd.concat(parts, ignore_index=True)
            return combined, "compute_features -> technical_signals (per-symbol)"

    # 2) Tüm DataFrame üzerinde doğrudan çalıştırma
    for parse_dt in (False, True):
        cand = prices_df.copy()
        if parse_dt:
            cand[date_col] = pd.to_datetime(cand[date_col])
        try:
            sig_all = _run_features_and_signals_on_df(cand, app_cfg)
            if isinstance(sig_all, pd.DataFrame) and len(sig_all) > 0:
                if date_col not in sig_all.columns and len(sig_all) == len(cand):
                    sig_all = sig_all.copy()
                    sig_all[date_col] = cand[date_col].values
                if sym_col and sym_col not in sig_all.columns and len(sig_all) == len(cand):
                    sig_all = sig_all.copy()
                    sig_all[sym_col] = cand[sym_col].values
                return sig_all, "compute_features -> technical_signals (panel)"
        except Exception as exc:
            errors.append(f"panel(dt={parse_dt}): {type(exc).__name__}: {exc}")

    err_summary = " | ".join(dict.fromkeys(errors))[:300]
    return None, f"Sinyal üretilemedi ({err_summary})"


def _extract_buy_maps(
    sig_df: pd.DataFrame,
    val_start: str,
    val_end: str,
) -> tuple[dict[str, set[str]], dict[str, set[str]], str]:
    """Sinyal DataFrame'inden hem AL giriş (0->1) hem aktif AL (signal==1) günlerini çıkarır."""
    df = sig_df.copy()
    if isinstance(df.index, pd.DatetimeIndex) and not any(
        c.lower() in ("date", "signal_date", "trade_date", "ts") for c in df.columns
    ):
        df = df.reset_index()

    cols_lower = {c.lower(): c for c in df.columns}
    d_col = next((cols_lower[k] for k in ("date", "signal_date", "trade_date", "ts") if k in cols_lower), None)
    s_col = next((cols_lower[k] for k in ("symbol", "ticker") if k in cols_lower), None)
    sig_col = next(
        (cols_lower[k] for k in ("signal", "entry_signal", "action", "side", "position", "buy") if k in cols_lower),
        None,
    )
    if not (d_col and s_col and sig_col):
        raise RuntimeError(f"Beklenmeyen sinyal sütunları: {list(df.columns)}")

    df["_d"] = df[d_col].astype(str).str.slice(0, 10)
    df["_s"] = df[s_col].astype(str).str.upper().str.strip()
    df = df.sort_values(["_s", "_d"]).reset_index(drop=True)

    raw_sig = df[sig_col]
    if pd.api.types.is_numeric_dtype(raw_sig) or pd.api.types.is_bool_dtype(raw_sig):
        is_long = raw_sig.fillna(0).astype(float) > 0
    else:
        is_long = raw_sig.astype(str).str.upper().str.strip().isin({"BUY", "AL", "1", "LONG", "TRUE"})

    df["_long"] = is_long
    prev_long = df.groupby("_s")["_long"].shift(1, fill_value=False)
    df["_entry"] = df["_long"] & (~prev_long)

    sub = df[(df["_d"] >= val_start) & (df["_d"] <= val_end)]
    entry_map: dict[str, set[str]] = {}
    active_map: dict[str, set[str]] = {}
    for _, r in sub.iterrows():
        if r["_entry"]:
            entry_map.setdefault(r["_d"], set()).add(r["_s"])
        if r["_long"]:
            active_map.setdefault(r["_d"], set()).add(r["_s"])

    return entry_map, active_map, f"sütun={sig_col}"


def evaluate_val_b_plan(
    conn: Any,
    app_cfg: Any,
    news_cfg: dict[str, Any],
    trading_dates: list[str],
) -> None:
    """Ön kayıtlı B Planı eşiklerini (a) ve (b) hesaplar ve raporlar."""
    val_start, val_end = SPLIT_RANGES["val"]
    symbols = list(app_cfg.universe.symbols)
    windows = iter_month_windows(val_start, val_end)

    ok_windows = get_completed_windows(conn, "val", "kap_api")
    failed_rows = conn.execute(
        """
        SELECT DISTINCT window_start, window_end, error
          FROM fetch_log
         WHERE split_name = 'val' AND source = 'kap_api' AND status = 'FAILED'
        """
    ).fetchall()

    articles = fetch_articles_for_period(
        conn,
        source="kap_api",
        start_signal_date=val_start,
        end_signal_date=val_end,
        symbols=symbols,
    )

    counts: dict[tuple[str, str], int] = {}
    news_dates_by_sym: dict[str, set[str]] = {s: set() for s in symbols}
    for row in articles:
        m_key = row["signal_date"][:7]
        sym = row["symbol"]
        counts[(m_key, sym)] = counts.get((m_key, sym), 0) + 1
        news_dates_by_sym.setdefault(sym, set()).add(row["signal_date"])

    print("\n" + "=" * 74)
    print("VAL DÖNEMİ KAP API KAPSAMA VE B PLANI EŞİK RAPORU (2024-01 .. 2025-06)")
    print("=" * 74)
    print(f"Ölçülen (OK) pencere   : {len(ok_windows)} / {len(windows)} ay")
    print(f"Ölçülemeyen (FAILED)   : {len(failed_rows)} ay (B Planı eşik (b) hesabına DAHİL EDİLMEZ)")
    print(f"Toplam hisse-haber eşl.: {len(articles)}")

    header = f"{'Ay':<8} | {'Durum':<10} | " + " | ".join(f"{s:>5}" for s in symbols) + " | Toplam"
    print("\n" + header)
    print("-" * len(header))

    measured_cells = 0
    empty_cells = 0
    for m_key, w_s, w_e in windows:
        is_ok = (w_s, w_e) in ok_windows
        status_lbl = "OK" if is_ok else "OLCULEMEDI"
        row_vals: list[str] = []
        row_sum = 0
        for s in symbols:
            if is_ok:
                c = counts.get((m_key, s), 0)
                measured_cells += 1
                if c == 0:
                    empty_cells += 1
                row_vals.append(f"{c:>5}")
                row_sum += c
            else:
                row_vals.append(f"{'-':>5}")
        tot_str = f"{row_sum:>6}" if is_ok else f"{'-':>6}"
        print(f"{m_key:<8} | {status_lbl:<10} | " + " | ".join(row_vals) + f" | {tot_str}")

    empty_ratio = (empty_cells / measured_cells) if measured_cells > 0 else 1.0
    cond_b_triggered = empty_ratio > 0.40

    print("\n--- B PLANI EŞİK DEĞERLENDİRMESİ ---")
    print(
        f"Eşik (b) Boş Sembol×Ay Oranı : {empty_cells}/{measured_cells} "
        f"(%{empty_ratio * 100:.1f}) — Eşik: > %40.0 -> "
        f"{'TETİKLENDİ (B PLANI)' if cond_b_triggered else 'GEÇTİ'}"
    )

    lookback_n = int(
        news_cfg.get("signal_window", {}).get("lookback_trading_days")
        or news_cfg.get("lookback_trading_days")
        or 3
    )
    sig_df, pipe_info = _compute_val_signals_df(conn, app_cfg)
    if sig_df is None:
        print(f"Eşik (a) Haberli AL Günü     : HESAPLANAMADI -> {pipe_info}")
        return

    entry_map, active_map, col_info = _extract_buy_maps(sig_df, val_start, val_end)
    idx_map = {d: i for i, d in enumerate(trading_dates)}

    def _count_days_with_news(b_map: dict[str, set[str]]) -> int:
        hit_days = 0
        for b_day, b_syms in b_map.items():
            pos = idx_map.get(b_day)
            if pos is None:
                continue
            lo = max(0, pos - lookback_n)
            window_days = set(trading_dates[lo : pos + 1])
            if any(news_dates_by_sym.get(s, set()) & window_days for s in b_syms):
                hit_days += 1
        return hit_days

    entry_hits = _count_days_with_news(entry_map)
    active_hits = _count_days_with_news(active_map)
    cond_a_triggered = entry_hits < 15

    print(
        f"Eşik (a) AL Giriş Günü (0->1): {entry_hits} / {len(entry_map)} gün "
        f"(N={lookback_n} işlem günü, {pipe_info}, {col_info}) — Eşik: < 15 -> "
        f"{'TETİKLENDİ (B PLANI)' if cond_a_triggered else 'GEÇTİ'}"
    )
    print(
        f"Eşik (a) Aktif AL Günü (=1)  : {active_hits} / {len(active_map)} gün "
        f"(N={lookback_n} işlem günü) — Eşik: < 15 -> "
        f"{'TETİKLENDİ (B PLANI)' if active_hits < 15 else 'GEÇTİ'}"
    )


def run_fetch(
    split_name: str,
    baseline_config: Path,
    news_config: Path,
    oids_path: Path,
    allow_test_fetch: bool = False,
) -> None:
    if split_name == "test" and not allow_test_fetch:
        raise ValueError("test bolmesi haber cekimi yalnizca --allow-test-fetch ile yapilir (Faz 5 on kayit C.1)")
    if split_name not in SPLIT_RANGES:
        raise ValueError(f"Kural 10: Yalnızca {list(SPLIT_RANGES)} izinli; '{split_name}' kapalıdır.")

    app_cfg = load_config(str(baseline_config))
    with news_config.open("r", encoding="utf-8") as fh:
        news_cfg = yaml.safe_load(fh)

    cfg_kap = news_cfg["sources"]["kap_api"]
    timing_cfg = news_cfg.get("timing", {})
    half_days = set(timing_cfg.get("half_days", []))
    reg_close = parse_hhmm(timing_cfg.get("regular_close", "18:10"))
    half_close = parse_hhmm(timing_cfg.get("half_day_close", "12:40"))

    symbols = list(app_cfg.universe.symbols)
    target_set = set(symbols)
    oid_list = load_verified_oids(oids_path)
    db_path = _resolve_db_path(app_cfg, baseline_config)

    conn = connect_news_db(db_path)
    try:
        init_news_schema(conn)
        trading_dates = load_trading_dates_from_db(conn)
        completed = get_completed_windows(conn, split_name, "kap_api")

        start_iso, end_iso = SPLIT_RANGES[split_name]
        windows = iter_month_windows(start_iso, end_iso)
        run_id = f"kap_{split_name}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"

        print(f"Veritabanı : {db_path}")
        print(f"Bölme      : {split_name} ({start_iso} .. {end_iso}, toplam {len(windows)} ay)")
        print(f"Daha önce OK: {len(completed)} ay (atlanacak)")

        headers = {
            "User-Agent": FIXED_USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "tr-TR,tr;q=0.9",
            "Referer": cfg_kap["search_page"],
        }

        did_request = False
        for m_key, w_start, w_end in windows:
            if (w_start, w_end) in completed:
                continue

            if did_request:
                time.sleep(random.uniform(2.5, 4.5))
            did_request = True

            payload = build_kap_payload(w_start, w_end, oid_list)
            try:
                resp = requests.post(
                    cfg_kap["disclosures_url"],
                    json=payload,
                    headers=headers,
                    timeout=int(cfg_kap.get("timeout_sec", 25)),
                )
            except requests.RequestException as exc:
                err_msg = f"RequestException: {exc}"
                log_fetch_window(
                    conn,
                    run_id=run_id,
                    split_name=split_name,
                    source="kap_api",
                    symbol_scope="5_OIDS",
                    window_start=w_start,
                    window_end=w_end,
                    status="FAILED",
                    error=err_msg,
                )
                print(f"  [{m_key}] DURDURULDU (Ağ hatası): {err_msg}")
                break

            if resp.status_code == 429:
                err_msg = "HTTP 429: Request Limit Exceeded"
                log_fetch_window(
                    conn,
                    run_id=run_id,
                    split_name=split_name,
                    source="kap_api",
                    symbol_scope="5_OIDS",
                    window_start=w_start,
                    window_end=w_end,
                    status="FAILED",
                    error=err_msg,
                )
                print(f"  [{m_key}] DURDURULDU (HTTP 429): 15-20 dk bekleyip aynı komutu tekrar çalıştırın.")
                break

            if resp.status_code != 200:
                err_msg = f"HTTP {resp.status_code}"
                log_fetch_window(
                    conn,
                    run_id=run_id,
                    split_name=split_name,
                    source="kap_api",
                    symbol_scope="5_OIDS",
                    window_start=w_start,
                    window_end=w_end,
                    status="FAILED",
                    error=err_msg,
                )
                print(f"  [{m_key}] DURDURULDU ({err_msg})")
                break

            raw_data = resp.json()
            items = raw_data.get("data", raw_data.get("disclosures", [])) if isinstance(raw_data, dict) else raw_data
            if not isinstance(items, list):
                items = []

            records: list[NewsArticleRecord] = []
            for row in items:
                if not isinstance(row, dict):
                    continue
                codes = _parse_codes(row.get("stockCodes")) | _parse_codes(row.get("relatedStocks"))
                matched_syms = tuple(sorted(target_set & codes))
                if not matched_syms:
                    continue

                pub_raw = str(row.get("publishDate") or "").strip()
                if not pub_raw:
                    continue

                avail_utc, has_time = parse_to_utc(pub_raw, assume_tz=IST_TZ)
                sig_date = assign_signal_date(
                    avail_utc,
                    trading_dates=trading_dates,
                    half_days=half_days,
                    regular_close=reg_close,
                    half_day_close=half_close,
                )
                disc_idx = row.get("disclosureIndex")
                title = _clean_text(row.get("kapTitle"))
                summary = _clean_text(row.get("summary"))
                subject = _clean_text(row.get("subject"))
                disc_class = _clean_text(row.get("disclosureClass"))
                url = f"https://www.kap.org.tr/tr/Bildirim/{disc_idx}" if disc_idx else None

                records.append(
                    NewsArticleRecord(
                        article_id=make_article_id("kap_api", disc_idx, pub_raw, title, summary),
                        source="kap_api",
                        external_id=str(disc_idx) if disc_idx is not None else None,
                        published_raw=pub_raw,
                        available_at_utc=format_utc(avail_utc),
                        has_explicit_time=has_time,
                        signal_date=sig_date,
                        disclosure_class=disc_class,
                        subject=subject,
                        title=title,
                        summary=summary,
                        url=url,
                        raw_json=json.dumps(row, ensure_ascii=False),
                        symbols=matched_syms,
                    )
                )

            inserted, _ = upsert_articles(conn, records)
            log_fetch_window(
                conn,
                run_id=run_id,
                split_name=split_name,
                source="kap_api",
                symbol_scope="5_OIDS",
                window_start=w_start,
                window_end=w_end,
                status="OK",
                raw_count=len(items),
                matched_count=len(records),
                inserted_count=inserted,
            )
            print(f"  [{m_key}] OK | ham={len(items):>3} | eşleşen={len(records):>3} | yeni={inserted:>3}")

        if split_name == "val":
            evaluate_val_b_plan(conn, app_cfg, news_cfg, trading_dates)
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="KAP JSON API bölünmesiz aylık çekici")
    parser.add_argument("--split", required=True, choices=["val", "dev", "test"], help="Çekilecek veri bölmesi (val veya dev)")
    parser.add_argument("--baseline-config", default=str(REPO_ROOT / "configs" / "baseline.yaml"))
    parser.add_argument("--news-config", default=str(REPO_ROOT / "configs" / "news.yaml"))
    parser.add_argument("--oids-path", default=str(REPO_ROOT / "results" / "coverage" / "kap_verified_oids.json"))
    parser.add_argument("--allow-test-fetch", action="store_true",
                        help="test bolmesi icin YALNIZCA haber cekimi (backtest/metrik yok)")
    args = parser.parse_args()

    run_fetch(
        split_name=args.split,
        baseline_config=Path(args.baseline_config),
        news_config=Path(args.news_config),
        oids_path=Path(args.oids_path),
        allow_test_fetch=args.allow_test_fetch,
    )


if __name__ == "__main__":
    main()