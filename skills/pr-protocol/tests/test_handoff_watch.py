"""Handoff and watch together: real commands on a disposable fleet. No forge, model, harness or collector."""
import time

import pytest

from test_handoff import as_seat, execution, handoff, operator, run, tree  # noqa: F401
import aos_handoff
import aos_state as state
import aos_watch_engine as engine
import aos_watch_store as store


def watched(sid, execution_, subject="pr:5", revision="head1", source="pr", cls="normal"):
    """Subscribe one execution, record one pending reason and deliver it. Return the open batch token."""
    now = time.time()
    with state.transaction() as data:
        w = store.section(data) or store.initialize(data)
        w["epochs"] = w.get("epochs", 0) + 1
        w["subscriptions"][sid] = dict(execution=execution_, epoch=w["epochs"], since=int(now), gate="pilot")
        with store.database(data) as db:
            store.observe(db, now, sid, source, subject, revision, "pr-change", cls)
            b = engine.own_batch(data, db, now, sid, execution_, w["epochs"], False, set())
            assert b
            return b["token"]


def view(sid):
    with store.locked() as data, store.database(data, write=False) as db:
        return dict(
            sub=store.subscription(data, sid),
            batches=engine.inventory(db, sid)["batches"],
            states=[r["state"] for r in store.open_reasons(db, seat=sid)],
        )


def ack(sid, execution_, token):
    with store.locked() as data, store.database(data) as db:
        return engine.acknowledge(data, db, time.time(), sid, execution_, token)


def disable_args(sid, execution_, *extra):
    return ("disable", "--seat", sid, "--execution", execution_, "--receiver-disabled", "--evidence", *extra)


@pytest.mark.parametrize("abort", [True, False])
def test_real_watcher_handoff_boundary(tree, abort):  # noqa: F811
    owner = tree["owner"]
    boss = as_seat(tree["coord"])
    old = execution(owner)
    token = watched(owner, old)
    handoff("begin", "--seat", owner, "--execution", old, "--reason", "runtime", **boss)
    assert engine.handoff_open(state.read(), owner)
    if abort:
        handoff("abort", "--seat", owner, "--execution", old, **boss)
        assert not engine.handoff_open(state.read(), owner)
        # Nothing was fenced: the old receiver still owns its token.
        assert view(owner)["sub"]["execution"] == old
        assert ack(owner, old, token) == "acked"
        return
    out = handoff(*disable_args(owner, old, "verified"), **boss)
    assert "CLAIM|" in out
    found = view(owner)
    assert not found["sub"] and not found["batches"] and found["states"] == ["pending"]
    with pytest.raises(state.Refused, match="fenced token"):
        ack(owner, old, token)
    # The old receiver cannot acknowledge through the command either.
    assert "REFUSED" in run("aos_watch.py", "ack", token, rc=1, **as_seat(owner, "owner"))


def test_pending_work_survives_bind_rearm_and_complete(tree):  # noqa: F811
    owner = tree["owner"]
    boss = as_seat(tree["coord"])
    old = execution(owner)
    token = watched(owner, old)
    handoff("begin", "--seat", owner, "--execution", old, "--reason", "model", **boss)
    inventory = handoff("inventory", "--seat", owner, **boss)
    assert f"WATCH|{owner}|subscribed={old}|batches=1|waits=0|pending=1" in inventory
    assert token not in inventory
    claim = handoff(*disable_args(owner, old, "stopped"), **boss).split("CLAIM|")[1].strip()
    assert f"WATCH|{owner}|subscribed=-|batches=0|waits=0|pending=1" in handoff("inventory", "--seat", owner, **boss)
    handoff("bind", "--seat", owner, "--execution", old, "--claim", claim, "--routing-verified",
            AOS_AGENT=None, AOS_EXECUTION=None, CODEX_SESSION_ID="owner-2")
    new = execution(owner)
    me = as_seat(owner)
    # The successor starts on its existing wait. The watch wait refuses and consumes nothing.
    assert "WAIT|fallback|reason=not-enabled" in run("aos_watch.py", "wait", "--max-m", "0", rc=1, **me)
    assert view(owner)["states"] == ["pending"]
    handoff("attest", "--seat", owner, "--reconciled", **me)
    handoff("complete", "--seat", owner, "--successor", new, **boss)
    assert view(owner)["states"] == ["pending"]
    with pytest.raises(state.Refused):
        ack(owner, old, token)
    # Enabled again, the successor receives the preserved reason under a new token.
    fresh = watched(owner, new, revision="head1")
    assert fresh != token
    assert ack(owner, new, fresh) == "acked"
    assert view(owner)["states"] == []
    with pytest.raises(state.Refused):
        ack(owner, new, token)


def test_lost_children_and_failed_successors_lose_their_tokens(tree):  # noqa: F811
    d, c, o = tree["director"], tree["coord"], tree["owner"]
    boss = as_seat(d)
    old, child = execution(c), execution(o)
    child_token = watched(o, child)
    handoff("begin", "--seat", c, "--execution", old, "--reason", "harness", **boss)
    claim = handoff(*disable_args(c, old, "stopped", f"--lost={o}={child}"), **boss).split("CLAIM|")[1].strip()
    found = view(o)
    assert not found["sub"] and not found["batches"] and found["states"] == ["pending"]
    with pytest.raises(state.Refused):
        ack(o, child, child_token)
    handoff("bind", "--seat", c, "--execution", old, "--claim", claim, "--routing-verified",
            AOS_AGENT=None, AOS_EXECUTION=None, CODEX_SESSION_ID="coord-2")
    failed = execution(c)
    # A subscription and token of the bound successor, as a crash or an older writer could leave them.
    failed_token = watched(c, failed, subject="control:1", source="control", cls="control")
    handoff(*disable_args(c, failed, "successor stopped"), **boss)
    found = view(c)
    assert not found["sub"] and not found["batches"] and found["states"] == ["pending"]
    with pytest.raises(state.Refused):
        ack(c, failed, failed_token)
    assert view(o)["states"] == ["pending"]


def test_ancestor_freeze_holds_ordinary_wakes_until_abort(tree):  # noqa: F811
    d, c, o = tree["director"], tree["coord"], tree["owner"]
    old = execution(c)
    watched(o, execution(o))
    handoff("begin", "--seat", c, "--execution", old, "--reason", "model", **as_seat(d))
    data = state.read()
    assert engine.handoff_open(data, o) and engine.handoff_open(data, c) and not engine.handoff_open(data, d)
    normal = {"seat": o, "source": "pr", "subject": "pr:5", "class": "normal"}
    urgent = {"seat": o, "source": "control", "subject": "control:1", "class": "control"}
    assert not engine.eligible(data, normal, False, set()) and engine.eligible(data, urgent, False, set())
    # A live shadow collector, so that enable reaches the handoff check.
    now = time.time()
    with state.transaction() as data:
        w = store.section(data)
        with store.database(data) as db:
            w.update(mode="shadow", generation=store.begin_generation(data, db, now, d, execution(d)))
        store.write_heartbeat(w["generation"], "test", now)
    enable = ("enable", "--seat", o, "--execution", execution(o), "--operator", "--pilot")
    assert "handoff open" in run("aos_watch.py", *enable, rc=1, **operator())
    # The child keeps its subscription and token: only fenced executions lose them.
    assert view(o)["sub"]["execution"] == execution(o)
    handoff("abort", "--seat", c, "--execution", old, **as_seat(d))
    assert not engine.handoff_open(state.read(), o)
    assert engine.eligible(state.read(), normal, False, set())


def test_no_watch_state_is_created_where_absent(tree):  # noqa: F811
    c, o = tree["coord"], tree["owner"]
    old = execution(o)
    handoff("begin", "--seat", o, "--execution", old, "--reason", "model", **as_seat(c))
    assert "WATCH|off" in handoff("inventory", "--seat", o, **as_seat(c))
    handoff(*disable_args(o, old, "stopped"), **as_seat(c))
    assert "watch" not in state.read() and not store.db_path().exists() and not store.directory().exists()


def test_degraded_store_fails_closed_and_keeps_the_freeze(tree):  # noqa: F811
    c, o = tree["coord"], tree["owner"]
    boss = as_seat(c)
    old = execution(o)
    token = watched(o, old)
    handoff("begin", "--seat", o, "--execution", old, "--reason", "model", **boss)
    aside = store.db_path().with_name("aside.sqlite3")
    store.db_path().rename(aside)
    before = state.path().read_bytes()
    assert "INSTRUMENT|watch store" in handoff(*disable_args(o, old, "stopped"), rc=2, **boss)
    assert "INSTRUMENT|watch store" in handoff("inventory", "--seat", o, rc=2, **boss)
    assert state.path().read_bytes() == before and not store.db_path().exists()
    assert state.read()["handoffs"][o]["phase"] == "frozen"
    aside.rename(store.db_path())
    assert view(o)["sub"]["execution"] == old and len(view(o)["batches"]) == 1
    handoff(*disable_args(o, old, "stopped"), **boss)
    with pytest.raises(state.Refused):
        ack(o, old, token)


def test_crash_between_the_watch_commit_and_the_fleet_save(tree, monkeypatch):  # noqa: F811
    c, o = tree["coord"], tree["owner"]
    boss = as_seat(c)
    old = execution(o)
    token = watched(o, old)
    handoff("begin", "--seat", o, "--execution", old, "--reason", "model", **boss)
    args = aos_handoff.parse(list(disable_args(o, old, "stopped")))
    for k, v in boss.items():
        monkeypatch.setenv(k, v)
    # The watch store commits first. A crash before the fleet save leaves the phase frozen.
    with pytest.raises(RuntimeError):
        with state.board_lock(state.path().parent), state.transaction() as data:
            aos_handoff.disable(data, args)
            raise RuntimeError("crash")
    assert state.read()["handoffs"][o]["phase"] == "frozen"
    assert view(o)["sub"] and not view(o)["batches"] and view(o)["states"] == ["pending"]
    with pytest.raises(state.Refused):
        ack(o, old, token)
    for k in boss:
        monkeypatch.delenv(k)
    handoff(*disable_args(o, old, "stopped"), **boss)
    assert not view(o)["sub"] and view(o)["states"] == ["pending"]


def test_a_retry_finishes_watch_fencing_the_fleet_save_already_recorded(tree, monkeypatch):  # noqa: F811
    c, o = tree["coord"], tree["owner"]
    boss = as_seat(c)
    old = execution(o)
    token = watched(o, old)
    handoff("begin", "--seat", o, "--execution", old, "--reason", "model", **boss)
    args = aos_handoff.parse(list(disable_args(o, old, "stopped")))
    for k, v in boss.items():
        monkeypatch.setenv(k, v)
    with monkeypatch.context() as m:
        m.setattr(aos_handoff, "fence_watch", lambda data, r: None)
        with state.board_lock(state.path().parent), state.transaction() as data:
            aos_handoff.disable(data, args)
    assert len(view(o)["batches"]) == 1
    for k in boss:
        monkeypatch.delenv(k)
    handoff(*disable_args(o, old, "stopped"), **boss)
    found = view(o)
    assert not found["sub"] and not found["batches"] and found["states"] == ["pending"]
    with pytest.raises(state.Refused):
        ack(o, old, token)
