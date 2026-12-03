"""SQLite yazma/okuma katmanı. Hesap yapmaz.

Tüm sorgular parametreli (?). Tarih, ISO 'YYYY-MM-DD' metni olarak saklanır
(SQLite'ta ayrı DATE tipi yoktur; ISO metin doğru sıralanır).
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS candle (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol     TEXT    NOT NULL,
    trade_date TEXT    NOT NULL,
    open       REAL    NOT NULL CHECK (open > 0),
    high       REAL    NOT NULL CHECK (high > 0),
    low        REAL    NOT NULL CHECK (low > 0),
    close      REAL    NOT NULL CHECK (close > 0),
    adj_close  REAL    NOT NULL CHECK (adj_close > 0),
    volume     INTEGER NOT NULL CHECK (volume >= 0),
    source     TEXT    NOT NULL,
    CHECK (low <= high),
    UNIQUE (symbol, trade_date, source)
);
"""

UPSERT = """
INSERT INTO candle (symbol, trade_date, open, high, low, close, adj_close, volume, source)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(symbol, trade_date, source) DO UPDATE SET
    open = excluded.open,
    high = excluded.high,
    low = excluded.low,
    close = excluded.close,
    adj_close = excluded.adj_close,
    volume = excluded.volume;
"""


@contextmanager
def connect(db_path: str | Path) -> Iterator[sqlite3.Connection]:
    """Bağlantı açar; başarıda commit, hatada rollback yapar ve HER ZAMAN kapatır.

    (sqlite3'te 'with conn' yalnızca commit/rollback yapar, bağlantıyı kapatmaz.)
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)  # kilitliyse 30 sn bekle
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        with conn:
            yield conn
    finally:
        conn.close()


def init_db(db_path: str | Path) -> None:
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)


def upsert_candles(db_path: str | Path, df: pd.DataFrame, source: str = "yfinance") -> int:
    """Doğrulanmış mumları yazar. Döndürdüğü değer: işlenen satır sayısı."""
    init_db(db_path)
    if df.empty:
        return 0
    rows = [
        (str(r.symbol), str(r.trade_date), float(r.open), float(r.high), float(r.low),
         float(r.close), float(r.adj_close), int(r.volume), source)
        for r in df.itertuples(index=False)
    ]
    with connect(db_path) as conn:
        conn.executemany(UPSERT, rows)
    return len(rows)


def count_candles(db_path: str | Path, symbol: str | None = None) -> int:
    init_db(db_path)
    with connect(db_path) as conn:
        if symbol is None:
            return conn.execute("SELECT COUNT(*) FROM candle").fetchone()[0]
        return conn.execute("SELECT COUNT(*) FROM candle WHERE symbol = ?", (symbol,)).fetchone()[0]


def load_candles(db_path: str | Path, symbol: str, source: str = "yfinance") -> pd.DataFrame:
    """Bir hissenin mumlarını tarih sıralı DataFrame olarak döndürür (Faz 2 bunu kullanır)."""
    init_db(db_path)
    query = """
    SELECT symbol, trade_date, open, high, low, close, adj_close, volume, source
    FROM candle
    WHERE symbol = ? AND source = ?
    ORDER BY trade_date ASC;
    """
    with connect(db_path) as conn:
        df = pd.read_sql_query(query, conn, params=(symbol, source))
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    return df