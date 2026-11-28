## Faz 0 — Hazırlık, Fizibilite ve Mimari Kararlar (12–22 Kasım 2026)

### Alınan Kararlar
- **Fiyat Verisi (`yfinance`):** Günlük swing stratejisi için `.IS` uzantılı OHLCV verileri yeterli görüldü (`yf_deneme.py`). Resmî BIST DataStore ücretli/kısıtlı olduğu için `yfinance` seçildi; bedelsiz ve temettü düzeltmelerinin (`Adj Close`) doğruluğu Faz 1'de kontrol edilecek.
- **Haber Kaynağı ve Kısıtlılık Çözümü:** BIST/KAP tarafında bireysel geliştiricilere açık resmî bir haber API'si yok. Mevcut `pykap` kütüphanesi 2022'de güncelleme almayı bıraktığı ve güncel KAP altyapısıyla çalışmadığı için elendi. AA, Bloomberg HT gibi genel ekonomi RSS akışları ise sadece son 24–48 saati tuttuğundan backtest'e uygun bulunmadı. Bu kısıtlar nedeniyle iki aşamalı özel bir yapı kuruldu:
  - *Backtest (Ana Kaynak):* Tarihsel derinlik ve kesin yayın saati (`publishDate`) sağladığı için KAP web arayüzünün arka planda kullandığı kamuya açık JSON uç noktalarına doğrudan istek atılmasına karar verildi (`kap_haber_cek.py`, `olcum.py`). İç API kazıma yapıldığı için sunucuyu yormamak adına 2–5 sn gecikme, User-Agent rotasyonu ve hisse bazlı günlük istek kotası zorunlu tutuldu.
  - *Canlı Akış / Plan B:* KAP uç noktasında IP engeli veya yapı değişikliği yaşanırsa, yorumsuz kurumsal özet sunan **Foreks Haber** kaynaklı Google News RSS akışı devreye alınacak.
- **Duygu Analizi (LLM API):** 8 GB RAM ve GPU'suz donanım kısıtı nedeniyle ilk aşamada yerel model yerine LLM API ile skor üretilecek. KAP form kalıpları temizlenerek kayıt başına ~300 token sınırı getirildi. Yerel Hugging Face modeli zaman kalırsa kıyaslama için değerlendirilecek; `sentiment` modülü tek arayüz arkasında soyutlanacak.

### Yapılanlar
- Özel GitHub deposu, `venv`, `.gitignore` (kök `/data/` kuralı) ve proje iskeleti kuruldu; `scratch/` içindeki geçici deneme dosyaları temizlendi.
- Saf Python ve `pandas` ile EMA20 hesaplaması yazıldı, elle hesaplanan golden test doğrulandı.

### Bilinen Riskler ve Kurallar
- **LLM Look-Ahead Bias:** Modelin backtest dönemindeki olayları eğitim verisinden biliyor olma ihtimali raporda sınırlılık olarak belirtilecek.
- **Tekrar Üretilebilirlik ve Hata Yönetimi:** Skorlar `(bildirim_id, model_id, prompt_sürümü)` anahtarıyla SQLite'a önbelleklenecek. API veya ağ hatasında sistem çökmeyecek, `BEKLE` sinyali ve gerekçesi üretecek. API anahtarları `.env` içinde tutulacak.

### Faz 1 Hazırlığı
- Seçilen 5–10 BIST hissesi için *"bugünkü liste geçmişe uygulandı (survivorship bias)"* sınırlılığını not et.
- `yf_deneme.py` mantığını `src/tradingbot/data/` altındaki `fetch.py`, `validate.py` ve `store.py` (SQLite) modüllerine taşı[cite: 5, 6, 7, 10, 11, 14].

==============================================================================

## Faz 1 - 