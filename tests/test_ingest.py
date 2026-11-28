import pandas as pd

from tradingbot.data.fetch import DataSourceError
from tradingbot.data.ingest import run_ingest
from tradingbot.data.store import count_candles


def fake_fetcher(symbol, start, end):
    if symbol == "HATA":
        raise DataSourceError("ağ yok")
    if symbol == "PATLA":
        raise RuntimeError("beklenmeyen")
    dates = pd.bdate_range("2024-01-01", periods=10).strftime("%Y-%m-%d")
    df = pd.DataFrame({"symbol": symbol, "trade_date": dates,
                       "open": 10.0, "high": 11.0, "low": 9.0, "close": 10.5,
                       "adj_close": 10.5, "volume": 1000})
    if symbol == "BOZUK":
        df.loc[3, "close"] = -1  # bozuk satır
    return df


def test_bir_hisse_hata_verse_digerleri_devam(tmp_path):
    db = str(tmp_path / "t.db")
    reports = run_ingest(["AAA", "HATA", "PATLA", "BOZUK"], "2024-01-01", "2024-02-01", db, fetcher=fake_fetcher)
    by = {r.symbol: r for r in reports}
    assert by["HATA"].error and by["PATLA"].error
    assert by["AAA"].stored == 10 and not by["AAA"].error
    assert by["BOZUK"].stored == 9 and by["BOZUK"].issues  # bozuk satır raporlandı, çökmedi
    assert count_candles(db) == 19


def test_iki_ardisik_ingest_ayni_satir_sayisi(tmp_path):
    db = str(tmp_path / "t.db")
    run_ingest(["AAA", "BBB"], "2024-01-01", "2024-02-01", db, fetcher=fake_fetcher)
    n1 = count_candles(db)
    run_ingest(["AAA", "BBB"], "2024-01-01", "2024-02-01", db, fetcher=fake_fetcher)
    assert n1 == 20 and count_candles(db) == n1