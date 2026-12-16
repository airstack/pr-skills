"""aos watch report across subscription changes. Offline: fake time, no network or live fleet.

A sample splits when its seat is enabled or disabled. Each part keeps the mode it happened in. A delivery and
an ack between two collector passes count as real. The second part of a split is the same work, never a repeat.
"""
# ruff: noqa: F811 — tests take the shared `fleet` fixture by name

from __future__ import annotations

from test_watch import aos_state, fleet, store, tokens  # noqa: F401 — the fixture registers here


def report(fleet):
    code, out = fleet.cli(None, "report")
    assert code == 0, out
    return out.splitlines()


def role_line(lines, role, mode):
    (line,) = [x for x in lines if x.startswith(f"ROLE|{role}|mode={mode}|")]
    return dict(p.split("=", 1) for p in line.split("|")[3:])


def classify(fleet, revision="r1"):
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision=revision, level="L1", owner="o")}


def disable(fleet, sid):
    code, out = fleet.cli(None, "disable", "--seat", sid, "--execution", fleet.run(sid), "--operator")
    assert code == 0, out


def samples(fleet):
    with store.locked() as data, store.database(data, write=False) as db:
        return [dict(r) for r in db.execute("SELECT * FROM sample ORDER BY id")]


def test_a_shadow_occurrence_delivered_and_acked_after_enable_counts_as_delivery(fleet):
    col = fleet.boot()
    classify(fleet)
    col.local_pass()
    fleet.clock.sleep(60)
    fleet.enable("o")
    fleet.clock.sleep(10)
    fleet.beat(col)
    (tok,) = tokens(fleet.wait("o")[1])
    fleet.clock.sleep(5)
    assert fleet.cli("o", "ack", tok)[0] == 0
    col.local_pass()  # Delivery and ack both happened between two passes.
    lines = report(fleet)
    on = role_line(lines, "pr-owner", "enabled")
    assert on["seen"] == "1" and on["delivered"] == "1" and on["acked"] == "1"
    assert on["wake_p50_s"] == "10" and on["ack_p50_s"] == "5" and on["repeat"] == "0" and on["open"] == "0"
    off = role_line(lines, "pr-owner", "shadow")
    assert off["seen"] == "1" and off["switched"] == "1" and off["repeat"] == "0" and off["open"] == "0"
    assert off["wake"] == "hypothetical" and off["cleared"] == "0"


def test_enable_disable_and_enable_again_between_passes_splits_each_change(fleet):
    col = fleet.boot()
    classify(fleet)
    col.local_pass()
    fleet.enable("o")
    fleet.beat(col)
    assert tokens(fleet.wait("o")[1])  # Delivered, never acked.
    fleet.clock.sleep(5)
    disable(fleet, "o")
    fleet.clock.sleep(5)
    fleet.enable("o")
    fleet.beat(col)
    (tok,) = tokens(fleet.wait("o")[1])
    assert fleet.cli("o", "ack", tok)[0] == 0
    col.local_pass()
    rows = samples(fleet)
    assert [(r["mode"], r["outcome"]) for r in rows] == [
        ("shadow", "switched"),
        ("enabled", "switched"),
        ("shadow", "switched"),
        ("enabled", "acked"),
    ]
    assert len({r["reason"] for r in rows}) == 1 and not any(r["repeat"] for r in rows)
    lines = report(fleet)
    on = role_line(lines, "pr-owner", "enabled")
    assert on["seen"] == "2" and on["delivered"] == "2" and on["acked"] == "1" and on["switched"] == "1"
    assert on["repeat"] == "0"
    off = role_line(lines, "pr-owner", "shadow")
    assert off["seen"] == "2" and off["switched"] == "2" and off["repeat"] == "0"
    # The shadow part between the two enables never claims the delivery that came before it.
    assert rows[2]["delivered"] is None


def test_a_repeated_enable_and_a_seat_without_work_add_no_samples(fleet):
    col = fleet.boot()
    fleet.enable("o")
    fleet.enable("o")
    disable(fleet, "o")
    assert samples(fleet) == []
    classify(fleet)
    col.local_pass()
    fleet.enable("o")
    fleet.enable("o")  # Unchanged: no new part.
    col.local_pass()
    assert [r["mode"] for r in samples(fleet)] == ["shadow", "enabled"]


def test_a_change_that_bypasses_the_hook_splits_at_the_next_pass(fleet):
    col = fleet.boot()
    classify(fleet)
    col.local_pass()
    fleet.clock.sleep(30)
    with fleet.edit() as d:
        w = d["watch"]
        w["epochs"] = w.get("epochs", 0) + 1
        w.setdefault("subscriptions", {})["o"] = dict(
            execution=fleet.run("o"), epoch=w["epochs"], since=int(fleet.clock.now()), gate="pilot"
        )
    fleet.clock.sleep(10)
    col.local_pass()
    rows = samples(fleet)
    assert [(r["mode"], r["outcome"]) for r in rows] == [("shadow", "switched"), ("enabled", None)]
    assert rows[1]["seen"] == rows[0]["closed"] == int(fleet.clock.now() - 10) and not rows[1]["repeat"]


def test_a_split_keeps_no_identifiers(fleet):
    col = fleet.boot()
    classify(fleet)
    col.local_pass()
    fleet.enable("o")
    col.local_pass()
    text = "\n".join(report(fleet))
    run_ids = [e["id"] for s in aos_state.read()["seats"].values() for e in s["executions"]]
    assert "pr:7" not in text and "r1" not in text and not any(x in text for x in run_ids)
    with store.locked() as data, store.database(data, write=False) as db:
        columns = [r[1] for r in db.execute("PRAGMA table_info(sample)")]
    assert not {"seat", "subject", "revision", "token", "execution"} & set(columns)
