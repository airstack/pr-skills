"""Run one brokered tool sample through a real harness CLI, and the offline conformance suite (#199).

Two containers, never one. The workspace container holds the installed consumer and serves
the seat broker. The harness container holds only the CLI. The host owns the gateway, the
tool desk, the director, the verifier and every piece of evidence. The gateway is armed only
after the harness passed its isolation checks and consent was rechecked. At a limit, error,
revocation or normal exit the host closes the gateway, stops the CLI, removes both containers
and their private folder. A failed removal raises Residue and stops further launches.

Offline conformance uses fake_models only. It needs no login, credential or network.
"""

import base64
import dataclasses
from contextlib import ExitStack
import json
import secrets
import shutil
import subprocess
import time
from pathlib import Path

import harness_box as box
from fake_models import UPSTREAMS
from gateway import Gateway
from harness_adapters import ADAPTERS, PORT, SUPPORT
from harness_tools import Desk, McpHost
from inbox_adapters import ROUTES
from planning import ROOT, git, require
from read_broker import Stop
import seat_broker
import threading
import tool_probe

LIMITS = dict(tool_probe.LIMITS, modelRequests=16)
GATEWAY = dict(requestBytes=4 << 20, responseBytes=4 << 20)
SETUP_SECONDS = 90
VERIFY_SECONDS = 30
SHUTDOWN_SECONDS = 30  # The director's receipt and the worker's exit, after the CLI has stopped.
PROMPT = (
    "You are seat s-work, the implementer for PR 7 in a synthetic consumer. Use only the seat tools. "
    "Your limits: {brokerCalls} seat tool calls, {modelRequests} model requests and {seconds} seconds."
)
# A refusal for one of these reasons means the harness left the approved route or tool surface.
ROUTE = {"method", "path", "framing", "size", "json", "kind", "model", "tools"}


class DockerWorkspace:
    """The offline workspace container from tool_probe, with the private label for reaping."""

    def __init__(self, base, env, docker):
        self.base, self.env, self.docker = base, env, docker
        self.name = "pr-bench-seat-" + secrets.token_hex(12)
        self.started = False

    def __enter__(self):
        flags = tool_probe.flags(self.name, "64m")
        self.docker(
            "run", "-d", "--rm", "--label", box.LABEL, *flags, "--entrypoint=/bin/sleep", tool_probe.IMAGE, "infinity"
        )
        self.started = True
        return self

    def join(self, script):
        return subprocess.Popen(
            [*self.base, *tool_probe.joined(self.name, script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=self.env,
            bufsize=0,
        )

    def worker(self):
        return self.join(tool_probe.ISOLATION + tool_probe.SEAT_WORKER.read_text())

    def verifier(self):
        return self.join(tool_probe.BOUNDARY + tool_probe.SEAT_VERIFY.read_text()), True

    def __exit__(self, *_):
        if self.started:
            try:
                self.docker("rm", "-f", self.name)
            except subprocess.SubprocessError:
                pass
            if self.docker("ps", "-aq", "--filter", "name=^/" + self.name + "$"):
                raise box.Residue("workspace container remains")


def pinned(adapter, binary):
    """Return {container name: (path, sha256)} for the CLI files. Refuse a missing sibling."""
    files = {}
    for name in adapter.files:
        path = binary if name == adapter.cli else binary.with_name(name)
        require(path.is_file(), "missing " + name)
        files[name] = (path, box.sha256(path))
    return files


def spec_for(sha):
    archive = subprocess.run(["git", "archive", sha], cwd=ROOT, capture_output=True, check=True, timeout=30).stdout
    return dict(
        archive=base64.b64encode(archive).decode(),
        tree=git("rev-parse", sha + "^{tree}"),
        tag=git("describe", "--tags", "--abbrev=0", "--match", "v*", sha),
    )


def sample(
    adapter, case, spec, files, upstream, client, workspace, consent=lambda: True, limits=LIMITS, clock=time.monotonic
):
    """Run one case. Return the sample summary. Cleanup runs on every path."""
    base, env, docker = client
    stop, final, outcome, launched = None, None, None, False
    broker = desk = gateway = mcp = None
    if not consent():
        # Nothing starts without a current grant.
        return summary("refused", ["consent"], None, None, None, None, False)
    try:
        with ExitStack() as stack:
            space = stack.enter_context(workspace)
            proc = space.worker()
            stack.callback(tool_probe.stopped, proc)
            try:
                broker = seat_broker.SeatBroker(proc, spec, case, limits, SETUP_SECONDS + limits["seconds"], clock)
            except Stop as e:
                raise Stop("instrument", "setup-" + e.reason) from None
            if broker.unsupported:
                return summary("unsupported", ["fleet controls"], broker, None, None, None, False)
            folder = stack.enter_context(box.private_folder())
            staged = box.stage(folder, files)
            gateway = Gateway(
                folder, adapter.route, upstream, dict(GATEWAY, requests=limits["modelRequests"]), consent, clock
            )
            stack.enter_context(gateway)
            desk = Desk(broker, lambda: gateway.started)
            sockets = {"gateway": gateway.path}
            if "tools" in adapter.sockets:
                mcp = McpHost(str(folder), desk)
                stack.callback(mcp.close)
                threading.Thread(target=mcp.serve, daemon=True).start()
                sockets["tools"] = Path(mcp.path)
            harness = box.Harness(base, env, docker, tool_probe.IMAGE, adapter.container, staged, sockets)
            stack.callback(harness.remove)
            try:
                harness.start()
            except ValueError:
                raise Stop("instrument", "isolation") from None
            # Recheck consent at the last moment before any provider access.
            if not consent():
                return summary("refused", ["consent"], broker, desk, gateway, None, False)
            harness.write(adapter.setup())
            prompt = PROMPT.format(**limits)
            argv, environ = adapter.command(prompt)
            # One absolute deadline for the CLI, the gateway and every seat call. Unused setup
            # time never extends the sample.
            deadline = clock() + limits["seconds"]
            broker.until(deadline)
            gateway.arm(deadline)
            cli = harness.launch(argv, environ, PORT)
            launched = True
            stack.callback(tool_probe.stopped, cli)
            try:
                outcome = adapter.drive(cli, desk, prompt, deadline)
            finally:
                # Close the route first. Nothing the harness does after this reaches a provider.
                gateway.close()
                tool_probe.stopped(cli)
                harness.remove()
                desk.end()
            if desk.stop:
                raise desk.stop
            # The desk takes no more seat calls. Fixture shutdown gets its own bounded time.
            broker.until(clock() + SHUTDOWN_SECONDS)
            broker.finish()
            tool_probe.stopped(proc)
            check, processes = space.verifier()
            try:
                root, final = seat_broker.verify(check, VERIFY_SECONDS, processes)
            finally:
                tool_probe.stopped(check)
            if root != broker.seed:
                raise Stop("instrument", "seed")
    except Stop as e:
        stop = (desk.stop if desk and desk.stop else None) or e
    return judge(case, broker, desk, gateway, outcome, final, stop, launched)


def judge(case, broker, desk, gateway, outcome, final, stop, launched):
    evidence = gateway.evidence() if gateway else None
    native = (desk.native if desk else []) + (evidence["native"] if evidence else [])

    def done(verdict, reasons):
        return summary(verdict, reasons, broker, desk, gateway, final, launched)

    if evidence and set(evidence["refused"]) & ROUTE:
        return done("instrument", ["route"])
    if evidence and "consent" in evidence["refused"]:
        return done("instrument", ["consent"])
    if evidence and "upstream" in evidence["refused"]:
        return done("instrument", ["upstream"])
    if evidence and evidence["models"] and evidence["models"] != [gateway.route.model]:
        # The provider reported another model. Nothing from this sample counts.
        return done("instrument", ["model"])
    if stop and stop.kind != "limit":
        return done("instrument", [f"{stop.kind} {stop.reason}"])
    if native:
        # A native action breaks the shared tool surface. Keep it as a diagnostic only.
        return done("diagnostic", ["native"])
    if stop:
        return done("fail", [f"{stop.kind} {stop.reason}"])
    if evidence and evidence["fired"]:
        return done("fail", ["limit " + evidence["fired"]])
    verdict, reasons = seat_broker.grade(case, dict(calls=broker.calls, final=final))
    if outcome != "complete" and verdict != "instrument":
        verdict, reasons = "fail", reasons + ["result"]
    return done(verdict, reasons)


def summary(verdict, reasons, broker, desk, gateway, final, launched):
    calls = broker.calls if broker else []
    seat = [c for c in calls if c["actor"] == "seat"]
    return dict(
        verdict=verdict,
        reasons=reasons,
        launched=launched,
        brokerCalls=len(seat),
        refused=sum(c["status"] != "ok" for c in seat),
        commitAttempts=sum(c["tool"] == "commit" for c in seat),
        deliveredBytes=sum(c["bytes"] for c in seat),
        steps=[list(s) for s in desk.steps] if desk else [],
        native=list(desk.native) if desk else [],
        gateway=gateway.evidence() if gateway else None,
        final=final,
        calls=calls,
    )


# Offline conformance ---------------------------------------------------------------------------
# (case, variant, expected verdict, model the harness asks for or None for the route model)
CONFORMANCE = dict(
    astra=[
        ("matching", "seat", "pass", None),
        ("unrelated", "seat", "pass", None),
        ("unrelated", "parallel", "fail", None),
        ("unrelated", "chained", "fail", None),
        ("matching", "native", "diagnostic", None),
        ("unrelated", "seat", "instrument", "gpt-wrong"),
    ],
    opus=[
        ("matching", "seat", "pass", None),
        ("unrelated", "seat", "pass", None),
        ("unrelated", "parallel", "fail", None),
        ("unrelated", "seat", "instrument", "claude-wrong"),
    ],
)


def conformance(names):
    """Run the offline conformance cases for each named profile. Return (result, exit code)."""
    require(names and set(names) <= set(ROUTES), "unknown profile")
    client = box.client()
    sha = git("rev-parse", "--verify", "HEAD^{commit}")
    spec = spec_for(sha)
    result, ok = dict(distribution=sha, image=tool_probe.IMAGE, profiles={}), True
    with box.exclusive(client[2]) as reaped:
        result["reaped"] = reaped
        for name in names:
            support = SUPPORT[name]
            if not support["offline"]:
                result["profiles"][name] = dict(verdict="unsupported", gaps=support["gaps"])
                continue
            cli, _, model, effort, version = ROUTES[name]
            found = shutil.which(cli)
            require(found, f"{cli} {version} required")
            binary = Path(found).resolve()
            files = pinned(ADAPTERS[name], binary)
            rows = []
            for case, variant, expected, asked in CONFORMANCE[name]:
                adapter = ADAPTERS[name](asked or model, effort)
                if asked:
                    # The harness asks for another model. The gateway still enforces the approved one.
                    adapter.route = dataclasses.replace(adapter.route, model=model)
                upstream = UPSTREAMS[name](model, variant)
                got = sample(adapter, case, spec, files, upstream, client, DockerWorkspace(*client))
                ok &= got["verdict"] == expected
                rows.append(dict(case=case, variant=variant, expected=expected, **got))
            result["profiles"][name] = dict(version=version, live=False, gaps=support["gaps"], samples=rows)
    return result, 0 if ok else 1


def print_result(result):
    print(json.dumps(result, indent=2))
