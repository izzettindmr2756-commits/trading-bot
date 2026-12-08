"""Adaptörün SAF parçaları: Faz 3/4 modüllerini import etmez, simülatör olmadan test edilir.

  * kapsam çözümleme (fetch_log -> hisse/gün kapsamı)
  * haber indeksi ve pencere seçimi
  * ``combine_signals``: Faz 2 teknik sinyal tablosu + haber -> birleşik sinyal tablosu
  * ``compute_metrics``: equity + işlemler -> ölçüler
"""
from __future__ import annotations

import math
import re
from bisect import bisect_left, bisect_right
from datetime import date
from typing import Any, Sequence

import numpy as np
import pandas as pd

from tradingbot.combined.bootstrap import profit_factor
from tradingbot.combined.decision import CombinedParams, decide
from tradingbot.news.aggregate import STATUS_NO_COVERAGE, NewsItem, NewsState, aggregate_news


def to_date(x: Any) -> date | None:
    try:
        return date.fromisoformat(str(x)[:10])
    except ValueError:
        return None


# ----------------------------------------------------------------------------- kapsam
def covers(scope: Any, symbol: str) -> bool:
    tokens = {t for t in re.split(r"[^A-Z0-9_]+", str(scope or "").upper()) if t}
    # "5_OIDS": evrenin tamamı tek istekte çekildi (kap_fetcher), tüm hisseleri kapsar.
    return (symbol.upper() in tokens or bool(tokens & {"ALL", "UNIVERSE", "TUMU"})
            or any(re.fullmatch(r"\d+_OIDS", t) for t in tokens))


def build_coverage(rows: Sequence[dict], symbols: Sequence[str]) -> tuple[dict[str, list[tuple[date, date]]], bool]:
    """``fetch_log`` satırlarından hisse bazlı OK pencereleri. ``opaque=True``: hiçbir satır hisse adı
    taşımıyor, bu durumda her OK satırı tüm hisseleri kapsıyor sayılır (kapsam raporu bunu yüksek sesle söyler)."""
    ok = [r for r in rows if str(r.get("status", "")).upper() == "OK"]
    named = any(covers(r.get("symbol_scope"), s) for r in ok for s in symbols)
    cov: dict[str, list[tuple[date, date]]] = {s: [] for s in symbols}
    for r in ok:
        a, b = to_date(r.get("window_start")), to_date(r.get("window_end"))
        if a is None or b is None:
            continue
        for s in symbols:
            if (not named) or covers(r.get("symbol_scope"), s):
                cov[s].append((a, b))
    return cov, (not named)


def covered_day_sets(cov: dict[str, list[tuple[date, date]]], trading_days: Sequence[date]) -> dict[str, set[date]]:
    return {s: {d for d in trading_days if any(a <= d <= b for a, b in wins)} for s, wins in cov.items()}


# ----------------------------------------------------------------------------- haber indeksi
def index_items(news_df: pd.DataFrame, symbols: Sequence[str]) -> tuple[dict[str, tuple[list[date], list[NewsItem]]], int]:
    """Hisse bazlı tarihe göre sıralı haber listesi. Tarihi çözülemeyen satır atlanır ve sayılır."""
    buckets: dict[str, list[tuple[date, NewsItem]]] = {s: [] for s in symbols}
    skipped = 0
    if news_df is not None and not news_df.empty:
        for r in news_df.itertuples(index=False):
            d = to_date(r.signal_date)
            sym = str(r.symbol).upper().strip()
            if d is None or sym not in buckets:
                skipped += 1
                continue
            cat = str(r.disclosure_class).strip().upper() if getattr(r, "disclosure_class", None) else None
            buckets[sym].append((d, NewsItem(d, float(r.score_pos), float(r.score_neg), cat or None)))
    out = {}
    for s, lst in buckets.items():
        lst.sort(key=lambda x: x[0])
        out[s] = ([d for d, _ in lst], [it for _, it in lst])
    return out, skipped


def items_in_window(idx: dict, sym: str, lo: date, hi: date) -> list[NewsItem]:
    dates, items = idx.get(sym, ([], []))
    return items[bisect_left(dates, lo): bisect_right(dates, hi)]


# ----------------------------------------------------------------------------- birleşik sinyal
def combine_signals(
    tech: pd.DataFrame,
    *,
    params: CombinedParams,
    half_life: float,
    window: int,
    conf_min: float,
    exclude: Sequence[str],
    news_idx: dict,
    covered_days: dict[str, set[date]],
    trading_days: Sequence[date],
) -> tuple[pd.DataFrame, dict]:
    """Faz 2 ``technical_signals`` tablosunun kopyasında ``action`` (ve ``score``) birleşik karara göre yeniden yazılır.
    Diğer sütunlar (symbol, trade_date, ...) olduğu gibi kalır: simülatör girdisi şeması değişmez."""
    days = list(trading_days)
    uses_news = params.w_n != 0
    actions: list[str] = []
    scores: list[float] = []
    reasons: list[str] = []
    stats = {"AL": 0, "SAT": 0, "BEKLE": 0, "ok": 0, "ok_no_news": 0, "no_coverage": 0, "error": 0}

    for rec in tech.to_dict("records"):
        t_raw = rec["score"]
        t = None if (t_raw is None or (isinstance(t_raw, float) and math.isnan(t_raw))) else float(t_raw)
        news: NewsState | None = None
        if uses_news:
            as_of = to_date(rec["trade_date"])
            sym = str(rec["symbol"]).upper().strip()
            pos = bisect_right(days, as_of) - 1
            lo = days[max(0, pos - window)]
            news = aggregate_news(
                items_in_window(news_idx, sym, lo, as_of), as_of, days, half_life,
                window=window, conf_min=conf_min, exclude_categories=tuple(exclude),
                covered=(as_of in covered_days.get(sym, set())),
            )
            stats[news.status] += 1
        sig = decide(t, news, params, tech_valid=t is not None, entry_blocked=bool(rec["entry_blocked"]), data_ok=True)
        actions.append(sig.action)
        scores.append(math.nan if sig.score is None else sig.score)
        reasons.append("|".join(sig.reasons))
        stats[sig.action] += 1

    out = tech.copy()
    out["action"] = actions
    out["score"] = scores
    out["reasons"] = reasons
    return out, stats


# ----------------------------------------------------------------------------- ölçüler
def compute_metrics(equity: pd.Series, trades: pd.DataFrame, trading_days_per_year: int = 252) -> dict:
    """Seçim için kendi ölçülerimiz (aynı bölmede tüm kollar aynı uzunlukta, sıralama CAGR/getiriyle aynıdır).
    Raporlamada Faz 3'ün resmî PerformanceSummary değerleri ``official`` alanında ayrıca tutulur."""
    eq = equity.astype(float)
    if len(eq) < 2:
        raise ValueError("equity serisi çok kısa")
    net_return = float(eq.iloc[-1] / eq.iloc[0] - 1.0)
    years = (len(eq) - 1) / trading_days_per_year
    cagr = float((eq.iloc[-1] / eq.iloc[0]) ** (1.0 / years) - 1.0) if eq.iloc[-1] > 0 else -1.0
    mdd = float((eq / eq.cummax() - 1.0).min())
    if trades is None or len(trades) == 0:
        return {"net_return": net_return, "net_cagr": cagr, "max_drawdown": mdd,
                "profit_factor": math.nan, "n_trades": 0, "trade_returns": np.array([])}
    pf = profit_factor(trades["net_pnl"].to_numpy(float))
    col = "return_pct" if "return_pct" in trades.columns else "net_pnl"
    return {"net_return": net_return, "net_cagr": cagr, "max_drawdown": mdd,
            "profit_factor": pf, "n_trades": int(len(trades)), "trade_returns": trades[col].to_numpy(float)}
