import json

import numpy as np
import pandas as pd
import pytest

from tradingbot.combined import compare as C
from tradingbot.combined.compare import ArmResult, ArmSpec
from tradingbot.combined.final_lock import FinalAlreadyUsedError
from tests_cfg import CFG


def _fake_runner(broken_control=False, calls=None):
    def runner(split, spec, final=False):
        if calls is not None:
            calls.append((split, spec.name, final))
        rng = np.random.default_rng(abs(hash((split, spec.path == "benchmark"))) % 1000)
        base = rng.normal(0.0004, 0.005, 250)
        bump = 0.0 if spec.path != C.PATH_COMBINED or spec.w_n == 0 else 0.0002 * spec.w_n
        if broken_control and spec.name == "control_wn0":
            bump = 0.001
        eq = pd.Series(100000 * np.cumprod(1 + base + bump), index=pd.bdate_range("2024-01-02", periods=250))
        return ArmResult(spec, float(eq.iloc[-1] / 1e5 - 1), 0.1 + bump, 1.5, -0.1, 60, eq, np.array([0.03, -0.01, 0.02]))
    return runner


def _cfg(tmp_path):
    cfg = json.loads(json.dumps(CFG))
    cfg["final"] = {"lock_path": str(tmp_path / "lock.jsonl")}
    return cfg


def test_val_sonra_final_bir_kez(tmp_path):
    cfg = _cfg(tmp_path)
    out = C.run_val(_fake_runner(), cfg, tmp_path, "hashA", "c1")
    assert out["n_trials"] == 12 and out["equivalence"]["ok"]
    assert (tmp_path / "val_selection.json").exists()
    calls = []
    res = C.run_final(_fake_runner(calls=calls), cfg, tmp_path, "hashA", "c2", "t0")
    assert set(res["arms"]) == {"tech", "buy_hold", "news_only", "combined"}
    assert all(c[0] == "test" and c[2] for c in calls) and len(calls) == 4
    with pytest.raises(FinalAlreadyUsedError):
        C.run_final(_fake_runner(), cfg, tmp_path, "hashA", "c2", "t1")


def test_esdegerlik_bozuksa_izgaraya_gecilmez(tmp_path):
    calls = []
    with pytest.raises(RuntimeError):
        C.run_val(_fake_runner(broken_control=True, calls=calls), _cfg(tmp_path), tmp_path, "h", "c")
    assert not any(c[1] in ("combined", "news_only") for c in calls)


def test_val_sonrasi_config_degisirse_final_reddedilir(tmp_path):
    cfg = _cfg(tmp_path)
    C.run_val(_fake_runner(), cfg, tmp_path, "hashA", "c1")
    with pytest.raises(RuntimeError):
        C.run_final(_fake_runner(), cfg, tmp_path, "hashB", "c2", "t0")
