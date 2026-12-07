"""``test`` bölmesi kilidi: Faz 5 final koşusu yalnızca BİR KEZ (değişmez kural 3).

Kayıt jsonl dosyasına eklenir (``started`` / ``completed``). Saat dışarıdan verilir (çekirdek saati bilmez).
Kural: daha önce ``started`` varsa ve ``completed`` yoksa, yalnızca AYNI config_hash + git_commit ile
devam edilebilir (çökme sonrası yeniden başlatma; deterministik olduğu için yeni bilgi sızmaz).
Aksi halde ``FinalAlreadyUsedError`` fırlatılır.
"""
from __future__ import annotations

import json
from pathlib import Path

PHASE = "faz5_final"


class FinalAlreadyUsedError(RuntimeError):
    pass


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def _append(path: Path, rec: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")


def register_final_run(path, config_hash: str, git_commit: str, arms: list[str], now_iso: str) -> str:
    """Kilidi alır. Dönen değer: ``"new"`` veya ``"resume"``."""
    p = Path(path)
    recs = [r for r in _read(p) if r.get("phase") == PHASE]
    if any(r["event"] == "completed" for r in recs):
        raise FinalAlreadyUsedError("Faz 5 final koşusu daha önce tamamlandı; test bölmesi yeniden açılamaz.")
    started = [r for r in recs if r["event"] == "started"]
    if started:
        last = started[-1]
        if last["config_hash"] == config_hash and last["git_commit"] == git_commit:
            _append(p, {"phase": PHASE, "event": "resumed", "config_hash": config_hash,
                        "git_commit": git_commit, "arms": arms, "at": now_iso})
            return "resume"
        raise FinalAlreadyUsedError(
            "Daha önce başlatılmış ama tamamlanmamış final koşusu var ve config/commit farklı; "
            "farklı parametreyle test bölmesi yeniden açılamaz."
        )
    _append(p, {"phase": PHASE, "event": "started", "config_hash": config_hash,
                "git_commit": git_commit, "arms": arms, "at": now_iso})
    return "new"


def complete_final_run(path, config_hash: str, git_commit: str, now_iso: str) -> None:
    _append(Path(path), {"phase": PHASE, "event": "completed", "config_hash": config_hash,
                         "git_commit": git_commit, "at": now_iso})
