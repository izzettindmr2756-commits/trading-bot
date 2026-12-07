import math
from datetime import date, timedelta

import pytest

from tradingbot.news.aggregate import (
    STATUS_ERROR, STATUS_NO_COVERAGE, STATUS_OK, STATUS_OK_NO_NEWS, NewsItem, aggregate_news,
)


def _days(start=date(2025, 3, 3), n=20):
    d, out = start, []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


DAYS = _days()
T = DAYS[10]


def test_el_hesabi_ornegi():
    # yarı ömür 2: T'de s=-0.8 (ağırlık 1), T-2'de s=+0.6 (ağırlık 0.5) -> tanh(-0.5)
    items = [NewsItem(DAYS[10], 0.1, 0.9), NewsItem(DAYS[8], 0.8, 0.2)]
    st = aggregate_news(items, T, DAYS, half_life=2)
    assert st.status == STATUS_OK and st.n_items == 2
    assert st.n == pytest.approx(math.tanh(-0.5), abs=1e-9)


def test_kesme_testi_gelecek_haber_sonucu_degistirmez():
    past = [NewsItem(DAYS[9], 0.9, 0.1)]
    a = aggregate_news(past, T, DAYS, 2)
    b = aggregate_news(past + [NewsItem(DAYS[11], 0.0, 1.0)], T, DAYS, 2)  # gelecekteki haber
    assert a.n == b.n


def test_haber_yok_kapsam_tam_ile_kapsam_yok_ayri():
    ok = aggregate_news([], T, DAYS, 2, covered=True)
    no = aggregate_news([], T, DAYS, 2, covered=False)
    assert ok.status == STATUS_OK_NO_NEWS and ok.n == 0.0
    assert no.status == STATUS_NO_COVERAGE


def test_dusuk_guvenli_haber_sayilmaz():
    st = aggregate_news([NewsItem(T, 0.55, 0.45)], T, DAYS, 2, conf_min=0.70)
    assert st.status == STATUS_OK_NO_NEWS


def test_dkb_kategorisi_disarida():
    st = aggregate_news([NewsItem(T, 0.0, 1.0, "DKB")], T, DAYS, 2, exclude_categories=("DKB",))
    assert st.status == STATUS_OK_NO_NEWS


def test_pencere_disi_eski_haber():
    st = aggregate_news([NewsItem(DAYS[0], 0.0, 1.0)], T, DAYS, 5, window=5)
    assert st.status == STATUS_OK_NO_NEWS


def test_yas_islem_gunu_olarak_olculur():
    # Cuma haberi, Pazartesi sinyali: takvim günü 3, işlem günü 1
    fri = next(d for d in DAYS if d.weekday() == 4)
    mon = DAYS[DAYS.index(fri) + 1]
    assert (mon - fri).days == 3
    st = aggregate_news([NewsItem(fri, 1.0, 0.0)], mon, DAYS, half_life=1)
    assert st.n == pytest.approx(math.tanh(0.5 * 1.0), abs=1e-9)


def test_bozuk_olasilik_error_doner_sessiz_atlamaz():
    st = aggregate_news([NewsItem(T, float("nan"), 0.5)], T, DAYS, 2)
    assert st.status == STATUS_ERROR


def test_gecersiz_yari_omur():
    assert aggregate_news([], T, DAYS, 0).status == STATUS_ERROR


def test_n_her_zaman_aralikta():
    items = [NewsItem(T, 0.0, 1.0) for _ in range(500)]
    assert -1.0 <= aggregate_news(items, T, DAYS, 2).n <= 1.0
