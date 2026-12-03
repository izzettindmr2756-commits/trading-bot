# src/tradingbot/backtest/cli.py
"""Komut satırı backtest çalıştırıcısı (Faz 3).

Çalıştırma örnekleri:
    python -m tradingbot.backtest.cli --config configs/baseline.yaml --split dev --tag baseline
    python -m tradingbot.backtest.cli --config configs/baseline.yaml --split val
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import pandas as pd

from tradingbot.backtest.runner import run_backtest_experiment
from tradingbot.config import ConfigError, load_config
from tradingbot.data.store import load_candles
from tradingbot.indicators import IndicatorParams, compute_features
from tradingbot.signals import technical_signals


def _fmt_ratio(val: float) -> str:
    if math.isinf(val):
        return "Infinity"
    if math.isnan(val):
        return "NaN"
    return f"{val:.2f}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="BIST Katılım algoritmik swing-trading backtest çalıştırıcısı (Faz 3)"
    )
    parser.add_argument(
        "--config",
        default="configs/baseline.yaml",
        help="YAML yapılandırma dosyası yolu (varsayılan: configs/baseline.yaml)",
    )
    parser.add_argument(
        "--db",
        default="data/tradingbot.db",
        help="SQLite veritabanı yolu (varsayılan: data/tradingbot.db)",
    )
    parser.add_argument(
        "--split",
        default="dev",
        choices=["dev", "val", "test"],
        help="Çalıştırılacak zaman bölmesi (varsayılan: dev)",
    )
    parser.add_argument(
        "--final",
        action="store_true",
        help="Dokunulmamış 'test' bölmesini açmak için zorunlu onay bayrağı",
    )
    parser.add_argument(
        "--results-dir",
        default="results",
        help="Deney çıktılarının yazılacağı ana dizin (varsayılan: results)",
    )
    parser.add_argument(
        "--tag",
        default=None,
        help="run_id sonuna eklenecek isteğe bağlı kısa etiket",
    )
    args = parser.parse_args(argv)

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"HATA (Yapılandırma): {exc}", file=sys.stderr)
        return 2

    if not cfg.universe.symbols:
        print("HATA: Yapılandırmada universe.symbols boş.", file=sys.stderr)
        return 2

    db_path = Path(args.db)
    if not db_path.is_file():
        print(
            f"HATA: Veritabanı dosyası bulunamadı: {db_path}. "
            "Önce 'python -m tradingbot.data.ingest' ile veri çekin.",
            file=sys.stderr,
        )
        return 2

    ind_params = IndicatorParams(
        ema_fast=cfg.indicators.ema_fast,
        ema_slow=cfg.indicators.ema_slow,
        rsi_period=cfg.indicators.rsi_period,
        atr_period=cfg.indicators.atr_period,
        vol_window=cfg.indicators.vol_window,
        settle_multiple=cfg.indicators.settle_multiple,
        max_daily_move=cfg.indicators.max_daily_move,
        max_factor_step=cfg.indicators.max_factor_step,
        max_gap_days=cfg.indicators.max_gap_days,
        phantom_volume_frac=cfg.indicators.phantom_volume_frac,
    )

    feature_frames: list[pd.DataFrame] = []
    signal_frames: list[pd.DataFrame] = []

    for sym in cfg.universe.symbols:
        candles = load_candles(db_path, sym, source=cfg.universe.source)
        if candles.empty:
            print(f"UYARI: {sym} için veritabanında mum bulunamadı, atlanıyor.")
            continue
        feats = compute_features(candles, ind_params)
        sigs = technical_signals(feats, cfg.signals)
        feature_frames.append(feats)
        signal_frames.append(sigs)

    if not feature_frames:
        print("HATA: Evrendeki hiçbir hisse için veri yüklenemedi.", file=sys.stderr)
        return 2

    all_features = pd.concat(feature_frames, ignore_index=True)
    all_signals = pd.concat(signal_frames, ignore_index=True)

    try:
        artifacts = run_backtest_experiment(
            all_features,
            all_signals,
            cfg,
            split_name=args.split,
            final=args.final,
            results_root=args.results_dir,
            tag=args.tag,
        )
    except PermissionError as exc:
        print(f"KİLİT ENGELİ: {exc}", file=sys.stderr)
        return 3

    net = artifacts.net_summary
    gross = artifacts.gross_summary

    print("\n" + "=" * 66)
    print(f"BACKTEST RAPORU | run_id: {artifacts.run_id}")
    print(f"Bölme           : {artifacts.split_name} | Config Hash: {artifacts.config_hash}")
    print(f"Çıktı Klasörü   : {artifacts.output_dir}")
    print("=" * 66)
    print(f"{'METRİK':<32}{'NET (Maliyetli)':>17}{'GROSS (0 bps)':>17}")
    print("-" * 66)
    print(f"{'Toplam Getiri (%)':<32}{net.total_return_pct:>16.2f}%{gross.total_return_pct:>16.2f}%")
    print(f"{'Yıllık Getiri CAGR (%)':<32}{net.cagr_pct:>16.2f}%{gross.cagr_pct:>16.2f}%")
    print(f"{'Maksimum Düşüş MaxDD (%)':<32}{net.max_drawdown_pct:>16.2f}%{gross.max_drawdown_pct:>16.2f}%")
    print(f"{'Sharpe Oranı':<32}{_fmt_ratio(net.sharpe_ratio):>17}{_fmt_ratio(gross.sharpe_ratio):>17}")
    print(f"{'Sortino Oranı':<32}{_fmt_ratio(net.sortino_ratio):>17}{_fmt_ratio(gross.sortino_ratio):>17}")
    print(f"{'Calmar Oranı':<32}{_fmt_ratio(net.calmar_ratio):>17}{_fmt_ratio(gross.calmar_ratio):>17}")
    print(f"{'Toplam Kapalı İşlem':<32}{net.total_trades:>17d}{gross.total_trades:>17d}")
    print(f"{'Kazanma Oranı (%)':<32}{net.win_rate_pct:>16.2f}%{gross.win_rate_pct:>16.2f}%")
    print(f"{'Kâr Faktörü (Profit Factor)':<32}{_fmt_ratio(net.profit_factor):>17}{_fmt_ratio(gross.profit_factor):>17}")
    print(f"{'Ort. Elde Tutma (Gün)':<32}{net.avg_holding_days:>17.2f}{gross.avg_holding_days:>17.2f}")
    print(f"{'Toplam İşlem Maliyeti (TL)':<32}{net.total_cost_tl:>17.2f}{gross.total_cost_tl:>17.2f}")
    print("-" * 66)
    print(f"Benchmark (Eşit Ağırlık B&H)   : {artifacts.benchmark_total_return_pct:.2f}%")
    print(f"Benchmark Üzeri Getiri (Alpha) : {artifacts.excess_return_vs_benchmark_pct:.2f}%")
    print(f"Çıkış Nedenleri (Net)          : {net.exit_reason_counts}")
    print("=" * 66 + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())