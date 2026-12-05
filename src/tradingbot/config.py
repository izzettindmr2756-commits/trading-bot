# src/tradingbot/config.py
"""Yapılandırma okuyucu ve doğrulayıcı (YAML -> Değişmez Dataclass Ağacı).

Kurallar:
- Bozuk, eksik veya tutarsız config başlangıçta yüksek sesle ConfigError fırlatır;
  sessizce varsayılan değere düşmez.
- Çekirdek modüller (indicators, signals, simulator, metrics, splits) bu dosyayı
  import ETMEZ; yalnızca burada üretilen dataclass nesnelerini parametre olarak alır.
- Deney tekrarlanabilirliği için YAML içeriğinin deterministik SHA-256 özeti üretilir.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml

from tradingbot.indicators import IndicatorParams
from tradingbot.signals import TechnicalParams

VALID_EXECUTION_TIMINGS = ("next_open",)


class ConfigError(ValueError):
    """Yapılandırma dosyası okuma veya doğrulama hatası."""


def _parse_iso_date(val: Any, field_name: str) -> date:
    # datetime, date'in alt sınıfıdır; saat bilgisi sızmasın diye önce reddedilir.
    if isinstance(val, datetime):
        raise ConfigError(f"{field_name} saat içermemeli, 'YYYY-MM-DD' olmalı (gelen: {val!r})")
    if isinstance(val, date):
        return val
    if not isinstance(val, str):
        raise ConfigError(f"{field_name} 'YYYY-MM-DD' biçiminde metin olmalı (gelen: {val!r})")
    try:
        return date.fromisoformat(val.strip())
    except ValueError as exc:
        raise ConfigError(f"{field_name} geçersiz tarih: {val!r}") from exc


def _reject_unknown_keys(section: dict[str, Any], allowed: set[str], section_name: str) -> None:
    unknown = set(section.keys()) - allowed
    if unknown:
        raise ConfigError(
            f"[{section_name}] bilinmeyen yapılandırma anahtarları: {sorted(unknown)}"
        )


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


@dataclass(frozen=True)
class UniverseConfig:
    symbols: tuple[str, ...] = ("ASELS", "THYAO", "EREGL", "TUPRS", "BIMAS")
    source: str = "yfinance"

    def __post_init__(self) -> None:
        if not self.symbols:
            raise ConfigError("universe.symbols boş olamaz")
        cleaned = tuple(s.strip().upper() for s in self.symbols if isinstance(s, str) and s.strip())
        if len(cleaned) != len(self.symbols) or len(set(cleaned)) != len(cleaned):
            raise ConfigError("universe.symbols tekrarsız ve geçerli sembol adları içermeli")
        object.__setattr__(self, "symbols", cleaned)
        if not isinstance(self.source, str) or not self.source.strip():
            raise ConfigError("universe.source boş olamaz")


@dataclass(frozen=True)
class SplitConfig:
    """Geliştirme (dev), doğrulama (val) ve dokunulmamış test (test) tarih aralıkları."""

    dev_start: date
    dev_end: date
    val_start: date
    val_end: date
    test_start: date
    test_end: date

    def __post_init__(self) -> None:
        object.__setattr__(self, "dev_start", _parse_iso_date(self.dev_start, "dev_start"))
        object.__setattr__(self, "dev_end", _parse_iso_date(self.dev_end, "dev_end"))
        object.__setattr__(self, "val_start", _parse_iso_date(self.val_start, "val_start"))
        object.__setattr__(self, "val_end", _parse_iso_date(self.val_end, "val_end"))
        object.__setattr__(self, "test_start", _parse_iso_date(self.test_start, "test_start"))
        object.__setattr__(self, "test_end", _parse_iso_date(self.test_end, "test_end"))

        if not (self.dev_start < self.dev_end):
            raise ConfigError("dev_start < dev_end olmalı")
        if not (self.dev_end < self.val_start):
            raise ConfigError("dev_end < val_start olmalı (bölme aralıkları örtüşemez)")
        if not (self.val_start < self.val_end):
            raise ConfigError("val_start < val_end olmalı")
        if not (self.val_end < self.test_start):
            raise ConfigError("val_end < test_start olmalı (bölme aralıkları örtüşemez)")
        if not (self.test_start < self.test_end):
            raise ConfigError("test_start < test_end olmalı")


@dataclass(frozen=True)
class BacktestConfig:
    """Portföy simülatörü ve performans metrikleri parametreleri."""

    initial_capital: float = 100_000.0
    max_positions: int = 5
    execution_timing: str = "next_open"
    commission_bps: float = 10.0       # 10 bps = 0.0010 (%0.10)
    slippage_bps: float = 5.0          # 5 bps = 0.0005 (%0.05)
    max_holding_days: int = 10         # H=10 swing vadesi
    atr_stop_mult: float = 2.0
    atr_trail_mult: float = 2.5
    use_trailing_stop: bool = True
    bist_daily_limit: float = 0.10
    limit_lock_tol: float = 0.005
    risk_free_rate_annual: float = 0.40
    trading_days_per_year: int = 252
    earn_idle_cash_yield: bool = False
    idle_cash_rate_annual: float | None = None

    def __post_init__(self) -> None:
        if not math.isfinite(self.initial_capital) or self.initial_capital <= 0:
            raise ConfigError("initial_capital > 0 olmalı")
        if not _is_strict_int(self.max_positions) or self.max_positions < 1:
            raise ConfigError("max_positions >= 1 tam sayı olmalı")
        if self.execution_timing not in VALID_EXECUTION_TIMINGS:
            raise ConfigError(
                f"execution_timing {VALID_EXECUTION_TIMINGS} içinde olmalı (gelen: {self.execution_timing!r})"
            )
        if not math.isfinite(self.commission_bps) or self.commission_bps < 0:
            raise ConfigError("commission_bps >= 0 olmalı")
        if not math.isfinite(self.slippage_bps) or self.slippage_bps < 0:
            raise ConfigError("slippage_bps >= 0 olmalı")
        if not _is_strict_int(self.max_holding_days) or self.max_holding_days < 1:
            raise ConfigError("max_holding_days >= 1 tam sayı olmalı")
        if not math.isfinite(self.atr_stop_mult) or self.atr_stop_mult <= 0:
            raise ConfigError("atr_stop_mult > 0 olmalı")
        if not math.isfinite(self.atr_trail_mult) or self.atr_trail_mult <= 0:
            raise ConfigError("atr_trail_mult > 0 olmalı")
        if not isinstance(self.use_trailing_stop, bool):
            raise ConfigError("use_trailing_stop bool olmalı")
        if not (0.0 < self.bist_daily_limit <= 1.0):
            raise ConfigError("bist_daily_limit (0, 1] aralığında olmalı")
        if not (0.0 <= self.limit_lock_tol < self.bist_daily_limit):
            raise ConfigError("limit_lock_tol [0, bist_daily_limit) aralığında olmalı")
        if not math.isfinite(self.risk_free_rate_annual) or self.risk_free_rate_annual < 0:
            raise ConfigError("risk_free_rate_annual >= 0 olmalı")
        if not _is_strict_int(self.trading_days_per_year) or self.trading_days_per_year < 1:
            raise ConfigError("trading_days_per_year >= 1 tam sayı olmalı")
        if not isinstance(self.earn_idle_cash_yield, bool):
            raise ConfigError("earn_idle_cash_yield bool olmalı")
        if self.idle_cash_rate_annual is not None:
            if (
                isinstance(self.idle_cash_rate_annual, bool)
                or not math.isfinite(self.idle_cash_rate_annual)
                or self.idle_cash_rate_annual < 0
            ):
                raise ConfigError("idle_cash_rate_annual None veya >= 0 sayı olmalı")

    @property
    def commission_rate(self) -> float:
        """Ondalık tek yön komisyon oranı (örn. 10 bps -> 0.0010)."""
        return self.commission_bps / 10_000.0

    @property
    def slippage_rate(self) -> float:
        """Ondalık tek yön kayma oranı (örn. 5 bps -> 0.0005)."""
        return self.slippage_bps / 10_000.0

    @property
    def effective_idle_cash_rate_annual(self) -> float:
        """Boşta nakit getirisi aktifse yıllık nakit faiz oranını, kapalıysa 0.0 döndürür."""
        if not self.earn_idle_cash_yield:
            return 0.0
        if self.idle_cash_rate_annual is not None:
            return float(self.idle_cash_rate_annual)
        return float(self.risk_free_rate_annual)


@dataclass(frozen=True)
class AppConfig:
    """Tüm alt yapılandırmaları birleştiren kök nesne."""

    universe: UniverseConfig
    splits: SplitConfig
    indicators: IndicatorParams = field(default_factory=IndicatorParams)
    signals: TechnicalParams = field(default_factory=TechnicalParams)
    backtest: BacktestConfig = field(default_factory=BacktestConfig)

    def __post_init__(self) -> None:
        if self.signals.swing_horizon_days != self.backtest.max_holding_days:
            raise ConfigError(
                f"signals.swing_horizon_days ({self.signals.swing_horizon_days}) ile "
                f"backtest.max_holding_days ({self.backtest.max_holding_days}) eşleşmeli"
            )

    def config_hash(self) -> str:
        """Deney kaydı için deterministik 16 karakterlik SHA-256 özeti."""
        raw = asdict(self)
        for k, v in raw["splits"].items():
            if isinstance(v, date):
                raw["splits"][k] = v.isoformat()
        raw["universe"]["symbols"] = list(raw["universe"]["symbols"])
        canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def load_config(path: str | Path = "configs/baseline.yaml") -> AppConfig:
    """YAML yapılandırma dosyasını okur, şemayı ve kısıtları doğrular."""
    cfg_path = Path(path)
    if not cfg_path.is_file():
        raise ConfigError(f"Yapılandırma dosyası bulunamadı: {cfg_path}")

    try:
        with cfg_path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"YAML okuma/sözdizimi hatası ({cfg_path}): {exc}") from exc

    if not isinstance(data, dict):
        raise ConfigError("YAML kök yapısı sözlük (mapping) olmalı")

    required_sections = {"universe", "splits", "indicators", "signals", "backtest"}
    missing = required_sections - set(data.keys())
    if missing:
        raise ConfigError(f"Eksik yapılandırma bölümleri: {sorted(missing)}")
    _reject_unknown_keys(data, required_sections, "root")

    for sec in required_sections:
        if not isinstance(data[sec], dict):
            raise ConfigError(f"[{sec}] bölümü sözlük (mapping) olmalı")

    universe_raw = dict(data["universe"])
    _reject_unknown_keys(universe_raw, {"symbols", "source"}, "universe")
    if "symbols" in universe_raw and isinstance(universe_raw["symbols"], list):
        universe_raw["symbols"] = tuple(universe_raw["symbols"])

    splits_raw = dict(data["splits"])
    _reject_unknown_keys(
        splits_raw,
        {"dev_start", "dev_end", "val_start", "val_end", "test_start", "test_end"},
        "splits",
    )

    ind_allowed = set(IndicatorParams.__dataclass_fields__.keys())
    _reject_unknown_keys(data["indicators"], ind_allowed, "indicators")

    sig_allowed = set(TechnicalParams.__dataclass_fields__.keys())
    _reject_unknown_keys(data["signals"], sig_allowed, "signals")

    bt_allowed = set(BacktestConfig.__dataclass_fields__.keys())
    _reject_unknown_keys(data["backtest"], bt_allowed, "backtest")

    try:
        return AppConfig(
            universe=UniverseConfig(**universe_raw),
            splits=SplitConfig(**splits_raw),
            indicators=IndicatorParams(**data["indicators"]),
            signals=TechnicalParams(**data["signals"]),
            backtest=BacktestConfig(**data["backtest"]),
        )
    except ConfigError:
        raise
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"Yapılandırma doğrulama hatası: {exc}") from exc