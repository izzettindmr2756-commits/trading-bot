# src/tradingbot/signals.py
"""Teknik skor v1.5 (saf çekirdek).

Ağ, disk (YAML/CSV), SQLite ve sistem saati yok. Aynı girdi, aynı çıktı.

Girdi : compute_features çıktısının tek satırı
        (close, ema20, ema50, rsi14, atr14, rel_volume, is_valid).
        dict ve pandas.Series satırı ikisi de çalışır.
Çıktı : TechnicalSignal. score her zaman [-1, +1] (veya geçersizse None);
        Faz 5'te S = wT*T + wN*N için doğrudan kullanılır.
        Satırda isteğe bağlı "invalid_reason" sütunu varsa (indicators üretir),
        geçersiz sinyalin gerekçesine eklenir.
Toplu : technical_signals(features_df) -> her satır için sinyal tablosu (Faz 3 bunu okur).

Formül özeti (H = swing_horizon_days):
    trend  = tanh((ema20 - ema50) / (trend_scale_atr * atr14))
    mom    = clip((rsi14 - 50) / rsi_half_range, -1, +1)
    rejim  = trend_yukari | trend_asagi | belirsiz  (close ve ema20, ema50'ye göre)
    B      = w*trend + (1-w)*mom      (w: trend rejimlerinde 0.60, belirsizde 0.35)
    E      = d*(close - ema20)/atr14, d = sign(B);  E_max = sqrt(H)
    phi    = 0 (E < 0)  veya  1 - 2*min(E/E_max, 1)
    v      = clip(log2(rel_volume), -1, +1);  phi < 0 ise v = max(v, 0)
    V      = 1 + vol_sens * phi * v
    D      = range_damp  (belirsiz rejim ve rel_volume < 1.0)  yoksa 1
    T      = clip(B * V * D, -1, +1)
    Giriş engeli: (close-ema20)/atr14 > E_max  veya  rsi14 > rsi_overbought
    Eylem  : T <= sell_th -> SAT;  T >= buy_th -> AL (engel yoksa);  aksi BEKLE
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Protocol

import pandas as pd

# --- Sabit adlar (eylemler, rejimler, gerekçe kodları) -----------------------
AL = "AL"
SAT = "SAT"
BEKLE = "BEKLE"

REGIME_UP = "trend_yukari"
REGIME_DOWN = "trend_asagi"
REGIME_MIXED = "belirsiz"
REGIME_UNKNOWN = "bilinmiyor"

R_INVALID = "warmup_veya_eksik_veri"
R_BLOCK_EXT = "giris_engeli_asiri_uzama"
R_BLOCK_RSI = "giris_engeli_rsi_asiri_alim"
R_BUY_BLOCKED = "al_esigi_asildi_ama_giris_engelli"
R_DAMPED = "belirsiz_rejim_hacim_zayif_skor_sonumlendi"
R_VOL_UP = "hacim_guveni_artiriyor"
R_VOL_DOWN = "hacim_guveni_azaltiyor"
R_MOM_STRONG = "momentum_guclu"
R_MOM_WEAK = "momentum_zayif"
R_ABOVE_BUY = "skor_al_esigi_ustunde"
R_BELOW_SELL = "skor_sat_esigi_altinda"
R_IN_BAND = "skor_bekle_bandinda"

# Yalnızca gerekçe etiketi için; skoru etkilemez.
_LABEL_STRONG = 0.5


class RowLike(Protocol):
    """dict veya pandas.Series gibi satır[anahtar] ile okunabilen her nesne."""

    def __getitem__(self, key: str) -> Any: ...


@dataclass(frozen=True)
class TechnicalParams:
    """Tüm eşik ve ağırlıklar burada; configs/baseline.yaml'dan beslenir."""

    swing_horizon_days: int = 10
    trend_scale_atr: float = 2.0
    rsi_half_range: float = 20.0
    w_trend_trend: float = 0.60  # trend rejimlerinde trend ağırlığı
    w_trend_range: float = 0.35  # belirsiz rejimde trend ağırlığı
    vol_sens: float = 0.25
    range_damp: float = 0.5
    range_min_rel_volume: float = 1.0
    rsi_overbought: float = 75.0
    buy_th: float = 0.40
    sell_th: float = 0.0
    entry_guard: bool = True

    def __post_init__(self) -> None:
        # Bozuk config başlangıçta yüksek sesle patlar; sinyal sessizce bozulmaz.
        if self.swing_horizon_days < 1:
            raise ValueError("swing_horizon_days >= 1 olmalı")
        if self.trend_scale_atr <= 0 or self.rsi_half_range <= 0:
            raise ValueError("trend_scale_atr ve rsi_half_range > 0 olmalı")
        for name in ("w_trend_trend", "w_trend_range", "vol_sens"):
            if not 0.0 <= getattr(self, name) <= 1.0:
                raise ValueError(f"{name} [0, 1] içinde olmalı")
        if not 0.0 < self.range_damp <= 1.0:
            raise ValueError("range_damp (0, 1] içinde olmalı")
        if not self.sell_th < self.buy_th:
            raise ValueError("sell_th < buy_th olmalı")


@dataclass(frozen=True)
class TechnicalSignal:
    score: float | None  # None: skor üretilemedi (veri geçersiz)
    action: str  # "AL" | "SAT" | "BEKLE"
    regime: str
    reasons: list[str]
    entry_blocked: bool = False  # True: yeni giriş yasak (Faz 5 decide() okur)
    components: dict[str, float] = field(default_factory=dict)


# --- Yardımcılar -------------------------------------------------------------
def _clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _finite(x: Any) -> float | None:
    """Sayıya çevir; None/NaN/inf/çevrilemeyen -> None."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _is_true(x: Any) -> bool:
    if x is None:
        return False
    if isinstance(x, float) and math.isnan(x):
        return False
    return bool(x)


def _invalid(row: RowLike) -> TechnicalSignal:
    """Güvenli başarısızlık. İlk gerekçe sabit; varsa nedeni ikinci olarak eklenir."""
    reasons = [R_INVALID]
    try:
        extra = row["invalid_reason"]
    except (KeyError, IndexError):  # sütun yok: sorun değil, isteğe bağlı
        extra = None
    if isinstance(extra, str) and extra:
        reasons.append(extra)
    return TechnicalSignal(
        score=None, action=BEKLE, regime=REGIME_UNKNOWN, reasons=reasons
    )


def _regime(close: float, ema20: float, ema50: float) -> str:
    if close > ema50 and ema20 > ema50:
        return REGIME_UP
    if close < ema50 and ema20 < ema50:
        return REGIME_DOWN
    return REGIME_MIXED


# --- Çekirdek ----------------------------------------------------------------
def technical_score(
    row: RowLike, params: TechnicalParams | None = None
) -> TechnicalSignal:
    """Tek satırdan teknik skor T, eylem ve gerekçe üretir.

    Veri geçersizse (is_valid False, NaN/inf, atr14 <= 0, rel_volume < 0,
    rsi14 [0, 100] dışı) score=None, action=BEKLE döner. Sessizce 0 atanmaz.
    Satırda sütun yoksa KeyError yükselir: bu veri değil, boru hattı hatasıdır.
    """
    p = params if params is not None else TechnicalParams()

    # 1) Kapı
    if not _is_true(row["is_valid"]):
        return _invalid(row)
    close = _finite(row["close"])
    ema20 = _finite(row["ema20"])
    ema50 = _finite(row["ema50"])
    rsi = _finite(row["rsi14"])
    atr = _finite(row["atr14"])
    rel_vol = _finite(row["rel_volume"])
    if (
        close is None
        or ema20 is None
        or ema50 is None
        or rsi is None
        or atr is None
        or rel_vol is None
    ):
        return _invalid(row)
    if atr <= 0 or rel_vol < 0 or not 0.0 <= rsi <= 100.0:
        return _invalid(row)

    # 2) Trend ve momentum
    trend = math.tanh((ema20 - ema50) / (p.trend_scale_atr * atr))
    mom = _clip((rsi - 50.0) / p.rsi_half_range, -1.0, 1.0)

    # 3) Rejim ve taban skor
    regime = _regime(close, ema20, ema50)
    w_trend = p.w_trend_range if regime == REGIME_MIXED else p.w_trend_trend
    base = w_trend * trend + (1.0 - w_trend) * mom

    # 4) Hacim çarpanı (B == 0 ise çarpan 1: hacim tek başına sinyal üretmez)
    e_max = math.sqrt(p.swing_horizon_days)
    ext_long = (close - ema20) / atr
    vol_mult = 1.0
    phase = 0.0
    if base != 0.0:
        direction = 1.0 if base > 0 else -1.0
        ext = direction * ext_long
        phase = 0.0 if ext < 0 else 1.0 - 2.0 * min(ext / e_max, 1.0)
        # rel_volume = 0 (hacimsiz gün) log2'yi patlatmasın: 0.5 altı zaten -1'e kırpılır
        v = _clip(math.log2(max(rel_vol, 0.5)), -1.0, 1.0)
        if phase < 0:
            v = max(v, 0.0)
        vol_mult = 1.0 + p.vol_sens * phase * v

    # 5) Belirsiz rejimde hacim onayı yoksa sönümle (işaret korunur)
    damped = regime == REGIME_MIXED and rel_vol < p.range_min_rel_volume
    damp = p.range_damp if damped else 1.0

    score = _clip(base * vol_mult * damp, -1.0, 1.0)

    # 6) Yeni giriş engeli (skoru değiştirmez; açık pozisyonu sattırmaz)
    block_ext = p.entry_guard and ext_long > e_max
    block_rsi = p.entry_guard and rsi > p.rsi_overbought
    entry_blocked = block_ext or block_rsi

    # 7) Eylem
    reasons: list[str] = [f"rejim_{regime}"]
    if mom >= _LABEL_STRONG:
        reasons.append(R_MOM_STRONG)
    elif mom <= -_LABEL_STRONG:
        reasons.append(R_MOM_WEAK)
    if vol_mult > 1.0:
        reasons.append(R_VOL_UP)
    elif vol_mult < 1.0:
        reasons.append(R_VOL_DOWN)
    if damped and p.range_damp < 1.0:
        reasons.append(R_DAMPED)

    if score <= p.sell_th:
        action = SAT
        reasons.append(R_BELOW_SELL)
    elif score >= p.buy_th:
        if entry_blocked:
            action = BEKLE
            reasons.append(R_BUY_BLOCKED)
        else:
            action = AL
            reasons.append(R_ABOVE_BUY)
    else:
        action = BEKLE
        reasons.append(R_IN_BAND)
    if block_ext:
        reasons.append(R_BLOCK_EXT)
    if block_rsi:
        reasons.append(R_BLOCK_RSI)

    components = {
        "trend": trend,
        "mom": mom,
        "w_trend": w_trend,
        "base": base,
        "ext_atr": ext_long,
        "e_max": e_max,
        "phase": phase,
        "vol_mult": vol_mult,
        "damp": damp,
    }
    return TechnicalSignal(
        score=score,
        action=action,
        regime=regime,
        reasons=reasons,
        entry_blocked=entry_blocked,
        components=components,
    )


def technical_signals(
    features: pd.DataFrame, params: TechnicalParams | None = None
) -> pd.DataFrame:
    """compute_features çıktısının her satırı için sinyal tablosu (saf).

    Sütunlar: [symbol, trade_date (varsa)], score (geçersizse NaN), action,
    regime, entry_blocked, reasons ("|" ile birleşik). İndeks girdiyle aynıdır.
    Satırlar birbirinden bağımsız hesaplanır: portföy durumu burada yok.
    """
    p = params if params is not None else TechnicalParams()
    sigs = [technical_score(rec, p) for rec in features.to_dict("records")]
    out = pd.DataFrame(
        {
            "score": [math.nan if sg.score is None else sg.score for sg in sigs],
            "action": [sg.action for sg in sigs],
            "regime": [sg.regime for sg in sigs],
            "entry_blocked": [sg.entry_blocked for sg in sigs],
            "reasons": ["|".join(sg.reasons) for sg in sigs],
        },
        index=features.index,
    )
    lead = [c for c in ("symbol", "trade_date") if c in features.columns]
    for pos, col in enumerate(lead):
        out.insert(pos, col, features[col])
    return out