import numpy as np
import pandas as pd
import pytest

from tradingbot.combined import compare as C
from tradingbot.combined.compare import ArmResult, ArmSpec

CFG = {
    "max_trials": 12,
    "tech_reference": {"buy_th": 0.32},
    "grid": {"combined": {"w_n": [0.2, 0.4], "half_life": [2, 5], "buy_th": [0.32, 0.40]},
             "news_only": {"half_life": [2, 5], "buy_th": [0.30, 0.50]}},
    "selection": {"min_trades": 50},
    "acceptance": {"min_delta_net_return": 0.02, "require_pf_not_lower": True,
                   "ci_level": 0.90, "block": 10, "n_boot": 500, "seed": 42},
    "final": {"lock_path": "x"},
}


def _eq(daily):
    idx = pd.bdate_range("2024-01-02", periods=len(daily))
    return pd.Series(100000 * np.cumprod(1 + np.asarray(daily)), index=idx)


def _res(name="combined", cagr=0.1, trades=60, pf=1.5, daily=None, **kw):
    daily = np.full(200, 0.0005) if daily is None else daily
    eq = _eq(daily)
    spec = ArmSpec(name, **kw)
    return ArmResult(spec, float(eq.iloc[-1] / 100000 - 1), cagr, pf, -0.1, trades, eq, np.array([0.02, -0.01]))


def test_izgara_tam_12_deneme():
    g = C.build_grid(CFG)
    assert len(g) == 12
    assert sum(1 for s in g if s.name == "news_only") == 4
    assert all(s.w_t == 0.0 for s in g if s.name == "news_only")


def test_izgara_siniri_asilirsa_hata():
    bad = dict(CFG, max_trials=11)
    with pytest.raises(ValueError):
        C.build_grid(bad)


def test_secim_min_islem_filtreler_ve_deterministik():
    a = _res(cagr=0.30, trades=20, w_n=0.2)       # yüksek ama az işlem
    b = _res(cagr=0.12, trades=70, w_n=0.4)
    c = _res(cagr=0.12, trades=70, w_n=0.2)       # eşit: key sırası
    best, meta = C.select_best([a, b, c], 50)
    assert best.spec.w_n == 0.2 and best.n_trades == 70 and meta["eligible"] == 2
    best2, meta2 = C.select_best([a], 50)
    assert meta2["below_min_trades"] is True


def test_esdegerlik_kontrolu():
    t = _res("tech"); k = _res("control")
    assert C.check_equivalence(t, k)["ok"]
    k2 = _res("control", daily=np.full(200, 0.0006))
    assert not C.check_equivalence(t, k2)["ok"]


def test_kabul_kurali_uc_kosul():
    tech = _res("tech", pf=1.5, daily=np.random.default_rng(1).normal(0.0004, 0.005, 250))
    noise = np.random.default_rng(1).normal(0.0004, 0.005, 250)
    better = _res(pf=1.8, daily=noise + 0.002)    # tutarlı +0.2%/gün
    same = _res(pf=1.5, daily=noise)
    a1 = C.evaluate_acceptance(tech, better, CFG["acceptance"])
    a2 = C.evaluate_acceptance(tech, same, CFG["acceptance"])
    assert a1["label"] == "KATKI_SAGLADI"
    assert a2["label"] == "KATKI_GOSTERILEMEDI" and not a2["cond_delta"]


def test_pf_dusukse_katki_yok():
    tech = _res("tech", pf=1.5, daily=np.full(250, 0.0004))
    worse_pf = _res(pf=1.2, daily=np.full(250, 0.002))
    assert C.evaluate_acceptance(tech, worse_pf, CFG["acceptance"])["label"] == "KATKI_GOSTERILEMEDI"
