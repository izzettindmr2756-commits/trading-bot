"""Faz 4 offline Türkçe BERT duygu skorlama ve KAP yapısal katalizör modülü.

Kurallar:
- Yalnızca yerel dosya sisteminden çalışır (local_files_only=True, trust_remote_code=False).
- Mevcut Faz 1-3 dosyalarına dokunmaz; sonuçları sentiment_result tablosuna yazar.
- Model kalibrasyonu için tabakalı manuel doğrulama örneklemi (--export-audit)
  ve F1 / Cohen's kappa değerlendirmesi (--eval-audit) içerir.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import argparse
import csv
import math
import random
import re
from typing import Any

import yaml

from tradingbot.config import load_config
from tradingbot.news.store import connect_news_db, init_news_schema, utc_now_iso

DEFAULT_MODEL_NAME = "savasy/bert-base-turkish-sentiment-cased"
_SKIP_DIRS = {".venv", "venv", "env", ".git", "__pycache__", "node_modules", ".pytest_cache", "results", "src"}


def _tr_lower(text: str) -> str:
    return text.replace("I", "ı").replace("İ", "i").lower()


def classify_catalyst(
    disclosure_class: str | None,
    subject: str | None,
    title: str | None,
    summary: str | None,
) -> str:
    """KAP resmî bildirim sınıfı ve konusundan deterministik katalizör kategorisi üretir."""
    d_cls = (disclosure_class or "").strip().upper()
    blob = _tr_lower(f"{subject or ''} {title or ''} {summary or ''}")

    if d_cls == "FR" or any(
        k in blob for k in ("finansal rapor", "faaliyet raporu", "konsolide bilanço", "finansal tablolar")
    ):
        return "FINANCIAL_REPORT"

    if any(
        k in blob
        for k in (
            "kar payı",
            "kâr payı",
            "temettü",
            "sermaye artırımı",
            "bedelsiz",
            "pay geri alım",
            "geri alım programı",
        )
    ):
        return "DIVIDEND_CAPITAL"

    if any(
        k in blob
        for k in (
            "yeni iş ilişkisi",
            "ihale",
            "sözleşme imzalanması",
            "sipariş",
            "yatırım teşvik",
            "tesis yatırımı",
        )
    ):
        return "CONTRACT_ORDER"

    if any(
        k in blob
        for k in (
            "faaliyetlerin kısmen veya tamamen durdurulması",
            "üretim duruşu",
            "bakım duruşu",
            "grev",
            "idari para cezası",
            "dava",
            "soruşturma",
            "iş kazası",
            "yangın",
        )
    ):
        return "OPERATIONAL_HALT"

    if any(
        k in blob
        for k in (
            "kredi derecelendirme",
            "derecelendirme notu",
            "borçlanma aracı",
            "tahvil",
            "finansman bonosu",
            "kira sertifikası",
        )
    ):
        return "CREDIT_RATING_DEBT"

    if any(
        k in blob
        for k in (
            "pay alım satım",
            "ortaklık yapısı",
            "genel kurul",
            "yönetim kurulu",
            "üst düzey yönetici",
            "bağımsız denetim kuruluşu",
        )
    ):
        return "GOVERNANCE_OWNERSHIP"

    if d_cls == "DKB":
        return "EXCHANGE_BULLETIN"
    if d_cls == "ODA":
        return "MATERIAL_EVENT_OTHER"
    return "GENERAL_OTHER"


def build_model_text(
    disclosure_class: str | None,
    subject: str | None,
    title: str | None,
    summary: str | None,
) -> str:
    """Bildirim alanlarını tekrarsız ve BERT bağlamına uygun tek metinde birleştirir."""
    parts: list[str] = []
    seen_norm: set[str] = set()

    for raw in (subject, summary, title):
        if not raw:
            continue
        cleaned = re.sub(r"\s+", " ", str(raw)).strip()
        if not cleaned or cleaned.lower() == "none":
            continue
        key = _tr_lower(cleaned)
        if key in seen_norm:
            continue
        seen_norm.add(key)
        parts.append(cleaned)

    body = " | ".join(parts) if parts else "KAP Bildirimi"
    d_cls = (disclosure_class or "").strip().upper()
    return f"[{d_cls}] {body}" if d_cls else body


def _resolve_db_path(app_cfg: Any, baseline_path: Path) -> Path:
    for container_attr in ("paths", "database", "storage", "data"):
        sub = getattr(app_cfg, container_attr, None)
        if sub is not None:
            for field in ("db_path", "sqlite_path", "path", "database_path"):
                val = getattr(sub, field, None)
                if val:
                    p = Path(str(val))
                    return p if p.is_absolute() else (REPO_ROOT / p)
    for field in ("db_path", "sqlite_path"):
        val = getattr(app_cfg, field, None)
        if val:
            p = Path(str(val))
            return p if p.is_absolute() else (REPO_ROOT / p)

    with baseline_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    def _find_db(obj: Any) -> str | None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in ("db_path", "sqlite_path", "database_path") and isinstance(v, str):
                    return v
                res = _find_db(v)
                if res:
                    return res
        return None

    found = _find_db(raw)
    if found:
        p = Path(found)
        return p if p.is_absolute() else (REPO_ROOT / p)
    return REPO_ROOT / "data" / "tradingbot.db"


def _is_saved_hf_dir(folder: Path) -> bool:
    if not folder.is_dir():
        return False
    has_cfg = (folder / "config.json").is_file()
    has_weights = (folder / "model.safetensors").is_file() or (folder / "pytorch_model.bin").is_file()
    has_tok = (folder / "vocab.txt").is_file() or (folder / "tokenizer.json").is_file()
    return has_cfg and has_weights and has_tok


def _discover_local_model(
    model_name: str,
    explicit_local_dir: str | None = None,
) -> tuple[str, str | None, str]:
    """Proje klasörü içindeki yerel BERT dizinini veya yerel HF önbelleğini otomatik bulur."""
    if explicit_local_dir:
        cand = Path(explicit_local_dir)
        resolved = cand if cand.is_absolute() else (REPO_ROOT / cand)
        if _is_saved_hf_dir(resolved):
            return str(resolved), None, f"yerel dizin ({resolved})"
        if resolved.is_dir() and (resolved / "models--savasy--bert-base-turkish-sentiment-cased").is_dir():
            return model_name, str(resolved), f"yerel HF cache ({resolved})"

    direct_path = Path(model_name)
    if direct_path.exists():
        return str(direct_path.resolve()), None, f"yerel dizin ({direct_path.resolve()})"
    repo_direct = REPO_ROOT / model_name
    if repo_direct.exists():
        return str(repo_direct.resolve()), None, f"yerel dizin ({repo_direct.resolve()})"

    scored_dirs: list[tuple[int, Path]] = []
    for root, dirs, _files in os.walk(REPO_ROOT):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        root_path = Path(root)

        if "models--savasy--bert-base-turkish-sentiment-cased" in dirs:
            return model_name, str(root_path), f"yerel HF cache ({root_path})"

        if _is_saved_hf_dir(root_path):
            path_low = str(root_path).lower()
            score = 0
            for kw, pts in (
                ("savasy", 10),
                ("bert-base-turkish-sentiment", 10),
                ("sentiment", 5),
                ("turkish", 4),
                ("bert", 2),
            ):
                if kw in path_low:
                    score += pts
            scored_dirs.append((score, root_path))

    if scored_dirs:
        scored_dirs.sort(key=lambda x: (-x[0], len(str(x[1]))))
        best = scored_dirs[0][1]
        return str(best), None, f"yerel dizin ({best})"

    return model_name, None, "varsayılan HF önbelleği"


def load_offline_sentiment_pipeline(
    model_name: str,
    explicit_local_dir: str | None = None,
) -> tuple[Any, Any, str, int, int, str]:
    """Yerel dosya sisteminden tokenizer ve sınıflandırma modelini yükler."""
    try:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
    except ImportError as exc:
        raise RuntimeError(
            "torch veya transformers kurulu değil. Kurulum: pip install torch transformers"
        ) from exc

    torch.set_num_threads(min(4, os.cpu_count() or 4))
    target, cache_dir, source_desc = _discover_local_model(model_name, explicit_local_dir)

    load_kwargs: dict[str, Any] = {
        "local_files_only": True,
        "trust_remote_code": False,
    }
    if cache_dir is not None:
        load_kwargs["cache_dir"] = cache_dir

    try:
        tokenizer = AutoTokenizer.from_pretrained(target, **load_kwargs)
        model = AutoModelForSequenceClassification.from_pretrained(target, **load_kwargs)
    except OSError as exc:
        raise RuntimeError(
            f"Yerel model yüklenemedi (denenen kaynak: {source_desc}). "
            f"Model klasör yolunu '--model-dir <klasor_yolu>' ile verin."
        ) from exc

    model.eval()
    id2label = getattr(model.config, "id2label", {}) or {}
    neg_idx = 0
    pos_idx = 1
    for idx_raw, lbl_raw in id2label.items():
        idx = int(idx_raw)
        lbl = str(lbl_raw).lower()
        if "neg" in lbl or lbl == "label_0":
            neg_idx = idx
        elif "pos" in lbl or lbl == "label_1":
            pos_idx = idx

    revision = str(getattr(model.config, "_commit_hash", None) or "local")
    return tokenizer, model, revision, neg_idx, pos_idx, source_desc


def score_articles(
    db_path: Path,
    model_name: str,
    explicit_local_dir: str | None = None,
    batch_size: int = 32,
    max_length: int = 256,
) -> None:
    """Skorlanmamış haberleri offline CPU BERT ile skorlar ve sentiment_result tablosuna yazar."""
    import torch

    conn = connect_news_db(db_path)
    try:
        init_news_schema(conn)
        tokenizer, model, revision, neg_idx, pos_idx, source_desc = load_offline_sentiment_pipeline(
            model_name,
            explicit_local_dir=explicit_local_dir,
        )

        pending = conn.execute(
            """
            SELECT na.article_id, na.disclosure_class, na.subject, na.title, na.summary
              FROM news_article na
             WHERE NOT EXISTS (
                 SELECT 1
                   FROM sentiment_result sr
                  WHERE sr.article_id = na.article_id
                    AND sr.model_name = ?
                    AND sr.model_revision = ?
             )
             ORDER BY na.available_at_utc ASC
            """,
            (model_name, revision),
        ).fetchall()

        total = len(pending)
        print(f"Model      : {model_name} (rev={revision}, neg_idx={neg_idx}, pos_idx={pos_idx})")
        print(f"Kaynak     : {source_desc}")
        print(f"Bekleyen   : {total} bildirim (batch_size={batch_size}, max_length={max_length})")

        if total == 0:
            _print_sentiment_summary(conn, model_name, revision)
            return

        texts = [
            build_model_text(r["disclosure_class"], r["subject"], r["title"], r["summary"])
            for r in pending
        ]
        catalysts = [
            classify_catalyst(r["disclosure_class"], r["subject"], r["title"], r["summary"])
            for r in pending
        ]
        article_ids = [r["article_id"] for r in pending]

        scored_ts = utc_now_iso()
        inserted = 0

        with torch.inference_mode():
            for start in range(0, total, batch_size):
                end = min(start + batch_size, total)
                batch_texts = texts[start:end]
                enc = tokenizer(
                    batch_texts,
                    padding=True,
                    truncation=True,
                    max_length=max_length,
                    return_tensors="pt",
                )
                logits = model(**enc).logits
                probs = torch.softmax(logits, dim=-1).cpu().tolist()

                rows_to_insert: list[tuple[Any, ...]] = []
                for i, prob_vec in enumerate(probs):
                    p_neg = float(prob_vec[neg_idx])
                    p_pos = float(prob_vec[pos_idx])
                    if p_neg >= p_pos:
                        label = "negative"
                        conf = p_neg
                    else:
                        label = "positive"
                        conf = p_pos

                    rows_to_insert.append(
                        (
                            article_ids[start + i],
                            model_name,
                            revision,
                            label,
                            round(p_neg, 6),
                            round(p_pos, 6),
                            round(conf, 6),
                            catalysts[start + i],
                            scored_ts,
                        )
                    )

                with conn:
                    cur = conn.executemany(
                        """
                        INSERT OR IGNORE INTO sentiment_result (
                            article_id, model_name, model_revision,
                            label, score_neg, score_pos, confidence,
                            catalyst_type, scored_at_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        rows_to_insert,
                    )
                    inserted += cur.rowcount if cur.rowcount and cur.rowcount > 0 else len(rows_to_insert)

                if end % (batch_size * 10) == 0 or end == total:
                    print(f"  İlerleme : {end}/{total} (%{end / total * 100:.1f})")

        print(f"Tamamlandı : {inserted} yeni kayıt sentiment_result tablosuna yazıldı.")
        _print_sentiment_summary(conn, model_name, revision)
    finally:
        conn.close()


def _print_sentiment_summary(conn: Any, model_name: str, revision: str) -> None:
    print("\n--- DUYGU VE KATALİZÖR DAĞILIMI ---")
    lbl_rows = conn.execute(
        """
        SELECT label, COUNT(*) AS cnt, AVG(confidence) AS avg_conf
          FROM sentiment_result
         WHERE model_name = ? AND model_revision = ?
         GROUP BY label
         ORDER BY cnt DESC
        """,
        (model_name, revision),
    ).fetchall()
    for r in lbl_rows:
        print(f"  Etiket [{r['label']:<8}] : {r['cnt']:>4} kayıt | ort. güven = {r['avg_conf']:.3f}")

    cat_rows = conn.execute(
        """
        SELECT catalyst_type,
               COUNT(*) AS total,
               SUM(CASE WHEN label = 'negative' THEN 1 ELSE 0 END) AS neg_cnt,
               SUM(CASE WHEN label = 'positive' THEN 1 ELSE 0 END) AS pos_cnt
          FROM sentiment_result
         WHERE model_name = ? AND model_revision = ?
         GROUP BY catalyst_type
         ORDER BY total DESC
        """,
        (model_name, revision),
    ).fetchall()
    print("\n  Katalizör Sınıfı         | Toplam | Negatif | Pozitif")
    print("  " + "-" * 54)
    for r in cat_rows:
        print(f"  {r['catalyst_type']:<24} | {r['total']:>6} | {r['neg_cnt']:>7} | {r['pos_cnt']:>7}")


def export_audit_sample(
    db_path: Path,
    out_csv: Path,
    sample_size: int = 60,
    seed: int = 42,
) -> None:
    """Manuel F1 / Cohen's kappa kalibrasyonu için tabakalı örneklem CSV üretir."""
    conn = connect_news_db(db_path)
    try:
        rows = conn.execute(
            """
            SELECT na.article_id,
                   GROUP_CONCAT(ns.symbol, ',') AS symbols,
                   na.signal_date,
                   na.disclosure_class,
                   sr.catalyst_type,
                   sr.label AS model_label,
                   sr.score_neg,
                   sr.confidence,
                   na.subject,
                   na.title,
                   na.summary
              FROM news_article na
              JOIN sentiment_result sr ON sr.article_id = na.article_id
              LEFT JOIN news_symbol ns ON ns.article_id = na.article_id
             GROUP BY na.article_id
             ORDER BY na.article_id ASC
            """
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        raise RuntimeError("Önce skorlama çalıştırılmalıdır; sentiment_result boş.")

    rng = random.Random(seed)
    by_label: dict[str, list[dict[str, Any]]] = {"negative": [], "positive": []}
    for r in rows:
        d = dict(r)
        by_label.setdefault(d["model_label"], []).append(d)

    half = sample_size // 2
    neg_pool = by_label.get("negative", [])
    pos_pool = by_label.get("positive", [])
    sampled = rng.sample(neg_pool, min(half, len(neg_pool))) + rng.sample(
        pos_pool, min(sample_size - min(half, len(neg_pool)), len(pos_pool))
    )
    rng.shuffle(sampled)

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "article_id",
        "symbols",
        "signal_date",
        "disclosure_class",
        "catalyst_type",
        "model_label",
        "score_neg",
        "confidence",
        "subject",
        "title",
        "summary",
        "human_label",
    ]
    with out_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for item in sampled:
            item["human_label"] = ""
            writer.writerow(item)

    print(f"Doğrulama örneklemi kaydedildi: {out_csv} ({len(sampled)} satır)")
    print("Not: 'human_label' sütununa 'negative' veya 'positive' yazıp --eval-audit çalıştırın.")


def eval_audit_sample(audit_csv: Path) -> None:
    """Doldurulmuş manuel etiket CSV'sinden Negative-sınıf F1 ve Cohen's kappa hesaplar."""
    if not audit_csv.exists():
        raise FileNotFoundError(f"Audit dosyası bulunamadı: {audit_csv}")

    pairs: list[tuple[str, str]] = []
    with audit_csv.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            h_raw = (row.get("human_label") or "").strip().lower()
            m_raw = (row.get("model_label") or "").strip().lower()
            if not h_raw:
                continue
            h_norm = "negative" if h_raw.startswith("neg") else ("positive" if h_raw.startswith("pos") else "")
            if h_norm and m_raw in ("negative", "positive"):
                pairs.append((h_norm, m_raw))

    n = len(pairs)
    if n == 0:
        raise ValueError("human_label sütununda geçerli ('negative'/'positive') etiket bulunamadı.")

    tp = sum(1 for h, m in pairs if h == "negative" and m == "negative")
    fp = sum(1 for h, m in pairs if h == "positive" and m == "negative")
    fn = sum(1 for h, m in pairs if h == "negative" and m == "positive")
    tn = sum(1 for h, m in pairs if h == "positive" and m == "positive")

    acc = (tp + tn) / n
    prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1_neg = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0

    p_h_neg = (tp + fn) / n
    p_m_neg = (tp + fp) / n
    p_e = (p_h_neg * p_m_neg) + ((1.0 - p_h_neg) * (1.0 - p_m_neg))
    kappa = ((acc - p_e) / (1.0 - p_e)) if not math.isclose(p_e, 1.0) else 1.0

    print("\n=== MANUEL ETİKET DOĞRULAMA RAPORU ===")
    print(f"Etiketlenen örnek : {n}")
    print(f"Confusion Matrix  : TP(neg)={tp}, FP(neg)={fp}, FN(neg)={fn}, TN(pos)={tn}")
    print(f"Accuracy          : %{acc * 100:.1f}")
    print(f"Negative Precision: {prec:.3f} | Recall: {rec:.3f} | F1: {f1_neg:.3f}")
    print(f"Cohen's kappa     : {kappa:.3f}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Faz 4 offline Türkçe BERT duygu skorlayıcı")
    parser.add_argument("--baseline-config", default=str(REPO_ROOT / "configs" / "baseline.yaml"))
    parser.add_argument("--news-config", default=str(REPO_ROOT / "configs" / "news.yaml"))
    parser.add_argument("--model-dir", default=None, help="Yerel model klasörü (opsiyonel; otomatik taranır)")
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--max-length", type=int, default=256)
    parser.add_argument("--export-audit", action="store_true", help="60 satırlık manuel kontrol CSV'si üret")
    parser.add_argument("--eval-audit", action="store_true", help="Doldurulmuş kontrol CSV'sinden F1/kappa ölç")
    parser.add_argument(
        "--audit-csv",
        default=str(REPO_ROOT / "results" / "news" / "sentiment_audit_sample.csv"),
    )
    args = parser.parse_args()

    if args.eval_audit:
        eval_audit_sample(Path(args.audit_csv))
        return

    app_cfg = load_config(str(args.baseline_config))
    db_path = _resolve_db_path(app_cfg, Path(args.baseline_config))

    model_name = DEFAULT_MODEL_NAME
    explicit_dir = args.model_dir
    news_cfg_path = Path(args.news_config)
    if news_cfg_path.exists():
        with news_cfg_path.open("r", encoding="utf-8") as fh:
            news_cfg = yaml.safe_load(fh) or {}
        sent_sec = news_cfg.get("sentiment", {}) or news_cfg.get("model", {}) or {}
        model_name = sent_sec.get("model_name") or sent_sec.get("name") or DEFAULT_MODEL_NAME
        if explicit_dir is None:
            explicit_dir = sent_sec.get("local_dir") or sent_sec.get("local_path") or sent_sec.get("model_path")

    if args.export_audit:
        export_audit_sample(db_path, Path(args.audit_csv))
        return

    score_articles(
        db_path=db_path,
        model_name=model_name,
        explicit_local_dir=explicit_dir,
        batch_size=args.batch_size,
        max_length=args.max_length,
    )


if __name__ == "__main__":
    main()