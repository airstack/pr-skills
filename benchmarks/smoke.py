"""Fixed four-case, OpenAI-only comparison with one fresh Codex turn per sample."""

import argparse
import routing
from approval import verified_scope
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time

from codex_adapter import setup, start, turn
from companion import collect, RouteMismatch, preflight
from confinement import server
from consumer import consumer
from fixture import Fixture
from planning import ROOT, plan, profiles, read, require
from reservations import dispatch, record
from scoring import grade


def timeout(*_):
    raise TimeoutError("sample timed out")


def begin(child, native, case, fixture, profile, row, metrics, permitted):
    if not permitted():
        return "error", None, None
    now = time.time()
    before = time.monotonic()
    result = turn(child, native, case, fixture, profile["model"], profile["effort"])
    metrics["seconds"] = round(time.monotonic() - before, 3)
    end = time.time()
    row["complete"] = result == "complete"
    row["capture"] = result == "complete"
    return result, now, end


def one(repo, binary, profile, case, cli, seconds, row, metrics, permitted):
    fixture = Fixture(repo, case)
    row["events"] = fixture.events
    home = repo.parent / "isolated"
    codex = setup(home, repo, profile["model"], profile["effort"])
    auth = read(Path(profile["home"]).expanduser() / "auth.json")
    require(auth["auth_mode"] == "chatgpt", "requires Codex ChatGPT login")
    # No API keys, refresh tokens, personal configuration, hooks or history.
    tokens = {k: auth["tokens"][k] for k in ("account_id", "access_token", "id_token")}
    tokens["refresh_token"] = ""
    record(codex / "auth.json", dict(auth_mode="chatgpt", tokens=tokens, last_refresh=auth["last_refresh"]))
    previous = signal.signal(signal.SIGALRM, timeout)
    signal.alarm(seconds)
    try:
        with server(repo, home, binary) as child:
            native = start(child, repo, profile["model"], profile["effort"], discovery=case["suite"] == "routing")
            result, now, end = begin(child, native, case, fixture, profile, row, metrics, permitted)
            if not row["complete"]:
                return "error"
            # Close stdin so the app server flushes its private transcript before collection.
            child.stdin.close()
            child.wait(timeout=10)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    metrics["usage"] = collect(cli, repo, codex / "sessions", native, now, end, profile["model"])
    return "complete"


def run(directory, data, name, resume):
    names = [name]
    require(directory == Path.home() / ".local/state/pr-skills/benchmarks" / directory.name, "wrong plan root")
    discovery = data.get("mode") == "routing"
    require(
        (discovery or name == "astra") and data["executable"] and data["profiles"].keys() == set(names),
        "unsupported profile",
    )
    require(verified_scope(directory, data, names), "missing operator binding")
    profile = routing.profile(name) if discovery else profiles(None)[name]
    binary = Path(profile.get("binary") or shutil.which("codex")).expanduser().resolve()
    cli = ROOT.parent / "pr-telemetry/pr-telemetry"
    require(cli.is_file() and os.access(cli, os.X_OK), "missing companion")
    require((Path(profile["home"]).expanduser() / "auth.json").is_file(), "missing Codex login")
    preflight(cli, ROOT)
    cases = {c["id"]: c for c in data["cases"]}

    def verify(key, scope, limits):
        args = argparse.Namespace(
            config=None,
            profiles=name,
            suite=None,
            skill=None,
            compare=data["variants"],
            release=None,
            reps=None,
            preset=None,
            codex_smoke=True,
        )
        expected = routing.plan(name, data["size"]) if discovery else plan(args)
        expected["expires"] = data["expires"]
        return (
            key == directory.name
            and scope == tuple(names)
            and limits == data["limits"]
            and expected == data
            and verified_scope(directory, data, names)
        )

    def invoke(sample):
        case = cases[sample["case"]]
        index = data["samples"].index(sample)
        row = dict(sample=index, events=[], capabilities=case["requires"], capture=False, complete=False)
        metrics = {}
        outcome = "error"
        try:
            with consumer(sample["variant"]) as repo:
                if discovery and data['size'].startswith('guided-'):
                    routing.install_guide(repo)
                outcome = one(
                    repo,
                    binary,
                    profile,
                    case,
                    cli,
                    data["limits"]["seconds"],
                    row,
                    metrics,
                    lambda: verified_scope(directory, data, names),
                )
        except RouteMismatch:
            outcome = "mismatch"
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            metrics["error"] = type(exc).__name__
        verdict, critical = grade(case, row)
        record(directory / f"sample-{index}.json", dict(row=row, metrics=metrics, verdict=verdict, critical=critical))
        print(index, sample["case"], verdict, outcome, metrics.get("error", ""), flush=True)
        return outcome

    state = dispatch(directory, names, verify, invoke, resume=resume)
    return 2 if state["blocked"] or "uncertain" in state["spent"].values() else 0
