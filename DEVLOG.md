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

## Faz 1 · Fiyat verisi ve SQLite · (22-28 Kasım 2026)

### Hedef
Seçilen BIST hisselerinin günlük OHLCV verisini çekip doğrulayan ve SQLite'a yazan akış. Aynı komut iki kez çalışınca satır sayısı değişmemeli.

### Yapılanlar
- `data/validate.py`: saf doğrulama (ağ/disk yok). Kurallar: tarih geçerliliği, NaN/sonsuz değer, fiyat > 0, hacim ≥ 0, OHLC tutarlılığı, mükerrer tarih, aşırı sıçrama (%25), eksik gün, düzeltme olayı bilgisi. Bozuk satırlar sessizce silinmez, sorun listesine yazılır.
- `data/store.py`: SQLite, `UNIQUE(symbol, trade_date, source)`, upsert, parametreli sorgu, `CHECK` kısıtları, WAL. `load_candles()` Faz 2 için DataFrame döndürür.
- `data/fetch.py`: yfinance ile günlük veri; hata durumunda `DataSourceError`.
- `data/ingest.py`: fetch → validate → store akışı, hisse bazlı kalite raporu. Bir hisse hata verirse diğerleri devam eder.
- Testler: validate, store ve ingest için toplam 25 test geçiyor (smoke test dahil).

### Kararlar
- **Kaynak:** yfinance. Resmî olmayan, kırılgan olabilir. [Kullanım şartı/lisans notu: ...]
- **Kapsam:** 5 hisse (ASELS, THYAO, EREGL, TUPRS, BIMAS). Kademe 1'in alt sınırı; süre ve istatistiksel güç dengesi için seçildi. Gerekirse `DEFAULT_SYMBOLS` genişletilir.
- **ingest.py `data/` içinde.** Planda yeri tanımlı değildi. Faz 6'da `cli.py` bu dosyadaki `run_ingest()` fonksiyonunu çağıracak.
- **config.py ertelendi (Faz 3).** O zamana kadar yönetilecek strateji parametresi ve gizli bilgi yok. Şimdilik ayarlar `ingest.py` ve komut satırı argümanlarında.
- **İşlem günü takvimi veriden türetilir:** en az bir hissede mumu olan gün işlem günüdür. İlk yazdığım çoğunluk kuralı gerçek bir günü kaçırdı, birleşim kuralına geçildi.

### Doğrulamalar
- **Idempotency:** veritabanı silinip sıfırdan kuruldu, ingest iki kez çalıştırıldı, iki seferde de toplam 8647 satır (3 × 1729 + 2 × 1730).
- **Hata dayanıklılığı:** ilk denemede 3 hissede ağ zaman aşımı oldu; program çökmedi, hatalı hisse raporlandı, diğerleri yazıldı. Sonraki denemede hepsi geldi.
- **Düzeltilmiş fiyat (TUPRS):**
  - 2023-03-10 temettü gününde `adj_close/close` oranı değişti (≈ %7,1; kamuya açık temettü verimiyle uyumlu). 2023-09-29 ikinci temettü günü de verideki olaylarda görünüyor.
  - 600% bedelsiz (Nisan 2023): 2023-04-03 `close` × 7 = 564,40 TL, bölünme faktörü doğru uygulanmış, seride sıçrama yok.
  - Sonuç: `close` = bölünme-düzeltmeli, `adj_close` = bölünme + temettü düzeltmeli.
- **2024-04-09:** gerçek işlem günü (arife, yarım gün seans). Kaynak bu mumu ASELS, THYAO ve TUPRS için vermiyor. Etkisi tek gün, uyarı olarak raporlanıyor.

### Karşılaşılan sorunlar ve öğrendiklerim
- `with sqlite3.connect()` bağlantıyı kapatmaz, yalnızca commit/rollback yapar. Bağlantıyı kendim kapatan bir bağlam yöneticisi yazdım.
- yfinance'ta "possibly delisted" mesajı bazen yalnızca ağ zaman aşımıdır, hisse gerçekten kalkmış olmayabilir.
- `pip freeze` projenin kendi `-e git+...` satırını da yazar; requirements.txt'ten çıkarılmalı. Kütüphane listesi temiz bir ortamdan üretilmeli.
- Kendi yazdığım bir kuralın (çoğunluk) gerçek veride yetersiz kaldığını gördüm; kuralı veriyle sınamak gerekiyor.
- [Kendi notların: ...]

### Sınırlılıklar
- Hisse evreni bugünkü listeden seçildi, geçmişe uygulandı (hayatta kalma yanlılığı). Evren 5 hisse, sonuçların istatistiksel gücü düşük olabilir.
- Veri kaynağı resmî değil; sürüm veya erişim değişirse kırılabilir.
- Geçmiş `adj_close` değerleri yeni temettülerle yeniden hesaplanabilir. Faz 3 sonuçları alındığında veritabanı yedeklenecek ve ingest tarihi yazılacak.

### Faz 2'ye notlar
- Göstergeler `adj_close` üzerinden hesaplanacak (değişmez kural 6).
- ATR için open/high/low, `adj_close/close` oranıyla ölçeklenecek.
- Veriyi okumak için `store.load_candles(db_path, symbol)`.
- Hisse listesi veritabanından değil, config/`DEFAULT_SYMBOLS` üzerinden alınmalı.


==============================================================================

## Faz 2 Göstergeler ve Teknik Skor Çekirdeği (28-29 Kasım 2026)

Faz 1 veritabanından gelen OHLCV verilerini işleyip `[-1, +1]` aralığında teknik skor ($T$) ve gerekçeli `AL / SAT / BEKLE` sinyali üreten saf (ağ, disk ve saat bağımsız) karar çekirdeği tamamlandı[cite: 7, 8].

* `src/tradingbot/indicators.py`: Düzeltilmiş fiyat dönüşümü (`to_adjusted_ohlc`), veri kırılması tespiti (`detect_breaks`) ve temel göstergeler (`ema`, `rsi`, `atr`, `rel_volume`)[cite: 7].
* `src/tradingbot/signals.py`: Piyasa rejimine duyarlı teknik skor v1.5 (`technical_score` ve toplu `technical_signals`)[cite: 8].
* `tests/`: `test_indicators.py`, `test_signals.py` ve uçtan uca kesme testini doğrulayan `test_pipeline.py` (64 test geçti).
* `scratch/faz2_gercek_veri_kontrol.py`: Gerçek SQLite verisi üzerinde eşik ve hacim kontrolü için salt okunur tanı betiği.

### Temel Teknik Kararlar
1. **Düzeltilmiş Fiyat Evreni (`to_adjusted_ohlc`):** Temettü günlerinde ham `high/low` ile `adj_close` farklı ölçekte kalıp ATR14'ü sahte sıçrattığı için tüm OHLC sütunları `adj_close / close` çarpanıyla ölçeklendi[cite: 7]. Özgün kapanış denetim izi olarak `close_raw` sütununda tutuldu[cite: 7].
2. **Veri Kırılması Koruması:** Günlük değişim `%20`'yi, `adj_factor` değişimi `%25`'i veya iki mum arası `14` takvim gününü aşarsa seri o noktada kesilip yeniden başlatılıyor (`invalid_reason = veri_kirilmasi`)[cite: 7]. Düzeltilmemiş bedelsiz bölünmelerin (örn. 7:1) sahte `SAT` üretmesi engellendi[cite: 7].
3. **150 Bar Isınma (`settle_multiple = 3`):** Wilder ve EMA ortalamalarındaki ilk gözlem tohum etkisini (50. barda EMA50'de %14, RSI14'te %38) sıfırlamak için `is_valid` bayrağı 150. satırda açılıyor (`settle_multiple=1` sözleşme asgarisi)[cite: 7].
4. **Rejim Duyarlı Skor ve FOMO Koruması:** Trend ve momentum ağırlıkları piyasa rejimine göre dinamik ayarlanıyor (`0.60/0.40` trend, `0.35/0.65` belirsiz)[cite: 8]. Aşırı uzamış (`(close - EMA20) / ATR > √H`) veya aşırı alım (`RSI > 75`) bölgelerinde yeni alım engelleniyor (`entry_blocked=True`, `BEKLE`), ancak açık pozisyonu erken sattırmamak için `SAT` üretilmiyor[cite: 8].

### Doğrulama ve Açık Kalan Kontroller
* **Kesme Testi (Look-Ahead Bias):** Veriyi $T$ gününde kesmek veya $T+1$ sonrasını manipüle etmek $T$ ve öncesindeki hiçbir gösterge ve sinyali değiştirmiyor.
* **TUPRS Bedelsiz Hacim Kontrolü (2023-04-04):** Gerçek veritabanında hacmin bölünme günlerinde düzeltilip düzeltilmediği `faz2_gercek_veri_kontrol.py` ile kontrol edildi. Sonuç: `____`
* **Kırılma Eşikleri (`0.20 / 0.25 / 14g`):** Gerçek BIST verisindeki maksimum sapmalar ölçüldü. Çıktı: `____`
* **Not:** `ingest.py` seans kapanmadan çalıştırılırsa yarım mum riski oluşur; Faz 6 öncesinde saat kontrolü eklenecek.

### Kontrol Listesi
- [x] `indicators.py`, `signals.py` ve birim/entegrasyon testleri yazıldı[cite: 7, 8]
- [ ] Yerel ortamda `python -m pytest -q` çalıştırıldı
- [ ] `python scratch/faz2_gercek_veri_kontrol.py` çalıştırılıp yukarıdaki boşluklar dolduruldu

==============================================================================