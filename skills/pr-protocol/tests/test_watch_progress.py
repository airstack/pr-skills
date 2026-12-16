"""aos watch progress, quiet periods, the switch and shadow evidence. Offline: fake time, no network or live fleet.

A synthetic replay proves ordering and safety only. It never shows how a real fleet behaves.
"""
# ruff: noqa: F811 — tests take the shared `fleet` fixture by name

from __future__ import annotations

import os

from test_watch import aos_state, engine, fleet, reader_result, review_plan, store, switch_lines, tokens  # noqa: F401 — the fixture registers here

import aos_inbox  # noqa: E402


def open_alerts(fleet, source, seat=None):
    return [r for r in fleet.reasons(seat) if r["source"] == source]


def held_wait(fleet, sid):
    return store.try_lock(store.waiter_lock(fleet.run(sid)))


def set_head(fleet, pr, head):
    with store.locked() as data, store.database(data) as db:
        store.set_evidence(db, fleet.clock.now(), "pr", str(pr), dict(head=head))


# --- quiet periods ---------------------------------------------------------


def test_acknowledging_the_quiet_alert_keeps_its_backoff(fleet):
    col = fleet.boot()
    fleet.enable("d")
    lock = held_wait(fleet, "o")  # The owner waits, so only the fleet goes quiet.
    fleet.cli("d", "quiet", "on", "--minutes", "5")
    col.local_pass()
    fleet.clock.sleep(301)
    col.local_pass()
    fleet.beat(col)
    code, out = fleet.wait("d")
    assert code == 0 and "REASON|quiet|" in out
    assert fleet.cli("d", "ack", tokens(out)[0])[0] == 0
    col.local_pass()
    fleet.clock.sleep(301)
    col.local_pass()
    assert not open_alerts(fleet, "quiet"), "the receipt of its own alert restarted the quiet timer"
    fleet.clock.sleep(300)
    col.local_pass()
    assert len(open_alerts(fleet, "quiet", "d")) == 1  # The doubled interval, from the first alert.
    os.close(lock)


def test_quiet_counts_only_while_work_is_runnable(fleet):
    col = fleet.boot()
    with fleet.edit() as d:
        d["assignments"] = {}
    fleet.cli("d", "quiet", "on", "--minutes", "5")
    col.local_pass()
    fleet.clock.sleep(3600)
    col.local_pass()
    assert not open_alerts(fleet, "quiet"), "an idle fleet with no runnable work is not quiet"
    with fleet.edit() as d:
        d["assignments"] = {"o": dict(root="d", terminal="land", prs=[7], issues=[9])}
    lock = held_wait(fleet, "o")
    col.local_pass()
    fleet.clock.sleep(200)
    col.local_pass()
    assert not open_alerts(fleet, "quiet"), "the quiet period starts when work becomes runnable"
    fleet.clock.sleep(101)
    col.local_pass()
    assert len(open_alerts(fleet, "quiet", "d")) == 1
    os.close(lock)


# --- stalls ----------------------------------------------------------------


def test_acknowledged_but_unfinished_assignment_still_stalls(fleet):
    col = fleet.boot()
    fleet.enable("o")
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    col.local_pass()
    fleet.beat(col)
    (tok,) = tokens(fleet.wait("o")[1])
    assert fleet.cli("o", "ack", tok)[0] == 0
    col.local_pass()
    assert not fleet.reasons("o")
    fleet.clock.sleep(engine.STALL_S)
    col.local_pass()
    assert [r["subject"] for r in open_alerts(fleet, "stall", "c")] == ["seat:o"]


def test_receipts_alerts_pruning_and_other_lanes_never_reset_a_timer(fleet):
    col = fleet.boot()
    with fleet.edit() as d:
        d["effects"] = {"old": dict(seat="o", state="done")}
    col.local_pass()
    fleet.clock.sleep(engine.STALL_S - 10)
    with fleet.edit() as d:
        d["effects"] = {"k": dict(seat="c2", state="done")}  # o's fact leaves, another lane progresses.
    with store.locked() as data, store.database(data) as db:
        now = fleet.clock.now()
        db.execute("INSERT INTO receipt VALUES('wx','o','x','ack',?)", (now,))
        store.observe(db, now, "o", "stall", "seat:i", "1", "stall", "safety")
        store.set_flag(db, "pruned", 0)
    col.local_pass()
    assert not open_alerts(fleet, "stall", "c")
    fleet.clock.sleep(10)
    col.local_pass()
    assert [r["subject"] for r in open_alerts(fleet, "stall", "c")] == ["seat:o"]


def test_first_head_is_a_baseline_and_a_changed_head_is_progress(fleet):
    col = fleet.boot()
    col.local_pass()
    fleet.clock.sleep(engine.STALL_S - 10)
    set_head(fleet, 7, "h1")
    col.local_pass()
    fleet.clock.sleep(10)
    col.local_pass()
    assert open_alerts(fleet, "stall", "c"), "the first observed head is not progress"
    set_head(fleet, 7, "h2")
    col.local_pass()
    assert not open_alerts(fleet, "stall")


def test_work_waiting_on_landing_or_live_readers_never_stalls(fleet):
    col = fleet.boot()
    with fleet.edit() as d:
        d["reviews"] = {"7": dict(id="rv", owner="o", pr=7, head="h", readers=["ru"], cold=[], results={})}
    col.local_pass()
    fleet.clock.sleep(engine.STALL_S * 2)
    col.local_pass()
    assert not open_alerts(fleet, "stall"), "the owner waits on a live reader"
    with fleet.edit() as d:
        d["reviews"]["7"]["results"] = {"ru": dict(verdict="LGTM", execution="x")}
        d["landing"] = dict(queue=[dict(pr=7, owner="o", head="h")], revision=1, lease=None)
    col.local_pass()
    fleet.clock.sleep(engine.STALL_S * 2)
    col.local_pass()
    assert not open_alerts(fleet, "stall"), "the owner waits on landing"
    # Landing drops the PR. The owner can work again, and its timer starts now.
    with fleet.edit() as d:
        d["landing"]["queue"] = []
    col.local_pass()
    fleet.clock.sleep(engine.STALL_S - 10)
    col.local_pass()
    assert not open_alerts(fleet, "stall")
    fleet.clock.sleep(10)
    col.local_pass()
    assert open_alerts(fleet, "stall", "c")


def test_notice_hints_stall_only_a_seat_that_delivery_reaches(fleet):
    col = fleet.boot()
    fleet.seat("rv", "pr-reviewer", "o", "web", pr=7)
    with fleet.edit() as d:
        d["reviews"] = {"7": review_plan(head="h")}
        d["reviews"]["7"]["results"] = {"rv": reader_result(fleet, "rv")}
        d["landing"] = dict(queue=[dict(pr=7, owner="o", head="h")], revision=1, lease=None)
    col.local_pass()
    assert [r["source"] for r in fleet.reasons("o")] == ["review"]
    fleet.clock.sleep(engine.STALL_S)
    col.local_pass()
    assert not open_alerts(fleet, "stall"), "a shadow notice is not work the seat must clear"
    fleet.beat(col)
    fleet.enable("o")
    col.local_pass()
    fleet.clock.sleep(engine.STALL_S)
    col.local_pass()
    assert open_alerts(fleet, "stall", "c"), "an enabled seat that never took its hint stalls"


def test_seat_pause_excludes_the_seat_and_resume_starts_its_timer(fleet):
    col = fleet.boot()
    fleet.act("d")
    aos_inbox.operate(lambda b: b.publish(("seat", "o"), "pause", "hold", control=True), create=True)
    col.local_pass()
    fleet.clock.sleep(engine.STALL_S * 2)
    col.local_pass()
    assert not open_alerts(fleet, "stall")
    fleet.act("d")
    aos_inbox.operate(lambda b: b.remove(1, "resumed", ("seat", "o"), "pause", True))
    col.local_pass()
    fleet.clock.sleep(60)
    col.local_pass()
    assert not open_alerts(fleet, "stall"), "the paused time never counts"


# --- the switch and status ---------------------------------------------------


def test_shadow_root_work_never_alarms_the_switch_or_status(fleet):
    col = fleet.boot()
    with fleet.edit() as d:
        d["landing"] = dict(queue=[], revision=1, lease=dict(phase="offered", root="d", generation="g1", pr=7))
    col.local_pass()
    fleet.clock.sleep(store.GRACE_S + 1)
    fleet.beat(col)
    assert switch_lines(fleet.clock.now()) == ["SWITCH|ok"]
    code, out = fleet.cli(None, "status")
    assert code == 0 and "OLDEST|" not in out and "DELIVERY|" not in out


# --- shadow evidence ---------------------------------------------------------


def report(fleet, *extra):
    code, out = fleet.cli(None, "report", *extra)
    assert code == 0, out
    return out.splitlines()


def role_line(lines, role, mode):
    (line,) = [x for x in lines if x.startswith(f"ROLE|{role}|mode={mode}|")]
    return dict(p.split("=", 1) for p in line.split("|")[3:])


def test_report_separates_hypothetical_wakes_from_delivery(fleet):
    col = fleet.boot()
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
        d["decisions"] = {"q1": dict(status="pending", recipient="ru", requester="o", owner="o",
                                     execution=fleet.run("ru"), scope="pr", number=7)}
    col.local_pass()
    fleet.clock.sleep(90)
    with fleet.edit() as d:
        d["decisions"]["q1"]["status"] = "answered"  # The ruler handled it through its existing wait.
    col.local_pass()
    lines = report(fleet)
    ruler = role_line(lines, "pr-ruler", "shadow")
    assert ruler["cleared"] == "1" and ruler["clear_p50_s"] == "90" and ruler["wake"] == "hypothetical"
    o = role_line(lines, "pr-owner", "shadow")
    assert o["open"] == "2" and o["cleared"] == "0" and o["clear_p50_s"] == "-"
    fleet.clock.sleep(engine.STALL_S + 1)
    o = role_line(report(fleet), "pr-owner", "shadow")
    assert o["open_notices"] == "1" and o["late"] == "1"  # Only the answered decision needs action.
    assert lines[-1] == "UNKNOWN|existing-wait-wake|source-change-time|shadow-delivery"
    assert not [x for x in lines if "mode=enabled" in x]


def test_report_measures_delivery_ack_and_missed_wakes_for_an_enabled_seat(fleet):
    col = fleet.boot()
    fleet.enable("o")
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    col.local_pass()
    fleet.clock.sleep(30)
    fleet.beat(col)
    (tok,) = tokens(fleet.wait("o")[1])
    fleet.clock.sleep(20)
    fleet.cli("o", "ack", tok)
    col.local_pass()
    # A verified waiter that never takes its work counts as a missed wake after the grace.
    lock = held_wait(fleet, "o")
    with fleet.edit() as d:
        d["classifications"]["7"]["revision"] = "r2"
    col.local_pass()
    fleet.clock.sleep(store.GRACE_S + 1)
    col.local_pass()
    os.close(lock)
    o = role_line(report(fleet), "pr-owner", "enabled")
    assert o["seen"] == "2" and o["delivered"] == "1" and o["acked"] == "1"
    assert o["wake_p50_s"] == "30" and o["ack_p50_s"] == "20" and o["missed"] == "1" and o["open"] == "1"


def test_report_counts_repeats_holds_and_alerts_and_keeps_no_identifiers(fleet):
    col = fleet.boot()
    fleet.act("d")
    aos_inbox.operate(lambda b: b.publish(("fleet", "*"), "pause", "stop", control=True), create=True)
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    col.local_pass()
    fleet.clock.sleep(40)
    aos_inbox.operate(lambda b: b.remove(1, "resumed", ("fleet", "*"), "pause", True))
    col.local_pass()
    with fleet.edit() as d:
        d["classifications"] = {}
    col.local_pass()
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="r1", level="L1", owner="o")}
    col.local_pass()
    with store.locked() as data, store.database(data) as db:
        store.observe(db, fleet.clock.now(), "c", "stall", "seat:o", "1", "stall", "safety")
    col.local_pass()
    lines = report(fleet)
    o = role_line(lines, "pr-owner", "shadow")
    # The pause control and the classification both cleared. Only the classification waited out the pause.
    assert o["held"] == "1" and o["repeat"] == "1" and o["cleared"] == "2"
    assert "ALERTS|stall=1|quiet=0" in lines
    text = "\n".join(lines)
    data = aos_state.read()
    run_ids = [e["id"] for s in data["seats"].values() for e in s["executions"]]
    assert "pr:7" not in text and "r1" not in text and not any(x in text for x in run_ids)
    with store.locked() as data, store.database(data, write=False) as db:
        columns = [r[1] for r in db.execute("PRAGMA table_info(sample)")]
    assert not {"seat", "subject", "revision", "token"} & set(columns)


def test_report_is_seatless_read_only_and_bounded(fleet):
    fleet.boot()
    lines = report(fleet)
    assert lines[0] == "REPORT|window_h=24|samples=0|truncated=0" and lines[-1].startswith("UNKNOWN|")
    code, out = fleet.cli(None, "report", "--hours", "200")
    assert code == 1 and out.startswith("REFUSED|")


def test_shadow_ci_wait_excludes_only_the_waiting_pr(fleet):
    col = fleet.boot()
    fleet.forge.pr(7, "a" * 40, ci="PENDING")
    col.forge_pass()
    col.local_pass()
    fleet.clock.sleep(2 * engine.STALL_S)
    col.forge_pass()
    col.local_pass()
    assert not open_alerts(fleet, "stall", "c")
    # The pending check on PR 7 must not hide work on PR 8.
    with fleet.edit() as d:
        d["assignments"]["o"]["prs"].append(8)
    col.local_pass()
    fleet.clock.sleep(engine.STALL_S)
    col.local_pass()
    assert open_alerts(fleet, "stall", "c")


def test_decision_deadline_returns_work_to_requester_once(fleet):
    col = fleet.boot()
    with fleet.edit() as d:
        d["decisions"] = {"q1": dict(owner="o", requester="o", recipient="ru", status="pending",
                                      execution=fleet.run("ru"), scope="pr", number=7,
                                      deadline=fleet.clock.now()+10)}
    col.local_pass()
    assert [r["code"] for r in open_alerts(fleet, "decision", "ru")] == ["pending"]
    fleet.clock.sleep(10)
    col.local_pass()
    assert not open_alerts(fleet, "decision", "ru")
    notice, = open_alerts(fleet, "decision", "o")
    assert notice["code"] == "expired"
    fleet.clock.sleep(5)
    col.local_pass()
    assert [r["id"] for r in open_alerts(fleet, "decision", "o")] == [notice["id"]]
    assert aos_state.read()["decisions"]["q1"]["status"] == "pending"


def test_depth_change_wakes_owner_and_withholds_invalidated_signoff(fleet):
    col = fleet.boot()
    fleet.enable("o")
    fleet.seat("rv", "pr-reviewer", "o", "web", pr=7)
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="rev-1", level="standard", owner="o", reads=1, cold=0)}
        d["reviews"] = {"7": review_plan()}
        d["reviews"]["7"]["results"] = {"rv": reader_result(fleet, "rv")}
    col.local_pass()
    assert open_alerts(fleet, "review", "o")
    for token in tokens(fleet.wait("o")[1]):
        assert fleet.cli("o", "ack", token)[0] == 0
    assert not open_alerts(fleet, "classification", "o")
    for field in ("reads", "cold"):
        with fleet.edit() as d:
            d["classifications"]["7"][field] += 1
            d["reviews"]["7"]["policy"] = None
        col.local_pass()
        assert open_alerts(fleet, "classification", "o")
        assert not engine.sources.review_outcome(d, "7", d["reviews"]["7"])
        for token in tokens(fleet.wait("o")[1]):
            assert fleet.cli("o", "ack", token)[0] == 0


def test_merge_hold_uses_the_landing_item_scope(fleet):
    with fleet.edit() as data:
        data["landing"] = dict(queue=[dict(pr=7, lane="web", issues=[91])])
    row = dict(seat="o", source="landing", subject="grant:7", **{"class": "normal"})
    for scope, target in (("fleet", "*"), ("seat", "o"), ("lane", "web"), ("pr", "7"), ("issue", "91")):
        assert not engine.eligible(data, row, False, {(scope, target, "hold.merge")})
        assert engine.eligible(data, row, False, {(scope, target, "hold.commit")})
    assert engine.eligible(data, row, False, {("issue", "7", "hold.merge"), ("pr", "91", "hold.merge")})


def test_enabled_owner_waiting_on_ci_only_wakes_on_change(fleet):
    col = fleet.boot()
    fleet.enable("o")
    fleet.forge.pr(7, "a" * 40, ci="PENDING")
    col.forge_pass()
    col.local_pass()
    fleet.clock.sleep(engine.STALL_S + 1)
    fleet.beat(col)
    col.local_pass()
    assert not open_alerts(fleet, "stall", "c")
    assert not open_alerts(fleet, "pr", "o")
    # A new head needs delivery even if CI on that head also has not finished.
    fleet.forge.pr(7, "b" * 40, ci="PENDING")
    col.forge_pass()
    col.local_pass()
    assert open_alerts(fleet, "pr", "o")
    fleet.clock.sleep(engine.STALL_S + 1)
    fleet.beat(col)
    col.local_pass()
    assert not open_alerts(fleet, "stall", "c")
    assert switch_lines(fleet.clock.now()) == ["SWITCH|alert|delivery"]
    fleet.forge.pr(7, "b" * 40, ci="FAILURE")
    col.forge_pass()
    col.local_pass()
    fleet.clock.sleep(engine.STALL_S + 1)
    col.local_pass()
    assert open_alerts(fleet, "stall", "c")


def test_initial_review_finding_is_runnable_even_with_pending_ci(fleet):
    col = fleet.boot()
    fleet.enable("o")
    fleet.forge.pr(7, "a" * 40, ci="PENDING")
    fleet.forge.prs[7]["reviewThreads"]["nodes"] = [fleet.forge.thread(17)]
    col.forge_pass()
    col.local_pass()
    assert open_alerts(fleet, "pr", "o")
    fleet.clock.sleep(engine.STALL_S + 1)
    col.local_pass()
    assert open_alerts(fleet, "stall", "c")
