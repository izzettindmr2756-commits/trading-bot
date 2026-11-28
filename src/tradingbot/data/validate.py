"""Saf doğrulama katmanı: ağ, disk ve saat bilmez.

Girdi: ham DataFrame. Çıktı: (temiz_df, sorun_listesi).
Bozuk satırlar sessizce silinmez; her kural sorun listesine yazılır.
Bu modül hiçbir koşulda istisna fırlatmaz: bozuk girdi = sorun listesi.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

REQUIRED_COLUMNS = ["symbol", "trade_date", "open", "high", "low", "close", "adj_close", "volume"]
PRICE_COLUMNS = ["open", "high", "low", "close", "adj_close"]
NUMERIC_COLUMNS = PRICE_COLUMNS + ["volume"]

SPIKE_THRESHOLD = 0.25      # günlük %25 üzeri hareket şüpheli (BIST günlük limiti %10 civarı)
ADJ_RATIO_TOLERANCE = 1e-3  # adj_close/close oranındaki değişim eşiği (bilgi amaçlı)

# Önem dereceleri
HATA = "hata"      # satır çıkarıldı
UYARI = "uyarı"    # satır duruyor, incelenmeli
BILGI = "bilgi"    # sadece bilgi


@dataclass(frozen=True)
class Issue:
    rule: str
    severity: str
    count: int
    detail: str = ""
    symbol: str = ""

    def __str__(self) -> str:
        sym = f"[{self.symbol}] " if self.symbol else ""
        return f"{sym}{self.severity.upper()} · {self.rule}: {self.count} · {self.detail}"


def _empty_frame() -> pd.DataFrame:
    return pd.DataFrame(columns=REQUIRED_COLUMNS)


def common_trading_days(frames: list[pd.DataFrame], min_share: float = 0.0) -> set[str]:
    """İşlem günleri: en az bir hissede mumu olan günler (min_share=0.0 → birleşim).

    İşlem günü takvimi elle yazılmaz; verideki mumlardan türetilir (revizyon v1.1).
    Birleşim kuralı, kaynağın çoğu hissede atladığı gerçek günleri de yakalar
    (örn. yarım gün seanslar). Bedeli: tek hissede görünen hatalı bir mum, diğer
    hisselerde 'eksik_gun' uyarısı üretir. Bu yalnızca uyarıdır, satır silinmez.
    min_share=0.5 verilirse çoğunluk kuralına döner.
    """
    valid = [f for f in frames if f is not None and not f.empty and "trade_date" in f.columns]
    if not valid:
        return set()
    counts: dict[str, int] = {}
    for f in valid:
        days = pd.to_datetime(f["trade_date"], format="%Y-%m-%d", errors="coerce").dropna().dt.strftime("%Y-%m-%d")
        for d in set(days):
            counts[d] = counts.get(d, 0) + 1
    need = len(valid) * min_share
    return {d for d, c in counts.items() if c > need}


def _drop(df: pd.DataFrame, mask: pd.Series, issues: list[Issue], rule: str, detail: str) -> pd.DataFrame:
    n = int(mask.sum())
    if n:
        issues.append(Issue(rule, HATA, n, detail))
        return df[~mask]
    return df


def validate_candles(
    df: pd.DataFrame,
    expected_dates: set[str] | None = None,
    spike_threshold: float = SPIKE_THRESHOLD,
) -> tuple[pd.DataFrame, list[Issue]]:
    """Mumları doğrular. expected_dates verilirse eksik gün denetimi de yapılır."""
    issues: list[Issue] = []

    if df is None or df.empty:
        return _empty_frame(), [Issue("bos_veri", HATA, 0, "Veri çerçevesi boş.")]

    missing_cols = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing_cols:
        return _empty_frame(), [Issue("eksik_sutun", HATA, len(missing_cols), ", ".join(missing_cols))]

    clean = df[REQUIRED_COLUMNS].copy()

    # 1. Tarih geçerli mi? Biçimi YYYY-MM-DD'ye sabitle.
    parsed = pd.to_datetime(clean["trade_date"], format="%Y-%m-%d", errors="coerce")
    clean = _drop(clean, parsed.isna(), issues, "gecersiz_tarih", "Tarih okunamadı.")
    clean["trade_date"] = pd.to_datetime(clean["trade_date"], format="%Y-%m-%d").dt.strftime("%Y-%m-%d")

    # 2. Sayısal dönüşüm; NaN / sonsuz / sayı olmayan değerler
    clean[NUMERIC_COLUMNS] = clean[NUMERIC_COLUMNS].apply(pd.to_numeric, errors="coerce")
    bad_num = ~np.isfinite(clean[NUMERIC_COLUMNS].to_numpy(dtype=float)).all(axis=1)
    clean = _drop(clean, pd.Series(bad_num, index=clean.index), issues,
                  "eksik_deger", "NaN/sonsuz/sayısal olmayan değer.")

    # 3. Fiyat > 0, hacim >= 0
    mask = (clean[PRICE_COLUMNS] <= 0).any(axis=1) | (clean["volume"] < 0)
    clean = _drop(clean, mask, issues, "fiyat_hacim", "Sıfır/negatif fiyat veya negatif hacim.")

    # 4. OHLC tutarlılığı: low <= open,close <= high
    lo_oc = clean[["open", "close"]].min(axis=1)
    hi_oc = clean[["open", "close"]].max(axis=1)
    mask = (clean["low"] > lo_oc) | (clean["high"] < hi_oc) | (clean["low"] > clean["high"])
    clean = _drop(clean, mask, issues, "ohlc_tutarsiz", "low ≤ open,close ≤ high ihlali.")

    # 5. Aynı (symbol, trade_date) tekrarı. Çelişen değerler ayrıca belirtilir.
    key = ["symbol", "trade_date"]
    dup_all = clean.duplicated(subset=key, keep=False)
    if dup_all.any():
        conflicts = int((clean[dup_all].groupby(key)[NUMERIC_COLUMNS].nunique() > 1).any(axis=1).sum())
        dup_mask = clean.duplicated(subset=key, keep="last")
        detail = f"Son kayıt tutuldu; {conflicts} tarihte çelişen değer var."
        issues.append(Issue("mukerrer_tarih", HATA, int(dup_mask.sum()), detail))
        clean = clean[~dup_mask]

    clean = clean.sort_values(key).reset_index(drop=True)
    if clean.empty:
        return clean, issues

    # 6. Aşırı sıçrama (satır silinmez, bayrak)
    pct = clean.groupby("symbol")["adj_close"].pct_change().abs()
    spike = pct > spike_threshold
    if spike.any():
        dates = clean.loc[spike, "trade_date"].tolist()
        issues.append(Issue("asiri_sicrama", UYARI, len(dates),
                            f"Günlük hareket > %{spike_threshold * 100:.0f}: {dates[:10]}"))

    # 7. Düzeltme olayı bilgisi: adj_close/close oranı değişen günler (temettü/bölünme/bedelsiz)
    ratio = clean["adj_close"] / clean["close"]
    ratio_change = ratio.groupby(clean["symbol"]).pct_change().abs() > ADJ_RATIO_TOLERANCE
    if ratio_change.any():
        dates = clean.loc[ratio_change, "trade_date"].tolist()
        issues.append(Issue("duzeltme_degisimi", BILGI, len(dates),
                            f"adj_close/close oranı değişti (olay günleri): {dates[:10]}"))

    # 8. Eksik gün denetimi (hissenin kendi ilk-son tarihi arasında)
    if expected_dates:
        have = set(clean["trade_date"])
        lo, hi = min(have), max(have)
        missing = sorted(d for d in expected_dates if lo <= d <= hi and d not in have)
        if missing:
            issues.append(Issue("eksik_gun", UYARI, len(missing),
                                f"Ortak işlem günlerinde mum yok: {missing[:10]}"))

    sym = str(clean["symbol"].iloc[0])
    issues = [Issue(i.rule, i.severity, i.count, i.detail, i.symbol or sym) for i in issues]
    return clean, issues