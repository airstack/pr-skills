"""Inbox decision diagnostics. This mode makes no claim about tool or telemetry coverage."""

from pathlib import Path
import shutil
import subprocess
import time

from approval import verified_scope
from consumer import consumer
from inbox_adapters import ROUTES, credential, invoke
from inbox_cases import cases, decision, stimulus
from planning import digest, executable_hash, git, require
from reservations import dispatch, record
from scoring import grade


def plan(names, expires=None):
    require(names and len(set(names)) == len(names) and set(names) <= ROUTES.keys(), "unsupported profiles")
    require(not git("status", "--porcelain", "--untracked-files=all"), "commit changes before planning")
    variants = [git("rev-parse", ref + "^{commit}") for ref in ("v0.6.0", "origin/main")]
    require(len(set(variants)) == 2, "no candidate")
    require("hydrogen" not in names or names == ["hydrogen"], "plan offline Hydrogen separately")
    profiles = {}
    samples = []
    for name in names:
        cli, provider, model, effort, version = ROUTES[name]
        binary = shutil.which(cli)
        require(binary or cli == "agy", "missing CLI")
        path = Path(binary).resolve() if binary else None
        p = dict(
            harness=cli,
            provider=provider,
            model=model,
            effort=effort,
            version=version,
            binary=executable_hash(path),
            routeVerified=False,
        )
        if cli == "grok":
            p["supervisorShell"] = executable_hash(Path("/usr/bin/dash"))
            require(p["supervisorShell"], "missing Grok supervisor shell")
        if cli == "codex":
            p["codeModeHost"] = executable_hash(path.with_name("codex-code-mode-host"))
            require(p["codeModeHost"], "missing code mode host")
        profiles[name] = p
        for i, case in enumerate(cases()):
            for sha in variants[::-1] if i % 2 else variants:
                samples.append(dict(profile=name, case=case["id"], rep=1, variant=sha))
    return dict(
        schema=1,
        mode="inbox",
        runner=git("rev-parse", "HEAD"),
        release=None,
        variants=variants,
        profiles=profiles,
        omitted=sorted(ROUTES.keys() - set(names)),
        cases=cases(),
        samples=samples,
        limits=dict(concurrency=1, seconds=90, turns=1, launches=len(samples)),
        telemetry="behavior only",
        estimates=dict(tokens=None, cost=None),
        executable="hydrogen" not in names,
        expires=expires if expires is not None else int(time.time()) + 7200,
    )


def diagnostic(exc):
    """Expose only fixed adapter categories. Exception text can contain private data."""
    categories = {
        "wrong CLI version": "version",
        "CLI failure": "cli-exit",
        "invalid event": "event-shape",
        "unverified Grok tool policy": "tool-policy",
        "incomplete decision": "result-shape",
        "unexpected tool": "tool-use",
        "unverified model": "model-evidence",
        "route mismatch": "route",
        "unexpected event": "event",
        "missing reply": "reply",
        "missing completion": "completion",
    }
    if type(exc) is ValueError:
        return categories.get(str(exc), "ValueError")
    return type(exc).__name__


def run(directory, data, selection, resume):
    names = selection.split(",")
    require(
        data["executable"] and "hydrogen" not in data["profiles"] and names == list(data["profiles"]),
        "wrong live slice",
    )
    require(directory == Path.home() / ".local/state/pr-skills/benchmarks" / directory.name, "wrong directory")

    def verify(key, scope, limits):
        return (
            list(scope) == names
            and limits == data["limits"]
            and digest(plan(list(data["profiles"]), data["expires"])) == key
            and verified_scope(directory, data, names)
        )

    require(verify(directory.name, names, data["limits"]), "approval or inputs changed")
    for name in names:
        require(credential(ROUTES[name][0]).is_file(), "missing authentication")
    rules = {c["id"]: c for c in data["cases"]}

    def one(sample):
        case = rules[sample["case"]]
        name = sample["profile"]
        index = data["samples"].index(sample)
        row = dict(sample=index, events=[], capabilities=["reply"], capture=False, complete=False)
        metrics = {}
        outcome = "error"
        try:
            with consumer(sample["variant"]) as repo:
                cli = ROUTES[name][0]
                prompt = stimulus(repo, case, cli)
                require(verify(directory.name, names, data["limits"]), "consent or binary changed")
                start = time.monotonic()
                reply = invoke(name, repo, prompt, data["limits"]["seconds"])
                metrics.update(seconds=round(time.monotonic() - start, 3), observedModel=ROUTES[name][2])
                row.update(capture=True, complete=True, events=[dict(action=decision(reply), result="ok")])
                outcome = "complete"
        except (KeyError, ValueError, OSError, TypeError, subprocess.SubprocessError) as exc:
            metrics["error"] = diagnostic(exc)
        verdict, critical = grade(case, row)
        record(directory / f"sample-{index}.json", dict(row=row, metrics=metrics, verdict=verdict, critical=critical))
        print(index, name, case["id"], verdict, outcome, metrics.get("error", ""), flush=True)
        return outcome

    dispatch(directory, names, verify, one, resume=resume)
