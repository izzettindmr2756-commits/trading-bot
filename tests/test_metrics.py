# tests/test_metrics.py
"""Performans metrikleri, benchmark ve maliyet kıyaslaması birim testleri (Faz 3)."""

from __future__ import annotations

import math

import pandas as pd
import pytest

from tradingbot.backtest.metrics import (
    compare_cost_scenarios,
    compute_equal_weight_benchmark,
    compute_performance_metrics,
)
from tradingbot.backtest.simulator import SimulationResult, run_simulation
from tradingbot.config import BacktestConfig


def _mock_result(
    equities: list[float],
    trades_rows: list[dict[str, object]] | None = None,
) -> SimulationResult:
    dates = pd.date_range("2024-01-02", periods=len(equities), freq="B").strftime("%Y-%m-%d")
    eq_df = pd.DataFrame(
        {
            "trade_date": dates,
            "cash": equities,
            "market_value": [0.0] * len(equities),
            "equity": equities,
            "open_positions": [0] * len(equities),
        }
    )
    trade_cols = [
        "symbol", "entry_date", "exit_date", "entry_price", "exit_price",
        "qty", "gross_pnl", "total_cost", "net_pnl", "return_pct",
        "holding_days", "exit_reason",
    ]
    trades_df = pd.DataFrame(trades_rows or [], columns=trade_cols)
    return SimulationResult(equity_curve=eq_df, trades=trades_df)


def test_max_drawdown_ve_toplam_getiri_dogrulamasi() -> None:
    """Bilinen zirve-dip serisi: 100 -> 120 (zirve) -> 90 (-25% düşüş) -> 108 -> 125 (yeni zirve)."""
    res = _mock_result([100.0, 120.0, 90.0, 108.0, 125.0])
    summary = compute_performance_metrics(res)

    assert summary.trading_days == 5
    assert summary.total_return_pct == pytest.approx(25.0)
    assert summary.max_drawdown_pct == pytest.approx(-25.0)
    assert summary.max_drawdown_duration_days == 2
    assert summary.sharpe_ratio > 0.0
    assert summary.sortino_ratio > 0.0
    assert summary.calmar_ratio > 0.0


def test_risk_free_rate_sharpe_ve_sortinoya_aktarilir() -> None:
    """Yıllık risksiz getiri oranı günlük eşleniğiyle Sharpe ve Sortino hesabına yansır."""
    result = _mock_result([100.0, 110.0, 110.0])

    summary = compute_performance_metrics(
        result,
        risk_free_rate_annual=0.21,
        trading_days_per_year=2,
    )

    assert summary.sharpe_ratio == pytest.approx(-1.0)
    assert summary.sortino_ratio == pytest.approx(-1.0)


def test_islem_istatistikleri_profit_factor_ve_expectancy() -> None:
    """2 kazanç (+300 TL, +100 TL) ve 1 kayıp (-100 TL) ile işlem metrikleri testi."""
    trades = [
        {
            "symbol": "ASELS", "entry_date": "2024-01-02", "exit_date": "2024-01-04",
            "entry_price": 100.0, "exit_price": 131.0, "qty": 10.0,
            "gross_pnl": 310.0, "total_cost": 10.0, "net_pnl": 300.0,
            "return_pct": 0.30, "holding_days": 2, "exit_reason": "sat_sinyali",
        },
        {
            "symbol": "THYAO", "entry_date": "2024-01-05", "exit_date": "2024-01-09",
            "entry_price": 200.0, "exit_price": 222.0, "qty": 5.0,
            "gross_pnl": 110.0, "total_cost": 10.0, "net_pnl": 100.0,
            "return_pct": 0.10, "holding_days": 2, "exit_reason": "zaman_cikisi",
        },
        {
            "symbol": "BIMAS", "entry_date": "2024-01-10", "exit_date": "2024-01-12",
            "entry_price": 100.0, "exit_price": 91.0, "qty": 10.0,
            "gross_pnl": -90.0, "total_cost": 10.0, "net_pnl": -100.0,
            "return_pct": -0.10, "holding_days": 2, "exit_reason": "atr_stop",
        },
    ]
    res = _mock_result([10_000.0, 10_300.0, 10_400.0, 10_300.0], trades)
    summary = compute_performance_metrics(res)

    assert summary.total_trades == 3
    assert summary.win_rate_pct == pytest.approx((2.0 / 3.0) * 100.0)
    assert summary.profit_factor == pytest.approx(4.0)
    assert summary.payoff_ratio == pytest.approx(2.0)
    assert summary.expectancy_tl == pytest.approx(100.0)
    assert summary.expectancy_pct == pytest.approx(10.0)
    assert summary.avg_holding_days == pytest.approx(2.0)
    assert summary.total_cost_tl == pytest.approx(30.0)
    assert summary.exit_reason_counts == {
        "sat_sinyali": 1,
        "zaman_cikisi": 1,
        "atr_stop": 1,
    }


def test_uc_durumlar_sifir_islem_ve_kayipsiz_seri() -> None:
    """Düz özsermaye eğrisi ve sıfır zararlı işlem durumunda NaN veya ZeroDivision oluşmaz."""
    flat_res = _mock_result([10_000.0, 10_000.0, 10_000.0])
    flat_summary = compute_performance_metrics(flat_res)

    assert flat_summary.total_trades == 0
    assert flat_summary.sharpe_ratio == 0.0
    assert flat_summary.sortino_ratio == 0.0
    assert flat_summary.calmar_ratio == 0.0
    assert flat_summary.max_drawdown_pct == 0.0

    only_win_trade = [
        {
            "symbol": "ASELS", "entry_date": "2024-01-02", "exit_date": "2024-01-03",
            "entry_price": 100.0, "exit_price": 110.0, "qty": 10.0,
            "gross_pnl": 100.0, "total_cost": 0.0, "net_pnl": 100.0,
            "return_pct": 0.10, "holding_days": 1, "exit_reason": "sat_sinyali",
        }
    ]
    win_res = _mock_result([10_000.0, 10_100.0], only_win_trade)
    win_summary = compute_performance_metrics(win_res)
    assert math.isinf(win_summary.profit_factor)
    assert math.isinf(win_summary.payoff_ratio)


def test_esit_agirlikli_benchmark_ve_maliyet_kiyaslamasi() -> None:
    """2 hisseli evrende eşit ağırlıklı Buy-and-Hold ve maliyetli/maliyetsiz kıyas testi."""
    rows = [
        {"symbol": "A", "trade_date": "2024-01-02", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "atr14": 1.0, "is_valid": True, "tradable": True, "action": "AL"},
        {"symbol": "B", "trade_date": "2024-01-02", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "atr14": 1.0, "is_valid": True, "tradable": True, "action": "BEKLE"},
        {"symbol": "A", "trade_date": "2024-01-03", "open": 100.0, "high": 111.0, "low": 99.0, "close": 110.0, "atr14": 1.0, "is_valid": True, "tradable": True, "action": "SAT"},
        {"symbol": "B", "trade_date": "2024-01-03", "open": 100.0, "high": 101.0, "low": 89.0, "close": 90.0, "atr14": 1.0, "is_valid": True, "tradable": True, "action": "BEKLE"},
        {"symbol": "A", "trade_date": "2024-01-04", "open": 112.0, "high": 122.0, "low": 111.0, "close": 121.0, "atr14": 1.0, "is_valid": True, "tradable": True, "action": "BEKLE"},
        {"symbol": "B", "trade_date": "2024-01-04", "open": 90.0, "high": 100.0, "low": 89.0, "close": 99.0, "atr14": 1.0, "is_valid": True, "tradable": True, "action": "BEKLE"},
    ]
    df = pd.DataFrame(rows)
    feats = df.drop(columns=["action"])
    sigs = df[["symbol", "trade_date", "action"]]

    bench = compute_equal_weight_benchmark(feats, initial_capital=100_000.0)
    assert bench["benchmark_daily_return"].tolist() == pytest.approx([0.0, 0.0, 0.10])
    assert bench["benchmark_equity"].iloc[-1] == pytest.approx(110_000.0)

    cfg = BacktestConfig(initial_capital=100_000.0, max_positions=1, commission_bps=10.0, slippage_bps=5.0)
    comp = compare_cost_scenarios(feats, sigs, cfg)

    assert comp["gross"].total_return_pct > comp["net"].total_return_pct
    assert comp["cost_drag_return_pct"] > 0.0
    assert comp["net"].total_cost_tl > comp["gross"].total_cost_tl
    assert comp["benchmark_total_return_pct"] == pytest.approx(10.0)
    direct_net = run_simulation(feats, sigs, cfg)
    expected_net = compute_performance_metrics(
        direct_net,
        risk_free_rate_annual=cfg.risk_free_rate_annual,
        trading_days_per_year=cfg.trading_days_per_year,
    )
    assert comp["net"].sharpe_ratio == pytest.approx(expected_net.sharpe_ratio)


def test_buy_and_hold_benchmark_agirliklari_yeniden_dengelemez() -> None:
    """Eşit ağırlıklı Buy-and-Hold benchmark günlük yeniden dengeleme yapmadan sabit lot tutar."""
    rows = [
        {"symbol": "A", "trade_date": "2024-01-02", "close": 100.0, "tradable": True},
        {"symbol": "B", "trade_date": "2024-01-02", "close": 100.0, "tradable": True},
        {"symbol": "A", "trade_date": "2024-01-03", "close": 200.0, "tradable": True},
        {"symbol": "B", "trade_date": "2024-01-03", "close": 100.0, "tradable": True},
        {"symbol": "A", "trade_date": "2024-01-04", "close": 100.0, "tradable": True},
        {"symbol": "B", "trade_date": "2024-01-04", "close": 200.0, "tradable": True},
    ]

    benchmark = compute_equal_weight_benchmark(
        pd.DataFrame(rows),
        initial_capital=100_000.0,
    )

    assert benchmark["benchmark_equity"].tolist() == pytest.approx(
        [100_000.0, 150_000.0, 150_000.0]
    )
    assert benchmark["benchmark_daily_return"].tolist() == pytest.approx(
        [0.0, 0.5, 0.0]
    )