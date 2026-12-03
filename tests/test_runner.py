# tests/test_runner.py
"""Uçtan uca deney çalıştırıcı ve deterministik çıktı üretici entegrasyon testleri (Faz 3)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

from tradingbot.backtest.runner import build_run_id, run_backtest_experiment
from tradingbot.config import UniverseConfig, load_config


def _sample_market_and_signals() -> tuple[pd.DataFrame, pd.DataFrame]:
    """dev (2023), val (2024) ve evren dışı hisse içeren örnek veri seti."""
    rows = [
        # dev dönemi - evren içi (ASELS)
        {"symbol": "ASELS", "trade_date": "2023-12-26", "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "atr14": 1.0, "is_valid": True, "tradable": True, "action": "AL"},
        {"symbol": "ASELS", "trade_date": "2023-12-27", "open": 101.0, "high": 106.0, "low": 100.0, "close": 105.0, "atr14": 1.0, "is_valid": True, "tradable": True, "action": "SAT"},
        {"symbol": "ASELS", "trade_date": "2023-12-28", "open": 106.0, "high": 108.0, "low": 105.0, "close": 107.0, "atr14": 1.0, "is_valid": True, "tradable": True, "action": "BEKLE"},
        # dev dönemi - evren dışı hisse (XYZ) -> filtrelenmeli!
        {"symbol": "XYZ", "trade_date": "2023-12-26", "open": 50.0, "high": 52.0, "low": 49.0, "close": 51.0, "atr14": 1.0, "is_valid": True, "tradable": True, "action": "AL"},
        {"symbol": "XYZ", "trade_date": "2023-12-27", "open": 51.0, "high": 55.0, "low": 50.0, "close": 54.0, "atr14": 1.0, "is_valid": True, "tradable": True, "action": "BEKLE"},
        {"symbol": "XYZ", "trade_date": "2023-12-28", "open": 54.0, "high": 56.0, "low": 53.0, "close": 55.0, "atr14": 1.0, "is_valid": True, "tradable": True, "action": "BEKLE"},
        # val dönemi - evren içi (ASELS) -> dev koşusuna karışmamalı!
        {"symbol": "ASELS", "trade_date": "2024-01-03", "open": 110.0, "high": 115.0, "low": 109.0, "close": 114.0, "atr14": 1.0, "is_valid": True, "tradable": True, "action": "AL"},
        {"symbol": "ASELS", "trade_date": "2024-01-04", "open": 114.0, "high": 118.0, "low": 113.0, "close": 117.0, "atr14": 1.0, "is_valid": True, "tradable": True, "action": "BEKLE"},
    ]
    df = pd.DataFrame(rows)
    feats = df.drop(columns=["action"])
    sigs = df[["symbol", "trade_date", "action"]]
    return feats, sigs


def test_deney_calistirici_cikti_dosyalarini_uretiyor_ve_evreni_filtreliyor(tmp_path: Path) -> None:
    base_cfg = load_config("configs/baseline.yaml")
    cfg = replace(base_cfg, universe=UniverseConfig(symbols=("ASELS",)))
    feats, sigs = _sample_market_and_signals()

    artifacts = run_backtest_experiment(
        feats,
        sigs,
        cfg,
        split_name="dev",
        results_root=tmp_path,
        tag="smoke",
    )

    expected_run_id = build_run_id(cfg, "dev", tag="smoke")
    assert artifacts.run_id == expected_run_id
    assert artifacts.output_dir == tmp_path / expected_run_id

    # 4 deterministik çıktı dosyası diskte oluşmuş olmalı
    summary_path = artifacts.output_dir / "summary.json"
    eq_path = artifacts.output_dir / "equity_curve.csv"
    trades_path = artifacts.output_dir / "trades.csv"
    snap_path = artifacts.output_dir / "config_snapshot.yaml"

    assert summary_path.is_file()
    assert eq_path.is_file()
    assert trades_path.is_file()
    assert snap_path.is_file()

    # Evren dışı XYZ ve val dönemi tarihleri dışlanmış olmalı
    trades_df = pd.read_csv(trades_path)
    assert set(trades_df["symbol"]) == {"ASELS"}
    assert len(trades_df) == 1

    eq_df = pd.read_csv(eq_path)
    assert eq_df["trade_date"].tolist() == ["2023-12-26", "2023-12-27", "2023-12-28"]
    assert "benchmark_equity" in eq_df.columns

    # Zararsız seri (profit_factor=inf) geçerli JSON olarak kaydedilmiş olmalı
    raw_json = summary_path.read_text(encoding="utf-8")
    parsed = json.loads(raw_json)
    assert parsed["config_hash"] == cfg.config_hash()
    assert parsed["split"]["name"] == "dev"
    assert parsed["net_metrics"]["profit_factor"] == "Infinity"


def test_test_bolmesi_kilidi_runner_seviyesinde_korunur(tmp_path: Path) -> None:
    cfg = load_config("configs/baseline.yaml")
    feats, sigs = _sample_market_and_signals()

    with pytest.raises(PermissionError, match="kilitlidir"):
        run_backtest_experiment(
            feats,
            sigs,
            cfg,
            split_name="test",
            final=False,
            results_root=tmp_path,
        )

    # Hata fırlatıldığında results altında hiçbir klasör yaratılmamış olmalı
    assert list(tmp_path.iterdir()) == []


def test_ayni_girdi_ve_config_deterministik_sonuc_uretir(tmp_path: Path) -> None:
    base_cfg = load_config("configs/baseline.yaml")
    cfg = replace(base_cfg, universe=UniverseConfig(symbols=("ASELS",)))
    feats, sigs = _sample_market_and_signals()

    art1 = run_backtest_experiment(
        feats, sigs, cfg, split_name="dev", results_root=tmp_path / "run1"
    )
    art2 = run_backtest_experiment(
        feats, sigs, cfg, split_name="dev", results_root=tmp_path / "run2"
    )

    assert art1.config_hash == art2.config_hash
    assert art1.net_summary == art2.net_summary
    assert art1.gross_summary == art2.gross_summary
    pd.testing.assert_frame_equal(
        art1.simulation.equity_curve,
        art2.simulation.equity_curve,
    )
    pd.testing.assert_frame_equal(
        art1.simulation.trades,
        art2.simulation.trades,
    )