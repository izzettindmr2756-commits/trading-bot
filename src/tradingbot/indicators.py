# src/tradingbot/indicators.py
"""Teknik gösterge katmanı (Faz 2, saf çekirdek).

Ağ, SQLite, YAML ve sistem saati yok. Aynı girdi, aynı çıktı.
Bu dosya store/fetch/ingest/validate import ETMEZ; yalnızca DataFrame alır.

Girdi : store.load_candles çıktısı (tek hisse):
        trade_date, open, high, low, close, adj_close, volume (+ symbol, source).
        close = bölünme/bedelsiz düzeltmeli, adj_close = bölünme + temettü düzeltmeli.
Çıktı : signals.technical_score sözleşmesine uyan sütunlar:
        close (düzeltilmiş), ema20, ema50, rsi14, atr14, rel_volume, is_valid
        + open/high/low (düzeltilmiş), close_raw, adj_factor, data_break,
          invalid_reason (denetim ve gerekçe için).

Gerçek hayat kuralları (v1.1 §5-6 ve değişmez kural 6):
1. Tüm göstergeler düzeltilmiş seride çalışır. open/high/low, adj_close/close
   oranıyla ölçeklenir; aksi halde ATR'de H/L ile kapanış farklı ölçekte olur
   ve temettü günü sahte bir aralık üretir.
2. Veri kırılması (düzeltilmemiş bölünme/bedelsiz, close ile adj_close
   çelişkisi, uzun boşluk) tespit edilirse seri o satırdan itibaren YENİDEN
   başlar: kırılma öncesi veri sonrasına karışmaz, ısınma baştan sayılır.
3. is_valid, değerin hesaplanabilir olmasından daha sıkıdır: EMA/Wilder
   ortalamaları ilk gözlemle tohumlandığı için ilk n satır tohum etkisi taşır
   (EMA50'nin ilk geçerli satırında ilk fiyatın ağırlığı yaklaşık %14, RSI14'te
   yaklaşık %38). Bu yüzden ısınma süresi settle_multiple * ema_slow'dur.
4. Her satır yalnızca kendisine ve geçmişe bakar (nedensel). Kesme testi bunu sınar.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

REQUIRED_INPUT_COLUMNS = ("open", "high", "low", "close", "adj_close", "volume")

# Sütun adları signals.technical_score ile sözleşmedir; pencereler değişse de
# adlar değişmez (küçük pencereli testler için).
FEATURE_COLUMNS = ("ema20", "ema50", "rsi14", "atr14", "rel_volume")

REASON_WARMUP = "isinma"
REASON_BREAK = "veri_kirilmasi"
REASON_BAD_VALUE = "gecersiz_deger"


@dataclass(frozen=True)
class IndicatorParams:
    """Pencereler ve veri sağlığı eşikleri; configs/baseline.yaml'dan beslenir."""

    ema_fast: int = 20
    ema_slow: int = 50
    rsi_period: int = 14
    atr_period: int = 14
    vol_window: int = 20
    # is_valid için ısınma = settle_multiple * ema_slow (1 = yalnızca sözleşme asgarisi)
    settle_multiple: int = 3
    # Veri hatası eşikleri (işlem limiti DEĞİL; BIST fiyat marjını resmî
    # duyurulardan doğrula). Bu eşikleri aşan hareket gerçek değil, düzeltilmemiş
    # kurumsal aksiyon veya kaynak hatası sayılır.
    max_daily_move: float = 0.20  # düzeltilmiş kapanışta |günlük değişim|
    max_factor_step: float = 0.25  # adj_close/close oranında |günlük değişim|
    max_gap_days: int = 14  # ardışık iki mum arası takvim günü

    def __post_init__(self) -> None:
        for name in (
            "ema_fast",
            "ema_slow",
            "rsi_period",
            "atr_period",
            "vol_window",
            "max_gap_days",
        ):
            val = getattr(self, name)
            if isinstance(val, bool) or not isinstance(val, int) or val < 2:
                raise ValueError(f"{name} >= 2 tam sayı olmalı (gelen: {val!r})")
        if (
            isinstance(self.settle_multiple, bool)
            or not isinstance(self.settle_multiple, int)
            or self.settle_multiple < 1
        ):
            raise ValueError("settle_multiple >= 1 tam sayı olmalı")
        if self.ema_fast >= self.ema_slow:
            raise ValueError("ema_fast < ema_slow olmalı")
        if self.max_daily_move <= 0 or self.max_factor_step <= 0:
            raise ValueError("max_daily_move ve max_factor_step > 0 olmalı")

    @property
    def warmup_bars(self) -> int:
        """is_valid için gereken minimum mum sayısı (segment başından itibaren)."""
        return max(
            self.settle_multiple * self.ema_slow,
            self.rsi_period + 1,
            self.atr_period + 1,
            self.vol_window + 1,
        )


# --- Tek tek göstergeler (saf, Series/DataFrame -> Series) ---------------------
def ema(close: pd.Series, n: int) -> pd.Series:
    """EMA(n): ewm(span=n, adjust=False, min_periods=n). İlk n-1 değer NaN."""
    return close.ewm(span=n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder RSI: ewm(alpha=1/n, adjust=False, min_periods=n); basit ortalama değil.

    Ortalama kayıp = 0 ve kazanç > 0 -> 100; ikisi de 0 (yatay) -> 50.
    """
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()
    avg_loss = loss.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()

    rs = avg_gain / avg_loss  # avg_loss == 0 -> inf (RSI 100) veya NaN (0/0)
    out = 100.0 - 100.0 / (1.0 + rs)
    out = out.where(~((avg_loss == 0.0) & (avg_gain > 0.0)), 100.0)
    out = out.where(~((avg_loss == 0.0) & (avg_gain == 0.0)), 50.0)
    return out


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """Wilder ATR: TR = max(H-L, |H-önceki C|, |L-önceki C|), ewm(alpha=1/n).

    İlk mumda önceki kapanış yok: TR geçersiz (NaN). Fiyat birimi, girdi hangi
    seride ise (düzeltilmiş OHLC verilmeli).
    """
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1, skipna=False)
    return tr.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def rel_volume(volume: pd.Series, n: int = 20) -> pd.Series:
    """volume / ortalama(önceki n gün). Bugünün hacmi paydaya girmez (shift(1))."""
    baseline = volume.shift(1).rolling(window=n, min_periods=n).mean()
    return volume / baseline.where(baseline > 0.0)


# --- Düzeltilmiş fiyat evreni ---------------------------------------------------
def to_adjusted_ohlc(df: pd.DataFrame) -> pd.DataFrame:
    """OHLC'yi adj_close/close oranıyla düzeltilmiş evrene taşır (saf).

    adj_factor = adj_close / close. close zaten bölünme/bedelsiz düzeltmeli
    olduğundan oran yalnızca temettü düzeltmesini taşır. open/high/low bu oranla
    çarpılır, close = adj_close olur. Özgün kapanış close_raw'da kalır.
    Fiyatı <= 0 veya sayı olmayan satırlarda adj_factor ve fiyatlar NaN olur.
    Aynı DataFrame'e iki kez uygulanamaz (çifte düzeltme hatası).
    """
    if "adj_factor" in df.columns:
        raise ValueError("DataFrame zaten düzeltilmiş (adj_factor var); çifte düzeltme yok")

    out = df.copy()
    num = {
        c: pd.to_numeric(out[c], errors="coerce").astype("float64")
        for c in REQUIRED_INPUT_COLUMNS
    }
    ok = (num["close"] > 0.0) & (num["adj_close"] > 0.0)
    factor = (num["adj_close"] / num["close"]).where(ok)

    out["close_raw"] = num["close"]
    out["adj_factor"] = factor
    out["open"] = num["open"] * factor
    out["high"] = num["high"] * factor
    out["low"] = num["low"] * factor
    out["close"] = num["adj_close"].where(ok)
    out["adj_close"] = num["adj_close"]
    out["volume"] = num["volume"]
    return out


def detect_breaks(adj: pd.DataFrame, params: IndicatorParams | None = None) -> pd.Series:
    """Veri kırılması bayrağı (bool Series). Nedensel: satır t yalnızca t-1 ve t'ye bakar.

    True = bu satır YENİ bir serinin ilk satırıdır. Üç neden:
    - |düzeltilmiş kapanış değişimi| > max_daily_move  (düzeltilmemiş bölünme/bedelsiz)
    - |adj_close/close oranı değişimi| > max_factor_step (close ile adj_close çelişiyor)
    - önceki mumla takvim farkı > max_gap_days (uzun işlem durması / veri boşluğu)
    Normal bir temettü günü oranı birkaç yüzde oynatır ve kırılma sayılmaz.
    """
    p = params if params is not None else IndicatorParams()
    close = adj["close"]
    factor = adj["adj_factor"]
    move = (close / close.shift(1) - 1.0).abs()
    step = (factor / factor.shift(1) - 1.0).abs()
    brk = (move > p.max_daily_move) | (step > p.max_factor_step)
    if "trade_date" in adj.columns:
        gap = pd.to_datetime(adj["trade_date"]).diff().dt.days
        brk = brk | (gap > p.max_gap_days)
    return brk.fillna(False).astype(bool)


# --- Birleştirme ----------------------------------------------------------------
def _block(seg: pd.DataFrame, p: IndicatorParams) -> pd.DataFrame:
    """Tek bir kesintisiz segment için göstergeler (segment dışına bakmaz)."""
    return pd.DataFrame(
        {
            "ema20": ema(seg["close"], p.ema_fast),
            "ema50": ema(seg["close"], p.ema_slow),
            "rsi14": rsi(seg["close"], p.rsi_period),
            "atr14": atr(seg, p.atr_period),
            "rel_volume": rel_volume(seg["volume"], p.vol_window),
        },
        index=seg.index,
    )


def _empty_features(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in ("close_raw", "adj_factor", *FEATURE_COLUMNS):
        out[col] = pd.Series(dtype="float64")
    out["data_break"] = pd.Series(dtype="bool")
    out["is_valid"] = pd.Series(dtype="bool")
    out["invalid_reason"] = pd.Series(dtype="object")
    return out


def compute_features(
    df: pd.DataFrame, params: IndicatorParams | None = None
) -> pd.DataFrame:
    """Tek hissenin mumlarından özellik tablosu üretir (girdiyi değiştirmez).

    Hatalar: df None, eksik sütun, birden fazla symbol, tekrarlı trade_date
    -> ValueError (bunlar veri değil çağıran kodun hatasıdır).
    Bozuk SAYILAR ise hata fırlatmaz: o satır is_valid=False olur ve
    invalid_reason nedeni taşır.
    """
    if df is None:
        raise ValueError("df None olamaz")
    missing = [c for c in REQUIRED_INPUT_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Eksik giriş sütunları: {missing}")
    if "symbol" in df.columns and df["symbol"].nunique(dropna=True) > 1:
        raise ValueError(
            "compute_features tek hisse içindir; çoklu hisse için hisse başına çağırın"
        )
    p = params if params is not None else IndicatorParams()

    if df.empty:
        return _empty_features(df)

    out = df.copy()
    if "trade_date" in out.columns:
        out["trade_date"] = pd.to_datetime(out["trade_date"])
        if out["trade_date"].duplicated().any():
            raise ValueError("Tekrarlı trade_date var; önce tekilleştirin")
        out = out.sort_values("trade_date", kind="mergesort")
    out = out.reset_index(drop=True)

    adj = to_adjusted_ohlc(out)
    brk = detect_breaks(adj, p)

    n = len(adj)
    cuts = [0] + [int(i) for i in np.flatnonzero(brk.to_numpy()) if i > 0]
    bounds = cuts + [n]
    pos = np.empty(n, dtype=np.int64)  # segment içindeki sıra
    seg_no = np.empty(n, dtype=np.int64)  # kaçıncı segment
    blocks = []
    for k, (a, b) in enumerate(zip(bounds[:-1], bounds[1:], strict=True)):
        blocks.append(_block(adj.iloc[a:b], p))
        pos[a:b] = np.arange(b - a)
        seg_no[a:b] = k
    feats = pd.concat(blocks)

    res = pd.concat([adj, feats], axis=1)
    res["data_break"] = brk.to_numpy()

    in_warmup = pos < (p.warmup_bars - 1)
    cols = res[["close", "ema20", "ema50", "rsi14", "atr14", "rel_volume"]]
    finite = np.isfinite(cols.to_numpy(dtype="float64")).all(axis=1)
    factor_ok = np.isfinite(res["adj_factor"].to_numpy()) & (res["adj_factor"].to_numpy() > 0)
    domain = (
        (res["close"].to_numpy() > 0.0)
        & (res["atr14"].to_numpy() > 0.0)
        & (res["rel_volume"].to_numpy() >= 0.0)
        & (res["rsi14"].to_numpy() >= 0.0)
        & (res["rsi14"].to_numpy() <= 100.0)
    )
    bad_value = ~(finite & factor_ok & domain)

    # Öncelik: ısınma (nedeni net), sonra bozuk değer
    reason = np.select(
        [in_warmup & (seg_no > 0), in_warmup, bad_value],
        [REASON_BREAK, REASON_WARMUP, REASON_BAD_VALUE],
        default="",
    )
    res["invalid_reason"] = reason
    res["is_valid"] = reason == ""
    return res