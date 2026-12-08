"""Faz 3/4 koduna bağlantı (TEK entegrasyon noktası). Faz 1-3 çekirdek dosyalarına dokunmaz.

Mevcut yardımcılar AYNEN yeniden kullanılır (Faz 3/4 hesapları birebir aynı kalsın diye):
``news_signals._resolve_db_path / _find_ohlcv_table / load_scored_news_df / compute_panel_features_and_signals``.

Kollar:
  tech_pipeline : Faz 3 teknik sinyal tablosu, hiç değiştirilmeden (entry_v3).
  combined      : aynı tablo, ``action`` birleşik karara göre yeniden yazılır (combine_signals).
  benchmark     : eşit ağırlık buy-and-hold (runner'ın equity_curve.csv içindeki benchmark_equity).
"""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

import pandas as pd

from tradingbot.combined.adapter_helpers import (
    build_coverage, combine_signals, compute_metrics, covered_day_sets, index_items, to_date,
)
from tradingbot.combined.compare import PATH_BENCH, PATH_COMBINED, ArmResult, ArmRunner, ArmSpec
from tradingbot.combined.decision import CombinedParams


def _assert_aligned(app_cfg, cfg: dict) -> float:
    """Birleşik katman eşikleri dondurulmuş base config ile AYNI olmalı (aksi halde w_n=0 teknikten sapar)."""
    s = app_cfg.signals
    dec = cfg["decision"]
    problems = []
    if float(s.sell_th) != float(dec["sell_th"]):
        problems.append(f"sell_th: base={s.sell_th} combined={dec['sell_th']}")
    if float(s.buy_th) != float(cfg["tech_reference"]["buy_th"]):
        problems.append(f"buy_th: base={s.buy_th} combined.tech_reference={cfg['tech_reference']['buy_th']}")
    if bool(s.entry_guard) != bool(dec["use_entry_guard"]):
        problems.append(f"entry_guard: base={s.entry_guard} combined={dec['use_entry_guard']}")
    if problems:
        raise ValueError("combined.yaml ile base config uyuşmuyor: " + "; ".join(problems))
    return float(s.sell_th)


def make_runner(cfg: dict) -> ArmRunner:
    from tradingbot.backtest.runner import run_backtest_experiment
    from tradingbot.config import load_config
    from tradingbot.news.news_signals import (
        _find_ohlcv_table, _resolve_db_path, compute_panel_features_and_signals, load_scored_news_df,
    )
    from tradingbot.news.store import connect_news_db, init_news_schema

    base_path = Path(cfg["base_strategy_config"])
    app_cfg = load_config(str(base_path))
    sell_th = _assert_aligned(app_cfg, cfg)
    symbols = [s.upper() for s in app_cfg.universe.symbols]
    runs_root = Path(cfg.get("runs_root", "results/faz5/runs"))
    runs_root.mkdir(parents=True, exist_ok=True)

    conn = connect_news_db(_resolve_db_path(app_cfg, base_path))
    try:
        init_news_schema(conn)
        tbl, date_col = _find_ohlcv_table(conn)
        raw = getattr(conn, "_conn", conn)
        prices_df = pd.read_sql_query(f"SELECT * FROM {tbl} ORDER BY {date_col} ASC", raw)
        low = {c.lower(): c for c in prices_df.columns}
        sym_col = next((low[k] for k in ("symbol", "ticker") if k in low), "symbol")
        trading_days = sorted({to_date(x) for x in prices_df[date_col].dropna()} - {None})
        news_df = load_scored_news_df(conn, symbols)
        fetch_rows = pd.read_sql_query(
            "SELECT split_name, symbol_scope, window_start, window_end, status FROM fetch_log", raw
        ).to_dict("records")
    finally:
        conn.close()

    features_panel, base_signals = compute_panel_features_and_signals(prices_df, date_col, sym_col, app_cfg)
    news_idx, skipped = index_items(news_df, symbols)
    cov, opaque = build_coverage(fetch_rows, symbols)
    covered = covered_day_sets(cov, trading_days)

    # --- kapsam raporu (yüksek sesle): yanlış çözümleme sessizce haber kolunu boşaltmasın
    sp = app_cfg.splits
    for name, a, b in (("val", sp.val_start, sp.val_end), ("test", sp.test_start, sp.test_end)):
        span = [d for d in trading_days if a <= d <= b]
        shares = {s: (sum(d in covered[s] for d in span) / len(span) if span else 0.0) for s in symbols}
        print(f"[kapsam:{name}] " + ", ".join(f"{s}={v:.0%}" for s, v in shares.items())
              + (" (UYARI: symbol_scope hisse adı içermiyor, tüm OK pencereler herkes için sayıldı)" if opaque else ""))
        if name == "val" and min(shares.values(), default=0.0) < 0.90:
            raise RuntimeError("val kapsamı %90'ın altında: fetch_log çözümlemesi şüpheli, adapter durduruldu.")
    if skipped:
        print(f"[uyarı] tarihi çözülemeyen {skipped} haber satırı atlandı")

    ncfg = cfg["news"]

    def runner(split: str, spec: ArmSpec, final: bool = False) -> ArmResult:
        stats: dict = {}
        if spec.path == PATH_COMBINED:
            params = CombinedParams(w_t=spec.w_t, w_n=spec.w_n, buy_th=spec.buy_th, sell_th=sell_th,
                                    use_entry_guard=spec.use_entry_guard)
            signals, stats = combine_signals(
                base_signals, params=params, half_life=spec.half_life, window=int(ncfg["window_trading_days"]),
                conf_min=float(ncfg["conf_min"]), exclude=ncfg.get("exclude_categories", []),
                news_idx=news_idx, covered_days=covered, trading_days=trading_days,
            )
        else:
            signals = base_signals
        art = run_backtest_experiment(
            features=features_panel, signals=signals, config=app_cfg, split_name=split,
            final=bool(final and split == "test"), results_root=runs_root, tag=spec.key(),
        )
        eq_df = art.simulation.equity_curve
        idx = eq_df["trade_date"].astype(str).str.slice(0, 10)
        trades = art.simulation.trades
        if spec.path == PATH_BENCH:
            bench = pd.read_csv(art.output_dir / "equity_curve.csv")
            equity = pd.Series(bench["benchmark_equity"].to_numpy(float), index=bench["trade_date"].astype(str).str.slice(0, 10))
            trades = trades.iloc[0:0]
        else:
            equity = pd.Series(eq_df["equity"].to_numpy(float), index=idx.to_numpy())
        m = compute_metrics(equity, trades, app_cfg.backtest.trading_days_per_year)
        official = {"net": asdict(art.net_summary), "gross": asdict(art.gross_summary),
                    "benchmark_total_return_pct": art.benchmark_total_return_pct, "run_dir": str(art.output_dir),
                    "signal_stats": stats}
        print(f"[{split}] {spec.key():<52} net={m['net_return']:+.2%} işlem={m['n_trades']:>3} pf={m['profit_factor']:.2f} {stats or ''}")
        return ArmResult(spec, m["net_return"], m["net_cagr"], m["profit_factor"], m["max_drawdown"],
                         m["n_trades"], equity, m["trade_returns"], official)

    return runner
