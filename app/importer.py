"""Import a zipped Messenger export: register new memes, then thumbnail + OCR them."""
import json
import logging
import os
import posixpath
import re
import shutil
import threading
import unicodedata
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import db, media

log = logging.getLogger("importer")

OCR_WORKERS = int(os.environ.get("OCR_WORKERS") or min(4, os.cpu_count() or 1))
TZ = ZoneInfo(os.environ.get("TZ", "Europe/Oslo"))

MEDIA_KEYS = {"photos": "image", "gifs": "gif", "videos": "video"}
SAFE_NAME = re.compile(r"^[\w.-]+$")
MESSAGE_JSON = re.compile(r"(^|/)message_\d+\.json$")

_lock = threading.Lock()
status: dict = {"state": "idle"}


def set_status(**kw) -> None:
    status.clear()
    status.update(kw)


def busy() -> bool:
    return _lock.locked()


def fix_text(s: str) -> str:
    """Meta exports UTF-8 text escaped as latin-1 code points ("HÃ¥kon" -> "Håkon")."""
    try:
        return s.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


# ---------- Phase 1: read zip(s), register new memes ----------
#
# A full Meta export holds every chat the user has, including private ones.
# Only the meme group's message files and media are ever read or copied; the
# rest is left untouched inside the zip, which is deleted after this phase.

GROUP_NAME = os.environ.get("GROUP_NAME", "").strip()
THREAD_ID = re.compile(r"_(\d{6,})$")


def _norm(s: str) -> str:
    """"Bedememes 🔥" / "bedememes_72449…" -> "bedememes" for comparisons."""
    s = THREAD_ID.sub("", s)
    s = unicodedata.normalize("NFKD", s.replace("ø", "o").replace("Ø", "O").replace("æ", "ae").replace("Æ", "AE"))
    return "".join(c for c in s.lower() if c.isalnum())


def _thread_key(thread_dir: str) -> str:
    """Stable id for a chat across exports: the number at the end of its folder name."""
    base = posixpath.basename(thread_dir)
    m = THREAD_ID.search(base)
    return m.group(1) if m else base


class Export:
    """One or more zip parts of the same export, seen as a single file tree."""

    def __init__(self, paths: list[Path]):
        self.zips = [zipfile.ZipFile(p) for p in paths]
        self.where: dict[str, zipfile.ZipFile] = {}
        for zf in self.zips:
            for name in zf.namelist():
                self.where.setdefault(name, zf)
        self.by_suffix: dict[str, str] = {}
        for name in self.where:
            parts = name.split("/")
            if len(parts) >= 2:
                self.by_suffix.setdefault("/".join(parts[-2:]), name)

    def read(self, name: str) -> bytes:
        return self.where[name].read(name)

    def open(self, name: str):
        return self.where[name].open(name)

    def close(self) -> None:
        for zf in self.zips:
            zf.close()


def _title(ex: Export, files: list[str]) -> str:
    try:
        return fix_text(json.loads(ex.read(sorted(files)[0])).get("title", ""))
    except Exception:
        return ""


def _pick_threads(ex: Export, conn) -> dict[str, list[str]]:
    threads: dict[str, list[str]] = {}
    for name in ex.where:
        if MESSAGE_JSON.search(name):
            threads.setdefault(posixpath.dirname(name), []).append(name)
    if not threads:
        raise ValueError("Fant ingen meldinger i zip-filen (message_*.json).")

    remembered = set(filter(None, db.get_setting(conn, "thread_keys").split(",")))
    picked: dict[str, list[str]] = {}

    if GROUP_NAME or remembered:
        want = _norm(GROUP_NAME)
        exact, partial, known_id = {}, {}, {}
        for d, files in threads.items():
            names = [_norm(posixpath.basename(d)), _norm(_title(ex, files))]
            if want and want in names:
                exact[d] = files
            elif want and any(want in n for n in names if n):
                partial[d] = files
            if _thread_key(d) in remembered:
                known_id[d] = files
        # Name first; the remembered chat id covers a group that has been renamed.
        picked = exact or partial or known_id
        if not picked:
            raise ValueError(
                f"Fant ikke gruppa «{GROUP_NAME}» i eksporten. Sjekk GROUP_NAME." if GROUP_NAME
                else "Fant ikke meme-gruppa i eksporten. Sett GROUP_NAME til gruppenavnet."
            )
    elif len(threads) == 1:
        picked = threads
    else:
        # No name configured: use the chat whose media already is in the archive.
        known = {r[0] for r in conn.execute("SELECT media_key FROM memes")}
        overlap = Counter()
        for name in ex.where:
            d = posixpath.dirname(posixpath.dirname(name))
            if d in threads and posixpath.basename(name) in known:
                overlap[d] += 1
        if not overlap:
            raise ValueError("Zip-filen inneholder flere chatter. Sett GROUP_NAME til navnet på meme-gruppa.")
        best = overlap.most_common(1)[0][1]
        picked = {d: threads[d] for d, n in overlap.items() if n == best}

    db.set_setting(conn, "thread_keys", ",".join(sorted(remembered | {_thread_key(d) for d in picked})))
    return picked


def _resolve(uri: str, thread_dir: str, ex: Export) -> str | None:
    parts = uri.strip("/").split("/")
    tail = "/".join(parts[-2:])  # e.g. photos/123.jpg
    candidate = posixpath.join(thread_dir, tail) if thread_dir else tail
    if candidate in ex.where:
        return candidate
    return ex.by_suffix.get(tail)


def register_from_zips(paths: list[Path]) -> tuple[int, int]:
    added = updated = 0
    ex = Export(paths)
    try:
        with db.connect() as conn:
            threads = _pick_threads(ex, conn)
            existing = {r["media_key"]: r for r in conn.execute("SELECT media_key, reactions FROM memes")}

            for thread_dir, files in threads.items():
                for jf in sorted(files):
                    data = json.loads(ex.read(jf))
                    for msg in data.get("messages", []):
                        if msg.get("is_unsent"):
                            continue
                        items = [(k, it) for k, kind in MEDIA_KEYS.items() for it in msg.get(k, []) or []]
                        if not items:
                            continue
                        sender = fix_text(msg.get("sender_name", "Ukjent"))
                        ts = int(msg.get("timestamp_ms", 0))
                        reactions = [
                            {"reaction": fix_text(r.get("reaction", "")), "actor": fix_text(r.get("actor", ""))}
                            for r in msg.get("reactions", []) or []
                        ]
                        rjson = json.dumps(reactions, ensure_ascii=False)
                        for key, item in items:
                            uri = item.get("uri", "")
                            name = posixpath.basename(uri)
                            if not SAFE_NAME.match(name):
                                continue
                            if name in existing:
                                if existing[name]["reactions"] != rjson:
                                    conn.execute(
                                        "UPDATE memes SET reactions=?, reaction_count=? WHERE media_key=?",
                                        (rjson, len(reactions), name),
                                    )
                                    updated += 1
                                continue
                            member = _resolve(uri, thread_dir, ex)
                            if not member:
                                log.warning("Mangler fil i zip: %s", name)
                                continue
                            kind = MEDIA_KEYS[key]
                            if kind == "image" and name.lower().endswith(".gif"):
                                kind = "gif"
                            with ex.open(member) as src, open(db.MEDIA_DIR / name, "wb") as dst:
                                shutil.copyfileobj(src, dst, 1024 * 1024)
                            year = datetime.fromtimestamp(ts / 1000, TZ).year
                            conn.execute(
                                """INSERT INTO memes (media_key, kind, sender, timestamp_ms, year,
                                   reactions, reaction_count) VALUES (?,?,?,?,?,?,?)""",
                                (name, kind, sender, ts, year, rjson, len(reactions)),
                            )
                            existing[name] = {"reactions": rjson}
                            added += 1
                    conn.commit()
    finally:
        ex.close()
    return added, updated


# ---------- Phase 2: thumbnails + OCR ----------

def _process_one(row) -> None:
    name, kind = row["media_key"], row["kind"]
    src = db.MEDIA_DIR / name
    thumb = db.THUMB_DIR / (Path(name).stem + ".webp")
    try:
        res = media.PROCESSORS[kind](src, thumb)
        state = 1
    except Exception:
        log.exception("Klarte ikke å behandle %s", name)
        res, state = {}, 2
    with db.connect() as conn:
        conn.execute(
            """UPDATE memes SET width=COALESCE(?, width), height=COALESCE(?, height),
               duration=COALESCE(?, duration), ocr_text=COALESCE(?, ocr_text), ocr_done=?
               WHERE media_key=?""",
            (res.get("width"), res.get("height"), res.get("duration"), res.get("ocr_text"), state, name),
        )


def process_pending() -> int:
    with db.connect() as conn:
        rows = conn.execute("SELECT media_key, kind FROM memes WHERE ocr_done=0 ORDER BY timestamp_ms DESC").fetchall()
    total = len(rows)
    status.update(state="processing", total=total, processed=0)
    done = 0
    with ThreadPoolExecutor(max_workers=OCR_WORKERS) as pool:
        for _ in pool.map(_process_one, rows):
            done += 1
            status["processed"] = done
    return total


# ---------- Orchestration ----------

def _delete(paths: list[Path]) -> None:
    for p in paths:
        p.unlink(missing_ok=True)


def run_import(zip_paths: list[Path]) -> None:
    """Runs in a background thread. Caller must hold the lock via try_start()."""
    try:
        set_status(state="importing")
        added, updated = register_from_zips(zip_paths)
        # The export may contain private chats: delete it before the slow OCR step.
        _delete(zip_paths)
        status.update(added=added, updated=updated)
        process_pending()
        set_status(state="done", added=added, updated=updated)
    except zipfile.BadZipFile:
        set_status(state="error", message="Filen er ikke en gyldig zip.")
    except Exception as e:
        log.exception("Import feilet")
        set_status(state="error", message=str(e))
    finally:
        _delete(zip_paths)
        clean_tmp()
        _lock.release()


def resume_pending() -> None:
    try:
        n = process_pending()
        set_status(state="idle") if n == 0 else set_status(state="done", added=0, updated=0)
    finally:
        _lock.release()


def try_start() -> bool:
    return _lock.acquire(blocking=False)


def start_thread(target, *args) -> None:
    threading.Thread(target=target, args=args, daemon=True).start()


def clean_tmp() -> None:
    for p in db.TMP_DIR.iterdir():
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.unlink(missing_ok=True)
