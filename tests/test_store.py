import sqlite3

import pandas as pd
import pytest

from tradingbot.data.store import count_candles, init_db, load_candles, upsert_candles


def sample(symbol="AAA", close=10.5):
    return pd.DataFrame({
        "symbol": [symbol] * 2,
        "trade_date": ["2024-01-02", "2024-01-03"],
        "open": [10.0, 10.5], "high": [11.0, 11.0], "low": [9.0, 10.0],
        "close": [close, 10.8], "adj_close": [close, 10.8], "volume": [1000, 1200],
    })


def test_idempotency_iki_yazim_ayni_satir_sayisi(tmp_path):
    db = tmp_path / "t.db"
    upsert_candles(db, sample())
    first = count_candles(db)
    upsert_candles(db, sample())
    assert first == 2 and count_candles(db) == 2


def test_upsert_degeri_gunceller(tmp_path):
    db = tmp_path / "t.db"
    upsert_candles(db, sample(close=10.5))
    upsert_candles(db, sample(close=10.6))
    df = load_candles(db, "AAA")
    assert count_candles(db) == 2 and df.loc[0, "close"] == pytest.approx(10.6)


def test_load_siralı_datetime_ve_sembol_filtresi(tmp_path):
    db = tmp_path / "t.db"
    upsert_candles(db, sample("AAA").iloc[::-1])
    upsert_candles(db, sample("BBB"))
    df = load_candles(db, "AAA")
    assert list(df["symbol"].unique()) == ["AAA"]
    assert df["trade_date"].is_monotonic_increasing
    assert pd.api.types.is_datetime64_any_dtype(df["trade_date"])


def test_bos_df_sifir_yazar(tmp_path):
    assert upsert_candles(tmp_path / "t.db", sample().iloc[0:0]) == 0


def test_db_kisiti_bozuk_satiri_reddeder(tmp_path):
    db = tmp_path / "t.db"
    bad = sample()
    bad.loc[0, "low"] = 50  # low > high
    with pytest.raises(sqlite3.IntegrityError):
        upsert_candles(db, bad)
    assert count_candles(db) == 0  # rollback


def test_sql_enjeksiyonu_etkisiz(tmp_path):
    db = tmp_path / "t.db"
    init_db(db)
    upsert_candles(db, sample())
    assert load_candles(db, "AAA'; DROP TABLE candle;--").empty
    assert count_candles(db) == 2