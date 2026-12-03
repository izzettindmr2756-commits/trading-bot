# tests/test_signals.py
"""signals.technical_score testleri (v1.5).

Golden değerler elle değil, math.tanh / math.log2 / math.sqrt ile hesaplanıp
modülden bağımsız bir formülle çapraz kontrol edilmiştir. Test içindeki ham
sayılar 6 basamağa yuvarlanmış değerlerdir (abs=1e-5).
"""

import math

import pandas as pd
import pytest

from tradingbot.signals import (
    AL,
    BEKLE,
    SAT,
    TechnicalParams,
    technical_score,
    technical_signals,
)


def make_row(**overrides):
    """Varsayılan: erken evre yükseliş trendi, hacim ortalamanın 1.6 katı."""
    row = {
        "close": 104.0,
        "ema20": 103.0,
        "ema50": 100.0,
        "rsi14": 62.0,
        "atr14": 2.5,
        "rel_volume": 1.6,
        "is_valid": True,
    }
    row.update(overrides)
    return row


# FOMO girdisi: close EMA20'nin 3.2 ATR üstünde, RSI 74, hacim yüksek.
FOMO = {"close": 112.0, "ema20": 104.0, "rsi14": 74.0, "rel_volume": 2.4}


# --- 1) Erken trend + hacim onaylı AL ----------------------------------------
def test_early_trend_volume_confirmed_buy():
    s = technical_score(make_row())
    c = s.components

    assert s.regime == "trend_yukari"
    # trend = tanh((ema20 - ema50) / (2 * atr)) = tanh(3 / 5) = tanh(0.6)
    assert c["trend"] == pytest.approx(math.tanh(0.6), abs=1e-12)
    assert c["trend"] == pytest.approx(0.537050, abs=1e-5)
    assert c["mom"] == pytest.approx(0.6, abs=1e-12)  # (62 - 50) / 20
    assert c["base"] == pytest.approx(0.562230, abs=1e-5)  # 0.6*trend + 0.4*mom
    assert c["ext_atr"] == pytest.approx(0.4, abs=1e-12)  # (104 - 103) / 2.5
    assert c["phase"] == pytest.approx(0.747018, abs=1e-5)
    assert c["vol_mult"] == pytest.approx(1.126633, abs=1e-5)
    assert s.score == pytest.approx(0.633427, abs=1e-5)
    assert s.action == AL
    assert not s.entry_blocked
    assert "hacim_guveni_artiriyor" in s.reasons
    assert "skor_al_esigi_ustunde" in s.reasons


def test_matches_independent_formula():
    """Modülden bağımsız, tek satırlık el formülü."""
    expected = (0.6 * math.tanh(3 / (2 * 2.5)) + 0.4 * 0.6) * (
        1 + 0.25 * (1 - 2 * 0.4 / math.sqrt(10)) * math.log2(1.6)
    )
    assert technical_score(make_row()).score == pytest.approx(expected, abs=1e-12)


# --- 2) FOMO koruması: skor yüksek kalır, giriş engellenir -------------------
def test_fomo_extension_blocks_entry():
    s = technical_score(make_row(**FOMO))
    c = s.components

    assert c["trend"] == pytest.approx(math.tanh(0.8), abs=1e-12)  # (104 - 100) / 5
    assert c["base"] == pytest.approx(0.798422, abs=1e-5)
    assert c["ext_atr"] == pytest.approx(3.2, abs=1e-12)
    assert c["e_max"] == pytest.approx(math.sqrt(10), abs=1e-12)
    assert c["phase"] == -1.0  # uzamış: ext > E_max
    assert c["vol_mult"] == pytest.approx(0.75, abs=1e-12)  # yüksek hacim = boşalma şüphesi
    assert s.score == pytest.approx(0.598817, abs=1e-5)  # eşik üstü ama...
    assert s.action == BEKLE  # ...giriş engelli
    assert s.entry_blocked is True
    assert "giris_engeli_asiri_uzama" in s.reasons
    assert "al_esigi_asildi_ama_giris_engelli" in s.reasons


def test_rsi_overbought_blocks_entry_but_does_not_force_sell():
    s = technical_score(make_row(close=105.0, rsi14=78.0, rel_volume=1.0))

    assert s.score == pytest.approx(0.722230, abs=1e-5)
    assert s.entry_blocked is True
    assert "giris_engeli_rsi_asiri_alim" in s.reasons
    # BEKLE: pozisyon varsa simülatör tutar. SAT olsaydı erken çıkış olurdu.
    assert s.action == BEKLE
    assert s.action != SAT
    assert s.score > TechnicalParams().sell_th


def test_extension_guard_scales_with_swing_horizon():
    """Aynı girdi: H=10'da engelli, H=20'de (E_max=4.47) engelsiz."""
    short = technical_score(make_row(**FOMO), TechnicalParams(swing_horizon_days=10))
    long_ = technical_score(make_row(**FOMO), TechnicalParams(swing_horizon_days=20))

    assert short.action == BEKLE and short.entry_blocked
    assert long_.action == AL and not long_.entry_blocked
    assert long_.score == pytest.approx(0.712375, abs=1e-5)


def test_guard_can_be_disabled_for_ablation():
    s = technical_score(make_row(**FOMO), TechnicalParams(entry_guard=False))
    assert s.score == pytest.approx(0.598817, abs=1e-5)  # skor aynı
    assert s.action == AL and not s.entry_blocked


# --- 3) vol_sens=0 ablation: hacim etkisiz -----------------------------------
def test_vol_sens_zero_makes_volume_irrelevant():
    p = TechnicalParams(vol_sens=0.0)
    high = technical_score(make_row(rel_volume=1.6), p)
    low = technical_score(make_row(rel_volume=0.3), p)

    assert high.score == low.score  # trend rejiminde hacim hiç etki etmiyor
    assert high.score == pytest.approx(high.components["base"], abs=1e-12)
    assert high.score == pytest.approx(0.562230, abs=1e-5)
    assert high.components["vol_mult"] == 1.0


# --- 4) Güvenli başarısızlık -------------------------------------------------
@pytest.mark.parametrize(
    "bad",
    [
        {"is_valid": False},
        {"is_valid": float("nan")},
        {"ema20": float("nan")},
        {"close": float("inf")},
        {"rsi14": None},
        {"atr14": 0.0},
        {"atr14": -1.0},
        {"rel_volume": -0.1},
        {"rsi14": 120.0},
    ],
)
def test_invalid_input_fails_safe(bad):
    s = technical_score(make_row(**bad))
    assert s.score is None  # sessizce 0 atamak yok
    assert s.action == BEKLE
    assert s.reasons == ["warmup_veya_eksik_veri"]
    assert s.entry_blocked is False


def test_zero_volume_day_does_not_crash():
    s = technical_score(make_row(rel_volume=0.0))
    assert s.score is not None
    assert math.isfinite(s.score)


# --- Rejim ve sönümleme ------------------------------------------------------
def test_mixed_regime_damps_score_without_volume_confirmation():
    row = {"close": 99.0, "ema20": 101.0, "ema50": 100.0}
    ok = technical_score(make_row(**row, rel_volume=1.2))
    weak = technical_score(make_row(**row, rel_volume=0.8))

    assert ok.regime == weak.regime == "belirsiz"
    assert ok.components["trend"] == pytest.approx(math.tanh(0.2), abs=1e-12)
    assert ok.components["trend"] == pytest.approx(0.197375, abs=1e-5)
    assert ok.score == pytest.approx(0.459081, abs=1e-5)  # 0.35*trend + 0.65*mom
    assert ok.action == AL
    assert weak.score == pytest.approx(0.229541, abs=1e-5)  # aynı taban * 0.5
    assert weak.action == BEKLE
    assert "belirsiz_rejim_hacim_zayif_skor_sonumlendi" in weak.reasons


def test_downtrend_bounce_is_not_a_buy():
    """Düşüş trendinde RSI sıçraması AL üretmemeli.

    Aynı girdiyi 'belirsiz' ağırlıklarıyla (0.35/0.65) hesaplamak 0.4176 verirdi
    (AL). Düşüş trendi trend ağırlığı yüksek rejime girdiği için 0.0016 çıkar.
    """
    s = technical_score(
        make_row(close=95.0, ema20=98.0, ema50=102.0, rsi14=70.0, rel_volume=1.2)
    )
    assert s.regime == "trend_asagi"
    assert s.score == pytest.approx(0.001578, abs=1e-5)
    assert s.action == BEKLE


def test_downtrend_weak_momentum_is_sell():
    s = technical_score(
        make_row(close=94.0, ema20=98.0, ema50=102.0, rsi14=35.0, rel_volume=1.0)
    )
    assert s.regime == "trend_asagi"
    assert s.score == pytest.approx(-0.698422, abs=1e-5)
    assert s.action == SAT


# --- Değişmezler -------------------------------------------------------------
def test_score_always_within_unit_interval():
    params = [TechnicalParams(), TechnicalParams(vol_sens=1.0, swing_horizon_days=1)]
    for p in params:
        for close in (80.0, 100.0, 140.0):
            for ema20 in (90.0, 100.0, 120.0):
                for ema50 in (95.0, 100.0, 115.0):
                    for rsi in (0.0, 30.0, 50.0, 70.0, 100.0):
                        for rv in (0.0, 0.4, 1.0, 3.0, 50.0):
                            s = technical_score(
                                make_row(
                                    close=close,
                                    ema20=ema20,
                                    ema50=ema50,
                                    rsi14=rsi,
                                    rel_volume=rv,
                                ),
                                p,
                            )
                            assert s.score is not None
                            assert -1.0 <= s.score <= 1.0
                            assert s.action in (AL, SAT, BEKLE)


def test_same_input_same_output():
    assert technical_score(make_row()) == technical_score(make_row())


def test_params_validate_on_construction():
    with pytest.raises(ValueError):
        TechnicalParams(buy_th=0.0, sell_th=0.0)
    with pytest.raises(ValueError):
        TechnicalParams(swing_horizon_days=0)


# --- invalid_reason (indicators'tan gelen neden) ------------------------------
def test_invalid_reason_is_appended_after_fixed_reason():
    s = technical_score(make_row(is_valid=False, invalid_reason="veri_kirilmasi"))
    assert s.score is None and s.action == BEKLE
    assert s.reasons == ["warmup_veya_eksik_veri", "veri_kirilmasi"]


@pytest.mark.parametrize("junk", [float("nan"), None, "", 5])
def test_non_string_or_empty_invalid_reason_is_ignored(junk):
    s = technical_score(make_row(is_valid=False, invalid_reason=junk))
    assert s.reasons == ["warmup_veya_eksik_veri"]


# --- Toplu yardımcı -----------------------------------------------------------
def test_technical_signals_batch_table():
    feats = pd.DataFrame(
        [
            make_row(),  # AL
            make_row(is_valid=False, invalid_reason="isinma"),  # geçersiz
            make_row(**FOMO),  # skor yüksek ama giriş engelli
        ],
        index=[10, 11, 12],
    )
    feats.insert(0, "symbol", "TEST")
    feats.insert(1, "trade_date", pd.bdate_range("2024-01-01", periods=3))

    out = technical_signals(feats)

    assert out.index.tolist() == [10, 11, 12]
    assert out.columns.tolist() == [
        "symbol", "trade_date", "score", "action", "regime", "entry_blocked", "reasons",
    ]
    assert out["action"].tolist() == [AL, BEKLE, BEKLE]
    assert out["score"].iloc[0] == pytest.approx(0.633427, abs=1e-5)
    assert math.isnan(out["score"].iloc[1])  # geçersiz: NaN, sıfır değil
    assert out["entry_blocked"].tolist() == [False, False, True]
    assert out["reasons"].iloc[1] == "warmup_veya_eksik_veri|isinma"
    assert "giris_engeli_asiri_uzama" in out["reasons"].iloc[2]


def test_technical_signals_matches_row_by_row_scores():
    feats = pd.DataFrame([make_row(rsi14=r) for r in (30.0, 50.0, 62.0, 78.0)])
    out = technical_signals(feats)
    for i, rec in enumerate(feats.to_dict("records")):
        assert out["score"].iloc[i] == technical_score(rec).score 