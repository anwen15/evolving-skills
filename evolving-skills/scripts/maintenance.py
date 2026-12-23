"""Bounded maintenance hints and reversible edits to the active index."""
from collections import Counter, defaultdict
import re

from library import (FEEDBACK, HOME, Router, activate, card, check, clean, digest,
                     encode, index, make_card, normalize, read, slug, snapshot, store)


def current_events(rows):
    for event in read(FEEDBACK, []):
        name = event["id"]
        if (event.get("source") and name in rows
                and event["version"] == digest(encode(rows[name]))):
            yield event


def reviews(rows, events=None):
    """Only independent observations since the latest demonstrated benefit count."""
    signals = defaultdict(dict)
    for event in (current_events(rows) if events is None else events):
        name = event["id"]
        if event["result"] == "hit":
            signals.pop(name, None)
        elif event["result"] in ("obsolete", "redundant"):
            signals[name][event["source"]] = event
    return signals


def audit(rows, offset=0, *, flagged_only=False):
    # Read card text locally, expose just three summaries and reasons per page.
    signals = reviews(rows)
    seen, candidates = {}, []
    for name, row in sorted(rows.items()):
        body, _ = card(row)
        text = body.split("\n---\n", 1)[1].strip()
        lines = [normalize(s.lstrip("- ")) for s in text.splitlines()
                 if s.strip() and not s.startswith("#")]
        flags = []
        if len(lines) > len(set(lines)):
            flags.append("repeated-line")
        if re.search(r"\b(?:v?\d+\.\d+(?:\.\d+)?|20\d\d[-/]\d{1,2})\b", text, re.ASCII):
            flags.append("version-specific")
        if len(body) > 800:
            flags.append("long")
        # One representative per shared feature avoids all-pairs comparisons.
        features = [("body", normalize(text)), ("summary", normalize(row["summary"]))]
        features += [("key", k) for k in row["keys"]]
        features += [("line", s) for s in set(lines) if len(s) >= 12]
        overlap = Counter()
        for feature in features:
            peer = seen.setdefault(feature, name)
            if peer != name:
                overlap[peer] += 3 if feature[0] in ("body", "summary") else 1
        item = dict(id=name, summary=row["summary"], chars=len(body), flags=flags)
        if overlap:
            item["compare"] = min(overlap, key=lambda k: (-overlap[k], k))
        feedback = list(signals.get(name, {}).values())
        if feedback:
            item["feedback"] = dict(Counter(e["result"] for e in feedback))
            item["examples"] = [e["reason"] for e in feedback[-2:]]
        score = 5 * min(len(feedback), 2) + len(flags) + max(overlap.values(), default=0)
        if score or not flagged_only:
            candidates.append((-score, -len(body), name, item))
    page = sorted(candidates)[offset:offset+3]
    return dict(version=digest(snapshot(rows)), total=len(rows),
                items=[x[-1] for x in page], more=offset+len(page) < len(rows))


def maintain(rows, data, *, events=None):
    """Apply one agent-verified edit. Preserve the previous index for rollback."""
    action, name = data["action"], slug(data["id"])
    check(action in ("trim", "merge", "retire"), "Expected trim, merge or retire")
    check(data["version"] == digest(snapshot(rows)), "Stale audit. Run audit again")
    check(name in rows, "Unknown skill")
    evidence = data["evidence"]
    check(isinstance(evidence, list) and len(evidence) == 2, "Provide two task comparisons")
    evidence = [clean(s, 180) for s in evidence]
    check(normalize(evidence[0]) != normalize(evidence[1]), "Use two different cases")
    old = rows[name]
    body, tests = card(old)
    before, after = len(body), 0
    trial = rows.copy()
    if action == "retire":
        votes = Counter(e["result"] for e in reviews(rows, events)[name].values())
        check(max(votes.values(), default=0) >= 2, "Retirement needs matching evidence from two sessions")
        del trial[name]
        router = Router(trial)
        check(not any(router.route(q) for q in tests["yes"]),
              "Other skills would take over retired requests. Review a merge or narrow their scope")
    else:
        other = None
        keys, exclude = old["keys"], old["exclude"]
        if action == "merge":
            source = slug(data["from"])
            check(source in rows and source != name, "Choose a different active source")
            other = trial.pop(source)
            before += len(card(other)[0])
            keys = keys + other["keys"]
            exclude = exclude + other["exclude"]
        spec = dict(id=name, summary=data.get("summary", old["summary"]), body=data["body"],
                    keys=data.get("keys", keys), exclude=data.get("exclude", exclude),
                    evidence=evidence[0], yes=data.get("yes", []), no=data.get("no", []))
        trial[name] = make_card(spec, old, other)
        after = len(card(trial[name])[0])
        check(after < before, "Maintenance must reduce total active text")
    result = activate(trial)
    record = dict(action=action, id=name, evidence=evidence, saved_chars=before-after, **result)
    if action == "merge":
        record["from"] = source
    elif action == "retire" and events is None:
        # A restored revision needs fresh observations before it can retire again.
        store(FEEDBACK, [event for event in read(FEEDBACK, [])
                         if not (event["id"] == name and event["version"] == digest(encode(old))
                                 and event["result"] in ("obsolete", "redundant"))])
    journal = result["rollback"] + "-" + result["version"] + ".maintenance.json"
    store(HOME / "history" / journal, record)
    return result | dict(action=action, id=name, saved_chars=before-after)


def archived(version):
    check(re.fullmatch("[0-9a-f]{24}", version), "Invalid snapshot id")
    path = HOME / "history" / (version + ".jsonl")
    check(path.is_file() and digest(path.read_text("utf-8")) == version, "Invalid snapshot")
    return index(path)


def restore(rows, name, version):
    """Recover a single archived skill without reverting unrelated later revisions."""
    check(slug(name) not in rows, "Skill already active")
    old = archived(version)
    check(name in old, "Skill absent in this snapshot")
    return activate({**rows, name: old[name]})
