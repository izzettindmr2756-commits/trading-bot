def ema(fiyatlar, n):
    """Fiyat listesi ve periyot alır, aynı uzunlukta EMA listesi döner."""
    if not fiyatlar:
        return []
    
    alpha = 2 / (n + 1)
    ema_listesi = []
    
    for i, fiyat in enumerate(fiyatlar):
        if i == 0:
            ema_degeri = fiyat
        else:
            ema_degeri = alpha * fiyat + (1 - alpha) * ema_listesi[-1]
        ema_listesi.append(ema_degeri)
        
    return ema_listesi