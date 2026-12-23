"""Compact view of one agent session. Reads the local transcript and state only."""

import json
import os
import re
from collections import Counter
from datetime import UTC, datetime

from aos.adapters import transcripts
from aos.adapters.redact import secrets
from aos.core import Failure

PAGE = 12000
WIDTH = 150
JSON_CALLS = 100

HOME = os.path.expanduser("~")
LINKED = re.compile(r"""["']?\$\(dirname ["\\]*\$\(git rev-parse[^)]*\)["\\]*\)/\.aos/aos["']?""")
LAUNCHER = re.compile(r"""["']?[^\s"'=;|&()`]*\.aos/aos\b["']?""")
VARIABLE = re.compile(r"""\b(\w+)=aos\s*(?:;|&&|\n)\s*""")
HEREDOC = re.compile(r"<<-?\s*([\"']?)(\w+)\1([^\n]*)\n.*?(?:\n\s*\2[ \t]*(?=\n|$|\))|\Z)", re.S)
OPERATORS = ";&|()<>\n"
TOKEN = re.compile(r"""[;&|()<>\n]+|(?:[^\s;&|()<>"'\\]+|\\.|"(?:[^"\\]|\\.)*"|'[^']*')+|["'\\]""", re.S)
QUOTED = re.compile(r"""'([^']*)'|"((?:[^"\\]|\\.)*)"|\\(.)""", re.S)
READERS = {"cat", "head", "tail", "sed", "nl", "less", "more", "bat", "awk"}
PREFIXES = {"do", "then", "else", "{", "!", "time", "exec", "env", "command", "nohup", "sudo", "if", "while"}
ASSIGNMENT = re.compile(r"\w+=")
PART = re.compile(r"(#[^#]*|:\d+(?:-\d*)?|:/.*/)$")
BLOCK = re.compile(r"(?m)^==> (.+?) \((?:lines |outline|no matches|empty file)")
GUIDE = re.compile(r"(?m)^(?:Source: \S+ · (\S+)|<!-- aos:source (.+?)(?: · parts for other setups left out)? -->)$")
REFUSED = re.compile(r"(?m)^error: .* \[([A-Z_]+)\]$")
NOISE = re.compile(r"\s*(?:\[aos:call:|==> |Exit code \d+\s*$|Session cwd|Shell cwd|Wall time|Script completed|Output:|"
                   r"<persisted-output>|Output too large|Preview \(first|total \d+$|[-=]{3,}|[{}\[\]()\s]*$)")


# --- text -----------------------------------------------------------------

def clip(text, width):
    return text if len(text) <= width else text[:width - 1].rstrip() + "…"


def size(n):
    return str(n) if n < 1000 else f"{n / 1000:.1f}K" if n < 999950 else f"{n / 1e6:.1f}M"


def clock(seconds):
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def tail(path, width):
    return path if len(path) <= width else "…" + path[1 - width:]


def tidy(text, cwd=None):
    """Redact first, so that no later cut can hide half of a secret."""
    text = secrets(text)
    text = re.sub(r"[^\s\"'=]*/(tool-results|tasks)/", r"\1/", text)
    if cwd:
        text = re.sub(rf"{re.escape(cwd)}(?=/)", ".", text)
    text = re.sub(rf"{re.escape(HOME)}(?![\w.-])", "~", text)
    return re.sub(r"[ \t\r]+", " ", re.sub(r"\s*\n\s*", " ⏎ ", text.strip()))


# --- shell ----------------------------------------------------------------

def plain(command):
    """Write every form of the launcher as `aos` and drop the bodies of here-documents."""
    command = LAUNCHER.sub("aos", LINKED.sub("aos", HEREDOC.sub(r"<<\2\3", command)))
    for name in dict.fromkeys(VARIABLE.findall(command)):
        command = re.sub(rf"\b{name}=aos\s*(?:;|&&|\n)\s*", "", command)
        command = re.sub(rf"[\"']?\$(?:{name}\b|\{{{name}\}})[\"']?", "aos", command)
    return command


def unquote(token):
    return QUOTED.sub(lambda m: next(g for g in m.groups() if g is not None), token)


def shell(command):
    """Simple commands as (operator before it, words, text to show). Not a full shell parser."""
    command = re.sub(r"(?m)^\s*#.*$", "", command.replace("\\\n", " "))
    out, words, text, before, skip = [], [], [], "", ""
    for token in [*TOKEN.findall(command), ";"]:
        if not token.strip(OPERATORS):
            if ("<" in token or ">" in token) and "(" not in token:
                skip = token
                if text and text[-1].isdigit():
                    skip = text.pop() + token  # The 2 of 2>/dev/null
                    words.pop()
                continue
            if words:
                out.append((before, words, " ".join(text)))
                before = ""
            words, text, before, skip = [], [], (before + token.strip("\n") or ";"), ""
        elif skip:
            if token != "/dev/null" and "&" not in skip:
                text.append(skip + token)
            skip = ""
        else:
            words.append(unquote(token))
            text.append(token)
    return out


def bare(words):
    """Drop the words before the program name."""
    while words and (words[0] in PREFIXES or ASSIGNMENT.match(words[0])):
        words = words[1:]
    if words[:1] == ["timeout"]:
        rest = [w for w in words[1:] if not w.startswith("-")]
        words = bare(rest[1:])
    return words


def files(words):
    """Files that a simple command prints, each with the part that it selects."""
    name, args = words[0], words[1:]
    if name not in READERS or (name == "sed" and any(a.startswith(("-i", "--in-place")) for a in args)):
        return []
    part, found = "", []
    script = name in ("sed", "awk") and not any(a in ("-e", "-f") for a in args)
    for i, a in enumerate(args):
        if name in ("head", "tail") and (re.fullmatch(r"-[nc]?\d+", a) or args[i - 1:i] in (["-n"], ["-c"])):
            part = f"{name} {a.lstrip('-')}"
        elif a.startswith("-") or not a:
            continue
        elif script:
            script, part = False, a if re.fullmatch(r"[\d,$p; ]+", a) else part
        else:
            found.append(a)
    return [(f, part) for f in found if "$" not in f]


def target(name, cwd):
    """One name for a file or guide, however the agent wrote it."""
    if name.startswith("@") or re.match(r"[\w-]+:", name):
        return name
    path = os.path.normpath(os.path.join(cwd or "", os.path.expanduser(name)))
    if match := re.search(r"/skills/pr-protocol/(.+)$", path):
        return "pr:" + match[1]
    match = re.search(r"/skills/([\w-]+/SKILL\.md)$", path)
    return match[1] if match else path


# --- facts ----------------------------------------------------------------

def preview(text):
    # Drop an incomplete word so the cut cannot disguise a credential prefix.
    return re.sub(r"(?<!\S)\S+\Z", "", text[:4000]) if len(text) > 4000 else text


def digest(step):
    """Keep the facts of one output and drop its text."""
    text = step["output"]
    step["size"] = len(text)
    step["blocks"] = BLOCK.findall(text) if "==> " in text else []
    step["guides"] = [
        path or ("pr:protocol.md" if selector == "@protocol" else selector)
        for path, selector in GUIDE.findall(text)
    ]
    step["refused"] = REFUSED.findall(text) if "error: " in text else []
    if match := transcripts.SEAT.search(text):
        step["seat"] = match[1]
    lines = (x.strip() for x in preview(text).splitlines())
    step["line"] = next((x for x in lines if x and not NOISE.match(x)), "")
    step["output"] = ""


def inspect(step, aliases):
    """Add what the command of one call says: AOS calls, reads and a sleep before a wait."""
    step.update(aos=[], reads=[], slept=False, parts=[])
    cwd = step.get("cwd")
    if step["tool"] == "Skill":
        step["reads"] = [(step["command"] + "/SKILL.md", "")]
    elif step["tool"] == "Read":
        step["reads"] = [(target(step["command"], cwd), step.get("part", ""))]
    if step["tool"] not in ("Bash", "shell", "exec_command", "shell_command"):
        return
    step["text"] = plain(step["command"])
    selectors, asleep = [], False
    step["parts"] = shell(step["text"])
    for _, words, _ in step["parts"]:
        words = bare(words)
        if not words:
            continue
        if words[0] == "cd" and len(words) > 1:
            cwd = os.path.join(cwd or "", os.path.expanduser(words[1]))
        elif words[0] == "sleep":
            asleep = True
        elif words[0] == "aos":
            args = words[1:]
            step["aos"].append(args)
            step["slept"] |= asleep and args[:2] == ["inbox", "--wait"]
            if "--help" in args:
                continue
            if args[:2] == ["seat", "start"]:
                step["reads"] += [(g, "seat start") for g in dict.fromkeys(["pr:protocol.md", *step.get("guides", ())])]
            elif args[:1] == ["read"] and "--toc" not in args:
                for a in args[1:]:
                    if a[0:1] not in ("-", "") and not a.isdigit() and not a.endswith(("/", ":")):
                        part = PART.search(a)
                        name = a[:part.start()] if part else a
                        selectors.append(name)
                        step["reads"].append((target(name, step.get("cwd")), part[1].lstrip(":") if part else ""))
        else:
            step["reads"] += [(target(f, cwd), part) for f, part in files(words)]
    # `aos read` prints the real path of each selector. Learn what a repo alias means.
    blocks = step.get("blocks", ())  # A call that still runs has no output.
    if len(selectors) == len(blocks):
        aliases.update((name, target(path, cwd)) for name, path in zip(selectors, blocks) if name[0] == "@")


def failed(step):
    if step["status"] == "error" or step["status"].startswith("exit "):
        return "" if step.get("saved") else step["status"]
    return "aos failed" if step["aos"] and step.get("refused") else ""


def shown(step, cwd):
    """The command on one line. A long one keeps every AOS call and shortens the rest."""
    if "text" not in step:
        return clip(tidy(preview(step["command"]), cwd), WIDTH)
    home = rf"cd [\"']?{re.escape(cwd)}/?[\"']?\s*(?:;|&&|\n)\s*" if cwd else r"(?!)"
    text = tidy(re.sub(home, "", step["text"], count=1), cwd)
    if len(text) > WIDTH and step["aos"]:
        pieces = []
        for before, words, text in step["parts"]:
            if words == ["cd", cwd]:
                continue
            mine = bare(words)[:1] == ["aos"]
            piece = clip(tidy(text, cwd), 90 if mine else 32)
            pieces.append((f" {before} " if pieces and before != ";" else "; " if pieces else "") + piece)
        text = clip("".join(pieces).replace("$ ( ", "$("), 2 * WIDTH)
    if not step["aos"]:
        return clip(text, WIDTH)
    return re.sub(r"(?:(?<=^)|(?<=[;&|(⏎] )|(?<=[(]))aos (?=[a-z-])", "▸aos ", text)


def analyze(path):
    s = transcripts.read(path, digest)
    calls, aliases = [x for x in s["steps"] if x["kind"] == "tool"], {}
    sleeping = False
    for n, x in enumerate(calls, 1):
        x["n"] = n
        inspect(x, aliases)
        programs = [bare(words) for _, words, _ in x["parts"]]
        x["slept"] |= sleeping and any(a[:2] == ["inbox", "--wait"] for a in x["aos"])
        sleeping = bool(programs) and programs[-1][:1] == ["sleep"]
        x["seen"] = max(x.get("size", 0), x.get("full", 0), x.get("loaded", 0))
    s["calls"] = calls
    s["seat"] = next((x["seat"] for x in calls if x.get("seat") and any(a[:2] == ["seat", "start"] for a in x["aos"])), None)
    s["notes"] = notes(calls, aliases, s["cwd"])
    ends = [t for x in s["steps"] for t in (x["at"], x.get("ended")) if t]
    s["ended"] = max(ends, default=s["started"])
    return s


def notes(calls, aliases, cwd):
    saved = {os.path.basename(x["saved"]): x["n"] for x in calls if x.get("saved")}
    reads, back = {}, {n: [] for n in saved.values()}
    again = re.compile("|".join(map(re.escape, saved)) or r"(?!)")
    for x in calls:
        for name in dict.fromkeys(again.findall(x["command"])):
            if saved[name] < x["n"]:
                back[saved[name]].append(x["n"])
        for name, part in x["reads"]:
            name = aliases.get(name, name)
            if os.path.basename(name) not in saved:
                reads.setdefault(name, []).append((x["n"], part))
    return dict(
        repeated_reads=[dict(target=tail(tidy(k, cwd), 80), calls=[dict(call=n, part=clip(tidy(p), 40)) for n, p in v])
                        for k, v in sorted(reads.items(), key=lambda i: -len(i[1])) if len(v) > 1],
        saved_outputs=[dict(call=x["n"], size=x["seen"], file=clip(secrets(os.path.basename(x["saved"])), 100), mentions=back[x["n"]])
                       for x in calls if x.get("saved")],
        cut_outputs=[x["n"] for x in calls if x.get("cut")],
        sleep_before_wait=[x["n"] for x in calls if x["slept"]],
        failed_calls=[dict(call=x["n"], status=failed(x)) for x in calls if failed(x)],
    )


# --- sessions -------------------------------------------------------------

def sessions(db, alias):
    """Session IDs of one seat, newest first. A subagent has its own transcript."""
    row = db.execute("SELECT id FROM seats WHERE alias=?", (alias,)).fetchone()
    if not row:
        raise Failure("USAGE", message=f"Unknown seat {alias}", next="aos seat list --verbose")
    found = []
    for (instance,) in db.execute("SELECT instance FROM executions WHERE seat=? ORDER BY id DESC", (row[0],)):
        _, _, native, _, agent, *_ = json.loads(instance)
        if agent or native:
            found.append(agent or native)
    if not found:
        raise Failure("UNAVAILABLE", message=f"AOS has no harness session ID for {alias}.", next="aos seat trace --help")
    return list(dict.fromkeys(found))


def seat_of(db, sid):
    """The last seat that a session held."""
    sid = sid.removeprefix("agent-")
    rows = db.execute("SELECT s.alias,s.role,s.retired,e.instance FROM executions e JOIN seats s ON s.id=e.seat "
                      "WHERE instr(e.instance,?) ORDER BY e.id DESC", (json.dumps(sid),))
    for alias, role, retired, instance in rows:
        _, _, native, _, agent, *_ = json.loads(instance)
        if (agent or native) == sid and alias:
            return alias, role, retired is not None
    return None, None, False


# --- output ---------------------------------------------------------------

def some(items, most, separator=", "):
    more = f"{separator}+{len(items) - most} more" if len(items) > most else ""
    return separator.join(items[:most]) + more


def heading(s, older, alias):
    tools = Counter(x["tool"] for x in s["calls"])
    aos = [a for x in s["calls"] for a in x["aos"]]
    start = datetime.fromtimestamp(s["started"], UTC).strftime("%Y-%m-%d %H:%M:%SZ") if s["started"] else "not recorded"
    model = (s["model"] or "model not recorded") + (f" ({s['effort']})" if s["effort"] else "")
    context = f"{size(s['context'])} tokens" if s["context"] else "not recorded"
    lines = [
        f"{s['seat'] or 'No seat'}{' (retired)' if s['retired'] else ''} · {s['role'] or 'no role'} · {model} · {s['harness']}",
        f"Session {s['id']} · started {start} · lasted {clock((s['ended'] or 0) - (s['started'] or 0))} · turns {s['turns']}",
        f"Tool calls {len(s['calls'])}: " + (some([f"{k} {n}" for k, n in tools.most_common()], 12) or "none"),
        f"AOS calls {len(aos)} · --help calls {sum('--help' in a for a in aos)} · "
        f"tool output {size(s['received'])} characters · context at the end {context}",
    ]
    if older:
        lines.append(f"Older sessions of {alias}: {some(older, 3)} · aos seat trace --session ID")
    return lines


def note_lines(found):
    def numbers(items):
        return some([f"#{n}" for n in items], 12)

    lines = []
    for r in found["repeated_reads"][:8]:
        where = Counter((c["call"], c["part"]) for c in r["calls"])
        items = [f"#{n}" + (f" ({p})" if p else "") + (f" ×{k}" if k > 1 else "") for (n, p), k in where.items()]
        lines.append(f"- Read {len(r['calls'])} times: {r['target']} in {some(items, 8)}")
    if len(found["repeated_reads"]) > 8:
        lines.append(f"- Read more than once: {len(found['repeated_reads']) - 8} more files (--json lists all)")
    for x in found["saved_outputs"][:8]:
        back = f"mentioned in {numbers(x['mentions'])}" if x["mentions"] else "no later mention"
        lines.append(f"- Output over the harness limit: #{x['call']} {size(x['size'])} saved to {x['file']}, {back}")
    if len(found["saved_outputs"]) > 8:
        lines.append(f"- Output over the harness limit: {len(found['saved_outputs']) - 8} more calls (--json lists all)")
    if found["cut_outputs"]:
        lines.append(f"- Output cut by the harness: {numbers(found['cut_outputs'])}")
    if found["sleep_before_wait"]:
        lines.append(f"- sleep before aos inbox --wait: {numbers(found['sleep_before_wait'])}")
    if found["failed_calls"]:
        lines.append("- Failed calls: " + some([f"#{x['call']} {x['status']}" for x in found["failed_calls"]], 12))
    return lines


def edges(calls):
    """Draw one bracket around each parallel batch."""
    marks = {}
    for i, x in enumerate(calls):
        batch = x.get("batch", x["n"])
        up = i and calls[i - 1].get("batch", 0) == batch
        down = i + 1 < len(calls) and calls[i + 1].get("batch", 0) == batch
        marks[x["n"]] = "│" if up and down else "└" if up else "┌" if down else " "
    return marks


def marks(step):
    names = [k for k in ("saved", "cut") if step.get(k)]
    if step["status"] in ("background", "no result"):
        names.append(step["status"])
    return "".join(f"[{m}] " for m in [*names, failed(step)] if m)


def why(text):
    """What started a turn."""
    text = re.sub(r"^\[T3 Code: .*?\]\s*", "", preview(text).strip(), flags=re.S)
    summary = re.search(r"<summary>(.*?)</summary>", text, re.S)
    return clip(tidy(summary[1] if summary else re.sub(r"\b(?:node|thread):\S+\s*", "", text)), 100)


def rows(s, first, output):
    """(call number, lines) for each call. A new turn belongs to the call after it."""
    edge, start, turn, waiting = edges(s["calls"]), s["started"] or 0, 0, []
    for x in s["steps"]:
        when = clock(x["at"] - start) if x["at"] else "-"
        if x["kind"] == "turn":
            turn += 1
            waiting = [f"-- turn {turn} · {when} · {why(x['text'])}"]
        elif x["kind"] == "tool":
            if x["n"] >= first:
                name = clip(x["tool"].removeprefix("t3-code."), 22)
                line = f"{x['n']:>3} {edge[x['n']]} {when:>5}  {name:<12} {size(x['seen']):>5}  {marks(x)}{shown(x, s['cwd'])}"
                extra = [f"{'':>12}→ {clip(tidy(x['line']), 120)}"] if output and x.get("line") else []
                yield x["n"], [*waiting, line.rstrip(), *extra]
            waiting = []


def trace(db, harness, structured, *, alias=None, session=None, first=1, limit=None, output=False):
    older = []
    if alias:
        alias = "@" + alias.removeprefix("@")
        session, *older = sessions(db, alias)
    s = analyze(harness.transcript(session or ""))
    if not re.fullmatch(r"[\w-]{1,86}", s["id"]):
        raise Failure("USAGE", message="Invalid session ID in transcript.")
    if alias:
        known, role, retired = db.execute(
            "SELECT alias,role,retired IS NOT NULL FROM seats WHERE alias=?", (alias,)
        ).fetchone()
    else:
        known, role, retired = seat_of(db, s["id"])
    s["retired"] = bool(retired)
    s["seat"] = known or s["seat"]
    s["role"] = role or (s["seat"][1:].rpartition("-")[0] if s["seat"] else None)
    total = len(s["calls"])
    if first > max(total, 1):
        raise Failure("USAGE", message=f"This session has {total} tool calls.", next=f"aos seat trace --session {s['id']}")

    def following(n):
        return (f"aos seat trace --session {s['id']} --from {n}" + (f" --limit {limit}" if limit and limit <= total else "")
                + (" --output" if output else ""))

    if structured:
        chosen = s["calls"][first - 1:first - 1 + (limit or JSON_CALLS)]
        last = chosen[-1]["n"] if chosen else 0
        aos = [a for x in s["calls"] for a in x["aos"]]
        return dict(
            {k: s[k] for k in ("id", "seat", "retired", "role", "model", "effort", "harness", "turns")},
            started=s["started"], duration_s=round((s["ended"] or 0) - (s["started"] or 0), 1), tool_calls=total,
            tools=dict(Counter(x["tool"] for x in s["calls"]).most_common()), aos_calls=len(aos),
            help_calls=sum("--help" in a for a in aos), output_chars=s["received"], context_tokens=s["context"],
            older_sessions=older, notes=s["notes"],
            calls=[dict(call=x["n"], batch=x.get("batch"), at_s=round((x["at"] or 0) - (s["started"] or 0), 1),
                        tool=x["tool"], command=shown(x, s["cwd"]), size=x["seen"], status=failed(x) or x["status"],
                        saved=bool(x.get("saved")), cut=bool(x.get("cut")))
                   | (dict(output=clip(tidy(x.get("line", "")), 120)) if output else {}) for x in chosen],
            next=following(last + 1) + " --json" if last < total else None,
        )

    if first == 1:
        lines = heading(s, older, alias)
        if found := note_lines(s["notes"]):
            lines += ["", "Notes", *found]
        lines += ["", "Calls: number, time since start, tool, output size, command. ┌│└ = one parallel batch. ▸aos = AOS call."]
    else:
        lines = [f"{s['seat'] or 'No seat'} · session {s['id']} · calls from {first} of {total}"]
    def footer(n):
        return f"Next: {following(n)}  (calls {n}-{total})" if n <= total else f"End: {total} calls."

    # Reserve the longest footer and space for at least one call, including newlines.
    room = PAGE - len(footer(total)) - 1
    lines = [clip("\n".join(lines), room - 1000)]
    room -= len(lines[0]) + 1
    last = first - 1
    for n, more in rows(s, first, output):
        block = "\n".join(more)
        if last >= first and (len(block) >= room or (limit and n >= first + limit)):
            break
        lines.append(clip(block, room - 1))
        room -= len(lines[-1]) + 1
        last = n
    lines.append(footer(last + 1))
    return "\n".join(lines)
