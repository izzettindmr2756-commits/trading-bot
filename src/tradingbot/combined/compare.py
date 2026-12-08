"""Faz 5 deney düzenleyici: dört kol (buy-and-hold, yalnız teknik, yalnız haber, birleşik).

Bu dosyada hesap mantığı SAFTIR (ızgara, seçim, kabul kuralı, rapor). Simülatörü çalıştıran kısım
``ArmRunner`` arkasındadır (``adapter.py``), böylece Faz 1-3 çekirdeğine dokunulmaz ve bu dosya
simülatör olmadan test edilebilir.

Aşamalar:
  val   : ızgara yalnızca ``val`` bölmesinde (<= max_trials deneme), seçim kuralı önceden yazılı,
          sonuç ``val_selection.json`` olarak DONDURULUR.
  final : dondurulmuş parametrelerle ``test`` bölmesi BİR KEZ (final_lock.py), dört kol tek çağrıda.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np
import pandas as pd

from tradingbot.combined.bootstrap import bootstrap_trade_stats, paired_block_bootstrap
from tradingbot.combined.final_lock import complete_final_run, register_final_run

PATH_TECH = "tech_pipeline"   # Faz 3 donmuş yol (entry_v3), birleşik katmana hiç girmez
PATH_COMBINED = "combined"    # news.aggregate + combined.decision
PATH_BENCH = "benchmark"      # eşit ağırlık buy-and-hold


@dataclass(frozen=True)
class ArmSpec:
    name: str
    path: str = PATH_COMBINED
    w_t: float = 1.0
    w_n: float = 0.0
    half_life: float = 2.0
    buy_th: float = 0.32
    use_entry_guard: bool = True

    def key(self) -> str:
        return f"{self.name}|wt={self.w_t:g}|wn={self.w_n:g}|hl={self.half_life:g}|th={self.buy_th:g}"


@dataclass
class ArmResult:
    spec: ArmSpec
    net_return: float
    net_cagr: float
    profit_factor: float
    max_drawdown: float
    n_trades: int
    equity: pd.Series                      # indeks: işlem günü, değer: TL
    trade_returns: np.ndarray = field(default_factory=lambda: np.array([]))
    official: dict = field(default_factory=dict)   # Faz 3 PerformanceSummary (raporlama için)


class ArmRunner(Protocol):
    def __call__(self, split: str, spec: ArmSpec, final: bool = False) -> ArmResult: ...


# --------------------------------------------------------------------------- ızgara
def build_grid(cfg: dict) -> list[ArmSpec]:
    g = cfg["grid"]
    specs: list[ArmSpec] = []
    c = g["combined"]
    for w_n, hl, th in itertools.product(c["w_n"], c["half_life"], c["buy_th"]):
        specs.append(ArmSpec(f"combined", PATH_COMBINED, 1.0, w_n, hl, th, True))
    n = g["news_only"]
    for hl, th in itertools.product(n["half_life"], n["buy_th"]):
        specs.append(ArmSpec("news_only", PATH_COMBINED, 0.0, 1.0, hl, th, False))
    if len(specs) > cfg["max_trials"]:
        raise ValueError(f"deneme sayısı {len(specs)} > izin verilen {cfg['max_trials']}")
    return specs


# --------------------------------------------------------------------------- seçim
def select_best(results: list[ArmResult], min_trades: int) -> tuple[ArmResult | None, dict]:
    """Önceden yazılı kural: en yüksek net CAGR, ``n_trades >= min_trades``. Eşitlikte spec.key sırası."""
    if not results:
        return None, {"below_min_trades": False, "eligible": 0}
    eligible = [r for r in results if r.n_trades >= min_trades]
    pool, flag = (eligible, False) if eligible else (results, True)
    best = sorted(pool, key=lambda r: (-r.net_cagr, r.spec.key()))[0]
    return best, {"below_min_trades": flag, "eligible": len(eligible)}


def _daily_returns(eq: pd.Series) -> pd.Series:
    return eq.sort_index().pct_change().dropna()


def evaluate_acceptance(tech: ArmResult, comb: ArmResult, acc: dict) -> dict:
    """"Haber katkı sağladı" etiketi: üç koşulun HEPSİ (deneyden önce yazıldı)."""
    delta = comb.net_return - tech.net_return
    cond_a = delta >= acc["min_delta_net_return"]
    cond_b = (comb.profit_factor >= tech.profit_factor) if acc["require_pf_not_lower"] else True
    d = (_daily_returns(comb.equity) - _daily_returns(tech.equity)).dropna()
    bs = paired_block_bootstrap(d.to_numpy(), acc["block"], acc["n_boot"], acc["seed"], acc["ci_level"])
    cond_c = bs["ci"] is not None and bs["ci"][0] > 0
    return {
        "delta_net_return": delta,
        "cond_delta": bool(cond_a),
        "cond_pf": bool(cond_b),
        "cond_ci_lower_gt_0": bool(cond_c),
        "paired_bootstrap": bs,
        "label": "KATKI_SAGLADI" if (cond_a and cond_b and cond_c) else "KATKI_GOSTERILEMEDI",
    }


def check_equivalence(tech: ArmResult, control: ArmResult, tol: float = 1e-6) -> dict:
    """``w_n=0`` birleşik yol, Faz 3 teknik yolla BİREBİR aynı olmalı (final equity ve işlem sayısı)."""
    e1, e2 = float(tech.equity.iloc[-1]), float(control.equity.iloc[-1])
    ok = abs(e1 - e2) <= tol * max(1.0, abs(e1)) and tech.n_trades == control.n_trades
    return {"ok": bool(ok), "tech_final_equity": e1, "control_final_equity": e2,
            "tech_trades": tech.n_trades, "control_trades": control.n_trades}


# --------------------------------------------------------------------------- yardımcılar
def config_hash(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def _clean(o):
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if (math.isinf(o) or math.isnan(o)) else float(o)
    if isinstance(o, np.integer):
        return int(o)
    return o


def _summary(r: ArmResult) -> dict:
    return {"spec": asdict(r.spec), "net_return": r.net_return, "net_cagr": r.net_cagr,
            "profit_factor": r.profit_factor, "max_drawdown": r.max_drawdown, "n_trades": r.n_trades,
            "official": r.official}


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_clean(obj), ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


# --------------------------------------------------------------------------- aşama: val
def run_val(runner: ArmRunner, cfg: dict, results_root: str | Path, cfg_hash: str, git_commit: str) -> dict:
    root = Path(results_root)
    tech_spec = ArmSpec("tech", PATH_TECH, 1.0, 0.0, 2.0, cfg["tech_reference"]["buy_th"], True)
    control_spec = ArmSpec("control_wn0", PATH_COMBINED, 1.0, 0.0, 2.0, cfg["tech_reference"]["buy_th"], True)

    tech = runner("val", tech_spec)
    control = runner("val", control_spec)
    equiv = check_equivalence(tech, control)
    if not equiv["ok"]:
        # Mantık hatası: birleşik katman w_n=0'da bile teknikten sapıyor. Izgaraya GEÇİLMEZ.
        _write_json(root / "val_equivalence_FAILED.json", equiv)
        raise RuntimeError(f"Eşdeğerlik testi başarısız, ızgara çalıştırılmadı: {equiv}")

    bench = runner("val", ArmSpec("buy_hold", PATH_BENCH))
    grid = build_grid(cfg)
    trial_results = [runner("val", s) for s in grid]

    min_tr = cfg["selection"]["min_trades"]
    comb_best, comb_meta = select_best([r for r in trial_results if r.spec.name == "combined"], min_tr)
    news_best, news_meta = select_best([r for r in trial_results if r.spec.name == "news_only"], min_tr)
    acceptance = evaluate_acceptance(tech, comb_best, cfg["acceptance"]) if comb_best else None

    out = {
        "stage": "val", "config_hash": cfg_hash, "git_commit": git_commit,
        "n_trials": len(grid), "max_trials": cfg["max_trials"],
        "equivalence": equiv,
        "tech": _summary(tech), "benchmark": _summary(bench),
        "trials": [_summary(r) for r in trial_results],
        "selected": {
            "combined": _summary(comb_best) if comb_best else None, "combined_meta": comb_meta,
            "news_only": _summary(news_best) if news_best else None, "news_only_meta": news_meta,
        },
        "acceptance": acceptance,
    }
    _write_json(root / "val_selection.json", out)   # DONDURMA noktası
    return out


# --------------------------------------------------------------------------- aşama: final
def _spec_from_summary(s: dict) -> ArmSpec:
    return ArmSpec(**s["spec"])


def run_final(runner: ArmRunner, cfg: dict, results_root: str | Path, cfg_hash: str,
              git_commit: str, now_iso: str) -> dict:
    root = Path(results_root)
    frozen = json.loads((root / "val_selection.json").read_text(encoding="utf-8"))
    if frozen["config_hash"] != cfg_hash:
        raise RuntimeError("combined.yaml val seçiminden sonra değişmiş; parametre dondurma ihlali.")
    sel = frozen["selected"]
    specs = {
        "tech": _spec_from_summary(frozen["tech"]),
        "buy_hold": _spec_from_summary(frozen["benchmark"]),
        "news_only": _spec_from_summary(sel["news_only"]),
        "combined": _spec_from_summary(sel["combined"]),
    }
    lock = cfg["final"]["lock_path"]
    mode = register_final_run(lock, cfg_hash, git_commit, list(specs), now_iso)

    res = {name: runner("test", spec, final=True) for name, spec in specs.items()}
    stats = {n: bootstrap_trade_stats(r.trade_returns, cfg["acceptance"]["n_boot"],
                                      cfg["acceptance"]["seed"], cfg["acceptance"]["ci_level"])
             for n, r in res.items() if n != "buy_hold"}
    acc = evaluate_acceptance(res["tech"], res["combined"], cfg["acceptance"])
    out = {
        "stage": "final", "lock_mode": mode, "config_hash": cfg_hash, "git_commit": git_commit,
        "arms": {n: _summary(r) for n, r in res.items()},
        "trade_bootstrap": stats, "acceptance_on_test": acc,
        "val_label": (frozen.get("acceptance") or {}).get("label"),
        "note": "Parametreler test sonucuna bakılarak DEĞİŞTİRİLMEDİ. Test bölmesi teknik bileşen için Faz 3'te görüldü.",
    }
    _write_json(root / "final_results.json", out)
    complete_final_run(lock, cfg_hash, git_commit, now_iso)
    return out


# --------------------------------------------------------------------------- CLI (ince katman)
def main(argv: list[str] | None = None) -> int:
    import argparse
    import subprocess
    from datetime import datetime, timezone

    import yaml

    ap = argparse.ArgumentParser(description="Faz 5 dört kollu karşılaştırma")
    ap.add_argument("--stage", choices=["val", "final"], required=True)
    ap.add_argument("--config", default="configs/combined.yaml")
    ap.add_argument("--results-root", default="results/faz5")
    a = ap.parse_args(argv)

    cfg = yaml.safe_load(Path(a.config).read_text(encoding="utf-8"))
    cfg_hash = config_hash(a.config)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True).stdout.strip()
    if dirty:
        raise SystemExit("Çalışma ağacı kirli: önce commit'le (sonuç kaydı commit'e bağlı olmalı).")

    from tradingbot.combined.adapter import make_runner  # simülatör bağlantısı

    runner = make_runner(cfg)
    if a.stage == "val":
        out = run_val(runner, cfg, a.results_root, cfg_hash, commit)
    else:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        out = run_final(runner, cfg, a.results_root, cfg_hash, commit, now)
    print(json.dumps(_clean(out.get("acceptance") or out.get("acceptance_on_test")), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
