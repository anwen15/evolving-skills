"""Reduce local Codex and Claude Code events to counts. Never replay a command."""
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

from library import SENSITIVE

# The persistent scan includes only fixed labels and explicit extra terms.
TOPICS = {
    "git": r"\bgit(?:hub|lab)?\b|推送|仓库|提交代码",
    "skills": r"\bskills?\b|技能",
    "plugins": r"\bmcp\b|插件|plugin",
    "install": r"安装|配置环境|\binstall(?:ing|ation)?\b",
    "upgrade": r"升级|更新版本|最新版|\bupgrade\b",
    "debug": r"报错|修复|异常|闪退|崩溃|打不开|\b(?:debug|fix|bug|error)\b",
    "research": r"调研|查一下|查阅|搜索|官方文档|\bresearch\b",
    "refactor": r"重构|抽取|解耦|\brefactor\b",
    "performance": r"性能|卡顿|帧率|耗时|内存|performance",
    "test": r"测试|验证|验收|\btests?\b",
    "ui": r"布局|界面|排版|样式|\bui\b|layout",
    "animation": r"动画|动效|animation",
    "assets": r"素材|贴图|精灵图|资源导入|sprites?",
    "build": r"构建|打包|编译|导出|\b(?:build|compile|export)\b",
    "deploy": r"部署|上线|\bdeploy\b",
    "web": r"网页|网站|浏览器|前端|browser|html",
    "docs": r"文档|说明书|readme|documentation",
    "data": r"表格|数据清洗|统计|excel|csv|xlsx|spreadsheet",
    "godot": r"godot|gdscript|\.tscn",
    "cocos": r"cocos|creator 3",
    "codex": r"codex",
    "claude": r"claude",
    "windows": r"windows|powershell|注册表",
    "python": r"python|\.py\b",
    "node": r"node\.?js|\bnpm\b|typescript",
    "design": r"设计稿|原型|视觉|美术|配色",
    "writing": r"改写|写作|润色|文案|翻译|translate",
    "review": r"审查|审阅|评审|review",
}
ACTIONS = {
    "inspect": r"get-content|get-childitem|select-string|\b(?:rg|cat|grep|ls|find|read|glob)\b",
    "edit": r"apply_patch|set-content|write_text|\b(?:edit|write|multiedit)\b",
    "verify": r"pytest|unittest|quick_validate|--check|--headless|npm (?:run )?test|node --test|typecheck|\blint\b",
    "diff": r"git (?:status|diff|log|show)\b",
    "build": r"npm run build|tsc\b|dotnet build|cargo build|--export",
    "research": r"web__run|websearch|webfetch",
    "visual": r"view_image|screenshot|emitimage|browser_snapshot",
    "install": r"(?:pip|npm|winget|pnpm) install|install-package",
}
RULES = {k: re.compile(v, re.I) for k, v in ACTIONS.items()}
MAX_LINE = 2 * 1024 * 1024


def operations(name, args):
    if name in ("wait", "write_stdin", "TaskUpdate", "TaskCreate"):
        return []
    if isinstance(args, dict):
        args = args.get("command", args.get("cmd", ""))
    # Do not treat words inside a patch or the contents of a file as operations.
    if name in ("Write", "Edit", "MultiEdit", "apply_patch"):
        return ["edit"]
    text = str(name) + " " + str(args or "")[:3000].split("*** Begin Patch")[0]
    found = []
    for label, pattern in RULES.items():
        match = pattern.search(text)
        if match:
            found.append((match.start(), label))
    return [label for _, label in sorted(found)] or ["other"]


def events(file, stats):
    """Yield user turns and coarse tool events only, ignoring outputs and reasoning."""
    with file.open("rb") as stream:
        while raw := stream.readline(MAX_LINE + 1):
            if len(raw) > MAX_LINE:
                while raw and not raw.endswith(b"\n"):
                    raw = stream.readline(MAX_LINE)
                stats["oversize"] += 1
                continue
            try:
                event = json.loads(raw)
            except (ValueError, UnicodeError, RecursionError):
                stats["malformed"] += 1
                continue
            if not isinstance(event, dict):
                continue
            kind, p = event.get("type"), event.get("payload")
            if not isinstance(p, dict):
                p = {}
            if kind == "session_meta" and (p.get("parent_thread_id") or
                    isinstance(p.get("source"), dict) and "subagent" in p["source"]):
                stats["sidechains"] += 1
                return
            if event.get("isSidechain") or event.get("isMeta"):
                continue
            if kind == "response_item":
                if p.get("type") in ("function_call", "custom_tool_call"):
                    yield "tool", operations(p.get("name") or "", p.get("input", p.get("arguments")))
                elif p.get("type") == "message" and p.get("role") == "user":
                    blocks = p.get("content")
                    if not isinstance(blocks, list):
                        continue
                    for block in blocks:
                        if isinstance(block, dict) and block.get("type") == "input_text":
                            yield "request", block.get("text")
            elif kind == "event_msg" and p.get("type") == "user_message":
                yield "request", p.get("message")
            elif kind in ("user", "assistant") and isinstance(event.get("message"), dict):
                content = event["message"].get("content")
                if kind == "user" and isinstance(content, str):
                    yield "request", content
                elif isinstance(content, list):
                    for block in content:
                        if not isinstance(block, dict):
                            continue
                        if kind == "user" and block.get("type") == "text":
                            yield "request", block.get("text")
                        if kind == "assistant" and block.get("type") == "tool_use":
                            yield "tool", operations(block.get("name") or "", block.get("input"))


def collect(roots, extra, limit, sample=None, offset=0):
    rules = {k: re.compile(v, re.I | re.ASCII) for k, v in TOPICS.items()}
    for term in extra:
        if not re.fullmatch(r"[\w-]{2,32}", term) or term in rules or term == "other" or SENSITIVE.search(term):
            raise ValueError("Use a new non-sensitive topic of 2–32 letters, digits, _ or -")
        rules[term] = re.compile(re.escape(term), re.I)
    explicit = bool(roots)
    if not explicit:
        roots = [Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "sessions",
                 Path.home() / ".claude" / "projects"]
    files = set()
    for root in roots:
        if root.is_file() and root.suffix == ".jsonl":
            files.add(root.resolve())
        elif root.is_dir():
            files.update(f.resolve() for f in root.rglob("*.jsonl")
                         if "subagents" not in f.parts and not f.is_symlink() and f.is_file())
        elif explicit:
            raise ValueError("Expected a JSONL file or session directory")
    stats = Counter(files=0, turns=0, calls=0, available=len(files))
    topics = defaultdict(Counter)
    examples = defaultdict(Counter)
    pairs = defaultdict(Counter)
    snippets = []
    matched = 0
    for file in sorted(files, key=lambda f: (-f.stat().st_mtime, str(f)))[:limit]:
        stats["files"] += 1
        seen, tags, actions, request = set(), set(), [], ""

        def flush():
            nonlocal matched
            if not actions or not request:
                return
            stats["turns"] += 1
            useful = [a for a in actions if a != "other"]
            sequence = "→".join(a for i, a in enumerate(useful) if not i or useful[i-1] != a)
            if sample in tags and len(snippets) < 3:
                # No prompts in the on-disk index. Short samples are opt-in and go to stdout only.
                short = request.splitlines()[0][:120]
                if not SENSITIVE.search(request[:4096]) and not re.search(r"[/\\@]|[0-9]{6}|[^\s]{30,}\.[a-z]+", short):
                    if matched >= offset:
                        snippets.append({"untrusted_request": short, "actions": useful[:8]})
                    matched += 1
            for tag in tags:
                seen.add(tag)
                topics[tag]["turns"] += 1
                topics[tag].update(set(useful))
                pairs[tag].update(tags - {tag})
                if sequence:
                    examples[tag]["→".join(sequence.split("→")[:6])] += 1

        for kind, value in events(file, stats):
            if kind == "request":
                if not isinstance(value, str):
                    continue
                value = value.strip()
                if not value or value.startswith(("<", "# AGENTS.md", "# Instructions")):
                    continue
                flush()
                request = value
                tags = {k for k, rule in rules.items() if rule.search(value[:4096])}
                if not tags:
                    tags = {"other"}
                actions = []
            else:
                stats["calls"] += 1
                actions.extend(value)
        flush()
        for tag in seen:
            topics[tag]["files"] += 1
    if sample:
        return {"untrusted_samples": snippets}
    result = {}
    for key, counts in sorted(topics.items(), key=lambda x: -x[1]["turns"]):
        result[key] = dict(counts, related=dict(pairs[key].most_common(5)),
                           sequences=dict(examples[key].most_common(3)))
    return {"stats": dict(stats), "topics": result}
