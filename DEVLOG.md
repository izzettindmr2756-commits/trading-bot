# DEVLOG: BIST Katılım Algoritmik Trading Botu

**Evren:** ASELS, THYAO, EREGL, TUPRS, BIMAS | **Başlangıç sermayesi:** 100.000,00 TL | **Son güncelleme:** 6 Aralık 2026

---

## 1. Genel Durum

| Faz | Tarih | Konu | Durum | Referans |
| :-: | :-- | :-- | :-- | :-- |
| 0 | 12–22 Kasım 2026 | Hazırlık, fizibilite, mimari kararlar | Tamamlandı | n/a |
| 1 | 22–28 Kasım 2026 | Fiyat verisi ve SQLite | Tamamlandı | 25 test |
| 2 | 28–29 Kasım 2026 | Göstergeler ve teknik skor çekirdeği | Tamamlandı | 97 test (Faz 1 dahil) |
| 3 | 29 Kasım – 5 Aralık 2026 | Deterministik backtest motoru ve OOS doğrulama | Tamamlandı, donduruldu | `v0.3.0-phase3`, 121 test |
| 4 | 6 Aralık 2026 | KAP haber duygu analizi ve negatif haber vetosu | Kapatıldı (veto varsayılan KAPALI) | `b0a3529`, `4b3ba16`, `eb2f4b7`; 3 test |
| 5 | n/a | Birleşik karar katmanı | Planlandı | Bkz. Bölüm 8 |

## 2. Veri Bölmeleri ve `test` Bölmesi Durumu

| Bölme | Dönem | İşlem günü | Kullanım |
| :-- | :-- | :-: | :-- |
| `dev` | 2020-01-02 – 2023-12-29 | 1.002 | Kalibrasyon ve varyant seçimi |
| `val` | 2024-01-02 – 2025-06-30 | 371 | Faz 3: OOS-1. Faz 4: tek seferlik doğrulama. Sonuçlar görüldüğü için artık **geliştirme verisi** sayılır |
| `test` | 2025-07-01 – 2026-12-04 | 357 | Faz 3'te yalnızca teknik strateji için açıldı (`test_final_v3`, `test_final_cash_yield`). Faz 4'te **açılmadı**, haber verisi çekilmedi. Faz 5'te `--final` ile bir kez çalıştırılacak |

## 3. Açık Kalanlar (TODO / TEYİT)

- [ ] **[TEYİT]** Faz 4 `baseline_tech` metrikleri (dev CAGR %24,84, PF 1,65; val CAGR %7,52, PF 1,26) Faz 3'teki ham `baseline.yaml` satırıyla birebir aynı. Dondurulmuş `v0.3.0` stratejisi `entry_v3` (dev CAGR %40,32; val %13,56) üzerinde veto ayrıca test edilmedi. Hangi baz üzerinde çalışıldığını netleştir.
- [ ] **[TEYİT]** Faz 3'te `test` bölmesi iki yapılandırma için çalıştırıldı (`test_final_v3` ve `test_final_cash_yield`). "Tek seferlik" ifadesinin bununla uyumunu kontrol et.
- [ ] Faz 4 merge commit hash'i ve `faz4-kapanis` tag'inin oluştuğunu teyit et: ____
- [ ] Faz 1: yfinance kullanım şartı / lisans notu.
- [ ] Faz 1: "Kendi notlarım" bölümü.
- [ ] Faz 2: EREGL 2022-03-22 temettüsünün (≈ 2,22 TL) KAP ile teyidi.
- [ ] Faz 2: fiyat marjı tarihinin (13 Mart 2020: ±%20 → ±%10) resmî duyuruyla teyidi.
- [ ] Faz 2: ingest seans bitmeden çalışırsa son mumun yarım kalma kontrolü (Faz 1'de yok).
- [ ] Faz 2: 2 katlık bölünmelerde (ASELS, EREGL, BIMAS) hacim düzeltmesinin ölçümü.
- [ ] Faz 2: "Öğrendiklerim" bölümü (kod okunduktan sonra).

---

## Faz 0: Hazırlık, Fizibilite ve Mimari Kararlar (12–22 Kasım 2026)

### Kararlar

**Fiyat verisi (`yfinance`).** Günlük swing stratejisi için `.IS` uzantılı OHLCV verisi yeterli görüldü (`yf_deneme.py`). Resmî BIST DataStore ücretli/kısıtlı olduğu için `yfinance` seçildi. Bedelsiz ve temettü düzeltmelerinin (`Adj Close`) doğruluğu Faz 1'de kontrol edilecek.

**Haber kaynağı.** BIST/KAP tarafında bireysel geliştiricilere açık resmî bir haber API'si yok.
- `pykap` kütüphanesi 2022'de güncelleme almayı bıraktığı ve güncel KAP altyapısıyla çalışmadığı için elendi.
- AA, Bloomberg HT gibi genel RSS akışları yalnızca son 24–48 saati tuttuğu için backtest'e uygun bulunmadı.
- Sonuç olarak iki aşamalı özel bir yapı kuruldu:
  - *Backtest (ana kaynak):* KAP web arayüzünün kullandığı kamuya açık JSON uç noktalarına doğrudan istek (`kap_haber_cek.py`, `olcum.py`). Gerekçe: tarihsel derinlik ve kesin yayın saati (`publishDate`). Sunucuyu yormamak için 2–5 sn gecikme, User-Agent rotasyonu ve hisse bazlı günlük istek kotası zorunlu.
  - *Canlı akış / Plan B:* KAP uç noktasında IP engeli veya yapı değişikliği olursa Foreks Haber kaynaklı Google News RSS akışı.

**Duygu analizi.** 8 GB RAM ve GPU'suz donanım nedeniyle ilk aşamada yerel model yerine LLM API planlandı. KAP form kalıpları temizlenip kayıt başına ~300 token sınırı konacaktı. Yerel Hugging Face modeli zaman kalırsa kıyaslanacaktı; `sentiment` modülü tek arayüz arkasında soyutlanacaktı.

> **Sonradan değişenler:** Faz 4'te LLM API yerine yerel BERT (`savasy/bert-base-turkish-sentiment-cased`) kullanıldı. Google News RSS (Plan B), sentetik saat yığılması, %97,3 THYAO baskınlığı ve tarih filtresi sızıntısı nedeniyle backtest sinyalinden tamamen çıkarıldı (bkz. Faz 4).

### Yapılanlar
- Özel GitHub deposu, `venv`, `.gitignore` (kök `/data/` kuralı) ve proje iskeleti kuruldu. `scratch/` içindeki geçici dosyalar temizlendi.
- Saf Python ve `pandas` ile EMA20 hesaplandı, elle hesaplanan golden test doğrulandı.

### Bilinen riskler ve kurallar
- **LLM look-ahead bias:** Modelin backtest dönemindeki olayları eğitim verisinden biliyor olma ihtimali raporda sınırlılık olarak belirtilecek.
- **Tekrar üretilebilirlik ve hata yönetimi:** Skorlar `(bildirim_id, model_id, prompt_sürümü)` anahtarıyla SQLite'a önbelleklenecek. API veya ağ hatasında sistem çökmeyecek, `BEKLE` sinyali ve gerekçesi üretecek. API anahtarları `.env` içinde tutulacak.

### Faz 1'e notlar
- 5–10 BIST hissesi için *"bugünkü liste geçmişe uygulandı (survivorship bias)"* sınırlılığını not et.
- `yf_deneme.py` mantığını `src/tradingbot/data/` altında `fetch.py`, `validate.py` ve `store.py` (SQLite) modüllerine taşı.

---

## Faz 1: Fiyat Verisi ve SQLite (22–28 Kasım 2026)

### Hedef
Seçilen BIST hisselerinin günlük OHLCV verisini çekip doğrulayan ve SQLite'a yazan akış. Aynı komut iki kez çalışınca satır sayısı değişmemeli.

### Yapılanlar
- `data/validate.py`: saf doğrulama (ağ/disk yok). Kurallar: tarih geçerliliği, NaN/sonsuz değer, fiyat > 0, hacim ≥ 0, OHLC tutarlılığı, mükerrer tarih, aşırı sıçrama (%25), eksik gün, düzeltme olayı bilgisi. Bozuk satırlar sessizce silinmez, sorun listesine yazılır.
- `data/store.py`: SQLite, `UNIQUE(symbol, trade_date, source)`, upsert, parametreli sorgu, `CHECK` kısıtları, WAL. `load_candles()` Faz 2 için DataFrame döndürür.
- `data/fetch.py`: yfinance ile günlük veri. Hata durumunda `DataSourceError`.
- `data/ingest.py`: fetch → validate → store akışı ve hisse bazlı kalite raporu. Bir hisse hata verirse diğerleri devam eder.
- Testler: validate, store ve ingest için toplam 25 test geçiyor (smoke test dahil).

### Kararlar
- **Kaynak:** yfinance. Resmî olmayan, kırılgan olabilir. *(Kullanım şartı/lisans notu: bkz. TODO.)*
- **Kapsam:** 5 hisse (ASELS, THYAO, EREGL, TUPRS, BIMAS). Kademe 1'in alt sınırı. Süre ve istatistiksel güç dengesi için seçildi. Gerekirse `DEFAULT_SYMBOLS` genişletilir.
- **`ingest.py` `data/` içinde:** Planda yeri tanımlı değildi. Faz 6'da `cli.py` bu dosyadaki `run_ingest()` fonksiyonunu çağıracak.
- **`config.py` ertelendi (Faz 3):** O zamana kadar yönetilecek strateji parametresi ve gizli bilgi yoktu. Ayarlar şimdilik `ingest.py` ve komut satırı argümanlarında.
- **İşlem günü takvimi veriden türetilir:** En az bir hissede mumu olan gün işlem günüdür. İlk yazılan çoğunluk kuralı gerçek bir günü kaçırdı, birleşim kuralına geçildi.

### Doğrulamalar
- **Idempotency:** Veritabanı silinip sıfırdan kuruldu, ingest iki kez çalıştırıldı. İki seferde de toplam 8647 satır (3 × 1729 + 2 × 1730).
- **Hata dayanıklılığı:** İlk denemede 3 hissede ağ zaman aşımı oldu. Program çökmedi, hatalı hisse raporlandı, diğerleri yazıldı. Sonraki denemede hepsi geldi.
- **Düzeltilmiş fiyat (TUPRS):**
  - 2023-03-10 temettü gününde `adj_close/close` oranı ≈ %7,1 değişti (kamuya açık temettü verimiyle uyumlu). 2023-09-29 ikinci temettü günü de verideki olaylarda görünüyor.
  - %600 bedelsiz (Nisan 2023): 2023-04-03 `close` × 7 = 564,40 TL. Bölünme faktörü doğru uygulanmış, seride sıçrama yok.
  - Sonuç: `close` = bölünme-düzeltmeli, `adj_close` = bölünme + temettü düzeltmeli.
- **2024-04-09:** Gerçek işlem günü (arife, yarım gün seans). Kaynak bu mumu ASELS, THYAO ve TUPRS için vermiyor. Etkisi tek gün, uyarı olarak raporlanıyor.

### Karşılaşılan sorunlar ve öğrenilenler
- `with sqlite3.connect()` bağlantıyı kapatmaz, yalnızca commit/rollback yapar. Bağlantıyı kendisi kapatan bir bağlam yöneticisi yazıldı.
- yfinance'ta "possibly delisted" mesajı bazen yalnızca ağ zaman aşımıdır, hisse gerçekten kalkmış olmayabilir.
- `pip freeze` projenin kendi `-e git+...` satırını da yazar. `requirements.txt`'ten çıkarılmalı. Kütüphane listesi temiz bir ortamdan üretilmeli.
- Kendi yazdığım bir kuralın (çoğunluk) gerçek veride yetersiz kaldığını gördüm. Kuralları veriyle sınamak gerekiyor.

### Sınırlılıklar
- Hisse evreni bugünkü listeden seçildi, geçmişe uygulandı (hayatta kalma yanlılığı). 5 hisselik evrende sonuçların istatistiksel gücü düşük olabilir.
- Veri kaynağı resmî değil. Sürüm veya erişim değişirse kırılabilir.
- Geçmiş `adj_close` değerleri yeni temettülerle yeniden hesaplanabilir. Faz 3 sonuçları alındığında veritabanı yedeklenecek ve ingest tarihi yazılacak.

### Faz 2'ye notlar
- Göstergeler `adj_close` üzerinden hesaplanacak (değişmez kural 6).
- ATR için open/high/low, `adj_close/close` oranıyla ölçeklenecek.
- Veriyi okumak için `store.load_candles(db_path, symbol)`.
- Hisse listesi veritabanından değil, config/`DEFAULT_SYMBOLS` üzerinden alınmalı.

---

## Faz 2: Göstergeler ve Teknik Skor Çekirdeği (28–29 Kasım 2026)

### Yapılanlar
- `indicators.py`: EMA, RSI, ATR, göreli hacim, düzeltilmiş OHLC, veri kırılması ve hayalet mum tespiti.
- `signals.py`: teknik skor T, AL/SAT/BEKLE ve gerekçe.
- Testler golden değerleri, kesme testini ve gerçek hayat senaryolarını (temettü, bedelsiz, boşluk) kapsıyor. 97 test geçiyor (Faz 1 dahil).

### Teknik skor
- **T:** Trend ve momentumun ağırlıklı toplamı, hacim çarpanıyla ayarlı, [−1, +1] aralığında.
- **Trend:** `tanh((EMA20 − EMA50) / (2·ATR))`. **Momentum:** `(RSI − 50) / 20`.
- **Hacim:** Yön vermez, güveni artırır veya azaltır. Aşırı uzamış harekette yüksek hacim "boşalma" sayılır. Uzama eşiği vadeyle ölçeklenir (√H).
- **Rejim ağırlıkları:** Belirsiz rejimde (fiyat ile EMA'lar çelişiyorsa) trend ağırlığı 0,35, trend rejimlerinde 0,60.
- **Giriş engeli:** Fiyat EMA20'den √H ATR'den fazla uzaksa veya RSI 75'in üstündeyse yeni giriş engellenir, açık pozisyon sattırılmaz.
- **Eşikler:** AL ≥ 0,40, SAT ≤ 0. Tüm dönüşümler sabit parametreli, tüm seri üzerinden normalizasyon yok.

### Kararlar
- Fiyatlar `adj_close/close` oranıyla düzeltilmiş evrene taşınıyor. Yoksa temettü gününde ATR sahte sıçrıyor.
- `is_valid` ısınması 150 satır (planda n). EMA ve Wilder ortalamaları ilk gözlemle tohumlandığı için 50. satırda EMA50'nin %14'ü, RSI'nin %38'i hâlâ ilk fiyattan geliyor.
- Veri kırılması: Tek günde %20+ hareket, close/adj_close oranında %25+ sıçrama veya 14 günden uzun boşlukta seri baştan başlıyor, 150 satır BEKLE.
- `technical_score` artık yalnızca sayı değil, skor, eylem, rejim ve gerekçe döndürüyor (planda float'tı).

### Hayalet mumlar
- Kırılma kuralı ilk çalışmada ASELS ve THYAO'da 15 Şubat 2023'ü yanlışlıkla alarm saydı. Sebep, iptal edilen 8 Şubat seansından Yahoo'da kalan sahte mumdu (O=H=L=C, hacim 4–2500). Gerçek 7→15 Şubat hareketi beş hissede de tavandı (%9,9–10,0).
- `indicators.py` artık düz ve hacmi önceki 20 gün medyanının %1'inden az mumları hesaptan çıkarıyor (`sahte_mum`, `tradable=False`).
- Gerçek veride 15 mum yakalandı:
  - 2020-03-11 (beş hisse): hacim 0, Yahoo boşluğu önceki kapanışla doldurmuş, borsa o gün açıktı.
  - 2023-02-08 (beş hisse).
  - 2024-04-09 ve 2022-06-27 (EREGL, BIMAS) ve 2021-11-30 (THYAO): nedeni bilinmiyor, etkisi tek mum.
- Gerçek büyük günler korunuyor (ASELS 2020-02-12, +%12,9, hacim 5 kat).
- Fiyat marjı 13 Mart 2020'ye kadar ±%20, sonra ±%10 (haber kaynağına dayanıyor, resmî duyuruyla teyit edilecek).

### Hacim
- Bedelsiz günlerinde düzeltilmiş. TUPRS 2023-04-04'te önceki/sonraki 20 gün medyan oranı 0,61, hacim sürekli. Yahoo 7:1 bölünmeyi fiyatta ve hacimde düzeltmiş.
- 2 katlık bölünmeleri (ASELS, EREGL, BIMAS) ayrıca ölçmedim. Etkisi `rel_volume` ile sınırlı.

### Açık kalanlar
- EREGL 2022-03-22 temettüsü ≈ 2,22 TL çıkıyor, KAP ile teyit bekliyor.
- İngest seans bitmeden çalışırsa son mum yarım olabilir. Faz 1'de bunun kontrolü yok.
- Rejim ağırlıkları ve giriş engeli varsayım. Ablation Faz 5'te yapılacak, işe yaramazsa raporda yazılacak.

### Faz 3'e not
Simülatör `tradable=False` günde işlem yapmaz (T+1 sonraki işlem gününe kayar). Deneme sayısı şu an 0. Doğrulama dönemi planı: 18 deneme (H × vol_sens × buy_th) + 3 ablation.

---

## Faz 3: Deterministik Backtest Motoru ve OOS Doğrulama (29 Kasım – 5 Aralık 2026)

**Durum:** Tamamlandı ve donduruldu (`v0.3.0-phase3`). **Evren:** ASELS, THYAO, EREGL, TUPRS, BIMAS. **Sermaye:** 100.000,00 TL (en fazla 5 eşit ağırlıklı pozisyon, 10–20 gün vade).

### 3.1 Amaç ve simülasyon kuralları
Faz 2'de üretilen teknik sinyalleri gerçekçi BIST sürtünmeleri altında test eden, look-ahead bias içermeyen, deterministik bir simülasyon ve performans ölçüm çekirdeği (`src/tradingbot/backtest/`) kuruldu.

- **İcra (T+1 açılış):** T günü kapanışında üretilen sinyaller T+1 işlem günü açılış fiyatından icra edilir.
- **Çıkışlar:** Giriş günü kilitlenen ATR-14 bazlı başlangıç stopu (`atr_stop`), iz süren stop (`atr_trailing_stop`), azami elde tutma süresi (`zaman_cikisi`) ve teknik `sat_sinyali`.
- **Sürtünmeler:** Tek yön 10 bps komisyon (%0,10), 5 bps kayma (%0,05), `tradable=False` (hayalet mum) koruması ve tavan/taban kilitlenme ertelemesi.

### 3.2 Kod geliştirmeleri
1. **Boşta nakit getirisi (`config.py`, `simulator.py`, `metrics.py`):** Sermayenin ~%47–58'i nakitte beklediği için fırsat maliyeti Sharpe/CAGR'ı yapay olarak bastırıyordu. `BacktestConfig`'e `earn_idle_cash_yield` (varsayılan `False`) ve `idle_cash_rate_annual` eklendi. Özellik yalnızca gün sonu boşta nakde gecelik bileşik getiri uygular, alım-satım kararlarını ve `trades.csv`'yi değiştirmez.
2. **Raporlama (`cli.py`):** Hisse net kârı, boşta nakit getirisi, komisyon+kayma maliyeti, kârlı/zararlı işlem dağılımı, pozisyon-gün hacmi ve payoff oranını listeleyen özet tablosu eklendi.
3. **Testler (`tests/test_simulator.py`):** Deterministiklik, T+1 icra, tavan/taban ertelemesi, maliyet ayrımı ve boşta nakit bileşik faiz doğrulaması dahil 121 birim test yeşil.

### 3.3 Strateji iterasyonları (`dev` → `val`)
Aşırı uyumu önlemek için `dev`'de yalnızca iktisadi gerekçesi olan 3 yapısal iterasyon yapıldı.

| Sürüm / yapılandırma | Değişiklik | `dev` Net CAGR | `dev` PF | `dev` MaxDD | `val` Net CAGR | `val` PF |
| :-- | :-- | :-: | :-: | :-: | :-: | :-: |
| `baseline` (`configs/baseline.yaml`) | Ham teknik kurallar (ort. vade 8,09 gün) | %24,84 | 1,65 | -%21,35 | %7,52 | 1,26 |
| `hold_v2` (`configs/exp_v2_hold.yaml`) | Elde tutma ve trailing stop gevşetmesi | %32,55 | n/a | n/a | n/a | n/a |
| `entry_v3` (`configs/exp_v3_entry.yaml`) | `buy_th: 0.32` ve `entry_guard` filtresi | %40,32 | 2,11 | -%16,79 | %13,56 | 1,51 |
| `exp_v4_cash_yield` (`configs/exp_v4_cash_yield.yaml`) | `entry_v3` + %40 yıllık boşta nakit getirisi | %69,08 | 2,08 | -%16,55 | %38,74 | 1,50 |

### 3.4 `test` bölmesi sonuçları (2025-07-01 – 2026-12-04)
Parametreler dondurulduktan sonra daha önce açılmamış `test` bölmesi çalıştırıldı.

| Metrik | `test_final_v3` (nakit %0) | `test_final_cash_yield` (nakit %40) | Benchmark (eşit ağırlık B&H) |
| :-- | :-: | :-: | :-: |
| Net toplam getiri (brüt) | %35,52 (%42,34) | **%71,20** (%79,79) | %72,22 |
| Net CAGR (brüt) | %24,01 (%28,39) | **%46,32** (%51,47) | n/a |
| MaxDD (brüt) | -%10,20 (-%9,53) | **-%8,67** (-%8,28) | n/a |
| Sharpe / Sortino | -0,78 / -1,08 | **+0,38 / +0,55** | n/a |
| Calmar | 2,35 | **5,34** | n/a |
| Kapalı işlem / kazanma oranı | 85 / %40,00 | 85 / %40,00 | n/a |
| Kâr faktörü / payoff | 1,63 / 2,44 | 1,62 / 2,43 | n/a |
| Ort. elde tutma / maliyet | 11,13 gün / 6.154,65 TL | 11,13 gün / 6.754,76 TL | n/a |

**Çıkış nedenleri (`test`):** `atr_trailing_stop` 52 (%61,2), `zaman_cikisi` 20 (%23,5), `sat_sinyali` 9 (%10,6), `atr_stop` 3 (%3,5), `donem_sonu` 1 (%1,2).

### 3.5 Aşırı uyum denetimi ve kısıtlar
- **Genelleme tutarlılığı:** Saf hisse kâr faktörü `dev` 2,11 → `val` 1,51 (%71,6 korunma) → `test` 1,63 (%77,3 korunma). Kârların ~%61–66'sı iz süren stopla kilitlendi, ortalama kazanç/kayıp oranı 2,38–2,63 bandında sabit kaldı. Bunlar aşırı uyum olasılığını azaltan işaretlerdir, kanıt değildir.
- **Hayatta kalma yanlılığı:** 5 hisselik evren 2026 itibarıyla endekste güçlü kalan şirketlerden seçildi.
- **Nominal faiz katkısı:** `exp_v4_cash_yield` toplam getirisinin yaklaşık yarısı Türkiye'deki yüksek TL faiz ortamından geliyor. Saf hisse motorunun 2024–2026 (`val` + `test`) yıllık bileşik getirisi %18,57 (`test`'te %24,01).
- **Sabit faiz varsayımı:** Boşta nakit için tek bir %40 oranı tüm bölmelere uygulanıyor. 2020–2023 `dev` dönemi için bu oran gerçekçi değil, dev'deki nakit getirili sonuçlar (%69,08) bu yüzden yorumlanırken dikkat edilmeli.
- **Katılım finans ayrımı:** Faizsiz saf hisse performansı değerlendirilirken `exp_v3_entry.yaml` çıktıları baz alınmalı.

### 3.6 Faz 4 geçiş kararı
Faz 3 teknik backtest çekirdeği bu metriklerle mühürlendi. Faz 4'te KAP bildirimleri seans kapanış saatleriyle (18:10) hizalanarak toplanacak ve negatif haber şoklarında hatalı alım sinyallerini veto eden bir karar katmanı eklenecek.

---

## Faz 4: KAP Haber Duygu Analizi ve Negatif Haber Vetosu (6 Aralık 2026)

**Durum:** Kapatıldı. Veto varsayılan **KAPALI**, `test` bölmesi haber vetosu için **açılmadı**.

### 4.1 Ön kayıt ve metodoloji düzeltmesi (2026-12-06)

**Kapsama ölçümü düzeltmesi**
- `kap_api` ölçümünde boş `mkkMemberOidList: []` gönderildiği için tüm BIST (~600 şirket) çekildi (%0,67 verim) ve 101. istekte `HTTP 429 (Request Limit Exceeded)` alındı.
- 2024-04 – 2026-12 arası 33 ay "ölçülemedi (`FAILED`)" statüsünde. B planı eşik (b) hesabına dahil edilmedi.
- `google_rss` (`site:foreks.com`) sentetik saat yığılması (07:00/08:00 GMT), %97,3 THYAO baskınlığı ve tarih filtresi sızıntısı nedeniyle backtest sinyalinden **tamamen çıkarıldı**. Yalnızca kapsama karşılaştırma tablosunda anılacak.

**Kapsama ve B planı karar eşiği (ölçüm öncesi kilit)**
- `test` bölmesi için haber çekimi açılmayacak. Çekim yalnızca `val` (18 ay) ve `dev` (48 ay) üzerinde yürütülür.
- B planı tetikleme koşulu (veya):
  - (a) `val`'de teknik stratejinin `AL` sinyali ürettiği günlerden önceki N işlem günü penceresinde haberi olan gün sayısı **< 15**, VEYA
  - (b) `val`'de `OK` statüsüyle ölçülebilen hücrelerde boş `sembol × ay` oranı **> %40**.
- Süre sınırı: 8 Aralık 2026 akşamına kadar `val` verisi tamamlanamazsa B planına (olay çalışması + sınırlılıklar) geçilecek ve rapora "kapsama ölçülemedi" notu düşülecekti.

### 4.2 Strateji ve mimari
- **Asimetrik negatif haber vetosu:** Haber doğrudan AL tetikleyicisi değil, Faz 3 teknik sisteminin AL sinyallerini denetleyen bir risk filtresi.
- **Kural (`veto_all_window`):** Bir hisse için `[t − 3, t]` penceresinde (`signal_date <= t`) `P(negative) >= 0.70` güvenli en az 1 KAP bildirimi varsa o günkü teknik BUY girişi HOLD'a çekilir.
- **Sıfır regresyon ve izolasyon:** Faz 1–3 çekirdek dosyalarının (`indicators.py`, `signals.py`, `backtest/runner.py`, `simulator.py`, `metrics.py` vb.) hiçbir satırına dokunulmadı. Tüm yeni bileşenler `src/tradingbot/news/` altında.
- **Sıfır gelecek sızıntısı:** KAP zaman damgaları UTC saklanıp `Europe/Istanbul`'a çevrilir. Normal günlerde 18:10, arife yarım günlerinde 12:40 sonrası yayımlanan bildirimler ertesi işlem gününe (`signal_date`) aktarılır. Saati eksik bildirimler 23:59 varsayılır.
- **Çevrimdışı çalışma:** CPU-only, 8 GB RAM. Model `local_files_only=True` ile batch halinde çalıştırıldı.

### 4.3 Oluşturulan dosyalar

| Dosya | Görevi |
| :-- | :-- |
| `configs/news.yaml` | 18:10 / 12:40 kapanış saatleri, tatil takvimi, KAP/model ayarları, 5 hissenin MKK OID'leri, N=3 ve P(neg) ≥ 0.70 eşikleri, `veto.enabled: false` varsayılan bayrağı |
| `src/tradingbot/news/__init__.py` | Paket giriş noktası |
| `src/tradingbot/news/timing.py` | UTC ayrıştırma, İstanbul dönüşümü, seans kapanışı sonrası ertesi işlem gününe devir (`assign_signal_date`), eksik saat için 23:59 varsayımı |
| `src/tradingbot/news/store.py` | OHLCV tablosuna dokunmayan, idempotent SQLite katmanı: `news_article`, `news_symbol`, `fetch_log`, `sentiment_result` |
| `src/tradingbot/news/kap_fetcher.py` | KAP JSON API (`memberType="IGS"`, doğrulanmış 5 MKK OID) aylık veri çekici ve B planı kapsama denetleyicisi |
| `src/tradingbot/news/sentiment.py` | Yerel `models/savasy-bert-tr-sentiment` skorlayıcı, 9 katalizör sınıflandırıcı, kör audit örnekleme ve F1 / Cohen's κ değerlendiricisi |
| `src/tradingbot/news/news_signals.py` | `[t − 3, t]` sızıntısız veto penceresi, `dev` ablasyon ve `val` doğrulama deney motoru (`test` kilitli) |
| `tests/test_news_pipeline.py` | Zaman damgası devri, SQLite izolasyonu ve sıfır sızıntı veto penceresini doğrulayan 3 birim test |

### 4.4 Veri
- **`dev` (48/48 ay OK):** 2.139 tekil bildirim, 2.212 `news_symbol` eşleşmesi.
- **`val` (18/18 ay OK):** 868 tekil bildirim, 888 `news_symbol` eşleşmesi.
- **Toplam:** **3.007** tekil bildirim ve **3.100** `news_symbol` eşleşmesi. 68 bildirim aynı anda birden fazla hedef şirketle eşleştiği için +93 ek satır oluştu. (Önceki ara raporda sehven 3.027 yazılmıştı.)
- **Sembol dağılımı (`news_symbol`):** ASELS 632, BIMAS 544, EREGL 678, THYAO 561, TUPRS 685 (toplam 3.100).
- **BERT dağılımı** (`savasy/bert-base-turkish-sentiment-cased`, çevrimdışı): 1.530 positive (%50,88), 1.477 negative (%49,12).
- **B planı denetimi:** `val`'de boş sembol-ay oranı %0,0 (0/90, eşik > %40) ve haberli AL giriş günü sayısı 41/69 (%59,4, eşik < 15). Eşikler geçildi, B planına geçilmedi.

### 4.5 Sonuçlar (N = 3, P(neg) ≥ 0.70, net metrikler)

#### `dev` ablasyon (2020-01-02 – 2023-12-29, 1.002 gün, benchmark %836,82)

| Varyant | Final equity (TL) | Net getiri | Baseline farkı | Net CAGR | Volatilite | Net Sharpe | Calmar | MaxDD | MaxDD süre (gün) |
| :-- | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| `baseline_tech` | 241.410,56 | %141,41 | 0,00 | %24,84 | %17,52 | -0,57 | 1,16 | -%21,35 | 138 |
| `veto_all_window` (seçilen) | 260.091,43 | %160,09 | +18,68 puan | %27,21 | %14,16 | -0,61 | 1,86 | -%14,67 | 195 |
| `veto_nodkb_window` | 231.061,01 | %131,06 | -10,35 puan | %23,47 | %16,19 | -0,70 | 1,18 | -%19,81 | 194 |
| `veto_nodkb_cycle` | 156.439,41 | %56,44 | -84,97 puan | %11,92 | %12,97 | -1,66 | 0,60 | -%19,89 | 217 |

| Varyant | İşlem | Kazanma | Profit Factor | Payoff | Expectancy (TL) | Toplam maliyet (TL) |
| :-- | :-: | :-: | :-: | :-: | :-: | :-: |
| `baseline_tech` | 233 | %50,21 | 1,65 | 1,64 | 606,91 | 23.108,07 |
| `veto_all_window` | 178 | %54,49 | 2,07 | 1,73 | 899,39 | 18.091,16 |
| `veto_nodkb_window` | 205 | %50,24 | 1,67 | 1,65 | 639,32 | 19.807,28 |
| `veto_nodkb_cycle` | 164 | %45,73 | 1,43 | 1,70 | 344,14 | 12.467,21 |

#### `val` tek seferlik doğrulama (2024-01-02 – 2025-06-30, 371 gün, benchmark %71,56)

| Varyant | Final equity (TL) | Net getiri | Baseline farkı | Net CAGR | Volatilite | Net Sharpe | Calmar | MaxDD | MaxDD süre (gün) |
| :-- | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| `baseline_tech` | 111.234,71 | %11,23 | 0,00 | %7,52 | %10,44 | -2,48 | 0,77 | -%9,78 | 235 |
| `veto_all_window` | 107.426,34 | %7,43 | -3,81 puan | %5,00 | %9,12 | -3,11 | 0,56 | -%8,97 | 256 |

| Varyant | İşlem | Kazanma | Profit Factor | Payoff | Expectancy (TL) | Toplam maliyet (TL) |
| :-- | :-: | :-: | :-: | :-: | :-: | :-: |
| `baseline_tech` | 80 | %47,50 | 1,26 | 1,39 | 140,43 | 5.193,72 |
| `veto_all_window` | 69 | %49,28 | 1,20 | 1,23 | 107,63 | 4.395,51 |

*Not:* Panel veto sayaçları (137 giriş / 797 gün) 2020–2025 tüm panelin toplamıdır. `val`'de fiilen 80 → 69 yani 11 işlem elendi.

### 4.6 Bulgular (olumlu ve olumsuz birlikte)

- **`dev` kazancının kaynağı (DKB etkisi):** `veto_all_window` net getiriyi +18,68 puan (+18.680,86 TL) artırdı ve MaxDD'yi -%21,35'ten -%14,67'ye düşürdü. Ancak Borsa İstanbul bültenleri (DKB) çıkarıldığında (`veto_nodkb_window`) net getiri %131,06'ya düşüp baseline'ın **10,35 puan altında** kaldı. Kazanç ağırlıklı olarak borsa bültenlerinden (devre kesici vb.) geliyor. Şirket bildirimleri (IGS) üzerindeki BERT duygu vetosunun tek başına pozitif katkısı gösterilemedi.
- **İşlem maliyeti payı:** `dev`'deki +18.680,86 TL farkın 5.016,91 TL'si (%26,86, ~%27) işlem sayısının 233'ten 178'e inmesiyle sağlanan komisyon/kayma tasarrufundan geldi (23.108,07 → 18.091,16 TL).
- **`val` sonucu stratejiyi doğrulamadı:** Net getiri %11,23 → %7,43 (-3,81 puan), Calmar 0,77 → 0,56, PF 1,26 → 1,20, payoff 1,39 → 1,23, expectancy 140,43 → 107,63 TL. MaxDD +0,81 puan iyileşti (-%9,78 → -%8,97) ancak toparlanma süresi uzadı (235 → 256 gün). Volatilite düşüşü (%10,44 → %9,12) büyük ölçüde pozisyonda kalma süresinin/işlem sayısının azalmasıyla (80 → 69) uyumlu.
- **Benchmark karşılaştırması:** Strateji (veto'lu veya veto'suz) her iki dönemde de eşit ağırlıklı buy-and-hold benchmark'ın çok altında (`dev`: %160,09 vs %836,82; `val`: %7,43 vs %71,56).

### 4.7 Manuel audit (n = 60) ve sınırları
- **Ölçümler (kör değerlendirme):** TP(neg) = 10, FP(neg) = 20, FN(neg) = 0, TN(pos) = 30. Accuracy %66,7.
  - Negative recall 1,000 (%95 kesin güven aralığı 0,69–1,00).
  - Negative precision 0,333 (%95 kesin güven aralığı 0,17–0,53).
  - Negative F1 0,500, Cohen's κ 0,333.
- **Sınırlar:** Değerlendirme tek etiketleyici tarafından yapıldı. 10 doğru pozitifin 7'si aynı devre kesici (DKB) şablonu. Örneklemde bağlam gerektiren gerçek olumsuz kurumsal bildirim neredeyse yok. Bu nedenle **"FN = 0" bulgusu genele genellenemez.** Yüksek yanlış pozitif oranı (FP = 20) yatay/yükselen piyasada giriş gecikmesine yol açıyor olabilir.

### 4.8 Bilinen sınırlılıklar ve açık soruların çözümü

- **`news_symbol` satır sayısı (3.100 vs 3.007):** Veritabanında 3.007 tekil bildirim ve 3.100 `news_symbol` kaydı var (68 bildirim birden fazla şirketle eşleşti, +93 satır).
- **`skipped_events_count = 1`:** Simülatörde piyasa/portföy kısıtı nedeniyle ertelenen emir sayacı. `dev` `baseline_tech`: 2023-02-08 TUPRS `satis_ertelendi_tradable_false` (deprem sonrası işlem durdurma). `val` `baseline_tech` ve `veto_all_window`: 2024-04-09 BIMAS `alis_ertelendi_tradable_false` (arife yarım gün / işlem görmeyen bar).
- **Sharpe ve risksiz faiz:** `configs/baseline.yaml` içinde `risk_free_rate_annual = 0.40` (%40). `metrics.py` bunu günlük bileşik orana çevirir (`(1.40)**(1/252) − 1 = 0,001336`, yıllık aritmetik karşılığı %33,67) ve günlük getirilerden düşer. Bu yüzden pozitif CAGR'a rağmen Sharpe negatiftir ve CAGR/Sharpe'tan geri çözülen ~%33–35 örtük faizle uyumludur.
  - **Not:** Tek bir sabit oran `dev` (2020–2023) dahil tüm bölmelere uygulanıyor. Bu dönemde gerçek faizler daha düşüktü. Sharpe değerleri mutlak olarak yorumlanmamalı. Sharpe negatifken volatilite düşüşü Sharpe'ı kötüleştirdiği için varyant sıralamasında da kullanılmamalı.
- **`baseline_tech` hangi baz?** Faz 4 baz metrikleri Faz 3'teki ham `baseline.yaml` satırıyla birebir aynı. Dondurulmuş `v0.3.0` stratejisi (`entry_v3`) üzerinde veto test edilmedi. **[TEYİT]**
- **Diğer:** `val` için deney öncesinde nicel bir geçme/kalma eşiği tanımlanmadı. Hisse evreni hayatta kalma yanlılığı taşıyan 5 şirketle sınırlı. `split_final_flag_used = False`: `test` bölmesi haber vetosu için açılmadı.

### 4.9 Karar
- Haber veto filtresi üretim/varsayılan yapılandırmada **KAPALI** (`configs/news.yaml` içinde `veto.enabled: false`).
- Kilitli `test` bölmesi bu yapılandırmayla **açılmadı**.
- `val` sonuçları görüldüğü için bu bölme artık **geliştirme verisi** sayılır, temiz OOS seti olarak kullanılamaz.

### 4.10 Sonraki adımlar (öncelik sırasıyla)
1. **Kural tabanlı DKB filtresi:** Devre kesici ve tedbir bültenlerini NLP modelinden ayırıp deterministik kural olarak test etmek.
2. **Yeni tabakalı, çift etiketleyicili audit:** Katalizör sınıflarına göre tabakalı, bağlam gerektiren olumsuz şirket haberleri içeren yeni örnek. İki bağımsız etiketleyiciyle etiketleyiciler arası κ ölçümü.
3. **Rastgele-veto (plasebo) kontrolü:** Veto'nun volatilite/drawdown iyileşmesinin gerçek haber bilgisinden mi yoksa yalnızca daha az işlem/maruziyetten mi geldiğini ayırmak için aynı sıklıkta rastgele giriş iptali.
4. **Elenen işlemlerin yıl ve olay dökümü:** Veto edilen 137 girişin yıl, hisse ve katalizör bazında sonraki getirileri.
5. **Walk-forward ve geniş evren:** Hayatta kalma yanlılığını azaltmak için daha geniş BIST Katılım evreninde kayan pencere doğrulaması.
6. **Teslim sonrası refactor:** `news_signals.py` ve `sentiment.py` içindeki tekrar eden yapılandırma/yardımcı fonksiyonları sadeleştirmek.

### 4.11 Yeniden üretme
- **Komutlar:**
  - Testler: `pytest -v tests/test_news_pipeline.py` (3 passed)
  - `dev` ablasyon: `python -m tradingbot.news.news_signals --split dev --results-root results/news/_repro`
  - `val` doğrulama: `python -m tradingbot.news.news_signals --split val --results-root results/news/_repro`
- **Kimlikler:**
  - `configs/baseline.yaml` config hash: `e995caa1649d45e4` (değişmedi)
  - `configs/news.yaml` SHA-256[:16]: `aa596a572a752b78` → `f1e8ce77da5d7875` (`veto.enabled: false` eklendi; deney koşuları bayrağı açıkça `true` geçerek `e995caa1649d45e4` koşularını korur)
  - Kod commit'leri: `b0a3529` (çekici/skorlayıcı), `4b3ba16` (sinyal/test kapanışı), `eb2f4b7` (`veto.enabled: false` varsayılanı)
  - Merge commit / tag: `faz4-kapanis` (teyit edilecek)
- **Yeniden üretilebilirlik karşılaştırması:**

| Bölme | Varyant | Beklenen equity (TL) | Yeniden üretilen (TL) | Beklenen işlem | Yeniden üretilen | Durum |
| :-- | :-- | :-: | :-: | :-: | :-: | :-: |
| `dev` | `baseline_tech` | 241410.5639 | 241410.5639 | 233 | 233 | AYNI |
| `dev` | `veto_all_window` | 260091.4251 | 260091.4251 | 178 | 178 | AYNI |
| `dev` | `veto_nodkb_window` | 231061.0061 | 231061.0061 | 205 | 205 | AYNI |
| `dev` | `veto_nodkb_cycle` | 156439.4125 | 156439.4125 | 164 | 164 | AYNI |
| `val` | `baseline_tech` | 111234.7061 | 111234.7061 | 80 | 80 | AYNI |
| `val` | `veto_all_window` | 107426.3392 | 107426.3392 | 69 | 69 | AYNI |

---

## Faz 5: Plan ve Kritik Kurallar (henüz başlamadı)

**Test seti çakışma kontrolü**
- `test` bölmesi (2025-07-01 – 2026-12-04) Faz 3'te yalnızca teknik strateji (`v0.3.0`) için açılmıştır.
- Faz 5'te haber ağırlığı (w_N), zaman bozunumu (yarı ömür) ve al/sat eşiklerinin seçimi **yalnızca `val`** (2024-01-02 – 2025-06-30) bölmesinde yapılacak.
- En iyi parametreler dondurulduktan sonra `test` bölmesi `--final` bayrağıyla **yalnızca bir kez** çalıştırılacak. Raporda "Faz 3 saf teknik test" ile "Faz 5 birleşik final test" şeffafça karşılaştırılacak.
- `test` sonucuna bakılarak parametre **değiştirilmeyecek**.
- **[TEYİT]** `test` bölmesi teknik bileşen için görüldüğünden artık tamamen "taze" değil. Raporda bu sınırlılık belirtilmeli. Ayrıca Faz 4 sonucu (veto'nun `val`'de doğrulanmaması) Faz 5 tasarımında dikkate alınmalı.
========================================================================
# Faz 5 Ön Kayıt (deneyden ÖNCE yazıldı, 7 Aralık 2026)

Bu belge ve `configs/combined.yaml`, val ızgarası çalıştırılmadan commit'lenir. Sonuç görüldükten sonra
kurallar değiştirilmez. Faz 4'te "val için nicel geçme/kalma eşiği tanımlanmadı" eksiği burada kapatılıyor.

## A. Yönetim kararları

| # | Karar | Gerekçe |
| :-: | :-- | :-- |
| D1 | Dört kolun hepsi **`entry_v3`** (dondurulmuş `v0.3.0`) bazında. Faz 4'ün ham `baseline.yaml` bazı kullanılmaz. | `test` bu stratejiyle açıldı, teslimin ana sonucu o. DEVLOG [TEYİT]-1 kapanır. |
| D2 | **Faz 1-3 çekirdek dosyalarına ve `news_signals.py`'ye dokunulmaz.** Yeni kod `combined/` altında, haber toplama `news/aggregate.py`'de. `decide` planda `signals.py` içindeydi; dondurulmuş dosyayı bozmamak için `combined/decision.py`'ye alındı. | Faz 4'teki sıfır regresyon kuralı. |
| D3 | Haber veto'su KAPALI kalır (`veto.enabled: false`). Faz 5'te haber, veto değil skor bileşenidir. | Faz 4: veto val'de doğrulanmadı. |
| D4 | **`w_t = 1` sabit, toplam 1'e normalize edilmez**: `S = clip(T + w_n·N)`. | Normalize edilirse haber olmayan günlerde (çoğu gün) T küçülür, eşik fiilen yükselir; haber etkisi ile eşik etkisi karışır. `w_n=0` teknikle birebir aynı olmak zorunda. |
| D5 | **Eşdeğerlik kapısı:** ızgaradan önce `w_n=0` birleşik yol, Faz 3 yoluyla (final equity + işlem sayısı) eşleşmeli. Eşleşmezse ızgara çalışmaz. | Mantık hatasını (yol farkı) erken yakalar. |
| D6 | Haber verisi durumları ayrı: `ok`, `ok_no_news` (N=0 meşru), `no_coverage` ve `error` (**BEKLE + neden**). Teknik çıkış (T ≤ 0) haber güvenilmez olsa da SAT'a izin verir. | Plan: "haber yok"u sessizce N=0 yapma. |
| D7 | DKB (Borsa bülteni) N hesabına **girmez**. Kural tabanlı DKB filtresi teslim sonrası işi. | Faz 4: kazancın kaynağı DKB idi, şirket haberi değil. |
| D8 | `conf_min = 0.70` (Faz 4 kilidi), ayarlanmaz. Model ikili (nötr yok), düşük güvenli tahmin sayılmaz. | Her bildirimin ±1'e zorlanması gürültü üretir. |
| D9 | Ana sonuç **saf hisse** (`earn_idle_cash_yield=false`). %40 nakit getirili görünüm yalnızca ikincil. | Katılım uyumu; Faz 3 bulgusu: getirinin yarısı nominal faiz. |
| D10 | Haber ağırlıkları/eşikleri **yalnızca `val`**'de aranır, **en fazla 12 deneme** (8 birleşik + 4 yalnız-haber). `w_n=0` ve eşdeğerlik kontrolü deneme sayılmaz. | `val` artık geliştirme verisi; çoklu test riski raporda yazılır. |

> **Düzeltme notu (7 Aralık, hiçbir deney çalışmadan önce):** `combined.yaml` içindeki `decision.sell_th` ilk yazımda 0.0 idi;
> dondurulmuş `exp_v3_entry.yaml` değeri 0.10 olduğu için 0.10'a hizalandı (yazım hatası, sonuca bakılarak yapılmış değişiklik değil).
> Adapter eşikleri base config ile karşılaştırır, uyuşmazlıkta çalışmayı reddeder.

## B. Seçim ve kabul kuralları (önceden)

- **Seçim:** en yüksek `val` net CAGR, `n_trades >= 50` (teknik: 80). Hiçbiri yoksa en iyisi `below_min_trades` bayrağıyla.
- **"Haber katkı sağladı" etiketi için üç koşulun hepsi:** (a) val net getiri farkı ≥ +2 puan, (b) PF teknikten düşük değil,
  (c) günlük getiri farkının %90 eşleşik blok-bootstrap aralığının alt sınırı > 0.
- Koşullardan biri sağlanmazsa etiket: **"katkı gösterilemedi"**. Bu geçerli, raporlanabilir bir sonuçtur.
- Etiketten bağımsız olarak dört kol `test`'te aynı tek çağrıda koşar; sonuç olduğu gibi yazılır.

## C. `test` bölmesi protokolü

1. Faz 4 ön kaydı "test için haber çekilmeyecek" diyordu. **Değişiklik:** parametre donmadan önce yalnızca
   `2025-07-01 – 2026-12-04` KAP **çekimi ve BERT skorlaması** yapılabilir; hiçbir backtest/metrik hesaplanmaz.
2. **Kapsam kapısı (final öncesi):** `FAILED` ay oranı > %25 veya boş sembol-ay oranı > %40 ise birleşik ve
   yalnız-haber kolları test'te çalıştırılmaz; rapora "kapsam yetersiz" yazılır (teknik ve benchmark yine raporlanır).
3. `--stage final` tek sefer (`results/faz5/final_lock.jsonl`). Çökme sonrası yalnızca aynı config+commit ile devam.
4. Raporda: test teknik bileşen için Faz 3'te görüldü (taze değil). `test_final_v3` ve `test_final_cash_yield`
   **aynı 85 işlemin iki raporlama görünümü**; "tek seferlik" ifadesi bu anlamda.

## D. Bilinen sınırlılıklar (rapora girecek)

Hayatta kalma yanlılığı (5 hisse); val geliştirme verisi; 12 deneme çoklu test riski; ikili BERT + tek etiketleyicili
audit (precision 0,33); test teknik açıdan taze değil; az işlem sayısı (aralıklar geniş); look-ahead (model
eğitim verisi) riski; veri kaynağı resmî değil (yfinance, KAP uç noktaları kırılgan).

## E. Takvim (teslim 11 Aralık)

| Gün | İş |
| :-- | :-- |
| 7 Ara (Pzt) | Kod + testler commit; test dönemi KAP çekimi başlat; `adapter.py` bağla |
| 8 Ara (Sal) | Eşdeğerlik kapısı, val ızgarası, `faz5-parametre-dondurma` tag |
| 9 Ara (Çar) | Kapsam kapısı, final koşusu (tek sefer), bootstrap, DEVLOG. Öğleden sonra Faz 6 başlar |
| 10 Ara (Per) | CLI, README, temiz kurulum, rapor |
| 11 Ara (Cum) | Prova ve teslim. **Yeni özellik yok** |
