import pytest

from tradingbot.combined.decision import AL, BEKLE, SAT, CombinedParams, decide
from tradingbot.news.aggregate import (
    STATUS_ERROR, STATUS_NO_COVERAGE, STATUS_OK, STATUS_OK_NO_NEWS, NewsState,
)

OK = NewsState(0.5, STATUS_OK, 2, "2 haber")
NONEWS = NewsState(0.0, STATUS_OK_NO_NEWS, 0, "haber yok")
NOCOV = NewsState(0.0, STATUS_NO_COVERAGE, 0, "kapsam yok")
TECH = CombinedParams(w_t=1.0, w_n=0.0)
COMB = CombinedParams(w_t=1.0, w_n=0.4, buy_th=0.32)


def test_wn0_haber_durumundan_bagimsiz_teknikle_ayni():
    for news in (None, OK, NONEWS, NOCOV, NewsState(0, STATUS_ERROR, 0, "x")):
        assert decide(0.35, news, TECH).action == AL
        assert decide(0.10, news, TECH).action == BEKLE
        assert decide(-0.10, news, TECH).action == SAT


def test_haber_olmayan_gunde_teknik_skor_kuculmez():
    # normalize edilmiş (1-w_n)*T olsaydı 0.35*0.6=0.21 -> BEKLE olurdu
    assert decide(0.35, NONEWS, COMB).action == AL


def test_pozitif_haber_esigi_asar():
    s = decide(0.20, OK, COMB)   # 0.20 + 0.4*0.5 = 0.40
    assert s.action == AL and s.score == pytest.approx(0.40)


def test_negatif_haber_alimi_engeller():
    neg = NewsState(-0.9, STATUS_OK, 1, "negatif")
    assert decide(0.40, neg, COMB).action == BEKLE   # 0.40 - 0.36 = 0.04


def test_giris_engeli_AL_iptal_eder_ama_SAT_etmez():
    s = decide(0.50, NONEWS, COMB, entry_blocked=True)
    assert s.action == BEKLE and any("giriş engeli" in r for r in s.reasons)


def test_haber_kapsami_yoksa_bekle_ve_neden():
    s = decide(0.50, NOCOV, COMB)
    assert s.action == BEKLE and s.data_quality == "haber_yok" and s.reasons


def test_haber_yoksa_ama_teknik_cikis_diyorsa_SAT_serbest():
    assert decide(-0.2, NOCOV, COMB).action == SAT


def test_teknik_gecersizse_bekle():
    assert decide(None, OK, COMB).action == BEKLE
    assert decide(0.5, OK, COMB, tech_valid=False).action == BEKLE


def test_fiyat_verisi_eskiyse_bekle():
    assert decide(0.9, OK, COMB, data_ok=False).action == BEKLE


def test_yalniz_haber_kolu_teknik_gecersizligine_bakmaz_ve_guard_uygulamaz():
    p = CombinedParams(w_t=0.0, w_n=1.0, buy_th=0.3, use_entry_guard=False)
    s = decide(None, NewsState(0.6, STATUS_OK, 1, "x"), p, tech_valid=False, entry_blocked=True)
    assert s.action == AL


def test_skor_aralikta_ve_gerekce_dolu():
    s = decide(1.0, NewsState(1.0, STATUS_OK, 9, "x"), CombinedParams(1.0, 1.0))
    assert s.score == 1.0 and s.reasons
