# tests/test_indicators.py
"""indicators.py testleri.

1) Golden: elle hesaplanabilir küçük serilerde beklenen değerler.
2) Gerçek hayat: temettü, bedelsiz, kaynak çelişkisi, işlem boşluğu.
3) Kesme testi: veriyi T'de kesince T'ye kadar her değer aynı kalır.
Sentetik veri sabit tohumla üretilir; testler veritabanına dokunmaz.
"""

import math

import numpy as np
import pandas as pd
import pytest

from tradingbot.indicators import (
    FEATURE_COLUMNS,
    IndicatorParams,
    atr,
    compute_features,
    detect_breaks,
    detect_phantom_candles,
    ema,
    rel_volume,
    rsi,
    to_adjusted_ohlc,
)

PRICE_COLS = ["open", "high", "low", "close", "adj_close"]


# --- Sentetik veri yardımcıları -----------------------------------------------
def make_ohlcv(n: int = 300, seed: int = 0) -> pd.DataFrame:
    """Kesintisiz, düzeltmesiz sentetik hisse (adj_close == close)."""
    rng = np.random.default_rng(seed)
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0003, 0.012, n)))
    open_ = close * (1.0 + rng.normal(0.0, 0.002, n))
    high = np.maximum(open_, close) * (1.0 + rng.uniform(0.001, 0.01, n))
    low = np.minimum(open_, close) * (1.0 - rng.uniform(0.001, 0.01, n))
    return pd.DataFrame(
        {
            "symbol": "TEST",
            "trade_date": pd.bdate_range("2020-01-01", periods=n),
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "adj_close": close,
            "volume": rng.lognormal(12.0, 0.4, n),
            "source": "test",
        }
    )


def with_dividend(df: pd.DataFrame, ex_idx: int, pct: float) -> pd.DataFrame:
    """Gerçekçi temettü: ham fiyat ex-date'te pct kadar düşer, adj_close sürekli kalır.

    Ex-date öncesi ham open/high/low/close = düzeltilmiş / (1 - pct).
    """
    out = df.copy()
    pre = out.index < ex_idx
    for col in ["open", "high", "low", "close"]:
        out.loc[pre, col] = out.loc[pre, col] / (1.0 - pct)
    return out


def with_unadjusted_bonus(df: pd.DataFrame, idx: int, ratio: float) -> pd.DataFrame:
    """Kaynak bedelsizi HİÇ düzeltmemiş: idx'ten itibaren tüm fiyatlar ratio'ya bölünür."""
    out = df.copy()
    post = out.index >= idx
    for col in PRICE_COLS:
        out.loc[post, col] = out.loc[post, col] / ratio
    return out


def with_cancelled_session(df: pd.DataFrame, idx: int, drop: float = 0.90) -> pd.DataFrame:
    """8 Şubat 2023 gibi: idx günü iptal edildi ama kaynakta düz ve hacimsiz sahte mum kaldı.

    Mum: O=H=L=C = önceki kapanış * drop, hacim 4 lot.
    """
    out = df.copy()
    for col in PRICE_COLS:
        out.loc[idx, col] = df.loc[idx - 1, "close"] * drop
    out.loc[idx, "volume"] = 4.0
    return out


def feats(df: pd.DataFrame, **kw) -> pd.DataFrame:
    return compute_features(df, IndicatorParams(**kw) if kw else None)


# =============================================================================
# 1) GOLDEN TESTLER (elle hesap)
# =============================================================================
def test_ema_golden():
    # span=3 -> alpha=0.5: 10 | 10.5 | 11.25 | 12.125 | 13.0625; ilk n-1 = 2 değer NaN
    out = ema(pd.Series([10.0, 11.0, 12.0, 13.0, 14.0]), 3)
    assert out.isna().tolist() == [True, True, False, False, False]
    np.testing.assert_allclose(out.iloc[2:].to_numpy(), [11.25, 12.125, 13.0625], rtol=0, atol=1e-12)


def test_rsi_wilder_golden():
    # n=2, alpha=0.5. kazanç: -,1,0,2  kayıp: -,0,1,0
    # idx2: ortG=0.5 ortK=0.5 -> RS=1 -> 50 | idx3: ortG=1.25 ortK=0.25 -> RS=5 -> 100-100/6
    out = rsi(pd.Series([10.0, 11.0, 10.0, 12.0]), 2)
    assert out.isna().tolist() == [True, True, False, False]
    assert out.iloc[2] == pytest.approx(50.0, abs=1e-12)
    assert out.iloc[3] == pytest.approx(100.0 - 100.0 / 6.0, abs=1e-12)


def test_rsi_edge_cases_are_pinned():
    rising = rsi(pd.Series([1.0, 2.0, 3.0, 4.0, 5.0]), 2)  # kayıp hep 0
    flat = rsi(pd.Series([5.0, 5.0, 5.0, 5.0, 5.0]), 2)  # kazanç ve kayıp 0
    falling = rsi(pd.Series([5.0, 4.0, 3.0, 2.0, 1.0]), 2)  # kazanç hep 0
    assert rising.iloc[2:].tolist() == [100.0, 100.0, 100.0]
    assert flat.iloc[2:].tolist() == [50.0, 50.0, 50.0]
    assert falling.iloc[2:].tolist() == [0.0, 0.0, 0.0]


def test_atr_wilder_golden():
    # TR: NaN | max(3,|13-10|,|10-10|)=3 | max(2,|12-12|,|10-12|)=2 | max(3,|15-11|,|12-11|)=4
    # n=2: idx2 = 0.5*3+0.5*2 = 2.5 ; idx3 = 0.5*2.5+0.5*4 = 3.25
    d = pd.DataFrame(
        {"high": [11.0, 13.0, 12.0, 15.0], "low": [9.0, 10.0, 10.0, 12.0], "close": [10.0, 12.0, 11.0, 14.0]}
    )
    out = atr(d, 2)
    assert out.isna().tolist() == [True, True, False, False]
    assert out.iloc[2] == pytest.approx(2.5, abs=1e-12)
    assert out.iloc[3] == pytest.approx(3.25, abs=1e-12)


def test_atr_counts_overnight_gap():
    # Gece boşluğu: H-L yalnızca 1 ama |H - önceki kapanış| = 6 (TR bunu görmeli)
    d = pd.DataFrame(
        {"high": [10.0, 16.0, 16.5], "low": [9.0, 15.0, 15.5], "close": [10.0, 15.5, 16.0]}
    )
    # TR: NaN | 6 | max(1, 1, 0)=1 -> idx2 = 0.5*6 + 0.5*1 = 3.5
    assert atr(d, 2).iloc[2] == pytest.approx(3.5, abs=1e-12)


def test_rel_volume_excludes_today_from_baseline():
    # idx3: taban = ort(100,100,100) = 100 -> 300/100 = 3 (bugün dahil olsaydı 300/150=2)
    out = rel_volume(pd.Series([100.0, 100.0, 100.0, 300.0]), 3)
    assert out.isna().tolist() == [True, True, True, False]
    assert out.iloc[3] == pytest.approx(3.0, abs=1e-12)


def test_rel_volume_zero_baseline_is_nan_not_inf():
    out = rel_volume(pd.Series([0.0, 0.0, 0.0, 50.0]), 3)
    assert math.isnan(out.iloc[3])


def test_to_adjusted_ohlc_scales_ohl_with_factor():
    d = pd.DataFrame(
        {
            "open": [100.0, 50.0], "high": [110.0, 55.0], "low": [95.0, 48.0],
            "close": [100.0, 50.0], "adj_close": [90.0, 50.0], "volume": [1.0, 1.0],
        }
    )
    out = to_adjusted_ohlc(d)
    assert out["adj_factor"].tolist() == pytest.approx([0.9, 1.0])
    assert out["open"].tolist() == pytest.approx([90.0, 50.0])
    assert out["high"].tolist() == pytest.approx([99.0, 55.0])
    assert out["low"].tolist() == pytest.approx([85.5, 48.0])
    assert out["close"].tolist() == pytest.approx([90.0, 50.0])
    assert out["close_raw"].tolist() == [100.0, 50.0]  # özgün kapanış korunur


def test_to_adjusted_ohlc_rejects_double_adjustment():
    d = to_adjusted_ohlc(make_ohlcv(5))
    with pytest.raises(ValueError):
        to_adjusted_ohlc(d)


# =============================================================================
# 2) GERÇEK HAYAT SENARYOLARI
# =============================================================================
def test_dividend_exdate_gives_same_indicators_as_continuous_series():
    """Temettü günü ham fiyat %8 düşer; düzeltilmiş evrende hiçbir şey olmamış gibidir."""
    base = make_ohlcv(300)
    div = with_dividend(base, ex_idx=200, pct=0.08)

    f_base, f_div = compute_features(base), compute_features(div)

    assert not f_div["data_break"].any()  # normal temettü kırılma sayılmaz
    assert f_div["adj_factor"].iloc[199] == pytest.approx(0.92, abs=1e-12)
    assert f_div["adj_factor"].iloc[200] == pytest.approx(1.0, abs=1e-12)
    pd.testing.assert_frame_equal(
        f_base[[*FEATURE_COLUMNS, "is_valid"]], f_div[[*FEATURE_COLUMNS, "is_valid"]]
    )


def test_naive_atr_on_raw_prices_would_be_inflated_by_dividend():
    """Düzeltme olmadan ATR ex-date'te sahte sıçrar; compute_features sıçramaz."""
    div = with_dividend(make_ohlcv(300), ex_idx=200, pct=0.08)
    naive = atr(div, 14)  # ham high/low/close
    fixed = compute_features(div)["atr14"]

    naive_jump = naive.iloc[200] / naive.iloc[199]
    fixed_jump = fixed.iloc[200] / fixed.iloc[199]
    assert naive_jump > 1.3
    assert fixed_jump < 1.2


def test_correctly_adjusted_bonus_issue_is_just_a_continuous_series():
    """Kaynak bedelsizi doğru düzeltmişse (close ve adj_close) seri sürekli görünür."""
    out = compute_features(make_ohlcv(300))
    assert not out["data_break"].any()
    assert out["is_valid"].sum() == 300 - 149


def test_unadjusted_bonus_issue_breaks_series_and_restarts_warmup():
    """600% bedelsiz (7:1) hiç düzeltilmemiş: fiyat bir günde %85.7 düşer."""
    base = make_ohlcv(420)
    bad = with_unadjusted_bonus(base, idx=200, ratio=7.0)
    out = compute_features(bad)
    warm = IndicatorParams().warmup_bars  # 150

    assert out.index[out["data_break"]].tolist() == [200]
    assert out["is_valid"].iloc[:200].sum() == 200 - (warm - 1)  # öncesi etkilenmez
    # Kırılma satırından sonraki ısınma boyunca geçersiz ve nedeni belli
    window = out.iloc[200 : 200 + warm - 1]
    assert not window["is_valid"].any()
    assert set(window["invalid_reason"]) == {"veri_kirilmasi"}
    assert out["is_valid"].iloc[200 + warm - 1 :].all()  # sonra yeniden geçerli


def test_post_break_values_are_computed_from_post_break_data_only():
    """Kırılma öncesi veri sonrasına sızmaz: değerler dilimin tek başına hesabıyla aynı."""
    bad = with_unadjusted_bonus(make_ohlcv(420), idx=200, ratio=7.0)
    full = compute_features(bad)
    alone = compute_features(bad.iloc[200:].reset_index(drop=True))
    cols = [*FEATURE_COLUMNS, "is_valid"]
    pd.testing.assert_frame_equal(
        full.iloc[200:][cols].reset_index(drop=True), alone[cols]
    )


def test_close_vs_adj_close_inconsistency_is_a_break():
    """Bölünme close'a uygulanmış ama adj_close'a uygulanmamış (veya tersi): oran sıçrar."""
    df = make_ohlcv(300)
    pre = df.index < 150
    df.loc[pre, "adj_close"] = df.loc[pre, "adj_close"] * 7.0  # adj_close ölçeği tutarsız
    out = compute_features(df)
    assert out.index[out["data_break"]].tolist() == [150]


def test_long_trading_gap_is_a_break_but_holiday_is_not():
    df = make_ohlcv(300)
    holiday = df.drop(index=range(100, 106)).reset_index(drop=True)  # ~8 takvim günü (bayram)
    halted = df.drop(index=range(100, 125)).reset_index(drop=True)  # ~5 hafta işlem durması
    assert not compute_features(holiday)["data_break"].any()
    out = compute_features(halted)
    assert out.index[out["data_break"]].tolist() == [100]


def test_legal_limit_moves_are_not_a_break():
    """Günlük fiyat marjı sınırındaki gerçek hareketler (±%10) kırılma sayılmamalı."""
    df = make_ohlcv(300)
    for k, mult in ((120, 1.10), (180, 0.90), (240, 1.10)):  # tavan, taban, tavan
        df.loc[df.index >= k, PRICE_COLS] = df.loc[df.index >= k, PRICE_COLS] * mult
    assert not compute_features(df)["data_break"].any()


def _scaled_after(df: pd.DataFrame, idx: int, target_close: float) -> pd.DataFrame:
    """idx ve sonrasını, idx kapanışı target_close olacak biçimde ölçekle."""
    out = df.copy()
    factor = target_close / out.loc[idx, "close"]
    for col in PRICE_COLS:
        out.loc[out.index >= idx, col] = out.loc[out.index >= idx, col] * factor
    return out


def test_cancelled_session_candle_is_excluded_and_not_tradable():
    """15 Şubat 2023 olayı: sahte mum hesaplamadan çıkar, gün hiç yokmuş gibi olur."""
    base = make_ohlcv(300)
    # Gerçek hareket: 199 -> 201 arası +%10; arada iptal edilen 200 günü
    base = _scaled_after(base, 201, base.loc[199, "close"] * 1.10)
    faked = with_cancelled_session(base, 200)

    out = compute_features(faked)
    assert out.index[~out["tradable"]].tolist() == [200]
    assert out.loc[200, "invalid_reason"] == "sahte_mum"
    assert not out.loc[200, "is_valid"]
    assert out.loc[200, FEATURE_COLUMNS].isna().all()  # hesaba girmedi
    assert not out["data_break"].any()  # sahte +%22 hareket görünmez, gerçek +%10 kalır

    # Gün hiç yokmuş gibi: sahte satır silinmiş veriyle birebir aynı göstergeler
    clean = compute_features(faked.drop(index=200).reset_index(drop=True))
    got = out.drop(index=200).reset_index(drop=True)
    cols = [*FEATURE_COLUMNS, "is_valid", "data_break"]
    pd.testing.assert_frame_equal(got[cols], clean[cols])


def test_flat_candle_with_normal_volume_is_not_phantom():
    """Düz ama normal hacimli mum gerçek (sakin) bir gündür; hayalet sayılmaz."""
    df = make_ohlcv(300)
    for col in PRICE_COLS:
        df.loc[200, col] = df.loc[199, "close"]
    assert not detect_phantom_candles(to_adjusted_ohlc(df)).any()
    assert compute_features(df)["tradable"].all()


def test_thin_volume_with_normal_range_is_not_phantom():
    df = make_ohlcv(300)
    df.loc[200, "volume"] = 4.0  # hacim ucuz ama O/H/L/C normal aralıkta
    assert not detect_phantom_candles(to_adjusted_ohlc(df)).any()


def test_phantom_detection_is_silent_during_first_window():
    """İlk vol_window satırda taban yok: hiçbir şey işaretlenmez (kesme testi güvenli)."""
    df = with_cancelled_session(make_ohlcv(60), 10)
    assert not detect_phantom_candles(to_adjusted_ohlc(df)).iloc[:20].any()


def test_unadjusted_50_percent_bonus_is_a_break():
    """%50 bedelsiz düzeltilmemişse fiyat 1/1.5 olur (-%33): kırılma sayılmalı."""
    out = compute_features(with_unadjusted_bonus(make_ohlcv(300), idx=200, ratio=1.5))
    assert out.index[out["data_break"]].tolist() == [200]


def test_dividend_step_below_threshold_is_not_a_break_but_above_is():
    df = make_ohlcv(300)
    ok = compute_features(with_dividend(df, 200, 0.10))  # %10 temettü: normal
    bad = compute_features(with_dividend(df, 200, 0.45))  # %45 "temettü": şüpheli
    assert not ok["data_break"].any()
    assert bad.index[bad["data_break"]].tolist() == [200]


# =============================================================================
# 3) ISINMA / is_valid
# =============================================================================
def test_default_warmup_is_three_times_slow_ema():
    out = compute_features(make_ohlcv(300))
    assert IndicatorParams().warmup_bars == 150
    assert int(out["is_valid"].to_numpy().argmax()) == 149
    assert set(out["invalid_reason"].iloc[:149]) == {"isinma"}
    assert set(out["invalid_reason"].iloc[149:]) == {""}


def test_settle_multiple_one_reproduces_contract_minimum():
    out = feats(make_ohlcv(300), settle_multiple=1)
    assert int(out["is_valid"].to_numpy().argmax()) == 49  # EMA50 ilk geçerli satır


def test_values_exist_before_is_valid_but_are_not_trusted():
    out = compute_features(make_ohlcv(300))
    assert out["ema50"].iloc[:49].isna().all()
    assert out["ema50"].iloc[49:].notna().all()  # sözleşme: ilk n-1 değer NaN
    assert not out["is_valid"].iloc[49:149].any()  # ama güvenilmez: tohum etkisi


def test_seed_influence_justifies_longer_settle_period():
    """İlk fiyat %50 farklıysa EMA50 ilk geçerli satırda belirgin, 150. satırda ihmal edilebilir."""
    a = make_ohlcv(300)["close"]
    b = a.copy()
    b.iloc[0] = a.iloc[0] * 1.5
    ea, eb = ema(a, 50), ema(b, 50)
    rel = lambda i: abs(ea.iloc[i] - eb.iloc[i]) / ea.iloc[i]
    assert rel(49) > 0.03
    assert rel(149) < 0.003


def test_bad_numbers_flag_the_row_instead_of_raising():
    df = make_ohlcv(300)
    df.loc[200, "adj_close"] = np.nan  # kaynak boş değer verdi
    df.loc[250, "volume"] = 0.0  # hacimsiz gün meşrudur
    out = compute_features(df)
    assert not out.loc[200, "is_valid"]
    assert out.loc[200, "invalid_reason"] == "gecersiz_deger"
    assert out.loc[250, "is_valid"]  # rel_volume = 0 geçerli
    assert out.loc[250, "rel_volume"] == 0.0


# =============================================================================
# 4) KESME TESTİ (sızıntı yok)
# =============================================================================
def _messy() -> pd.DataFrame:
    """Temettü (120), düzeltilmemiş bedelsiz (200) ve işlem boşluğu (260-290) birlikte."""
    df = with_dividend(make_ohlcv(380, seed=3), ex_idx=120, pct=0.07)
    df = with_unadjusted_bonus(df, idx=200, ratio=3.0)
    return df.drop(index=range(260, 291)).reset_index(drop=True)


def test_cut_test_features_unchanged_when_data_is_truncated():
    df = _messy()
    full = compute_features(df)
    assert full["data_break"].sum() == 2  # bedelsiz + boşluk gerçekten tetiklendi
    for t in (100, 119, 120, 199, 200, 201, 259, 260, 300, len(df) - 1):
        cut = compute_features(df.iloc[: t + 1])
        pd.testing.assert_frame_equal(full.iloc[: t + 1].reset_index(drop=True), cut)


def test_cut_test_with_cancelled_session_candle():
    """Hayalet mum tespiti nedensel: kesince geçmiş değişmez (mumun öncesi ve sonrasında kes)."""
    df = with_cancelled_session(make_ohlcv(320, seed=8), 230)
    full = compute_features(df)
    assert full.index[~full["tradable"]].tolist() == [230]
    for t in (200, 229, 230, 231, 260, len(df) - 1):
        cut = compute_features(df.iloc[: t + 1])
        pd.testing.assert_frame_equal(full.iloc[: t + 1].reset_index(drop=True), cut)


def test_future_data_cannot_change_past_features():
    df = _messy()
    t = 230
    base = compute_features(df).iloc[: t + 1]
    tampered = df.copy()
    for col in PRICE_COLS + ["volume"]:
        tampered.loc[t + 1 :, col] = tampered.loc[t + 1 :, col] * 50.0  # gelecekte felaket
    after = compute_features(tampered).iloc[: t + 1]
    pd.testing.assert_frame_equal(base, after)


# =============================================================================
# 5) GİRDİ SÖZLEŞMESİ
# =============================================================================
def test_output_contains_signal_contract_columns():
    out = compute_features(make_ohlcv(60))
    for col in ["close", "ema20", "ema50", "rsi14", "atr14", "rel_volume", "is_valid"]:
        assert col in out.columns
    assert out["is_valid"].dtype == bool


def test_does_not_mutate_input_and_sorts_by_date():
    df = make_ohlcv(120)
    shuffled = df.sample(frac=1.0, random_state=1).reset_index(drop=True)
    snapshot = shuffled.copy(deep=True)
    out = compute_features(shuffled)
    pd.testing.assert_frame_equal(shuffled, snapshot)  # girdi değişmedi
    pd.testing.assert_frame_equal(out, compute_features(df))  # sıra fark etmez


def test_empty_frame_returns_columns_without_error():
    out = compute_features(make_ohlcv(5).iloc[0:0])
    assert out.empty
    assert "is_valid" in out.columns and "ema20" in out.columns


def test_input_errors_are_loud():
    good = make_ohlcv(60)
    with pytest.raises(ValueError):
        compute_features(None)
    with pytest.raises(ValueError):
        compute_features(good.drop(columns=["volume"]))
    with pytest.raises(ValueError):
        compute_features(pd.concat([good, good.assign(symbol="OTHER")]))
    with pytest.raises(ValueError):
        compute_features(pd.concat([good, good.iloc[[5]]]))  # tekrarlı trade_date


def test_detect_breaks_is_causal_and_ignores_normal_noise():
    adj = to_adjusted_ohlc(make_ohlcv(300))
    brk = detect_breaks(adj)
    assert not brk.any()  # sentetik günlük %1.2 oynaklık kırılma değildir


def test_params_validation():
    with pytest.raises(ValueError):
        IndicatorParams(ema_fast=50, ema_slow=20)
    with pytest.raises(ValueError):
        IndicatorParams(rsi_period=1)
    with pytest.raises(ValueError):
        IndicatorParams(settle_multiple=0)
    with pytest.raises(ValueError):
        IndicatorParams(max_daily_move=0.0)
    with pytest.raises(ValueError):
        IndicatorParams(phantom_volume_frac=1.0)