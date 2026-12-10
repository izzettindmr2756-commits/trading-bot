# BIST Katılım Algoritmik Sinyal ve Backtest Botu (Bitirme Projesi)

BIST Katılım evrenindeki seçili hisseler (`ASELS`, `THYAO`, `EREGL`, `TUPRS`, `BIMAS`) için günlük teknik göstergeler ve yerel Türkçe finansal haber duygu analiziyle **`AL` / `SAT` / `BEKLE`** sinyali, gerekçe ve geçmiş benzetim (backtest) üreten yerel yazılım projesi.

> **ÖNEMLİ UYARI:** Bu yazılım yalnızca eğitim ve akademik araştırma amaçlı bir karar destek/benzetim aracıdır. **Hiçbir aracı kuruma bağlanmaz, otomatik emir göndermez ve gerçek para ile işlem yapmaz. Üretilen çıktılar yatırım tavsiyesi değildir.**

---

## Proje Durumu

| Faz | Kapsam | Durum |
| :--- | :--- | :--- |
| **Faz 0–1** | Proje iskeleti, SQLite veri katmanı, OHLCV veri çekimi ve doğrulama (`yfinance`) | Tamamlandı |
| **Faz 2** | Zaman sızıntısız teknik göstergeler (`EMA`, `RSI`, `ATR`, hacim) ve kural tabanlı sinyal üretimi | Tamamlandı |
| **Faz 3** | T+1 açılış icralı deterministik backtest motoru, BIST tavan/taban ve maliyet modeli (`exp_v3_entry`) | Tamamlandı |
| **Faz 4** | KAP & RSS haber toplama, yerel BERT (`savasy/bert-base-turkish-sentiment-cased`) duygu çıkarımı | Tamamlandı |
| **Faz 5** | Dört kollu kör final değerlendirme (`buy_hold`, `tech`, `combined`, `news_only`) ve istatistiksel doğrulama | Tamamlandı (Kilitli) |
| **Faz 6** | İnce CLI orkestrasyon katmanı (`tradingbot.cli`), paketleme (`pyproject.toml`) ve teslim dokümantasyonu | Tamamlandı |

---

## Temel Mimari İlkeler

* **İleriye Bakma Sızıntısı Yok (Point-in-Time):** Tüm teknik göstergeler ve haber pencereleri yalnızca o an erişilebilir olan geçmiş veriyi kullanır. Sinyaller **T günü kapanışında** hesaplanır, varsayımsal işlem icrası **T+1 günü açılışında** gerçekleşir.
* **Kronolojik Veri Bölmeleri ve Kural 3:**
  * `dev`: `2020-01-02` – `2023-12-29` (geliştirme ve keşif)
  * `val`: `2024-01-02` – `2025-06-30` (doğrulama ve parametre seçimi)
  * `test`: `2025-07-01` – `2026-12-31` (**Kilitli** — CLI üzerinden `backtest --split test` çalıştırılması engellenmiştir)
* **Güvenli Varsayılan (`BEKLE`):** Veritabanında mum yoksa, gösterge ısınma süresi tamamlanmamışsa, mum işlem görmüyorsa veya son fiyat verisi referans tarihten **5 takvim gününden eskiyse** sistem otomatik olarak `BEKLE` üretir.

---

## Kurulum

**Gereksinimler:** Python 3.12+ (CPU üzerinde çalışır, GPU gerektirmez).

### Windows (PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
```

### Linux / macOS
```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
```

---

## Komut Satırı (CLI) Kullanımı

Tüm işlemler `python -m tradingbot.cli` giriş noktası üzerinden yürütülür. Her çalıştırma benzersiz bir `run_id` ile loglanır.

### 1. Fiyat Verisi Çekme (`ingest`)
Günlük OHLCV verisini çeker, doğrular ve SQLite veritabanına yazar. Ana veritabanına dokunmadan deneme yapmak için `--db` ile ayrı dosya belirtebilirsiniz:

```powershell
# Varsayılan veritabanını güncelle (data/tradingbot.db)
python -m tradingbot.cli ingest

# Ayrı bir demo veritabanına yaz
python -m tradingbot.cli ingest --db data/demo.db --start 2024-01-01
```

### 2. Günlük Sinyal Analizi (`analyze`)
Dondurulmuş `configs/exp_v3_entry.yaml` ayarlarıyla tüm geçmişi yükler ve en son kapanış (`T`) için `AL` / `SAT` / `BEKLE` kararı üretir:

```powershell
python -m tradingbot.cli analyze
python -m tradingbot.cli analyze --db data/demo.db --symbols ASELS THYAO
```

### 3. Geçmiş Benzetim (`backtest`)
Yalnızca `dev` veya `val` bölmelerinde deterministik backtest çalıştırır (`test` bölmesi kilitlidir ve çıkış kodu `1` ile reddedilir):

```powershell
python -m tradingbot.cli backtest --split val
python -m tradingbot.cli backtest --split dev --config configs/baseline.yaml
```

### 4. Kilitli Faz 5 Final Raporunu Görüntüleme (`report`)
`results/faz5/final_results.json` dosyasını salt-okunur biçimde ekrana basar (hiçbir yeniden hesaplama yapmaz):

```powershell
python -m tradingbot.cli report
```

---

## Faz 5 Dört Kollu Final Karşılaştırma Özeti (Kilitli)

Kilitli `results/faz5/final_results.json` (Commit: `cd99b39`, Config Hash: `5ed2dbedb3556009`) sonuçları:

| Kol | Net Getiri | Net CAGR | Maks. Düşüş (Max DD) | Profit Factor | İşlem Sayısı | Toplam Maliyet (TL) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `buy_hold` | %72.22 | %46.93 | -%18.84 | n/a | 0 | 0.00 |
| `tech` | %35.52 | %24.01 | -%10.20 | 1.63 | 85 | 6154.65 |
| `combined` | %36.62 | %24.72 | -%12.68 | 1.74 | 80 | 5700.24 |
| `news_only` | %32.32 | %21.93 | -%7.00 | 2.09 | 54 | 3855.63 |

* **İstatistiksel Karşılaştırma (`combined` − `tech`):** `+1.09` puan net getiri farkı; `%90` blok bootstrap güven aralığı `[-0.018%, +0.023%]`, $p(\Delta \le 0) = 0.4306$.
* **Bilimsel Sonuç (`KATKI_GOSTERILEMEDI`):** Haber duygu bileşeninin tek başına teknik stratejiye istatistiksel olarak anlamlı bir ek getiri sağladığı gösterilemediğinden, üretim/demo sinyal katmanında dondurulmuş saf teknik yapılandırma (`configs/exp_v3_entry.yaml`) kullanılmaktadır.

---

## Testleri Çalıştırma

Tüm birim ve entegrasyon testleri ağ bağlantısı gerektirmeden (offline) çalışır:

```powershell
pytest -v
```

---

## Dizin Yapısı

```text
trading-bot/
├── configs/                 # Dondurulmuş strateji ve deney YAML dosyaları (exp_v3_entry.yaml vb.)
├── data/                    # Yerel SQLite veritabanları (.gitignore ile hariç tutulur)
├── results/
│   └── faz5/                # Kilitli Faz 5 final sonuçları (final_results.json)
├── src/tradingbot/
│   ├── cli.py               # Ana CLI orkestrasyon katmanı (Faz 6)
│   ├── config.py            # YAML yapılandırma yükleyici ve doğrulayıcı
│   ├── indicators.py        # Teknik gösterge hesaplamaları (dokunulmaz çekirdek)
│   ├── signals.py           # Sinyal ve gerekçe üretimi (dokunulmaz çekirdek)
│   ├── data/                # OHLCV veri çekimi, doğrulama ve SQLite katmanı
│   ├── backtest/            # T+1 backtest motoru, maliyet ve risk kuralları
│   └── news/                # KAP/RSS haber toplama, yerel BERT çıkarımı ve birleştirici
├── tests/                   # Ağsız birim ve CLI entegrasyon testleri
├── DEVLOG.md                # Faz bazlı mühendislik günlüğü
├── pyproject.toml           # Paket tanımı
└── requirements.txt         # Sabitlenmiş bağımlılık listesi
```