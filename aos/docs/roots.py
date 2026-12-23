"""Resolve document identities in the active checkout using primary settings."""

import difflib
import os
import re
import shlex
import stat
from heapq import nsmallest
from itertools import islice
from pathlib import Path

import aos
from aos.host import config

MARKDOWN = (".md", ".markdown", ".mdx")
MAX_SPEC = 1024


class Refusal(Exception):
    def __init__(self, code, detail="", **fields):
        super().__init__(code)
        self.code, self.detail, self.fields = code, detail, fields


def inside(path, root):
    if not path.is_relative_to(root):
        raise Refusal("outside_root", f"paths must stay in {root}")
    if any(p.casefold() == ".git" for p in path.relative_to(root).parts):
        raise Refusal("git_metadata", "Git metadata is not readable")
    return path


def check(spec):
    if not isinstance(spec, str) or not spec.isprintable() or len(spec) > MAX_SPEC:
        raise Refusal("invalid_selector", "use printable text of at most 1024 characters")


class Roots:
    def __init__(self, checkout, docs=None, aliases=None):
        self.checkout = checkout.resolve()
        self.project = self.checkout / ".aos/config/project.jsonc"
        self.error = None
        self.docs, self.aliases = docs or {}, aliases or {}
        self.release = aos.RELEASE if aos.VERSION else aos.LIB
        self.cache = {}
        self.workspace = None

    @classmethod
    def current(cls):
        cwd = Path.cwd()
        try:
            layout = config.git_layout(cwd)
        except (OSError, ValueError):
            return cls(cwd)
        roots = cls(layout[2])
        try:
            roots.project = config.primary(cwd, layout=layout) / "project.jsonc"
            if roots.project.resolve() != roots.project:
                raise ValueError("Linked config")
            if roots.project.exists():
                data = config.load(roots.project)
                config.validate_docs(data)
                roots.docs = data.get("docs", {})
                roots.aliases = data.get("docAliases", {})
        except (ValueError, OSError) as exc:
            roots.error = str(exc)
        return roots

    def configured(self):
        if self.error:
            raise Refusal("config", self.error, next="aos config")

    def root(self, key):
        if not key:
            return self.checkout
        if key not in self.cache:
            try:
                self.cache[key] = self.resolve_root(key)
            except Refusal as exc:
                self.cache[key] = exc
        value = self.cache[key]
        if isinstance(value, Refusal):
            raise Refusal(value.code, value.detail, **value.fields)
        return value

    def resolve_root(self, key):
        if key == "machine":
            import subprocess

            try:
                folder = config.primary(self.checkout).parents[1]
                try:
                    (folder / "AGENTS.local.md").lstat()
                except FileNotFoundError:
                    raise Refusal("not_found", prefix="machine:") from None
                if subprocess.run(["git", "check-ignore", "-q", "--", "AGENTS.local.md"], cwd=folder).returncode:
                    raise Refusal("machine_file_must_be_ignored")
                return folder
            except (OSError, ValueError) as exc:
                raise Refusal("machine_unavailable") from exc
        if key == "workspace":
            from aos.memory.access import resolve
            return resolve(self)
        if key == "aos":
            base, path = self.release, self.release / "guides"
        else:
            self.configured()
            if key not in self.docs:
                raise Refusal("unconfigured_prefix", config.docs_fix(key, self.project))
            base, path = self.checkout, self.checkout / self.docs[key]
        try:
            resolved = inside(path.resolve(strict=True), base.resolve())
            if not resolved.is_dir():
                raise NotADirectoryError
        except OSError:
            raise Refusal("missing_dir", "built-in" if key == "aos" else f"docs.{key}",
                          tried=str(path), next="aos read --dirs") from None
        return resolved

    def directories(self):
        rows = []
        for key in ("aos", *self.docs):
            path = self.release / "guides" if key == "aos" else self.checkout / self.docs[key]
            try:
                self.root(key)
                exists = True
            except Refusal:
                exists = False
            rows.append(dict(prefix=key, path=str(path), exists=exists,
                             source="built-in" if key == "aos" else f"docs.{key}"))
        return rows

    def expand(self, spec, fact):
        check(spec)
        if not spec.startswith("@"):
            return spec
        name = spec[1:]
        if not config.NAME.fullmatch(name):
            raise Refusal("invalid_selector", "aliases take no suffix")
        fact.update(form="alias", alias=name)
        self.configured()
        if name not in self.aliases:
            raise Refusal("unknown_alias", f"{spec} · aos read takes doc aliases, not seats",
                          similar=["@" + n for n in difflib.get_close_matches(name, self.aliases)],
                          next="aos read --aliases")
        target = self.aliases[name]
        check(target)
        if target.startswith("@"):
            raise Refusal("invalid_selector", "aliases cannot name other aliases")
        return target

    def split(self, spec, fact):
        found = re.fullmatch(r"([a-z][a-z0-9_-]{0,31}):(.*)", spec, re.S)
        if not found:
            return "", spec
        key, rest = found.groups()
        if "alias" not in fact:
            fact["form"] = "prefix"
        if key != "aos":
            self.configured()
        if key not in ("aos", "pr", "docs", "machine", "workspace") and key not in self.docs:
            if (self.checkout / key).exists():
                if "alias" not in fact:
                    fact["form"] = "path"
                return "", spec
            raise Refusal("unknown_prefix", key + ":", known=["aos", *self.docs],
                          next="aos read --dirs")
        if key == "machine" and rest != "AGENTS.local.md":
            raise Refusal("invalid_selector")
        if rest.startswith("/") :
            raise Refusal("invalid_selector", "paths after a prefix are relative")
        return key + ":", rest

    def target(self, path):
        if self.workspace and path.is_relative_to(self.workspace):
            return "workspace:file"
        if self.cache.get("machine") == path.parent and path.name == "AGENTS.local.md":
            return "machine:AGENTS.local.md"
        best, prefix = None, ""
        for key in ("aos", *self.docs):
            try:
                root = self.root(key)
            except Refusal:
                continue
            if path.is_relative_to(root) and (best is None or len(root.parts) > len(best.parts)):
                best, prefix = root, key + ":"
        best = best or self.checkout
        return prefix + (str(path.relative_to(best)) if path != best else "")


def missing(path, root, prefix):
    parent = path.parent.relative_to(root)
    direct = prefix + (str(parent) + "/" if parent.parts else "")
    try:
        names = list(islice(path.parent.iterdir(), 201))
    except OSError:
        names = []
    matches = difflib.get_close_matches(path.name, [p.name for p in names]) if len(names) <= 200 else []
    return dict(tried=str(path), searched=str(root), prefix=prefix,
                similar=[direct + n for n in matches], next="aos read " + shlex.quote(direct or "./"))


def listing(path, root, direct):
    total = 0

    def entries():
        nonlocal total
        for item in path.iterdir():
            if item.name.startswith("."):
                continue
            total += 1
            try:
                real = inside(item.resolve(strict=True), root)
                kind = "dir" if real.is_dir() else "file"
            except (OSError, Refusal):
                kind = "link"
            yield kind != "dir", item.name, kind

    shown = []
    remaining, files = 1 << 20, 64
    stem = direct + ("/" if direct and not direct.endswith(("/", ":")) else "")
    for _, name, kind in nsmallest(100, entries()):
        count = None
        if kind == "file" and name.lower().endswith(MARKDOWN) and files and remaining:
            try:
                file = inside((path / name).resolve(strict=True), root)
                info = file.stat()
                if stat.S_ISREG(info.st_mode) and info.st_size <= min(remaining, 256 << 10):
                    files -= 1
                    fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
                    with os.fdopen(fd, "rb") as stream:
                        data = stream.read(info.st_size)
                    remaining -= len(data)
                    count = data.count(b"\n") + int(bool(data) and not data.endswith(b"\n"))
            except (OSError, Refusal):
                pass
        shown.append(dict(name=name, kind=kind, lines=count,
                          selector=stem + name + ("/" if kind == "dir" else "")))
    return dict(type="listing", path=str(path), count=total, shown=len(shown),
                truncated=total > len(shown), entries=shown)
