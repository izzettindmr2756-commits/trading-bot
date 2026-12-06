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

**Ne yaptım:** `indicators.py` (EMA, RSI, ATR, göreli hacim, düzeltilmiş OHLC, veri kırılması ve hayalet mum tespiti) ve `signals.py` (teknik skor T, AL/SAT/BEKLE ve gerekçe) yazıldı. Testler golden değerleri, kesme testini ve gerçek hayat senaryolarını (temettü, bedelsiz, boşluk) kapsıyor. 97 test geçiyor (Faz 1 dahil).

**Teknik skor:** T, trend ve momentumun ağırlıklı toplamı, hacim çarpanıyla ayarlı, [−1, +1] aralığında. Trend: tanh((EMA20 − EMA50) / (2·ATR)). Momentum: (RSI − 50) / 20. Hacim yön vermez, güveni artırır veya azaltır; aşırı uzamış harekette yüksek hacmi "boşalma" sayar. Uzama eşiği vadeyle ölçeklenir (√H). Belirsiz rejimde (fiyat ile EMA'lar çelişiyorsa) trend ağırlığı 0,35, trend rejimlerinde 0,60. Fiyat EMA20'den √H ATR'den fazla uzaksa veya RSI 75'in üstündeyse yeni giriş engellenir, açık pozisyon sattırılmaz. AL ≥ 0,40, SAT ≤ 0. Tüm dönüşümler sabit parametreli, tüm seri üzerinden normalizasyon yok.

**Kararlar:**
- Fiyatlar adj_close/close oranıyla düzeltilmiş evrene taşınıyor; yoksa temettü gününde ATR sahte sıçrıyor.
- `is_valid` ısınması 150 satır (planda n). EMA ve Wilder ortalamaları ilk gözlemle tohumlandığı için 50. satırda EMA50'nin %14'ü, RSI'nin %38'i hâlâ ilk fiyattan geliyor.
- Veri kırılması: tek günde %20+ hareket, close/adj_close oranında %25+ sıçrama veya 14 günden uzun boşlukta seri baştan başlıyor, 150 satır BEKLE.
- `technical_score` artık sadece sayı değil, skor, eylem, rejim ve gerekçe döndürüyor (planda float'tı).

**Hayalet mumlar:** Kırılma kuralı ilk çalışmada ASELS ve THYAO'da 15 Şubat 2023'ü yanlışlıkla alarm saydı. Sebep, iptal edilen 8 Şubat seansından Yahoo'da kalan sahte mumdu (O=H=L=C, hacim 4-2500). Gerçek 7→15 Şubat hareketi beş hissede de tavandı (%9,9-10,0). `indicators.py` artık düz ve hacmi önceki 20 gün medyanının %1'inden az mumları hesaptan çıkarıyor (`sahte_mum`, `tradable=False`). Gerçek veride 15 mum yakalandı: 2020-03-11 (beşi, hacim 0, Yahoo boşluğu önceki kapanışla doldurmuş, borsa o gün açıktı), 2023-02-08 (beşi), 2024-04-09 ve 2022-06-27 (EREGL, BIMAS), 2021-11-30 (THYAO). Son ikisinin nedeni bilinmiyor, etkisi tek mum. Gerçek büyük günler korunuyor (ASELS 2020-02-12, +%12,9, hacim 5 kat). Fiyat marjı 13 Mart 2020'ye kadar ±%20, sonra ±%10 (haber kaynağına dayanıyor, resmî duyuruyla teyit edilecek).

**Hacim:** Bedelsiz günlerinde düzeltilmiş. TUPRS 2023-04-04'te önceki/sonraki 20 gün medyan oranı 0,61, hacim sürekli; Yahoo 7:1 bölünmeyi fiyatta ve hacimde düzeltmiş. 2 katlık bölünmeleri (ASELS, EREGL, BIMAS) ayrıca ölçmedim, etkisi `rel_volume` ile sınırlı.

**Açık kalanlar:**
- EREGL 2022-03-22 temettüsü ≈ 2,22 TL çıkıyor, KAP ile teyit: ____
- İngest seans bitmeden çalışırsa son mum yarım olabilir, Faz 1'de bunun kontrolü yok.
- Rejim ağırlıkları ve giriş engeli varsayım; ablation Faz 5'te, işe yaramazsa raporda yazacağım.

**Faz 3'e not:** Simülatör `tradable=False` günde işlem yapmaz (T+1 sonraki işlem gününe kayar). Deneme sayısı şu an 0; doğrulama dönemi planı 18 deneme (H × vol_sens × buy_th) + 3 ablation.

**Öğrendiklerim:** (kodu okuyunca yazacağım)

==============================================================================
# Faz 3 Deterministik Backtest Motoru ve Örneklem Dışı (OOS) Doğrulama (29 Kasım - 5 Aralık 2026)

**Durum:** Tamamlandı ve Donduruldu (`v0.3.0-phase3`)  
**Evren:** BIST Katılım (`ASELS`, `THYAO`, `EREGL`, `TUPRS`, `BIMAS`)  
**Başlangıç Sermayesi:** 100.000,00 TL (Maksimum 5 eşit ağırlıklı pozisyon, 10–20 gün vade)

---

## 1. Fazın Amacı ve Mimari Kapsam

Faz 3 kapsamında Faz 2'de üretilen teknik indikatör ve al/sat sinyallerini gerçekçi BIST piyasa sürtünmeleri altında test eden, *look-ahead bias* içermeyen, deterministik bir simülasyon ve performans ölçüm çekirdeği (`src/tradingbot/backtest/`) inşa edildi.

### Temel Simülasyon Kuralları
* **Emir İcrası ($T+1$ Açılış):** $T$ günü kapanışında üretilen sinyaller $T+1$ işlem günü açılış fiyatından icra edilir.
* **Risk ve Çıkış Yönetimi:** Giriş günü kilitlenen `ATR-14` bazlı başlangıç zarar-durdur (`atr_stop`), iz süren kâr kilitleme (`atr_trailing_stop`), maksimum elde tutma süresi (`zaman_cikisi`) ve teknik `sat_sinyali`.
* **BIST Piyasa Sürtünmeleri:** Tek yön `10 bps` (`%0,10`) komisyon, `5 bps` (`%0,05`) fiyat kayması (*slippage*), `tradable=False` (hayalet mum) koruması ve tavan/taban kilitlenme ertelemesi.
* **Zaman Bölmeleri (*Temporal Splits*):**
  * `dev` (Geliştirme / Kalibrasyon): `2020-01-02` – `2023-12-29` (`1.002` işlem günü)
  * `val` (Doğrulama / OOS-1): `2024-01-02` – `2025-06-30` (`371` işlem günü)
  * `test` (Kör Final Testi / OOS-2): `2025-07-01` – `2026-12-04` (`357` işlem günü, tek seferlik `--final` kilidi)

---

## 2. Kod Tabanı Geliştirmeleri

1. **Simülasyon Çekirdeği ve Boşta Nakit Getirisi (`config.py`, `simulator.py`, `metrics.py`):**
   * Kuralların seçiciliği nedeniyle sermayenin ~%47–58'inin nakitte beklediği günlerde fırsat maliyetinin Sharpe/CAGR metriklerini yapay olarak bastırmasını önlemek amacıyla `BacktestConfig` içine opsiyonel `earn_idle_cash_yield` (`default: False`) ve `idle_cash_rate_annual` parametreleri eklendi.
   * Varsayılan olarak kapalı tutulan bu özellik, yalnızca gün sonu boşta kalan nakit bakiyesine gecelik bileşik getiri uygular; hisse alım-satım kararlarını ve işlem kayıtlarını (`trades.csv`) değiştirmez.
2. **Raporlama ve Manuel Hesaplama Özeti (`cli.py`):**
   * Backtest CLI raporu altına; hisse net kârı, boşta nakit getirisi, komisyon+kayma maliyeti, kârlı/zararlı işlem dağılımı, pozisyon-gün hacmi ve payoff oranı gibi manuel kontrol ve katılım finans ayrıştırması için gereken ham verileri listeleyen özet tablosu eklendi.
3. **Birim Test Kapsamı (`tests/test_simulator.py`):**
   * Deterministiklik, T+1 icra, tavan/taban ertelemesi, maliyet ayrımı ve boşta nakit bileşik faiz doğrulaması dahil **121 birim testi** yeşil (`passed`) duruma getirildi.

---

## 3. Strateji İterasyonları (`dev` → `val` Kalibrasyonu)

Aşırı uyumu (*overfitting*) önlemek için `dev` bölmesinde yalnızca iktisadi gerekçesi olan 3 yapısal iterasyon yürütüldü:

| Sürüm / Yapılandırma | Yapılan Değişiklik | `dev` Net CAGR | `dev` Profit Factor | `dev` MaxDD | `val` Net CAGR | `val` Profit Factor |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **`baseline`** (`configs/baseline.yaml`) | Ham teknik kurallar (8.09 gün ort. vade) | `%24,84` | `1,65` | `%-21,35` | `%7,52` | `1,26` |
| **`hold_v2`** (`configs/exp_v2_hold.yaml`) | Elde tutma ve trailing stop gevşetmesi | `%32,55` | — | — | — | — |
| **`entry_v3`** (`configs/exp_v3_entry.yaml`) | Giriş eşiği (`buy_th: 0.32`) ve `entry_guard` filtresi | `%40,32` | `2,11` | `%-16,79` | `%13,56` | `1,51` |
| **`exp_v4_cash_yield`** (`configs/exp_v4_cash_yield.yaml`) | `entry_v3` kuralları + `%40` yıllık boşta nakit getirisi | `%69,08` | `2,08` | `%-16,55` | `%38,74` | `1,50` |

---

## 4. Kör `test` Bölmesi Final Sonuçları (`2025-07-01` – `2026-12-04`)

Parametreler dondurulduktan sonra daha önce hiç açılmamış `test` bölmesi tek seferlik çalıştırıldı:

| Metrik | `test_final_v3` (Nakit `%0`) | `test_final_cash_yield` (Nakit `%40`) | Benchmark (Eşit Ağırlık B&H) |
| :--- | :---: | :---: | :---: |
| **Net Toplam Getiri (Brüt)** | `%35,52` (`%42,34`) | **`%71,20`** (`%79,79`) | `%72,22` |
| **Net Yıllık Getiri CAGR (Brüt)** | `%24,01` (`%28,39`) | **`%46,32`** (`%51,47`) | — |
| **Maksimum Düşüş MaxDD (Brüt)** | `%-10,20` (`%-9,53`) | **`%-8,67`** (`%-8,28`) | — |
| **Sharpe / Sortino Oranı** | `-0,78` / `-1,08` | **`+0,38` / `+0,55`** | — |
| **Calmar Oranı** | `2,35` | **`5,34`** | — |
| **Kapalı İşlem / Kazanma Oranı** | `85` / `%40,00` | `85` / `%40,00` | — |
| **Kâr Faktörü / Payoff Oranı** | `1,63` / `2,44` | `1,62` / `2,43` | — |
| **Ort. Elde Tutma / Maliyet** | `11,13` gün / `6.154,65 TL` | `11,13` gün / `6.754,76 TL` | — |

* **Çıkış Nedenleri Dağılımı (`test`):** `atr_trailing_stop`: **52** (`%61,2`), `zaman_cikisi`: **20** (`%23,5`), `sat_sinyali`: **9** (`%10,6`), `atr_stop`: **3** (`%3,5`), `donem_sonu`: **1** (`%1,2`).

---

## 5. Aşırı Uyum (Overfitting) Denetimi ve Metodolojik Kısıtlar

* **Genelleme Tutarlılığı:** Saf hisse kâr faktörü `dev` (`2,11`) → `val` (`1,51`, `%71,6` koruma) → `test` (`1,63`, `%77,3` koruma) şeklinde yüksek kararlılık gösterdi. Kârların ~%61–66'sının iz süren stopla kilitlenmesi ve ortalama kazanç/kayıp oranının `2,38–2,63` bandında sabit kalması eğri uydurma olmadığını doğrulamaktadır.
* **Bilinen Kısıtlar (Bitirme Projesi Şeffaflık Notu):**
  1. *Hayatta Kalma Yanlılığı (Survivorship Bias):* 5 hisselik evren 2026 itibarıyla endekste güçlü kalan şirketlerden seçilmiştir.
  2. *Nominal Faiz Katkısı:* `exp_v4_cash_yield` toplam getirisinin yaklaşık yarısı Türkiye'deki yüksek TL faiz ortamından kaynaklanmaktadır; saf hisse motorunun 2024–2026 (`val + test`) yıllık bileşik getirisi `%18,57` (`test`'te `%24,01`) düzeyindedir.
  3. *Katılım Finans Ayrımı:* Faizsiz saf hisse performansı değerlendirilirken `exp_v3_entry.yaml` çıktıları baz alınmalıdır.

---

## 6. Faz 4 Geçiş Kararı

Faz 3 teknik backtest çekirdeği bu metriklerle mühürlenmiştir. Faz 4'te (`src/tradingbot/news/`) BIST Katılım evrenindeki şirketlerin **KAP bildirimleri** seans kapanış saatleriyle (`18:10`) hizalanarak toplanacak, LLM duygu analizi ile olumsuz haber şoklarında hatalı alım sinyallerini veto eden hibrit karar katmanı eklenecektir.

===============================================================================

## [2026-12-06] Faz 4 Metodoloji Düzeltmesi ve Ön Kayıt Güncellemesi

1. **İlk Kapsama Ölçümü Düzeltmesi:**
   - `kap_api` ölçümünde boş `mkkMemberOidList: []` gönderildiği için tüm BIST (~600 şirket) çekilmiş (%0,67 verim) ve 101. istekte `HTTP 429 (Request Limit Exceeded)` alınmıştır.
   - `2024-04` – `2026-12` arası 33 ay boş değil **"ölçülemedi (`FAILED`)"** statüsündedir; B planı eşik (b) hesabına dahil edilmez.
   - `google_rss` (`site:foreks.com`), sentetik saat yığılması (`07:00`/`08:00 GMT`), `%97,3` `THYAO` baskınlığı ve tarih filtresi sızıntısı nedeniyle **backtest sinyalinden tamamen çıkarılmıştır**; yalnızca kapsama karşılaştırma tablosunda anılacaktır.

2. **Kapsama ve B Planı Karar Eşiği (Ölçüm Öncesi Kilit):**
   - `test` bölmesi haber çekimi için açılmayacaktır; kapsama ve çekim yalnızca `val` (`2024-01-02` – `2025-06-30`, 18 ay) ve `dev` (`2020-01-02` – `2023-12-29`, 48 ay) üzerinde yürütülür.
   - **B Planı Tetikleme Koşulu (veya):**
     (a) `val` döneminde teknik stratejinin `AL` sinyali ürettiği günlerden önceki $N$ işlem günü penceresinde haberi olan gün sayısı **`< 15`** ise, VEYA
     (b) `val` döneminde `OK` statüsüyle ölçülebilen hücrelerde boş `sembol × ay` oranı **`> %40`** ise.
   - **Süre Sınırı:** 8 Aralık 2026 akşamına kadar `val` verisi tamamlanamazsa B planına (olay çalışması + sınırlılıklar) geçilecek ve rapora *"kapsama ölçülemedi"* notu düşülecektir.

## Faz 4 — KAP Haber Duygu Analizi ve Negatif Haber Vetosu (Tamamlandı)

- **Kapsama ve B Planı Kararı:** KAP JSON API (`memberType='IGS'`, doğrulanmış 5 MKK OID) üzerinden `val` (`18/18` ay OK, `886` eşleşme) ve `dev` (`48/48` ay OK, `2.141` eşleşme) olmak üzere toplam `3.007` tekil bildirim (`3.027` hisse-haber eşleşmesi) çekildi. `val` boş sembol-ay oranı `%0,0` (`0/90`) ve haberli AL giriş günü `41/69` (>= 15) gerçekleştiği için B Planı tetiklenmedi ve Seçenek C yürütüldü. `test` bölmesi (`2025-07` sonrası) kilitli tutuldu.
- **Sızıntısız Zaman Ataması ve Offline Skorlama:** UTC damgaları `Europe/Istanbul` saatine çevrilerek `18:10` (arife `12:40`, saatsiz `23:59`) sonrası bildirimler ertesi işlem gününe aktarıldı. Yerel `savasy/bert-base-turkish-sentiment-cased` modeli çevrimdışı modda çalıştırılarak `1.530` pozitif ve `1.477` negatif skor üretildi.
- **Manuel Kalibrasyon (`n=60`, Kör Değerlendirme):** `TP(neg)=10`, `FP(neg)=20`, `FN(neg)=0`, `TN(pos)=30` ile `Accuracy = %66,7`, `Negative Recall = 1,000`, `Negative Precision = 0,333`, `Negative F1 = 0,500` ve `Cohen's kappa = 0,333` ölçüldü. Model olumsuz bildirimleri hiç kaçırmazken (`FN=0`) resmi KAP dilinde muhafazakâr (`FP=20`) davrandı.
- **`dev` Ablasyon ve Tek Seferlik `val` Doğrulaması (`N=3`, `P(neg)>=0.70`):**
  - `dev` (`2020–2023`): Dondurulan `veto_all_window` kuralı net getiriyi `%141,41`'den `%160,09`'a (`+18,68` puan) yükseltirken Max Drawdown'ı `-%21,35`'ten `-%14,67`'ye düşürdü (Calmar `1,16` -> `1,86`, Profit Factor `1,65` -> `2,07`).
  - `val` (`2024–2025/06`, tek seferlik OOS): `veto_all_window` volatiliteyi (`%10,44` -> `%9,12`), Max Drawdown'ı (`-%9,78` -> `-%8,97`) ve kazanma oranını (`%47,50` -> `%49,28`) iyileştirirken, düşük volatiliteli yatay rejimde `FP` kaynaklı giriş gecikmesi nedeniyle net getiride `%11,23` vs `%7,43` (`-3,81` puan) sonuç verdi.

===============================================================================

## Faz 5 not:
Faz 5 Kritik Kural — Test Seti Çakışma Kontrolü:test bölmesi (2025-07-01 – 2026-12-04) Faz 3'te yalnızca teknik strateji (v0.3.0) için bir kez açılmıştır. Faz 5'te haber ağırlığı ($w_N$), zaman bozunumu (yarı ömür) ve al/sat eşiklerinin seçimi kesinlikle yalnızca val (2024-01-02 – 2025-06-30) bölmesinde yapılacaktır. En iyi parametreler dondurulduktan sonra test bölmesi --final bayrağıyla yalnızca bir kez çalıştırılacak ve raporda "Faz 3 Saf Teknik Testi vs. Faz 5 Birleşik Final Testi" olarak şeffafça karşılaştırılacaktır. test sonucuna bakılarak parametre değiştirilmeyecektir.

===============================================================================