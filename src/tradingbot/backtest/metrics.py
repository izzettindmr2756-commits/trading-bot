# src/tradingbot/backtest/metrics.py
"""Performans metrikleri, eşit ağırlıklı benchmark ve maliyet kıyaslaması (Faz 3, saf çekirdek).

Kurallar (v1.1 §7 & Faz 3):
- Ağ, SQLite, dosya I/O ve sistem saati yoktur; yalnızca DataFrame ve BacktestConfig alır.
- Yıllıklandırma varsayılan olarak 252 işlem günü üzerinden hesaplanır.
- Sıfır işlem, düz özsermaye eğrisi veya sıfır kayıp gibi uç durumlarda NaN/ZeroDivisionError
  üretmek yerine güvenli ve tutarlı değerler döndürür.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from tradingbot.backtest.simulator import SimulationResult, run_simulation
from tradingbot.config import BacktestConfig

TRADING_DAYS_PER_YEAR = 252.0


@dataclass(frozen=True)
class PerformanceSummary:
    trading_days: int
    initial_capital: float
    final_equity: float
    total_return_pct: float
    cagr_pct: float
    annualized_volatility_pct: float
    sharpe_ratio: float
    sortino_ratio: float
    calmar_ratio: float
    max_drawdown_pct: float
    max_drawdown_duration_days: int
    total_trades: int
    win_rate_pct: float
    profit_factor: float
    payoff_ratio: float
    expectancy_tl: float
    expectancy_pct: float
    avg_holding_days: float
    total_gross_pnl: float
    total_cost_tl: float
    total_net_pnl: float
    exit_reason_counts: dict[str, int]
    total_cash_yield_tl: float = 0.0


def _compute_max_drawdown(equity: pd.Series) -> tuple[float, int]:
    """Maksimum düşüş yüzdesini (negatif veya 0.0) ve en uzun zirve-altı süreyi (gün) döndürür."""
    if equity.empty:
        return 0.0, 0

    values = equity.to_numpy(dtype=float)
    running_max = np.maximum.accumulate(values)
    with np.errstate(divide="ignore", invalid="ignore"):
        drawdowns = np.where(running_max > 0.0, (values - running_max) / running_max, 0.0)

    max_dd = float(np.min(drawdowns)) if len(drawdowns) > 0 else 0.0
    if not math.isfinite(max_dd):
        max_dd = 0.0

    max_dur = 0
    cur_dur = 0
    for dd in drawdowns:
        if dd < -1e-12:
            cur_dur += 1
            if cur_dur > max_dur:
                max_dur = cur_dur
        else:
            cur_dur = 0

    return max_dd, max_dur


def compute_performance_metrics(
    result: SimulationResult,
    *,
    risk_free_rate_annual: float = 0.0,
    trading_days_per_year: float = TRADING_DAYS_PER_YEAR,
) -> PerformanceSummary:
    """SimulationResult üzerinden tüm portföy ve işlem performans metriklerini hesaplar."""
    eq_df = result.equity_curve
    trades_df = result.trades

    if eq_df is None or eq_df.empty:
        return PerformanceSummary(
            trading_days=0,
            initial_capital=0.0,
            final_equity=0.0,
            total_return_pct=0.0,
            cagr_pct=0.0,
            annualized_volatility_pct=0.0,
            sharpe_ratio=0.0,
            sortino_ratio=0.0,
            calmar_ratio=0.0,
            max_drawdown_pct=0.0,
            max_drawdown_duration_days=0,
            total_trades=0,
            win_rate_pct=0.0,
            profit_factor=0.0,
            payoff_ratio=0.0,
            expectancy_tl=0.0,
            expectancy_pct=0.0,
            avg_holding_days=0.0,
            total_gross_pnl=0.0,
            total_cost_tl=0.0,
            total_net_pnl=0.0,
            exit_reason_counts={},
            total_cash_yield_tl=0.0,
        )

    eq_series = eq_df["equity"].astype(float).reset_index(drop=True)
    n_days = len(eq_series)
    init_cap = float(eq_series.iloc[0])
    final_eq = float(eq_series.iloc[-1])
    cash_yield_tl = float(result.total_cash_yield)

    total_ret = ((final_eq / init_cap) - 1.0) if init_cap > 0.0 else 0.0

    # CAGR: n_days > 1 iken (n_days - 1) getiri aralığı üzerinden yıllıklandırma
    if init_cap > 0.0 and final_eq > 0.0 and n_days > 1:
        years = (n_days - 1) / trading_days_per_year
        cagr = (final_eq / init_cap) ** (1.0 / years) - 1.0 if years > 0.0 else 0.0
    else:
        cagr = 0.0

    daily_rets = eq_series.pct_change().dropna()
    daily_rets = daily_rets[np.isfinite(daily_rets)]

    rf_daily = (1.0 + risk_free_rate_annual) ** (1.0 / trading_days_per_year) - 1.0

    if len(daily_rets) >= 2:
        std_daily = float(daily_rets.std(ddof=1))
        ann_vol = std_daily * math.sqrt(trading_days_per_year)
        excess_daily = daily_rets - rf_daily
        sharpe = (
            (float(excess_daily.mean()) / std_daily) * math.sqrt(trading_days_per_year)
            if std_daily > 1e-12
            else 0.0
        )

        downside = np.minimum(0.0, excess_daily.to_numpy(dtype=float))
        downside_dev = float(np.sqrt(np.mean(downside ** 2)))
        sortino = (
            (float(excess_daily.mean()) / downside_dev) * math.sqrt(trading_days_per_year)
            if downside_dev > 1e-12
            else 0.0
        )
    else:
        ann_vol = 0.0
        sharpe = 0.0
        sortino = 0.0

    max_dd, max_dd_dur = _compute_max_drawdown(eq_series)
    calmar = (cagr / abs(max_dd)) if abs(max_dd) > 1e-12 else 0.0

    # İşlem bazlı metrikler
    if trades_df is None or trades_df.empty:
        return PerformanceSummary(
            trading_days=n_days,
            initial_capital=init_cap,
            final_equity=final_eq,
            total_return_pct=total_ret * 100.0,
            cagr_pct=cagr * 100.0,
            annualized_volatility_pct=ann_vol * 100.0,
            sharpe_ratio=sharpe,
            sortino_ratio=sortino,
            calmar_ratio=calmar,
            max_drawdown_pct=max_dd * 100.0,
            max_drawdown_duration_days=max_dd_dur,
            total_trades=0,
            win_rate_pct=0.0,
            profit_factor=0.0,
            payoff_ratio=0.0,
            expectancy_tl=0.0,
            expectancy_pct=0.0,
            avg_holding_days=0.0,
            total_gross_pnl=0.0,
            total_cost_tl=0.0,
            total_net_pnl=0.0,
            exit_reason_counts={},
            total_cash_yield_tl=cash_yield_tl,
        )

    net_pnls = trades_df["net_pnl"].astype(float)
    ret_pcts = trades_df["return_pct"].astype(float)
    total_trades = len(trades_df)

    wins = net_pnls[net_pnls > 0.0]
    losses = net_pnls[net_pnls < 0.0]

    win_rate = (len(wins) / total_trades) * 100.0
    gross_profit = float(wins.sum()) if not wins.empty else 0.0
    gross_loss_abs = float(abs(losses.sum())) if not losses.empty else 0.0

    if gross_loss_abs > 1e-12:
        profit_factor = gross_profit / gross_loss_abs
    elif gross_profit > 0.0:
        profit_factor = float("inf")
    else:
        profit_factor = 0.0

    avg_win = float(wins.mean()) if not wins.empty else 0.0
    avg_loss_abs = float(abs(losses.mean())) if not losses.empty else 0.0
    if avg_loss_abs > 1e-12:
        payoff_ratio = avg_win / avg_loss_abs
    elif avg_win > 0.0:
        payoff_ratio = float("inf")
    else:
        payoff_ratio = 0.0

    expectancy_tl = float(net_pnls.mean())
    expectancy_pct = float(ret_pcts.mean()) * 100.0
    avg_hold = float(trades_df["holding_days"].astype(float).mean())

    total_gross = float(trades_df["gross_pnl"].astype(float).sum())
    total_cost = float(trades_df["total_cost"].astype(float).sum())
    total_net = float(net_pnls.sum())

    reason_counts = {
        str(k): int(v)
        for k, v in trades_df["exit_reason"].value_counts().to_dict().items()
    }

    return PerformanceSummary(
        trading_days=n_days,
        initial_capital=init_cap,
        final_equity=final_eq,
        total_return_pct=total_ret * 100.0,
        cagr_pct=cagr * 100.0,
        annualized_volatility_pct=ann_vol * 100.0,
        sharpe_ratio=sharpe,
        sortino_ratio=sortino,
        calmar_ratio=calmar,
        max_drawdown_pct=max_dd * 100.0,
        max_drawdown_duration_days=max_dd_dur,
        total_trades=total_trades,
        win_rate_pct=win_rate,
        profit_factor=profit_factor,
        payoff_ratio=payoff_ratio,
        expectancy_tl=expectancy_tl,
        expectancy_pct=expectancy_pct,
        avg_holding_days=avg_hold,
        total_gross_pnl=total_gross,
        total_cost_tl=total_cost,
        total_net_pnl=total_net,
        exit_reason_counts=reason_counts,
        total_cash_yield_tl=cash_yield_tl,
    )


def compute_equal_weight_benchmark(
    features: pd.DataFrame,
    *,
    initial_capital: float = 100_000.0,
) -> pd.DataFrame:
    """Evrendeki tradable hisselerin yeniden dengelemesiz eşit ağırlıklı Buy-and-Hold eğrisini hesaplar.

    Başlangıçta sermaye evrendeki hisseler arasında eşit paylaştırılır ve dönem boyunca
    yeniden dengeleme yapılmadan (sabit lot) elde tutulur. Hayalet mum günlerinde
    (tradable=False) son geçerli kapanış taşınır.

    Dönen sütunlar: ['trade_date', 'benchmark_daily_return', 'benchmark_equity'].
    """
    required = {"symbol", "trade_date", "close", "tradable"}
    missing = required - set(features.columns)
    if missing:
        raise ValueError(f"features içinde eksik benchmark sütunları: {sorted(missing)}")

    if features.empty:
        return pd.DataFrame(columns=["trade_date", "benchmark_daily_return", "benchmark_equity"])

    df = features[["symbol", "trade_date", "close", "tradable"]].copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d")
    df = df.sort_values(["trade_date", "symbol"], kind="mergesort").reset_index(drop=True)

    close_num = pd.to_numeric(df["close"], errors="coerce").astype(float)
    valid_mask = df["tradable"].astype(bool) & np.isfinite(close_num) & (close_num > 0.0)
    df["valid_close"] = np.where(valid_mask, close_num, np.nan)

    all_dates = sorted(df["trade_date"].unique())
    price_wide = (
        df.pivot_table(
            index="trade_date",
            columns="symbol",
            values="valid_close",
            aggfunc="last",
        )
        .reindex(all_dates)
        .ffill()
    )

    valid_symbols = [col for col in price_wide.columns if price_wide[col].notna().any()]
    if not valid_symbols:
        n_dates = len(all_dates)
        return pd.DataFrame(
            {
                "trade_date": all_dates,
                "benchmark_daily_return": np.zeros(n_dates, dtype=float),
                "benchmark_equity": np.full(n_dates, float(initial_capital), dtype=float),
            }
        )

    sub = price_wide[valid_symbols].copy()
    alloc_per_symbol = float(initial_capital) / float(len(valid_symbols))

    bench_equity = np.zeros(len(all_dates), dtype=float)
    for sym in valid_symbols:
        series = sub[sym]
        first_idx = series.first_valid_index()
        first_px = float(series.loc[first_idx])
        filled_prices = series.fillna(first_px).to_numpy(dtype=float)
        shares = alloc_per_symbol / first_px
        bench_equity += shares * filled_prices

    eq_series = pd.Series(bench_equity)
    daily_ret = eq_series.pct_change().fillna(0.0).to_numpy(dtype=float, copy=True)
    daily_ret[0] = 0.0

    return pd.DataFrame(
        {
            "trade_date": all_dates,
            "benchmark_daily_return": daily_ret,
            "benchmark_equity": bench_equity,
        }
    )


def compare_cost_scenarios(
    features: pd.DataFrame,
    signals: pd.DataFrame,
    config: BacktestConfig | None = None,
) -> dict[str, object]:
    """Maliyetsiz (0 bps) ve yapılandırılmış maliyetli simülasyonları yan yana kıyaslar."""
    net_cfg = config if config is not None else BacktestConfig()
    gross_cfg = replace(net_cfg, commission_bps=0.0, slippage_bps=0.0)

    gross_res = run_simulation(features, signals, gross_cfg)
    net_res = run_simulation(features, signals, net_cfg)

    gross_metrics = compute_performance_metrics(
        gross_res,
        risk_free_rate_annual=net_cfg.risk_free_rate_annual,
        trading_days_per_year=net_cfg.trading_days_per_year,
    )
    net_metrics = compute_performance_metrics(
        net_res,
        risk_free_rate_annual=net_cfg.risk_free_rate_annual,
        trading_days_per_year=net_cfg.trading_days_per_year,
    )

    bench_df = compute_equal_weight_benchmark(
        features, initial_capital=net_cfg.initial_capital
    )
    bench_total_ret_pct = (
        ((float(bench_df["benchmark_equity"].iloc[-1]) / net_cfg.initial_capital) - 1.0) * 100.0
        if not bench_df.empty and net_cfg.initial_capital > 0.0
        else 0.0
    )

    return {
        "gross": gross_metrics,
        "net": net_metrics,
        "cost_drag_return_pct": gross_metrics.total_return_pct - net_metrics.total_return_pct,
        "cost_drag_sharpe": gross_metrics.sharpe_ratio - net_metrics.sharpe_ratio,
        "benchmark_total_return_pct": bench_total_ret_pct,
        "excess_return_vs_benchmark_pct": net_metrics.total_return_pct - bench_total_ret_pct,
    }