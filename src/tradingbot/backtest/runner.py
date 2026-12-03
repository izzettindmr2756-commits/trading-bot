# src/tradingbot/backtest/runner.py
"""Uçtan uca backtest deney çalıştırıcısı ve deterministik çıktı kaydedicisi (Faz 3).

Sorumluluklar:
- Saf çekirdek modüllerini (splits, simulator, metrics) tek akışta birleştirir.
- Zaman bölmesini (dev / val / test) uygular; test bölmesi için final=True şartını korur.
- Maliyetsiz (gross), maliyetli (net) ve eşit ağırlıklı Buy-and-Hold benchmark sonuçlarını üretir.
- Tüm deney çıktılarını results/<run_id>/ altına deterministik dosyalar olarak yazar:
    * summary.json
    * equity_curve.csv
    * trades.csv
    * config_snapshot.yaml
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from tradingbot.backtest.metrics import (
    PerformanceSummary,
    compare_cost_scenarios,
    compute_equal_weight_benchmark,
    compute_performance_metrics,
)
from tradingbot.backtest.simulator import SimulationResult, run_simulation
from tradingbot.backtest.splits import get_split_bounds, slice_by_split
from tradingbot.config import AppConfig


@dataclass(frozen=True)
class ExperimentArtifacts:
    run_id: str
    output_dir: Path
    split_name: str
    config_hash: str
    net_summary: PerformanceSummary
    gross_summary: PerformanceSummary
    benchmark_total_return_pct: float
    excess_return_vs_benchmark_pct: float
    simulation: SimulationResult


def _sanitize_json_value(val: Any) -> Any:
    """JSON standardına aykırı float('inf') / NaN değerlerini güvenli temsil eder."""
    if isinstance(val, float):
        if math.isnan(val):
            return None
        if math.isinf(val):
            return "Infinity" if val > 0 else "-Infinity"
        return val
    if isinstance(val, dict):
        return {str(k): _sanitize_json_value(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_sanitize_json_value(v) for v in val]
    return val


def build_run_id(config: AppConfig, split_name: str, tag: str | None = None) -> str:
    """Bölme adı, config hash ve isteğe bağlı etiketten okunabilir run_id üretir."""
    clean_split = split_name.strip().lower()
    cfg_hash = config.config_hash()
    if tag and tag.strip():
        safe_tag = "".join(
            ch if (ch.isalnum() or ch in ("-", "_")) else "_"
            for ch in tag.strip()
        )
        return f"{clean_split}_{cfg_hash}_{safe_tag}"
    return f"{clean_split}_{cfg_hash}"


def run_backtest_experiment(
    features: pd.DataFrame,
    signals: pd.DataFrame,
    config: AppConfig,
    *,
    split_name: str = "dev",
    final: bool = False,
    results_root: str | Path = "results",
    run_id: str | None = None,
    tag: str | None = None,
) -> ExperimentArtifacts:
    """Seçilen zaman bölmesi üzerinde backtest koşar ve sonuçları diske kaydeder."""
    clean_split = split_name.strip().lower()
    start_d, end_d = get_split_bounds(config.splits, clean_split, final=final)

    # Evren filtresi (config.universe.symbols tanımlıysa yalnızca o hisseler)
    allowed_symbols = set(config.universe.symbols)
    if allowed_symbols:
        feat_univ = features[features["symbol"].isin(allowed_symbols)].copy()
        sig_univ = signals[signals["symbol"].isin(allowed_symbols)].copy()
    else:
        feat_univ = features.copy()
        sig_univ = signals.copy()

    # Sızıntısız zaman dilimi kesimi
    feat_slice = slice_by_split(feat_univ, config.splits, clean_split, final=final)
    sig_slice = slice_by_split(sig_univ, config.splits, clean_split, final=final)

    # Net simülasyon ve maliyet/benchmark kıyaslaması
    net_sim = run_simulation(feat_slice, sig_slice, config.backtest)
    comp = compare_cost_scenarios(feat_slice, sig_slice, config.backtest)
    net_summary: PerformanceSummary = comp["net"]  # type: ignore[assignment]
    gross_summary: PerformanceSummary = comp["gross"]  # type: ignore[assignment]

    # Eşit ağırlıklı benchmark eğrisini equity_curve ile birleştir
    bench_df = compute_equal_weight_benchmark(
        feat_slice, initial_capital=config.backtest.initial_capital
    )
    if not net_sim.equity_curve.empty and not bench_df.empty:
        merged_eq = pd.merge(
            net_sim.equity_curve,
            bench_df,
            on="trade_date",
            how="left",
        )
    else:
        merged_eq = net_sim.equity_curve.copy()

    effective_run_id = run_id.strip() if (run_id and run_id.strip()) else build_run_id(
        config, clean_split, tag=tag
    )
    out_dir = Path(results_root) / effective_run_id
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1) equity_curve.csv
    merged_eq.to_csv(out_dir / "equity_curve.csv", index=False, encoding="utf-8")

    # 2) trades.csv
    net_sim.trades.to_csv(out_dir / "trades.csv", index=False, encoding="utf-8")

    # 3) config_snapshot.yaml
    snapshot_dict = {
        "universe": {"symbols": list(config.universe.symbols)},
        "splits": {
            "dev_start": config.splits.dev_start.isoformat(),
            "dev_end": config.splits.dev_end.isoformat(),
            "val_start": config.splits.val_start.isoformat(),
            "val_end": config.splits.val_end.isoformat(),
            "test_start": config.splits.test_start.isoformat(),
            "test_end": config.splits.test_end.isoformat(),
        },
        "signals": {
            "ema_fast": config.signals.ema_fast,
            "ema_slow": config.signals.ema_slow,
            "rsi_period": config.signals.rsi_period,
            "rsi_buy_max": config.signals.rsi_buy_max,
            "rsi_sell_min": config.signals.rsi_sell_min,
            "swing_horizon_days": config.signals.swing_horizon_days,
        },
        "backtest": {
            "initial_capital": config.backtest.initial_capital,
            "max_positions": config.backtest.max_positions,
            "commission_bps": config.backtest.commission_bps,
            "slippage_bps": config.backtest.slippage_bps,
            "atr_stop_mult": config.backtest.atr_stop_mult,
            "atr_trail_mult": config.backtest.atr_trail_mult,
            "use_trailing_stop": config.backtest.use_trailing_stop,
            "max_holding_days": config.backtest.max_holding_days,
            "bist_daily_limit": config.backtest.bist_daily_limit,
            "limit_lock_tol": config.backtest.limit_lock_tol,
        },
    }
    (out_dir / "config_snapshot.yaml").write_text(
        yaml.safe_dump(snapshot_dict, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    # 4) summary.json
    summary_payload = {
        "run_id": effective_run_id,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "config_hash": config.config_hash(),
        "split": {
            "name": clean_split,
            "start_date": start_d.isoformat(),
            "end_date": end_d.isoformat(),
            "final_flag_used": bool(final),
        },
        "net_metrics": asdict(net_summary),
        "gross_metrics": asdict(gross_summary),
        "cost_comparison": {
            "cost_drag_return_pct": comp["cost_drag_return_pct"],
            "cost_drag_sharpe": comp["cost_drag_sharpe"],
            "benchmark_total_return_pct": comp["benchmark_total_return_pct"],
            "excess_return_vs_benchmark_pct": comp["excess_return_vs_benchmark_pct"],
        },
        "skipped_events_count": len(net_sim.skipped_events),
        "skipped_events_sample": net_sim.skipped_events[:25],
    }
    (out_dir / "summary.json").write_text(
        json.dumps(_sanitize_json_value(summary_payload), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    return ExperimentArtifacts(
        run_id=effective_run_id,
        output_dir=out_dir,
        split_name=clean_split,
        config_hash=config.config_hash(),
        net_summary=net_summary,
        gross_summary=gross_summary,
        benchmark_total_return_pct=float(comp["benchmark_total_return_pct"]),  # type: ignore[arg-type]
        excess_return_vs_benchmark_pct=float(comp["excess_return_vs_benchmark_pct"]),  # type: ignore[arg-type]
        simulation=net_sim,
    )