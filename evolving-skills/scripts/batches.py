"""Short-lived post-delivery signals. Foreground code never opens an item."""
import os
import re
import time
import unicodedata

from library import HOME, atomic, check, clean, digest, normalize, read, slug, store

PENDING = HOME / "pending"
READY = HOME / "batches"
LIMIT = 3
WINDOW_NS = 10 * 3600 * 1_000_000_000
TOKEN = re.compile(r"[0-9a-f]{16}")
SCOPE = re.compile(r"[a-z0-9-]+\.(?:content|[0-9a-f]{24})")


def discard(folder):
    # Only our own fixed files. Expiration must work even on unreadable or corrupt text.
    if not folder.exists():
        return
    check(not folder.is_symlink() and folder.resolve().parent in
          (PENDING.resolve(), READY.resolve()), "Invalid batch directory")
    for path in folder.iterdir():
        if path.name == "meta.json" or re.fullmatch(r"[0-9a-f]{24}\.txt", path.name):
            path.unlink()
    folder.rmdir()


def expired(now):
    """A directory name is sufficient to expire even a corrupted batch."""
    for parent in (PENDING, READY):
        if not parent.is_dir():
            continue
        for path in parent.iterdir():
            stamp, _, scope = path.name.partition(".")
            if stamp.isdecimal() and SCOPE.fullmatch(scope):
                age = now - int(stamp)
                if not 0 <= age < WINDOW_NS:
                    yield path


def sweep():
    now = time.time_ns()
    for path in expired(now):
        discard(path)
    return now


def location(name, ticket):
    check(TOKEN.fullmatch(ticket), "Invalid ticket")
    return next(READY.glob("*." + slug(name) + "." + digest(ticket)), None)


def enqueue(data, session):
    """Called under the writer lock. Only fingerprints, offsets and counts in metadata."""
    name = slug(data["id"])
    version = data["version"]
    check(re.fullmatch("[0-9a-f]{24}", version), "Invalid routed version")
    kind = data["result"]
    check(kind in ("failed", "obsolete", "redundant", "miss", "wrong"), "Unknown signal")
    route = kind in ("miss", "wrong")
    brief = clean(data.get("brief", data.get("probe" if route else "reason")), 29)
    check(not re.search(r"[/\\]|(?:thread|session|会话)\s*[:=#]|[0-9a-f]{16,}", brief, re.I),
          "Use a short description without paths or session references")
    fingerprint = digest("".join(c for c in normalize(brief)
                                 if not c.isspace() and not unicodedata.category(c).startswith("P")))
    check(fingerprint != digest(""), "Empty brief")
    item = dict(key=fingerprint, kind=kind)
    scope = "content"
    if route:
        term = normalize(clean(data["term"], 29))
        brief = normalize(brief)
        check(2 <= len(term) and term in brief and len(brief) <= 29, "Expected short probe containing term")
        scope = digest(term)
        item.update(start=brief.index(term), size=len(term))
    scope = name + "." + scope
    now = sweep()
    if next(READY.glob("*." + name + ".*"), None):
        return {"state": "in_progress", "id": name}
    folder = next(PENDING.glob("*." + scope), None)
    meta = read(folder / "meta.json") if folder else None
    if folder and (not meta or meta["version"] != version):
        discard(folder)
        folder = meta = None
    if not folder:
        folder = PENDING / (str(now) + "." + scope)
        meta = dict(version=version, ticket=os.urandom(8).hex(), items=[])
    items = meta["items"]
    # Salted within one batch. No thread identifier or link can be used to fetch a session.
    item["source"] = digest(meta["ticket"] + session)
    if len(items) == LIMIT - 1 and all(e["source"] == item["source"] for e in items):
        return {"state": "observed", "count": len(items)}
    if not any(e["key"] == fingerprint for e in items) and len(items) < LIMIT:
        atomic(folder / (fingerprint + ".txt"), brief)
        items.append(item)
        store(folder / "meta.json", meta)
    if len(items) < LIMIT:
        return {"state": "observed", "count": len(items)}
    ticket = meta["ticket"]
    kinds = {e["kind"] for e in items}
    if route and len(kinds) > 1:
        discard(folder)
        return {"state": "conflict"}
    result = kind if route or len(kinds) == 1 else "failed"
    READY.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.rename(READY / (folder.name.split(".")[0] + "." + name + "." + digest(ticket)))
    return dict(id=name, version=version, result=result, ticket=ticket,
                state="queued" if route else "review", count=len(items))


def contents(job):
    """Background / explicit maintenance only, after the batch has been sealed."""
    folder = location(job["id"], job["ticket"])
    check(folder is not None, "Missing or expired batch")
    if not 0 <= time.time_ns() - int(folder.name.split(".")[0]) < WINDOW_NS:
        discard(folder)
        raise ValueError("Expired batch")
    meta = read(folder / "meta.json")
    check(meta and meta["version"] == job["version"] and meta["ticket"] == job["ticket"]
          and len(meta["items"]) == LIMIT, "Missing or invalid batch")
    events = []
    for item in meta["items"]:
        check(re.fullmatch("[0-9a-f]{24}", item["key"]), "Invalid item")
        text = clean((folder / (item["key"] + ".txt")).read_text("utf-8"), 29)
        event = dict(id=job["id"], version=job["version"], result=item["kind"], source=item["source"])
        if "start" in item:
            pos = item["start"]
            event.update(probe=text, term=text[pos:pos+item["size"]])
        else:
            event.update(reason=text)
        events.append(event)
    return events
