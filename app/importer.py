"""Import a zipped Messenger export: register new memes, then thumbnail + OCR them."""
import json
import logging
import os
import posixpath
import re
import shutil
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import db, media

log = logging.getLogger("importer")

THREAD_MATCH = os.environ.get("THREAD_MATCH", "").strip().lower()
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


# ---------- Phase 1: read zip, register new memes ----------

def _pick_threads(zf: zipfile.ZipFile) -> dict[str, list[str]]:
    threads: dict[str, list[str]] = {}
    for name in zf.namelist():
        if MESSAGE_JSON.search(name):
            threads.setdefault(posixpath.dirname(name), []).append(name)
    if len(threads) <= 1:
        return threads
    picked = {}
    for d, files in threads.items():
        title = ""
        try:
            title = fix_text(json.loads(zf.read(files[0])).get("title", ""))
        except Exception:
            pass
        if THREAD_MATCH and (THREAD_MATCH in posixpath.basename(d).lower() or THREAD_MATCH in title.lower()):
            picked[d] = files
    if not picked:
        raise ValueError(
            "Zip-filen inneholder flere chatter. Zip bare mappa til gruppechatten"
            + (f" (ingen matchet «{THREAD_MATCH}»)." if THREAD_MATCH else ", eller sett THREAD_MATCH.")
        )
    return picked


def _resolve(uri: str, thread_dir: str, members: set[str], by_suffix: dict[str, str]) -> str | None:
    parts = uri.strip("/").split("/")
    tail = "/".join(parts[-2:])  # e.g. photos/123.jpg
    candidate = posixpath.join(thread_dir, tail) if thread_dir else tail
    if candidate in members:
        return candidate
    return by_suffix.get(tail)


def register_from_zip(zip_path: Path) -> tuple[int, int]:
    added = updated = 0
    with zipfile.ZipFile(zip_path) as zf, db.connect() as conn:
        threads = _pick_threads(zf)
        if not threads:
            raise ValueError("Fant ingen meldinger i zip-filen (message_*.json).")
        members = set(zf.namelist())
        by_suffix = {}
        for m in members:
            p = m.split("/")
            if len(p) >= 2:
                by_suffix.setdefault("/".join(p[-2:]), m)

        existing = {r["media_key"]: r for r in conn.execute("SELECT media_key, reactions FROM memes")}

        for thread_dir, files in threads.items():
            for jf in sorted(files):
                data = json.loads(zf.read(jf))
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
                        member = _resolve(uri, thread_dir, members, by_suffix)
                        if not member:
                            log.warning("Mangler fil i zip: %s", uri)
                            continue
                        kind = MEDIA_KEYS[key]
                        if kind == "image" and name.lower().endswith(".gif"):
                            kind = "gif"
                        with zf.open(member) as src, open(db.MEDIA_DIR / name, "wb") as dst:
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

def run_import(zip_path: Path) -> None:
    """Runs in a background thread. Caller must hold the lock via try_start()."""
    try:
        set_status(state="importing")
        added, updated = register_from_zip(zip_path)
        zip_path.unlink(missing_ok=True)
        status.update(added=added, updated=updated)
        process_pending()
        set_status(state="done", added=added, updated=updated)
    except zipfile.BadZipFile:
        set_status(state="error", message="Filen er ikke en gyldig zip.")
    except Exception as e:
        log.exception("Import feilet")
        set_status(state="error", message=str(e))
    finally:
        zip_path.unlink(missing_ok=True)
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
