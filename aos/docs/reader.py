"""Bounded, numbered excerpts from regular files inside document roots.

One pass produces plain data. Text and JSON render the same blocks.
Selectors: PATH, PATH:N-M, PATH:N-, PATH:/regex/ and PATH#heading-slug.
"""

import difflib
import hashlib
import os
import re
import shlex
import stat
import unicodedata
from bisect import bisect_left
from urllib.parse import unquote

from .roots import MARKDOWN, Refusal, Roots, check, inside, listing, missing

MAX_FILE = 2 * 1024 * 1024
MAX_SPECS = 64
LINE_CUT = 2000
NEXT_LIMIT = 50
# Room for the longest continuation line: marker, selector, unprocessed range.
TRAILER = 95
CUT = " … [line cut]"


class Selector:
    __slots__ = ("end", "fragment", "kind", "name", "raw", "rx", "start")

    def __init__(self, raw, name, kind, start=1, end=None, rx=None, fragment=None):
        self.raw, self.name, self.kind = raw, name, kind
        self.start, self.end, self.rx, self.fragment = start, end, rx, fragment


def parse(spec, outline=False):
    check(spec)
    if outline:
        return Selector(spec, parse(spec).name, "outline")
    name, mark, pattern = spec.partition(":/")
    if mark and pattern.endswith("/"):
        if not name or len(pattern) < 2:
            raise Refusal("invalid_selector", "write PATH:/regex/")
        try:
            return Selector(spec, name, "regex", rx=re.compile(pattern[:-1]))
        except (re.error, OverflowError, RecursionError):
            raise Refusal("invalid_selector", "the regex does not compile") from None
    span = re.fullmatch(r"(.+):(\d+)-(\d*)", spec)
    if span:
        start = int(span[2])
        end = int(span[3]) if span[3] else None
        if start < 1 or (end is not None and end < start):
            raise Refusal("invalid_range", "lines start at 1 and end at or after start")
        return Selector(spec, span[1], "range", start, end)
    name, mark, fragment = spec.rpartition("#")
    if mark and name and fragment:
        return Selector(spec, name, "heading", fragment=fragment)
    if not spec:
        raise Refusal("invalid_selector", "name a file")
    return Selector(spec, spec, "file")


def locate(roots, prefix, rest):
    root = roots.root(prefix[:-1])
    if not rest and not prefix:
        raise Refusal("invalid_selector", "name a file")
    if not rest or os.path.lexists(root / rest):
        sel = Selector(rest, rest, "file")
    else:
        sel = parse(rest)
    candidate = root / sel.name
    if any(p.casefold() == ".git" for p in candidate.parts[len(root.parts):]):
        raise Refusal("git_metadata", "Git metadata is not readable")
    path = inside(candidate.resolve(), root)
    if prefix in ("workspace:", "machine:"):
        if candidate != path or (path.exists() and not path.is_dir() and path.stat().st_nlink != 1):
            raise Refusal("outside_root")
    sel.name = prefix + sel.name
    return root, sel, path


class Document:
    """Whole file contents, split on newlines like grep and sed."""

    def __init__(self, path):
        self.path = str(path)
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
        try:
            fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError:
            raise Refusal("not_found", "no such file in the checkout") from None
        except OSError:
            raise Refusal("unreadable", "the file cannot be opened") from None
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise Refusal("not_regular", "read regular files only")
            if info.st_size > MAX_FILE:
                raise Refusal("too_large", "the file is over 2 MiB")
            with os.fdopen(fd, "rb", closefd=False) as stream:
                raw = stream.read(MAX_FILE + 1)
        except OSError:
            raise Refusal("unreadable", "the file cannot be read") from None
        finally:
            os.close(fd)
        if len(raw) > MAX_FILE:
            raise Refusal("too_large", "the file is over 2 MiB")
        if b"\0" in raw:
            raise Refusal("binary", "the file is binary")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise Refusal("not_utf8", "the file is not UTF-8") from None
        self.size = len(raw)
        self.revision = hashlib.sha256(raw).hexdigest()[:16]
        lines = text.split("\n")
        if lines[-1] == "":
            lines.pop()
        self.lines = [line.removesuffix("\r") for line in lines]
        self.total = len(self.lines)
        self._headings = None

    def markdown(self):
        return self.path.lower().endswith(MARKDOWN)

    def headings(self):
        if self._headings is None:
            self._headings = outline(self.lines)
        return self._headings


_FENCE = re.compile(r"[ \t]*(`{3,}|~{3,})(.*)")
_ATX = re.compile(r" {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*")
_CLOSING = re.compile(r"(?:^|[ \t]+)#+$")
_CODE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_REFERENCE = re.compile(r"\[([^\]]*)\]\[[^\]]*\]")
_STARS = re.compile(r"(\*{1,3})(\S(?:.*?\S)?)\1")
_SCORES = re.compile(r"(?<!\w)(_{1,3})(\S(?:.*?\S)?)\1(?!\w)")
_STRIKE = re.compile(r"(~~)(\S(?:.*?\S)?)\1")
_HOLD = re.compile("\ue000(\\d+)\ue001")


def slug(text):
    """Render the heading text, then keep letters, digits, hyphens and underscores."""
    held = []

    def hold(match):
        held.append(match[2].strip())
        return f"\ue000{len(held) - 1}\ue001"

    text = _CODE.sub(hold, text)
    for _ in range(3):
        text = _LINK.sub(r"\1", text)
        text = _REFERENCE.sub(r"\1", text)
    text = re.sub(r"<[^>]*>", "", text)
    text = re.sub(r"\\(.)", r"\1", text)
    for pattern in (_STARS, _SCORES, _STRIKE):
        text = pattern.sub(r"\2", text)
    text = _HOLD.sub(lambda m: held[int(m[1])], text)
    out = []
    for char in text.lower():
        if char in "-_" or unicodedata.category(char)[0] in "LNM":
            out.append(char)
        elif char.isspace():
            out.append("-")
    return "".join(out)


def outline(lines):
    """ATX headings outside fenced code, with document-order unique fragments."""
    headings, used = [], set()
    fence = None
    first = 0
    if lines and lines[0].strip() == "---":
        for number, line in enumerate(lines[1:], 2):
            if line.strip() in ("---", "..."):
                first = number
                break
    for number, line in enumerate(lines, 1):
        if number <= first:
            continue
        marker = _FENCE.fullmatch(line)
        if fence:
            if (
                marker
                and marker[1][0] == fence[0]
                and len(marker[1]) >= len(fence)
                and not marker[2].strip()
            ):
                fence = None
            continue
        if marker and not (marker[1][0] == "`" and "`" in marker[2]):
            fence = marker[1]
            continue
        found = _ATX.fullmatch(line)
        if not found:
            continue
        title = _CLOSING.sub("", found[2] or "").strip()
        base = slug(title)
        fragment = None
        if base:
            fragment, count = base, 0
            while fragment in used:
                count += 1
                fragment = f"{base}-{count}"
            used.add(fragment)
        headings.append(
            {
                "line": number,
                "level": len(found[1]),
                "title": title,
                "fragment": fragment,
            }
        )
    for index, item in enumerate(headings):
        end = len(lines)
        for later in headings[index + 1 :]:
            if later["level"] <= item["level"]:
                end = later["line"] - 1
                break
        item["end"] = end
    return headings


def windows(lines, rx, context):
    """Merged match windows, lazily, in document order."""
    first = last = None
    total = len(lines)
    for number, text in enumerate(lines, 1):
        if not rx.search(text):
            continue
        start, end = max(1, number - context), min(total, number + context)
        if last is not None and start <= last + 1:
            last = end
            continue
        if last is not None:
            yield first, last
        first, last = start, end
    if last is not None:
        yield first, last


def sections(sel, doc, context):
    """Requested inclusive line spans, in order, before overlap and budget."""
    total = doc.total
    if sel.kind == "file":
        return [(1, total)] if total else []
    if sel.kind == "range":
        if sel.start > total:
            raise Refusal("invalid_range", f"the file has {total} lines")
        return [(sel.start, min(sel.end, total) if sel.end else total)]
    if sel.kind == "regex":
        return list(windows(doc.lines, sel.rx, context))
    return [heading(sel, doc)]


def heading(sel, doc):
    if not doc.markdown():
        raise Refusal("unsupported_heading", "fragments need a Markdown file")
    decoded = unquote(sel.fragment)
    wanted = slug(decoded)
    fragments = []
    for item in doc.headings():
        fragment = item["fragment"]
        if fragment:
            fragments.append(fragment)
            if fragment in (sel.fragment, decoded) or (fragment == wanted == slug(item["title"])):
                sel.fragment = fragment
                return item["line"], item["end"]
    raise Refusal("heading_not_found", sel.fragment,
                  similar=[sel.name + "#" + f for f in difflib.get_close_matches(wanted, fragments, n=5)],
                  next="aos read --toc " + shlex.quote(sel.name))


def shorten(text, limit):
    return text if len(text) <= limit else "…" + text[-(limit - 1) :]


class Seen:
    """Merged line spans already shown for one file."""

    def __init__(self):
        self.spans = []
        self.clean = True

    def add(self, first, last):
        if first <= last:
            self.spans.append((first, last))
            self.clean = False

    def merge(self):
        if self.clean:
            return
        merged = []
        for first, last in sorted(self.spans):
            if merged and first <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(merged[-1][1], last))
            else:
                merged.append((first, last))
        self.spans, self.clean = merged, True

    def split(self, first, last):
        """Yield (start, end, shown) pieces covering first..last in order."""
        self.merge()
        at = first
        index = max(0, bisect_left(self.spans, (first, 0)) - 1)
        for start, end in self.spans[index:]:
            if end < at:
                continue
            if start > last:
                break
            if start > at:
                yield at, start - 1, False
                at = start
            stop = min(end, last)
            yield at, stop, True
            at = stop + 1
            if at > last:
                return
        if at <= last:
            yield at, last, False


def line_text(number, text):
    return f"{number} | {text}" if text else f"{number} |"


def outline_text(item):
    pad = "  " * (item["level"] - 1)
    text = f"{'#' * item['level']} {shorten(item['title'], 80)}".rstrip()
    tail = f"  -> {shlex.quote(item['selector'])}" if item["selector"] else ""
    return f"{item['line']} | {pad}{text}{tail}"


def excerpt_header(path, start, end, total):
    return f"==> {path} (lines {start}-{end} of {total})"


def rows(block):
    """Text rows for one block. Cost and output both come from here."""
    kind = block["type"]
    if kind == "changed":
        return [f"{block['original']} changed. Read it again: {block['next']}"]
    if kind == "error":
        result = [f"ERROR|{block['index']}|{block['code']}|{block['detail']}"]
        for key in ("tried", "searched", "similar", "known"):
            if value := block.get(key):
                if key == "similar":
                    value = shlex.join(value)
                elif key == "known":
                    value = " ".join(k + ":" for k in value)
                elif key == "searched" and block.get("prefix"):
                    value += f" ({block['prefix']})"
                result.append(f"  {key} {value}")
        if "next" in block:
            action = {"not_found": "list ", "heading_not_found": "outline "}.get(block["code"], "")
            result.append("  " + action + block["next"])
        return result
    path = block.get("path", "")
    if kind == "listing":
        result = [f"==> {block['selector']} {path} ({block['count']} entries)"]
        for entry in block["entries"]:
            name = entry["name"] + ("/" if entry["kind"] == "dir" else "")
            count = entry["lines"] if entry["lines"] is not None else "-"
            label = {"dir": "", "link": "link"}.get(entry["kind"], count)
            result.append(f"{name:18} {label:>5}  -> {shlex.quote(entry['selector'])}")
        if block["truncated"]:
            result.append(f"… {block['count'] - block['shown']} more entries not shown. "
                          f"List a subdirectory or open {path} with native tools.")
        return result
    if kind == "dirs":
        return [f"{d['prefix'] + ':':7}{d['path']} · {d['source'].replace('-', ' ')}"
                + ("" if d["exists"] else " · missing") for d in block["dirs"]] + ["List one: aos read pr:"]
    if kind == "aliases":
        aliases = block["aliases"]
        if not aliases:
            return [f"No aliases. Add docAliases to {block['project']}. "
                    "See aos read 'aos:setup.md#doc-directories-and-aliases'."]
        return [f"@{a['name']} -> {shlex.quote(a['target'])}" for a in aliases] + [
            "Read one: aos read @" + aliases[0]["name"]]
    if kind == "omitted":
        return [f"-- {path} lines {block['start']}-{block['end']} already shown"]
    if kind == "nomatch":
        return [f"==> {path} (no matches in {block['total']} lines)"]
    if kind == "outline":
        head = (
            f"==> {path} (outline, {block['count']} headings of {block['total']} lines)"
        )
        return [head, *(outline_text(h) for h in block["headings"])]
    if not block["lines"]:
        return [f"==> {path} (empty file)"]
    head = excerpt_header(path, block["start"], block["end"], block["total"])
    return [
        head,
        *(line_text(block["start"] + i, t) for i, t in enumerate(block["lines"])),
    ]


def trailer(data):
    mark = data.get("truncated")
    if not mark:
        return []
    part = (
        f"next={shlex.quote(mark['next'])}"
        if "next" in mark
        else f"resume={mark['resume']}"
    )
    text = f"TRUNCATED|{part}"
    left = data.get("unprocessed")
    if left:
        text += f"|unprocessed={left[0]}" + (
            f"-{left[1]}" if left[1] != left[0] else ""
        )
    if "command" in mark:
        return ["Still to read: " + ", ".join(mark["remaining"]),
                "Run: " + mark["command"], text]
    return [text]


def render(data, cap):
    out = [row for block in data["blocks"] for row in rows(block)]
    if "command" in (data.get("truncated") or {}):
        out.insert(0, "Cut: more to read. The last 3 lines show the command.")
    return "\n".join(out + trailer(data))


class Reader:
    """One invocation. Collect budgeted blocks and per-selector facts."""

    def __init__(self, root, specs, context, cap, toc=False, resume=None):
        self.specs, self.context, self.cap = specs, context, cap
        self.toc, self.resume = toc, resume
        self.roots = root if isinstance(root, Roots) else Roots(root)
        self.used = 0
        self.blocks = []
        self.mark = None
        self.left = None
        self.failed = False
        self.facts = []
        self.docs, self.seen = {}, {}

    def room(self):
        return self.cap - self.used

    def add(self, block):
        block.update(self.identity)
        self.blocks.append(block)
        self.used += sum(len(r) + 1 for r in rows(block))

    def cost(self, block):
        return sum(len(r) + 1 for r in rows(block))

    def stop(self, index, first, end, selector=None):
        """Name the first unread line. The cursor always names a later place."""
        if self.before and len(self.blocks) > self.before:
            # Leave a partial selector for a fresh page. Resume rebuilds Seen.
            block = self.blocks[self.before]
            first = block["start"]
            del self.blocks[self.before:]
        mark = {"index": index, "resume": f"{index}:{first}", "reason": "max_chars"}
        if selector:
            spot = f"{selector}:{first}-{end}"
            if len(shlex.quote(spot)) <= NEXT_LIMIT:
                mark["next"] = spot
        self.mark = mark
        if index < len(self.specs):
            self.left = [index + 1, len(self.specs)]

    def data(self):
        data = {"blocks": self.blocks}
        if self.mark:
            data["truncated"] = self.mark
        if self.left:
            data["unprocessed"] = self.left
        return data

    def run(self):
        for index, spec in enumerate(self.specs, 1):
            if self.resume and index < self.resume[0] and self.toc:
                continue
            quiet = bool(self.resume) and index < self.resume[0]
            fact = dict(i=index, sel="outline" if self.toc else "file", form="path")
            self.before = len(self.blocks)
            self.identity = dict(index=index, selector=spec)
            try:
                self.select(spec, fact, quiet)
            except (Refusal, OSError) as exc:
                if quiet:
                    continue
                refusal = exc if isinstance(exc, Refusal) else Refusal("unreadable", "cannot read path")
                fact["error"] = refusal.code
                if refusal.code in ("outside_root", "git_metadata", "invalid_selector"):
                    fact.pop("target", None)
                self.report(index, refusal)
            if self.mark and self.before:
                fact.update(ranges=[], emitted=0, emitted_bytes=0, omitted=0)
            if "workspace" in fact:
                fact["target"] = "workspace:file"
            if not quiet:
                fact["truncated"] = bool(self.mark)
                if len(fact.get("ranges", [])) > 16:
                    fact["ranges_more"] = len(fact["ranges"]) - 16
                    del fact["ranges"][16:]
                self.facts.append(fact)
            if self.mark:
                break
        return self.data(), self.failed

    def select(self, spec, fact, quiet):
        index = fact["i"]
        direct = self.roots.expand(spec, fact)
        self.identity["selector"] = direct
        if "alias" in fact:
            self.identity["alias"] = fact["alias"]
        prefix, rest = self.roots.split(direct, fact)
        root, sel, path = locate(self.roots, prefix, rest)
        if not self.toc:
            fact["sel"] = sel.kind
        fact["target"] = self.roots.target(path)
        if prefix == "workspace:":
            fact["workspace"] = root.name
        if path.is_dir():
            fact["sel"] = "listing"
            if not quiet:
                block = listing(path, root, sel.name)
                fact["entries"] = block["count"]
                self.add(block)
            return
        if not path.exists() or (rest.endswith("/") and sel.kind == "file"):
            raise Refusal("not_found", direct, **missing(path, root, prefix))
        if not stat.S_ISREG(path.stat().st_mode):
            raise Refusal("not_regular", "read regular files only")
        if path not in self.docs:
            self.docs[path] = Document(path)
        doc = self.docs[path]
        if prefix == "workspace:" and path.parent == root / "memory":
            from aos.memory import files
            try:
                meta = files.parse("\n".join(doc.lines).encode(), path.stem, root.name)["metadata"]
                fact.update(memory_id=meta["id"], memory_type=meta["type"])
            except files.BAD:
                pass
        fact.update(revision=doc.revision, bytes=doc.size, lines=doc.total)
        if self.resume and index == self.resume[0] and self.resume[1] > max(1, doc.total):
            args = ["aos", "read"]
            if spec.startswith("-"):
                args.append("--")
            self.add(dict(type="changed", original=spec, next=shlex.join(args + [spec])))
        elif self.toc:
            self.contents(index, sel, doc, fact)
        else:
            try:
                self.excerpts(index, sel, doc, fact, quiet)
            except Refusal as exc:
                if exc.code == "heading_not_found":
                    fact["target"] += "#" + slug(unquote(sel.fragment))[:128]
                raise
            if sel.kind == "heading":
                fact["target"] += "#" + sel.fragment

    def report(self, index, refusal):
        self.failed = True
        detail = refusal.detail
        selector = self.identity["selector"]
        if alias := self.identity.get("alias"):
            if refusal.code == "not_found":
                detail = "no such file"
            detail = f"@{alias} -> {selector} · {detail}"
        elif refusal.code == "outside_root":
            detail = selector + " · " + detail
        block = dict(type="error", index=index, code=refusal.code, detail=detail, **refusal.fields)
        if not self.blocks:
            # Recovery hints are optional when even the first error fills the page.
            reserve = TRAILER if index < len(self.specs) else 0
            for key in ("similar", "known", "searched", "tried", "next"):
                if self.cost(block) + reserve <= self.cap:
                    break
                block.pop(key, None)
            excess = self.cost(block) + reserve - self.cap
            if excess > 0:
                block["detail"] = shorten(detail, len(detail) - excess)
        self.place(index, block, 1, 1)

    def contents(self, index, sel, doc, fact):
        if not doc.markdown():
            raise Refusal("unsupported_heading", "outlines need a Markdown file")
        floor = self.resume[1] if self.resume and index == self.resume[0] else 1
        shown = []
        block = {
            "type": "outline",
            "index": index,
            "path": doc.path,
            "total": doc.total,
            "count": len(doc.headings()),
            "headings": shown,
        }
        room = self.room() - self.cost(block) - TRAILER
        later = [h for h in doc.headings() if h["line"] >= floor]
        for at, item in enumerate(later):
            entry = dict(
                item,
                selector=f"{sel.name}#{item['fragment']}" if item["fragment"] else None,
            )
            need = len(outline_text(entry)) + 1
            if need > room and not shown and self.blocks:
                self.stop(index, item["line"], doc.total)
                return
            if need > room and not shown:
                # A single heading too long to fit is cut, so the cursor advances.
                entry.update(title=shorten(item["title"], 12), selector=None)
                shown.append(entry)
                at += 1
                need = 0
            elif need <= room:
                room -= need
                shown.append(entry)
                continue
            if at < len(later):
                self.stop(index, floor if self.before else later[at]["line"], doc.total)
                fact["truncated"] = True
            break
        if not (self.mark and self.before):
            self.add(block)
        fact.update(emitted=len(shown), ranges=[])

    def excerpts(self, index, sel, doc, fact, quiet):
        spans = sections(sel, doc, self.context)
        seen = self.seen.setdefault(doc.path, Seen())
        floor = self.resume[1] if self.resume and index == self.resume[0] else 1
        fact.update(ranges=[], emitted=0, emitted_bytes=0, omitted=0)
        end = spans[-1][1] if spans else 0
        if not spans:
            if not quiet:
                kind = "excerpt" if sel.kind == "file" else "nomatch"
                block = {"type": kind, "index": index, "path": doc.path, "total": 0}
                if kind == "excerpt":
                    block.update(start=0, end=0, lines=[])
                else:
                    block["total"] = doc.total
                self.place(index, block, 1, end)
            return
        pieces = []
        for first, last in spans:
            if last < floor:
                seen.add(first, last)
                continue
            if first < floor:
                seen.add(first, floor - 1)
                first = floor
            if quiet:
                seen.add(first, last)
            else:
                pieces.extend(seen.split(first, last))
        selector = None if sel.kind == "regex" else sel.name
        for at, (first, last, shown) in enumerate(pieces):
            if shown:
                block = {
                    "type": "omitted",
                    "index": index,
                    "path": doc.path,
                    "start": first,
                    "end": last,
                }
                if not self.place(index, block, first, end, selector):
                    return
                fact["omitted"] += last - first + 1
                continue
            final = index == len(self.specs) and at == len(pieces) - 1
            lines, cuts = self.fit(doc, first, last, final)
            if lines:
                done = first + len(lines) - 1
                block = {
                    "type": "excerpt",
                    "index": index,
                    "path": doc.path,
                    "start": first,
                    "end": done,
                    "total": doc.total,
                    "lines": lines,
                }
                if cuts:
                    block["cut"] = cuts
                self.add(block)
                fact["ranges"].append([first, done])
                fact["emitted"] += len(lines)
                fact["emitted_bytes"] += sum(len(t.encode()) + 1 for t in lines)
                seen.add(first, done)
            else:
                done = first - 1
            if done < last:
                self.stop(index, done + 1, end, selector)
                fact["truncated"] = True
                return

    def place(self, index, block, first, end, selector=None):
        """Add a small block if it leaves room for the continuation."""
        if self.blocks and self.cost(block) + TRAILER > self.room():
            self.stop(index, first, end, selector)
            return False
        self.add(block)
        return True

    def fit(self, doc, first, last, final):
        """Lines of first..last that fit. The first line is cut rather than lost."""
        header = excerpt_header(doc.path, first, last, doc.total)
        room = self.room() - len(header) - 1
        lines, cuts = [], []
        for number in range(first, last + 1):
            text = doc.lines[number - 1]
            prefix = len(f"{number} | ")
            reserve = 0 if final and number == last else TRAILER
            if len(text) > LINE_CUT:
                text, cut = text[:LINE_CUT] + CUT, True
            else:
                cut = False
            if prefix + len(text) + 1 > room - reserve:
                allowed = room - reserve - prefix - 1
                if lines or self.blocks:
                    break
                text, cut = text[: max(0, allowed - len(CUT))] + CUT, True
            lines.append(text)
            if cut:
                cuts.append(number)
            room -= prefix + len(text) + 1
        return lines, cuts


def read(root, specs, context, cap, toc=False, resume=None):
    """Return (data, failed, facts). Data holds the blocks both views render."""
    reader = Reader(root, specs, context, cap, toc, resume)
    data, failed = reader.run()
    return data, failed, reader.facts
