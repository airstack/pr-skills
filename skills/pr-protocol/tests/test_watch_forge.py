"""aos watch collector scheduling: slow and stalled forge reads, independent retries, checkpoints, accounting
and fencing. Offline: fake time and forge. Worker threads only where a read must stay in flight."""
# ruff: noqa: F811 — tests take the shared `fleet` fixture by name

from __future__ import annotations

import threading
import time

from test_watch import FakeForge, fleet  # noqa: F401 — the fixture registers here; sets sys.path

import aos_state  # noqa: E402
import aos_watch_engine as engine  # noqa: E402
import aos_watch_sources as sources  # noqa: E402
import aos_watch_store as store  # noqa: E402


class SlowForge(FakeForge):
    """Wraps the fleet's fake forge. Records each request with the fake time and whether the fleet lock was held.
    A gated kind blocks until released, then costs `cost` seconds of fake time. `fail` maps a request number to
    the error that request raises."""

    def __init__(self, inner, clock):
        self.__dict__.update(inner.__dict__)
        self.clock = clock
        self.log = []  # (kind, fake time, fleet lock held)
        self.sizes = []  # bytes of each answered request
        self.queries = []
        self.gate = {}  # kind -> Event
        self.blocked = threading.Event()
        self.cost = 0.0
        self.fail_at = {}  # request number, from 1 -> SourceError
        self.lock = aos_state.path().with_suffix(".lock")

    def _enter(self, kind):
        self.log.append((kind, self.clock.now(), store.held(self.lock)))
        gate = self.gate.get(kind)
        if gate is not None and not gate.is_set():
            self.blocked.set()
            gate.wait(10)
            self.clock.t += self.cost
        error = self.fail_at.pop(len(self.log), None)
        if error is not None:
            raise error

    def rest(self, path):
        self._enter("rest")
        r = super().rest(path)
        self.sizes.append(r.size)
        return r

    def graphql(self, query, variables):
        self._enter("graphql")
        self.queries.append(query)
        r = super().graphql(query, variables)
        self.sizes.append(r.size)
        return r

    def kinds(self, kind):
        return [t for k, t, _ in self.log if k == kind]


class ScriptClock:
    """Fake time. A step due at a time runs on the main thread when a sleep crosses it."""

    real = False

    def __init__(self, clock):
        self.inner = clock
        self.steps = []

    @property
    def t(self):
        return self.inner.t

    @t.setter
    def t(self, value):
        self.inner.t = value

    def now(self):
        return self.inner.t

    def at(self, when, fn):
        self.steps.append((when, fn))

    def sleep(self, s):
        self.inner.t += max(0.0, s)
        for step in [x for x in self.steps if x[0] <= self.inner.t]:
            self.steps.remove(step)
            step[1]()


def collector(fleet, *, threads=True):
    """A collector on the script clock. Its reads run on threads that return once they finish or block."""
    col = fleet.boot()
    clock = ScriptClock(fleet.clock)
    forge = SlowForge(fleet.forge, clock)
    col.clock, col.forge = clock, forge
    col.join_s = 0.0

    def spawn(work):
        if not threads:
            work()
            return
        forge.blocked.clear()
        t = threading.Thread(target=work, daemon=True)
        t.start()
        while t.is_alive() and not forge.blocked.is_set():
            time.sleep(0.001)

    col.spawn = spawn
    passes = []
    local = col.local_pass

    def timed():
        passes.append(clock.now())
        local()

    col.local_pass = timed
    return col, clock, forge, passes


def read(source):
    with store.locked() as data, store.database(data, write=False) as db:
        row = db.execute("SELECT * FROM metric WHERE source=?", (source,)).fetchone()
        return dict(
            cursor=store.cursor(db, source),
            health=store.health(db, source),
            metric=dict(row) if row else None,
            evidence=store.evidence(db, "directive" if source == "board" else "pr"),
        )


def test_a_stalled_forge_read_never_delays_local_passes(fleet):
    fleet.watermark("c", "web", 0)
    fleet.forge.board(100)
    fleet.forge.directive(100, 11, "web")
    fleet.forge.pr(7, "a" * 40)
    col, clock, forge, passes = collector(fleet)
    t0 = clock.now()
    forge.gate["graphql"] = threading.Event()
    forge.cost = 25
    clock.at(t0 + 200, lambda: (forge.gate["graphql"].set(), col.reads["pr"].done.wait(10)))
    assert col.run(max_steps=60) == 0
    out = col.out.getvalue()
    # Local passes every five seconds while the PR read stalls. The board keeps its own minute sweep.
    # A settled read adds a pass at once, so check the gaps, not the count.
    before = [round(t - t0, 6) for t in passes if t < t0 + 200]
    assert set(range(0, 200, engine.LOCAL_S)) <= set(before)
    assert max(y - x for x, y in zip(before, before[1:])) <= engine.LOCAL_S
    assert [round(t - t0, 6) for t in sorted(set(forge.kinds("rest")))][:5] == [0, 60, 120, 180, 240]
    assert [r["subject"] for r in fleet.reasons("c")] == ["directive:100:11"]
    # One read in flight: no second PR request while the first stalls. The stall is one gap.
    assert forge.kinds("graphql")[0] == t0
    assert out.count("WATCH-GAP|pr|stalled") == 1 and out.index("WATCH-GAP|pr|stalled") < out.index("RESTORED|pr")
    pr = read("pr")
    assert set(pr["evidence"]) == {"7"} and pr["metric"]["calls"] >= 1 and pr["health"]["failing"] is None
    assert store.heartbeat_age(aos_state.read(), clock.now()) < store.STALE_S


def test_retries_keep_independent_deadlines(fleet):
    fleet.forge.board(100)
    fleet.forge.pr(7, "a" * 40)
    col, clock, forge, _ = collector(fleet, threads=False)
    t0 = clock.now()
    # Board first, then PR. Request 1 lists boards and request 2 is the PR read. Request 3, the board's first
    # retry, also fails, so the next board retry waits ten seconds.
    forge.fail_at = {
        1: sources.SourceError("status=502"),
        2: sources.SourceError("rate limited", 30),
        3: sources.SourceError("status=502"),
    }
    assert col.run(max_steps=40) == 0
    rest, gql = forge.kinds("rest"), forge.kinds("graphql")
    # Board: fail at 0, retry 5 s later, fail, retry 10 s later, then the minute sweep from that start.
    assert rest[:3] == [t0, t0 + 5, t0 + 15] and t0 + 75 in rest
    # PR: retry-after 30 seconds, independent of the board's backoff.
    assert gql[:2] == [t0, t0 + 30] and gql[2] == t0 + 90
    out = col.out.getvalue()
    assert out.count("WATCH-GAP|board|") == 1 and out.count("WATCH-GAP|pr|") == 1
    assert out.count("WATCH-RESTORED|") == 2


def test_failure_after_the_first_board_page_keeps_finished_pages(fleet, monkeypatch):
    monkeypatch.setattr(sources, "PAGE", 2)
    fleet.watermark("c", "web", 0)
    fleet.forge.board(100)
    for cid in range(1, 7):
        fleet.forge.directive(100, cid, "web")
    col, clock, forge, _ = collector(fleet, threads=False)
    with fleet.edit() as d:
        d["assignments"]["o"]["prs"] = []
    # Request 1 lists boards, request 2 reads page 1, request 3 fails with a body.
    forge.fail_at = {3: sources.SourceError("status=502|exit=1", size=17)}
    col.forge_pass()
    board = read("board")
    assert sorted(board["evidence"]) == ["100:1", "100:2"]
    assert board["cursor"]["board"] == 100 and board["cursor"]["page"] == 2 and board["cursor"]["last"] == 2
    assert board["metric"] == dict(source="board", calls=3, bytes=sum(forge.sizes) + 17, errors=1)
    assert not any(held for *_, held in forge.log)  # No request under the fleet lock.
    assert board["health"]["failures"] == 1 and board["health"]["next"] == clock.now() + 5
    with store.locked() as data, store.database(data, write=False) as db:
        assert store.flag(db, "board-top") is None  # A partial snapshot never proves completeness.
    clock.sleep(5)
    col.forge_pass()
    col.local_pass()
    assert [int(r["subject"].rsplit(":", 1)[1]) for r in fleet.reasons("c")] == list(range(1, 7))
    assert read("board")["health"]["failing"] is None


def test_failure_after_the_first_pr_page_keeps_finished_evidence(fleet, monkeypatch):
    monkeypatch.setattr(sources, "PAGE", 2)
    with fleet.edit() as d:
        d["assignments"]["o"]["prs"] = [7, 8, 9, 10]
    for n in (7, 8, 9, 10):
        fleet.forge.pr(n, "a" * 40)
    col, clock, forge, _ = collector(fleet, threads=False)
    col.rotation = 1  # PR first
    forge.fail_at = {2: sources.SourceError("graphql errors", size=40)}
    col.forge_pass()
    pr = read("pr")
    assert sorted(pr["evidence"]) == ["7", "8"] and pr["cursor"]["offset"] == 2
    assert pr["metric"]["calls"] == 2 and pr["metric"]["errors"] == 1
    assert pr["metric"]["bytes"] == forge.sizes[0] + 40
    clock.sleep(5)
    forge.queries.clear()
    col.forge_pass()
    # Resume at the next page. The finished page is not read again.
    assert "p9:" in forge.queries[0] and "p7:" not in forge.queries[0]
    assert sorted(read("pr")["evidence"]) == ["10", "7", "8", "9"]


def test_the_gh_adapter_counts_bytes_of_a_failed_request():
    class P:
        stdout = 'HTTP/2.0 502 Bad Gateway\ncontent-type: application/json\n\n{"message":"bad"}'
        returncode = 1

    forge = sources.GhForge("example/example", run=lambda *a, **k: P())
    try:
        forge.rest("repos/example/example/issues")
    except sources.SourceError as exc:
        assert exc.size == len(P.stdout.encode()) and exc.partial is None
    else:
        raise AssertionError("no error")
    meter = engine.Metered(forge, threading.Event())
    try:
        meter.rest("x")
    except sources.SourceError:
        pass
    assert meter.calls == 1 and meter.size == len(P.stdout.encode())


def test_a_fenced_generation_never_settles_its_read(fleet):
    fleet.forge.pr(7, "a" * 40)
    with fleet.edit() as d:
        d["assignments"]["o"]["prs"] = [7]
    col, clock, forge, _ = collector(fleet)
    t0 = clock.now()
    forge.gate["graphql"] = threading.Event()

    def stop():
        assert fleet.cli("d", "stop")[0] == 0
        forge.gate["graphql"].set()
        col.reads["pr"].done.wait(10)

    clock.at(t0 + 10, stop)
    assert col.run(max_steps=10) == 0
    assert "WATCH-STOPPED|fenced|generation=1" in col.out.getvalue()
    pr = read("pr")
    assert pr["cursor"] is None and pr["metric"] is None and not pr["evidence"]


def test_shutdown_stops_requests_and_settles_nothing(fleet, monkeypatch):
    monkeypatch.setattr(sources, "PAGE", 1)
    with fleet.edit() as d:
        d["assignments"]["o"]["prs"] = [7, 8]
    for n in (7, 8):
        fleet.forge.pr(n, "a" * 40)
    col, clock, forge, _ = collector(fleet)
    forge.gate["graphql"] = threading.Event()
    assert col.run(max_steps=2) == 0
    pending = col.reads["pr"]
    forge.gate["graphql"].set()
    assert pending.done.wait(10)
    # The second page never starts after shutdown, and the finished read is never committed.
    assert len(forge.kinds("graphql")) == 1 and str(pending.error) == "stopped"
    pr = read("pr")
    assert pr["cursor"] is None and not pr["evidence"]


def test_a_moved_cursor_drops_the_read_but_counts_it(fleet):
    fleet.forge.pr(7, "a" * 40)
    col, clock, forge, _ = collector(fleet, threads=False)
    col.rotation = 1
    original = forge._enter

    def enter(kind):
        if kind == "graphql":
            with store.locked() as data, store.database(data) as db:
                store.set_cursor(db, clock.now(), "pr", dict(offset=0, moved=True))
        original(kind)

    forge._enter = enter
    col.forge_pass()
    pr = read("pr")
    assert pr["cursor"] == dict(offset=0, moved=True) and not pr["evidence"] and pr["metric"]["calls"] == 1


def test_the_heartbeat_needs_finished_local_passes(fleet):
    col = fleet.boot()
    assert col.beating()
    col.local_done = time.monotonic() - engine.LOCAL_LATE_S - 1
    assert not col.beating()


def test_supervisor_ends_during_read_before_next_local_pass(fleet):
    fleet.forge.pr(7, "a" * 40)
    col, clock, forge, _ = collector(fleet)
    forge.gate["graphql"] = threading.Event()

    def end_supervisor():
        with fleet.edit() as d:
            d["seats"]["d"]["executions"][-1]["ended"] = "now"
        forge.gate["graphql"].set()
        assert col.reads["pr"].done.wait(10)

    clock.at(clock.now() + 5, end_supervisor)
    assert col.run(max_steps=10) == 1
    assert "WATCH-EXIT|binding" in col.out.getvalue()
    assert not read("pr")["evidence"]
    with store.locked() as data, store.database(data, write=False) as db:
        assert not store.generation_live(data, db, 1)


def test_one_missing_pr_never_slows_the_shared_sweep(fleet):
    fleet.forge.board(100)
    with fleet.edit() as d:
        d["assignments"]["o"]["prs"] = [7, 8]
    fleet.forge.pr(7, "a" * 40)
    fleet.forge.pr(8, "b" * 40)
    fleet.forge.drop.add(8)
    col, clock, forge, _ = collector(fleet, threads=False)
    start = clock.now()
    clock.at(start + 300, lambda: fleet.forge.pr(7, "c" * 40))
    assert col.run(max_steps=100) == 0
    assert [t-start for t in forge.kinds("graphql")][:7] == list(range(0, 361, 60))
    pr = read("pr")
    assert pr["evidence"]["7"]["head"] == "c" * 40
    assert pr["health"]["ok"] >= start + 360 and pr["health"]["failing"] is None
    assert col.out.getvalue().count("WATCH-GAP|pr-records|") == 1
    assert "PR-GAPS|count=1|prs=8" in fleet.cli(None, "status")[1]
    fleet.forge.drop.clear()
    col.forge_pass()
    assert "WATCH-RESTORED|pr-records" in col.out.getvalue()
    assert "PR-GAPS|" not in fleet.cli(None, "status")[1]
