"""Local store. Only the short JSONL index is read during retrieval."""
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata

HOME = Path(os.environ.get("EVOLVING_SKILLS_HOME", Path.home() / ".evolving-skills")).expanduser()
INDEX = HOME / "index.jsonl"
PLAN = HOME / "plan.json"
EVIDENCE = HOME / "signals.json"
FEEDBACK = HOME / "feedback.json"
SLUG = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
SENSITIVE = re.compile(
    r"(?i)https?://|[A-Z]:[\\/]|/(?:home|Users|mnt|tmp)/|[\w.+-]+@[\w.-]+\.\w+|"
    r"(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-)[\w-]{8,}|-----BEGIN|"
    r"(?:token|password|secret|api[_-]?key)\s*[:=]|bearer\s+\S+|[\w-]{48,}", re.ASCII)


def check(ok, why):
    if not ok:
        raise ValueError(why)


def clean(s, limit=100):
    check(isinstance(s, str) and 1 <= len(s.strip()) <= limit and s.isprintable(),
          f"Expected 1–{limit} printable characters on one line")
    check(not SENSITIVE.search(s), "Possible private value or path, generalize it first")
    return s.strip()


def slug(s):
    check(isinstance(s, str) and 2 <= len(s) <= 48 and SLUG.fullmatch(s), "Invalid skill id")
    return s


def normalize(s):
    return unicodedata.normalize("NFKC", s).casefold().strip()


def terms(items, minimum=0, maximum=12):
    check(isinstance(items, list), "Expected an array of phrases")
    words = list(dict.fromkeys(normalize(clean(s, 40)) for s in items))
    check(minimum <= len(words) <= maximum and all(len(w) >= 2 for w in words),
          f"Expected {minimum}–{maximum} distinct phrases with at least 2 characters")
    return words


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def read(path, default=None):
    return json.loads(path.read_text("utf-8")) if path.exists() else default


def atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    out = tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent,
                                      delete=False)
    temp = Path(out.name)
    try:
        with out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def store(path, data):
    atomic(path, encode(data) + "\n")


def snapshot(rows):
    return "".join(encode(rows[key]) + "\n" for key in sorted(rows))


def index(path=INDEX):
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as src:
        rows = [json.loads(line) for line in src]
    result = {slug(row["id"]): row for row in rows}
    check(len(rows) == len(result), "Duplicate id in index")
    return result


def card_dir(row):
    check(re.fullmatch("[0-9a-f]{24}", row["rev"]), "Bad revision")
    return HOME / "cards" / slug(row["id"]) / row["rev"]


def card(row):
    folder = card_dir(row)
    body = (folder / "SKILL.md").read_text("utf-8")
    tests = read(folder / "checks.json")
    check(digest(body + encode(tests)) == row["rev"], "Modified or missing card. Restore its version")
    return body, tests


def make_card(data, old=None, merged=None):
    name = slug(data["id"])
    summary = clean(data["summary"], 100)
    keys = terms(data["keys"], 1)
    exclude = terms(data.get("exclude", []), 0, 8)
    check(not set(keys) & set(exclude), "Conflicting triggers")
    body = f"---\nname: {name}\ndescription: {json.dumps(summary, ensure_ascii=False)}\n---\n"
    if "body" in data:
        text = data["body"]
        check(isinstance(text, str) and text.strip(), "Expected a nonempty skill body")
        lines = [clean(line, 1600) if line.strip() else "" for line in text.strip().splitlines()]
        body += "\n" + "\n".join(lines) + "\n"
    else:
        # Older plans can still submit structured steps.
        for field, label, minimum in [("steps", "操作", 2), ("verify", "验收", 1), ("limits", "边界", 1)]:
            lines = data[field]
            check(isinstance(lines, list) and minimum <= len(lines) <= 6, f"Invalid {field}")
            body += f"\n## {label}\n" + "".join(f"- {clean(s, 180)}\n" for s in lines)
    check(len(body) <= 1600, "Card exceeds 1600 characters. Narrow its scope")
    tests = {"yes": terms(data.get("yes", []), 0 if old else 2, 5),
             "no": terms(data.get("no", []), 0 if old else 1, 5)}
    if old:
        for source in [old, merged] if merged else [old]:
            previous = card(source)[1]
            for polarity in tests:
                tests[polarity] = sorted(set(tests[polarity]) | set(previous[polarity]))
        check(clean(data.get("evidence", ""), 180), "Provide task-level verification evidence")
    rev = digest(body + encode(tests))
    row = dict(id=name, summary=summary, keys=keys, exclude=exclude, rev=rev)
    folder = card_dir(row)
    atomic(folder / "SKILL.md", body)
    store(folder / "checks.json", tests)
    return row


def matches(text, key):
    left = r"(?<![a-z0-9])" if key[0].isascii() and key[0].isalnum() else ""
    right = r"(?![a-z0-9])" if key[-1].isascii() and key[-1].isalnum() else ""
    return re.search(left + re.escape(key) + right, text) is not None


def tokens(s):
    # Anchor each phrase on one Latin word or CJK character. Verify full matches later.
    return re.findall(r"[a-z0-9]+|[^\sa-z0-9]", s)


class Router:
    def __init__(self, rows):
        self.rows = rows
        self.postings = defaultdict(set)
        self.frequency = Counter(k for row in rows.values() for k in row["keys"])
        for name, row in rows.items():
            for word in row["keys"]:
                self.postings[tokens(word)[0]].add(name)

    def route(self, query):
        text = normalize(query[:512])
        candidates = set()
        for token in tokens(text):
            candidates.update(self.postings.get(token, ()))
        ranked = []
        for name in candidates:
            row = self.rows[name]
            if any(matches(text, k) for k in row["exclude"]):
                continue
            score = sum((1 + min(len(k), 12)) / self.frequency[k]
                        for k in row["keys"] if matches(text, k))
            if score:
                ranked.append((-score, name))
        return [key for _, key in sorted(ranked)[:3]]


def evaluate(rows):
    router = Router(rows)
    failures, total = [], 0
    for name, row in rows.items():
        _, tests = card(row)
        for polarity, queries in tests.items():
            for query in queries:
                total += 1
                hits = router.route(query)
                passed = hits[:1] == [name] if polarity == "yes" else name not in hits
                if not passed and len(failures) < 3:
                    failures.append(dict(id=name, expected=polarity, query=query, got=hits))
    return {"cases": total, "failures": failures}


def activate(rows):
    results = evaluate(rows)
    check(not results["failures"], "Route regression " + encode(results["failures"]))
    before, after = snapshot(index()), snapshot(rows)
    if before != after:
        atomic(HOME / "history" / (digest(before) + ".jsonl"), before)
        atomic(INDEX, after)
    return dict(count=len(rows), cases=results["cases"], changed=before != after,
                version=digest(after), rollback=digest(before))
