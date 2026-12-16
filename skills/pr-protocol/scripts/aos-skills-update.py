#!/usr/bin/env -S uv run --script
"""aos-skills-update.py — install, update and check the pr-* skills from their upstream repo (#88).

    aos-skills-update.py plan [TAG]          write nothing: what an update to TAG means for this repo
    aos-skills-update.py run [TAG]           print the plan, then run its steps in order; stop at the first failure
    aos-skills-update.py check               write nothing; report local edits, patches, pending fleet verification,
                                             doc tokens, missing doc refs and a newer tag
    aos-skills-update.py render [--file F]   re-render the doc tokens after a change to an AOS_DOC_* key; with
                                             --file, print the upstream file F rendered with this repo's values
    aos-skills-update.py unrender F          print the installed file F with its doc tokens put back, for an upstream PR
    aos-skills-update.py adapter [--repair]   diagnose group or other write access on the fleet adapter directory
                                             and its *.py files; --repair removes only those bits after it
                                             verifies every path against the locked release (#220)
    aos-skills-update.py bootstrap [TAG]     retired here. Use the v0.4.0 tagged bootstrap
    aos-skills-update.py preview [TAG]       the built-in preview step of run: the merge, but it writes nothing
    aos-skills-update.py merge [TAG]         the built-in update step of run: render, merge, write the lock
TAG defaults to the newest v* tag.
Merge installs .aos-pr-skills/aos with the skills and lock. LAUNCHER| reports repair steps.

Run it from the consumer repo. It reads `.aos-pr-skills/config/pr-skills.env` (aos_env.py says which one):
  AOS_SKILLS_UPSTREAM     `owner/repo` on GitHub, or a git URL or path; default airstack/pr-skills
  AOS_SKILLS_LOCK         the lock file, relative to the repo root; default .aos-pr-skills/config/pr-skills.lock
                          (aos_env.lock_file says which one)
  AOS_SKILLS_LOCAL_EDITS  `yes` (default) or `no`; `no` makes check fail on an edit, or a file added in an
                          upstream skill dir, with no patch line
  AOS_SKILLS_PREVIEW_CMD  run's preview step; default: preview TAG
  AOS_SKILLS_UPDATE_CMD   run's update step; default: merge TAG
  AOS_SKILLS_VERIFY_CMD   run's verify step; default: the new tree's aos-skills-update.py check
                          A command runs with `sh -c` in the repo root. `{tag}` in it becomes the tag.
The upstream cache is a bare clone in the fleet dir (AOS_DIR).

Run previews, updates and verifies. Read upstream migrations in ascending tag order.
Use the v0.4.0 tag's bootstrap for old layouts. No migration code runs here.

The lock holds `upstream`, `tag`, `commit`, one `file <blob> <path>` line per upstream file, the doc-token lines,
and the `patch <path> <url>` lines people add. An update merges each file three ways (base: the locked tag, local:
the working file, upstream: the new tag), keeps files the lock does not list, and drops every patch line.

Doc tokens (#87, aos_tokens.py): a Markdown file's `{{AOS_DOC_<NAME>}}` renders to the key's path. The lock records
`token <KEY> <value>` per key the tree uses, and `rendered <blob> <path>` per file a token changed. Render, then
merge: the base is the locked tag rendered with the locked values, upstream is the new tag rendered with the current
values. So token lines never read as local edits. check compares each file with its `rendered` blob (no fetch).

Output, one fact per line: UPDATED|, REMOVED|, LOCAL|, CONFLICT|, PATCH|, BEHIND|, DONE|, WARN|, ERROR|, and:
  FROM|<locked tag or none>  TO|<tag>                       plan, run
  CHANGELOG|<tag>|<line>   MIGRATION|<tag>|<line>           the new tag's CHANGELOG.md and MIGRATION.md sections
                                                           after FROM, up to TO; `CHANGELOG|none|<why>` if none
  RUN|<step>|<cmd>                                         plan, run: each step, in order
  STEP|<step>|ok|<cmd>   STEP|<step>|failed|rc=<n>         run: after each step
  RESULT|ok   RESULT|stopped|<step>|<what to do>           run: the last line
  PREVIEW|<line>                                           preview: a line the merge would print
  TRANSITION|required|<tag>|<link>                         upstream instructions in version order
  MIGRATE|pending|<tag>|fleet|prepare or verify             next upstream step
  REFUSED|prepare outstanding transitions before installation   run or merge blocked
  REF|missing|<key>|<path>                                 check: the file a doc key names does not exist
  REF|missing|<key>|<path>#<section>                       check: it has no such heading
  TOKEN|unrendered|<path>:<line>                           check: an installed file still holds a doc token
  CONFLICT|path=<path> state=markers line=<n>              check: an installed file still holds conflict markers
  TOKEN|stale|<key>|run aos-skills-update.py render        check: the key changed since the last render
  TOKEN|refused|<key>|<value>|<reason>                     a section value on a file key, or not a path
  RENDERED|path=<path>                                     render: the file now holds the new values
  UNRENDER|refused|<file>:<line>|upstream line changed     unrender (stderr): edit that line by hand
  UNRENDER|refused|<file>:<line>|conflict markers: ...     unrender (stderr): the file is refused; prints nothing
  BEHIND|tag=<locked> newest=<tag>                         check: a newer tag exists; it does not fail check
  ADAPTER|mode|<path>|<octal mode>                         adapter: group or others can write the path
  ADAPTER|refused|<reason>|<path>                          adapter: unsafe to repair; reason is link, hardlink,
                                                           owner, type, unexpected, changed, missing, release or
                                                           no-adapter; found before a repair, it changes nothing
  ADAPTER|repaired|<path>|<old mode>|<new mode>            adapter --repair: the mode before and after
  DONE|adapter state=<ok|unsafe|refused|repaired> paths=<n>
Exit: 0 done; 1 a stop: a conflict, a refused token value, an unprepared transition, a missing ref, an unrendered or
stale token or conflict markers (check), a refused line (unrender), an unsafe or refused adapter set (adapter),
under strict mode an edit or added file with no patch line, or a step of run that exited 1; 2 an error (a broken read), or a step that exited with any
other code.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import os
import re
import json
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import aos_env  # noqa: E402

import aos_tokens  # noqa: E402

PREFIX = ".agents/skills/"
LAUNCHER = ".aos-pr-skills/aos"
LAUNCHER_SOURCE = PREFIX + "pr-protocol/tools/aos.py"
DEFAULT_UPSTREAM = "airstack/pr-skills"
HEADER = "# Written by aos-skills-update.py. Edit only patch lines: patch <path> <upstream PR or issue url>.\n"
TAG = re.compile(r"^v\d+(\.\d+)*$")
LS_REMOTE_TIMEOUT = 30


class Fail(Exception):
    pass


def out(line: str) -> None:
    print(line, flush=True)


def git(*args: str, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise Fail(f"git|cmd=git {' '.join(args)} err={p.stderr.strip().splitlines()[-1:] or ''}")
    return p


@dataclass
class Lock:
    upstream: str = ""
    tag: str = ""
    commit: str = ""
    files: dict[str, str] = field(default_factory=dict)
    patches: dict[str, str] = field(default_factory=dict)
    tokens: dict[str, str] = field(default_factory=dict)
    rendered: dict[str, str] = field(default_factory=dict)

    @classmethod
    def read(cls, path: Path) -> Lock | None:
        if not path.is_file():
            return None
        return cls.parse(path.read_text(encoding="utf-8"), path)

    @classmethod
    def parse(cls, text: str, path: Path | str) -> Lock:
        lk = cls()
        for n, raw in enumerate(text.splitlines(), 1):
            ln = raw.strip()
            if not ln or ln.startswith("#"):
                continue
            key, _, rest = ln.partition(" ")
            if key in ("upstream", "tag", "commit"):
                setattr(lk, key, rest.strip())
            elif key == "file" and len(parts := rest.split(" ", 1)) == 2:
                lk.files[parts[1]] = parts[0]
            elif key == "patch" and len(parts := rest.rsplit(" ", 1)) == 2:
                lk.patches[parts[0]] = parts[1].strip()
            elif key == "token" and len(parts := rest.split(" ", 1)) == 2 and re.fullmatch(aos_env.KEY, parts[0]):
                lk.tokens[parts[0]] = parts[1]
            elif key == "rendered" and len(parts := rest.split(" ", 1)) == 2:
                lk.rendered[parts[1]] = parts[0]
            else:
                raise Fail(f"bad-lock|path={path} line={n}")
        if not (lk.upstream and lk.tag and lk.commit):
            raise Fail(f"bad-lock|path={path} missing=upstream,tag,commit")
        return lk

    def expected(self, path: str) -> str:
        """The blob the working file has with no local edit: the rendered blob, else the upstream one."""
        return self.rendered.get(path) or self.files[path]

    def write(self, path: Path) -> None:
        body = [HEADER, f"upstream {self.upstream}\n", f"tag {self.tag}\n", f"commit {self.commit}\n"]
        body += [f"file {blob} {p}\n" for p, blob in sorted(self.files.items())]
        body += [f"token {k} {v}\n" for k, v in sorted(self.tokens.items())]
        body += [f"rendered {blob} {p}\n" for p, blob in sorted(self.rendered.items())]
        body += [f"patch {p} {u}\n" for p, u in sorted(self.patches.items())]
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("".join(body), encoding="utf-8")
        tmp.replace(path)


def blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def local_blob(path: Path) -> str | None:
    if path.is_symlink():
        return blob_id(os.readlink(path).encode())
    return blob_id(path.read_bytes()) if path.is_file() else None


def url_of(upstream: str) -> str:
    if re.fullmatch(r"[\w.-]+/[\w.-]+", upstream) and not Path(upstream).exists():
        return f"https://github.com/{upstream}.git"
    return upstream


def is_ignored(root: Path, path: Path) -> bool:
    try:
        rel = path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return git("check-ignore", "-q", "--no-index", str(rel), cwd=root, check=False).returncode == 0


class Upstream:
    def __init__(self, root: Path, cfg: dict[str, str], upstream: str):
        self.upstream = upstream
        self.url = url_of(upstream)
        base = aos_env.aos_dir(root, cfg)
        key = hashlib.sha1(self.url.encode()).hexdigest()[:12]
        self.cache = base / "skills-upstream" / f"{key}.git"
        self.fetched = False

    def fetch(self) -> None:
        if self.fetched:
            return
        if not (self.cache / "HEAD").exists():
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            gi = self.cache.parent.parent / ".gitignore"
            if not gi.exists():
                gi.write_text("*\n")
            git("init", "-q", "--bare", str(self.cache))
        git("--git-dir", str(self.cache), "fetch", "-q", "--prune", "--force", self.url,
            "+refs/tags/*:refs/tags/*")  # fmt: skip
        self.fetched = True

    def g(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return git("--git-dir", str(self.cache), *args, check=check)

    def newest(self) -> str:
        tags = [t for t in self.g("tag", "-l", "v*", "--sort=-v:refname").stdout.split() if TAG.match(t)]
        if not tags:
            raise Fail(f"no-tags|upstream={self.upstream}")
        return tags[0]

    def remote_newest(self) -> str | None:
        try:
            p = subprocess.run(["git", "ls-remote", "--tags", "--refs", self.url], capture_output=True, text=True,
                               timeout=LS_REMOTE_TIMEOUT)  # fmt: skip
        except (subprocess.TimeoutExpired, OSError):
            return None
        if p.returncode != 0:
            return None
        tags = [ln.rsplit("refs/tags/", 1)[-1] for ln in p.stdout.splitlines()]
        tags = [t for t in tags if TAG.match(t)]
        return max(tags, key=lambda t: tuple(int(x) for x in t[1:].split(".")), default=None)

    def commit(self, tag: str) -> str:
        p = self.g("rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}", check=False)
        if p.returncode != 0:
            raise Fail(f"no-tag|tag={tag} upstream={self.upstream}")
        return p.stdout.strip()

    def layout(self, tag: str) -> tuple[str, str]:
        """Read paths from the release itself, including each intervening migration tag."""
        if version(tag) < (0, 6):
            return PREFIX.rstrip("/"), "migrations"
        try:
            result = self.g("show", f"refs/tags/{tag}:pr-skills.json", check=False)
            data = json.loads(result.stdout)
            skills, migrations = data["skills"], data["migrations"]
            if result.returncode or type(data["schema"]) is not int or data["schema"] != 1:
                raise ValueError
            for path in (skills, migrations):
                if not all(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", part) for part in path.split("/")):
                    raise ValueError
                if self.g("cat-file", "-t", f"refs/tags/{tag}:{path}", check=False).stdout.strip() != "tree":
                    raise ValueError
            if (skills + "/").startswith(migrations + "/") or (migrations + "/").startswith(skills + "/"):
                raise ValueError
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            raise Fail(f"invalid-layout|tag={tag} file=pr-skills.json") from exc
        return skills, migrations

    def tree(self, tag: str, commit: str) -> dict[str, tuple[str, str]]:
        """Index upstream blobs by installed path. Keep lock keys stable across moves."""
        source = self.layout(tag)[0] + "/"
        files = {}
        for ln in self.g("ls-tree", "-rz", commit, "--", source).stdout.split("\0"):
            if not ln:
                continue
            meta, path = ln.split("\t", 1)
            mode, kind, blob = meta.split()
            relative = path.removeprefix(source)
            if kind != "blob" or mode not in ("100644", "100755") or not re.fullmatch(r"pr-[\w-]+/[\w./-]+", relative):
                raise Fail(f"invalid-skill-path|tag={tag} path={path}")
            files[PREFIX + relative] = (mode, blob)
        if not files or (
            version(tag) >= (0, 6)
            and not all(
                PREFIX + "pr-protocol/" + name in files for name in ("SKILL.md", "scripts/aos-skills-update.py")
            )
        ):
            raise Fail(f"incomplete-skills|tag={tag} source={source}")
        if LAUNCHER_SOURCE in files:
            if files[LAUNCHER_SOURCE][0] != "100755":
                raise Fail(f"non-executable-launcher|tag={tag}")
            files[LAUNCHER] = files[LAUNCHER_SOURCE]
        elif version(tag) >= (0, 8, 5):
            raise Fail(f"missing-launcher|tag={tag}")
        return files

    def content(self, blob: str) -> bytes:
        if not self.fetched and not (self.cache / "HEAD").exists():
            self.fetch()
        p = subprocess.run(["git", "--git-dir", str(self.cache), "cat-file", "blob", blob], capture_output=True)
        if p.returncode != 0 and not self.fetched:
            self.fetch()  # a lock blob this cache has not seen: render and unrender need no prior update here
            p = subprocess.run(["git", "--git-dir", str(self.cache), "cat-file", "blob", blob], capture_output=True)
        if p.returncode != 0:
            raise Fail(f"no-blob|blob={blob}")
        return p.stdout


def merge3(local: bytes, base: bytes, theirs: bytes) -> tuple[bytes, int]:
    with tempfile.TemporaryDirectory() as d:
        paths = []
        for name, data in (("local", local), ("base", base), ("upstream", theirs)):
            p = Path(d) / name
            p.write_bytes(data)
            paths.append(str(p))
        r = subprocess.run(["git", "merge-file", "-p", "-L", "local", "-L", "base", "-L", "upstream", *paths],
                           capture_output=True)  # fmt: skip
    if r.returncode < 0 or r.returncode > 127:
        raise Fail(f"merge-file|rc={r.returncode}")
    return r.stdout, r.returncode


def put(path: Path, data: bytes, mode: str) -> None:
    if path.is_symlink() or path.exists():
        path.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode == "120000":
        path.symlink_to(data.decode())
        return
    path.write_bytes(data)
    path.chmod(0o755 if mode == "100755" else 0o644)


def launcher_path(root: Path) -> Path:
    path = root / LAUNCHER
    if path.parent.is_symlink() or path.is_symlink() or (path.exists() and not path.is_file()):
        raise Fail(f"unsafe-launcher|path={LAUNCHER}")
    if is_ignored(root, path):
        raise Fail(f"ignored-launcher|path={LAUNCHER} fix=unignore the launcher")
    return path


def edited_without_execute(path: Path, lk: Lock) -> bool:
    """Do not make locally changed code executable as a side effect of a repair."""
    if (
        LAUNCHER in lk.files
        and path.is_file()
        and not path.stat().st_mode & 0o100
        and local_blob(path) != lk.expected(LAUNCHER)
    ):
        out(f"LAUNCHER|edited-not-executable|fix=move aside {LAUNCHER} and rerun the updater for the target tag")
        return True
    return False


def settings(root: Path) -> tuple[dict[str, str], str, Path, bool]:
    cfg = aos_env.config(root)
    upstream = os.environ.get("AOS_SKILLS_UPSTREAM") or cfg.get("AOS_SKILLS_UPSTREAM") or DEFAULT_UPSTREAM
    lock = aos_env.lock_file(root, cfg)
    strict = (os.environ.get("AOS_SKILLS_LOCAL_EDITS") or cfg.get("AOS_SKILLS_LOCAL_EDITS") or "yes") == "no"
    if strict:
        for p in (aos_env.env_file(root), lock):
            if is_ignored(root, p):
                raise Fail(f"strict-ignored|path={p} fix=commit it, or set AOS_SKILLS_LOCAL_EDITS=\"yes\"")
    return cfg, upstream, lock, strict


def added_files(root: Path, lk: Lock) -> list[str]:
    """Files git tracks, or would track, inside a skill dir the lock lists files in, that the lock does not list."""
    skills = sorted({"/".join(p.split("/")[:3]) for p in lk.files if p.count("/") >= 3})
    real_root = root.resolve()
    found: set[str] = set()
    for skill in skills:
        # git does not follow a pathspec through a symlink: ask for the real dir, then map back.
        try:
            real = (root / skill).resolve().relative_to(real_root).as_posix()
        except ValueError:
            out(f"WARN|skill-dir-outside-repo path={skill}")
            continue
        p = git("--literal-pathspecs", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", real,
                cwd=root)  # fmt: skip
        for f in filter(None, p.stdout.split("\0")):
            path = skill + f[len(real) :]
            if path not in lk.files and (root / path).exists():
                found.add(path)
    return sorted(found)


def doc_problems(root: Path, lk: Lock, cfg: dict[str, str]) -> int:
    """The doc-token lines of check, offline (#87). Returns how many it printed."""
    vals = aos_tokens.values(lk.tokens, cfg)
    lines = aos_tokens.refusals(vals)
    lines += [f"TOKEN|stale|{k}|run aos-skills-update.py render" for k in sorted(lk.tokens) if vals[k] != lk.tokens[k]]
    lines += aos_tokens.missing(root, vals)
    for path in sorted(lk.files):
        f = root / path
        if not f.is_file() or f.is_symlink():
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        # An unresolved merge from an update or render: its markers would ship (#87).
        if found := aos_tokens.markers(text):
            lines.append(f"CONFLICT|path={path} state=markers line={found[0]}")
        if aos_tokens.is_rendered(path):
            lines += [f"TOKEN|unrendered|{path}:{n}" for n in aos_tokens.unrendered(text)]
    for line in lines:
        out(line)
    return len(lines)


def fleet_progress(root):
    file = aos_env.aos_dir(root) / "fleet.json"
    try:
        data = json.loads(file.read_text()) if file.exists() else {}
        pending = data.get("pending")
        if pending:
            action = "prepare" if pending.get("phase") == "preparing" else "verify"
            out(f"MIGRATE|pending|{pending['target']}|fleet|{action}")
        return data
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise Fail(f"migrate-check|{exc}") from exc


def check(root: Path, upstream: str, lock_path: Path, strict: bool, up: Upstream, cfg: dict[str, str]) -> int:
    fleet_progress(root)
    lk = Lock.read(lock_path)
    if lk is None:
        raise Fail(f"no-lock|path={lock_path} fix=install the skills (install.md, Install the skills)")
    if LAUNCHER_SOURCE in lk.files or LAUNCHER in lk.files or version(lk.tag) >= (0, 8, 5):
        launcher = launcher_path(root)
        if edited_without_execute(launcher, lk):
            return 1
        if (
            LAUNCHER not in lk.files
            or lk.files[LAUNCHER] != lk.files.get(LAUNCHER_SOURCE)
            or not launcher.is_file()
            or not launcher.stat().st_mode & 0o100
        ):
            out(f"LAUNCHER|missing-or-invalid|fix=run {SCRIPTS_REL}/aos-skills-update.py run {lk.tag}")
            return 1
    bad = 0
    for path in sorted(lk.files):
        have = local_blob(root / path)
        if have == lk.expected(path):
            continue
        if path in lk.patches:
            out(f"PATCH|path={path} url={lk.patches[path]}")
            continue
        out(f"LOCAL|path={path}" + (" state=deleted" if have is None else ""))
        bad += 1
    if strict:
        for path in added_files(root, lk):
            if path in lk.patches:
                out(f"PATCH|path={path} url={lk.patches[path]}")
                continue
            out(f"LOCAL|path={path} state=added")
            bad += 1
    docs = doc_problems(root, lk, cfg)
    newest = up.remote_newest()
    if newest is None:
        out(f"WARN|upstream-unreachable url={up.url}")
    elif newest != lk.tag and tuple(map(int, newest[1:].split("."))) > tuple(map(int, lk.tag[1:].split("."))):
        out(f"BEHIND|tag={lk.tag} newest={newest}")
    out(f"DONE|check tag={lk.tag} local={bad} patches={len(lk.patches)} docs={docs} "
        f"strict={'yes' if strict else 'no'}")  # fmt: skip
    return 1 if (strict and bad) or docs else 0


def refused(vals: dict[str, str]) -> bool:
    """Print a `TOKEN|refused|` line per bad value. A render with one would write a broken cite."""
    lines = aos_tokens.refusals(vals)
    for line in lines:
        out(line)
    return bool(lines)


class Rendered:
    """Upstream files rendered with one set of values, by path and blob."""

    def __init__(self, up: Upstream, vals: dict[str, str], cfg: dict[str, str]):
        self.up, self.vals, self.cfg = up, vals, cfg
        self.raw: dict[str, bytes] = {}

    def data(self, path: str, blob: str) -> bytes:
        if blob not in self.raw:
            self.raw[blob] = self.up.content(blob)
        return aos_tokens.render_bytes(path, self.raw[blob], self.vals, self.cfg)

    def blob(self, path: str, blob: str) -> str:
        """The blob id of the rendered file. A file that is not Markdown is not read."""
        return blob_id(self.data(path, blob)) if aos_tokens.is_rendered(path) else blob


def tokens_and_rendered(new: dict[str, str], ren: Rendered, cfg: dict[str, str]) -> tuple[dict, dict]:
    """The lock's `token` values (every key the tree uses) and `rendered` blobs (every file a token changed)."""
    keys: set[str] = set()
    rendered = {}
    for path, blob in new.items():
        if not aos_tokens.is_rendered(path):
            continue
        if (r := ren.blob(path, blob)) != blob:
            rendered[path] = r
        keys |= aos_tokens.keys_in_bytes(path, ren.raw[blob])
    return aos_tokens.values(keys, cfg), rendered


def update(root: Path, upstream: str, lock_path: Path, up: Upstream, tag: str | None, cfg: dict[str, str],
           dry: bool = False) -> int:  # fmt: skip
    """The built-in update step (`merge`). With `dry` (`preview`) it writes nothing and prints each line it would print
    as `PREVIEW|<line>`. A conflict stops only the merge: the preview cannot resolve one before it exists."""
    lk = Lock.read(lock_path)
    if lk is not None and lk.upstream != upstream:
        raise Fail(f"upstream-changed|lock={lk.upstream} env={upstream} fix=set AOS_SKILLS_UPSTREAM to {lk.upstream}, "
                   f"or change the lock's upstream line when {upstream} has the same tags")  # fmt: skip
    up.fetch()
    new_tag = tag or up.newest()
    new_commit = up.commit(new_tag)
    new = up.tree(new_tag, new_commit)
    if LAUNCHER in new or (lk and LAUNCHER in lk.files):
        launcher = launcher_path(root)
        if lk and edited_without_execute(launcher, lk):
            return 1
        if launcher.exists() and (lk is None or LAUNCHER not in lk.files):
            raise Fail(f"unmanaged-launcher|path={LAUNCHER} fix=move aside before retry")

    if lk is not None:
        if up.commit(lk.tag) != lk.commit:
            raise Fail(f"tag-moved|tag={lk.tag} lock={lk.commit} upstream={up.commit(lk.tag)}")
        base = dict(lk.files)
        base_vals = dict(lk.tokens)
    else:
        present = sorted(p for p in new if (root / p).exists())
        if present:
            raise Fail(f"no-lock|path={lock_path} present={len(present)} fix=delete the copied .agents/skills/pr-* "
                       "dirs, then install (install.md, Install the skills)")  # fmt: skip
        base, base_vals = {}, {}
    # Render, then merge (#87): the base as the working tree has it (the locked values), the new tag with this repo's
    # values now. A key the lock does not hold renders the same on both sides, so a token line is never a local edit.
    old = Rendered(up, base_vals, cfg)
    ren = Rendered(up, {}, cfg)
    vals, rendered = tokens_and_rendered({p: b for p, (_, b) in new.items()}, ren, cfg)
    if refused(vals):
        return 1

    writes: list[tuple[Path, bytes, str]] = []
    removes: list[Path] = []
    report: list[str] = []
    conflicts = 0
    for path in sorted(set(base) | set(new)):
        dest = root / path
        have = local_blob(dest)
        b = old.blob(path, base[path]) if path in base else None
        if path in new:
            mode, nb = new[path]
            n = ren.blob(path, nb)
            if have == n:
                if path == LAUNCHER and not dest.stat().st_mode & 0o100:
                    writes.append((dest, ren.data(path, nb), mode))
                    report.append(f"UPDATED|path={path} state=executable")
                continue
            if have is None:
                if b is None or b != n or path == LAUNCHER:
                    writes.append((dest, ren.data(path, nb), mode))
                    report.append(f"UPDATED|path={path}")
                else:
                    report.append(f"LOCAL|path={path} state=deleted")
                continue
            if have == b:
                writes.append((dest, ren.data(path, nb), mode))
                report.append(f"UPDATED|path={path}")
                continue
            if b == n:
                report.append(f"LOCAL|path={path}")
                continue
            merged, rc = merge3(dest.read_bytes(), old.data(path, base[path]) if path in base else b"",
                                ren.data(path, nb))  # fmt: skip
            writes.append((dest, merged, mode))
            if rc:
                conflicts += 1
                report.append(f"CONFLICT|path={path}")
            else:
                report.append(f"LOCAL|path={path} state=merged")
        else:
            if have is None:
                continue
            if have == b:
                removes.append(dest)
                report.append(f"REMOVED|path={path}")
            else:
                conflicts += 1
                report.append(f"CONFLICT|path={path} reason=upstream-deleted")

    if dry:
        for line in report:
            out(f"PREVIEW|{line}")
        out(f"DONE|preview tag={new_tag} commit={new_commit} conflicts={conflicts} writes={len(writes) + len(removes)}")
        return 0
    if lk is None:
        ignored = root / aos_env.GITIGNORE_REL
        ignored.parent.mkdir(parents=True, exist_ok=True)
        if not ignored.exists():
            ignored.write_text("state/\nconfig/*.local.*\n")
    for dest, data, mode in writes:
        put(dest, data, mode)
    for dest in removes:
        dest.unlink()
        d = dest.parent
        while d != root and d.is_dir() and not any(d.iterdir()):
            d.rmdir()
            d = d.parent
    for line in report:
        out(line)
    if lk is not None:
        for p, u in sorted(lk.patches.items()):
            out(f"PATCH|path={p} url={u} state=expired")
    files = {p: b for p, (_, b) in new.items()}
    Lock(upstream, new_tag, new_commit, files, tokens=vals, rendered=rendered).write(lock_path)
    out(f"DONE|update tag={new_tag} commit={new_commit} conflicts={conflicts} lock={lock_path}")
    return 1 if conflicts else 0


def render_tree(root: Path, lock_path: Path, up: Upstream, cfg: dict[str, str]) -> int:
    """Re-render the installed tree after a change to an AOS_DOC_* key. Base: the locked values. New: the current
    values. A local edit merges; it never reads as a conflict unless it touches a changed cite."""
    lk = Lock.read(lock_path)
    if lk is None:
        raise Fail(f"no-lock|path={lock_path} fix=install the skills (install.md, Install the skills)")
    vals = aos_tokens.values(lk.tokens, cfg)
    if refused(vals):
        return 1
    changed = sorted(k for k in vals if vals[k] != lk.tokens[k])
    if not changed:
        out("DONE|render changed=0 conflicts=0")
        return 0
    old = Rendered(up, dict(lk.tokens), cfg)
    ren = Rendered(up, vals, cfg)
    conflicts = 0
    rendered = {}
    for path, blob in sorted(lk.files.items()):
        if not aos_tokens.is_rendered(path) or path not in lk.rendered:
            continue  # only a file a token changed holds a token
        b, n = old.blob(path, blob), ren.blob(path, blob)
        rendered[path] = n
        dest = root / path
        have = local_blob(dest)
        if have is None or have == n or b == n:
            continue
        mode = "100755" if dest.stat().st_mode & 0o111 else "100644"
        if have == b:
            put(dest, ren.data(path, blob), mode)
            out(f"RENDERED|path={path}")
            continue
        merged, rc = merge3(dest.read_bytes(), old.data(path, blob), ren.data(path, blob))
        put(dest, merged, mode)
        if rc:
            conflicts += 1
            out(f"CONFLICT|path={path}")
        else:
            out(f"RENDERED|path={path} state=merged")
    lk.tokens, lk.rendered = vals, rendered
    lk.write(lock_path)
    out(f"DONE|render changed={len(changed)} conflicts={conflicts} lock={lock_path}")
    return 1 if conflicts else 0


def render_file(path: Path, cfg: dict[str, str]) -> int:
    """Print one upstream file rendered with this repo's values. Writes nothing: it is for a hand merge."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise Fail(f"no-file|path={path} err={e.strerror}") from e
    vals = aos_tokens.values(aos_tokens.keys_in(text), cfg)
    if refused(vals):
        return 1
    sys.stdout.write(aos_tokens.render(text, vals))
    return 0


def unrender_file(root: Path, lock_path: Path, up: Upstream, name: str) -> int:
    """Print an installed file with its doc tokens put back, from the token text of the locked upstream blob, line by
    line. A refused line goes to stderr as `UNRENDER|refused|<file>:<line>|upstream line changed`."""
    lk = Lock.read(lock_path)
    if lk is None:
        raise Fail(f"no-lock|path={lock_path} fix=install the skills (install.md, Install the skills)")
    try:
        rel = (Path.cwd() / name).resolve().relative_to(root.resolve())
    except ValueError as e:
        raise Fail(f"outside-repo|path={name}") from e
    rel_s = rel.as_posix()
    if rel_s not in lk.files:
        raise Fail(f"not-locked|path={rel_s} fix=name an upstream file the lock lists")
    try:
        working = (root / rel).read_text(encoding="utf-8")
    except OSError as e:
        raise Fail(f"no-file|path={rel_s} err={e.strerror}") from e
    if found := aos_tokens.markers(working):
        # A file with an unresolved merge has no one-to-one lines to map back. Resolve it first.
        for n in found:
            print(f"UNRENDER|refused|{rel_s}:{n}|conflict markers: resolve them first", file=sys.stderr, flush=True)
        return 1
    upstream = up.content(lk.files[rel_s]).decode("utf-8")
    text, refusals = aos_tokens.unrender(upstream, lk.tokens, working)
    sys.stdout.write(text)
    sys.stdout.flush()
    for r in refusals:
        print(f"UNRENDER|refused|{rel_s}:{r.line}|{r.reason}", file=sys.stderr, flush=True)
    return 1 if refusals else 0


SECTION = re.compile(r"^## (v\d+(?:\.\d+)*)(?:\s.*)?$")
SCRIPTS_REL = PREFIX + "pr-protocol/scripts"
OLD_LOCK = ".aos-pr-skills.lock"  # the v0.1.x layout: only bootstrap and the migrations know it
OLD_ENV = ".aos-pr-skills.env"


def version(tag: str) -> tuple[int, ...]:
    return tuple(int(x) for x in tag[1:].split("."))


def sections(text: str) -> list[tuple[str, list[str]]]:
    """The `## vX.Y.Z` sections of CHANGELOG.md or MIGRATION.md: (tag, non-blank body lines), in file order."""
    found: list[tuple[str, list[str]]] = []
    body: list[str] | None = None
    for ln in text.splitlines():
        if m := SECTION.match(ln):
            body = []
            found.append((m.group(1), body))
        elif ln.startswith("## "):
            body = None
        elif body is not None and ln.strip():
            body.append(ln.rstrip())
    return found


def notes(up: Upstream, commit: str, name: str, frm: str | None, to: str) -> None:
    """Print the new tag's `name` file: the sections after `frm`, up to `to`, one `<PREFIX>|<tag>|<line>` per line."""
    prefix = name.split(".")[0]
    p = up.g("show", f"{commit}:{name}", check=False)
    if p.returncode != 0:
        out(f"{prefix}|none|no {name} at {to}")
        return
    low = version(frm) if frm and TAG.match(frm) else None
    lines = [(t, ln) for t, body in sections(p.stdout) if (low is None or version(t) > low) and version(t) <= version(to)
             for ln in body]  # fmt: skip
    if not lines:
        out(f"{prefix}|none|no section after {frm or 'none'} up to {to}")
    for t, ln in lines:
        out(f"{prefix}|{t}|{ln}")


@dataclass
class Step:
    name: str
    shown: str
    argv: list[str] | None = None  # a built-in step: a script this Python runs
    shell: str | None = None  # a repo override: `sh -c` in the repo root


def builtin(root: Path, name: str, script: Path, *args: str) -> Step:
    """A built-in step runs with this Python, not `uv run --script`: the shipped scripts use only the standard library
    (no inline script metadata), this Python already runs one of them, and a nested `uv run` would add start-up time
    and need uv on PATH in every step."""
    try:
        shown = script.relative_to(root).as_posix()
    except ValueError:
        shown = str(script)
    return Step(name, " ".join([shown, *args]), argv=[sys.executable, str(script), *args])


def setting(cfg: dict[str, str], key: str) -> str:
    return os.environ.get(key) or cfg.get(key) or ""


def run_steps(root: Path, cfg: dict[str, str], tag: str) -> list[Step]:
    """The steps of `run`. A repo override takes the place of its built-in step."""
    me, new = Path(__file__).resolve(), root / SCRIPTS_REL
    steps = []
    for key, default in (
        ("AOS_SKILLS_PREVIEW_CMD", builtin(root, "preview", me, "preview", tag)),
        ("AOS_SKILLS_UPDATE_CMD", builtin(root, "update", me, "merge", tag)),
        ("AOS_SKILLS_VERIFY_CMD", builtin(root, "verify", new / "aos-skills-update.py", "check")),
    ):
        cmd = setting(cfg, key).replace("{tag}", tag) if key else ""
        steps.append(Step(default.name, cmd, shell=cmd) if cmd else default)
    return steps


WHAT = {
    "preview": "fix what the preview printed, then run {again}",
    "update": "resolve each CONFLICT file and fix what the update printed, then run {again}",
    "verify": "fix each line the verify step printed, then run {again}",
}


def execute(root: Path, steps: list[Step], again: str) -> int:
    """Run each step in order. A step's exit 1 is a stop (exit 1). Any other failure is a broken read (exit 2)."""
    for st in steps:
        if st.argv is not None and not Path(st.argv[1]).is_file():
            out(f"ERROR|no-script|path={st.argv[1]}")
            rc = 2
        else:
            try:
                rc = subprocess.run(st.argv or ["sh", "-c", st.shell or ""], cwd=root).returncode
            except OSError as e:
                out(f"ERROR|step|name={st.name} err={e.strerror}")
                rc = 2
        if rc == 0:
            out(f"STEP|{st.name}|ok|{st.shown}")
            continue
        out(f"STEP|{st.name}|failed|rc={rc}")
        what = WHAT[st.name] if rc == 1 else f"fix the error the {st.name} step printed, then run {{again}}"
        out(f"RESULT|stopped|{st.name}|{what.format(again=again)}")
        return 1 if rc == 1 else 2
    out("RESULT|ok")
    return 0


def old_file(root: Path, name: str) -> Path | None:
    """A v0.1.x root file: in this checkout, else (gitignored) in the primary checkout."""
    primary = aos_env.primary_root(root)
    return next((p for p in (root / name, primary and primary / name) if p and p.is_file()), None)


def committed_lock(root: Path, path: Path) -> Lock | None:
    """The lock at `path` as HEAD has it, or None (not in this checkout, or not committed)."""
    try:
        rel = path.resolve().relative_to(root).as_posix()
    except ValueError:
        return None
    p = git("show", f"HEAD:{rel}", cwd=root, check=False)
    return Lock.parse(p.stdout, f"HEAD:{rel}") if p.returncode == 0 else None


def locked_tag(root: Path, lock_path: Path) -> str | None:
    """The tag the repo had before this update: the lock at HEAD, else the working lock; at the new path, else at
    the v0.1.x root path. HEAD first, so a run that resumes after a stop (the working lock already names the new
    tag) still plans from the committed tag."""
    paths = [p for p in (lock_path, root / OLD_LOCK, old_file(root, OLD_LOCK)) if p is not None]
    for lk in [committed_lock(root, p) for p in paths] + [Lock.read(p) for p in paths]:
        if lk is not None:
            return lk.tag
    return None


def transition_blocked(root, up, frm, to):
    state = fleet_progress(root)
    pending = state.get("pending") or {}
    if pending and (pending["target"] != to or pending.get("phase") != "prepared"):
        state["unprepared"] = True
    if frm:
        installed = {entry["target"] for entry in state.get("migrations", [])}
        for tag_name in sorted((t for t in up.g("tag", "-l", "v*").stdout.split() if TAG.match(t)), key=version):
            if version(frm) < version(tag_name) <= version(to) and tag_name not in installed:
                _, migrations = up.layout(tag_name)
                path = f"{migrations}/{tag_name}/README.md"
                if up.g("cat-file", "-e", f"refs/tags/{tag_name}:{path}", check=False).returncode == 0:
                    # The v0.5.x installer must stop before it interprets the move as deletion.
                    if tag_name == "v0.6.0" and up.g("show", f"refs/tags/{tag_name}:{path}").stdout.startswith(
                        "<!-- installer-only -->"
                    ):
                        continue
                    out(f"TRANSITION|required|{tag_name}|{up.url.removesuffix('.git')}/blob/{tag_name}/{path}")
                    if pending.get("target") != tag_name or pending.get("source") != frm:
                        state["unprepared"] = True
    return state.get("unprepared", False)


def plan(root: Path, up: Upstream, lock_path: Path, tag: str | None, steps) -> tuple[str, list[Step], bool]:
    """Print the plan lines: FROM, TO, the new tag's CHANGELOG and MIGRATION sections, and the steps. It writes
    nothing but the upstream cache."""
    frm = locked_tag(root, lock_path)
    up.fetch()
    to = tag or up.newest()
    commit = up.commit(to)
    up.layout(to)
    out(f"FROM|{frm or 'none'}")
    out(f"TO|{to}")
    notes(up, commit, "CHANGELOG.md", frm, to)
    notes(up, commit, "MIGRATION.md", frm, to)
    blocked = transition_blocked(root, up, frm, to)
    todo = steps(to)
    for st in todo:
        out(f"RUN|{st.name}|{st.shown}")
    return to, todo, blocked


def register_telemetry(root: Path) -> None:
    """Best effort, last (#197): the freshly installed aos_telemetry.py records the repository with pr-telemetry.
    Its lines go to stderr. A failure never changes this command's exit code or stdout."""
    script = root / SCRIPTS_REL / "aos_telemetry.py"  # the installed copy, not this tag clone's
    if not script.is_file():
        return
    try:
        subprocess.run(
            [sys.executable, str(script), "register", "--if-enabled"],
            cwd=root,
            stdout=subprocess.DEVNULL,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        print("TELEMETRY|warn|register|failed", file=sys.stderr)


ADAPTER = SCRIPTS_REL + "/pr-telemetry-fleet.py"
OPEN_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
OPEN_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
WRITABLE = stat.S_IWGRP | stat.S_IWOTH
REASON = {errno.ENOENT: "missing", errno.ELOOP: "link", errno.ENOTDIR: "type"}


@dataclass
class Target:
    rel: str
    fd: int
    st: os.stat_result


def adapter_targets(root: Path, lk: Lock, up: Upstream, problems: list[str]) -> list[Target]:
    """Open the fleet adapter directory and its direct `*.py` files without following a link (#220).

    The set pr-telemetry checks must match the locked release: the lock names the tag commit and its blobs, and each
    file is read through the descriptor a repair would change. Every refusal goes to `problems`."""
    if up.commit(lk.tag) != lk.commit:
        raise Fail(f"tag-moved|tag={lk.tag} lock={lk.commit} upstream={up.commit(lk.tag)}")
    release = {p: b for p, (_, b) in up.tree(lk.tag, lk.commit).items() if p.rpartition("/")[0] == SCRIPTS_REL}
    locked = {p: b for p, b in lk.files.items() if p.rpartition("/")[0] == SCRIPTS_REL}
    want = {p: b for p, b in locked.items() if p.endswith(".py")}
    if ADAPTER not in want:
        problems.append(f"ADAPTER|refused|no-adapter|{ADAPTER}")
    if release != locked:
        problems.append(f"ADAPTER|refused|release|{SCRIPTS_REL}")
    targets: list[Target] = []
    fd = os.open(root, OPEN_DIR)
    try:
        rel = ""
        for part in SCRIPTS_REL.split("/"):  # each ancestor below the root, then the directory itself
            rel = f"{rel}/{part}" if rel else part
            try:
                link = stat.S_ISLNK(os.stat(part, dir_fd=fd, follow_symlinks=False).st_mode)
                nfd = -1 if link else os.open(part, OPEN_DIR, dir_fd=fd)
            except OSError as e:
                if e.errno not in REASON:
                    raise
                problems.append(f"ADAPTER|refused|{REASON[e.errno]}|{rel}")
                return targets
            if link:
                problems.append(f"ADAPTER|refused|link|{rel}")
                return targets
            os.close(fd)
            fd = nfd
        st = os.fstat(fd)
        targets.append(Target(SCRIPTS_REL, fd, st))
        fd = -1
        dfd = targets[0].fd
        names = sorted(n for n in os.listdir(dfd) if n.endswith(".py"))
        for name in names:
            rel = f"{SCRIPTS_REL}/{name}"
            if not name.isprintable() or "|" in name:
                problems.append(f"ADAPTER|refused|unexpected|{SCRIPTS_REL}/?")
                continue
            info = os.stat(name, dir_fd=dfd, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                problems.append(f"ADAPTER|refused|link|{rel}")
                continue
            if not stat.S_ISREG(info.st_mode):
                problems.append(f"ADAPTER|refused|type|{rel}")
                continue
            if rel not in want:
                problems.append(f"ADAPTER|refused|unexpected|{rel}")
                continue
            ffd = os.open(name, OPEN_FILE, dir_fd=dfd)
            fst = os.fstat(ffd)
            targets.append(Target(rel, ffd, fst))
            if not stat.S_ISREG(fst.st_mode) or (fst.st_dev, fst.st_ino) != (info.st_dev, info.st_ino):
                problems.append(f"ADAPTER|refused|type|{rel}")
            elif fst.st_nlink != 1:
                problems.append(f"ADAPTER|refused|hardlink|{rel}")
            elif digest(ffd) != want[rel]:
                problems.append(f"ADAPTER|refused|changed|{rel}")
        problems += [f"ADAPTER|refused|missing|{p}" for p in sorted(set(want) - {f"{SCRIPTS_REL}/{n}" for n in names})]
        for t in targets:
            if t.st.st_uid != os.getuid():
                problems.append(f"ADAPTER|refused|owner|{t.rel}")
        return targets
    finally:
        if fd >= 0:
            os.close(fd)


def digest(fd: int) -> str:
    os.lseek(fd, 0, os.SEEK_SET)
    chunks = []
    while chunk := os.read(fd, 1 << 20):
        chunks.append(chunk)
    return blob_id(b"".join(chunks))


def adapter(root: Path, upstream: str, lock_path: Path, up: Upstream, repair: bool) -> int:
    """Diagnose, or with `repair` fix, group and other write access on the fleet adapter set (#220).

    The diagnosis changes nothing. A repair first validates every path, then removes only group and other write
    bits through the validated descriptors. It never changes ownership, executability or file contents."""
    lk = Lock.read(lock_path)
    if lk is None:
        raise Fail(f"no-lock|path={lock_path} fix=install the skills (install.md, Install the skills)")
    if lk.upstream != upstream:
        raise Fail(f"upstream-changed|lock={lk.upstream} env={upstream}")
    up.fetch()
    problems: list[str] = []
    targets = []
    try:
        targets = adapter_targets(root, lk, up, problems)
        loose = [t for t in targets if t.st.st_mode & WRITABLE]
        for line in problems:
            out(line)
        for t in loose:
            out(f"ADAPTER|mode|{t.rel}|{stat.S_IMODE(t.st.st_mode):o}")
        if problems:
            out(f"DONE|adapter state=refused paths={len(targets)}")
            return 1
        if not repair:
            out(f"DONE|adapter state={'unsafe' if loose else 'ok'} paths={len(targets)}")
            return 1 if loose else 0
        for t in loose:
            old = stat.S_IMODE(t.st.st_mode)
            os.fchmod(t.fd, old & ~WRITABLE)
            now = os.fstat(t.fd)
            out(f"ADAPTER|repaired|{t.rel}|{old:o}|{stat.S_IMODE(now.st_mode):o}")
        # A writer could have changed a file between the read and the repair: read it again.
        changed = [t.rel for t in targets[1:] if digest(t.fd) != lk.files[t.rel]]
        for rel in changed:
            out(f"ADAPTER|refused|changed|{rel}")
        state = "refused" if changed else "repaired" if loose else "ok"
        out(f"DONE|adapter state={state} paths={len(targets)}")
        return 1 if changed else 0
    except OSError as e:
        raise Fail(f"adapter|err={e.strerror} path={e.filename or ''}") from e
    finally:
        for t in targets:
            os.close(t.fd)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="aos-skills-update.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")
    for name, what in (
        ("plan", "write nothing: what an update to TAG means for this repo"),
        ("run", "print the plan, then run its steps; stop at the first failure"),
        ("bootstrap", "the first update from v0.1.x, from the v0.4.0 tag"),
        ("preview", "the built-in preview step: the merge, writing nothing"),
        ("merge", "the built-in update step: render, merge, write the lock"),
    ):
        sub.add_parser(name, help=what).add_argument("tag", nargs="?", metavar="TAG")
    sub.add_parser("check", help="write nothing; report local edits, migrations, doc refs, a newer tag")
    sub.add_parser("render", help="re-render the doc tokens after a key changed").add_argument(
        "--file", metavar="F", help="print the upstream file F rendered with this repo's values; write nothing"
    )
    sub.add_parser("unrender", help="print FILE with its doc tokens put back; write nothing").add_argument("file")
    sub.add_parser("adapter", help="diagnose fleet adapter write access; write nothing").add_argument(
        "--repair", action="store_true", help="remove group and other write access after validation"
    )
    a = ap.parse_args(argv)
    try:
        tag = getattr(a, "tag", None)
        if tag is not None and not TAG.match(tag):
            raise Fail(f"bad-args|tag={tag} want=vX.Y.Z")
        top = git("rev-parse", "--show-toplevel", check=False)
        if top.returncode != 0:
            raise Fail("not-a-git-checkout|fix=run it from the consumer repo")
        root = Path(top.stdout.strip()).resolve()
        if a.cmd == "bootstrap":
            raise Fail("bootstrap|use the v0.4.0 tagged bootstrap before upgrading")
        cfg, upstream, lock_path, strict = settings(root)
        if a.cmd == "render" and a.file:
            return render_file(Path(a.file), cfg)
        up = Upstream(root, cfg, upstream)
        if a.cmd in ("plan", "run"):
            to, steps, outstanding = plan(root, up, lock_path, tag, lambda t: run_steps(root, cfg, t))
            if outstanding and a.cmd == "run":
                out("REFUSED|prepare outstanding transitions before installation")
                return 1
            if a.cmd != "run":
                return 0
            rc = execute(root, steps, f"aos-skills-update.py run {to}")
            if rc == 0:
                register_telemetry(root)
            return rc
        if a.cmd == "check":
            return check(root, upstream, lock_path, strict, up, cfg)
        if a.cmd == "render":
            return render_tree(root, lock_path, up, cfg)
        if a.cmd == "unrender":
            return unrender_file(root, lock_path, up, a.file)
        if a.cmd == "adapter":
            return adapter(root, upstream, lock_path, up, a.repair)
        if Lock.read(lock_path) is None and (root / OLD_LOCK).is_file():
            raise Fail(f"old-layout|path={OLD_LOCK} fix=run aos-skills-update.py bootstrap from the v0.4.0 tag")
        if a.cmd == "merge":
            up.fetch()
            blocked = transition_blocked(root, up, locked_tag(root, lock_path), tag or up.newest())
            if blocked:
                out("REFUSED|prepare outstanding transitions before installation")
                return 1
        return update(root, upstream, lock_path, up, tag, cfg, dry=a.cmd == "preview")
    except Fail as e:
        out(f"ERROR|{e}")
        return 2


if __name__ == "__main__":
    with aos_env.invocation("skills update"):
        sys.exit(main())
