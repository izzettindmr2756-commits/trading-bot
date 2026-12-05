# src/tradingbot/backtest/splits.py
"""Zaman bölme ve dokunulmamış test dönemi kilidi (Faz 3, saf çekirdek).

Kurallar (v1.1 §7 & Faz 3):
- Geliştirme (dev) -> Doğrulama (val) -> Dokunulmamış Test (test) ayrımı kesindir.
- 'test' bölmesi final=True olmadan açılamaz; açıldığında logging üzerinden uyarıyla
  kayıt altına alınır (test dönemine tek sefer bakma kuralı).
- Saf çekirdek: ağ, SQLite ve disk I/O yoktur; yalnızca SplitConfig ve DataFrame alır.
"""

from __future__ import annotations

import logging
from datetime import date

import pandas as pd

from tradingbot.config import SplitConfig

logger = logging.getLogger(__name__)

VALID_SPLITS = ("dev", "val", "test")


def get_split_bounds(
    splits: SplitConfig,
    split_name: str,
    *,
    final: bool = False,
) -> tuple[date, date]:
    """İstenen zaman bölmesinin (başlangıç, bitiş) tarihlerini döndürür.

    'test' bölmesi final=True verilmeden çağrılırsa PermissionError fırlatır.
    """
    name = split_name.strip().lower()
    if name not in VALID_SPLITS:
        raise ValueError(
            f"Geçersiz bölme adı: {split_name!r}. Geçerli seçenekler: {VALID_SPLITS}"
        )

    if name == "dev":
        return (splits.dev_start, splits.dev_end)
    if name == "val":
        return (splits.val_start, splits.val_end)

    # name == "test"
    if not final:
        raise PermissionError(
            "Dokunulmamış 'test' bölmesi kilitlidir! Yalnızca final=True ile açılabilir."
        )
    logger.warning(
        "TEST BÖLMESİ AÇILDI (final=True): %s .. %s. "
        "Bu döneme yalnızca bir kez bakılmalı, parametre ayarlanmamalıdır.",
        splits.test_start.isoformat(),
        splits.test_end.isoformat(),
    )
    return (splits.test_start, splits.test_end)


def slice_by_split(
    df: pd.DataFrame,
    splits: SplitConfig,
    split_name: str,
    *,
    final: bool = False,
    date_col: str = "trade_date",
) -> pd.DataFrame:
    """DataFrame'i istenen zaman bölmesine göre (sınırlar dahil) filtreler.

    Girdi DataFrame'ini değiştirmez; indeksi sıfırlanmış yeni bir kopya döndürür.
    """
    if df is None:
        raise ValueError("df None olamaz")
    if date_col not in df.columns:
        raise ValueError(f"Tarih sütunu bulunamadı: {date_col!r}")

    start_d, end_d = get_split_bounds(splits, split_name, final=final)

    if df.empty:
        return df.copy()

    parsed = pd.to_datetime(df[date_col], errors="coerce")
    if parsed.isna().any():
        raise ValueError(f"{date_col!r} sütununda geçersiz/boş tarih değerleri var")

    dates = parsed.dt.date
    mask = (dates >= start_d) & (dates <= end_d)
    return df.loc[mask].reset_index(drop=True).copy()