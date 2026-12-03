"""Akış: fetch → validate → store. Çalıştırma: python -m tradingbot.data.ingest

Bir hissede hata olursa diğerleri devam eder. Sonunda kalite raporu yazdırılır.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from tradingbot.data.fetch import DataSourceError, fetch_daily_ohlcv
from tradingbot.data.store import count_candles, upsert_candles
from tradingbot.data.validate import Issue, common_trading_days, validate_candles

# GEÇİCİ örnek liste. Faz 0 kararına göre (Borsa İstanbul kaynağıyla doğrulayarak) değiştir.
DEFAULT_SYMBOLS = ["ASELS","THYAO","EREGL","TUPRS","BIMAS"]
DEFAULT_START = "2020-01-01"

Fetcher = Callable[[str, str, str], pd.DataFrame]


@dataclass
class SymbolReport:
    symbol: str
    fetched: int = 0
    stored: int = 0
    issues: list[Issue] = field(default_factory=list)
    error: str = ""


def run_ingest(
    symbols: list[str], start: str, end: str, db_path: str,
    fetcher: Fetcher = fetch_daily_ohlcv, pause: float = 0.0,
) -> list[SymbolReport]:
    reports = {s: SymbolReport(s) for s in symbols}
    raw: dict[str, pd.DataFrame] = {}

    # 1) Çek (hata olan hisse atlanır, rapora yazılır)
    for s in symbols:
        try:
            raw[s] = fetcher(s, start, end)
            reports[s].fetched = len(raw[s])
        except DataSourceError as exc:
            reports[s].error = str(exc)
        except Exception as exc:  # noqa: BLE001 - beklenmeyen hata da tüm akışı durdurmasınn
            reports[s].error = f"{s}: beklenmeyen hata ({type(exc).__name__}: {exc})"
        if pause:
            time.sleep(pause)

    # 2) Ortak işlem günleri (eksik gün denetimi için)
    expected = common_trading_days(list(raw.values()))

    # 3) Doğrula + yaz
    for s, df in raw.items():
        clean, issues = validate_candles(df, expected_dates=expected)
        reports[s].issues = issues
        try:
            reports[s].stored = upsert_candles(db_path, clean)
        except Exception as exc:  # noqa: BLE001 - bir hissenin yazma hatası diğerlerini durdurmasın
            reports[s].error = f"{s}: veritabanı hatası ({type(exc).__name__}: {exc})"
    return list(reports.values())


def print_report(reports: list[SymbolReport], db_path: str) -> None:
    print(f"\n{'HİSSE':<8}{'ÇEKİLEN':>9}{'YAZILAN':>9}{'SORUN':>7}  DURUM")
    print("-" * 60)
    for r in reports:
        status = f"HATA: {r.error}" if r.error else "tamam"
        print(f"{r.symbol:<8}{r.fetched:>9}{r.stored:>9}{len(r.issues):>7}  {status}")
    print("-" * 60)
    print(f"Tabloda toplam satır: {count_candles(db_path)}")
    for r in reports:
        for issue in r.issues:
            print(f"  {issue}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="BIST günlük veri alımı")
    p.add_argument("--symbols", nargs="+", default=DEFAULT_SYMBOLS)
    p.add_argument("--start", default=DEFAULT_START)
    p.add_argument("--end", default=date.today().isoformat(), help="dahil değil (dışlayıcı)")
    p.add_argument("--db", default="data/tradingbot.db")
    args = p.parse_args(argv)

    reports = run_ingest(args.symbols, args.start, args.end, args.db, pause=0.5)
    print_report(reports, args.db)
    return 0 if any(r.stored for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())