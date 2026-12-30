"""Conditional parts of the Markdown documents that `aos seat start` prints.

    <!-- aos:when harness.claude or thread.t3 -->
    ...
    <!-- aos:end -->

A condition is true, false or unknown (None). False hides the part. True shows it without its markers.
Unknown shows it with its markers, so the agent decides. Only role steering filters: `aos read` never does.
"""

import os
import re
import sys

MARK = "<!-- aos:when"
NOTE = "parts for other setups left out"
LINE = re.compile(r" {0,3}<!--\s*aos:(\w+)(.*)")
ATOM = re.compile(r"([a-z]+)\.(@?[A-Za-z0-9][A-Za-z0-9._-]*)")
HARNESSES = {"claude": "CLAUDE_CODE_SESSION_ID", "codex": "CODEX_THREAD_ID", "opencode": "OPENCODE"}
SYSTEMS = {"linux": "linux", "darwin": "macos", "win32": "windows"}


def validate(runtime):
    """Raise for invalid `traits` and `model_groups` settings."""
    for name, value in runtime.get("traits", {}).items():
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name) or type(value) is not bool:
            raise ValueError(f"traits.{name}: Expected a name with true or false")
    for name, models in runtime.get("model_groups", {}).items():
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name) or not isinstance(models, list) or not models
                or not all(isinstance(m, str) and pieces(m) for m in models)):
            raise ValueError(f"model_groups.{name}: Expected a name with a list of model names")


def session_model():
    """The model of this session, or "" when nobody can tell. The telemetry plugin answers. AOS reads no transcript."""
    from aos.integrations.telemetry.transcripts import model

    return model()


def pieces(model):
    return [p for p in re.split(r"[^a-z0-9.]+", model.lower()) if p]


def matches(name, model):
    """`opus` and `opus-5` match claude-opus-5-6. `opus-5-5` and `pus` do not."""
    want, have = pieces(name), pieces(model)
    return bool(want) and any(have[i:i + len(want)] == want for i in range(len(have)))


def harness():
    found = [name for name, key in HARNESSES.items() if os.environ.get(key)]
    if len(found) < 2:
        return found[0] if found else ""
    # One harness can start another, and variables are inherited. The nearest process is the caller.
    from aos.adapters.harness import ancestors

    for _, name, _ in ancestors(os.getppid()):
        for known in found:
            if name == known or name.startswith(known + "-"):
                return known
    return ""


spoke_name = None


def machine():
    if spoke_name:
        return spoke_name
    from aos.host import config

    try:
        return config.load(config.home() / "machine.json").get("alias", "")
    except (ValueError, OSError, AttributeError):
        return ""


class Setup:
    """What AOS knows about the caller. Each fact is read once, and only when a document asks for it."""

    def __init__(self, runtime=None, delegated=False):
        runtime = runtime or {}
        self.traits, self.groups = runtime.get("traits", {}), runtime.get("model_groups", {})
        self.delegated = delegated
        self.known = {}
        self.problems = []

    def fact(self, read):
        if read not in self.known:
            self.known[read] = read()
        return self.known[read]

    def atom(self, kind, value):
        """True, False, None for unknown, or a string that says what is wrong with the condition."""
        if value.startswith("@") and kind != "model":
            return "invalid value"
        if kind == "harness":
            if value not in HARNESSES:
                return "unknown harness"
            name = self.fact(harness)
            return name == value if name else None
        if kind == "thread":
            from aos.adapters.harness import AGENT_KEY
            from aos.host.catalog import DETECT

            if value not in DETECT:
                return "unknown thread provider"
            # A native subagent inherits the thread variable of its parent. It has no thread of its own.
            return bool(os.environ.get(DETECT[value])) and not self.delegated and not os.environ.get(AGENT_KEY)
        if kind == "os":
            if value not in SYSTEMS.values():
                return "unknown system"
            return SYSTEMS[sys.platform] == value if sys.platform in SYSTEMS else None
        if kind == "machine":
            name = self.fact(machine)
            return name == value if name else None
        if kind == "trait":
            return self.traits.get(value, "trait not in runtime.jsonc")
        if kind == "model":
            names = [value]
            if value.startswith("@"):
                names = self.groups.get(value[1:])
                if not names:
                    return "group not in model_groups"
            model = self.fact(session_model)
            return any(matches(name, model) for name in names) if model else None
        return "unknown type"

    def condition(self, text):
        """The result of one condition. Raise ValueError for bad syntax."""
        negated = text.startswith("not ")
        atoms = [ATOM.fullmatch(a.strip()) for a in ([text[4:]] if negated else re.split(r"\s+or\s+", text))]
        if not all(atoms):
            raise ValueError(f"cannot read `{text}`")
        results = []
        for match in atoms:
            result = self.atom(*match.groups())
            if isinstance(result, str):
                self.problems.append(f"{match[0]}: {result}")
                result = None
            results.append(result)
        if negated:
            return None if results[0] is None else not results[0]
        return True if True in results else None if None in results else False


def parts(lines):
    """Yield (first, last, condition) with one-based marker lines. Raise ValueError for bad markers."""
    from .reader import _FENCE

    fence = opened = None
    for number, line in enumerate(lines, 1):
        marker = _FENCE.fullmatch(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = None
            continue
        if marker and not (marker[1][0] == "`" and "`" in marker[2]):
            fence = marker[1]
            continue
        found = LINE.match(line)
        if not found:
            continue
        kind, rest = found[1], found[2].rstrip()
        if kind == "source":
            continue
        if kind not in ("when", "end"):
            raise ValueError(f"line {number}: unknown marker aos:{kind}")
        if not rest.endswith("-->") or "-->" in rest[:-3]:
            raise ValueError(f"line {number}: a marker needs its own line")
        rest = rest[:-3].strip()
        if kind == "when":
            if opened:
                raise ValueError(f"line {number}: aos:when inside the part from line {opened[0]}")
            opened = number, rest
        elif rest or not opened:
            raise ValueError(f"line {number}: unexpected aos:end")
        else:
            yield opened[0], number, opened[1]
            opened = None
    if opened:
        raise ValueError(f"line {opened[0]}: aos:when without aos:end")


def select(lines, setup):
    """Return (dropped, hidden, unknown).

    `hidden` has the lines of false parts. `dropped` adds the markers of true parts. `unknown` has the (first, last)
    marker lines of parts that stay with their markers.

    Bad markers never hide text. They become a problem, and the whole document stays as it is.
    """
    dropped, hidden, unknown = set(), set(), []
    before = len(setup.problems)
    try:
        for first, last, text in parts(lines):
            try:
                result = setup.condition(text)
            except ValueError as exc:
                raise ValueError(f"line {first}: {exc}") from None
            if result:
                dropped.update((first, last))
            elif result is False:
                hidden.update(range(first, last + 1))
            else:
                unknown.append((first, last))
    except ValueError as exc:
        del setup.problems[before:]
        setup.problems.append(str(exc))
        return set(), set(), []
    return dropped | hidden, hidden, unknown


def kept(lines, first, last, dropped, unknown):
    """Line numbers of a span to print. Removing a part never leaves two blank lines in its place.

    A span that starts or ends inside an unknown part gets the markers of that part. Its text must not look
    unconditional.
    """
    result, removed = [], False
    for number in range(first, last + 1):
        if number in dropped:
            removed = True
            continue
        if removed and not lines[number - 1].strip() and (not result or not lines[result[-1] - 1].strip()):
            continue
        removed = False
        result.append(number)
    before = [a for a, b in unknown if a < first <= b]
    after = [b for a, b in unknown if a <= last < b]
    return before + result + after
