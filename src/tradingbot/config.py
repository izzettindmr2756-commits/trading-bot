from pathlib import Path

# Proje kök klasörü: config.py -> tradingbot -> src -> trading-bot
PROJE_KOKU = Path(__file__).resolve().parents[2]
DB_YOLU = PROJE_KOKU / "data" / "tradingbot.db"


HISSELER = ["THYAO", "ASELS", "BİMAS"]

# Faz 0'da seçtiğin fiyat kaynağının adı
KAYNAK = "yfinance"  