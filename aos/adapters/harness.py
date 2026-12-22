"""Local process identity and the shared wake policy for thread providers."""

import os
import time
from itertools import islice
from pathlib import Path
lazy from aos.core import Failure, claims
lazy from aos.sdk import Instance, SendUncertain, WakeBudgetExpired, WakeNotReserved, WakeUncertain
lazy from aos.host import catalog


SESSION_KEYS = {"claude": "CLAUDE_CODE_SESSION_ID", "codex": "CODEX_THREAD_ID"}
AGENT_KEY = "CLAUDE_CODE_AGENT_ID"


def worker_environment():
    env = os.environ.copy()
    for name in catalog.PRIVATE_ENV:
        env.pop(name, None)
    return env


def ancestors(pid):
    for _ in range(64):
        if pid <= 1:
            break
        try:
            name, _, tail = (
                Path(f"/proc/{pid}/stat").read_text(errors="replace").rpartition(")")
            )
            fields = tail.split()
            if fields[0] != "Z":
                yield pid, name.split("(", 1)[1].lower(), claims.identity(pid)
            pid = int(fields[1])
        except (OSError, IndexError, ValueError):
            break


class LocalThreads:
    """Process-only seats. Never dispatch to a thread left by another provider."""

    process_names = ()

    def current_thread(self):
        return ""

    def is_child(self):
        return False


class Harness:
    def __init__(self, root, provider, slot, *, transport=None, settings=None):
        self.thread_provider, self.threads = catalog.thread_provider(provider, settings, transport)
        self.slot, self.id = slot, provider
        self.settings = settings
        self.routes = {}

    def for_provider(self, name, *, wake=False):
        """Resolve a stored destination exactly. Caller detection never substitutes a route."""
        if name not in catalog.THREADS:
            return None
        try:
            if name == self.thread_provider:
                adapter = self
            else:
                if name not in self.routes:
                    self.routes[name] = Harness(None, name, self.slot, settings=self.settings)
                adapter = self.routes[name]
            available = getattr(adapter.threads, "available", None)
            if available and not available(wake=wake):
                return None
            return adapter
        except (ImportError, OSError, ValueError):
            return None

    def health(self):
        lines = []
        for adapter in (self, *self.routes.values()):
            if health := getattr(adapter.threads, "health", None):
                lines.extend(islice(health(), 2 - len(lines)))
                if len(lines) == 2:
                    break
        return lines

    def maintain(self, deadline):
        if maintain := getattr(self.threads, "maintain", None):
            maintain(deadline)

    def session(self):
        """Harness name and native ID of the caller's session."""
        names = [self.id] if self.id in SESSION_KEYS else SESSION_KEYS
        return next(((name, sid) for name in names if (sid := os.environ.get(SESSION_KEYS[name]))), ("", ""))

    def transcript(self, sid=""):
        """Find a local session file. The default is the caller's own session."""
        from aos.adapters import transcripts

        if sid:
            return transcripts.locate(sid)
        name, sid = self.session()
        if not sid:
            raise Failure("UNSUPPORTED", message="This harness gives no session ID, so AOS cannot find its transcript.",
                          next="aos seat trace --session <id>")
        return transcripts.locate(os.environ.get(AGENT_KEY) or sid, name)

    def identify(self, machine, *, child=False):
        env = os.environ
        chain = list(ancestors(os.getppid()))
        known = next((x for x in chain if str(x[0]) == env.get("CLAUDE_PID")), None)
        known = known or next(
            (
                x
                for x in chain
                if x[1] in ("claude", "codex", "codex-app-server", *self.threads.process_names)
            ),
            None,
        )
        parent = known or next(
            (
                x
                for x in chain
                if x[1]
                not in (
                    "uv",
                    "uvx",
                    "env",
                    "pmg",
                    "sh",
                    "bash",
                    "dash",
                    "fish",
                    "zsh",
                    "ksh",
                    "sudo",
                )
            ),
            None,
        )
        if not parent:
            parent = next((x for x in chain if x[0] == os.getsid(0)), None)
        if not parent:
            raise ValueError("No persistent shell or harness ancestor")
        native = self.session()[1]
        thread = self.current_thread()
        child = (
            child
            or env.get("CLAUDE_CODE_CHILD_SESSION") == "1"
            or bool(env.get(AGENT_KEY))
            or self.threads.is_child()
        )
        return Instance(
            machine,
            parent[2],
            native,
            thread,
            child,
            env.get(AGENT_KEY, ""),
            self.hint(thread) if thread else "",
            self.thread_provider if thread else "",
        )

    def current_thread(self):
        return self.threads.current_thread()

    def hint(self, thread):
        return self.threads.hint(thread)

    def reason(self, state):
        return self.threads.reason(state)

    def summaries(self, project, timeout):
        return self.threads.summaries(project, timeout)

    def observe(self, thread, timeout=4):
        return self.threads.observe(thread, timeout)

    def wake(self, thread, alias, count, deadline, seconds, before_send=lambda *, unsettled=False: not unsettled):
        def remaining():
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("wake budget")
            return left

        pin = getattr(self.threads, "for_wake", None)
        route = pin(deadline) if pin else self.threads
        before = route.observe(thread, min(4, remaining()))
        unsettled = before["availability"] == "idle-unsettled"
        if not unsettled and before["availability"] != "dormant":
            return before, None
        previous = before.get("latest_run")
        message = f"AOS: {alias} has {count} pending inbox items. Run `aos inbox`."
        allowed = before_send(unsettled=True) if unsettled else before_send()
        if unsettled and not allowed:
            return before, None
        if not allowed:
            raise WakeNotReserved()
        timeout = min(5, remaining())
        try:
            route.send(thread, message, timeout, alias=alias)
        except SendUncertain:
            pass
        except (ValueError, WakeBudgetExpired):
            # A refusal is proof that nothing was dispatched.
            raise
        except Exception:
            raise WakeUncertain("wake uncertain") from None

        # Once dispatch is possible, only a new run can release the hold.
        try:
            deadline = min(deadline, time.monotonic() + seconds)
            while previous and (left := deadline - time.monotonic()) > 0:
                state = route.observe(thread, left)
                if state["availability"] in ("archived", "missing"):
                    break
                current = state.get("latest_run")
                if not current:
                    break
                if current != previous:
                    return state, f"woke {alias} ({self.threads.label} thread {thread})"
                time.sleep(max(0, min(0.25, deadline - time.monotonic())))
        except Exception:
            # Even a provider failure must not escape as a refusal or timeout.
            raise WakeUncertain("wake uncertain") from None
        raise WakeUncertain("wake uncertain")
