# src/tradingbot/cli.py
"""BIST Katılım Algoritmik Trading Botu — Ana Komut Satırı Arayüzü (Faz 6).

İnce orkestrasyon katmanıdır; hesap yapmaz, mevcut modülleri çağırır.
Üretilen sinyaller T kapanışında hesaplanır, işlem T+1 açılışındadır.
Emir göndermez, yatırım tavsiyesi değildir.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import math
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from tradingbot.backtest.runner import run_backtest_experiment
from tradingbot.config import AppConfig, load_config
from tradingbot.data.ingest import (
    DEFAULT_START,
    DEFAULT_SYMBOLS,
    print_report,
    run_ingest,
)
from tradingbot.data.store import load_candles
from tradingbot.indicators import compute_features
from tradingbot.signals import BEKLE, technical_signals

LOGGER = logging.getLogger("tradingbot.cli")
MAX_STALE_CALENDAR_DAYS = 5
ALLOWED_BACKTEST_SPLITS = ("dev", "val")


def _make_run_id() -> str:
    """Her CLI çalıştırması için benzersiz kimlik üretir."""
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"cli_{ts}_{uuid.uuid4().hex[:6]}"


def _configure_logging(run_id: str) -> None:
    """Çalıştırma kimliğini içeren standart log biçimini ayarlar."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        logging.Formatter(f"%(asctime)s | %(levelname)s | run_id={run_id} | %(message)s")
    )
    LOGGER.handlers.clear()
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False


def analyze_symbol_latest(
    candles: pd.DataFrame,
    symbol: str,
    cfg: AppConfig,
    as_of_date: date,
) -> dict[str, str]:
    """Tek hissenin son mumu için güvenli sinyal satırı üretir (saat dışarıdan verilir)."""
    if candles.empty:
        return {
            "symbol": symbol,
            "signal_date": "yok",
            "action": BEKLE,
            "score": "n/a",
            "reason": "veri_yok (veritabanında mum bulunamadı)",
        }

    feats = compute_features(candles, cfg.indicators)
    sigs = technical_signals(feats, cfg.signals)

    last_feat = feats.iloc[-1]
    last_sig = sigs.iloc[-1]
    last_date = pd.Timestamp(last_feat["trade_date"]).date()
    sig_date_str = last_date.isoformat()
    age_days = (as_of_date - last_date).days

    if not bool(last_feat["tradable"]):
        extra = str(last_feat.get("invalid_reason") or "sahte_mum")
        return {
            "symbol": symbol,
            "signal_date": sig_date_str,
            "action": BEKLE,
            "score": "n/a",
            "reason": f"islem_gormeyen_mum ({extra})",
        }

    raw_score = float(last_sig["score"])
    if not bool(last_feat["is_valid"]) or math.isnan(raw_score):
        return {
            "symbol": symbol,
            "signal_date": sig_date_str,
            "action": BEKLE,
            "score": "n/a",
            "reason": str(last_sig["reasons"]),
        }

    if age_days > MAX_STALE_CALENDAR_DAYS:
        return {
            "symbol": symbol,
            "signal_date": sig_date_str,
            "action": BEKLE,
            "score": "n/a",
            "reason": f"eski_veri (son mum {sig_date_str}, {age_days} takvim günü eski > {MAX_STALE_CALENDAR_DAYS})",
        }

    return {
        "symbol": symbol,
        "signal_date": sig_date_str,
        "action": str(last_sig["action"]),
        "score": f"{raw_score:+.3f}",
        "reason": str(last_sig["reasons"]),
    }


def _summarize_artifacts(artifacts: Any) -> dict[str, Any]:
    """ExperimentArtifacts alanlarını ve üretilen JSON özetlerini okunabilir sözlüğe çevirir."""
    raw = dataclasses.asdict(artifacts) if dataclasses.is_dataclass(artifacts) else vars(artifacts)
    info: dict[str, Any] = {}
    run_dir: Path | None = None

    for key, val in raw.items():
        if isinstance(val, (str, int, float, bool)):
            info[key] = val
        elif isinstance(val, Path):
            info[key] = str(val)
            if val.is_dir():
                run_dir = val
            elif val.is_file() and val.suffix.lower() == ".json":
                try:
                    loaded = json.loads(val.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        info.update(loaded)
                except Exception:  # noqa: BLE001
                    pass
        elif isinstance(val, dict):
            info.update(val)

    if run_dir is not None and run_dir.is_dir():
        for jf in sorted(run_dir.glob("*.json")):
            if jf.name.lower() in ("config.json", "resolved_config.json"):
                continue
            try:
                loaded = json.loads(jf.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    info.update(loaded)
            except Exception:  # noqa: BLE001
                continue

    return info


def cmd_ingest(args: argparse.Namespace) -> int:
    """Fiyat verisini çeker, doğrular ve SQLite veritabanına yazar."""
    LOGGER.info("ingest başlatıldı | db=%s | hisseler=%s", args.db, args.symbols)
    reports = run_ingest(
        symbols=args.symbols,
        start=args.start,
        end=args.end,
        db_path=args.db,
        pause=0.5,
    )
    print_report(reports, args.db)
    if not any(r.stored > 0 for r in reports):
        raise RuntimeError(
            "Hiçbir hisse için veri kaydedilemedi (ağ bağlantısı veya veri kaynağı hatası)."
        )
    LOGGER.info("ingest tamamlandı | db=%s", args.db)
    return 0


def cmd_analyze(args: argparse.Namespace, today: date | None = None) -> int:
    """Tüm geçmişi yükler ve her hisse için son gün (T kapanışı) sinyalini üretir."""
    cfg = load_config(args.config)
    db_path = Path(args.db)
    if not db_path.is_file():
        raise FileNotFoundError(
            f"Veritabanı dosyası bulunamadı: {db_path}. Önce 'ingest' komutunu çalıştırın."
        )

    if args.as_of:
        ref_date = date.fromisoformat(args.as_of)
    elif today is not None:
        ref_date = today
    else:
        ref_date = date.today()

    symbols = [s.upper() for s in args.symbols] if args.symbols else list(cfg.universe.symbols)
    LOGGER.info("analyze başlatıldı | db=%s | config=%s | ref_date=%s", db_path, args.config, ref_date)

    rows: list[dict[str, str]] = []
    for sym in symbols:
        candles = load_candles(db_path, sym, source=cfg.universe.source)
        rows.append(analyze_symbol_latest(candles, sym, cfg, ref_date))

    print("=" * 84)
    print(f"GÜNLÜK SİNYAL ANALİZİ (T Kapanışı) | Referans Tarih: {ref_date.isoformat()}")
    print("=" * 84)
    print(f"{'SEMBOL':<8}{'SİNYAL TARİHİ':<15}{'EYLEM':<8}{'SKOR':>8}  GEREKÇE")
    print("-" * 84)
    for r in rows:
        print(f"{r['symbol']:<8}{r['signal_date']:<15}{r['action']:<8}{r['score']:>8}  {r['reason']}")
    print("-" * 84)
    print("Not   : Sinyal T kapanışında hesaplanır; işlem T+1 açılışındadır.")
    print("UYARI : Emir göndermez, yatırım tavsiyesi değildir.")
    print("=" * 84)
    LOGGER.info("analyze tamamlandı | hisse_sayisi=%d", len(rows))
    return 0


def cmd_backtest(args: argparse.Namespace) -> int:
    """Yalnızca 'dev' veya 'val' bölmesinde geçmiş benzetim (backtest) çalıştırır."""
    split_name = str(args.split).strip().lower()
    if split_name not in ALLOWED_BACKTEST_SPLITS:
        raise ValueError(
            f"Kural 3: '{split_name}' bölmesi kilitlidir; backtest yalnızca 'dev' veya 'val' bölmesinde çalıştırılabilir."
        )

    cfg = load_config(args.config)
    db_path = Path(args.db)
    if not db_path.is_file():
        raise FileNotFoundError(
            f"Veritabanı dosyası bulunamadı: {db_path}. Önce 'ingest' komutunu çalıştırın."
        )

    LOGGER.info("backtest başlatıldı | split=%s | db=%s | config=%s", split_name, db_path, args.config)

    feat_parts: list[pd.DataFrame] = []
    sig_parts: list[pd.DataFrame] = []
    for sym in cfg.universe.symbols:
        candles = load_candles(db_path, sym, source=cfg.universe.source)
        if candles.empty:
            raise RuntimeError(f"{sym} için veritabanında fiyat verisi bulunamadı.")
        feats = compute_features(candles, cfg.indicators)
        sigs = technical_signals(feats, cfg.signals)
        if "symbol" not in feats.columns:
            feats = feats.copy()
            feats["symbol"] = sym
        if "symbol" not in sigs.columns:
            sigs = sigs.copy()
            sigs["symbol"] = sym
        feat_parts.append(feats)
        sig_parts.append(sigs)

    features_panel = pd.concat(feat_parts, ignore_index=True)
    signals_panel = pd.concat(sig_parts, ignore_index=True)

    results_root = Path(args.results_root)
    results_root.mkdir(parents=True, exist_ok=True)

    artifacts = run_backtest_experiment(
        features=features_panel,
        signals=signals_panel,
        config=cfg,
        split_name=split_name,
        final=False,
        results_root=results_root,
        tag=args.tag,
    )
    summary = _summarize_artifacts(artifacts)

    print("=" * 78)
    print(f"BACKTEST ÖZETİ | Bölme: {split_name} | Config: {args.config}")
    print("=" * 78)
    for k, v in summary.items():
        if isinstance(v, (dict, list, pd.DataFrame, pd.Series)):
            continue
        if isinstance(v, float):
            print(f"  {k:<28}: {v:.4f}")
        else:
            print(f"  {k:<28}: {v}")
    print("-" * 78)
    print("Not   : Sinyaller T kapanışında üretilir, icra T+1 açılışındadır.")
    print("UYARI : Geçmiş benzetim sonucudur; yatırım tavsiyesi değildir.")
    print("=" * 78)
    LOGGER.info("backtest tamamlandı | split=%s | run_id=%s", split_name, summary.get("run_id"))
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    """Kilitli Faz 5 final sonuç dosyasını okur; hiçbir hesap yapmaz."""
    report_path = Path(args.path)
    if not report_path.is_file():
        raise FileNotFoundError(f"Rapor dosyası bulunamadı: {report_path}")

    try:
        data = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Rapor dosyası okunamadı veya bozuk JSON ({report_path}): {exc}") from exc

    if not isinstance(data, dict) or "arms" not in data:
        raise ValueError(f"Rapor dosyası beklenen 'arms' yapısını içermiyor: {report_path}")

    arms = data["arms"]
    acc = data.get("acceptance_on_test") or {}
    bs = acc.get("paired_bootstrap") or {}

    print("=" * 78)
    print("FAZ 5 DÖRT KOLLU FİNAL KARŞILAŞTIRMA RAPORU (Sadece Okuma)")
    print(f"Aşama: {data.get('stage')} | Commit: {data.get('git_commit')} | Config Hash: {data.get('config_hash')}")
    print(f"Val Etiketi: {data.get('val_label')} | Test Kabul Etiketi: {acc.get('label')}")
    print("=" * 78)
    print(f"{'KOL':<16}{'NET GETİRİ':>14}{'NET CAGR':>12}{'MAX DD':>11}{'PF':>9}{'İŞLEM':>8}{'MALİYET (TL)':>14}")
    print("-" * 78)

    bh = arms["buy_hold"]
    print(
        f"{'buy_hold':<16}"
        f"{bh['net_return'] * 100:>13.2f}%"
        f"{bh['net_cagr'] * 100:>11.2f}%"
        f"{bh['max_drawdown'] * 100:>10.2f}%"
        f"{'n/a':>9}"
        f"{bh['n_trades']:>8d}"
        f"{'0.00':>14}"
    )

    for arm_name in ("tech", "combined", "news_only"):
        net = arms[arm_name]["official"]["net"]
        print(
            f"{arm_name:<16}"
            f"{net['total_return_pct']:>13.2f}%"
            f"{net['cagr_pct']:>11.2f}%"
            f"{net['max_drawdown_pct']:>10.2f}%"
            f"{net['profit_factor']:>9.2f}"
            f"{net['total_trades']:>8d}"
            f"{net['total_cost_tl']:>14.2f}"
        )

    print("-" * 78)
    if "delta_net_return" in acc and "ci" in bs:
        ci_lo, ci_hi = bs["ci"]
        print(
            f"Birleşik - Teknik Farkı : {acc['delta_net_return'] * 100:+.2f} puan | "
            f"%90 Bootstrap GA: [{ci_lo * 100:+.3f}%, {ci_hi * 100:+.3f}%] | "
            f"p(<=0): {bs.get('p_le_zero')}"
        )
    if data.get("note"):
        print(f"Not: {data['note']}")
    print("UYARI: Bu çıktı geçmiş test sonuçlarının özetidir; yatırım tavsiyesi değildir.")
    print("=" * 78)
    LOGGER.info("report görüntülendi | kaynak=%s", report_path)
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Alt komutları (ingest, analyze, backtest, report) tanımlayan ayrıştırıcıyı kurar."""
    parser = argparse.ArgumentParser(
        prog="python -m tradingbot.cli",
        description="BIST Katılım Algoritmik Sinyal Botu (Emir göndermez, yatırım tavsiyesi değildir)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_ingest = sub.add_parser("ingest", help="Günlük OHLCV fiyat verisini çek ve SQLite'a yaz")
    p_ingest.add_argument("--symbols", nargs="+", default=list(DEFAULT_SYMBOLS), help="Hisse kodları")
    p_ingest.add_argument("--start", default=DEFAULT_START, help="Başlangıç tarihi (YYYY-MM-DD)")
    p_ingest.add_argument("--end", default=date.today().isoformat(), help="Bitiş tarihi (hariç)")
    p_ingest.add_argument(
        "--db",
        default="data/tradingbot.db",
        help="SQLite veritabanı yolu (ayrı demo DB için örn: data/demo.db)",
    )
    p_ingest.set_defaults(func=cmd_ingest)

    p_analyze = sub.add_parser("analyze", help="Son kapanış (T) için AL/SAT/BEKLE sinyali üret")
    p_analyze.add_argument(
        "--config",
        default="configs/exp_v3_entry.yaml",
        help="Yapılandırma dosyası (varsayılan: configs/exp_v3_entry.yaml)",
    )
    p_analyze.add_argument("--db", default="data/tradingbot.db", help="SQLite veritabanı yolu")
    p_analyze.add_argument("--symbols", nargs="+", default=None, help="İsteğe bağlı hisse listesi")
    p_analyze.add_argument(
        "--as-of",
        default=None,
        help="Referans takvim tarihi YYYY-MM-DD (test için; varsayılan: bugün)",
    )
    p_analyze.set_defaults(func=cmd_analyze)

    p_backtest = sub.add_parser("backtest", help="Geçmiş benzetim çalıştır (yalnızca dev veya val)")
    p_backtest.add_argument(
        "--split",
        default="val",
        help="Bölme adı: 'dev' veya 'val' ('test' kilitlidir)",
    )
    p_backtest.add_argument(
        "--config",
        default="configs/exp_v3_entry.yaml",
        help="Yapılandırma dosyası (varsayılan: configs/exp_v3_entry.yaml)",
    )
    p_backtest.add_argument("--db", default="data/tradingbot.db", help="SQLite veritabanı yolu")
    p_backtest.add_argument(
        "--results-root",
        default="results/cli_backtest",
        help="Koşu çıktılarının yazılacağı kök klasör",
    )
    p_backtest.add_argument("--tag", default="cli", help="Koşu etiketi")
    p_backtest.set_defaults(func=cmd_backtest)

    p_report = sub.add_parser("report", help="Kilitli Faz 5 final sonuçlarını göster")
    p_report.add_argument(
        "--path",
        default="results/faz5/final_results.json",
        help="Final sonuç JSON dosyası (varsayılan: results/faz5/final_results.json)",
    )
    p_report.set_defaults(func=cmd_report)

    return parser


def main(argv: list[str] | None = None) -> int:
    run_id = _make_run_id()
    _configure_logging(run_id)
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:  # noqa: BLE001 - kullanıcıya traceback yerine anlaşılır mesaj göster
        LOGGER.error("Komut başarısız (%s): %s", type(exc).__name__, exc)
        print(f"HATA [run_id={run_id}]: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())