"""Birleşik karar (SAF). ``S = clip(w_t*T + w_n*N, -1, +1)``.

Tasarım notu (plan: S = wT*T + wN*N): ``w_t`` 1'de sabit tutulur, toplam 1'e normalize EDİLMEZ.
Normalize edilseydi haber olmayan günlerde (N=0, çoğu gün) S = (1-w_n)*T olur, teknik skor
sessizce küçülür ve eşiğe daha az ulaşırdı; "haber katkısı" ile "eşiğin fiilen yükselmesi"
birbirine karışırdı. ``w_n = 0`` durumu yalnızca-teknik ile birebir aynı olmalıdır (regresyon testi).

Güvenli davranış (değişmez kural 4): veri/model hatasında BEKLE + neden.
BEKLE açık pozisyonu kapatmaz; çıkışı yalnızca SAT ve simülatörün stopları yapar.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from tradingbot.news.aggregate import (
    STATUS_ERROR,
    STATUS_NO_COVERAGE,
    STATUS_OK,
    STATUS_OK_NO_NEWS,
    NewsState,
)

AL, SAT, BEKLE = "AL", "SAT", "BEKLE"


@dataclass(frozen=True)
class CombinedParams:
    w_t: float = 1.0
    w_n: float = 0.0
    buy_th: float = 0.32       # entry_v3 ile aynı
    sell_th: float = 0.0
    use_entry_guard: bool = True
    version: str = "combined_v1"


@dataclass(frozen=True)
class Signal:
    action: str
    score: float | None
    t: float | None
    n: float | None
    reasons: tuple[str, ...]
    data_quality: str
    version: str


def _bad(x: float | None) -> bool:
    return x is None or not math.isfinite(x)


def decide(
    t: float | None,
    news: NewsState | None,
    params: CombinedParams,
    tech_valid: bool = True,
    entry_blocked: bool = False,
    data_ok: bool = True,
) -> Signal:
    """``t``: teknik skor, ``entry_blocked``: Faz 2 giriş engeli (aşırı uzama / RSI>75)."""
    v = params.version
    uses_tech = params.w_t != 0
    uses_news = params.w_n != 0

    if not data_ok:
        return Signal(BEKLE, None, t, None, ("fiyat verisi eksik/eski",), "veri_yok", v)
    if uses_tech and (not tech_valid or _bad(t)):
        return Signal(BEKLE, None, t, None, ("teknik gösterge geçersiz (ısınma/veri kırılması)",), "teknik_gecersiz", v)

    t_val = float(t) if (uses_tech and not _bad(t)) else 0.0

    n_val = 0.0
    quality = "tam"
    reasons: list[str] = []
    if uses_news:
        if news is None or news.status in (STATUS_NO_COVERAGE, STATUS_ERROR):
            why = "haber verisi yok" if news is None else news.reason
            # Teknik kanıt tek başına çıkış diyorsa risk azaltıcı SAT'a izin verilir.
            if uses_tech and t_val <= params.sell_th and params.w_t > 0:
                return Signal(SAT, t_val, t_val, None,
                              (f"teknik çıkış (T={t_val:+.2f}); haber güvenilmez: {why}",), "haber_yok", v)
            return Signal(BEKLE, None, t, None, (f"haber güvenilmez: {why}",), "haber_yok", v)
        n_val = news.n
        if news.status == STATUS_OK_NO_NEWS:
            quality = "haber_yok_kapsam_tam"
        reasons.append(f"N={n_val:+.2f} ({news.reason})")

    s = max(-1.0, min(1.0, params.w_t * t_val + params.w_n * n_val))
    reasons.insert(0, f"S={s:+.2f} = {params.w_t:g}*T({t_val:+.2f}) + {params.w_n:g}*N({n_val:+.2f})")

    if s >= params.buy_th:
        if params.use_entry_guard and uses_tech and entry_blocked:
            reasons.append("giriş engeli (aşırı uzama/RSI), AL iptal")
            return Signal(BEKLE, s, t_val, n_val, tuple(reasons), quality, v)
        reasons.append(f"S >= {params.buy_th:g}")
        return Signal(AL, s, t_val, n_val, tuple(reasons), quality, v)
    if s <= params.sell_th:
        reasons.append(f"S <= {params.sell_th:g}")
        return Signal(SAT, s, t_val, n_val, tuple(reasons), quality, v)
    reasons.append("eşikler arasında")
    return Signal(BEKLE, s, t_val, n_val, tuple(reasons), quality, v)
