"""Faz 4 haber-duygu sinyal birleştirme (negatif veto), dev ablasyon ve val doğrulama modülü.

Kurallar:
- Mevcut Faz 1-3 dosyalarına dokunmaz (sıfır regresyon).
- Yalnızca signal_date <= t olan [t - N, t] işlem günü penceresini kullanır (sıfır gelecek sızıntısı).
- 'dev' bölmesinde ablasyon çalıştırır; 'val' bölmesinde yalnızca dondurulmuş kazanan kuralı
  (veto_all_window) tek seferlik doğrular; 'test' bölmesi kesinlikle kilitlidir.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import argparse
import dataclasses
import json
from typing import Any

import pandas as pd
import yaml

from tradingbot.backtest.runner import run_backtest_experiment
from tradingbot.config import load_config
from tradingbot.indicators import compute_features
from tradingbot.news.store import connect_news_db, init_news_schema
from tradingbot.signals import technical_signals

_NEWS_TABLES = {"news_article", "news_symbol", "fetch_log", "sentiment_result", "sqlite_sequence"}
FROZEN_WINNER_VARIANT = "veto_all_window"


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
    raise RuntimeError(f"OHLCV tablosu bulunamadı (tablolar: {tables}).")


def load_scored_news_df(conn: Any, symbols: list[str]) -> pd.DataFrame:
    """Skorlanmış haberleri (symbol, signal_date) bazında okur."""
    placeholders = ",".join("?" for _ in symbols)
    query = f"""
        SELECT ns.symbol,
               na.signal_date,
               na.disclosure_class,
               sr.catalyst_type,
               sr.label,
               sr.score_neg,
               sr.score_pos,
               sr.confidence
          FROM news_symbol ns
          JOIN news_article na ON na.article_id = ns.article_id
          JOIN sentiment_result sr ON sr.article_id = na.article_id
         WHERE ns.symbol IN ({placeholders})
         ORDER BY na.signal_date ASC, ns.symbol ASC
    """
    raw_conn = getattr(conn, "_conn", conn)
    df = pd.read_sql_query(query, raw_conn, params=list(symbols))
    if not df.empty:
        df["symbol"] = df["symbol"].astype(str).str.upper().str.strip()
        df["signal_date"] = df["signal_date"].astype(str).str.slice(0, 10)
        df["disclosure_class"] = df["disclosure_class"].fillna("").astype(str).str.upper().str.strip()
        df["catalyst_type"] = df["catalyst_type"].fillna("GENERAL_OTHER").astype(str).str.upper().str.strip()
    return df


def build_daily_news_risk(
    news_df: pd.DataFrame,
    symbols: list[str],
    trading_dates: list[str],
    lookback_days: int = 3,
    neg_prob_threshold: float = 0.70,
    exclude_disclosure_classes: set[str] | None = None,
) -> pd.DataFrame:
    """Her (date, symbol) çifti için [t - lookback_days, t] penceresinde sızıntısız negatif haber riski üretir."""
    excl = {c.upper() for c in (exclude_disclosure_classes or set())}
    filtered = news_df.copy()
    if not filtered.empty and excl:
        filtered = filtered[~filtered["disclosure_class"].isin(excl)]

    daily_agg: dict[tuple[str, str], dict[str, Any]] = {}
    if not filtered.empty:
        for (sym, s_date), grp in filtered.groupby(["symbol", "signal_date"]):
            neg_grp = grp[(grp["label"] == "negative") & (grp["score_neg"] >= neg_prob_threshold)]
            daily_agg[(sym, s_date)] = {
                "news_cnt": int(len(grp)),
                "strong_neg_cnt": int(len(neg_grp)),
                "max_neg_prob": float(grp["score_neg"].max()),
                "mean_neg_prob": float(grp["score_neg"].mean()),
            }

    rows: list[dict[str, Any]] = []
    for sym in symbols:
        for idx, d_str in enumerate(trading_dates):
            lo = max(0, idx - lookback_days)
            win_dates = trading_dates[lo : idx + 1]
            win_news_cnt = 0
            win_strong_neg_cnt = 0
            win_max_neg = 0.0
            for wd in win_dates:
                rec = daily_agg.get((sym, wd))
                if rec is not None:
                    win_news_cnt += rec["news_cnt"]
                    win_strong_neg_cnt += rec["strong_neg_cnt"]
                    if rec["max_neg_prob"] > win_max_neg:
                        win_max_neg = rec["max_neg_prob"]

            rows.append(
                {
                    "date": d_str,
                    "symbol": sym,
                    "win_news_cnt": win_news_cnt,
                    "win_strong_neg_cnt": win_strong_neg_cnt,
                    "win_max_neg_prob": round(win_max_neg, 6),
                    "neg_veto": bool(win_strong_neg_cnt > 0),
                }
            )

    return pd.DataFrame(rows)


def compute_panel_features_and_signals(
    prices_df: pd.DataFrame,
    date_col: str,
    sym_col: str,
    app_cfg: Any,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Hisse bazında Faz 3 compute_features ve technical_signals çıktısını bozmadan üretir."""
    ind_params = getattr(app_cfg, "indicators", None)
    sig_params = getattr(app_cfg, "signals", None)

    feat_parts: list[pd.DataFrame] = []
    sig_parts: list[pd.DataFrame] = []

    for sym, grp in prices_df.groupby(sym_col, sort=True):
        g = grp.sort_values(date_col).reset_index(drop=True)
        try:
            f_df = compute_features(g, ind_params) if ind_params is not None else compute_features(g)
        except TypeError:
            f_df = compute_features(g)

        try:
            s_df = technical_signals(f_df, sig_params) if sig_params is not None else technical_signals(f_df)
        except TypeError:
            s_df = technical_signals(f_df)

        f_out = f_df.copy()
        s_out = s_df.copy()
        if date_col not in f_out.columns and len(f_out) == len(g):
            f_out[date_col] = g[date_col].values
        if sym_col not in f_out.columns:
            f_out[sym_col] = sym
        if date_col not in s_out.columns and len(s_out) == len(g):
            s_out[date_col] = g[date_col].values
        if sym_col not in s_out.columns:
            s_out[sym_col] = sym

        feat_parts.append(f_out)
        sig_parts.append(s_out)

    features_panel = pd.concat(feat_parts, ignore_index=True)
    signals_panel = pd.concat(sig_parts, ignore_index=True)
    return features_panel, signals_panel


def is_veto_enabled(news_cfg: dict[str, Any] | None = None) -> bool:
    """Yap?land?rmadaki veto etkin bayra??n? okur (varsay?lan: False)."""
    if not news_cfg:
        return False
    veto_sec = news_cfg.get("veto")
    if isinstance(veto_sec, dict) and "enabled" in veto_sec:
        return bool(veto_sec["enabled"])
    return False


def apply_news_veto_to_signals(
    signals_df: pd.DataFrame,
    risk_df: pd.DataFrame,
    date_col: str,
    sym_col: str,
    mode: str = "window",
    enabled: bool = True,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Teknik sinyallere negatif haber vetosu uygular (orijinal şemayı ve tipleri korur)."""
    out = signals_df.copy()
    if not enabled:
        return out, {"vetoed_entries": 0, "vetoed_days": 0}
    cols_lower = {c.lower(): c for c in out.columns}
    sig_col = next(
        (cols_lower[k] for k in ("action", "signal", "entry_signal", "side", "position", "buy") if k in cols_lower),
        None,
    )
    if sig_col is None:
        raise RuntimeError(f"Sinyal sütunu bulunamadı: {list(out.columns)}")

    out["_d"] = out[date_col].astype(str).str.slice(0, 10)
    out["_s"] = out[sym_col].astype(str).str.upper().str.strip()

    risk_lookup = {
        (r["symbol"], r["date"]): bool(r["neg_veto"])
        for _, r in risk_df.iterrows()
    }

    raw_vals = out[sig_col].tolist()
    is_numeric = pd.api.types.is_numeric_dtype(out[sig_col]) or pd.api.types.is_bool_dtype(out[sig_col])

    def _is_buy_val(v: Any) -> bool:
        if pd.isna(v):
            return False
        if is_numeric:
            return float(v) > 0
        return str(v).upper().strip() in {"BUY", "AL", "1", "LONG", "TRUE"}

    hold_val: Any = 0 if is_numeric else "HOLD"
    if not is_numeric:
        existing_strs = {str(v).upper().strip() for v in raw_vals if not pd.isna(v)}
        if "FLAT" in existing_strs and "HOLD" not in existing_strs:
            hold_val = "FLAT"
        elif "NONE" in existing_strs and "HOLD" not in existing_strs:
            hold_val = "NONE"

    new_vals = list(raw_vals)
    vetoed_days = 0
    vetoed_entries = 0

    for _sym, grp in out.groupby("_s", sort=False):
        idxs = grp.index.tolist()
        prev_raw_buy = False
        cycle_suppressed = False

        for idx in idxs:
            d_str = out.at[idx, "_d"]
            sym_str = out.at[idx, "_s"]
            cur_raw_buy = _is_buy_val(raw_vals[idx])
            is_new_entry = cur_raw_buy and (not prev_raw_buy)
            has_neg_veto = risk_lookup.get((sym_str, d_str), False)

            if not cur_raw_buy:
                cycle_suppressed = False
            elif mode == "cycle":
                if is_new_entry and has_neg_veto:
                    cycle_suppressed = True
                    vetoed_entries += 1
                if cycle_suppressed:
                    new_vals[idx] = hold_val
                    vetoed_days += 1
            else:
                if has_neg_veto:
                    if is_new_entry:
                        vetoed_entries += 1
                    new_vals[idx] = hold_val
                    vetoed_days += 1

            prev_raw_buy = cur_raw_buy

    out[sig_col] = new_vals
    out = out.drop(columns=["_d", "_s"])
    stats = {"vetoed_entries": vetoed_entries, "vetoed_days": vetoed_days}
    return out, stats


def _flatten_scalar_dict(d: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        key = f"{prefix}{k}" if not prefix else f"{prefix}_{k}"
        if isinstance(v, (int, float, str, bool)) or v is None:
            out[key] = v
        elif isinstance(v, dict):
            out.update(_flatten_scalar_dict(v, prefix=key))
    return out


def _extract_metrics_from_artifacts(artifacts: Any, runs_root: Path) -> dict[str, Any]:
    """ExperimentArtifacts alanlarını ve koşu dizinindeki JSON metrik dosyalarını okur."""
    merged: dict[str, Any] = {}

    raw_items = dataclasses.asdict(artifacts) if dataclasses.is_dataclass(artifacts) else vars(artifacts)
    run_dir: Path | None = None

    for k, v in raw_items.items():
        if isinstance(v, (int, float, str, bool)):
            merged[k] = v
        elif isinstance(v, dict):
            merged.update(_flatten_scalar_dict(v))
        elif dataclasses.is_dataclass(v):
            merged.update(_flatten_scalar_dict(dataclasses.asdict(v)))
        elif isinstance(v, Path):
            if v.is_dir():
                run_dir = v
            elif v.is_file() and v.suffix.lower() == ".json":
                try:
                    data = json.loads(v.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        merged.update(_flatten_scalar_dict(data))
                except Exception:
                    pass

    run_id = merged.get("run_id")
    if run_dir is None and run_id:
        for cand in runs_root.rglob(str(run_id)):
            if cand.is_dir():
                run_dir = cand
                break

    if run_dir is not None and run_dir.exists():
        for jf in sorted(run_dir.glob("*.json")):
            if jf.name.lower() in ("config.json", "resolved_config.json"):
                continue
            try:
                data = json.loads(jf.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    merged.update(_flatten_scalar_dict(data))
            except Exception:
                continue

    return merged


def run_experiment_split(
    baseline_config: Path,
    news_config: Path,
    split_name: str = "dev",
    results_root: Path = REPO_ROOT / "results" / "news",
    force_enable_veto: bool = True,
) -> None:
    if split_name == "test":
        raise ValueError("Kural 10: 'test' bölmesi kesinlikle kilitlidir!")

    app_cfg = load_config(str(baseline_config))
    with news_config.open("r", encoding="utf-8") as fh:
        news_cfg = yaml.safe_load(fh) or {}

    lookback_n = int(
        news_cfg.get("signal_window", {}).get("lookback_trading_days")
        or news_cfg.get("lookback_trading_days")
        or 3
    )
    neg_thresh = float(
        news_cfg.get("sentiment", {}).get("neg_threshold")
        or news_cfg.get("veto", {}).get("neg_prob_threshold")
        or 0.70
    )

    symbols = list(app_cfg.universe.symbols)
    db_path = _resolve_db_path(app_cfg, baseline_config)
    conn = connect_news_db(db_path)

    try:
        init_news_schema(conn)
        ohlcv_tbl, date_col = _find_ohlcv_table(conn)
        raw_conn = getattr(conn, "_conn", conn)
        prices_df = pd.read_sql_query(
            f"SELECT * FROM {ohlcv_tbl} ORDER BY {date_col} ASC",
            raw_conn,
        )
        cols_lower = {c.lower(): c for c in prices_df.columns}
        sym_col = next((cols_lower[k] for k in ("symbol", "ticker") if k in cols_lower), "symbol")

        trading_dates = sorted(
            prices_df[date_col].dropna().astype(str).str.slice(0, 10).unique().tolist()
        )
        news_df = load_scored_news_df(conn, symbols)
    finally:
        conn.close()

    features_panel, base_signals = compute_panel_features_and_signals(
        prices_df=prices_df,
        date_col=date_col,
        sym_col=sym_col,
        app_cfg=app_cfg,
    )

    risk_all = build_daily_news_risk(
        news_df=news_df,
        symbols=symbols,
        trading_dates=trading_dates,
        lookback_days=lookback_n,
        neg_prob_threshold=neg_thresh,
        exclude_disclosure_classes=set(),
    )
    veto_active = True if force_enable_veto else is_veto_enabled(news_cfg)
    sig_veto_all, st_all = apply_news_veto_to_signals(base_signals, risk_all, date_col, sym_col, mode="window", enabled=veto_active)

    if split_name == "val":
        # Ön kayıt kuralı: val üzerinde yalnızca dondurulmuş kazanan (veto_all_window) test edilir
        variants: list[tuple[str, pd.DataFrame, dict[str, int]]] = [
            ("baseline_tech", base_signals, {"vetoed_entries": 0, "vetoed_days": 0}),
            (FROZEN_WINNER_VARIANT, sig_veto_all, st_all),
        ]
        report_stem = "validation_val"
        title_str = f"FAZ 4 TEK SEFERLİK VAL DOĞRULAMA (DONDURULMUŞ: {FROZEN_WINNER_VARIANT})"
    else:
        risk_no_dkb = build_daily_news_risk(
            news_df=news_df,
            symbols=symbols,
            trading_dates=trading_dates,
            lookback_days=lookback_n,
            neg_prob_threshold=neg_thresh,
            exclude_disclosure_classes={"DKB"},
        )
        sig_veto_nodkb, st_nodkb = apply_news_veto_to_signals(base_signals, risk_no_dkb, date_col, sym_col, mode="window", enabled=veto_active)
        sig_cycle_nodkb, st_cycle = apply_news_veto_to_signals(base_signals, risk_no_dkb, date_col, sym_col, mode="cycle", enabled=veto_active)
        variants = [
            ("baseline_tech", base_signals, {"vetoed_entries": 0, "vetoed_days": 0}),
            ("veto_all_window", sig_veto_all, st_all),
            ("veto_nodkb_window", sig_veto_nodkb, st_nodkb),
            ("veto_nodkb_cycle", sig_cycle_nodkb, st_cycle),
        ]
        report_stem = "ablation_dev"
        title_str = "FAZ 4 HABER VETO ABLASYON DENEYİ (DEV)"

    runs_root = results_root / "runs"
    runs_root.mkdir(parents=True, exist_ok=True)
    summary_rows: list[dict[str, Any]] = []

    print("=" * 82)
    print(f"{title_str} | N={lookback_n}, P(neg)>={neg_thresh:.2f}")
    print("=" * 82)

    for tag, sig_df, v_stats in variants:
        artifacts = run_backtest_experiment(
            features=features_panel,
            signals=sig_df,
            config=app_cfg,
            split_name=split_name,
            final=False,
            results_root=runs_root,
            tag=tag,
        )
        metrics = _extract_metrics_from_artifacts(artifacts, runs_root)
        row = {
            "variant": tag,
            "vetoed_entries": v_stats["vetoed_entries"],
            "vetoed_days": v_stats["vetoed_days"],
            **metrics,
        }
        summary_rows.append(row)

    out_csv = results_root / f"{report_stem}.csv"
    out_json = results_root / f"{report_stem}.json"
    pd.DataFrame(summary_rows).to_csv(out_csv, index=False, encoding="utf-8-sig")
    with out_json.open("w", encoding="utf-8") as fh:
        json.dump(summary_rows, fh, ensure_ascii=False, indent=2, default=str)

    for r in summary_rows:
        print(f"\n[{r['variant']}] (veto_giriş={r['vetoed_entries']}, veto_gün={r['vetoed_days']})")
        for k, v in r.items():
            if k in ("variant", "vetoed_entries", "vetoed_days"):
                continue
            if isinstance(v, float):
                print(f"  {k:<32}: {v:.4f}")
            else:
                print(f"  {k:<32}: {v}")

    print(f"\nRapor kaydedildi: {out_csv}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Faz 4 haber-duygu sinyal birleştirme ve deney koşucusu")
    parser.add_argument("--split", default="dev", choices=["dev", "val"], help="Varsayılan: dev")
    parser.add_argument("--baseline-config", default=str(REPO_ROOT / "configs" / "baseline.yaml"))
    parser.add_argument("--news-config", default=str(REPO_ROOT / "configs" / "news.yaml"))
    parser.add_argument("--results-root", default=str(REPO_ROOT / "results" / "news"))
    args = parser.parse_args()

    run_experiment_split(
        baseline_config=Path(args.baseline_config),
        news_config=Path(args.news_config),
        split_name=args.split,
        results_root=Path(args.results_root),
    )


if __name__ == "__main__":
    main()