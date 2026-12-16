"""aos watch offline: fake time, forge, delivery and processes. No network, model or live fleet."""

from __future__ import annotations

import io
import json
import os
import sys
import time
from pathlib import Path

import pytest

S = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(S))
import aos_binding  # noqa: E402
import aos_state  # noqa: E402
import aos_watch  # noqa: E402
import aos_watch_engine as engine  # noqa: E402
import aos_watch_sources as sources  # noqa: E402
import aos_watch_store as store  # noqa: E402

class FakeClock:
    real = False

    def __init__(self, t=None):
        self.t = time.time() if t is None else t

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += max(0.0, s)


SIG = "\n\n<!-- @aos-sig -->– From {skill} | m on e | {agent}@box<!-- @aos-sig-end -->"


def tag(action, skill, agent, body="", **fields):
    """A comment body in the format `aos tag` writes: the v2 tag line, prose, then the signature footer."""
    extra = "".join(f" {k}={v}" for k, v in fields.items())
    return f"<!-- @aos action={action} skill={skill} agent={agent}{extra} v=2 -->\n{body}" + SIG.format(
        skill=skill, agent=agent
    )


class FakeForge:
    """REST board and comment reads and GraphQL PR evidence from in-memory state, in GitHub's formats.
    Records every call."""

    def __init__(self, fleet_header):
        self.header = fleet_header
        self.boards = {}  # number -> dict(open, created, previous)
        self.comments = {}  # issue or PR number -> comments
        self.prs = {}  # number -> node
        self.threads = {}  # number -> thread nodes beyond the first page
        self.reviews = {}  # PR number -> REST review rows
        self.calls = []
        self.fail = []  # queued SourceError instances
        self.drop = set()  # PR numbers missing from an answer
        self.errors = set()  # PR numbers that carry a GraphQL error in a partial answer
        self.stamp = 0

    def time(self):
        self.stamp += 1
        return f"2026-12-15T00:{self.stamp // 60:02d}:{self.stamp % 60:02d}Z"

    def board(self, number, created="2026-12-15T00:00:00Z", open_=True, previous=None):
        self.boards[number] = dict(open=open_, created=created, previous=previous)
        self.comments.setdefault(number, [])

    def body(self, number):
        previous = self.boards[number]["previous"]
        return (
            "<!-- board heartbeat=2026-12-15T00:00:00Z -->\n"
            f"{self.header}\n# Active board 2026-12-15\n\n"
            f"Previous board: {('#' + str(previous)) if previous else 'none'}\n\n## Plan\n\nplan\n"
        )

    def post(self, number, cid, body):
        at = self.time()
        self.comments.setdefault(number, []).append(dict(id=cid, created_at=at, updated_at=at, body=body))

    def directive(self, number, cid, lane, agent="d", text=None):
        self.post(number, cid, tag("directive", "pr-director", agent, text or f"order {cid}", lane=lane))

    def edit(self, number, cid, body):
        c = next(c for c in self.comments[number] if c["id"] == cid)
        c.update(body=body, updated_at=self.time())

    def delete(self, number, cid):
        self.comments[number] = [c for c in self.comments[number] if c["id"] != cid]

    def review(self, number, rid, body, state="COMMENTED"):
        """A PR review in the REST format: `submitted_at`, never `created_at`."""
        row = dict(id=rid, body=body, state=state, submitted_at=self.time(), commit_id=self.prs[number]["headRefOid"])
        self.reviews.setdefault(number, []).append(row)

    def _maybe_fail(self):
        if self.fail:
            raise self.fail.pop(0)

    def rest(self, path):
        from urllib.parse import parse_qs, urlsplit

        self.calls.append(("rest", path))
        self._maybe_fail()
        url = urlsplit(path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path.endswith("/issues"):
            assert q == dict(labels="active-board", state="open", per_page="10")
            body = [
                dict(number=n, created_at=b["created"], body=self.body(n)) for n, b in self.boards.items() if b["open"]
            ]
        elif url.path.endswith("/reviews"):
            number = int(url.path.split("/pulls/")[1].split("/")[0])
            page, per = int(q["page"]), int(q["per_page"])
            body = self.reviews.get(number, [])[(page - 1) * per : page * per]
        else:
            number = int(url.path.split("/issues/")[1].split("/")[0])
            rows = [c for c in self.comments.get(number, []) if c["updated_at"] >= q.get("since", "")]
            page, per = int(q["page"]), int(q["per_page"])
            body = rows[(page - 1) * per : page * per]
        return sources.Response(200, {}, body, len(json.dumps(body)))

    def graphql(self, query, variables):
        self.calls.append(("graphql", query.count("pullRequest(")))
        self._maybe_fail()
        if "$after" in query:
            n = int(query.split("pullRequest(number: ")[1].split(")")[0])
            rest = self.threads.get(n, [])
            start = int(variables["after"].split(":")[1])
            page = rest[start : start + 100]
            more = start + 100 < len(rest)
            node = dict(
                number=n,
                headRefOid=self.prs[n]["headRefOid"],
                reviewThreads=dict(pageInfo=dict(hasNextPage=more, endCursor=f"c:{start + 100}"), nodes=page),
            )
            body = {"data": {"repository": {f"p{n}": node}}}
            return sources.Response(200, {}, body, len(json.dumps(body)))
        repo, errors = {}, []
        for n, node in self.prs.items():
            if f"p{n}:" not in query or n in self.drop:
                continue
            if n in self.errors:
                repo[f"p{n}"] = None
                errors.append(dict(type="NOT_FOUND", path=["repository", f"p{n}"], message="x"))
                continue
            if "labels" not in node:  # a partial record, as written
                repo[f"p{n}"] = node
                continue
            rows, reviews = self.comments.get(n, []), self.reviews.get(n, [])
            node = dict(
                node,
                comments=dict(totalCount=len(rows), nodes=[dict(databaseId=c["id"]) for c in rows[-1:]]),
                reviews=dict(totalCount=len(reviews), nodes=[dict(databaseId=c["id"]) for c in reviews[-1:]]),
                labels=dict(totalCount=len(node["labels"]), nodes=[dict(name=x) for x in node["labels"][:100]]),
            )
            more = bool(self.threads.get(n))
            node["reviewThreads"] = dict(
                pageInfo=dict(hasNextPage=more, endCursor="c:0" if more else None), nodes=node["reviewThreads"]["nodes"]
            )
            repo[f"p{n}"] = node
        body = {"data": {"repository": repo}}
        if errors:
            body["errors"] = errors
        return sources.Response(200, {}, body, len(json.dumps(body)))

    def pr(self, n, head, ci="SUCCESS"):
        self.prs[n] = dict(
            number=n,
            state="OPEN",
            headRefOid=head,
            mergeable="MERGEABLE",
            reviewDecision=None,
            commits={"nodes": [{"commit": {"oid": head, "statusCheckRollup": {"state": ci}}}]},
            reviewThreads={"nodes": []},
            labels=[],
        )

    @staticmethod
    def thread(i, resolved=False):
        return dict(id=f"PRRT_kwDO{i:08d}", isResolved=resolved)


SEATS = [
    # id, role, parent, lane, mode
    ("d", "pr-director", None, None, "role"),
    ("c", "pr-coordinator", "d", "web", "board"),
    ("c2", "pr-coordinator", "d", "ops", "board"),
    ("o", "pr-owner", "c", "web", "role"),
    ("i", "pr-implementer", "o", "web", "role"),
    ("ru", "pr-ruler", "o", "web", "role"),
]


@pytest.fixture
def fleet(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AOS_DIR", str(tmp_path))
    monkeypatch.setenv("AOS_BOARD_HOME", str(tmp_path))
    monkeypatch.setenv("AOS_RUNTIME", "unknown")
    monkeypatch.setenv("AOS_T3", "1")
    monkeypatch.delenv("T3CODE_THREAD_ID", raising=False)
    aos_state.init("example/example", "test")
    runs = {}
    with aos_state.transaction() as d:
        for sid, role, parent, lane, mode in SEATS:
            seat = dict(
                id=sid, parent=parent, skill=role, lane=lane, mode=mode, scope={"pr": 7} if role == "pr-ruler" else {},
                prs=[7] if sid in ("o", "i") else [], issues=[9] if sid in ("o", "i") else [], status="active",
                fleet=d["fleet"], executions=[],
            )
            d["seats"][sid] = seat
            runs[sid] = aos_binding.start(d, seat, dict(aos_binding.runtime(os.environ), thread=f"thread-{sid}"), {})["id"]
        d["roots"] = {"d": dict(kind="director", issues=[], prs=[])}
        d["assignments"] = {"o": dict(root="d", terminal="land", prs=[7], issues=[9])}
        header = aos_state.header(d)
    (tmp_path / "board").mkdir()

    fake = FakeClock()
    # Every command reads the same fake wall clock.
    monkeypatch.setattr(aos_watch, "wall", fake.now)

    class Fleet:
        root = tmp_path
        clock = fake
        forge = FakeForge(header)

        def act(self, sid):
            if sid is None:
                for k in ("AOS_AGENT", "AOS_SKILL", "AOS_EXECUTION", "T3CODE_THREAD_ID"):
                    monkeypatch.delenv(k, raising=False)
                return
            role = next(r for s, r, *_ in SEATS if s == sid)
            # Each seat has its own delivery route.
            monkeypatch.setenv("T3CODE_THREAD_ID", f"thread-{sid}")
            monkeypatch.setenv("AOS_AGENT", sid)
            monkeypatch.setenv("AOS_SKILL", role)
            monkeypatch.setenv("AOS_EXECUTION", runs[sid])

        def run(self, sid):
            return runs[sid]

        def seat(self, sid, role, parent, lane=None, mode="role", **scope):
            """Add a live seat with one execution after boot."""
            with aos_state.transaction() as d:
                seat = dict(id=sid, parent=parent, skill=role, lane=lane, mode=mode, scope=scope, status="active",
                            fleet=d["fleet"], executions=[])
                d["seats"][sid] = seat
                runs[sid] = aos_binding.start(d, seat, aos_binding.runtime(os.environ), {})["id"]
            return runs[sid]

        def cli(self, sid, *argv, **kw):
            self.act(sid)
            out = io.StringIO()
            old = sys.stdout
            sys.stdout = out
            try:
                code = aos_watch.main(list(argv))
            finally:
                sys.stdout = old
            return code, out.getvalue()

        def boot(self):
            """Start generation one as the director, then hand back a collector for stepping."""
            self.act("d")
            args = aos_watch.parse(["start", "--shadow", "--max-steps", "1"])
            out = io.StringIO()
            assert aos_watch.start(args, self.clock, self.forge, out) == 0, out.getvalue()
            data = aos_state.read()
            gen = data["watch"]["generation"]
            return engine.Collector(gen, "i" * 32, ("d", runs["d"]), self.clock, self.forge, io.StringIO(), tmp_path)

        def edit(self):
            return aos_state.transaction()

        def reasons(self, seat=None, states=store.OPEN):
            with store.locked() as data, store.database(data, write=False) as db:
                rows = [dict(r) for r in db.execute("SELECT * FROM reason ORDER BY id")]
            return [r for r in rows if (seat is None or r["seat"] == seat) and r["state"] in states]

        def watermark(self, sid, lane, value):
            (tmp_path / "board" / f"state-lane-{lane}-{sid}.json").write_text(json.dumps({"last_id": value}))

        def enable(self, sid, gate="--pilot"):
            code, out = self.cli(None, "enable", "--seat", sid, "--execution", runs[sid], "--operator", gate)
            assert code == 0, out
            return out

        def wait(self, sid, *extra, max_m=0.0):
            self.act(sid)
            args = aos_watch.parse(["wait", "--max-m", str(max_m), *extra])
            out = io.StringIO()
            code = aos_watch.wait(args, self.clock, out)
            return code, out.getvalue()

        def beat(self, collector):
            store.write_heartbeat(collector.generation, collector.instance, self.clock.now())

    f = Fleet()
    yield f
    f.act(None)


def tokens(text):
    return [p.split("=", 1)[1] for line in text.splitlines() for p in line.split("|") if p.startswith("token=")]


# --- lifecycle -------------------------------------------------------------


def test_start_requires_shadow_scheduler_and_one_live_generation(fleet):
    assert fleet.cli("d", "start")[0] == 1
    code, out = fleet.cli("o", "start", "--shadow")
    assert code == 1 and "director or queue root" in out
    col = fleet.boot()
    assert col.generation == 1
    lock = store.try_lock(store.collector_lock())
    try:
        code, out = fleet.cli("d", "start", "--shadow")
        assert code == 1 and out.startswith("WATCH-BUSY|generation=1|")
    finally:
        os.close(lock)
    code, out = fleet.cli(None, "status")
    assert code == 0 and "|state=live" in out.splitlines()[0]
    assert "QUIET|off" in out


def test_unexplained_storage_is_degraded_never_reinitialized(fleet):
    store.db_path().write_text("")
    code, out = fleet.cli("d", "start", "--shadow")
    assert code == 2 and out.startswith("INSTRUMENT|unexplained watch state")
    assert fleet.cli(None, "status")[0] == 2


def test_missing_store_restores_existing_waits(fleet):
    fleet.boot()
    fleet.enable("o")
    store.db_path().unlink()
    code, out = fleet.cli("o", "wait", "--max-m", "0")
    assert code == 2 and "INSTRUMENT|missing watch database" in out
    assert fleet.cli(None, "status")[0] == 2


def test_stop_fences_generation_and_stale_collector_never_publishes(fleet):
    col = fleet.boot()
    code, out = fleet.cli("c", "stop")
    assert code == 1 and "bound supervisor" in out
    code, out = fleet.cli("d", "stop")
    assert code == 0 and out.startswith("WATCH-STOPPED|generation=1|released=yes")
    assert col.run(max_steps=1) == 0
    assert "WATCH-STOPPED|fenced|generation=1" in col.out.getvalue()
    # A replacement fences every earlier generation. The old one cannot publish.
    newer = fleet.boot()
    assert newer.generation == 2
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    old = engine.Collector(1, "x" * 32, ("d", fleet.run("d")), fleet.clock, fleet.forge, io.StringIO(), fleet.root)
    with pytest.raises(engine.Stop):
        old.local_pass()
    assert not fleet.reasons("o")
    newer.local_pass()
    assert [r["source"] for r in fleet.reasons("o")] == ["classification"]


def test_collector_exits_when_supervisor_execution_ends(fleet):
    col = fleet.boot()
    with fleet.edit() as d:
        d["seats"]["d"]["executions"][-1]["ended"] = "now"
    assert col.run(max_steps=1) == 1
    assert "WATCH-EXIT|binding|generation=1" in col.out.getvalue()
    with store.locked() as data, store.database(data, write=False) as db:
        assert not store.generation_live(data, db, 1)


# --- local sources ---------------------------------------------------------


def test_inbox_reason_carries_ids_only_and_clears_on_inbox_ack(fleet):
    import aos_inbox

    col = fleet.boot()
    fleet.act("o")
    aos_inbox.operate(lambda b: b.publish(("seat", "i"), "", "secret brief text"), create=True)
    col.local_pass()
    (r,) = fleet.reasons("i")
    assert r["source"] == "inbox" and r["subject"].startswith("msg:") and "secret" not in json.dumps(r)
    fleet.act("i")
    aos_inbox.operate(lambda b: b.inbox())
    aos_inbox.operate(lambda b: b.ack([int(r["revision"])]))
    col.local_pass()
    assert not fleet.reasons("i")


def review_plan(readers=("rv",), cold=(), head="a" * 40, **extra):
    """A plan in the shape `aos review plan` records."""
    return dict(
        pr=7, owner="o", head=head, revision="rev-1", policy="p", issues=[9],
        minimum=dict(level="standard", reads=len(readers), cold=len(cold), restricted=False),
        readers=list(readers), cold=list(cold), package="pkg", coldPackage="cold-pkg" if cold else None,
        id="review-1", results={}, prior=[], editors=[], editorSeats=[], **extra,
    )


def reader_result(fleet, sid, verdict="LGTM", package="pkg", plan="review-1"):
    return dict(plan=plan, package=package, execution=fleet.run(sid), actor="x" + sid, verdict=verdict,
                findings=["c1"] if verdict == "BLOCKS" else [], edited=False)


def test_review_signoff_with_unchanged_pr_state_reaches_owner(fleet):
    col = fleet.boot()
    fleet.seat("rv", "pr-reviewer", "o", "web", pr=7)
    with fleet.edit() as d:
        d["reviews"] = {"7": review_plan()}
    col.local_pass()
    assert not fleet.reasons("o")
    with fleet.edit() as d:
        d["reviews"]["7"]["results"] = {"rv": reader_result(fleet, "rv")}
    col.local_pass()
    got = {(r["source"], r["code"]) for r in fleet.reasons("o")}
    assert got == {("review", "signoff"), ("landing", "enqueue")}


def test_classification_retries_collapse_and_policy_change_supersedes(fleet):
    col = fleet.boot()
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    col.local_pass()
    col.local_pass()
    assert len(fleet.reasons("o")) == 1
    with fleet.edit() as d:
        d["classifications"]["7"]["revision"] = "r2"
    col.local_pass()
    (r,) = fleet.reasons("o")
    states = [x["state"] for x in fleet.reasons("o", states=("pending", "superseded"))]
    assert states == ["superseded", "pending"] and r["state"] == "pending"


def test_decision_transitions_reach_the_waiting_participant(fleet):
    col = fleet.boot()
    with fleet.edit() as d:
        d["decisions"] = {"q1": dict(owner="o", requester="o", recipient="ru", status="pending",
                                     execution=fleet.run("ru"), scope="pr", number=7)}
    col.local_pass()
    assert [r["code"] for r in fleet.reasons("ru")] == ["pending"]
    with fleet.edit() as d:
        d["decisions"]["q1"].update(status="answered", response="ref")
    col.local_pass()
    assert not fleet.reasons("ru")
    assert [r["code"] for r in fleet.reasons("o")] == ["answered"]


def test_landing_offer_goes_to_root_and_merger_sees_only_its_grant(fleet):
    col = fleet.boot()
    with fleet.edit() as d:
        d["landing"] = dict(queue=[dict(owner="o", root="d", pr=7, head="h1", lane="web", issues=[9])], revision=1,
                            lease=dict(phase="offered", root="d", generation="g1", pr=7, head="h1"))
    col.local_pass()
    assert [(r["source"], r["code"]) for r in fleet.reasons("d")] == [("landing", "offer")]
    with fleet.edit() as d:
        seat = dict(id="m", parent="d", skill="pr-merger", lane=None, mode="role", scope={"pr": 7}, status="active",
                    fleet=d["fleet"], executions=[])
        d["seats"]["m"] = seat
        aos_binding.start(d, seat, aos_binding.runtime(os.environ), {})
        d["landing"]["lease"].update(phase="active", merger="m")
        d["landing"]["queue"].append(dict(owner="o", root="d", pr=8, head="h2", lane="web", issues=[]))
    col.local_pass()
    assert not fleet.reasons("d")
    assert [r["subject"] for r in fleet.reasons("m")] == ["grant:7"]


# --- forge sources ---------------------------------------------------------


def test_four_directives_two_lanes_global_and_rotation(fleet):
    col = fleet.boot()
    fleet.watermark("c", "web", 0)
    fleet.watermark("c2", "ops", 0)
    fleet.forge.board(100)
    for cid, lane in [(11, "web"), (12, "ops"), (13, "web"), (14, "all")]:
        fleet.forge.directive(100, cid, lane)
    col.forge_pass()
    col.local_pass()
    assert [r["subject"] for r in fleet.reasons("c")] == ["directive:100:11", "directive:100:13", "directive:100:14"]
    assert [r["subject"] for r in fleet.reasons("c2")] == ["directive:100:12", "directive:100:14"]
    # Rotation before the web lane acknowledges. The predecessor finishes first and work carries over.
    fleet.forge.directive(100, 15, "web")
    fleet.forge.boards[100]["open"] = False
    fleet.forge.board(101, created="2026-12-16T00:00:00Z")
    fleet.forge.directive(101, 21, "ops")
    col.forge_pass()
    col.local_pass()
    assert [r["subject"] for r in fleet.reasons("c")][-1] == "directive:100:15"
    assert "directive:101:21" in [r["subject"] for r in fleet.reasons("c2")]
    fleet.watermark("c", "web", 15)
    col.local_pass()
    assert not fleet.reasons("c")
    assert len(fleet.reasons("c2")) == 3


def test_missing_watermark_requests_reconciliation_without_marking_the_tip(fleet):
    col = fleet.boot()
    fleet.watermark("c2", "ops", 0)
    fleet.forge.board(100)
    fleet.forge.directive(100, 11, "web")
    col.forge_pass()
    col.local_pass()
    assert not fleet.reasons("c")
    (r,) = fleet.reasons("d")
    assert r["code"] == "reconcile-directives" and r["class"] == "reconcile"
    fleet.watermark("c", "web", 5)
    col.local_pass()
    assert [r["subject"] for r in fleet.reasons("c")] == ["directive:100:11"]
    assert not fleet.reasons("d")


def test_board_pages_are_bounded_and_resume_from_the_cursor(fleet, monkeypatch):
    monkeypatch.setattr(sources, "PAGE", 2)
    monkeypatch.setattr(sources, "PAGES", 3)
    col = fleet.boot()
    fleet.watermark("c", "web", 0)
    fleet.forge.board(100)
    for cid in range(1, 10):
        fleet.forge.directive(100, cid, "web")
    col.forge_pass()
    col.local_pass()
    # One list call and two comment pages: four directives so far.
    assert len(fleet.reasons("c")) == 4
    for _ in range(3):
        before = len(fleet.forge.calls)
        col.forge_pass()
        assert len([c for c in fleet.forge.calls[before:] if c[0] == "rest"]) <= sources.PAGES
    col.local_pass()
    assert [int(r["subject"].rsplit(":", 1)[1]) for r in fleet.reasons("c")] == list(range(1, 10))


def test_pr_evidence_pages_partial_answers_and_rate_limits(fleet, monkeypatch):
    monkeypatch.setattr(sources, "PAGE", 2)
    monkeypatch.setattr(sources, "PAGES", 2)
    col = fleet.boot()
    with fleet.edit() as d:
        d["assignments"]["o"]["prs"] = [7, 8, 9, 10, 11]
    for n in (7, 8, 9, 10, 11):
        fleet.forge.pr(n, "h1", ci="FAILURE")
    fleet.forge.board(100)
    fleet.forge.calls.clear()
    col.forge_pass()
    assert [c for c in fleet.forge.calls if c[0] == "graphql"] == [("graphql", 2), ("graphql", 2)]
    col.forge_pass()
    col.local_pass()
    assert len([r for r in fleet.reasons("o") if r["source"] == "pr"]) == 5
    # A missing node never clears work or evidence.
    fleet.forge.drop.add(7)
    col.forge_pass()
    col.forge_pass()
    col.local_pass()
    assert "pr:7" in [r["subject"] for r in fleet.reasons("o")]
    # Rate limit: one gap line per outage, backoff, last good evidence kept.
    assert "WATCH-GAP|pr-records|incomplete PR evidence" in col.out.getvalue()
    fleet.forge.drop.clear()
    fleet.clock.sleep(5)
    col.forge_pass()
    assert "WATCH-RESTORED|pr-records" in col.out.getvalue()
    fleet.forge.fail = [sources.SourceError("rate limited", 90), sources.SourceError("rate limited", 90)]
    col.out = io.StringIO()
    col.forge_pass()
    with store.locked() as data, store.database(data, write=False) as db:
        h = store.health(db, "board"), store.health(db, "pr")
    assert all(x["failures"] == 1 and x["next"] >= fleet.clock.now() + 90 for x in h)
    col.forge_pass()  # inside the backoff: no request
    assert col.out.getvalue().count("WATCH-GAP|") == 2
    fleet.clock.sleep(91)
    fleet.forge.pr(7, "h2")
    col.forge_pass()
    col.forge_pass()
    col.forge_pass()
    col.local_pass()
    assert col.out.getvalue().count("WATCH-RESTORED|") == 2
    pr7 = [r for r in fleet.reasons("o", states=("pending", "superseded")) if r["subject"] == "pr:7"]
    assert [r["state"] for r in pr7] == ["superseded", "pending"]


def test_backoff_bounds():
    assert store.backoff(1) == 5 and store.backoff(2) == 10 and store.backoff(10) == 300
    assert store.backoff(2000) == 300
    assert store.backoff(1, 600) == 600


def test_gh_adapter_reads_status_and_retry_after():
    class P:
        def __init__(self, out, rc=0):
            self.stdout, self.returncode = out, rc

    forge = sources.GhForge("a/b", run=lambda *a, **k: P("HTTP/2.0 200 OK\nX: y\n\n[1]"))
    assert forge.rest("x").body == [1]
    forge = sources.GhForge("a/b", run=lambda *a, **k: P("HTTP/2.0 429 Too Many\nRetry-After: 42\n\n{}", 1))
    with pytest.raises(sources.SourceError) as e:
        forge.rest("x")
    assert e.value.retry_after == 42
    forge = sources.GhForge("a/b", run=lambda *a, **k: P("garbage", 1))
    with pytest.raises(sources.SourceError):
        forge.rest("x")


# --- activation gates and delivery -----------------------------------------


def test_enable_gates(fleet):
    code, out = fleet.cli(None, "enable", "--seat", "o", "--execution", fleet.run("o"), "--operator", "--pilot")
    assert code == 1 and "no live shadow collector" in out
    fleet.boot()
    code, out = fleet.cli("o", "enable", "--seat", "o", "--execution", fleet.run("o"), "--operator", "--pilot")
    assert code == 1 and "without seat exports" in out
    code, out = fleet.cli(None, "enable", "--seat", "o", "--execution", fleet.run("o"), "--pilot")
    assert code == 1 and "primary operator" in out
    code, out = fleet.cli(None, "enable", "--seat", "o", "--execution", "e-old", "--operator", "--pilot")
    assert code == 1 and "stale" in out
    fleet.enable("o")
    code, out = fleet.cli(None, "enable", "--seat", "i", "--execution", fleet.run("i"), "--operator", "--pilot")
    assert code == 1 and "one receiver at a time" in out
    fleet.enable("i", "--parity")
    with fleet.edit() as d:
        d["seats"]["solo"] = dict(id="solo", parent=None, skill="pr-coordinator", lane=None, mode="fleet", scope={},
                                  status="active", fleet=d["fleet"], executions=[])
        run = aos_binding.start(d, d["seats"]["solo"], aos_binding.runtime(os.environ), {})
    code, out = fleet.cli(None, "enable", "--seat", "solo", "--execution", run["id"], "--operator", "--parity")
    assert code == 1 and "standalone root" in out


def test_shadow_never_delivers_and_unenabled_wait_falls_back(fleet):
    col = fleet.boot()
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    col.local_pass()
    code, out = fleet.wait("o")
    assert code == 1 and out.strip() == "WAIT|fallback|reason=not-enabled"
    assert fleet.reasons("o")[0]["state"] == "pending"


def test_wait_redelivers_same_token_and_ack_keeps_newer_revision(fleet):
    col = fleet.boot()
    fleet.enable("o")
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    col.local_pass()
    code, out = fleet.wait("o")
    assert code == 0 and out.startswith("WATCH-WAKE|token=") and "REASON|classification|" in out
    (tok,) = tokens(out)
    # Lost exit, rearm without ack: same token.
    assert tokens(fleet.wait("o")[1]) == [tok]
    with fleet.edit() as d:
        d["classifications"]["7"]["revision"] = "r2"
    col.local_pass()
    assert fleet.cli("o", "ack", tok) == (0, f"ACK|acked|token={tok}\n")
    assert fleet.cli("o", "ack", tok)[1].startswith("ACK|duplicate")
    (r,) = fleet.reasons("o")
    assert r["state"] == "pending"
    code, out = fleet.wait("o")
    assert tokens(out) != [tok]
    # Only the intended execution can acknowledge.
    assert fleet.cli("i", "ack", tokens(out)[0])[0] == 1


def test_batches_are_bounded_and_overflow_is_kept(fleet):
    col = fleet.boot()
    fleet.enable("o")
    with store.locked() as data, store.database(data) as db:
        for n in range(40):
            store.observe(db, fleet.clock.now(), "o", "inbox", f"msg:{n}", str(n), "inbox")
    code, out = fleet.wait("o")
    lines = out.splitlines()
    # The own page keeps room for child forwards. The whole output stays within 32 lines and 4 KiB.
    assert f"|reasons={engine.OWN_REASONS}|more=1" in lines[0] and len(lines) == engine.OWN_REASONS + 1
    assert len(out.encode()) <= store.PAGE_BYTES
    fleet.cli("o", "ack", tokens(out)[0])
    code, out = fleet.wait("o")
    assert f"|reasons={40 - engine.OWN_REASONS}|more=0" in out
    assert not col.out.getvalue()


def test_disable_fences_old_tokens_and_keeps_pending_work(fleet):
    col = fleet.boot()
    fleet.enable("o")
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    col.local_pass()
    (tok,) = tokens(fleet.wait("o")[1])
    code, out = fleet.cli(None, "disable", "--seat", "o", "--execution", fleet.run("o"), "--operator")
    assert code == 0 and "fenced=1|pending=1" in out
    code, out = fleet.cli("o", "ack", tok)
    assert code == 1 and "fenced token" in out
    assert fleet.wait("o")[0] == 1
    # Re-enable after rollback: the old token stays fenced, the reason is redelivered under a new one.
    fleet.enable("o")
    assert fleet.cli("o", "ack", tok)[0] == 1
    assert tokens(fleet.wait("o")[1]) not in ([tok], [])


def test_heartbeat_loss_makes_waiters_exit_once_to_fallback(fleet):
    fleet.boot()
    fleet.enable("o")
    fleet.clock.sleep(61)
    code, out = fleet.wait("o", max_m=5)
    assert code == 2 and out.strip() == "WAIT|degraded|reason=heartbeat"


def test_idle_wait_wakes_on_new_work_and_expires_quietly(fleet):
    col = fleet.boot()
    fleet.enable("o")
    code, out = fleet.wait("o", max_m=0.1)
    assert code == 0 and out.startswith("WAIT|idle")
    # A busy waiter holds the execution's claim. A second wait refuses.
    lock = store.try_lock(store.waiter_lock(fleet.run("o")))
    try:
        assert fleet.wait("o") == (1, "WAIT|busy\n")
    finally:
        os.close(lock)
    assert not col.out.getvalue()


def test_child_relay_forward_and_propagation(fleet):
    col = fleet.boot()
    fleet.enable("o")
    fleet.enable("i", "--parity")
    fleet.enable("c", "--parity")
    with store.locked() as data, store.database(data) as db:
        store.observe(db, fleet.clock.now(), "i", "inbox", "msg:1", "1", "inbox")
    # The child without background support registers its parent as transport.
    assert fleet.wait("i", "--via-parent")[1].startswith("WAIT|registered|transport=parent")
    code, out = fleet.wait("o")
    assert code == 0 and "FORWARD|seat=i|token=" in out and "|level=1" in out
    (tok,) = [t for t in tokens(out) if t != "none"]
    # One reminder per level and revision, with backoff.
    assert "FORWARD" not in fleet.wait("o")[1]
    # The supervisor's wait is gone. After the grace the next supervisor gets the same token.
    fleet.clock.sleep(store.GRACE_S + 1)
    fleet.beat(col)
    code, out = fleet.wait("c")
    assert f"FORWARD|seat=i|token={tok}|level=2" in out
    # Only the child consumes it.
    assert fleet.cli("o", "ack", tok)[0] == 1
    assert fleet.cli("i", "ack", tok)[0] == 0
    fleet.clock.sleep(store.FORWARD_MAX_S)
    fleet.beat(col)
    assert "FORWARD" not in fleet.wait("c")[1]


def test_unacknowledged_child_batch_reaches_supervisor_after_grace(fleet):
    col = fleet.boot()
    fleet.enable("o")
    fleet.enable("i", "--parity")
    with store.locked() as data, store.database(data) as db:
        store.observe(db, fleet.clock.now(), "i", "inbox", "msg:1", "1", "inbox")
    code, out = fleet.wait("i")
    (tok,) = tokens(out)
    assert "FORWARD" not in fleet.wait("o")[1]
    fleet.clock.sleep(store.GRACE_S)
    fleet.beat(col)
    assert f"FORWARD|seat=i|token={tok}|level=1" in fleet.wait("o")[1]


# --- pause, stalls and quiet ------------------------------------------------


def test_pause_suppresses_normal_dispatch_but_not_controls(fleet):
    import aos_inbox

    col = fleet.boot()
    fleet.enable("o")
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    fleet.act("d")
    aos_inbox.operate(lambda b: b.publish(("fleet", "*"), "pause", "stop", control=True), create=True)
    col.local_pass()
    code, out = fleet.wait("o")
    assert "REASON|control|" in out and "classification" not in out
    fleet.cli("o", "ack", tokens(out)[0])
    assert fleet.wait("o")[1].startswith("WAIT|idle")
    assert [r["source"] for r in fleet.reasons("o")] == ["classification"]


def test_stall_escalates_one_level_per_interval_and_progress_resets(fleet):
    col = fleet.boot()
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    col.local_pass()
    fleet.clock.sleep(engine.STALL_S - 10)
    col.local_pass()
    assert not fleet.reasons("c")
    fleet.clock.sleep(10)
    col.local_pass()
    assert [(r["source"], r["subject"]) for r in fleet.reasons("c")] == [("stall", "seat:o")]
    assert not [r for r in fleet.reasons("d") if r["source"] == "stall"]
    fleet.clock.sleep(engine.STALL_S)
    col.local_pass()
    assert [r["subject"] for r in fleet.reasons("d") if r["source"] == "stall"] == ["seat:o"]
    # Activity in another lane never resets this timer.
    with fleet.edit() as d:
        d["effects"] = {"k": dict(seat="c2", state="done")}
    col.local_pass()
    assert [r for r in fleet.reasons("d") if r["source"] == "stall"]
    # Progress: a verified verdict for the owner. The stall alerts retire.
    with fleet.edit() as d:
        d["reviews"] = {"7": dict(id="rv", owner="o", pr=7, head="h", readers=["ru"], cold=[],
                                  results={"ru": dict(verdict="LGTM", execution="x")})}
    col.local_pass()
    assert not [r for r in fleet.reasons() if r["source"] == "stall"]


def test_stall_excludes_recorded_waits_paused_and_blocked_work(fleet):
    import aos_inbox

    col = fleet.boot()
    fleet.enable("o")
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    col.local_pass()
    lock = store.try_lock(store.waiter_lock(fleet.run("o")))
    fleet.clock.sleep(engine.STALL_S * 2)
    col.local_pass()
    os.close(lock)
    assert not [r for r in fleet.reasons() if r["source"] == "stall"]
    fleet.act("d")
    aos_inbox.operate(lambda b: b.publish(("fleet", "*"), "pause", "stop", control=True), create=True)
    fleet.clock.sleep(engine.STALL_S * 2)
    col.local_pass()
    assert not [r for r in fleet.reasons() if r["source"] == "stall"]
    # Resume restarts the timers: no stall counted across the pause.
    aos_inbox.operate(lambda b: b.remove(1, "resumed", ("fleet", "*"), "pause", True))
    col.local_pass()
    fleet.clock.sleep(60)
    col.local_pass()
    assert not [r for r in fleet.reasons() if r["source"] == "stall"]


def test_quiet_fleet_alerts_director_once_with_doubling(fleet):
    col = fleet.boot()
    assert fleet.cli("c", "quiet", "on", "--minutes", "10")[0] == 1
    assert fleet.cli("d", "quiet", "on", "--minutes", "4")[0] == 1
    code, out = fleet.cli("d", "quiet", "on", "--minutes", "10")
    assert code == 0 and out.strip() == "QUIET|on|minutes=10"
    # The owner has runnable work but a recorded wait, so it never stalls and the fleet is only quiet.
    lock = store.try_lock(store.waiter_lock(fleet.run("o")))
    col.local_pass()
    fleet.clock.sleep(600)
    col.local_pass()
    col.local_pass()
    assert [r["source"] for r in fleet.reasons("d")] == ["quiet"]
    fleet.clock.sleep(600)
    col.local_pass()
    assert len([r for r in fleet.reasons("d", states=("pending", "superseded")) if r["source"] == "quiet"]) == 1
    fleet.clock.sleep(600)
    col.local_pass()
    assert len([r for r in fleet.reasons("d", states=store.OPEN + ("superseded",)) if r["source"] == "quiet"]) == 2
    os.close(lock)
    assert fleet.cli(None, "quiet", "off", "--operator") == (0, "QUIET|off|minutes=-\n")


def test_quiet_alert_coalesces_with_a_director_stall(fleet):
    col = fleet.boot()
    fleet.cli("d", "quiet", "on", "--minutes", "5")
    col.local_pass()
    with store.locked() as data, store.database(data) as db:
        store.observe(db, fleet.clock.now(), "d", "stall", "seat:x", "1", "stall", "safety")
    fleet.clock.sleep(301)
    col.local_pass()
    assert not [r for r in fleet.reasons("d") if r["source"] == "quiet"]


# --- the switch ------------------------------------------------------------


def switch_lines(*times):
    buf = io.StringIO()
    old, sys.stdout = sys.stdout, buf
    try:
        codes = [aos_watch.switch(None, now=t) for t in times]
    finally:
        sys.stdout = old
    assert codes == [0] * len(times)
    return buf.getvalue().splitlines()


def test_switch_respects_pause_and_alerts_once_per_outage(fleet):
    import aos_inbox

    fleet.boot()
    t = fleet.clock.now()
    fleet.act(None)
    assert switch_lines(t) == ["SWITCH|ok"]
    first, second = switch_lines(t + 61, t + 70)
    assert first == "SWITCH|alert|heartbeat"
    assert second == f"SWITCH|outage|heartbeat|since={int(t + 61)}"
    fleet.act("d")
    aos_inbox.operate(lambda b: b.publish(("fleet", "*"), "pause", "stop", control=True), create=True)
    fleet.act(None)
    assert switch_lines(t + 80) == ["SWITCH|paused"]


def test_switch_reports_a_failed_check_as_an_error(fleet):
    fleet.boot()
    store.db_path().unlink()
    code, out = fleet.cli(None, "switch")
    assert code == 2 and out.startswith("INSTRUMENT|")


def test_switch_reports_overdue_root_work_with_fresh_heartbeat(fleet):
    col = fleet.boot()
    fleet.enable("d")
    with fleet.edit() as d:
        d["landing"] = dict(queue=[], revision=1, lease=dict(phase="offered", root="d", generation="g1", pr=7))
    col.local_pass()
    fleet.clock.sleep(store.GRACE_S + 1)
    fleet.beat(col)
    first, second = switch_lines(fleet.clock.now(), fleet.clock.now())
    assert first == "SWITCH|alert|overdue-root" and second.startswith("SWITCH|outage|overdue-root")


# --- handoff seam ----------------------------------------------------------


def test_handoff_seam_freezes_delivery_and_fences_tokens(fleet):
    col = fleet.boot()
    fleet.enable("o")
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    col.local_pass()
    (tok,) = tokens(fleet.wait("o")[1])
    with fleet.edit() as d:
        d["handoffs"] = {"c": dict(phase="frozen")}
    assert fleet.cli("o", "ack", tok)[0] == 0
    with store.locked() as data, store.database(data) as db:
        store.observe(db, fleet.clock.now(), "o", "review", "pr:7", "x", "signoff")
        assert engine.handoff_open(data, "o")
        assert engine.inventory(db, "o")["pending"] == 1
    assert fleet.wait("o")[1].startswith("WAIT|idle")
    with fleet.edit() as d, store.database(d) as db:
        result = engine.fence_for_handoff(d, db, fleet.clock.now(), "o", fleet.run("o"))
    assert result == dict(fenced=0, pending=1, subscribed=True)
    assert fleet.wait("o")[0] == 1


# --- restarts --------------------------------------------------------------


def test_batch_survives_collector_restart_and_successor_starts_on_fallback(fleet):
    col = fleet.boot()
    fleet.enable("o")
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    col.local_pass()
    (tok,) = tokens(fleet.wait("o")[1])
    # The collector restarts. Pending work and the delivered token survive.
    newer = fleet.boot()
    assert newer.generation == 2
    newer.local_pass()
    assert tokens(fleet.wait("o")[1]) == [tok]
    # The receiver restarts on a new execution: old tokens fence, the reason waits for the successor.
    with fleet.edit() as d:
        seat = d["seats"]["o"]
        seat["executions"][-1]["ended"] = "now"
        aos_binding.start(d, seat, aos_binding.runtime(os.environ), {})
    newer.local_pass()
    (r,) = fleet.reasons("o")
    assert r["state"] == "pending"
    with store.locked() as data, store.database(data, write=False) as db:
        assert db.execute("SELECT state FROM batch WHERE token=?", (tok,)).fetchone()[0] == "fenced"


def test_prune_keeps_open_work_and_receipts(fleet):
    col = fleet.boot()
    fleet.enable("o")
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    col.local_pass()
    (tok,) = tokens(fleet.wait("o")[1])
    fleet.cli("o", "ack", tok)
    with fleet.edit() as d:
        d["classifications"]["7"]["revision"] = "r2"
    col.local_pass()
    fleet.clock.sleep(engine.KEEP_S + 3600)
    fleet.beat(col)
    col.local_pass()
    with store.locked() as data, store.database(data, write=False) as db:
        assert db.execute("SELECT COUNT(*) FROM batch").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM receipt").fetchone()[0] == 2
    assert [r["state"] for r in fleet.reasons("o", states=("pending", "acked", "superseded"))] == ["pending"]


def test_prune_keeps_the_current_acknowledged_revision(fleet):
    col = fleet.boot()
    fleet.enable("o")
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    col.local_pass()
    (tok,) = tokens(fleet.wait("o")[1])
    fleet.cli("o", "ack", tok)
    fleet.clock.sleep(engine.KEEP_S + 3600)
    fleet.beat(col)
    col.local_pass()
    col.local_pass()
    assert [r["state"] for r in fleet.reasons("o", states=("pending", "acked"))] == ["acked"]


# --- the real command line --------------------------------------------------


def fake_gh_env(tmp_path_factory):
    """A PATH whose `gh` answers every read with an empty page. No real forge call can run."""
    bin_dir = tmp_path_factory.mktemp("bin")
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        'case "$*" in *graphql*) body=\'{"data":{"repository":{}}}\' ;; *) body=\'[]\' ;; esac\n'
        'printf "HTTP/2.0 200 OK\\nContent-Type: application/json\\n\\n%s" "$body"\n'
    )
    gh.chmod(0o755)
    return {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}


def test_cli_process_runs_reports_and_stops(fleet, tmp_path_factory):
    import subprocess

    env = fake_gh_env(tmp_path_factory)
    fleet.act("d")
    env.update({k: os.environ[k] for k in ("AOS_AGENT", "AOS_SKILL", "AOS_EXECUTION", "T3CODE_THREAD_ID")})
    script = str(S / "aos_watch.py")
    proc = subprocess.Popen(
        [sys.executable, script, "start", "--shadow"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        deadline = time.time() + 20
        while time.time() < deadline and not store.read_heartbeat():
            time.sleep(0.1)
        seatless = {k: v for k, v in env.items() if k not in ("AOS_AGENT", "AOS_SKILL", "AOS_EXECUTION")}
        status = subprocess.run([sys.executable, script, "status"], env=seatless, capture_output=True, text=True)
        assert status.returncode == 0 and "|state=live" in status.stdout, status
        busy = subprocess.run([sys.executable, script, "start", "--shadow"], env=env, capture_output=True, text=True)
        assert busy.returncode == 1 and busy.stdout.startswith("WATCH-BUSY|generation=1|")
        stop = subprocess.run([sys.executable, script, "stop"], env=env, capture_output=True, text=True, timeout=30)
        assert stop.returncode == 0 and "released=yes" in stop.stdout, stop
        out, err = proc.communicate(timeout=20)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, err
    assert out.splitlines()[0] == "WATCH-ARMED|generation=1|mode=shadow"
    assert "WATCH-STOPPED|fenced|generation=1" in out


def test_cli_process_signal_releases_lock_and_successor_fences(fleet, tmp_path_factory):
    import signal
    import subprocess

    fleet.act("d")
    script = str(S / "aos_watch.py")
    env = fake_gh_env(tmp_path_factory)
    proc = subprocess.Popen(
        [sys.executable, script, "start", "--shadow"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    deadline = time.time() + 20
    while time.time() < deadline and not store.read_heartbeat():
        time.sleep(0.1)
    proc.send_signal(signal.SIGTERM)
    out, err = proc.communicate(timeout=20)
    assert proc.returncode == 6, err
    assert "WATCH-STOPPED|signal=15" in out
    assert not store.held(store.collector_lock())
    # The heartbeat alone never proves termination. The successor fences the old generation.
    col = fleet.boot()
    assert col.generation == 2
    with store.locked() as data, store.database(data, write=False) as db:
        assert db.execute("SELECT reason FROM generation WHERE id=1").fetchone()[0] == "replaced"


def test_collector_never_writes_fleet_state(fleet):
    col = fleet.boot()
    fleet.watermark("c", "web", 0)
    fleet.forge.board(100)
    fleet.forge.directive(100, 11, "web")
    fleet.forge.pr(7, "h1")
    with fleet.edit() as d:
        d["landing"] = dict(queue=[], revision=1, lease=dict(phase="offered", root="d", generation="g1", pr=7))
    before = aos_state.path().read_bytes()
    for _ in range(3):
        col.forge_pass()
        col.local_pass()
        fleet.clock.sleep(engine.STALL_S)
    assert aos_state.path().read_bytes() == before
    assert fleet.reasons("c") and fleet.reasons("d")


def test_queue_root_supervises_and_stalls_escalate_across_roots(fleet, monkeypatch):
    with fleet.edit() as d:
        for sid, parent, role in (("q", None, "pr-coordinator"), ("o2", "q", "pr-owner")):
            d["seats"][sid] = dict(id=sid, parent=parent, skill=role, lane=None, mode="fleet" if parent is None else "role",
                                   scope={}, prs=[], issues=[], status="active", fleet=d["fleet"], executions=[])
            run = aos_binding.start(d, d["seats"][sid], aos_binding.runtime(os.environ), {})
            if sid == "q":
                qrun = run["id"]
        d["roots"]["q"] = dict(kind="queue", issues=[], prs=[12])
        d["assignments"]["o2"] = dict(root="q", terminal="build", prs=[12], issues=[])
        assert engine.chain(d, "o2") == ["q", "d"]
        assert engine.chain(d, "o") == ["c", "d"]
        assert engine.chain(d, "i") == ["o", "c", "d"]
        assert engine.chain(d, "d") == ["operator"]
    for k, v in (("AOS_AGENT", "q"), ("AOS_SKILL", "pr-coordinator"), ("AOS_EXECUTION", qrun)):
        monkeypatch.setenv(k, v)
    args = aos_watch.parse(["start", "--shadow", "--max-steps", "1"])
    assert aos_watch.start(args, fleet.clock, fleet.forge, io.StringIO()) == 0
    assert aos_state.read()["watch"]["supervisor"]["seat"] == "q"


def test_no_checkout_is_not_a_primary_checkout(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert not aos_watch.primary_checkout()
    (tmp_path / ".git").mkdir()
    assert aos_watch.primary_checkout()


# --- revisions, rechecks, one-seat pilots and page limits -----------------------


def rev(label):
    """The published revision of a classification label."""
    return store.digest(label, "L1", "o", None, None)


def classify(fleet, col, revision):
    """Set or drop the classification revision the owner waits on, then publish."""
    with fleet.edit() as d:
        if revision is None:
            d.setdefault("classifications", {}).pop("7", None)
        else:
            d["classifications"] = {"7": dict(revision=revision, level="L1", owner="o")}
    col.local_pass()


def revisions(out):
    return [line.rsplit("|", 1)[1] for line in out.splitlines() if line.startswith("REASON|")]


def all_rows(fleet, seat):
    return fleet.reasons(seat, states=store.OPEN + store.CLOSED)


def control(fleet, op):
    import aos_inbox

    fleet.act("d")
    if op == "pause":
        aos_inbox.operate(lambda b: b.publish(("fleet", "*"), "pause", "stop", control=True), create=True)
    else:
        aos_inbox.operate(lambda b: b.remove(1, "resumed", ("fleet", "*"), "pause", True))


def add_child(fleet, sid, parent="o"):
    with fleet.edit() as d:
        seat = dict(id=sid, parent=parent, skill="pr-implementer", lane="web", mode="role", scope={}, prs=[],
                    issues=[], status="active", fleet=d["fleet"], executions=[])
        d["seats"][sid] = seat
        rt = dict(aos_binding.runtime(os.environ), thread=f"thread-{sid}")
        return aos_binding.start(d, seat, rt, {})["id"]


def test_a_b_a_gets_a_new_row_and_the_old_token_never_consumes_it(fleet):
    col = fleet.boot()
    fleet.enable("o")
    classify(fleet, col, "A")
    (t1,) = tokens(fleet.wait("o")[1])
    classify(fleet, col, "B")
    classify(fleet, col, "A")
    rows = all_rows(fleet, "o")
    a, b = rev("A"), rev("B")
    assert [(r["revision"], r["state"]) for r in rows] == [(a, "superseded"), (b, "superseded"), (a, "pending")]
    code, out = fleet.wait("o")
    (t2,) = tokens(out)
    assert t2 != t1 and revisions(out) == [a]
    code, out = fleet.cli("o", "ack", t1)
    assert code == 1 and "replaced token" in out
    assert fleet.cli("o", "ack", t2)[0] == 0
    # No endless redelivery: the return is acknowledged and nothing else waits.
    assert fleet.wait("o")[1].startswith("WAIT|idle")
    assert [r["state"] for r in all_rows(fleet, "o")][-1] == "acked"


def test_a_stale_ack_before_rearm_leaves_the_return_pending(fleet):
    col = fleet.boot()
    fleet.enable("o")
    classify(fleet, col, "A")
    (t1,) = tokens(fleet.wait("o")[1])
    classify(fleet, col, "B")
    classify(fleet, col, "A")
    assert fleet.cli("o", "ack", t1)[0] == 0
    assert [r["state"] for r in all_rows(fleet, "o")] == ["superseded", "superseded", "pending"]
    code, out = fleet.wait("o")
    assert tokens(out) != [t1] and revisions(out) == [rev("A")]


def test_disappearance_then_return_and_prune_keep_the_latest_identity(fleet):
    col = fleet.boot()
    fleet.enable("o")
    classify(fleet, col, "A")
    (t1,) = tokens(fleet.wait("o")[1])
    # Delivered work the source drops is not replayed. The old token cannot be acknowledged.
    classify(fleet, col, None)
    assert fleet.wait("o")[1].startswith("WAIT|idle")
    assert "replaced token" in fleet.cli("o", "ack", t1)[1]
    # It returns: a new occurrence under a new token.
    classify(fleet, col, "A")
    (t2,) = tokens(fleet.wait("o")[1])
    assert t2 != t1 and fleet.cli("o", "ack", t2)[0] == 0
    # Acknowledged work the source still holds never repeats, even after prune.
    classify(fleet, col, "A")
    fleet.clock.sleep(engine.KEEP_S + 3600)
    fleet.beat(col)
    col.local_pass()
    col.local_pass()
    assert [(r["revision"], r["state"]) for r in all_rows(fleet, "o")] == [(rev("A"), "acked")]
    assert fleet.wait("o")[1].startswith("WAIT|idle")
    # Acknowledged work the source drops clears. Its return is new work, delivered once.
    classify(fleet, col, None)
    assert [r["state"] for r in all_rows(fleet, "o")] == ["cleared"]
    classify(fleet, col, "A")
    (t3,) = tokens(fleet.wait("o")[1])
    assert fleet.cli("o", "ack", t3)[0] == 0
    classify(fleet, col, "A")
    assert fleet.wait("o")[1].startswith("WAIT|idle")


def test_rearm_rechecks_pause_and_never_replays_suppressed_work(fleet):
    col = fleet.boot()
    fleet.enable("o")
    classify(fleet, col, "A")
    (t1,) = tokens(fleet.wait("o")[1])
    control(fleet, "pause")
    col.local_pass()
    code, out = fleet.wait("o")
    (t2,) = tokens(out)
    assert t2 != t1 and "REASON|control|" in out and "classification" not in out
    assert "replaced token" in fleet.cli("o", "ack", t1)[1]
    assert fleet.cli("o", "ack", t2)[0] == 0
    assert fleet.wait("o")[1].startswith("WAIT|idle")
    control(fleet, "resume")
    col.local_pass()
    code, out = fleet.wait("o")
    assert rev("A") in revisions(out) and tokens(out) not in ([t1], [t2])


def test_rearm_keeps_the_token_until_urgent_work_or_supersession(fleet):
    col = fleet.boot()
    fleet.enable("o")
    classify(fleet, col, "A")
    (t1,) = tokens(fleet.wait("o")[1])
    # Newer normal work waits behind the same token.
    with store.locked() as data, store.database(data) as db:
        store.observe(db, fleet.clock.now(), "o", "inbox", "msg:1", "1", "inbox")
    assert tokens(fleet.wait("o")[1]) == [t1]
    # An urgent reason never starves behind an open batch. Newer work joins the new token.
    with store.locked() as data, store.database(data) as db:
        store.observe(db, fleet.clock.now(), "o", "stall", "seat:i", "1", "stall", "safety")
    code, out = fleet.wait("o")
    (t2,) = tokens(out)
    assert t2 != t1 and [x.split("|")[1] for x in out.splitlines()[1:]] == ["stall", "classification", "inbox"]
    assert tokens(fleet.wait("o")[1]) == [t2]
    # A superseded member is never replayed. Its successor is delivered instead.
    classify(fleet, col, "B")
    code, out = fleet.wait("o")
    assert tokens(out) != [t2] and rev("B") in revisions(out) and rev("A") not in revisions(out)


def test_aborted_handoff_no_longer_holds_delivery(fleet):
    col = fleet.boot()
    fleet.enable("o")
    classify(fleet, col, "A")
    (t1,) = tokens(fleet.wait("o")[1])
    with fleet.edit() as d:
        d["handoffs"] = {"c": dict(seat="c", phase="frozen")}
    assert fleet.wait("o")[1].startswith("WAIT|idle")
    with fleet.edit() as d:
        d["handoffs"]["c"]["phase"] = "aborted"
    code, out = fleet.wait("o")
    assert revisions(out) == [rev("A")] and tokens(out) != [t1]


def test_one_seat_pilot_relays_through_a_forward_only_parent(fleet):
    col = fleet.boot()
    out = fleet.enable("i")
    assert "PARENT|o|arm=aos watch wait --forward" in out
    assert fleet.wait("o")[1].strip() == "WAIT|fallback|reason=not-enabled"
    with store.locked() as data, store.database(data) as db:
        store.observe(db, fleet.clock.now(), "i", "inbox", "msg:1", "1", "inbox")
    code, out = fleet.wait("i", "--via-parent")
    assert code == 0 and out.strip() == "WAIT|registered|transport=parent|seat=i|parent=o|parent_waiting=no"
    # The parent arms a forward-only wait. It needs no subscription and forwards at once.
    code, out = fleet.wait("o", "--forward")
    lines = out.splitlines()
    assert code == 0 and lines[0] == "WATCH-FORWARD|seat=o|forwards=1|more=0"
    (tok,) = tokens(out)
    assert lines[1] == f"FORWARD|seat=i|token={tok}|level=1"
    # The child reads its batch with fetch, which keeps the parent transport, then acknowledges.
    code, out = fleet.cli("i", "fetch", tok)
    assert code == 0 and out.startswith(f"WATCH-WAKE|token={tok}|seat=i|reasons=1") and "REASON|inbox|" in out
    code, out = fleet.cli("i", "ack", "none")
    assert code == 1 and "not a delivery token" in out
    assert fleet.cli("i", "ack", tok)[0] == 0
    assert fleet.wait("o", "--forward")[1].startswith("WAIT|idle")
    with store.locked() as data, store.database(data, write=False) as db:
        assert db.execute("SELECT transport FROM waiter WHERE seat='i'").fetchone()[0] == "parent"
    assert not col.out.getvalue()


def test_direct_wait_and_parent_relay_are_mutually_exclusive(fleet):
    fleet.boot()
    fleet.enable("i")
    with pytest.raises(SystemExit):
        aos_watch.parse(["wait", "--via-parent", "--forward"])
    lock = store.try_lock(store.waiter_lock(fleet.run("i")))
    try:
        assert fleet.wait("i", "--via-parent") == (1, "WAIT|busy|transport=self\n")
    finally:
        os.close(lock)
    assert fleet.wait("i", "--via-parent")[0] == 0
    # A direct wait ends the parent registration.
    assert fleet.wait("i")[1].startswith("WAIT|idle")
    with store.locked() as data, store.database(data, write=False) as db:
        assert db.execute("SELECT transport FROM waiter WHERE seat='i'").fetchone()[0] == "self"
    # A forward-only wait is for an unsubscribed parent with a subscribed child.
    assert fleet.wait("i", "--forward")[1].strip() == "WAIT|fallback|reason=subscribed: use aos watch wait"
    assert fleet.wait("c2", "--forward")[1].strip() == "WAIT|fallback|reason=no-subscribed-child"


def test_unwaited_child_work_escalates_one_grace_per_level(fleet):
    col = fleet.boot()
    fleet.enable("i")
    t0 = fleet.clock.now()
    with store.locked() as data, store.database(data) as db:
        store.observe(db, t0, "i", "inbox", "msg:1", "1", "inbox")
    fleet.clock.sleep(store.GRACE_S - 1)
    fleet.beat(col)
    assert fleet.wait("o", "--forward")[1].startswith("WAIT|idle")
    fleet.clock.sleep(1)
    fleet.beat(col)
    code, out = fleet.wait("o", "--forward")
    (tok,) = tokens(out)
    assert "|level=1" in out
    fleet.clock.sleep(store.GRACE_S - 1)
    fleet.beat(col)
    assert fleet.wait("c", "--forward")[1].startswith("WAIT|idle")
    fleet.clock.sleep(1)
    fleet.beat(col)
    assert f"FORWARD|seat=i|token={tok}|level=2" in fleet.wait("c", "--forward")[1]


def test_repeated_enable_keeps_the_epoch_and_the_open_token(fleet):
    col = fleet.boot()
    fleet.enable("o")
    classify(fleet, col, "A")
    (t1,) = tokens(fleet.wait("o")[1])
    epoch = aos_state.read()["watch"]["subscriptions"]["o"]["epoch"]
    assert fleet.enable("o").strip() == f"ENABLED|o|{fleet.run('o')}|gate=pilot|unchanged"
    assert aos_state.read()["watch"]["subscriptions"]["o"]["epoch"] == epoch
    col.local_pass()
    assert tokens(fleet.wait("o")[1]) == [t1]
    assert fleet.cli("o", "ack", t1)[0] == 0


def test_disable_reenable_and_execution_change_lose_no_work(fleet):
    col = fleet.boot()
    fleet.enable("i")
    import aos_inbox

    fleet.act("o")
    aos_inbox.operate(lambda b: b.publish(("seat", "i"), "", "brief"), create=True)
    col.local_pass()
    fleet.wait("i", "--via-parent")
    (t1,) = tokens(fleet.wait("o", "--forward")[1])
    code, out = fleet.cli(None, "disable", "--seat", "i", "--execution", fleet.run("i"), "--operator")
    assert code == 0 and "fenced=1|pending=1" in out
    fleet.enable("i")
    assert fleet.cli("i", "ack", t1)[0] == 1
    code, out = fleet.wait("i")
    (t2,) = tokens(out)
    assert t2 != t1 and "REASON|inbox|" in out
    # The child restarts on a new execution. Its subscription is stale. The pilot can move to another seat.
    with fleet.edit() as d:
        seat = d["seats"]["i"]
        seat["executions"][-1]["ended"] = "now"
        aos_binding.start(d, seat, dict(aos_binding.runtime(os.environ), thread="thread-i2"), {})
    col.local_pass()
    fleet.enable("o")
    assert list(aos_state.read()["watch"]["subscriptions"]) == ["o"]
    (r,) = fleet.reasons("i")
    assert r["state"] == "pending"
    with store.locked() as data, store.database(data, write=False) as db:
        assert db.execute("SELECT state FROM batch WHERE token=?", (t2,)).fetchone()[0] == "fenced"
        assert not db.execute("SELECT 1 FROM waiter WHERE seat='i'").fetchone()


def test_enable_requires_unique_routes_and_a_live_supervisor(fleet):
    fleet.boot()
    with fleet.edit() as d:
        d["seats"]["i"]["executions"][-1]["thread"] = "thread-o"
    code, out = fleet.cli(None, "enable", "--seat", "i", "--execution", fleet.run("i"), "--operator", "--pilot")
    assert code == 1 and "no unique delivery route for i: ambiguous" in out
    with fleet.edit() as d:
        d["seats"]["i"]["executions"][-1]["thread"] = "thread-i"
        d["seats"]["o"]["executions"][-1]["ended"] = "now"
    code, out = fleet.cli(None, "enable", "--seat", "i", "--execution", fleet.run("i"), "--operator", "--pilot")
    assert code == 1 and "no active supervisor fallback" in out


def test_output_limits_hold_with_forwards_and_no_child_starves(fleet):
    col = fleet.boot()
    fleet.enable("o", "--parity")
    kids = [f"k{n}" for n in range(12)]
    for k in kids:
        run = add_child(fleet, k)
        code, out = fleet.cli(None, "enable", "--seat", k, "--execution", run, "--operator", "--parity")
        assert code == 0, out
    with store.locked() as data, store.database(data) as db:
        now = fleet.clock.now()
        for n in range(40):
            store.observe(db, now, "o", "inbox", f"msg:{n}", "r" * 500 + str(n), "inbox")
        for k in kids:
            store.observe(db, now, k, "inbox", "msg:1", "1", "inbox")
    fleet.clock.sleep(store.GRACE_S)
    fleet.beat(col)
    seen = set()
    for _ in range(2):
        code, out = fleet.wait("o")
        lines = out.splitlines()
        assert len(out.encode()) <= store.PAGE_BYTES
        assert len(lines) - 1 <= store.PAGE_REASONS
        assert all(len(x.split("|")[-1]) <= store.FIELD_MAX for x in lines if x.startswith("REASON|"))
        seen |= {x.split("|")[1].split("=")[1] for x in lines if x.startswith("FORWARD|")}
        assert any(x.startswith("FORWARD|") for x in lines)
        fleet.cli("o", "ack", tokens(out)[0])
    assert seen == set(kids)
    assert not col.out.getvalue()


def test_switch_reports_degraded_delivery(fleet):
    col = fleet.boot()
    fleet.enable("i")
    with store.locked() as data, store.database(data) as db:
        store.observe(db, fleet.clock.now(), "i", "inbox", "msg:1", "1", "inbox")
    fleet.clock.sleep(store.GRACE_S * 4 - 1)
    fleet.beat(col)
    assert switch_lines(fleet.clock.now()) == ["SWITCH|ok"]
    fleet.clock.sleep(1)
    fleet.beat(col)
    assert switch_lines(fleet.clock.now()) == ["SWITCH|alert|delivery"]
