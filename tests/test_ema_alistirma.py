from  tradingbot import ema

def test_ema():
    fiyatlar = [10, 12, 14, 16, 18]
    n = 3
    beklenen = [10, 11.0, 12.5, 14.25, 16.125]
    
    assert ema.ema(fiyatlar, n) == beklenen