"""List the repo documents that the settings, roles and installed skills of one checkout point to."""

import argparse
import os
import shlex
from functools import cache
from pathlib import Path, PurePosixPath

from aos.arguments import argument_parser
from aos.host import config, skills

from . import reader
from .check import references
from .roots import Refusal, Roots
from .steering import entries

CONFIG = ".aos/config/"
NOT_CHECKED = ("links between repo documents", "the repo's own skills", "runtime.local.jsonc")
MISSING = dict(not_found="file_missing", missing_dir="file_missing", heading_not_found="heading_missing")
HELP = """aos docs list  [--verbose] [--json]
aos docs check [--json]

List or check the repo documents that AOS settings, roles and installed pr-* skills point to.
To read a document, use aos read.

list    Every file, section and directory, and who uses it. --verbose shows every skill line.
        Exit 0, also if a document is missing.
check   Only the missing and invalid ones. Exit 1 if there is one. Use it in CI.

Exit 2: wrong usage, or the settings or skills cannot be read, so the list is not complete.
Settings and files come from this checkout. Not checked: """ + ", ".join(NOT_CHECKED) + "."


class Inventory:
    def __init__(self, checkout):
        self.found, self.errors, self.owned = {}, [], set()
        self.document = cache(reader.Document)
        # Settings and files come from one checkout, so a PR can rename a document and its alias together.
        self.checkout = checkout.resolve()
        project, runtime = self.load("project"), self.load("runtime")
        self.roots = Roots(self.checkout, project.get("docs", {}), project.get("docAliases", {}))
        sources = self.installed()
        for key, folder in self.roots.docs.items():
            reason = None
            try:
                self.roots.root(key)
            except Refusal as exc:
                reason = exc.code
            path = folder.rstrip("/") + "/"
            self.add(path, self.user("setting", "docs." + key, "project.jsonc"), path, "directory", reason=reason)
        for name in self.roots.aliases:
            self.cite("@" + name, self.user("alias", name, "project.jsonc"))
        for role, options in runtime.get("roles", {}).items():
            self.role(role, options)
        for path in sources:
            self.skill(path)

    def load(self, layer):
        name = CONFIG + layer + ".jsonc"
        path = self.checkout / name
        try:
            if path.resolve() != path:
                raise ValueError("Linked config")
            data = config.load(path)
            config.validate(layer, data)
            return data
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            self.errors.append(f"{name}: {exc.strerror if isinstance(exc, OSError) else exc}")
            return {}

    def installed(self):
        """The skill texts of the manifest. A file that is missing or leads elsewhere makes the list incomplete."""
        folder = self.checkout / ".agents/skills"
        try:
            version, files, _ = skills.manifest(self.checkout)
            if version is None:
                raise ValueError("no installed skills")
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            self.errors.append(f".agents/skills/.aos-skills: {exc}")
            return []
        paths = []
        for name in files:
            try:
                parts = PurePosixPath(name).parts
                if not name.isprintable() or name.startswith("/") or ".." in parts:
                    raise ValueError("invalid name in the manifest")
                base, rest = folder, name
                if parts[0] == "pr-protocol":
                    base, rest = self.roots.root("pr"), name.removeprefix("pr-protocol/")
                path = base / rest
                self.owned.add(path)
                if not name.endswith(".md"):
                    continue
                if path.resolve() != path:
                    raise ValueError("linked skill file")
                self.document(path)
                paths.append(path)
            except (OSError, ValueError, IndexError) as exc:
                self.errors.append(f"skill file {name!r}: {exc}")
            except Refusal as exc:
                self.errors.append(f"skill file {name}: {exc.code.replace('_', ' ')}")
        return paths

    @staticmethod
    def user(kind, name, source, *, line=None, load=None):
        return dict(type=kind, name=name, source=CONFIG + source if line is None else source,
                    line=line, load=load, via=None)

    def add(self, target, user, path=None, kind=None, *, heading=None, lines=None, reason=None):
        status = MISSING.get(reason, "invalid") if reason else "ok"
        # A file name can hold # or :, and a role can refuse what an alias may name.
        item = self.found.setdefault((target, kind, status, reason), dict(
            target=target, path=path, kind=kind, heading=heading, lines=lines, status=status,
            reason=reason if status == "invalid" else None, used_by=[]))
        if user not in item["used_by"]:
            item["used_by"].append(user)

    def cite(self, spec, user):
        fact = {}
        try:
            direct = self.roots.expand(spec, fact)
            if "alias" in fact and user["type"] != "alias":
                user = user | dict(via=spec)
            prefix, rest = self.roots.split(direct, fact)
            if prefix in ("machine:", "workspace:"):
                return
            root, sel, path = reader.locate(self.roots, prefix, rest)
        except Refusal as exc:
            self.add(spec, user, reason=exc.code)
            return
        reason, kind = None, "file"
        try:
            if path.is_dir():
                kind = "directory"
            elif not path.exists() or sel.kind == "file" and rest.endswith("/"):
                raise Refusal("not_found")
            else:
                document = self.document(path)
                if sel.kind in ("heading", "range"):
                    reader.sections(sel, document, 0)
            # A role loads one document or section, as in steering.
            if user["type"] == "role" and (kind == "directory" or sel.kind == "regex"):
                raise Refusal("invalid_selector")
        except Refusal as exc:
            reason = exc.code
        except OSError:
            reason = "unreadable"
        # Name the path as written. A link is a file that has to stay, too.
        written = Path(os.path.normpath(root / sel.name.removeprefix(prefix)))
        if not reason and (prefix == "aos:" or written in self.owned):
            return
        inside = prefix != "aos:" and written.is_relative_to(self.checkout)
        slash = "/" if kind == "directory" else ""
        name = str(written.relative_to(self.checkout)) + slash if inside else None
        target = name or sel.name.rstrip("/") + slash
        heading = lines = None
        if sel.kind == "heading":
            kind, heading = "section", sel.fragment
            target += "#" + heading
        elif sel.kind == "range":
            kind, lines = "lines", f"{sel.start}-{sel.end or ''}"
            target += ":" + lines
        self.add(target, user, name, kind, heading=heading, lines=lines, reason=reason)

    def role(self, role, options):
        startup = options.get("startup", {})
        for value, kind, load in ((startup.get("instructions", []), "instructions", "start"),
                                  (startup.get("inject", []), "inject", "start"),
                                  (options.get("references", []), "references", "on_demand")):
            for item in entries(value, kind):
                if "file" in item:
                    self.cite(item["file"], self.user("role", role, "runtime.jsonc", load=load))
        for spec in options.get("reads", ()):
            self.cite(spec, self.user("role", role, "runtime.jsonc", load="start"))

    def skill(self, path):
        source = str(path.relative_to(self.checkout))
        name = path.parent.name if path.name == "SKILL.md" else path.stem
        for number, kind, target in references(self.document(path).lines, False):
            user = self.user("skill", name, source, line=number)
            if kind == "read":
                self.cite(target, user)
            elif kind == "invalid":
                self.add(target, user, reason="invalid_selector")

    def data(self):
        documents = sorted(self.found.values(), key=lambda d: (d["status"] == "ok", d["target"], d["kind"] or ""))
        return dict(complete=not self.errors, problems=sum(d["status"] != "ok" for d in documents),
                    documents=documents, errors=self.errors, not_checked=list(NOT_CHECKED))


def label(user):
    if user["type"] == "alias":
        return "@" + user["name"]
    if user["type"] == "role":
        return f"role {user['name']} ({'at start' if user['load'] == 'start' else 'on demand'})"
    if user["type"] == "skill":
        return f"{user['source'].removeprefix('.agents/skills/')}:{user['line']}"
    return "setting " + user["name"]


def row(item, verbose):
    target = item["target"]
    if shlex.quote(target.replace("#", "").replace("@", "")) != target.replace("#", "").replace("@", ""):
        target = shlex.quote(target)
    state = dict(file_missing=["MISSING file"], heading_missing=["MISSING heading"], ok=[]).get(
        item["status"], ["INVALID " + (item["reason"] or "").replace("_", " ")])
    users = [label(u) for u in item["used_by"] if u["type"] != "skill"]
    lines = [label(u) for u in item["used_by"] if u["type"] == "skill"]
    if not verbose and len(lines) > 2:
        lines[2:] = [f"+{len(lines) - 2} more skill line{'s' if len(lines) > 3 else ''} (--verbose)"]
    return " · ".join([*state, target, *users, *lines])


def text(data, *, check=False, verbose=False):
    shown = [d for d in data["documents"] if d["status"] != "ok" or not check]
    rows = [row(item, check or verbose) for item in shown]
    invalid = sum(d["status"] == "invalid" for d in data["documents"])
    rows.append(f"{len(data['documents'])} files, sections and directories · {data['problems'] - invalid} missing"
                + (f" · {invalid} invalid" if invalid else "") + " · settings and files of this checkout")
    rows += ["NOT COMPLETE · " + error for error in data["errors"]]
    if not check:
        rows += ["Not checked: " + ", ".join(data["not_checked"]) + ".",
                 "A document that is not listed can still be in use."]
    return "\n".join(rows)


def command(words, structured):
    if "--help" in words:
        return HELP, 0, "OK"
    parser = argument_parser(prog="aos docs", exit_on_error=False, allow_abbrev=False, add_help=False)
    parser.add_argument("action", choices=("list", "check"))
    parser.add_argument("--verbose", action="store_true")
    try:
        opts = parser.parse_args(words)
        if opts.verbose and opts.action == "check":
            raise ValueError("aos docs check always shows every user of a missing document")
    except (argparse.ArgumentError, ValueError) as exc:
        from aos.core import Failure
        raise Failure("USAGE", message=str(exc), next="aos docs --help") from exc
    check = opts.action == "check"
    data = Inventory(Roots.current().checkout).data()
    status, code = (2, "INCOMPLETE") if not data["complete"] else (1, "READ_ERRORS") if check and data["problems"] else (0, "OK")
    return data if structured else text(data, check=check, verbose=opts.verbose), status, code
