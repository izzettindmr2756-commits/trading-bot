# tests/test_simulator.py
"""Portföy simülatörü birim, golden ve sızıntı testleri (Faz 3)."""

from __future__ import annotations

import pandas as pd
import pytest

from tradingbot.backtest.simulator import (
    EXIT_ATR_STOP,
    EXIT_ATR_TRAIL,
    EXIT_END_OF_DATA,
    EXIT_SIGNAL,
    EXIT_TIME,
    run_simulation,
)
from tradingbot.config import BacktestConfig


def _make_row(
    symbol: str,
    trade_date: str,
    open_: float,
    high: float,
    low: float,
    close: float,
    action: str = "BEKLE",
    atr14: float = 2.0,
    is_valid: bool = True,
    tradable: bool = True,
) -> dict[str, object]:
    return {
        "symbol": symbol,
        "trade_date": trade_date,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "atr14": atr14,
        "is_valid": is_valid,
        "tradable": tradable,
        "action": action,
    }


def _split_frames(rows: list[dict[str, object]]) -> tuple[pd.DataFrame, pd.DataFrame]:
    df = pd.DataFrame(rows)
    feat_cols = [
        "symbol", "trade_date", "open", "high", "low", "close",
        "atr14", "is_valid", "tradable",
    ]
    sig_cols = ["symbol", "trade_date", "action"]
    return df[feat_cols].copy(), df[sig_cols].copy()


def test_5_gunluk_elle_hesaplanan_golden_senaryo() -> None:
    """Kağıt üzerinde hesaplanan 5 günlük al-sat örneğiyle birebir eşleşme testi.

    Parametreler: initial_capital=10_000, max_positions=1, comm=10 bps (0.001), slip=5 bps (0.0005).
    - Gün 1 (2024-01-02): Kapanışta AL sinyali (T+1 açılışta icra edilmeli).
    - Gün 2 (2024-01-03): Açılış = 100.0 -> eff_entry = 100 * 1.0005 = 100.05
                          unit_cost = 100.05 * 1.001 = 100.15005
                          qty = 10_000 / 100.15005
                          entry_comm = qty * 100.05 * 0.001
    - Gün 3 (2024-01-04): Kapanışta SAT sinyali.
    - Gün 4 (2024-01-05): Açılış = 110.0 -> eff_exit = 110 * 0.9995 = 109.945
                          gross_proceeds = qty * 109.945
                          exit_comm = gross_proceeds * 0.001
                          final_cash = gross_proceeds - exit_comm
    - Gün 5 (2024-01-08): Pozisyon yok, nakit sabit kalır.
    """
    rows = [
        _make_row("ASELS", "2024-01-02", 98.0, 101.0, 97.0, 100.0, action="AL", atr14=1.0),
        _make_row("ASELS", "2024-01-03", 100.0, 106.0, 99.5, 105.0, action="BEKLE", atr14=1.0),
        _make_row("ASELS", "2024-01-04", 105.0, 109.0, 104.0, 108.0, action="SAT", atr14=1.0),
        _make_row("ASELS", "2024-01-05", 110.0, 112.0, 109.0, 111.0, action="BEKLE", atr14=1.0),
        _make_row("ASELS", "2024-01-08", 111.0, 113.0, 110.0, 112.0, action="BEKLE", atr14=1.0),
    ]
    feats, sigs = _split_frames(rows)
    cfg = BacktestConfig(
        initial_capital=10_000.0,
        max_positions=1,
        commission_bps=10.0,
        slippage_bps=5.0,
        atr_stop_mult=5.0,       # Stop tetiklenmesin
        use_trailing_stop=False,
    )

    res = run_simulation(feats, sigs, cfg)

    assert len(res.trades) == 1
    tr = res.trades.iloc[0]

    exp_entry = 100.0 * 1.0005
    exp_qty = 10_000.0 / (exp_entry * 1.001)
    exp_exit = 110.0 * 0.9995
    exp_entry_comm = exp_qty * exp_entry * 0.001
    exp_exit_comm = exp_qty * exp_exit * 0.001
    exp_gross_pnl = (exp_exit - exp_entry) * exp_qty
    exp_net_pnl = exp_gross_pnl - (exp_entry_comm + exp_exit_comm)

    assert tr["entry_date"] == "2024-01-03"
    assert tr["exit_date"] == "2024-01-05"
    assert tr["exit_reason"] == EXIT_SIGNAL
    assert tr["holding_days"] == 2
    assert tr["entry_price"] == pytest.approx(exp_entry)
    assert tr["exit_price"] == pytest.approx(exp_exit)
    assert tr["qty"] == pytest.approx(exp_qty)
    assert tr["gross_pnl"] == pytest.approx(exp_gross_pnl)
    assert tr["net_pnl"] == pytest.approx(exp_net_pnl)

    # Gün 1'de henüz pozisyon açılmamış olmalı (T+1 kuralı)
    assert res.equity_curve.iloc[0]["open_positions"] == 0
    assert res.equity_curve.iloc[0]["equity"] == pytest.approx(10_000.0)
    # Gün 5 final nakit = başlangıç + net kâr
    assert res.equity_curve.iloc[-1]["cash"] == pytest.approx(10_000.0 + exp_net_pnl)


def test_hayalet_mum_tradable_false_emri_erteler() -> None:
    """T+1 gününde tradable=False (hayalet mum) ise emir bir sonraki işlem gününe ertelenir."""
    rows = [
        _make_row("THYAO", "2023-02-07", 100.0, 102.0, 99.0, 101.0, action="AL"),
        # 8 Şubat hayalet mum: is_valid=False, tradable=False -> emir gerçekleşmemeli
        _make_row("THYAO", "2023-02-08", 101.0, 101.0, 101.0, 101.0, action="BEKLE", is_valid=False, tradable=False),
        # Bir sonraki gerçek işlem günü: açılış 105.0 -> burada gerçekleşmeli
        _make_row("THYAO", "2023-02-15", 105.0, 108.0, 104.0, 107.0, action="BEKLE", is_valid=True, tradable=True),
    ]
    feats, sigs = _split_frames(rows)
    cfg = BacktestConfig(initial_capital=10_000.0, max_positions=1, commission_bps=0.0, slippage_bps=0.0)

    res = run_simulation(feats, sigs, cfg)

    assert len(res.trades) == 1
    tr = res.trades.iloc[0]
    assert tr["entry_date"] == "2023-02-15"
    assert tr["entry_price"] == pytest.approx(105.0)
    assert tr["exit_reason"] == EXIT_END_OF_DATA
    assert any("alis_ertelendi_tradable_false" in ev for ev in res.skipped_events)


def test_bist_tavan_ve_taban_kilitlenmesi_emri_erteler() -> None:
    """Açılışta tavan kilitli günde alış, taban kilitli günde satış ertelenir."""
    rows = [
        # Gün 1: Kapanış 100.0, AL sinyali
        _make_row("EREGL", "2024-03-01", 98.0, 101.0, 97.0, 100.0, action="AL", atr14=1.0),
        # Gün 2: Tavan kilitli açılış (O=H=L=110.0, +10% marj) -> alış ertelenmeli!
        _make_row("EREGL", "2024-03-04", 110.0, 110.0, 110.0, 110.0, action="BEKLE", atr14=1.0),
        # Gün 3: Normal açılış (112.0) -> alış burada gerçekleşir; kapanışta SAT sinyali (close=110.0)
        _make_row("EREGL", "2024-03-05", 112.0, 114.0, 109.0, 110.0, action="SAT", atr14=1.0),
        # Gün 4: Taban kilitli açılış (O=H=L=99.0, prev_close=110'a göre -10%) -> satış ertelenmeli!
        _make_row("EREGL", "2024-03-06", 99.0, 99.0, 99.0, 99.0, action="BEKLE", atr14=1.0),
        # Gün 5: Normal açılış (95.0) -> satış burada gerçekleşir
        _make_row("EREGL", "2024-03-07", 95.0, 97.0, 94.0, 96.0, action="BEKLE", atr14=1.0),
    ]
    feats, sigs = _split_frames(rows)
    cfg = BacktestConfig(
        initial_capital=10_000.0,
        max_positions=1,
        commission_bps=0.0,
        slippage_bps=0.0,
        atr_stop_mult=20.0,  # Stop-loss araya girmesin, yalnızca taban kilitlenmesi test edilsin
        use_trailing_stop=False,
    )

    res = run_simulation(feats, sigs, cfg)

    assert len(res.trades) == 1
    tr = res.trades.iloc[0]
    assert tr["entry_date"] == "2024-03-05"
    assert tr["entry_price"] == pytest.approx(112.0)
    assert tr["exit_date"] == "2024-03-07"
    assert tr["exit_price"] == pytest.approx(95.0)
    assert any("alis_ertelendi_tavan_kilitli" in ev for ev in res.skipped_events)
    assert any("satis_ertelendi_taban_kilitli" in ev for ev in res.skipped_events)


def test_atr_stop_ve_trailing_stop_tetiklenmesi() -> None:
    """İz süren stop (trailing stop) kârı kilitler ve fiyat geri çekilince pozisyonu kapatır."""
    rows = [
        # Gün 1: AL sinyali
        _make_row("TUPRS", "2024-04-01", 99.0, 101.0, 98.0, 100.0, action="AL", atr14=2.0),
        # Gün 2: Giriş = 100.0, initial_stop = 100 - 2*2 = 96.0; close = 110.0 -> trail_stop = 110 - 2.5*2 = 105.0
        _make_row("TUPRS", "2024-04-02", 100.0, 111.0, 99.0, 110.0, action="BEKLE", atr14=2.0),
        # Gün 3: Gün içi low = 104.0 <= active_stop (105.0) -> trailing stop 105.0 seviyesinden dolmalı
        _make_row("TUPRS", "2024-04-03", 109.0, 110.0, 104.0, 106.0, action="BEKLE", atr14=2.0),
    ]
    feats, sigs = _split_frames(rows)
    cfg = BacktestConfig(
        initial_capital=10_000.0,
        max_positions=1,
        commission_bps=0.0,
        slippage_bps=0.0,
        atr_stop_mult=2.0,
        atr_trail_mult=2.5,
        use_trailing_stop=True,
    )

    res = run_simulation(feats, sigs, cfg)

    assert len(res.trades) == 1
    tr = res.trades.iloc[0]
    assert tr["exit_date"] == "2024-04-03"
    assert tr["exit_price"] == pytest.approx(105.0)
    assert tr["exit_reason"] == EXIT_ATR_TRAIL


def test_zaman_cikisi_max_holding_days() -> None:
    """SAT sinyali gelmese bile max_holding_days dolunca ertesi sabah açılışta çıkılır."""
    rows = [
        _make_row("BIMAS", "2024-05-01", 100.0, 101.0, 99.0, 100.0, action="AL", atr14=1.0),
        _make_row("BIMAS", "2024-05-02", 100.0, 102.0, 99.0, 101.0, action="BEKLE", atr14=1.0),  # gün 1
        _make_row("BIMAS", "2024-05-03", 101.0, 103.0, 100.0, 102.0, action="BEKLE", atr14=1.0), # gün 2 (H=2 doldu)
        _make_row("BIMAS", "2024-05-06", 103.0, 104.0, 102.0, 103.0, action="BEKLE", atr14=1.0), # sabah açılış çıkışı
    ]
    feats, sigs = _split_frames(rows)
    cfg = BacktestConfig(
        initial_capital=10_000.0,
        max_positions=1,
        commission_bps=0.0,
        slippage_bps=0.0,
        max_holding_days=2,
        atr_stop_mult=10.0,
        use_trailing_stop=False,
    )

    res = run_simulation(feats, sigs, cfg)

    assert len(res.trades) == 1
    tr = res.trades.iloc[0]
    assert tr["entry_date"] == "2024-05-02"
    assert tr["exit_date"] == "2024-05-06"
    assert tr["exit_price"] == pytest.approx(103.0)
    assert tr["exit_reason"] == EXIT_TIME


def test_kesme_ve_gelecek_bozma_sizinti_testi() -> None:
    """Look-ahead bias testi: T tarihinden sonraki fiyat/sinyal değişimi T gününe kadar
    olan equity eğrisini ve kapalı işlemleri kesinlikle etkilememelidir.
    """
    rows = [
        _make_row("ASELS", "2024-06-03", 100.0, 102.0, 99.0, 101.0, action="AL", atr14=1.0),
        _make_row("ASELS", "2024-06-04", 102.0, 105.0, 101.0, 104.0, action="BEKLE", atr14=1.0),
        _make_row("ASELS", "2024-06-05", 104.0, 107.0, 103.0, 106.0, action="SAT", atr14=1.0),
        _make_row("ASELS", "2024-06-06", 107.0, 108.0, 106.0, 107.0, action="BEKLE", atr14=1.0),
        # T = 2024-06-06 sonrası gelecek günler:
        _make_row("ASELS", "2024-06-07", 107.0, 110.0, 106.0, 109.0, action="AL", atr14=1.0),
        _make_row("ASELS", "2024-06-10", 109.0, 115.0, 108.0, 114.0, action="BEKLE", atr14=1.0),
    ]
    feats_full, sigs_full = _split_frames(rows)

    # Gelecek günleri (2024-06-07 ve 2024-06-10) aşırı bozalım
    feats_corrupt = feats_full.copy()
    sigs_corrupt = sigs_full.copy()
    feats_corrupt.loc[4:, ["open", "high", "low", "close"]] = 9999.0
    sigs_corrupt.loc[4:, "action"] = "SAT"

    cfg = BacktestConfig(initial_capital=50_000.0, max_positions=2)
    res_full = run_simulation(feats_full, sigs_full, cfg)
    res_corrupt = run_simulation(feats_corrupt, sigs_corrupt, cfg)

    # T = 2024-06-06 dahil ilk 4 günün equity eğrisi birebir özdeş olmalı
    pd.testing.assert_frame_equal(
        res_full.equity_curve.iloc[:4],
        res_corrupt.equity_curve.iloc[:4],
    )
    # 2024-06-06'da kapanan ilk işlem birebir özdeş olmalı
    pd.testing.assert_series_equal(
        res_full.trades.iloc[0],
        res_corrupt.trades.iloc[0],
    )