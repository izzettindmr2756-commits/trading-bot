"""Haber skorunu güne toplama (SAF: ağ, disk, saat yok).

Kural: yalnızca ``signal_date <= as_of`` olan bildirimler kullanılır (gelecek sızıntısı yok).
Yaş, takvim günü değil İŞLEM GÜNÜ olarak ölçülür (``trading_days`` verideki mum günleridir).

Üç durum ayrılır (DEVLOG Faz 5 planı: "haber yok" ile "veri yok" aynı şey değildir):
  * ``ok``          : pencerede güvenilir haber var, N hesaplandı.
  * ``ok_no_news``  : kapsam tam ama pencerede haber yok. N=0 meşrudur, nedeni yazılır.
  * ``no_coverage`` : kapsam yok / ölçülemedi (fetch_log OK değil). N bilinmiyor.
  * ``error``       : bozuk girdi (olasılık [0,1] dışı, NaN vb.). Sessizce atlanmaz.
"""
from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from typing import Iterable, Sequence

STATUS_OK = "ok"
STATUS_OK_NO_NEWS = "ok_no_news"
STATUS_NO_COVERAGE = "no_coverage"
STATUS_ERROR = "error"


@dataclass(frozen=True)
class NewsItem:
    """Tek bir bildirimin tek bir hisse için skoru (news_symbol x sentiment_result)."""

    signal_date: date
    p_pos: float
    p_neg: float
    category: str | None = None


@dataclass(frozen=True)
class NewsState:
    n: float
    status: str
    n_items: int
    reason: str


def _valid_prob(p: float) -> bool:
    return isinstance(p, (int, float)) and math.isfinite(p) and 0.0 <= p <= 1.0


def aggregate_news(
    items: Iterable[NewsItem],
    as_of: date,
    trading_days: Sequence[date],
    half_life: float,
    window: int = 10,
    conf_min: float = 0.70,
    exclude_categories: Sequence[str] = (),
    covered: bool = True,
) -> NewsState:
    """``N in [-1, +1]`` üretir: ``tanh(sum(0.5**(yaş/yarı_ömür) * (p_pos - p_neg)))``.

    ``tanh`` sabit parametrelidir, tüm seri üzerinden normalizasyon yoktur.
    ``conf_min``: model ikili (nötr sınıfı yok) olduğu için düşük güvenli tahminler (max(p) < conf_min)
    sayılmaz. Değer Faz 4'te kilitlenen 0.70 ile aynıdır, ayarlanmaz.
    """
    if not (half_life > 0 and math.isfinite(half_life)):
        return NewsState(0.0, STATUS_ERROR, 0, f"geçersiz yarı ömür: {half_life}")
    if window < 0:
        return NewsState(0.0, STATUS_ERROR, 0, f"geçersiz pencere: {window}")
    if not covered:
        return NewsState(0.0, STATUS_NO_COVERAGE, 0, "haber kapsamı yok/ölçülemedi (fetch_log OK değil)")

    days = list(trading_days)
    as_of_pos = bisect_right(days, as_of)  # as_of dahil işlem günü sayısı
    excluded = set(exclude_categories)

    raw = 0.0
    used = 0
    for it in items:
        if not (_valid_prob(it.p_pos) and _valid_prob(it.p_neg)):
            return NewsState(0.0, STATUS_ERROR, 0, "bozuk duygu olasılığı (NaN/aralık dışı)")
        if it.signal_date > as_of:
            continue  # gelecek: sızıntı yok
        if it.category is not None and it.category in excluded:
            continue
        if max(it.p_pos, it.p_neg) < conf_min:
            continue
        age = as_of_pos - bisect_right(days, it.signal_date)  # işlem günü cinsinden yaş
        if age < 0 or age > window:
            continue
        raw += 0.5 ** (age / half_life) * (it.p_pos - it.p_neg)
        used += 1

    if used == 0:
        return NewsState(0.0, STATUS_OK_NO_NEWS, 0, f"son {window} işlem gününde güvenilir haber yok (kapsam tam)")
    return NewsState(math.tanh(raw), STATUS_OK, used, f"{used} haber, ham toplam {raw:+.3f}")
