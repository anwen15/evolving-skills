"""Bounded, single-agent skill work queue. All JSON input is read from stdin."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import batches
from history import collect
from background import completed_signal, propose
from maintenance import archived, audit, current_events, maintain, restore
from library import (
    HOME, PLAN, FEEDBACK, EVIDENCE, Router, activate, card, card_dir, check, clean,
    digest, encode, evaluate, index, make_card, matches, normalize, read, slug,
    snapshot, store, atomic, terms,
)


@contextmanager
def writer(wait=False):
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (HOME / "write.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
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
        item = dict(id=name, goal=clean(obj["goal"]), topics=keys)
        if keys:
            check(any(signals[k]["files"] >= 2 for k in keys),
                  "Learning requires a recurring topic in at least two source files")
        else:
            job = read(job_file(name), {})
            ready = (job.get("state") in ("review", "deferred") and job["result"] == "failed"
                     and job["version"] == digest(encode(rows[name]))
                     and batches.location(name, job["ticket"]) is not None)
            check(name in failures or ready, "Need repeated feedback or a sealed batch")
            if ready:
                item["ticket"] = job["ticket"]
        todo.append(item)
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
    check(result in ("hit", "miss", "wrong", "failed", "obsolete", "redundant"), "Unknown result")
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
    elif result in ("failed", "obsolete", "redundant"):
        event["reason"] = clean(data["reason"])
    if result == "failed":
        event["issue"] = normalize(clean(data.get("issue", event["reason"]), 100))
    events = read(FEEDBACK, [])
    store(FEEDBACK, (events + [event])[-500:])
    return {"recorded": result, "attributed": "source" in event}


def observations(rows, events=None):
    """Count one observation per session and issue, scoped to the current revision."""
    groups = defaultdict(dict)
    issues = defaultdict(dict)
    for event in (current_events(rows) if events is None else events):
        name = event["id"]
        source = event["source"]
        if "probe" in event:
            groups[name, event["result"], event["term"]][source] = event["probe"]
        elif event["result"] == "failed":
            issues[name, event["issue"]][source] = event["reason"]
    failed = defaultdict(list)
    for (name, issue), cases in issues.items():
        if len(cases) >= 2:
            failed[name].append(dict(issue=issue, sessions=len(cases),
                                     examples=list(cases.values())[-2:]))
    return groups, failed


def improve(rows, target=None, events=None):
    """One routing change per run. Require distinct probes and preserve prior checks."""
    groups, failed = observations(rows, events)
    rejected = []
    for (name, result, term), cases in groups.items():
        if target and (name, result, term) != target:
            continue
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
        if events is None:
            store(FEEDBACK, [e for e in read(FEEDBACK, [])
                             if not (e["id"] == name and e.get("term") == term)])
        return dict(result, adjusted=name, field=field, probes=len(probes))
    result = dict(changed=False, review=[(k, v[0]) for k, v in list(failed.items())[:5]],
                  blocked=rejected[:5])
    if not target and not failed and not rejected:
        result["audit"] = audit(rows, flagged_only=True)
    return result


def job_file(name):
    return HOME / "jobs" / (slug(name) + ".json")


def record_signal(data, *, source=None):
    """Foreground: count short updates, without reading the index, history or old text."""
    session = source or os.getenv("CODEX_THREAD_ID") or os.getenv("CLAUDE_CODE_SESSION_ID") or data.get("session")
    if not isinstance(session, str) or not session.strip():
        return {"state": "unattributed"}
    job = batches.enqueue(data, session.strip())
    if job["state"] not in ("queued", "review"):
        return job
    if PLAN.exists():
        job["state"] = "deferred"
    store(job_file(job["id"]), job)
    return job


def finish_batch(job):
    folder = batches.location(job["id"], job["ticket"])
    if folder:
        batches.discard(folder)


def launch(job):
    kwargs = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
              if os.name == "nt" else {"start_new_session": True})
    try:
        command = "_review" if job["state"] == "starting" else "_apply"
        subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), command,
                          job["id"], job["ticket"]], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
    except OSError:
        # The feedback is already durable. A later maintenance pass can retry it.
        job["state"] = "deferred"
        with writer():
            path = job_file(job["id"])
            if read(path, {}).get("ticket") == job["ticket"]:
                store(path, job)


def after(data, *, codex=False, source=None):
    check(not os.getenv("EVOLVING_SKILLS_REVIEWER"), "Nested review disabled")
    check(data.get("delivered") is True, "Deliver the task conclusion first")
    corrections = data.get("corrections", 0)
    if data["result"] == "hit" or type(corrections) is not int or corrections < 2:
        return {"state": "skip"}
    with writer():
        job = record_signal(data, source=source)
        if codex and job["state"] == "review":
            job["state"] = "starting"
            store(job_file(job["id"]), job)
    if job["state"] in ("queued", "starting"):
        launch(job)
    return job


def review_job(name, ticket):
    path = job_file(name)

    def save(state, **fields):
        job.update(state=state, **fields)
        store(path, job)
        if state not in ("running", "deferred"):
            finish_batch(job)
        return job

    def started(thread):
        with writer(wait=True):
            if read(path, {}).get("ticket") == ticket:
                save("running", thread=thread)

    with writer(wait=True):
        job = read(path, {})
        if job.get("ticket") != ticket or job.get("state") != "starting":
            return {"state": "superseded"}
        rows = index()
        old = rows.get(name)
        if not old or job["version"] != digest(encode(old)):
            return save("stale")
        if PLAN.exists():
            return save("deferred")
        if not batches.location(name, ticket):
            return save("expired")
        try:
            events = batches.contents(job)
        except (OSError, ValueError, KeyError, TypeError):
            save("failed")
            raise
        save("running")
    try:
        examples = [e["reason"] for e in events]
        # Do not hold the library writer lock while a separate model works.
        proposal = propose(job, old, examples, started)
        with writer(wait=True):
            if read(path, {}).get("ticket") != ticket:
                return {"state": "superseded"}
            rows = index()
            if rows.get(name) != old:
                return save("stale")
            batches.sweep()
            if not batches.location(name, ticket):
                return save("expired")
            if PLAN.exists():
                return save("deferred")
            action = proposal["action"]
            if action == "keep":
                return save("unchanged")
            evidence = proposal["evidence"]
            if action == "revise" and job["result"] == "failed":
                spec = dict(old, body=proposal["body"], evidence=evidence)
                new = make_card(spec, old)
                outcome = activate({**rows, name: new})
            elif action == "retire" and job["result"] in ("obsolete", "redundant"):
                outcome = maintain(rows, dict(action=action, id=name, evidence=evidence,
                                              version=digest(snapshot(rows))), events=events)
            else:
                raise ValueError("Unexpected review action")
            return save("applied" if outcome["changed"] else "unchanged",
                        rollback=outcome["rollback"], cases=outcome["cases"], evidence=evidence)
    except (OSError, KeyError, TypeError, ValueError, AttributeError, subprocess.SubprocessError) as exc:
        with writer(wait=True):
            if read(path, {}).get("ticket") == ticket:
                save("failed", error=type(exc).__name__)
        raise


def apply_job(name, ticket):
    path = job_file(name)
    job = read(path, {})
    if job.get("ticket") != ticket or job.get("state") != "queued":
        return {"state": "superseded"}
    try:
        rows = index()
        if PLAN.exists():
            job["state"] = "deferred"
        elif name not in rows or job["version"] != digest(encode(rows[name])):
            job["state"] = "stale"
        else:
            events = batches.contents(job)
            group = (name, job["result"], events[0]["term"])
            router = Router(rows)
            hits = [router.route(event["probe"]) for event in events]
            valid = all(name in r if job["result"] == "wrong" else r[:1] != [name] for r in hits)
            outcome = improve(rows, group, events) if valid else {"changed": False}
            job["state"] = "applied" if outcome["changed"] else "unchanged"
            if outcome["changed"]:
                job["rollback"] = outcome["rollback"]
    except (OSError, ValueError, KeyError, TypeError):
        job["state"] = "failed"
        store(path, job)
        finish_batch(job)
        raise
    store(path, job)
    if job["state"] != "deferred":
        finish_batch(job)
    return job


def run(args):
    cmd = args.command
    if cmd == "job":
        job = read(job_file(args.id), {"state": "none"})
        if job["state"] in ("review", "deferred", "starting", "queued", "running"):
            if not batches.location(args.id, job["ticket"]):
                return {"state": "expired"}
            row = index().get(args.id)
            if not row or digest(encode(row)) != job["version"]:
                return {"state": "stale"}
        return job
    if cmd == "_apply":
        return apply_job(args.id, args.ticket)
    if cmd == "route":
        rows = index()
        names = Router(rows).route(args.query)
        return [dict(id=k, summary=rows[k]["summary"], version=digest(encode(rows[k]))) for k in names]
    if cmd == "load":
        rows = index()
        check(args.id in rows, "Unknown id")
        return card(rows[args.id])[0]
    plan = read(PLAN)
    if cmd in ("scan", "plan", "improve", "rollback", "maintain", "restore"):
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
    if cmd == "audit":
        return audit(rows, max(0, args.offset))
    if cmd == "maintain":
        return maintain(rows, payload())
    if cmd == "restore":
        return restore(rows, args.id, args.version)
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
        name = item["id"]
        if "ticket" in item:
            if not batches.location(name, item["ticket"]):
                return dict(id=name, state="expired", progress=status(plan))
            updates = batches.contents(dict(id=name, ticket=item["ticket"], version=digest(encode(rows[name]))))
            return dict(item, progress=status(plan), existing=rows[name], briefs=[e["reason"] for e in updates])
        signals = read(EVIDENCE, {"topics": {}})["topics"]
        _, failures = observations(rows)
        return dict(item, progress=status(plan), existing=rows.get(name),
                    signals={k: signals[k] for k in item["topics"]}, failures=failures.get(name, [])[:1])
    if cmd in ("save", "skip"):
        item, data = current(plan), payload()
        check(item["id"] == data["id"], "Wrong item. Use next")
        if cmd == "save":
            check("ticket" not in item or batches.location(item["id"], item["ticket"]),
                  "Batch expired. Skip this item")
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
            for item in plan["items"]:
                if "ticket" in item and "row" in item:
                    check(batches.location(item["id"], item["ticket"]),
                          "Batch expired. Retry and skip " + item["id"])
            updated = {**rows, **{i["id"]: i["row"] for i in plan["items"] if "row" in i}}
            check(plan["base"] == digest(snapshot(rows)) or rows == updated, "Index changed during plan")
            result = activate(updated)
            for item in plan["items"]:
                if "ticket" not in item or "row" not in item:
                    continue
                path = job_file(item["id"])
                job = read(path, {})
                if job.get("ticket") == item["ticket"] and job.get("state") in ("review", "deferred"):
                    changed = job["version"] != digest(encode(item["row"]))
                    store(path, dict(job, state="applied" if changed else "unchanged",
                                     cases=result["cases"], rollback=plan["base"],
                                     evidence=item["evidence"]))
                    finish_batch(job)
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
        return activate(archived(args.version))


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
    for cmd in ("topics", "catalog", "audit"):
        sub.add_parser(cmd).add_argument("--offset", type=int, default=0)
    sub.add_parser("route").add_argument("query")
    sub.add_parser("after").add_argument("--codex", action="store_true")
    sub.add_parser("on-complete").add_argument("signal", type=Path)
    for command in ("_apply", "_review"):
        worker = sub.add_parser(command)
        worker.add_argument("id")
        worker.add_argument("ticket")
    for cmd in ("load", "retry", "job"):
        sub.add_parser(cmd).add_argument("id")
    sub.add_parser("rollback").add_argument("version")
    recover = sub.add_parser("restore")
    recover.add_argument("id")
    recover.add_argument("version")
    for cmd in ("plan", "next", "save", "skip", "publish", "cancel", "check", "feedback", "improve", "maintain"):
        sub.add_parser(cmd)
    args = parser.parse_args()
    if next(batches.expired(time.time_ns()), None):
        with writer():
            batches.sweep()
    if args.command == "after":
        result = after(payload(), codex=args.codex)
    elif args.command == "on-complete":
        data = completed_signal(sys.stdin, args.signal)
        result = after(data, codex=True, source=data["session"]) if data else {"state": "skip"}
    elif args.command == "_review":
        result = review_job(args.id, args.ticket)
    elif args.command in ("next", "topics", "route", "load", "check", "sample", "catalog", "audit", "job"):
        result = run(args)
    else:
        with writer(wait=args.command == "_apply"):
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
