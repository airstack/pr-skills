"""Check document references locally. Only CI checks links and distribution policy."""

import re
import shlex
from urllib.parse import unquote

from aos.host import skills

from . import reader
from .roots import Refusal, inside
from .standard import STANDARD_ALIASES

PROJECT = ".aos/config/project.jsonc"
PLACEHOLDER = re.compile(r"[<>{}$*…]|\.\.\.")
SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)|^\s*\[[^\]]+\]:\s*(\S+)")
READ = re.compile(r"\baos\s+read\s+")


def placeholder(target):
    """A template such as <n>. The pattern of PATH:/regex/ can hold the same characters."""
    name, mark, pattern = target.partition(":/")
    return PLACEHOLDER.search(name if mark and pattern.endswith("/") else target)


class Partial(Exception):
    pass


def selectors(code, *, content_only=False):
    if not READ.search(code):
        return
    # shlex treats even a mid-word # as a comment. Protect heading fragments,
    # angle-bracket placeholders and numeric redirection descriptors first.
    code = re.sub(r"(?<=\S)#", "\0", code)
    code = re.sub(r"<[^<>\s]+>", "*", code)
    code = re.sub(r"(?<!\S)\d+(?=[<>])", "", code)
    words = shlex.shlex(code, posix=True, punctuation_chars=True)
    words.whitespace_split = True
    words.commenters = "#"
    previous = None
    reading = outline = False
    pending = []
    for word in words:
        if word and all(c in words.punctuation_chars for c in word):
            if not outline:
                yield from pending
            pending.clear()
            reading = outline = False
        elif previous == "aos" and word == "read":
            reading = True
        elif reading:
            if word in ("-C", "--resume", "--max-chars", "--role", "--seat"):
                next(words, None)
            elif content_only and word in ("--toc", "--outline"):
                outline = True
            elif not word.startswith("-"):
                if not word.startswith(("workspace:", "machine:")):
                    pending.append(word.replace("\0", "#"))
        previous = word
    if not outline:
        yield from pending


def references(lines, links, *, content_only=False):
    fence = None
    for number, line in enumerate(lines, 1):
        marker = reader._FENCE.fullmatch(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = None
                continue
            spans = [line]
        elif marker and not (marker[1].startswith("`") and "`" in marker[2]):
            fence = marker[1]
            continue
        else:
            spans = (match[2] for match in SPAN.finditer(line))
            if links and "[" in line:
                for match in LINK.finditer(SPAN.sub(" ", line)):
                    target = match[1] or match[2]
                    if not re.match(r"\w+:", target) and not PLACEHOLDER.search(target):
                        yield number, "link", target
        for code in spans:
            try:
                for target in selectors(code, content_only=content_only):
                    if not placeholder(target):
                        yield number, "read", target
            except ValueError:
                yield number, "invalid", code


class Checker:
    def __init__(self, roots, *, ci=False):
        self.roots = roots
        self.ci = ci
        self.problems = []
        self.docs = {}
        self.remaining = 8 * 1024 * 1024
        self.partial = False
        self.references = 0
        self.starters = 0

    def problem(self, source, line, target, reason):
        self.problems.append(dict(source=source, line=line, target=target, reason=reason))

    def document(self, path):
        """Charge each distinct file once, whether cited or scanned first."""
        if path not in self.docs:
            if not self.ci:
                if len(self.docs) >= 256:
                    raise Partial
                size = path.stat().st_size
                if size > self.remaining:
                    raise Partial
                self.remaining -= size
            self.docs[path] = reader.Document(path)
        return self.docs[path]

    def resolve(self, target):
        fact = {}
        direct = self.roots.expand(target, fact)
        prefix, rest = self.roots.split(direct, fact)
        _, sel, path = reader.locate(self.roots, prefix, rest)
        if path.is_dir():
            return
        if not path.exists() or (rest.endswith("/") and sel.kind == "file"):
            raise Refusal("not_found")
        doc = self.document(path)
        # Parsing compiled the regex. Never execute a search during diagnosis.
        if sel.kind in ("range", "heading"):
            reader.sections(sel, doc, 0)

    def link(self, path, target):
        name, _, fragment = target.partition("#")
        dest = (path.parent / unquote(name)).resolve() if name else path
        inside(dest, self.roots.checkout)
        if not dest.exists():
            raise Refusal("broken_link")
        if fragment:
            sel = reader.Selector(target, name, "heading", fragment=fragment)
            reader.heading(sel, self.document(dest))

    def scan(self, path, base):
        source = str(path.relative_to(self.roots.checkout) if path.is_relative_to(self.roots.checkout)
                     else path.relative_to(base))
        try:
            path = inside(path.resolve(), base)
            if not self.ci:
                source = self.roots.target(path)
            doc = self.document(path)
        except (Refusal, OSError) as exc:
            self.problem(source, 1, source, exc.code if isinstance(exc, Refusal) else "unreadable")
            return
        for line, kind, target in references(doc.lines, self.ci):
            self.references += 1
            try:
                if kind == "link":
                    self.link(path, target)
                elif kind == "invalid" or (self.ci and not (
                    target.startswith(("aos:", "pr:")) or
                    target.startswith("@") and target[1:] in STANDARD_ALIASES
                )):
                    raise Refusal("invalid_selector")
                else:
                    self.resolve(target)
            except Refusal as exc:
                self.problem(source, line, target, exc.code)
            except (ValueError, OSError):
                self.problem(source, line, target, "broken_link" if kind == "link" else "unreadable")

    def configuration(self):
        roots = self.roots
        for key in ("pr", "docs"):
            if key not in roots.docs:
                self.problem(PROJECT, 1, "docs." + key, "missing_key")
        for key in ("aos", *roots.docs):
            try:
                roots.root(key)
            except Refusal as exc:
                self.problem(PROJECT, 1, "aos:" if key == "aos" else "docs." + key, exc.code)
        for name in STANDARD_ALIASES:
            if self.ci:
                folder = roots.release / "guides/starters"
                if not (folder / (name + ".md")).is_file():
                    self.problem("guides/starters", 1, name + ".md", "not_found")
            elif name not in roots.aliases:
                self.problem(PROJECT, 1, "@" + name, "unmapped_alias")
            elif roots.aliases[name].startswith("aos:starters/"):
                self.starters += 1
        for name, target in roots.aliases.items():
            try:
                self.resolve("@" + name)
            except Refusal as exc:
                if target != "machine:AGENTS.local.md" or exc.code != "not_found":
                    self.problem(PROJECT, 1, target, exc.code)
            except OSError:
                self.problem(PROJECT, 1, target, "unreadable")

    def role_readings(self, roles):
        from .expect import targets

        folder = self.roots.checkout / ".agents/skills"
        for role, settings in roles.items():
            reads = settings.get("reads")
            if not reads:
                continue
            texts = []
            if "pr" in self.roots.docs:
                protocol = self.roots.checkout / self.roots.docs["pr"] / "protocol.md"
                if protocol in self.docs:
                    texts.append(self.docs[protocol].lines)
            for name in (role, "pr-" + role):
                skill = folder / name / "SKILL.md"
                if skill in self.docs:
                    texts.append(self.docs[skill].lines)
                    break
            for fact in targets(self.roots, reads, texts, self.document):
                self.role_reads += 1
                self.deferred += fact["at"] == "skill"
                if "error" in fact:
                    i = fact["i"] - 1
                    self.problem(f"roles.{role}.reads[{i}]", 1, reads[i], fact["error"])

    def run(self, files, roles=None):
        self.role_reads = self.deferred = 0
        scanned = set()
        try:
            self.configuration()
            for path, base in files:
                if path not in scanned:
                    scanned.add(path)
                    if not self.ci and len(scanned) > 256:
                        raise Partial
                    self.scan(path, base)
            if roles:
                self.role_readings(roles)
        except Partial:
            self.partial = True
        return dict(dirs=1 + len(self.roots.docs), aliases=len(self.roots.aliases),
                    starters=self.starters, references=self.references, files=len(self.docs),
                    role_reads=self.role_reads, deferred=self.deferred)


def installed(roots):
    folder = roots.checkout / ".agents/skills"
    try:
        _, files, _ = skills.manifest(roots.checkout)
    except (ValueError, OSError):
        raise Partial from None
    for name in files:
        if name.endswith(".md") and not name.startswith("pr-protocol/"):
            path = folder / name
            if not path.is_relative_to(folder) or ".." in path.parts:
                raise Partial
            yield path, folder
    for key in ("pr", "aos"):
        try:
            folder = roots.root(key)
        except Refusal:
            continue
        for directory, dirs, files in folder.walk():
            dirs[:] = [d for d in dirs if d.casefold() != ".git"]
            for name in files:
                if name.endswith(".md"):
                    yield directory / name, folder
