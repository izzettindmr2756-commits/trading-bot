import math
from datetime import date, timedelta

import numpy as np
import pandas as pd

from tradingbot.combined.adapter_helpers import (
    build_coverage, combine_signals, compute_metrics, covered_day_sets, covers, index_items,
)
from tradingbot.combined.decision import CombinedParams


def _days(n=60, start=date(2025, 1, 6)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


DAYS = _days()
BUY, SELL = 0.32, 0.10


def _tech(scores, blocked=None, sym="ASELS"):
    """technical_score kuralıyla aynı eylem türetimi (SAT önce, sonra AL, giriş engeli BEKLE)."""
    blocked = blocked or [False] * len(scores)
    acts = []
    for s, b in zip(scores, blocked):
        if s is None or (isinstance(s, float) and math.isnan(s)):
            acts.append("BEKLE")
        elif s <= SELL:
            acts.append("SAT")
        elif s >= BUY:
            acts.append("BEKLE" if b else "AL")
        else:
            acts.append("BEKLE")
    return pd.DataFrame({"symbol": sym, "trade_date": [d.isoformat() for d in DAYS[: len(scores)]],
                         "score": [math.nan if s is None else s for s in scores],
                         "action": acts, "entry_blocked": blocked, "reasons": "x"})


KW = dict(half_life=2.0, window=10, conf_min=0.70, exclude=("DKB",), trading_days=DAYS)
EMPTY_IDX = {"ASELS": ([], [])}


def _news_df(rows):
    return pd.DataFrame(rows, columns=["symbol", "signal_date", "disclosure_class", "score_pos", "score_neg"])


def test_wn0_eylemler_tekniktle_birebir_ayni():
    scores = [None, 0.05, 0.10, 0.20, 0.32, 0.50, 0.90, -0.4, 0.33]
    blocked = [False, False, False, False, False, True, False, False, True]
    tech = _tech(scores, blocked)
    out, _ = combine_signals(tech, params=CombinedParams(1.0, 0.0, BUY, SELL, True), news_idx=EMPTY_IDX,
                             covered_days={"ASELS": set()}, **KW)
    assert out["action"].tolist() == tech["action"].tolist()
    assert list(out.columns) == list(tech.columns)           # simülatör girdi şeması değişmez


def test_pozitif_haber_bekleyi_alima_cevirir_ve_kapsam_yoksa_bekle():
    tech = _tech([0.20] * 5)
    idx, sk = index_items(_news_df([("ASELS", DAYS[2].isoformat(), "IGS", 0.95, 0.05)]), ["ASELS"])
    p = CombinedParams(1.0, 0.4, BUY, SELL, True)
    cov_all = {"ASELS": set(DAYS)}
    out, st = combine_signals(tech, params=p, news_idx=idx, covered_days=cov_all, **KW)
    assert out["action"].tolist()[2] == "AL" and out["action"].tolist()[0] == "BEKLE"
    assert sk == 0 and st["ok"] >= 1
    out2, st2 = combine_signals(tech, params=p, news_idx=idx, covered_days={"ASELS": set()}, **KW)
    assert set(out2["action"]) == {"BEKLE"} and st2["no_coverage"] == 5


def test_gelecek_haber_gecmis_sinyali_degistirmez():
    tech = _tech([0.30] * 6)
    base = [("ASELS", DAYS[1].isoformat(), "IGS", 0.1, 0.9)]
    fut = base + [("ASELS", DAYS[5].isoformat(), "IGS", 0.99, 0.01)]
    p = CombinedParams(1.0, 0.4, BUY, SELL, True)
    cov = {"ASELS": set(DAYS)}
    a, _ = combine_signals(tech, params=p, news_idx=index_items(_news_df(base), ["ASELS"])[0], covered_days=cov, **KW)
    b, _ = combine_signals(tech, params=p, news_idx=index_items(_news_df(fut), ["ASELS"])[0], covered_days=cov, **KW)
    assert a["action"].tolist()[:5] == b["action"].tolist()[:5]


def test_dkb_haberi_sayilmaz():
    tech = _tech([0.20] * 4)
    idx, _ = index_items(_news_df([("ASELS", DAYS[1].isoformat(), "DKB", 0.99, 0.01)]), ["ASELS"])
    out, st = combine_signals(tech, params=CombinedParams(1.0, 0.4, BUY, SELL, True), news_idx=idx,
                              covered_days={"ASELS": set(DAYS)}, **KW)
    assert "AL" not in out["action"].tolist() and st["ok"] == 0


def test_bozuk_tarihli_haber_atlanir_ve_sayilir():
    idx, sk = index_items(_news_df([("ASELS", "None", "IGS", 0.9, 0.1)]), ["ASELS"])
    assert sk == 1 and idx["ASELS"] == ([], [])


def test_kapsam_cozumleme():
    assert covers("5_OIDS", "THYAO")                         # gerçek fetch_log biçimi
    assert covers("ASELS,THYAO", "ASELS") and not covers("THYAO", "ASELS") and covers("ALL", "BIMAS")
    rows = [{"symbol_scope": "ASELS", "window_start": "2025-01-01", "window_end": "2025-01-31", "status": "OK"},
            {"symbol_scope": "ASELS", "window_start": "2025-02-01", "window_end": "2025-02-28", "status": "FAILED"}]
    cov, opaque = build_coverage(rows, ["ASELS", "THYAO"])
    days = covered_day_sets(cov, DAYS)
    assert not opaque and DAYS[0] in days["ASELS"] and not days["THYAO"]
    assert all(d.month == 1 for d in days["ASELS"])           # FAILED ay kapsam sayılmaz


def test_opak_kapsam_yuksek_sesle_isaretlenir():
    rows = [{"symbol_scope": "OID_1234", "window_start": "2025-01-01", "window_end": "2025-01-31", "status": "OK"}]
    cov, opaque = build_coverage(rows, ["ASELS"])
    assert opaque and cov["ASELS"]


def test_metrikler():
    eq = pd.Series([100.0, 110.0, 99.0, 121.0])
    tr = pd.DataFrame({"net_pnl": [10.0, -5.0, 20.0], "return_pct": [0.1, -0.05, 0.2]})
    m = compute_metrics(eq, tr, 252)
    assert abs(m["net_return"] - 0.21) < 1e-12 and abs(m["max_drawdown"] - (-0.1)) < 1e-12
    assert abs(m["profit_factor"] - 6.0) < 1e-12 and m["n_trades"] == 3
    assert compute_metrics(eq, tr.iloc[0:0])["n_trades"] == 0
