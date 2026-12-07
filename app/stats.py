"""Statistics for the stats page, computed on request (a few thousand rows at most)."""
import json
import os
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from . import db

TZ = ZoneInfo(os.environ.get("TZ", "Europe/Oslo"))


# ---------- Names ----------

def _fold(s: str) -> str:
    """Lowercase-insensitive accent folding, since OCR often drops å/ø/æ."""
    s = s.replace("ø", "o").replace("Ø", "O").replace("æ", "ae").replace("Æ", "AE")
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def parse_aliases(raw: str) -> dict[str, list[str]]:
    """NAME_ALIASES="Full Name: alias, alias; Other Name: alias" """
    out: dict[str, list[str]] = {}
    for part in raw.split(";"):
        if ":" not in part:
            continue
        name, aliases = part.split(":", 1)
        out[name.strip()] = [a.strip() for a in aliases.split(",") if a.strip()]
    return out


def short_names(people: list[str]) -> dict[str, str]:
    """First name, or first name + initial of last name when the first name is shared."""
    firsts = Counter(p.split()[0] for p in people)
    return {
        p: p.split()[0] if firsts[p.split()[0]] == 1 or len(p.split()) == 1
        else f"{p.split()[0]} {p.split()[-1][0]}."
        for p in people
    }


def name_patterns(people: list[str], aliases: dict[str, list[str]]) -> dict[str, list[str]]:
    """Words that identify each person: unique name parts plus configured aliases."""
    part_owners: dict[str, set[str]] = defaultdict(set)
    for p in people:
        for part in p.split():
            part_owners[_fold(part).lower()].add(p)
    pats = {}
    for p in people:
        words = [part for part in p.split()
                 if len(part) >= 3 and len(part_owners[_fold(part).lower()]) == 1]
        words += aliases.get(p, [])
        pats[p] = sorted(set(words), key=len, reverse=True)
    return pats


def _word_re(word: str) -> re.Pattern:
    # Capitalised or ALL CAPS only, so ordinary words ("time") don't count.
    w = _fold(word)
    forms = {w[:1].upper() + w[1:], w.upper()}
    return re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, forms)) + r")(?!\w)")


def shared_names(people: list[str], aliases: dict[str, list[str]]) -> dict[str, list[str]]:
    """First names shared by several people (and not claimed by an alias) -> those people."""
    owners: dict[str, list[str]] = defaultdict(list)
    for p in people:
        owners[p.split()[0]].append(p)
    claimed = {_fold(a).lower() for words in aliases.values() for a in words}
    return {n: ps for n, ps in owners.items() if len(ps) > 1 and _fold(n).lower() not in claimed}


def mentions_in(text: str, people: list[str], pats: dict[str, list[str]],
                shared: dict[str, list[str]] | None = None,
                first_seen: dict[str, int] | None = None, ts: int = 0) -> set[str]:
    text = _fold(text)
    found = set()
    # Full names first, then remove them so "Tobias Time" doesn't also hit an alias "Tobias".
    for p in sorted(people, key=len, reverse=True):
        r = re.compile(r"(?<!\w)" + re.escape(_fold(p)) + r"(?!\w)", re.I)
        if r.search(text):
            found.add(p)
            text = r.sub(" ", text)
    for p, words in pats.items():
        if p not in found and any(_word_re(w).search(text) for w in words):
            found.add(p)
    # A shared first name belongs to whoever was the only one with that name
    # in the group at the time (e.g. before the second "Daniel" joined).
    for name, owners in (shared or {}).items():
        present = [p for p in owners if (first_seen or {}).get(p, 0) <= ts]
        if len(present) == 1 and present[0] not in found and _word_re(name).search(text):
            found.add(present[0])
    return found


# ---------- Mention index (shared by stats and the archive's "Om" filter) ----------

_cache: dict = {"key": None, "value": {}}


def mention_index() -> dict[int, set[str]]:
    """meme id -> people named in its text. Cached until the data or aliases change."""
    with db.connect() as conn:
        key = tuple(conn.execute(
            "SELECT COUNT(*), MAX(id), SUM(ocr_done), SUM(LENGTH(reactions)) FROM memes WHERE ocr_done > 0"
        ).fetchone()) + (os.environ.get("NAME_ALIASES", ""),)
        if _cache["key"] == key:
            return _cache["value"]
        rows = conn.execute(
            "SELECT id, sender, timestamp_ms, reactions, ocr_text FROM memes WHERE ocr_done > 0 ORDER BY timestamp_ms"
        ).fetchall()
    people = [p for p, _ in Counter(r["sender"] for r in rows).most_common()]
    aliases = parse_aliases(os.environ.get("NAME_ALIASES", ""))
    pats = name_patterns(people, aliases)
    shared = shared_names(people, aliases)
    # When each person first showed up (sent a meme or reacted to one).
    first_seen: dict[str, int] = {}
    for r in rows:
        first_seen.setdefault(r["sender"], r["timestamp_ms"])
        for rx in json.loads(r["reactions"]):
            if rx.get("actor"):
                first_seen.setdefault(rx["actor"], r["timestamp_ms"])
    index = {
        r["id"]: found for r in rows
        if (found := mentions_in(r["ocr_text"] or "", people, pats, shared, first_seen, r["timestamp_ms"]))
    }
    _cache.update(key=key, value=index)
    return index


def ids_about(person: str) -> list[int]:
    return [i for i, people in mention_index().items() if person in people]


# ---------- Stats ----------

def compute() -> dict:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, media_key, kind, sender, timestamp_ms, reactions, reaction_count, ocr_text "
            "FROM memes WHERE ocr_done > 0 ORDER BY timestamp_ms"
        ).fetchall()
    if not rows:
        return {"empty": True}

    people_counter = Counter(r["sender"] for r in rows)
    people = [p for p, _ in people_counter.most_common()]
    short = short_names(people)
    aliases = parse_aliases(os.environ.get("NAME_ALIASES", ""))
    pats = name_patterns(people, aliases)
    index = mention_index()

    received = Counter()
    emojis = Counter()
    months = Counter()
    by_month_sender: dict[str, Counter] = defaultdict(Counter)
    by_year_sender: dict[int, Counter] = defaultdict(Counter)
    mentioned = Counter()
    about: dict[str, Counter] = defaultdict(Counter)

    for r in rows:
        dt = datetime.fromtimestamp(r["timestamp_ms"] / 1000, TZ)
        mkey = f"{dt.year}-{dt.month:02d}"
        s = r["sender"]
        months[mkey] += 1
        by_month_sender[mkey][s] += 1
        by_year_sender[dt.year][s] += 1
        for rx in json.loads(r["reactions"]):
            received[s] += 1
            emojis[rx["reaction"]] += 1
        for p in index.get(r["id"], ()):
            mentioned[p] += 1
            about[s][p] += 1

    # Continuous month axis
    first = datetime.fromtimestamp(rows[0]["timestamp_ms"] / 1000, TZ)
    last = datetime.fromtimestamp(rows[-1]["timestamp_ms"] / 1000, TZ)
    month_keys, y, m = [], first.year, first.month
    while (y, m) <= (last.year, last.month):
        month_keys.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)

    top = sorted(rows, key=lambda r: (-r["reaction_count"], -r["timestamp_ms"]))[:3]
    best_month = max(month_keys, key=lambda k: months[k])

    return {
        "people": [{"name": p, "short": short[p]} for p in people],
        "totals": {
            "memes": len(rows),
            "reactions": sum(received.values()),
            "best_month": {"month": best_month, "count": months[best_month]},
            "top_emoji": emojis.most_common(1)[0] if emojis else None,
        },
        "made": [{"name": p, "count": people_counter[p]} for p in people],
        "received": sorted(
            ({"name": p, "count": received[p], "avg": received[p] / people_counter[p]} for p in people),
            key=lambda x: -x["count"],
        ),
        "top": [
            {
                "id": r["id"], "kind": r["kind"], "sender": r["sender"], "count": r["reaction_count"],
                "timestamp": r["timestamp_ms"],
                "thumb": f"/thumbs/{os.path.splitext(r['media_key'])[0]}.webp",
                "emojis": Counter(x["reaction"] for x in json.loads(r["reactions"])).most_common(3),
            }
            for r in top
        ],
        "months": [{"month": k, "count": months[k]} for k in month_keys],
        "month_sender": {k: dict(by_month_sender[k]) for k in month_keys},
        "year_winners": [
            {"year": yr, "name": c.most_common(1)[0][0], "count": c.most_common(1)[0][1], "total": sum(c.values())}
            for yr, c in sorted(by_year_sender.items())
        ],
        "mentioned": [{"name": p, "count": mentioned[p]} for p, _ in mentioned.most_common()],
        "about": {s: dict(c) for s, c in about.items()},
        "name_words": {p: pats[p] for p in people},
    }
