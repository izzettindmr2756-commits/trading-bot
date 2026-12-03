# tests/test_config_splits.py
"""Config doğrulayıcı ve zaman bölme kilidi birim testleri (Faz 3)."""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from tradingbot.backtest.splits import get_split_bounds, slice_by_split
from tradingbot.config import ConfigError, SplitConfig, load_config


def _sample_splits() -> SplitConfig:
    return SplitConfig(
        dev_start=date(2020, 1, 2),
        dev_end=date(2023, 12, 29),
        val_start=date(2024, 1, 2),
        val_end=date(2025, 6, 30),
        test_start=date(2025, 7, 1),
        test_end=date(2026, 12, 31),
    )


def test_baseline_yaml_yuklenir_ve_hash_deterministiktir() -> None:
    cfg1 = load_config("configs/baseline.yaml")
    cfg2 = load_config("configs/baseline.yaml")

    assert cfg1 == cfg2
    assert cfg1.config_hash() == cfg2.config_hash()
    assert len(cfg1.config_hash()) == 16
    assert cfg1.backtest.commission_rate == pytest.approx(0.0010)
    assert cfg1.backtest.slippage_rate == pytest.approx(0.0005)
    assert cfg1.backtest.max_holding_days == 10


def test_bozuk_yaml_config_error_firlatir(tmp_path: Path) -> None:
    bad_yaml = tmp_path / "broken.yaml"
    bad_yaml.write_text("universe:\n  symbols: [ASELS\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="YAML okuma/sözdizimi hatası"):
        load_config(bad_yaml)


def test_ortusen_bolme_tarihleri_reddedilir() -> None:
    with pytest.raises(ConfigError, match="dev_end < val_start"):
        SplitConfig(
            dev_start=date(2020, 1, 2),
            dev_end=date(2024, 1, 5),  # val_start sonrası -> örtüşme!
            val_start=date(2024, 1, 2),
            val_end=date(2025, 6, 30),
            test_start=date(2025, 7, 1),
            test_end=date(2026, 12, 31),
        )


def test_swing_vadesi_ve_max_holding_uyumsuzlugu_reddedilir(tmp_path: Path) -> None:
    cfg = load_config("configs/baseline.yaml")
    assert cfg.signals.swing_horizon_days == cfg.backtest.max_holding_days

    # YAML kopyalayıp max_holding_days değerini bozalım
    text = Path("configs/baseline.yaml").read_text(encoding="utf-8")
    broken_text = text.replace("max_holding_days: 10", "max_holding_days: 5")
    bad_cfg = tmp_path / "mismatch.yaml"
    bad_cfg.write_text(broken_text, encoding="utf-8")

    with pytest.raises(ConfigError, match="eşleşmeli"):
        load_config(bad_cfg)


def test_test_bolmesi_kilidi_ve_loglama(caplog: pytest.LogCaptureFixture) -> None:
    splits = _sample_splits()

    # final=False (varsayılan) ile erişim yasak
    with pytest.raises(PermissionError, match="kilitlidir"):
        get_split_bounds(splits, "test")

    # final=True ile açılır ve uyarı loglanır
    with caplog.at_level(logging.WARNING):
        start_d, end_d = get_split_bounds(splits, "test", final=True)

    assert (start_d, end_d) == (date(2025, 7, 1), date(2026, 12, 31))
    assert any("TEST BÖLMESİ AÇILDI" in rec.message for rec in caplog.records)


def test_slice_by_split_sinirlari_dogru_keser() -> None:
    splits = _sample_splits()
    df = pd.DataFrame(
        {
            "trade_date": [
                "2023-12-29",  # dev son günü
                "2024-01-02",  # val ilk günü
                "2025-06-30",  # val son günü
                "2025-07-01",  # test ilk günü
            ],
            "close": [10.0, 11.0, 12.0, 13.0],
        }
    )

    dev_df = slice_by_split(df, splits, "dev")
    val_df = slice_by_split(df, splits, "val")

    assert dev_df["trade_date"].tolist() == ["2023-12-29"]
    assert val_df["trade_date"].tolist() == ["2024-01-02", "2025-06-30"]

    with pytest.raises(PermissionError):
        slice_by_split(df, splits, "test")