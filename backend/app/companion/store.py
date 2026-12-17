"""The companion's one vector store: Haven's safety guidance and each user's own notes, in one table.

Vectors live in PostgreSQL (real[]); search is a cosine over a numpy matrix. Guidance (a few hundred
entries at most) is cached in memory and reloaded when it changes; a user's notes are few and read per query.
"""
from __future__ import annotations

import hashlib
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import embedder

KNOWLEDGE_DIR = Path(__file__).resolve().parents[2] / "knowledge"


@dataclass
class Doc:
    id: int
    kind: str
    title: str
    body: str
    tags: list[str] = field(default_factory=list)
    source: str | None = None
    score: float = 0.0


def _text(title: str | None, body: str) -> str:
    return f"{title}\n{body}" if title else body


# ---------------------------------------------------------------- guidance files → entries
def parse_guidance(folder: Path = KNOWLEDGE_DIR) -> list[dict]:
    """Every `## ` section of knowledge/*.md is one entry; a `tags:` line right under it lists topics."""
    out = []
    for f in sorted(folder.glob("*.md")):
        if f.name.lower() == "readme.md":
            continue
        topic = ""
        current = None
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.startswith("# "):
                topic = line[2:].strip()
            elif line.startswith("## "):
                if current:
                    out.append(current)
                title = line[3:].strip()
                current = {"source": f"{f.stem}#{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')}",
                           "title": title, "topic": topic, "tags": [], "asks": [], "lines": []}
            elif current is not None and line.lower().startswith("tags:") and not current["lines"]:
                current["tags"] = [t.strip().lower() for t in line[5:].split(",") if t.strip()]
            elif current is not None and line.lower().startswith("asks:") and not current["lines"]:
                current["asks"] = [q.strip() for q in line[5:].split("|") if q.strip()]
            elif current is not None:
                current["lines"].append(line)
        if current:
            out.append(current)
    for e in out:
        e["body"] = " ".join(" ".join(e.pop("lines")).split())
        e["hash"] = hashlib.sha256(f"{e['topic']}|{e['title']}|{e['body']}|{','.join(e['tags'])}|{'|'.join(e['asks'])}".encode()).hexdigest()[:16]
    return out


_embed_memo: dict[str, tuple[list[float], list[float]]] = {}   # content hash → (vector, example-question vectors)


def sync_guidance(conn, folder: Path = KNOWLEDGE_DIR) -> dict:
    """Load new or changed guidance sections; remove sections that no longer exist. Unchanged ones are skipped."""
    entries = parse_guidance(folder)
    have = {r["source"]: r["content_hash"] for r in
            conn.execute("SELECT source, content_hash FROM companion_docs WHERE kind = 'guidance'").fetchall()}
    changed = [e for e in entries if have.get(e["source"]) != e["hash"]]
    if changed:
        # The file's topic ("Crowds and crush risk") is embedded too: it carries the situation the words may not.
        todo = [e for e in changed if e["hash"] not in _embed_memo]
        if todo:
            vecs = embedder.embed([_text(f"{e['topic']}. {e['title']}", e["body"]) for e in todo])
            for e, v in zip(todo, vecs):
                cues = embedder.embed(e["asks"]).reshape(-1).tolist() if e["asks"] else []
                _embed_memo[e["hash"]] = ([float(x) for x in v], cues)
        for e in changed:
            v, cues = _embed_memo[e["hash"]]
            conn.execute("""INSERT INTO companion_docs (kind, source, title, body, tags, content_hash, embedding, cue_embeddings)
                            VALUES ('guidance', %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (source) WHERE kind = 'guidance' DO UPDATE
                            SET title = EXCLUDED.title, body = EXCLUDED.body, tags = EXCLUDED.tags,
                                content_hash = EXCLUDED.content_hash, embedding = EXCLUDED.embedding,
                                cue_embeddings = EXCLUDED.cue_embeddings""",
                         (e["source"], e["title"], e["body"], e["tags"], e["hash"], v, cues))
    gone = [s for s in have if s not in {e["source"] for e in entries}]
    if gone:
        conn.execute("DELETE FROM companion_docs WHERE kind = 'guidance' AND source = ANY (%s)", (gone,))
    if changed or gone:
        _guidance_cache.clear()
    return {"entries": len(entries), "updated": len(changed), "removed": len(gone)}


# ---------------------------------------------------------------- search
class _GuidanceCache:
    def __init__(self):
        self.lock = threading.Lock()
        self.clear()

    def clear(self):
        self.docs: list[Doc] = []
        self.matrix: np.ndarray | None = None
        self.owner: np.ndarray | None = None     # row → doc index (the text and every example question)

    def get(self, conn) -> tuple[list[Doc], np.ndarray, np.ndarray]:
        with self.lock:
            if self.matrix is None:
                rows = conn.execute("""SELECT id, title, body, tags, source, embedding, cue_embeddings FROM companion_docs
                                       WHERE kind = 'guidance' ORDER BY id""").fetchall()
                self.docs = [Doc(r["id"], "guidance", r["title"], r["body"], list(r["tags"]), r["source"]) for r in rows]
                vecs, owner = [], []
                for i, r in enumerate(rows):
                    vecs.append(r["embedding"]); owner.append(i)
                    cues = np.array(r["cue_embeddings"] or [], dtype=np.float32).reshape(-1, embedder.DIM)
                    vecs.extend(cues); owner.extend([i] * len(cues))
                self.matrix = (np.array(vecs, dtype=np.float32) if vecs else np.zeros((0, embedder.DIM), dtype=np.float32))
                self.owner = np.array(owner, dtype=np.int64)
            return self.docs, self.matrix, self.owner


_guidance_cache = _GuidanceCache()


def _top(docs: list[Doc], matrix: np.ndarray, q: np.ndarray, k: int, min_score: float) -> list[Doc]:
    if not docs or k <= 0:
        return []
    scores = matrix @ q
    order = np.argsort(-scores)[:k]
    out = []
    for i in order:
        if scores[i] < min_score:
            break
        d = docs[i]
        out.append(Doc(d.id, d.kind, d.title, d.body, d.tags, d.source, round(float(scores[i]), 3)))
    return out


def search_guidance(conn, q: np.ndarray, k: int, min_score: float, require_tag: str | None = None) -> list[Doc]:
    """Each entry scores as its best match: its own text or one of its example questions."""
    docs, matrix, owner = _guidance_cache.get(conn)
    if not docs:
        return []
    best = np.full(len(docs), -1.0, dtype=np.float32)
    np.maximum.at(best, owner, matrix @ q)
    if require_tag:
        best[[i for i, d in enumerate(docs) if require_tag not in d.tags]] = -1.0
    out = []
    for i in np.argsort(-best)[:k]:
        if best[i] < min_score:
            break
        d = docs[i]
        out.append(Doc(d.id, d.kind, d.title, d.body, d.tags, d.source, round(float(best[i]), 3)))
    return out


def search_notes(conn, user_id: int, q: np.ndarray, k: int, min_score: float) -> list[Doc]:
    rows = conn.execute("""SELECT id, title, body, tags, embedding FROM companion_docs
                           WHERE kind = 'note' AND owner_id = %s""", (user_id,)).fetchall()
    if not rows:
        return []
    docs = [Doc(r["id"], "note", r["title"] or "", r["body"], list(r["tags"])) for r in rows]
    return _top(docs, np.array([r["embedding"] for r in rows], dtype=np.float32), q, k, min_score)


# ---------------------------------------------------------------- the user's notes ("remember …" / "forget …")
def add_note(conn, user_id: int, text: str) -> dict:
    text = " ".join((text or "").split())[:500]
    if not text:
        raise ValueError("Nothing to remember.")
    v = embedder.embed([text])[0]
    dup = search_notes(conn, user_id, v, 1, 0.92)
    if dup:
        return {"id": dup[0].id, "text": dup[0].body, "already_known": True}
    row = conn.execute("""INSERT INTO companion_docs (owner_id, kind, body, embedding) VALUES (%s, 'note', %s, %s)
                          RETURNING id""", (user_id, text, [float(x) for x in v])).fetchone()
    return {"id": row["id"], "text": text, "already_known": False}


def forget_notes(conn, user_id: int, about: str, min_score: float = 0.5) -> list[str]:
    """Deletes the notes that match what the user asked to forget."""
    hits = search_notes(conn, user_id, embedder.embed([about])[0], 5, min_score)
    if hits:
        conn.execute("DELETE FROM companion_docs WHERE kind = 'note' AND owner_id = %s AND id = ANY (%s)",
                     (user_id, [h.id for h in hits]))
    return [h.body for h in hits]


def list_notes(conn, user_id: int) -> list[dict]:
    return conn.execute("""SELECT id, body AS text, created_at FROM companion_docs
                           WHERE kind = 'note' AND owner_id = %s ORDER BY id DESC""", (user_id,)).fetchall()


def delete_note(conn, user_id: int, note_id: int) -> bool:
    return bool(conn.execute("DELETE FROM companion_docs WHERE kind = 'note' AND owner_id = %s AND id = %s RETURNING id",
                             (user_id, note_id)).fetchone())
