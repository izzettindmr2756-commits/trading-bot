import pytest

from tradingbot.combined.final_lock import FinalAlreadyUsedError, complete_final_run, register_final_run


def test_ilk_kosu_yeni_ikinci_kosu_reddedilir(tmp_path):
    p = tmp_path / "lock.jsonl"
    assert register_final_run(p, "h1", "c1", ["a"], "t0") == "new"
    complete_final_run(p, "h1", "c1", "t1")
    with pytest.raises(FinalAlreadyUsedError):
        register_final_run(p, "h1", "c1", ["a"], "t2")


def test_cokme_sonrasi_ayni_config_ve_commit_devam_eder(tmp_path):
    p = tmp_path / "lock.jsonl"
    register_final_run(p, "h1", "c1", ["a"], "t0")
    assert register_final_run(p, "h1", "c1", ["a"], "t1") == "resume"


def test_cokme_sonrasi_farkli_parametre_reddedilir(tmp_path):
    p = tmp_path / "lock.jsonl"
    register_final_run(p, "h1", "c1", ["a"], "t0")
    with pytest.raises(FinalAlreadyUsedError):
        register_final_run(p, "h2", "c1", ["a"], "t1")
    with pytest.raises(FinalAlreadyUsedError):
        register_final_run(p, "h1", "c2", ["a"], "t1")
