#!/usr/bin/env python3
"""aos-read-protocol.py — print a fleet role's required reads, and register the seat.

Usage: aos-read-protocol.py <role skill> [--launched-by <role>] [--harness <h>] [--t3 yes|no]
                            [--list] [--page N] [--max-chars N] [--new | --seat ID] [--recover] [--preview]

  <role skill>        a skill in pr-protocol's Roles table, for example pr-implementer
  --launched-by <r>   this seat was started by role <r> (its brief says so): a setup stop does not stop it
  --harness <h>       the harness to print for: claude, codex, grok or antigravity (default: detected)
  --t3 yes|no         under T3 or not (default: detected)
  --list              print the resolved entries and where each comes from, with no text
  --page N            print page N (default 1)
  --max-chars N       the page size in characters (default 25000, under Claude Code's 30k Bash output limit)
  --new               start a root with --model and --effort. Reuse --request ID on retry
  --seat ID           bind an assignment, optionally checking --issue, --pr, --board and --lane
  --recover           resume a verified binding when its reads are current
  --preview           read-only: show what the agent would see; write no file, run no migration, register nothing

What it prints, in order:
  RUNTIME|harness=<h>|t3=yes|no
  BINDING|seat=…|execution=…|skill=…|mode=…|lane=…|parent=…
  SETUP|<state>[|stop|go|note|<detail>]   `aos-setup.py check`, one line per true state
  ROLE|unsupported|<role>|needs t3        a role this runtime cannot serve
  SEAT|registered|role=…|roleKey=…|compactAt=…|compactMax=…|autoCompact=…   this session's seat record
  SEAT|kept|role=<other>                  the record holds another role: nothing changed
  SEAT|none|read role / SEAT|none|no session id / SEAT|none|no t3: … (Claude Code with no T3) / SEAT|preview|…
  AOS|launcher=<quoted absolute path>     copy this value into briefs and recovery commands when installed
  ==> <path>[#<heading>] (lines a-b of n)  then the numbered lines, for each entry
  READ|missing|<entry>|<why>              an entry whose file or heading is not there (the run goes on)
  PAGE|<n>/<m>|next=<command> --page <n+1>   the text goes on: run the next command
  READ|done|files=<n>|chars=<n>           the last page
Later pages reuse the binding. The last page records the completed reads.

The reads come from config.json (`requiredReads` in the role entry, else "*", else the built-in list; #145). An entry
is a path from the repo root, `<path>#<heading>` (one Markdown section), or `@runbook`: the role's runbook, written to
`<aos dir>/runtime/<harness>[-t3]-<role>-<hash8>.md` (its operations from `runtime/`, then `## TOOLS`, #117).

Reads env:  AOS_RUNTIME, AOS_T3 (detection), T3CODE_THREAD_ID, CLAUDE_CODE_SESSION_ID (thread and session ids),
            AOS_PR_SKILLS_ENV, AOS_SKILLS_DIR, AOS_SEATS_DIR, AOS_DIR (paths)
Writes (not with --preview):
            <aos dir>/fleet.json                                    execution binding and read digest
            <aos dir>/runtime/<harness>[-t3]-<role>-<hash8>.md       the runbook
            <aos dir>/fleet/seats/<session>.json                     the seat record
Exit: 0 printed; 1 unknown role, unsupported role, or a setup stop; 2 usage or a broken read.
"""

from __future__ import annotations

import argparse
import os
import shlex
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aos_binding  # noqa: E402
import aos_state  # noqa: E402
import aos_env  # noqa: E402
import aos_models  # noqa: E402
import aos_protocol  # noqa: E402
import aos_runtime  # noqa: E402

KEEP_DAYS = 7
MAX_CHARS = 25_000


class Usage(Exception):
    pass


def setup_lines(role: str, launched_by: str | None, preview: bool) -> tuple[list[str], bool]:
    """`SETUP|` lines from `aos-setup.py check` (#90), and whether this session stops."""
    base = aos_models.here()
    if aos_env.checkout_root(base) is None:
        return [], False
    try:
        setup, stop = aos_models.setup_lines(role, launched_by, base)
    except Exception as e:  # noqa: BLE001 - the loader never crashes on a setup file: it says broken
        owner = not launched_by and role not in aos_models.NEVER_STOP
        setup = [f"SETUP|broken|{'stop' if owner else 'go'}|setup check failed: {type(e).__name__}"]
        stop = owner
    return setup, stop


def policy() -> dict | None:
    try:
        data = aos_models.read_json(aos_models.config_path(aos_models.here()))
    except aos_models.Bad:
        return None
    return data if isinstance(data, dict) else None


def tool_lines(pol: dict | None) -> list[str]:
    """The TOOLS lines (#117): the merged `tools` of config.json. A broken config.json gives the built-in ones."""
    found = aos_models.tools(pol)
    if not found:
        return []
    return ["TOOLS|Run `<command> --help` once before the first use of a tool."] + [
        f"TOOL|{name}|{e['use']}|{e['run']}" for name, e in found.items()
    ]


def runbook_dir() -> Path:
    return aos_env.aos_dir(Path(__file__).resolve().parent) / "runtime"


def write_runbook(text: str, path: Path) -> None:
    """Write `text` to `path`, atomically; prune runbooks not written for KEEP_DAYS."""
    d = path.parent
    d.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        os.utime(path)  # "written" again: the prune keeps it
    else:
        fd, tmp = tempfile.mkstemp(dir=d, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    cutoff = time.time() - KEEP_DAYS * 86400
    for old in d.iterdir():
        try:
            if old != path and old.is_file() and old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            pass


def shown(path: Path, root: Path) -> str:
    """A path as the output names it: from the repo root when it is under it, with `/` on every platform."""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def numbered(lines: list[str], first: int) -> list[str]:
    return [f"{n:>6}\t{line}" for n, line in enumerate(lines, first)]


def blocks(entries: list[tuple[str, str]], name: str, harness: str, t3: bool, pol: dict | None, root: Path,
           write: bool) -> tuple[list[str], int, list[str]]:  # fmt: skip
    """(the output lines of every entry, the number of entries printed, the READ|missing lines)."""
    out: list[str] = []
    missing: list[str] = []
    files = 0
    for entry, _src in entries:
        if entry == "@runbook":
            text = aos_protocol.runbook(name, harness, t3, tools=tool_lines(pol))
            tag = f"{harness}-t3" if t3 else harness
            path = runbook_dir() / f"{tag}-{name}-{text.rstrip().rsplit('|', 1)[1]}.md"
            if write:
                write_runbook(text, path)
            lines = text.splitlines()
            out += [f"==> {path.as_posix()} ({len(lines)} lines)", *numbered(lines, 1)]
            files += 1
            continue
        path = aos_protocol.entry_path(entry, root)
        try:
            with open(path, encoding="utf-8", newline="") as fh:
                lines = fh.read().splitlines()
        except OSError as e:
            missing.append(f"READ|missing|{entry}|{type(e).__name__}: no file {shown(path, root)}")
            continue
        label = shown(path, root)
        if "#" in entry:
            heading = entry.split("#", 1)[1]
            try:
                a, b = aos_protocol.cut(lines, heading)
            except LookupError as e:
                missing.append(f"READ|missing|{entry}|{e}")
                continue
            out += [f"==> {label}#{heading} (lines {a}-{b} of {len(lines)})", *numbered(lines[a - 1 : b], a)]
        else:
            out += [f"==> {label} ({len(lines)} lines)", *numbered(lines, 1)]
        files += 1
    return out, files, missing


def pages(lines: list[str], cap: int) -> list[list[str]]:
    """Split at line boundaries so each page holds at most `cap` characters; a longer line is a page alone."""
    found: list[list[str]] = [[]]
    size = 0
    for line in lines:
        n = len(line) + 1
        if found[-1] and size + n > cap:
            found.append([])
            size = 0
        found[-1].append(line)
        size += n
    return found


def register(
    skill: str, pol: dict | None, launched_by: str | None, harness: str = "", t3: bool = True, execution: str = ""
) -> str:
    """Write this session's seat record (#145): the role, its compaction values, its thread. Returns the SEAT line."""
    import aos_seats
    import aos_seatrec

    name = skill.split(":")[-1].strip().lstrip("/")
    key = aos_models.SKILL_ROLES.get(name, "")
    if not key or aos_models.ROLES[key][0] != "seat" or name in aos_seats.NOT_ROLES:
        return "SEAT|none|read role"
    if no_record := unregistered(harness, t3):
        return no_record
    session = aos_runtime.session_id()
    if not session:
        return "SEAT|none|no session id"
    c = aos_seats.compaction_for(name, Path.cwd())
    path = aos_seatrec.record_path(session)
    with aos_seatrec.locked(path):
        rec = aos_seatrec.load(path)
        if rec.get("role") and rec["role"] != name:
            return f"SEAT|kept|role={rec['role']}"
        rec.update(execution=execution, session=session, thread=aos_runtime.thread_id(), role=name, roleKey=c["roleKey"],
                   compactAt=c["compactAt"], maxAt=c["compactMax"], autoCompact=c["autoCompact"],
                   cwd=str(Path.cwd()), source="read-protocol", readNudge=aos_seats.read_nudge(Path.cwd()))  # fmt: skip
        aos_seatrec.stamp(rec)  # the harness process, as the hook writes it (#140): a fresh record is not "unverified"
        aos_seatrec.save(path, rec)
    return seat_line("registered", name, c)


def seat_line(kind: str, name: str, c: dict) -> str:
    k = aos_models.ktok
    return (f"SEAT|{kind}|role={name}|roleKey={c['roleKey']}|compactAt={k(c['compactAt'])}|"
            f"compactMax={k(c['compactMax'])}|autoCompact={'true' if c['autoCompact'] else 'false'}")  # fmt: skip


def unregistered(harness: str, t3: bool) -> str:
    """The SEAT line of a runtime where a seat must not register, else "". With no T3, Claude Code may run a seat as
    a subagent, which shares its parent's session id: a record would make the parent's session the seat, and give
    it the seat's nudges and notices (#160 review)."""
    return "SEAT|none|no t3: a subagent shares its parent's session id" if harness == "claude" and not t3 else ""


def preview_seat(skill: str, harness: str = "", t3: bool = True) -> str:
    """What a real run would print, with no write (#161 review: the same rules as register)."""
    import aos_seats

    name = skill.split(":")[-1].strip().lstrip("/")
    key = aos_models.SKILL_ROLES.get(name, "")
    if not key or aos_models.ROLES[key][0] != "seat" or name in aos_seats.NOT_ROLES:
        return "SEAT|none|read role"
    if no_record := unregistered(harness, t3):
        return no_record
    return seat_line("preview", name, aos_seats.compaction_for(name, Path.cwd()))


def next_command(argv: list[str], page: int) -> str:
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
        elif a == "--page":
            skip = True
        elif not a.startswith("--page="):
            rest.append(a)
    cmd = Path(sys.argv[0]).as_posix() if sys.argv and sys.argv[0] else "aos-read-protocol.py"
    cli = Path(".aos-pr-skills/aos")
    installed = Path(".agents/skills/pr-protocol/scripts/aos-read-protocol.py")
    prefix = (
        [str(cli), "protocol"]
        if cli.is_file() and os.access(cli, os.X_OK) and installed.resolve() == Path(__file__).resolve()
        else [cmd]
    )
    return shlex.join([*prefix, *rest, "--page", str(page)])


def parse(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("role")
    ap.add_argument("--launched-by", default=None)
    ap.add_argument("--harness", default=None)
    ap.add_argument("--t3", choices=("yes", "no"), default=None)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--page", type=int, default=1)
    ap.add_argument("--max-chars", type=int, default=MAX_CHARS)
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--seat")
    group.add_argument("--new", action="store_true")
    ap.add_argument("--recover", action="store_true")
    ap.add_argument("--request")
    aos_binding.options(ap)
    ap.add_argument("--preview", action="store_true")
    try:
        a = ap.parse_args(argv)
    except SystemExit:
        raise Usage("") from None
    if a.harness is not None and a.harness not in aos_runtime.HARNESSES:
        raise Usage(f"unknown harness {a.harness}: one of {', '.join(aos_runtime.HARNESSES)}")
    if a.request is not None and (not a.new or not a.request.strip()):
        raise Usage("--request needs --new and a nonempty ID")
    if a.page < 1 or a.max_chars < 1000:
        raise Usage("--page is 1 or more; --max-chars is 1000 or more")
    return a


def rules_digest(lines):
    """Hash the actual rendered runbook and configured reads, including consumer policy files."""
    import hashlib

    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def main(argv: list[str]) -> int:
    if any(x in ("-h", "--help") for x in argv):
        print(__doc__.strip())
        return 0
    try:
        a = parse(argv)
    except Usage as e:
        print(__doc__.strip().split("\n\n", 2)[1], file=sys.stderr)
        if str(e):
            print(f"aos-read-protocol.py: {e}", file=sys.stderr)
        return 2
    harness = a.harness or aos_runtime.harness()
    t3 = a.t3 == "yes" if a.t3 else aos_runtime.t3_on()
    print(f"RUNTIME|harness={harness}|t3={'yes' if t3 else 'no'}")
    name = a.role.split(":")[-1].strip().lstrip("/")
    try:
        known = aos_protocol.is_role(name)
    except OSError as e:
        print(f"READ|error|{e}")
        return 2
    if not known:
        print(f"READ|unknown-role|{a.role}")
        return 1
    if a.new or a.seat or a.recover or aos_state.managed():
        print(f"SKILL|{name}")
    seat = run = None
    first = a.page == 1
    write = first and not a.preview
    stop = False
    setup = []
    if first:
        setup, stop = setup_lines(name, a.launched_by, a.preview)
        if stop or a.preview or a.list or not (a.new or a.seat or a.recover or aos_state.managed()):
            for line in setup:
                print(line)
    refused = name in aos_protocol.NEEDS_T3 and not t3
    if refused:
        print(f"ROLE|unsupported|{name}|needs t3")
    if (
        name in aos_models.SKILL_ROLES
        and not (a.preview or a.list or refused or stop)
        and (a.new or a.seat or a.recover or aos_state.managed())
    ):
        try:
            seat, run = aos_binding.bind(a, name)
            print(aos_binding.line(seat, run))
            if first:
                from aos_inbox import operate
                from aos_mail_cli import render

                render(operate(lambda box: box.inbox(include_all=True), binding=(seat, run)))
                if name in ("pr-director", "pr-coordinator"):
                    from aos_activity import enabled

                    if enabled(aos_state.read()):
                        print(
                            f"ACTIVITY|capture|On existing wakes run {aos_env.launcher()} activity read --compact. "
                            "Process facts then ack MARK. See pr-protocol/references/activity.md. "
                            "Keep all delivery and verify current state."
                        )
            if a.request:
                if "--request" in argv:
                    i = argv.index("--request")
                    argv = argv[:i] + argv[i + 2 :]
                else:
                    argv = [arg for arg in argv if not arg.startswith("--request=")]
            argv = [arg for arg in argv if arg != "--new"]
            if not a.seat:
                argv += ["--seat", seat["id"]]
            if first and run.get("setup") != setup:
                for line in setup:
                    print(line)
        except aos_state.Refused as exc:
            print(f"REFUSED|{exc}")
            return 1
        except (OSError, TimeoutError, ValueError, KeyError) as exc:
            print(f"INSTRUMENT|{exc}")
            return 2
    pol = policy()
    if run and first and run.get("setup") != setup:
        with aos_state.transaction() as d:
            live = aos_binding.active(d["seats"][seat["id"]])
            if not live or live["id"] != run["id"]:
                raise aos_state.Refused("execution changed during setup")
            live["setup"] = setup
    if first and not (a.list or refused or stop or (run and a.recover)):
        try:
            print(
                preview_seat(name, harness, t3)
                if a.preview
                else register(name, pol, a.launched_by, harness, t3, run["id"] if run else "")
            )
        except Exception as e:  # noqa: BLE001 - registration never stops the reads
            print(f"SEAT|none|{type(e).__name__}: {e}")
    if launcher := aos_env.installed_launcher(Path(__file__).parent):
        print(f"AOS|launcher={shlex.quote(str(launcher))}")
    entries = aos_models.required_reads(pol, name)
    root = aos_env.checkout_root(Path.cwd()) or aos_env.checkout_root(Path(__file__).resolve().parent) or Path.cwd()
    if a.list:
        for entry, src in entries:
            print(f"LIST|{entry}|{src}")
        print(f"READ|done|files={len(entries)}|chars=0")
        return 1 if refused or stop else 0
    try:
        lines, files, missing = blocks(entries, name, harness, t3, pol, root, write)
    except (OSError, LookupError) as e:
        print(f"READ|error|{e}")
        return 2
    if seat and name == "pr-coordinator":
        mode = seat["mode"]
        lines.insert(0, f"MODE|{mode}|scope={seat['scope']}")
        if mode == "board":
            rules = Path(__file__).resolve().parents[2] / "pr-coordinator/references/board-mode.md"
            lines += rules.read_text().splitlines()
    digest = rules_digest(lines)
    if (
        run
        and first
        and a.recover
        and not missing
        and run.get("version") == aos_binding.version()
        and run.get("rules") == digest
        and run.get("setup") == setup
    ):
        scope = seat["scope"]
        pointer = (
            f"pr-{scope['pr']}" if scope.get("pr") else f"issue-{scope['issue']}" if scope.get("issue") else "fleet"
        )
        print(f"RECOVER|{seat['mode']}|scope={scope}|read <state>/{pointer}/ handoff and resume its next step")
        return 0
    paged = pages(lines, a.max_chars)
    if a.page > len(paged):
        print(f"READ|error|page {a.page} of {len(paged)}")
        return 2
    for line in missing if first else []:
        print(line)
    for line in paged[a.page - 1]:
        print(line)
    if a.page < len(paged):
        print(f"PAGE|{a.page}/{len(paged)}|next={next_command(argv, a.page + 1)}")
    else:
        if run and not missing:
            with aos_state.transaction() as d:
                latest = aos_binding.active(d["seats"][seat["id"]])
                if latest and latest["id"] == run["id"]:
                    latest["rules"] = digest
                    latest["version"] = aos_binding.version()
                    if first:
                        latest["setup"] = setup
                else:
                    raise aos_state.Refused("execution changed during load")
        print(f"READ|done|files={files}|chars={sum(len(ln) + 1 for ln in lines)}")
    return 1 if refused or stop else 0


if __name__ == "__main__":
    with aos_env.invocation("protocol"):
        try:
            sys.exit(main(sys.argv[1:]))
        except aos_state.Refused as exc:
            print(f"REFUSED|{exc}")
            sys.exit(1)
        except (KeyError, ValueError, TimeoutError, OSError) as exc:
            print(f"INSTRUMENT|{exc}")
            sys.exit(2)
