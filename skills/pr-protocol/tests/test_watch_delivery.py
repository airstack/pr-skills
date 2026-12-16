"""aos watch delivery checks every reason against its source again: wait, redelivery, fetch, forwards and resume.
Offline: fake time and forge."""
# ruff: noqa: F811 — tests take the shared `fleet` fixture by name

from __future__ import annotations

import io

from test_watch import fleet, tokens  # noqa: F401 — the fixture registers here; sets sys.path

import aos_state  # noqa: E402
import aos_watch  # noqa: E402
import aos_watch_engine as engine  # noqa: E402
import aos_watch_store as store  # noqa: E402


def classify(fleet, pr="7", revision="r1"):
    with fleet.edit() as d:
        d["classifications"] = {pr: dict(revision=revision, level="L1", owner="o")}


def unassign(fleet, sid="o"):
    with fleet.edit() as d:
        d["assignments"][sid]["prs"] = []


def ask(fleet, **row):
    """A pending ruling for PR 7 from the owner to the ruler's current execution."""
    base = dict(owner="o", requester="o", recipient="ru", execution=fleet.run("ru"), scope="pr", number=7,
                status="pending", deadline=fleet.clock.now() + 600)
    with fleet.edit() as d:
        d["decisions"] = {"q": dict(base, **row)}


def open_reasons(fleet, seat, source):
    return [r for r in fleet.reasons(seat) if r["source"] == source]


# --- current assignment at delivery ----------------------------------------


def test_wait_withholds_a_reason_whose_assignment_changed_since_the_last_pass(fleet):
    col = fleet.boot()
    fleet.enable("o")
    classify(fleet)
    col.local_pass()
    unassign(fleet)
    code, out = fleet.wait("o")
    assert code == 0 and out.startswith("WAIT|idle") and "classification" not in out
    # Nothing is lost at delivery: the reason stays pending until the collector retires it.
    (r,) = open_reasons(fleet, "o", "classification")
    assert r["state"] == "pending"
    col.local_pass()
    assert not open_reasons(fleet, "o", "classification")


def test_a_current_reason_still_wakes_beside_a_stale_one(fleet):
    col = fleet.boot()
    fleet.enable("o")
    classify(fleet)
    ask(fleet, requester="o", status="answered", response="ref")
    col.local_pass()
    with fleet.edit() as d:
        d["assignments"]["o"]["prs"] = []  # The classification leaves. The answered decision stays the owner's.
    code, out = fleet.wait("o")
    assert code == 0 and "REASON|decision|answered|decision:q|" in out and "classification" not in out


def test_redelivery_replaces_a_batch_whose_member_went_stale(fleet):
    col = fleet.boot()
    fleet.enable("o")
    classify(fleet)
    ask(fleet, status="answered", response="ref")
    col.local_pass()
    code, out = fleet.wait("o")
    (tok,) = tokens(out)
    assert "classification" in out and "decision" in out
    unassign(fleet)
    code, out = fleet.wait("o")
    (new,) = tokens(out)
    assert new != tok and "classification" not in out and "REASON|decision|answered|" in out
    assert fleet.cli("o", "ack", tok)[1].startswith("REFUSED|replaced token")
    assert fleet.cli("o", "ack", new)[0] == 0
    # The withheld reason was never acknowledged. The collector retires it.
    assert [r["state"] for r in open_reasons(fleet, "o", "classification")] == ["pending"]
    col.local_pass()
    assert not open_reasons(fleet, "o", "classification")


def test_wait_withholds_a_pr_change_after_the_pr_left_the_owner(fleet):
    col = fleet.boot()
    fleet.enable("o")
    with store.locked() as data, store.database(data) as db:
        store.set_evidence(db, fleet.clock.now(), "pr", "7", dict(head="a" * 40, state="OPEN"))
    col.local_pass()
    assert open_reasons(fleet, "o", "pr")
    unassign(fleet)
    assert fleet.wait("o")[1].startswith("WAIT|idle")


def test_fetch_after_a_forward_reports_a_stale_batch_as_empty(fleet):
    col = fleet.boot()
    fleet.enable("o")
    classify(fleet)
    col.local_pass()
    fleet.wait("o", "--via-parent")
    fleet.clock.sleep(store.GRACE_S)
    fleet.beat(col)
    (tok,) = tokens(fleet.wait("c", "--forward")[1])
    unassign(fleet)
    code, out = fleet.cli("o", "fetch", tok)
    assert code == 0 and out.splitlines() == [f"WATCH-STALE|token={tok}", "WAIT|empty"]
    assert [r["state"] for r in open_reasons(fleet, "o", "classification")] == ["pending"]


def test_forward_only_wait_never_forwards_stale_child_work(fleet):
    col = fleet.boot()
    fleet.enable("o")
    classify(fleet)
    col.local_pass()
    fleet.wait("o", "--via-parent")
    fleet.clock.sleep(store.GRACE_S)
    fleet.beat(col)
    unassign(fleet)
    assert fleet.wait("c", "--forward")[1].startswith("WAIT|idle")
    with store.locked() as data, store.database(data, write=False) as db:
        assert db.execute("SELECT COUNT(*) FROM batch").fetchone()[0] == 0


def test_resume_after_a_collector_restart_checks_reasons_of_the_old_generation(fleet):
    col = fleet.boot()
    fleet.enable("o")
    classify(fleet)
    col.local_pass()
    unassign(fleet)
    # The collector stops and a new generation starts. No local pass has run yet.
    assert fleet.cli(None, "stop", "--operator")[0] == 0
    fleet.act("d")
    out = io.StringIO()
    assert aos_watch.start(aos_watch.parse(["start", "--shadow", "--max-steps", "0"]), fleet.clock, fleet.forge, out) == 0
    assert fleet.wait("o")[1].startswith("WAIT|idle")


def test_wait_withholds_a_control_cleared_since_the_last_pass(fleet, monkeypatch):
    fleet.boot()
    fleet.enable("o")
    with store.locked() as data, store.database(data) as db:
        store.observe(db, fleet.clock.now(), "o", "control", "seat:o:pause", "5", "control", "control")
    held = []

    def messages(data, inbox, seat):
        yield from held

    monkeypatch.setattr(engine.sources, "messages", messages)

    class Box:
        def __enter__(self):
            return object()

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(engine.mail, "database", lambda data: Box())
    monkeypatch.setattr(engine, "pause_state", lambda data: (False, set(), set()))
    assert fleet.wait("o")[1].startswith("WAIT|idle")
    held.append(("control", "o", "seat:o:pause", "5", "control", "control"))
    assert "REASON|control|control|seat:o:pause|5" in fleet.wait("o")[1]


# --- decisions ----------------------------------------------------------------


def test_a_request_to_a_retired_execution_returns_to_the_requester(fleet):
    col = fleet.boot()
    ask(fleet, execution="retired")
    col.local_pass()
    assert not open_reasons(fleet, "ru", "decision")
    (r,) = open_reasons(fleet, "o", "decision")
    assert r["code"] == "stale" and r["subject"] == "decision:q"
    # The requester can act at once: no pending reply blocks it.
    snap = engine.sources.local(aos_state.read(), None, fleet.clock.now())
    assert "o" not in snap.blocked


def test_a_request_goes_stale_when_the_receiver_starts_a_new_execution(fleet):
    col = fleet.boot()
    ask(fleet)
    col.local_pass()
    assert [r["code"] for r in open_reasons(fleet, "ru", "decision")] == ["pending"]
    with fleet.edit() as d:
        run = d["seats"]["ru"]["executions"][-1]
        run["ended"] = run["started"] if "started" in run else 1
        d["seats"]["ru"]["executions"].append(dict(run, id="x-new", ended=None))
    col.local_pass()
    assert not open_reasons(fleet, "ru", "decision")
    assert [r["code"] for r in open_reasons(fleet, "o", "decision")] == ["stale"]


def test_a_request_goes_stale_when_its_subject_leaves_the_assignment(fleet):
    col = fleet.boot()
    ask(fleet)
    col.local_pass()
    unassign(fleet)
    col.local_pass()
    assert [r["code"] for r in open_reasons(fleet, "o", "decision")] == ["stale"]


def test_an_expired_request_never_reaches_the_receiver_after_its_deadline(fleet):
    col = fleet.boot()
    fleet.enable("o")
    ask(fleet, requester="o", recipient="ru", deadline=fleet.clock.now() + 10)
    col.local_pass()
    assert [r["code"] for r in open_reasons(fleet, "ru", "decision")] == ["pending"]
    # The request expires before the next pass. The stored pending reason is no longer current.
    fleet.clock.sleep(10)
    (r,) = open_reasons(fleet, "ru", "decision")
    with store.locked() as data, store.database(data, write=False) as db:
        assert engine.stale_reasons(data, db, fleet.clock.now(), ["ru"]) == {r["id"]}


def test_broken_message_recheck_refuses_delivery_and_preserves_pending(fleet, monkeypatch):
    fleet.boot()
    fleet.enable("o")
    with store.locked() as data, store.database(data) as db:
        store.observe(db, fleet.clock.now(), "o", "inbox", "msg:1", "1", "inbox")

    def broken(data):
        raise ValueError("inbox unavailable")

    monkeypatch.setattr(engine.mail, "database", broken)
    monkeypatch.setattr(engine, "pause_state", lambda data: (False, set(), set()))
    monkeypatch.setattr(engine, "Clock", lambda: fleet.clock)
    code, output = fleet.cli("o", "wait", "--max-m", "0")
    assert code == 2 and "inbox unavailable" in output and "WATCH-WAKE" not in output
    with store.locked() as data, store.database(data) as db:
        assert db.execute("SELECT state FROM reason WHERE seat='o'").fetchone()[0] == "pending"


def test_switch_ignores_withdrawn_offer_and_reassigned_pr_before_next_pass(fleet):
    col = fleet.boot()
    fleet.enable("o")
    classify(fleet)
    with fleet.edit() as d:
        d["landing"] = dict(queue=[], revision=1, lease=dict(phase="offered", root="d", generation="g1", pr=7))
    col.local_pass()
    fleet.clock.sleep(store.GRACE_S * 5)
    with store.locked() as data, store.database(data) as db:
        assert aos_watch.degraded_delivery(data, db, fleet.clock.now()) == 1
        data["assignments"]["o"]["prs"] = []
        assert aos_watch.degraded_delivery(data, db, fleet.clock.now()) == 0
        data["watch"]["subscriptions"]["d"] = {"execution": engine.binding.active(data["seats"]["d"])["id"]}
        assert aos_watch.overdue_root(data, db, fleet.clock.now())
        data["landing"]["lease"] = None
        assert not aos_watch.overdue_root(data, db, fleet.clock.now())


def test_pending_decision_requires_current_ruler_scope_parent_and_requester(fleet):
    col = fleet.boot()
    ask(fleet)
    col.local_pass()
    assert open_reasons(fleet, "ru", "decision")
    for field, value in (("scope", {"pr": 8}), ("parent", "c2"), ("requester", "i")):
        with store.locked() as data, store.database(data, write=False) as db:
            record = data["decisions"]["q"] if field == "requester" else data["seats"]["ru"]
            old = record[field]
            record[field] = value
            assert engine.stale_reasons(data, db, fleet.clock.now(), ["ru"])
            record[field] = old
