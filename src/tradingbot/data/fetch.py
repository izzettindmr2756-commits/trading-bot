"""Yalnızca ağ katmanı: ham veriyi DataFrame olarak getirir. Hesap/doğrulama yok.

Not: 'end' tarihi yfinance'ta DAHİL DEĞİLDİR (dışlayıcı).
"""
from __future__ import annotations

import pandas as pd

OUTPUT_COLUMNS = ["symbol", "trade_date", "open", "high", "low", "close", "adj_close", "volume"]
RENAME_MAP = {
    "Open": "open", "High": "high", "Low": "low",
    "Close": "close", "Adj Close": "adj_close", "Volume": "volume",
}


class DataSourceError(Exception):
    """Veri kaynağı hatası (ağ, boş yanıt, beklenmeyen biçim)."""


def to_ticker(symbol: str) -> str:
    s = symbol.strip().upper()
    return s if s.endswith(".IS") else f"{s}.IS"


def fetch_daily_ohlcv(symbol: str, start: str, end: str, timeout: int = 20) -> pd.DataFrame:
    """Tek BIST hissesi için günlük OHLCV. Hata durumunda DataSourceError fırlatır."""
    import yfinance as yf  # ağ bağımlılığı yalnızca burada

    ticker = to_ticker(symbol)
    clean_symbol = ticker.removesuffix(".IS")
    try:
        df = yf.download(
            ticker, start=start, end=end, interval="1d",
            auto_adjust=False,   # ham Close ve Adj Close ayrı gelsin
            progress=False, threads=False, timeout=timeout,
        )
    except Exception as exc:  # kütüphane çeşitli istisnalar fırlatabilir
        raise DataSourceError(f"{ticker}: veri çekilemedi ({type(exc).__name__}: {exc})") from exc

    if df is None or df.empty:
        raise DataSourceError(f"{ticker}: kaynak boş veri döndürdü (sembol/ağ/limit?)")

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    df = df.reset_index()
    date_col = df.columns[0]  # 'Date' (bazı sürümlerde 'Datetime')
    df["trade_date"] = pd.to_datetime(df[date_col]).dt.strftime("%Y-%m-%d")
    df["symbol"] = clean_symbol
    df = df.rename(columns=RENAME_MAP)

    missing = [c for c in OUTPUT_COLUMNS if c not in df.columns]
    if missing:
        raise DataSourceError(f"{ticker}: beklenen sütunlar yok: {missing}")
    return df[OUTPUT_COLUMNS].copy()