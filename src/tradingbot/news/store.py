"""Faz 4 bağımsız haber, duygu skoru ve çekim denetim logu SQLite depo katmanı.

Kurallar:
- Mevcut Faz 1-3 tablolarına ve data/store.py şemasına dokunmaz; yalnızca connect() paylaşır.
- Tüm zaman damgaları UTC ISO-8601 ('YYYY-MM-DDTHH:MM:SSZ') biçiminde saklanır.
- HTTP 429 / ağ hataları fetch_log tablosuna status='FAILED' olarak yazılır;
  kapsama hesabında 'boş' değil 'ölçülemedi' olarak ayrılır.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import argparse
import hashlib
import json
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

try:
    from tradingbot.data.store import connect as _base_connect
except ImportError:
    _base_connect = None


NEWS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS news_article (
    article_id          TEXT PRIMARY KEY,
    source              TEXT NOT NULL,
    external_id         TEXT,
    published_raw       TEXT NOT NULL,
    available_at_utc    TEXT NOT NULL,
    has_explicit_time   INTEGER NOT NULL CHECK (has_explicit_time IN (0, 1)),
    signal_date         TEXT,
    disclosure_class    TEXT,
    subject             TEXT,
    title               TEXT,
    summary             TEXT,
    url                 TEXT,
    raw_json            TEXT NOT NULL,
    fetched_at_utc      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_news_article_signal_date
    ON news_article (signal_date);

CREATE INDEX IF NOT EXISTS idx_news_article_available_utc
    ON news_article (available_at_utc);

CREATE TABLE IF NOT EXISTS news_symbol (
    article_id          TEXT NOT NULL,
    symbol              TEXT NOT NULL,
    PRIMARY KEY (article_id, symbol),
    FOREIGN KEY (article_id) REFERENCES news_article (article_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_news_symbol_symbol
    ON news_symbol (symbol);

CREATE TABLE IF NOT EXISTS fetch_log (
    log_id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id              TEXT NOT NULL,
    split_name          TEXT NOT NULL,
    source              TEXT NOT NULL,
    symbol_scope        TEXT NOT NULL,
    window_start        TEXT NOT NULL,
    window_end          TEXT NOT NULL,
    status              TEXT NOT NULL CHECK (status IN ('OK', 'FAILED')),
    raw_count           INTEGER NOT NULL DEFAULT 0,
    matched_count       INTEGER NOT NULL DEFAULT 0,
    inserted_count      INTEGER NOT NULL DEFAULT 0,
    error               TEXT,
    logged_at_utc       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_fetch_log_split_window
    ON fetch_log (split_name, source, window_start, window_end);

CREATE TABLE IF NOT EXISTS sentiment_result (
    article_id          TEXT NOT NULL,
    model_name          TEXT NOT NULL,
    model_revision      TEXT NOT NULL,
    label               TEXT NOT NULL,
    score_neg           REAL NOT NULL,
    score_pos           REAL NOT NULL,
    confidence          REAL NOT NULL,
    catalyst_type       TEXT NOT NULL,
    scored_at_utc       TEXT NOT NULL,
    PRIMARY KEY (article_id, model_name, model_revision),
    FOREIGN KEY (article_id) REFERENCES news_article (article_id) ON DELETE CASCADE
);
"""


class _ManagedConnection:
    """@contextmanager tabanlı connect() nesnesini .close() çağrısına kadar canlı tutar."""

    def __init__(self, cm: Any) -> None:
        self._cm = cm
        self._conn: sqlite3.Connection = cm.__enter__()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in ("_cm", "_conn"):
            super().__setattr__(name, value)
        else:
            setattr(self._conn, name, value)

    def __enter__(self) -> _ManagedConnection:
        self._conn.__enter__()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> Any:
        return self._conn.__exit__(exc_type, exc_val, exc_tb)

    def close(self) -> None:
        if self._cm is not None:
            self._cm.__exit__(None, None, None)
            self._cm = None


@dataclass(frozen=True)
class NewsArticleRecord:
    """Veritabanına yazılacak normalize edilmiş tekil haber/bildirim kaydı."""

    article_id: str
    source: str
    external_id: str | None
    published_raw: str
    available_at_utc: str
    has_explicit_time: bool
    signal_date: str | None
    disclosure_class: str | None
    subject: str | None
    title: str | None
    summary: str | None
    url: str | None
    raw_json: str
    symbols: tuple[str, ...]


def utc_now_iso() -> str:
    """Mevcut UTC zamanını ISO-8601 saniye hassasiyetinde döndürür."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_article_id(
    source: str,
    external_id: str | int | None,
    published_raw: str,
    title: str | None,
    summary: str | None,
) -> str:
    """Kaynak içi deterministik ve tekil makale kimliği üretir."""
    if external_id is not None and str(external_id).strip():
        return f"{source}:{str(external_id).strip()}"
    payload = f"{source}|{published_raw.strip()}|{(title or '').strip()}|{(summary or '').strip()}"
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
    return f"{source}:sha256:{digest}"


def connect_news_db(db_path: str | Path) -> Any:
    """Faz 1-3 connect() fonksiyonunu kullanarak SQLite bağlantısı açar."""
    raw_str = str(db_path)
    if raw_str != ":memory:":
        path_obj = Path(db_path)
        path_obj.parent.mkdir(parents=True, exist_ok=True)
        if _base_connect is not None:
            try:
                raw_conn = _base_connect(path_obj)
            except TypeError:
                raw_conn = _base_connect(raw_str)
            if hasattr(raw_conn, "__enter__") and not isinstance(raw_conn, sqlite3.Connection):
                conn: Any = _ManagedConnection(raw_conn)
            else:
                conn = raw_conn
        else:
            conn = sqlite3.connect(raw_str)
    else:
        conn = sqlite3.connect(":memory:")

    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_news_schema(conn: Any) -> None:
    """Faz 4 haber tablolarını (mevcut tablolara dokunmadan) oluşturur."""
    with conn:
        conn.executescript(NEWS_SCHEMA_SQL)


def upsert_articles(
    conn: Any,
    records: Iterable[NewsArticleRecord],
    fetched_at_utc: str | None = None,
) -> tuple[int, int]:
    """Haberleri ve hisse eşlemelerini tekil olarak kaydeder."""
    ts = fetched_at_utc or utc_now_iso()
    inserted = 0
    existing = 0

    with conn:
        for rec in records:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO news_article (
                    article_id, source, external_id, published_raw,
                    available_at_utc, has_explicit_time, signal_date,
                    disclosure_class, subject, title, summary, url,
                    raw_json, fetched_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec.article_id,
                    rec.source,
                    rec.external_id,
                    rec.published_raw,
                    rec.available_at_utc,
                    1 if rec.has_explicit_time else 0,
                    rec.signal_date,
                    rec.disclosure_class,
                    rec.subject,
                    rec.title,
                    rec.summary,
                    rec.url,
                    rec.raw_json,
                    ts,
                ),
            )
            if cur.rowcount == 1:
                inserted += 1
            else:
                existing += 1
                if rec.signal_date is not None:
                    conn.execute(
                        """
                        UPDATE news_article
                           SET signal_date = ?
                         WHERE article_id = ? AND signal_date IS NULL
                        """,
                        (rec.signal_date, rec.article_id),
                    )

            for sym in sorted({s.strip().upper() for s in rec.symbols if s.strip()}):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO news_symbol (article_id, symbol)
                    VALUES (?, ?)
                    """,
                    (rec.article_id, sym),
                )

    return inserted, existing


def log_fetch_window(
    conn: Any,
    *,
    run_id: str,
    split_name: str,
    source: str,
    symbol_scope: str,
    window_start: str,
    window_end: str,
    status: str,
    raw_count: int = 0,
    matched_count: int = 0,
    inserted_count: int = 0,
    error: str | None = None,
    logged_at_utc: str | None = None,
) -> None:
    """Her API penceresinin OK veya FAILED (ölçülemedi) sonucunu kaydeder."""
    if status not in ("OK", "FAILED"):
        raise ValueError(f"Geçersiz fetch_log status değeri: {status!r}")
    ts = logged_at_utc or utc_now_iso()
    with conn:
        conn.execute(
            """
            INSERT INTO fetch_log (
                run_id, split_name, source, symbol_scope,
                window_start, window_end, status,
                raw_count, matched_count, inserted_count,
                error, logged_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                split_name,
                source,
                symbol_scope,
                window_start,
                window_end,
                status,
                int(raw_count),
                int(matched_count),
                int(inserted_count),
                error,
                ts,
            ),
        )


def fetch_articles_for_period(
    conn: Any,
    *,
    source: str,
    start_signal_date: str,
    end_signal_date: str,
    symbols: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Belirli sinyal tarihi aralığındaki haberleri hisse bazında döndürür."""
    params: list[Any] = [source, start_signal_date, end_signal_date]
    sym_clause = ""
    if symbols:
        clean_syms = [s.strip().upper() for s in symbols if s.strip()]
        placeholders = ",".join("?" for _ in clean_syms)
        sym_clause = f" AND ns.symbol IN ({placeholders})"
        params.extend(clean_syms)

    sql = f"""
        SELECT
            na.article_id,
            ns.symbol,
            na.source,
            na.external_id,
            na.published_raw,
            na.available_at_utc,
            na.has_explicit_time,
            na.signal_date,
            na.disclosure_class,
            na.subject,
            na.title,
            na.summary
        FROM news_article na
        JOIN news_symbol ns ON ns.article_id = na.article_id
        WHERE na.source = ?
          AND na.signal_date >= ?
          AND na.signal_date <= ?
          {sym_clause}
        ORDER BY na.signal_date ASC, na.available_at_utc ASC, ns.symbol ASC
    """
    rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def _self_verify() -> None:
    """Bellek içi SQLite üzerinde şema, tekilleştirme ve fetch_log doğrulaması."""
    conn = connect_news_db(":memory:")
    try:
        init_news_schema(conn)
        rec_oda = NewsArticleRecord(
            article_id=make_article_id("kap_api", 1233286, "05.01.2024 18:16:49", "TÜPRAŞ", "Duruş"),
            source="kap_api",
            external_id="1233286",
            published_raw="05.01.2024 18:16:49",
            available_at_utc="2024-01-05T15:16:49Z",
            has_explicit_time=True,
            signal_date="2024-01-08",
            disclosure_class="ODA",
            subject="Faaliyetlerin Kısmen veya Tamamen Durdurulması ya da İmkansız Hale Gelmesi",
            title="TÜPRAŞ-TÜRKİYE PETROL RAFİNERİLERİ A.Ş.",
            summary="İzmit Rafinerisi Fuel Oil Dönüşüm Tesisi Duruşu",
            url="https://www.kap.org.tr/tr/Bildirim/1233286",
            raw_json=json.dumps({"disclosureIndex": 1233286}),
            symbols=("TUPRS",),
        )
        ins1, ex1 = upsert_articles(conn, [rec_oda])
        ins2, ex2 = upsert_articles(conn, [rec_oda])
        assert (ins1, ex1) == (1, 0) and (ins2, ex2) == (0, 1)

        log_fetch_window(
            conn,
            run_id="verify_run",
            split_name="val",
            source="kap_api",
            symbol_scope="5_OIDS",
            window_start="2024-01-01",
            window_end="2024-01-31",
            status="OK",
            raw_count=38,
            matched_count=38,
            inserted_count=ins1,
        )
        rows = fetch_articles_for_period(
            conn,
            source="kap_api",
            start_signal_date="2020-01-01",
            end_signal_date="2024-12-31",
        )
        assert len(rows) == 1
        print("DOĞRULAMA BAŞARILI: news_article, news_symbol, fetch_log ve sentiment_result şeması doğrulandı.")
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Faz 4 haber depo katmanı doğrulaması")
    parser.add_argument("--verify", action="store_true", help="Bellek içi SQLite doğrulaması çalıştır")
    args = parser.parse_args()
    if args.verify:
        _self_verify()