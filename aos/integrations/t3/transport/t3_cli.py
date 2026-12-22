"""T3 CLI transport. Keep credentials and raw diagnostics outside AOS."""

import aos
import json
import subprocess
import time
from aos.sdk import SendUncertain, WakeBudgetExpired
from . import T3Error, ThreadNotFound, identifier


def missing(error):
    if isinstance(error, dict):
        error = error.get("code") or error.get("message")
    return isinstance(error, str) and error.lower().replace("_", " ").startswith("thread not found")


class T3CLI:
    @staticmethod
    def _call(args, timeout, until=float("inf")):
        if aos.trace and aos.trace.level == "trace":
            tool = args[0] if args[0] in ("list", "send", "show") else "other"
            return aos.trace.measure("t3", T3CLI._run, args, timeout, until, tool=tool)
        return T3CLI._run(args, timeout, until)

    @staticmethod
    def _run(args, timeout, until):
        if time.monotonic() >= until:
            raise WakeBudgetExpired("wake budget")
        try:
            result = subprocess.run(
                ["t3", "thread", *args],
                check=True,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL if args[0] == "send" else subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except FileNotFoundError:
            raise T3Error("t3 missing") from None
        except subprocess.TimeoutExpired:
            if args[0] == "send":
                raise SendUncertain("T3 send timed out") from None
            raise T3Error(f"T3 {args[0]} timed out") from None
        except subprocess.CalledProcessError as exc:
            if args[0] == "send":
                raise SendUncertain("T3 send failed") from None
            if args[0] == "show":
                try:
                    error = json.loads(exc.stdout)
                except (ValueError, RecursionError):
                    error = None
                if isinstance(error, dict) and missing(error.get("error")):
                    raise ThreadNotFound("thread not found") from None
            raise T3Error(f"T3 {args[0]} exit {exc.returncode}") from None
        except (OSError, ValueError):
            raise T3Error("T3 unavailable") from None
        if result.stdout is not None:
            try:
                return json.loads(result.stdout)
            except (ValueError, RecursionError):
                raise T3Error("invalid T3 response") from None

    def thread_list(self, project, timeout):
        data = self._call(["list", "--project", identifier(project), "--json"], timeout)
        rows = data.get("threads") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise T3Error("invalid T3 thread list")
        return rows

    def thread_status(self, thread, timeout):
        data = self._call(["show", identifier(thread), "--json", "--messages", "0"], timeout)
        if not isinstance(data, dict):
            raise T3Error("invalid T3 thread state")
        if missing(data.get("error")):
            raise ThreadNotFound("thread not found")
        return data.get("thread")

    def thread_send(self, thread, text, timeout, until=float("inf")):
        self._call(["send", identifier(thread), text], timeout, until)
