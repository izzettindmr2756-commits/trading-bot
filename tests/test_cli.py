# tests/test_cli.py
"""Ana CLI (tradingbot.cli) için ağsız (offline) birim ve entegrasyon testleri."""

from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from tradingbot.cli import main
from tradingbot.data.ingest import DEFAULT_SYMBOLS
from tradingbot.data.store import init_db, upsert_candles


def _seed_temp_db(
    db_path: Path,
    start: str = "2023-06-01",
    end: str = "2025-06-30",
    symbols: tuple[str, ...] = DEFAULT_SYMBOLS,
) -> Path:
    """Geçici SQLite veritabanına geçerli, deterministik OHLCV mumları yazar."""
    dates = pd.bdate_range(start=start, end=end)
    for s_idx, sym in enumerate(symbols):
        rows = []
        base = 50.0 + s_idx * 15.0
        for i, dt in enumerate(dates):
            trend = 0.04 * i
            wave = 3.0 * math.sin(i / 9.0 + s_idx)
            close = round(base + trend + wave, 2)
            open_p = round(close - 0.25 * math.cos(i / 5.0), 2)
            high = round(max(open_p, close) + 0.45, 2)
            low = round(min(open_p, close) - 0.45, 2)
            volume = 1_000_000 + (i % 17) * 50_000
            rows.append(
                {
                    "symbol": sym,
                    "trade_date": dt.date().isoformat(),
                    "open": open_p,
                    "high": high,
                    "low": low,
                    "close": close,
                    "adj_close": close,
                    "volume": volume,
                }
            )
        upsert_candles(db_path, pd.DataFrame(rows), source="yfinance")
    return db_path


def test_report_reads_locked_final_results(capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["report"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "FAZ 5 DÖRT KOLLU FİNAL KARŞILAŞTIRMA RAPORU" in out
    assert "buy_hold" in out
    assert "combined" in out
    assert "yatırım tavsiyesi değildir" in out


def test_report_missing_or_corrupt_file_returns_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "yok.json"
    assert main(["report", "--path", str(missing)]) == 1
    assert "HATA [run_id=" in capsys.readouterr().err

    broken = tmp_path / "bozuk.json"
    broken.write_text("{gecersiz_json", encoding="utf-8")
    assert main(["report", "--path", str(broken)]) == 1
    assert "HATA [run_id=" in capsys.readouterr().err


def test_analyze_missing_db_returns_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = main(["analyze", "--db", str(tmp_path / "olmayan.db")])
    err = capsys.readouterr().err
    assert rc == 1
    assert "Veritabanı dosyası bulunamadı" in err


def test_analyze_empty_db_returns_bekle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "bos.db"
    init_db(db_path)

    rc = main(["analyze", "--db", str(db_path), "--as-of", "2026-12-10"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "BEKLE" in out
    assert "veri_yok" in out


def test_analyze_stale_data_returns_bekle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = _seed_temp_db(tmp_path / "stale.db", start="2025-10-01", end="2026-11-27")

    rc = main(["analyze", "--db", str(db_path), "--as-of", "2026-12-10"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "BEKLE" in out
    assert "eski_veri" in out


def test_analyze_fresh_data_produces_signal_and_disclaimer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = _seed_temp_db(tmp_path / "fresh.db", start="2025-10-01", end="2026-12-04")

    rc = main(["analyze", "--db", str(db_path), "--as-of", "2026-12-07"])
    out = capsys.readouterr().out
    assert rc == 0
    for sym in DEFAULT_SYMBOLS:
        assert sym in out
    assert "eski_veri" not in out
    assert "veri_yok" not in out
    assert "T+1 açılışındadır" in out
    assert "yatırım tavsiyesi değildir" in out


def test_backtest_blocks_test_split_with_exit_code_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "dummy.db"
    rc = main(["backtest", "--split", "test", "--db", str(db_path)])
    err = capsys.readouterr().err
    assert rc == 1
    assert "Kural 3" in err
    assert "'test' bölmesi kilitlidir" in err


def test_backtest_val_runs_offline_on_temp_db(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = _seed_temp_db(tmp_path / "bt.db", start="2023-06-01", end="2025-06-30")
    out_root = tmp_path / "bt_results"

    rc = main(
        [
            "backtest",
            "--split",
            "val",
            "--db",
            str(db_path),
            "--results-root",
            str(out_root),
            "--tag",
            "pytest_val",
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert "BACKTEST ÖZETİ | Bölme: val" in out
    assert "yatırım tavsiyesi değildir" in out
    assert any(p.is_dir() for p in out_root.iterdir())


def test_ingest_success_and_failure_without_network(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import tradingbot.cli as cli_mod

    db_path = str(tmp_path / "ingest.db")

    monkeypatch.setattr(
        cli_mod,
        "run_ingest",
        lambda **kwargs: [SimpleNamespace(symbol="ASELS", stored=12)],
    )
    monkeypatch.setattr(cli_mod, "print_report", lambda reports, db: None)
    assert main(["ingest", "--symbols", "ASELS", "--db", db_path]) == 0

    monkeypatch.setattr(
        cli_mod,
        "run_ingest",
        lambda **kwargs: [SimpleNamespace(symbol="ASELS", stored=0)],
    )
    assert main(["ingest", "--symbols", "ASELS", "--db", db_path]) == 1
    assert "Hiçbir hisse için veri kaydedilemedi" in capsys.readouterr().err