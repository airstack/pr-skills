#!/usr/bin/env -S uv run --script
"""aos-skills-update.py — install, update and check the pr-* skills from their upstream repo (#88).

    aos-skills-update.py plan [TAG]          write nothing: what an update to TAG means for this repo
    aos-skills-update.py run [TAG]           print the plan, then run its steps in order; stop at the first failure
    aos-skills-update.py check               write nothing; report local edits, patches, pending repo migrations,
                                             doc tokens, missing doc refs and a newer tag
    aos-skills-update.py render [--file F]   re-render the doc tokens after a change to an AOS_DOC_* key; with
                                             --file, print the upstream file F rendered with this repo's values
    aos-skills-update.py unrender F          print the installed file F with its doc tokens put back, for an upstream PR
    aos-skills-update.py bootstrap [TAG]     the first update from v0.1.x; run it from a clone of the new tag
    aos-skills-update.py preview [TAG]       the built-in preview step of run: the merge, but it writes nothing
    aos-skills-update.py merge [TAG]         the built-in update step of run: render, merge, write the lock
TAG defaults to the newest v* tag (bootstrap: the tag of the clone it runs from).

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

The steps of run: preview, update, migrate (the new tree's aos-skills-migrate.py, both parts), verify. bootstrap
runs the clone's aos-skills-migrate.py first (`migrate-clone`), then the built-in update, migrate and verify. It
takes no repo override: an old wrapper calls the old tool. It finds a v0.1.x lock at the old root path too.

The lock holds `upstream`, `tag`, `commit`, one `file <blob> <path>` line per upstream file, the doc-token lines,
and the `patch <path> <url>` lines people add. An update merges each file three ways (base: the locked tag, local:
the working file, upstream: the new tag), keeps files the lock does not list, and drops every patch line.

Doc tokens (#87, aos_tokens.py): a Markdown file's `{{AOS_DOC_<NAME>}}` renders to the key's path. The lock records
`token <KEY> <value>` per key the tree uses, and `rendered <blob> <path>` per file a token changed. Render, then
merge: the base is the locked tag rendered with the locked values, upstream is the new tag rendered with the current
values. So token lines never read as local edits. check compares each file with its `rendered` blob (no fetch).

Output, one fact per line: UPDATED|, REMOVED|, LOCAL|, CONFLICT|, PATCH|, BEHIND|, DONE|, WARN|, ERROR|, and:
  FROM|<locked tag or none>  TO|<tag>                       plan, run, bootstrap
  CHANGELOG|<tag>|<line>   MIGRATION|<tag>|<line>           the new tag's CHANGELOG.md and MIGRATION.md sections
                                                           after FROM, up to TO; `CHANGELOG|none|<why>` if none
  RUN|<step>|<cmd>                                         plan, run, bootstrap: each step, in order
  STEP|<step>|ok|<cmd>   STEP|<step>|failed|rc=<n>         run, bootstrap: after each step
  RESULT|ok   RESULT|stopped|<step>|<what to do>           run, bootstrap: the last line
  PREVIEW|<line>                                           preview: a line the merge would print
  MIGRATE|pending|<id>|repo|run aos-skills-migrate.py      check: a repo migration not yet run (#86)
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
Exit: 0 done; 1 a stop: a conflict, a refused token value, a pending repo migration, a missing ref, an unrendered or
stale token or conflict markers (check), a refused line (unrender), under strict mode an edit or added file with no
patch line, or a step of run or bootstrap that exited 1; 2 an error (a broken read), or a step that exited with any
other code.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import aos_env  # noqa: E402
import aos_migrate  # noqa: E402
import aos_tokens  # noqa: E402

PREFIX = ".agents/skills/"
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

    def tree(self, commit: str) -> dict[str, tuple[str, str]]:
        """{path: (mode, blob)} for every file under PREFIX at the commit."""
        files = {}
        for ln in self.g("ls-tree", "-r", commit, "--", PREFIX).stdout.splitlines():
            meta, path = ln.split("\t", 1)
            mode, kind, blob = meta.split()
            if kind == "blob":
                files[path] = (mode, blob)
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


def check(root: Path, upstream: str, lock_path: Path, strict: bool, up: Upstream, cfg: dict[str, str]) -> int:
    try:
        pending = aos_migrate.pending(root, "repo")
    except Exception as e:  # noqa: BLE001 - a migration's state check that fails is a broken read
        raise Fail(f"migrate-check|{type(e).__name__}: {e}") from e
    for mid in pending:
        # A missed repo migration must not merge. Machine parts are not judged: CI has no primary of a teammate.
        out(f"MIGRATE|pending|{mid}|repo|run aos-skills-migrate.py")
    lk = Lock.read(lock_path)
    if lk is None:
        if pending:
            return 1
        raise Fail(f"no-lock|path={lock_path} fix=install the skills (install.md, Install the skills)")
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
    return 1 if (strict and bad) or pending or docs else 0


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
    new = up.tree(new_commit)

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
                continue
            if have is None:
                if b is None or b != n:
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
SCRIPTS_REL = ".agents/skills/pr-protocol/scripts"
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
    """The steps of `run`. A repo override takes the place of its built-in step. migrate is always the new tree's."""
    me, new = Path(__file__).resolve(), root / SCRIPTS_REL
    steps = []
    for key, default in (
        ("AOS_SKILLS_PREVIEW_CMD", builtin(root, "preview", me, "preview", tag)),
        ("AOS_SKILLS_UPDATE_CMD", builtin(root, "update", me, "merge", tag)),
        ("", builtin(root, "migrate", new / "aos-skills-migrate.py")),
        ("AOS_SKILLS_VERIFY_CMD", builtin(root, "verify", new / "aos-skills-update.py", "check")),
    ):
        cmd = setting(cfg, key).replace("{tag}", tag) if key else ""
        steps.append(Step(default.name, cmd, shell=cmd) if cmd else default)
    return steps


def bootstrap_steps(root: Path, tag: str) -> list[Step]:
    """The steps of `bootstrap`: the clone's migrations first, then the built-in steps. No repo override: an old
    wrapper calls the old tool, which can neither render tokens nor run migrations."""
    me, new = Path(__file__).resolve(), root / SCRIPTS_REL
    return [
        builtin(root, "migrate-clone", HERE / "aos-skills-migrate.py"),
        builtin(root, "update", me, "merge", tag),
        builtin(root, "migrate", new / "aos-skills-migrate.py"),
        builtin(root, "verify", new / "aos-skills-update.py", "check"),
    ]


WHAT = {
    "preview": "fix what the preview printed, then run {again}",
    "update": "resolve each CONFLICT file and fix what the update printed, then run {again}",
    "migrate-clone": "do what the MIGRATE line says, then run {again}",
    "migrate": "do what the MIGRATE line says, then run {again}",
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


def plan(root: Path, up: Upstream, lock_path: Path, tag: str | None, steps) -> tuple[str, list[Step]]:
    """Print the plan lines: FROM, TO, the new tag's CHANGELOG and MIGRATION sections, and the steps. It writes
    nothing but the upstream cache."""
    frm = locked_tag(root, lock_path)
    up.fetch()
    to = tag or up.newest()
    commit = up.commit(to)
    out(f"FROM|{frm or 'none'}")
    out(f"TO|{to}")
    notes(up, commit, "CHANGELOG.md", frm, to)
    notes(up, commit, "MIGRATION.md", frm, to)
    todo = steps(to)
    for st in todo:
        out(f"RUN|{st.name}|{st.shown}")
    return to, todo


def own_tag(root: Path) -> str | None:
    """The tag of the clone this tool runs from, for bootstrap. None when it runs from the repo itself."""
    top = git("rev-parse", "--show-toplevel", cwd=HERE, check=False)
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() == root:
        return None
    p = git("describe", "--tags", "--exact-match", "HEAD", cwd=HERE, check=False)
    t = p.stdout.strip()
    return t if p.returncode == 0 and TAG.match(t) else None


def bootstrap_settings(root: Path) -> tuple[dict[str, str], str, Path]:
    """Before the migrations run, a v0.1.x repo has its env file at the old root path."""
    cfg = aos_env.config(root)
    if not aos_env.env_file(root).is_file() and (old := old_file(root, OLD_ENV)) is not None:
        cfg = {"AOS_DIR": ".aos", **aos_env.read_env(old)}  # .aos/ was the v0.1.x state dir
    upstream = os.environ.get("AOS_SKILLS_UPSTREAM") or cfg.get("AOS_SKILLS_UPSTREAM") or DEFAULT_UPSTREAM
    return cfg, upstream, aos_env.lock_file(root, cfg)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="aos-skills-update.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")
    for name, what in (
        ("plan", "write nothing: what an update to TAG means for this repo"),
        ("run", "print the plan, then run its steps; stop at the first failure"),
        ("bootstrap", "the first update from v0.1.x, from a clone of the new tag"),
        ("preview", "the built-in preview step: the merge, writing nothing"),
        ("merge", "the built-in update step: render, merge, write the lock"),
    ):
        sub.add_parser(name, help=what).add_argument("tag", nargs="?", metavar="TAG")
    sub.add_parser("check", help="write nothing; report local edits, migrations, doc refs, a newer tag")
    sub.add_parser("render", help="re-render the doc tokens after a key changed").add_argument(
        "--file", metavar="F", help="print the upstream file F rendered with this repo's values; write nothing"
    )
    sub.add_parser("unrender", help="print FILE with its doc tokens put back; write nothing").add_argument("file")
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
            cfg, upstream, lock_path = bootstrap_settings(root)
            if locked_tag(root, lock_path) is None:
                raise Fail(f"no-lock|path={lock_path} fix=a fresh install uses run (install.md, Install the skills)")
            own = own_tag(root)
            if own is None and tag is None:
                raise Fail("no-clone-tag|fix=run bootstrap from a clone of the new tag, or name the TAG")
            if own is not None and tag is not None and tag != own:
                raise Fail(f"tag-mismatch|clone={own} tag={tag} fix=clone {tag} and run its bootstrap")
            up = Upstream(root, cfg, upstream)
            to, steps = plan(root, up, lock_path, tag or own, lambda t: bootstrap_steps(root, t))
            return execute(root, steps, f"aos-skills-update.py bootstrap {to}")
        cfg, upstream, lock_path, strict = settings(root)
        if a.cmd == "render" and a.file:
            return render_file(Path(a.file), cfg)
        up = Upstream(root, cfg, upstream)
        if a.cmd in ("plan", "run"):
            to, steps = plan(root, up, lock_path, tag, lambda t: run_steps(root, cfg, t))
            return execute(root, steps, f"aos-skills-update.py run {to}") if a.cmd == "run" else 0
        if a.cmd == "check":
            return check(root, upstream, lock_path, strict, up, cfg)
        if a.cmd == "render":
            return render_tree(root, lock_path, up, cfg)
        if a.cmd == "unrender":
            return unrender_file(root, lock_path, up, a.file)
        if Lock.read(lock_path) is None and (root / OLD_LOCK).is_file():
            raise Fail(f"old-layout|path={OLD_LOCK} fix=run aos-skills-update.py bootstrap from a clone of the new tag")
        return update(root, upstream, lock_path, up, tag, cfg, dry=a.cmd == "preview")
    except Fail as e:
        out(f"ERROR|{e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
