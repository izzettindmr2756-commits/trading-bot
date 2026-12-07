import numpy as np
import pytest

from tradingbot.combined.bootstrap import bootstrap_trade_stats, paired_block_bootstrap, profit_factor


def test_profit_factor():
    assert profit_factor(np.array([0.1, -0.05, 0.05])) == pytest.approx(3.0)
    assert profit_factor(np.array([0.1])) == float("inf")


def test_tohumlu_deterministik():
    r = np.random.default_rng(1).normal(0.01, 0.05, 80)
    assert bootstrap_trade_stats(r, 500, 7) == bootstrap_trade_stats(r, 500, 7)


def test_ci_ortalamayi_kapsar():
    r = np.random.default_rng(2).normal(0.01, 0.05, 80)
    s = bootstrap_trade_stats(r, 2000, 3)
    assert s["mean_ci"][0] <= s["mean"] <= s["mean_ci"][1]


def test_az_islemde_none():
    assert bootstrap_trade_stats(np.array([0.1]))["mean_ci"] is None


def test_eslesik_blok_net_pozitif_fark_ciyi_sifirin_ustune_koyar():
    d = np.full(300, 0.001) + np.random.default_rng(4).normal(0, 0.0005, 300)
    out = paired_block_bootstrap(d, block=10, n_boot=1000, seed=5)
    assert out["ci"][0] > 0 and out["p_le_zero"] == 0.0


def test_sifir_ortalamali_fark_ci_sifiri_icerir():
    d = np.random.default_rng(6).normal(0, 0.01, 300)
    out = paired_block_bootstrap(d, block=10, n_boot=1000, seed=5)
    assert out["ci"][0] < 0 < out["ci"][1]


def test_cok_kisa_seri():
    assert paired_block_bootstrap(np.zeros(5), block=10)["ci"] is None
