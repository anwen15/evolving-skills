"""Bounded, single-agent skill work queue. All JSON input is read from stdin."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sys

from history import collect
from library import (
    HOME, PLAN, FEEDBACK, EVIDENCE, Router, activate, card, card_dir, check, clean,
    digest, encode, evaluate, index, make_card, matches, normalize, read, slug,
    snapshot, store, atomic, terms,
)


@contextmanager
def writer():
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (HOME / "write.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield  # Closing the file releases the lock even on process exit.


def payload():
    raw = sys.stdin.read(65537)
    check(len(raw) <= 65536, "Input exceeds 64 KiB")
    return json.loads(raw.lstrip("\ufeff"))


def topics(signals, offset):
    data = sorted(signals["topics"].items(), key=lambda item: (-item[1]["files"], -item[1]["turns"], item[0]))
    page = [{"topic": k, "files": v["files"], "turns": v["turns"],
             "related": list(v["related"])[:3]} for k, v in data[offset:offset+12]]
    return dict(stats=signals["stats"], topics=page, more=offset+len(page) < len(data))


def start(items, rows):
    signals = read(EVIDENCE, {"topics": {}})["topics"]
    _, failures = observations(rows)
    check(isinstance(items, list) and 1 <= len(items) <= 32, "Plan needs 1–32 items")
    todo = []
    for obj in items:
        name, keys = slug(obj["id"]), obj["topics"]
        check(not any(i["id"] == name for i in todo), "Duplicate plan id")
        check(isinstance(keys, list) and len(keys) <= 3 and (keys or name in rows)
              and all(k in signals for k in keys), "Choose up to 3 known topics per item")
        if keys:
            check(any(signals[k]["files"] >= 2 for k in keys),
                  "Learning requires a recurring topic in at least two source files")
        else:
            check(name in failures, "Feedback revision requires the same issue in two sessions")
        todo.append(dict(id=name, goal=clean(obj["goal"]), topics=keys))
    plan = dict(base=digest(snapshot(rows)), items=todo)
    store(PLAN, plan)
    return status(plan)


def status(plan):
    pending = [i["id"] for i in plan["items"] if "row" not in i and "skip" not in i]
    return dict(total=len(plan["items"]), remaining=len(pending), next=pending[:1],
                skipped=sum("skip" in i for i in plan["items"]))


def current(plan):
    check(plan, "No open plan")
    pending = status(plan)["next"]
    check(pending, "All items processed. Run publish")
    return next(i for i in plan["items"] if i["id"] == pending[0])


def feedback(rows, data):
    name = slug(data["id"])
    check(name in rows, "Unknown id")
    result = data["result"]
    check(result in ("hit", "miss", "wrong", "failed"), "Unknown result")
    event = dict(id=name, version=digest(encode(rows[name])), result=result)
    session = os.getenv("CODEX_THREAD_ID") or os.getenv("CLAUDE_CODE_SESSION_ID") or data.get("session")
    if session:
        check(isinstance(session, str) and session.strip(), "Invalid session identifier")
        event["source"] = digest(session.strip())
    if result in ("wrong", "miss"):
        term = terms([data["term"]], 1)[0]
        query = normalize(clean(data["probe"], 40))
        check(matches(query, term), "Probe must contain the proposed term")
        hits = Router(rows).route(query)
        check(name in hits if result == "wrong" else hits[:1] != [name],
              "Feedback contradicts current routing")
        event.update(term=term, probe=query)
    elif result == "failed":
        event["reason"] = clean(data["reason"])
        event["issue"] = normalize(clean(data.get("issue", event["reason"]), 100))
    events = read(FEEDBACK, [])
    store(FEEDBACK, (events + [event])[-500:])
    return {"recorded": result, "attributed": "source" in event}


def observations(rows):
    """Count one observation per session and issue, scoped to the current revision."""
    groups = defaultdict(dict)
    issues = defaultdict(dict)
    for event in read(FEEDBACK, []):
        name = event["id"]
        source = event.get("source")
        if not source or name not in rows or event["version"] != digest(encode(rows[name])):
            continue
        if "probe" in event:
            groups[name, event["result"], event["term"]][source] = event["probe"]
        elif "reason" in event:
            issues[name, event["issue"]][source] = event["reason"]
    failed = defaultdict(list)
    for (name, issue), cases in issues.items():
        if len(cases) >= 2:
            failed[name].append(dict(issue=issue, sessions=len(cases),
                                     examples=list(cases.values())[-2:]))
    return groups, failed


def improve(rows):
    """One routing change per run. Require distinct probes and preserve prior checks."""
    groups, failed = observations(rows)
    rejected = []
    for (name, result, term), cases in groups.items():
        probes = set(cases.values())
        if len(probes) < 2 or name in failed:
            continue
        opposite = "wrong" if result == "miss" else "miss"
        if (name, opposite, term) in groups:
            rejected.append(name)
            continue
        field, polarity = ("keys", "yes") if result == "miss" else ("exclude", "no")
        row = rows[name]
        if term in row["keys"] + row["exclude"] or len(row[field]) >= (12 if field == "keys" else 8):
            rejected.append(name)
            continue
        candidate = dict(row, **{field: row[field] + [term]})
        trial = {**rows, name: candidate}
        router = Router(trial)
        hits = [router.route(q) for q in probes]
        if not all(r[:1] == [name] if polarity == "yes" else name not in r for r in hits):
            rejected.append(name)
            continue
        if evaluate(trial)["failures"]:
            rejected.append(name)
            continue
        body, cases = card(row)
        cases[polarity] = sorted(set(cases[polarity]) | probes)
        candidate["rev"] = digest(body + encode(cases))
        folder = card_dir(candidate)
        atomic(folder / "SKILL.md", body)
        store(folder / "checks.json", cases)
        result = activate(trial)
        # Retire these observations so rollback won't immediately reapply the same change.
        store(FEEDBACK, [e for e in read(FEEDBACK, [])
                         if not (e["id"] == name and e.get("term") == term)])
        return dict(result, adjusted=name, field=field, probes=len(probes))
    return dict(changed=False, review=[(k, v[0]) for k, v in list(failed.items())[:5]],
                blocked=rejected[:5])


def run(args):
    cmd = args.command
    if cmd == "route":
        rows = index()
        names = Router(rows).route(args.query)
        return [dict(id=k, summary=rows[k]["summary"]) for k in names]
    if cmd == "load":
        rows = index()
        check(args.id in rows, "Unknown id")
        return card(rows[args.id])[0]
    plan = read(PLAN)
    if cmd in ("scan", "plan", "improve", "rollback"):
        check(not plan, "Resume existing plan with next, publish or cancel")
    if cmd in ("scan", "sample"):
        check(1 <= args.limit <= 10000, "Choose 1–10000 files")
        if cmd == "sample":
            return collect(args.root, args.term, args.limit, args.topic, max(0, args.offset))
        signals = collect(args.root, args.term, args.limit)
        store(EVIDENCE, signals)
        return topics(signals, 0)
    if cmd == "topics":
        check(EVIDENCE.exists(), "Scan first")
        return topics(read(EVIDENCE), max(0, args.offset))
    rows = index()
    if cmd == "catalog":
        offset = max(0, args.offset)
        return dict(total=len(rows), items=[dict(id=k, summary=rows[k]["summary"])
                                          for k in sorted(rows)[offset:offset+8]])
    if cmd == "plan":
        return start(payload(), rows)
    if cmd == "next":
        if not plan or not status(plan)["next"]:
            return status(plan) if plan else {"plan": None}
        item = current(plan)
        signals = read(EVIDENCE, {"topics": {}})["topics"]
        name = item["id"]
        _, failures = observations(rows)
        return dict(item, progress=status(plan), existing=rows.get(name),
                    signals={k: signals[k] for k in item["topics"]}, failures=failures.get(name, [])[:1])
    if cmd in ("save", "skip"):
        item, data = current(plan), payload()
        check(item["id"] == data["id"], "Wrong item. Use next")
        if cmd == "save":
            row = make_card(data, rows.get(item["id"]))
            report = evaluate({row["id"]: row})
            check(not report["failures"], "Local route check failed " + encode(report["failures"]))
            item["row"] = row
            if "evidence" in data:
                item["evidence"] = clean(data["evidence"], 180)
        else:
            item["skip"] = clean(data["reason"])
        store(PLAN, plan)
        return status(plan)
    if cmd == "retry":
        check(plan, "No open plan")
        item = next((i for i in plan["items"] if i["id"] == args.id), None)
        check(item, "Id outside plan")
        for key in ("row", "skip", "evidence"):
            item.pop(key, None)
        store(PLAN, plan)
        return status(plan)
    if cmd in ("publish", "cancel"):
        check(plan, "No open plan")
        if cmd == "publish":
            check(not status(plan)["remaining"], "Pending items remain")
            updated = {**rows, **{i["id"]: i["row"] for i in plan["items"] if "row" in i}}
            check(plan["base"] == digest(snapshot(rows)) or rows == updated, "Index changed during plan")
            result = activate(updated)
        else:
            result = {"cancelled": True}
        store(HOME / "last-plan.json", dict(plan, result=result))
        PLAN.unlink()
        return result
    if cmd == "check":
        return evaluate(rows)
    if cmd == "feedback":
        return feedback(rows, payload())
    if cmd == "improve":
        return improve(rows)
    if cmd == "rollback":
        check(re.fullmatch("[0-9a-f]{24}", args.version), "Invalid snapshot id")
        path = HOME / "history" / (args.version + ".jsonl")
        check(path.is_file() and digest(path.read_text("utf-8")) == args.version, "Invalid snapshot")
        return activate(index(path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("scan", "sample"):
        scan = sub.add_parser(cmd)
        scan.add_argument("--root", type=Path, action="append", default=[])
        scan.add_argument("--term", action="append", default=[])
        scan.add_argument("--limit", type=int, default=200)
        if cmd == "sample":
            scan.add_argument("topic")
            scan.add_argument("--offset", type=int, default=0)
    for cmd in ("topics", "catalog"):
        sub.add_parser(cmd).add_argument("--offset", type=int, default=0)
    sub.add_parser("route").add_argument("query")
    for cmd in ("load", "retry"):
        sub.add_parser(cmd).add_argument("id")
    sub.add_parser("rollback").add_argument("version")
    for cmd in ("plan", "next", "save", "skip", "publish", "cancel", "check", "feedback", "improve"):
        sub.add_parser(cmd)
    args = parser.parse_args()
    if args.command in ("next", "topics", "route", "load", "check", "sample", "catalog"):
        result = run(args)
    else:
        with writer():
            result = run(args)
    print(result if isinstance(result, str) else encode(result))
    if args.command == "check" and result["failures"]:
        return 1
    return 0


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
        print(encode({"error": str(exc)[:600]}), file=sys.stderr)
        sys.exit(2)
