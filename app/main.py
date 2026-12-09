import html
import json
import os
import re
from datetime import datetime
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from . import db, importer, stats

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
APP_TITLE = os.environ.get("APP_TITLE", "").strip() or "Meme-arkiv"
SORTS = {
    "new": "timestamp_ms DESC, id DESC",
    "old": "timestamp_ms ASC, id ASC",
    "reactions": "reaction_count DESC, timestamp_ms DESC",
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    importer.clean_tmp()
    # Finish any processing interrupted by a restart.
    if importer.try_start():
        importer.start_thread(importer.resume_pending)
    yield
    # OCR worker threads would otherwise block shutdown. Unfinished memes keep
    # ocr_done=0 and are picked up again on next start.
    os._exit(0)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)


@app.middleware("http")
async def cache_headers(request: Request, call_next):
    resp = await call_next(request)
    path = request.url.path
    if path.startswith(("/media/", "/thumbs/")):
        # Files are named by Meta's unique id and never change.
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        # App files and API: always revalidate so updates show up immediately.
        resp.headers["Cache-Control"] = "no-cache"
    return resp


def _conn():
    conn = db.connect()
    conn.create_function("plower", 1, lambda s: (s or "").lower(), deterministic=True)
    return conn


def _item(r, full=False) -> dict:
    d = {
        "id": r["id"],
        "kind": r["kind"],
        "thumb": f"/thumbs/{Path(r['media_key']).stem}.webp",
        "w": r["width"] or 1,
        "h": r["height"] or 1,
    }
    if full:
        d.update(
            url=f"/media/{r['media_key']}",
            filename=r["media_key"],
            sender=r["sender"],
            timestamp=r["timestamp_ms"],
            reactions=json.loads(r["reactions"]),
            text=r["ocr_text"],
            duration=r["duration"],
        )
    return d


@app.get("/api/memes")
def list_memes(
    q: str = "",
    sender: str = "",
    kind: str = "",
    year: int | None = None,
    month: str = "",
    about: str = "",
    sort: str = "new",
    offset: int = Query(0, ge=0),
    limit: int = Query(60, ge=1, le=200),
):
    where, args = ["ocr_done > 0"], []
    for tok in q.lower().split():
        where.append("plower(ocr_text) LIKE ?")
        args.append(f"%{tok}%")
    if sender:
        where.append("sender = ?")
        args.append(sender)
    if kind:
        where.append("kind = ?")
        args.append(kind)
    if year:
        where.append("year = ?")
        args.append(year)
    if m := re.fullmatch(r"(\d{4})-(\d{2})", month):
        y, mo = int(m[1]), int(m[2])
        if 1 <= mo <= 12:
            start = datetime(y, mo, 1, tzinfo=importer.TZ)
            end = datetime(y + mo // 12, mo % 12 + 1, 1, tzinfo=importer.TZ)
            where.append("timestamp_ms >= ? AND timestamp_ms < ?")
            args += [int(start.timestamp() * 1000), int(end.timestamp() * 1000)]
    if about:
        ids = stats.ids_about(about)
        where.append(f"id IN ({','.join(map(str, ids)) or 'NULL'})")
    w = " AND ".join(where)
    order = SORTS.get(sort, SORTS["new"])
    with _conn() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM memes WHERE {w}", args).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM memes WHERE {w} ORDER BY {order} LIMIT ? OFFSET ?", [*args, limit, offset]
        ).fetchall()
    return {"total": total, "items": [_item(r) for r in rows]}


@app.get("/api/memes/{meme_id}")
def get_meme(meme_id: int):
    with _conn() as conn:
        r = conn.execute("SELECT * FROM memes WHERE id = ?", (meme_id,)).fetchone()
    if not r:
        raise HTTPException(404)
    return _item(r, full=True)


@app.get("/api/meta")
def meta():
    with _conn() as conn:
        senders = [r[0] for r in conn.execute(
            "SELECT sender FROM memes WHERE ocr_done > 0 GROUP BY sender ORDER BY COUNT(*) DESC")]
        years = [r[0] for r in conn.execute(
            "SELECT DISTINCT year FROM memes WHERE ocr_done > 0 ORDER BY year DESC")]
        latest = conn.execute("SELECT MAX(timestamp_ms) FROM memes").fetchone()[0]
    return {"senders": senders, "years": years, "latest": latest, "group": importer.GROUP_NAME}


@app.get("/api/status")
def get_status():
    return importer.status


@app.post("/api/upload", status_code=202)
async def upload(request: Request, sizes: str = ""):
    """Body: one or more zip files back to back; `sizes` gives each file's length.
    A Meta export can be split into several zips, and they are uploaded together."""
    try:
        lengths = [int(x) for x in sizes.split(",")] if sizes else []
    except ValueError:
        raise HTTPException(400, "Ugyldig opplasting.")
    if len(lengths) > 50 or any(n <= 0 for n in lengths):
        raise HTTPException(400, "Ugyldig opplasting.")
    if not importer.try_start():
        raise HTTPException(409, "En import pågår allerede.")
    batch = uuid.uuid4().hex
    paths: list[Path] = []
    try:
        importer.set_status(state="uploading")
        it = request.stream()
        buf = b""
        for i, n in enumerate(lengths or [None]):
            path = db.TMP_DIR / f"upload-{batch}-{i}.zip"
            paths.append(path)
            with open(path, "wb") as f:
                left = n
                while left is None or left > 0:
                    if not buf:
                        try:
                            buf = await it.__anext__()
                        except StopAsyncIteration:
                            break
                    take = buf if left is None else buf[:left]
                    f.write(take)
                    buf = buf[len(take):]
                    if left is not None:
                        left -= len(take)
                if left:
                    raise HTTPException(400, "Opplastingen ble avbrutt.")
    except BaseException as e:
        for path in paths:
            path.unlink(missing_ok=True)
        importer.set_status(state="error", message="Opplastingen ble avbrutt.")
        importer._lock.release()
        raise e
    importer.start_thread(importer.run_import, paths)
    return {"ok": True}


app.mount("/media", StaticFiles(directory=db.MEDIA_DIR, check_dir=False), name="media")
app.mount("/thumbs", StaticFiles(directory=db.THUMB_DIR, check_dir=False), name="thumbs")


def _page(name: str) -> str:
    return (STATIC_DIR / name).read_text().replace("{{APP_TITLE}}", html.escape(APP_TITLE))


INDEX_HTML = _page("index.html")
STATS_HTML = _page("stats.html")


@app.get("/api/stats")
def get_stats():
    return stats.compute()


@app.get("/")
@app.get("/index.html")
def index():
    return HTMLResponse(INDEX_HTML)


@app.get("/statistikk")
@app.get("/stats.html")
def stats_page():
    return HTMLResponse(STATS_HTML)


app.mount("/", StaticFiles(directory=STATIC_DIR), name="static")
