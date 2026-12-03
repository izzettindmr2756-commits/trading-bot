import pandas as pd

from tradingbot.data.validate import common_trading_days, validate_candles


def make_df(rows=None):
    base = [
        ("AAA", "2024-01-02", 10, 11, 9, 10.5, 10.5, 1000),
        ("AAA", "2024-01-03", 10.5, 11, 10, 10.8, 10.8, 1200),
        ("AAA", "2024-01-04", 10.8, 12, 10.5, 11.5, 11.5, 900),
    ]
    cols = ["symbol", "trade_date", "open", "high", "low", "close", "adj_close", "volume"]
    return pd.DataFrame(rows or base, columns=cols)


def rules(issues):
    return {i.rule for i in issues}


def test_temiz_veri_sorunsuz():
    clean, issues = validate_candles(make_df())
    assert len(clean) == 3
    assert issues == []


def test_negatif_fiyat_yakalanir():
    df = make_df()
    df.loc[1, "close"] = -1
    clean, issues = validate_candles(df)
    assert "fiyat_hacim" in rules(issues) and len(clean) == 2


def test_negatif_hacim_yakalanir():
    df = make_df()
    df.loc[0, "volume"] = -5
    clean, issues = validate_candles(df)
    assert "fiyat_hacim" in rules(issues) and len(clean) == 2


def test_low_buyuk_high_yakalanir():
    df = make_df()
    df.loc[2, ["low", "high"]] = [13, 12]
    clean, issues = validate_candles(df)
    assert "ohlc_tutarsiz" in rules(issues) and len(clean) == 2


def test_kapanis_high_ustunde_yakalanir():
    df = make_df()
    df.loc[0, "close"] = 12
    _clean, issues = validate_candles(df)
    assert "ohlc_tutarsiz" in rules(issues)


def test_nan_yakalanir():
    df = make_df()
    df.loc[1, "open"] = float("nan")
    clean, issues = validate_candles(df)
    assert "eksik_deger" in rules(issues) and len(clean) == 2


def test_mukerrer_tarih_ve_celisme():
    df = pd.concat([make_df(), make_df().iloc[[0]].assign(close=10.6, adj_close=10.6)])
    clean, issues = validate_candles(df)
    assert len(clean) == 3
    dup = next(i for i in issues if i.rule == "mukerrer_tarih")
    assert dup.count == 1 and "1 tarihte çelişen" in dup.detail


def test_asiri_sicrama_bayrak_ama_satir_silinmez():
    df = make_df()
    df.loc[2, ["open", "high", "low", "close", "adj_close"]] = [20, 21, 19, 20, 20]
    clean, issues = validate_candles(df)
    assert "asiri_sicrama" in rules(issues) and len(clean) == 3


def test_eksik_gun():
    df = make_df().drop(index=1)
    expected = {"2024-01-02", "2024-01-03", "2024-01-04"}
    _clean, issues = validate_candles(df, expected_dates=expected)
    miss = next(i for i in issues if i.rule == "eksik_gun")
    assert miss.count == 1 and "2024-01-03" in miss.detail


def test_listeleme_oncesi_gun_eksik_sayilmaz():
    df = make_df().iloc[1:]  # hisse 3 Ocak'ta başlıyor
    expected = {"2024-01-02", "2024-01-03", "2024-01-04"}
    _, issues = validate_candles(df, expected_dates=expected)
    assert "eksik_gun" not in rules(issues)


def test_duzeltme_degisimi_bilgi():
    df = make_df()
    df["adj_close"] = df["close"] * [0.9, 0.9, 1.0]
    _, issues = validate_candles(df)
    assert "duzeltme_degisimi" in rules(issues)


def test_bos_ve_eksik_sutun_cokmez():
    clean, issues = validate_candles(pd.DataFrame())
    assert clean.empty and "bos_veri" in rules(issues)
    clean, issues = validate_candles(make_df().drop(columns=["volume"]))
    assert clean.empty and "eksik_sutun" in rules(issues)


def test_bozuk_tarih_ve_metin_sayi_cokmez():
    df = make_df()
    df["trade_date"] = df["trade_date"].astype(object)
    df.loc[0, "trade_date"] = "tarih-degil"
    df["open"] = df["open"].astype(object)
    df.loc[1, "open"] = "abc"
    clean, issues = validate_candles(df)
    assert {"gecersiz_tarih", "eksik_deger"} <= rules(issues) and len(clean) == 1


def test_girdi_degismez_saf_fonksiyon():
    df = make_df()
    before = df.copy()
    validate_candles(df)
    pd.testing.assert_frame_equal(df, before)


def test_ortak_islem_gunleri_cogunluk():
    a = make_df()
    b = make_df().assign(symbol="BBB")
    c = make_df().assign(symbol="CCC").iloc[:2]
    days = common_trading_days([a, b, c])
    assert days == {"2024-01-02", "2024-01-03", "2024-01-04"}


def test_tek_hissede_olan_gun_birlesim_kuralinda_beklenir():
    a = make_df()
    b = make_df().assign(symbol="BBB")
    c = make_df().assign(symbol="CCC")
    extra = make_df().iloc[[0]].assign(trade_date="2024-01-05")
    a = pd.concat([a, extra])
    assert "2024-01-05" in common_trading_days([a, b, c])
    assert "2024-01-05" not in common_trading_days([a, b, c], min_share=0.5)
    _, issues = validate_candles(b, expected_dates=common_trading_days([a, b, c]) | {"2024-01-03"})
    assert "eksik_gun" not in rules(issues)  # b'nin son tarihi 01-04, 01-05 aralık dışı