"""Bootstrap güven aralıkları (SAF, tohumlu: aynı girdi aynı sonuç).

Az işlem (~60-85) olduğu için tek sayı yanıltıcıdır; aralık verilir.
"""
from __future__ import annotations

import math

import numpy as np


def profit_factor(returns: np.ndarray) -> float:
    r = np.asarray(returns, dtype=float)
    gains = r[r > 0].sum()
    losses = -r[r < 0].sum()
    if losses == 0:
        return math.inf if gains > 0 else math.nan
    return float(gains / losses)


def bootstrap_trade_stats(returns, n_boot: int = 5000, seed: int = 42, ci: float = 0.90) -> dict:
    """İşlem getirileri üzerinde klasik bootstrap: ortalama işlem getirisi ve kâr faktörü."""
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if r.size < 2:
        return {"n": int(r.size), "mean": None, "mean_ci": None, "pf": None, "pf_ci": None}
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, r.size, size=(n_boot, r.size))
    samples = r[idx]
    means = samples.mean(axis=1)
    gains = np.where(samples > 0, samples, 0.0).sum(axis=1)
    losses = -np.where(samples < 0, samples, 0.0).sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        pfs = np.where(losses > 0, gains / losses, np.inf)
    lo, hi = (1 - ci) / 2, 1 - (1 - ci) / 2
    pf_lo, pf_hi = np.quantile(pfs, [lo, hi], method="nearest")  # inf içeren örneklerde aritmetik yok
    m_lo, m_hi = np.quantile(means, [lo, hi])
    return {
        "n": int(r.size),
        "mean": float(r.mean()),
        "mean_ci": (float(m_lo), float(m_hi)),
        "pf": profit_factor(r),
        "pf_ci": (float(pf_lo), float(pf_hi)),
        "ci_level": ci,
    }


def paired_block_bootstrap(
    diff_daily, block: int = 10, n_boot: int = 5000, seed: int = 42, ci: float = 0.90
) -> dict:
    """İki kolun günlük getiri FARKI (birleşik - teknik) için dairesel blok bootstrap.

    Blok kullanılır çünkü günlük getiriler ardışık bağımlıdır (pozisyon birkaç gün taşınır).
    ``p_le_zero``: yeniden örneklenen ortalama farkın <= 0 olma payı.
    """
    d = np.asarray(diff_daily, dtype=float)
    d = d[np.isfinite(d)]
    n = d.size
    if n < block * 2:
        return {"n": int(n), "mean_daily": None, "ci": None, "p_le_zero": None}
    rng = np.random.default_rng(seed)
    n_blocks = math.ceil(n / block)
    starts = rng.integers(0, n, size=(n_boot, n_blocks))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]) % n
    idx = idx.reshape(n_boot, -1)[:, :n]
    means = d[idx].mean(axis=1)
    lo, hi = (1 - ci) / 2, 1 - (1 - ci) / 2
    q_lo, q_hi = np.quantile(means, [lo, hi])
    return {
        "n": int(n),
        "mean_daily": float(d.mean()),
        "ci": (float(q_lo), float(q_hi)),
        "p_le_zero": float((means <= 0).mean()),
        "ci_level": ci,
        "block": block,
    }
