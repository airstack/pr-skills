"""aos watch sources against real tag, board and forge formats. Offline: fake forge, fake time."""
# ruff: noqa: F811 — tests take the shared `fleet` fixture by name

from __future__ import annotations

import io
import json
import subprocess

from test_watch import fleet, reader_result, review_plan, tag  # noqa: F401 — the fixture registers here; sets sys.path

import aos_state  # noqa: E402
import aos_watch_sources as sources  # noqa: E402
import aos_watch_store as store  # noqa: E402

H = "a" * 40
H2 = "b" * 40


def evidence(source):
    with store.locked() as data, store.database(data, write=False) as db:
        return store.evidence(db, source)


def codes(fleet, seat, source=None):
    return sorted((r["source"], r["code"]) for r in fleet.reasons(seat) if source in (None, r["source"]))


def subjects(fleet, seat, source="board"):
    return [r["subject"] for r in fleet.reasons(seat) if r["source"] == source]


def ack_all(seat):
    with store.locked() as data, store.database(data) as db:
        db.execute("UPDATE reason SET state='acked' WHERE seat=? AND state IN ('pending','delivered')", (seat,))


# --- review roster ---------------------------------------------------------


def reviewed(fleet, results, **plan):
    fleet.seat("rv", "pr-reviewer", "o", "web", pr=7)
    fleet.seat("rv2", "pr-reviewer", "o", "web", pr=7)
    fleet.seat("cold", "pr-reviewer", "o", "web", pr=7)
    with fleet.edit() as d:
        d["reviews"] = {"7": review_plan(**plan)}
        d["reviews"]["7"]["results"] = {sid: reader_result(fleet, sid, *args) for sid, *args in results}


def test_a_blocking_complete_roster_reports_blocks_and_never_enqueue(fleet):
    col = fleet.boot()
    reviewed(fleet, [("rv", "BLOCKS")])
    col.local_pass()
    assert codes(fleet, "o") == [("review", "blocks")]


def test_a_regular_block_ends_the_round_before_the_cold_pass(fleet):
    col = fleet.boot()
    reviewed(fleet, [("rv", "BLOCKS"), ("rv2", "LGTM")], readers=("rv", "rv2"), cold=("cold",))
    col.local_pass()
    assert codes(fleet, "o") == [("review", "blocks")]


def test_a_cold_block_is_blocks_and_a_missing_cold_read_is_nothing(fleet):
    col = fleet.boot()
    reviewed(fleet, [("rv",)], cold=("cold",))
    col.local_pass()
    assert codes(fleet, "o") == []
    with fleet.edit() as d:
        d["reviews"]["7"]["results"]["cold"] = reader_result(fleet, "cold", "BLOCKS", "cold-pkg")
    col.local_pass()
    assert codes(fleet, "o") == [("review", "blocks")]


def test_unproven_reader_evidence_is_not_a_signoff(fleet):
    col = fleet.boot()
    reviewed(fleet, [("rv",)])
    cases = [
        ("plan", "review-0"),  # an earlier plan's result
        ("package", "other"),  # a different package
        ("execution", "e-unknown"),  # not an execution of that reader
    ]
    for key, value in cases:
        with fleet.edit() as d:
            d["reviews"]["7"]["results"]["rv"] = dict(reader_result(fleet, "rv"), **{key: value})
        col.local_pass()
        assert codes(fleet, "o") == [], key
    # The cold minimum is the planned count, not a reader the owner forgot.
    with fleet.edit() as d:
        d["reviews"]["7"]["results"]["rv"] = reader_result(fleet, "rv")
        d["reviews"]["7"]["minimum"]["cold"] = 1
    col.local_pass()
    assert codes(fleet, "o") == []
    # A reader must be a reviewer under the owner.
    with fleet.edit() as d:
        d["reviews"]["7"]["minimum"]["cold"] = 0
        d["reviews"]["7"]["readers"] = ["ru"]
        d["reviews"]["7"]["results"] = {"ru": reader_result(fleet, "ru")}
    col.local_pass()
    assert codes(fleet, "o") == []


def test_stale_classification_head_or_closed_pr_withholds_signoff_and_enqueue(fleet):
    col = fleet.boot()
    reviewed(fleet, [("rv",)])
    col.local_pass()
    assert codes(fleet, "o") == [("landing", "enqueue"), ("review", "signoff")]
    with fleet.edit() as d:
        d["classifications"] = {"7": dict(revision="rev-2", level="standard", owner="o")}
    col.local_pass()
    assert codes(fleet, "o", "review") == [] and codes(fleet, "o", "landing") == []
    with fleet.edit() as d:
        d["classifications"]["7"]["revision"] = "rev-1"
    fleet.forge.board(100)
    fleet.forge.pr(7, H2)  # the PR moved past the reviewed head
    col.forge_pass()
    col.local_pass()
    assert codes(fleet, "o", "review") == [] and codes(fleet, "o", "landing") == []
    fleet.forge.pr(7, H)
    fleet.forge.prs[7]["state"] = "MERGED"
    col.forge_pass()
    col.local_pass()
    assert codes(fleet, "o", "review") == [] and codes(fleet, "o", "landing") == []
    fleet.forge.prs[7]["state"] = "OPEN"
    col.forge_pass()
    col.local_pass()
    assert codes(fleet, "o", "review") == [("review", "signoff")]


def test_enqueue_only_when_the_queue_lacks_the_reviewed_head(fleet):
    col = fleet.boot()
    reviewed(fleet, [("rv",)])
    with fleet.edit() as d:
        d["landing"] = dict(queue=[dict(owner="o", root="d", pr=7, head=H, lane="web", issues=[9], after=[])],
                            revision=1, skipped=[])
    col.local_pass()
    assert codes(fleet, "o", "landing") == []
    with fleet.edit() as d:
        d["landing"]["queue"][0]["head"] = H2  # queued at an older head
    col.local_pass()
    assert codes(fleet, "o", "landing") == [("landing", "enqueue")]


# --- landing offers ----------------------------------------------------------


def offer(fleet, until, root="d", queue=None):
    with fleet.edit() as d:
        d["landing"] = dict(
            queue=queue or [dict(owner="o", root=root, pr=7, head=H, lane="web", issues=[9], after=[])],
            revision=1, skipped=[],
            lease=dict(phase="offered", root=root, generation="g1", pr=7, head=H, receiver=fleet.run(root), until=until),
        )


def test_stale_receiver_replaces_an_acknowledged_offer_with_one_selection_hint(fleet):
    col = fleet.boot()
    offer(fleet, int(fleet.clock.now()) + 60)
    col.local_pass()
    ack_all("d")
    with fleet.edit() as d:
        d["landing"]["lease"]["receiver"] = "prior-execution"
    col.local_pass()
    assert codes(fleet, "d", "landing") == [("landing", "offer-stale")]
    ack_all("d")
    col.local_pass()
    assert not codes(fleet, "d", "landing")


def test_an_expired_offer_alerts_its_root_once(fleet):
    col = fleet.boot()
    offer(fleet, int(fleet.clock.now()) + 60)
    col.local_pass()
    assert codes(fleet, "d", "landing") == [("landing", "offer")]
    fleet.clock.sleep(61)
    for _ in range(3):
        col.local_pass()
    (r,) = [r for r in fleet.reasons("d", states=store.OPEN + ("superseded",)) if r["code"] == "offer-expired"]
    assert r["state"] == "pending" and r["revision"] == "g1:expired"
    ack_all("d")
    for _ in range(3):
        col.local_pass()
        fleet.clock.sleep(5)
    assert fleet.reasons("d") == []


def test_an_expired_offer_with_another_eligible_root_alerts_that_root(fleet):
    col = fleet.boot()
    queue = [
        dict(owner="o", root="d", pr=7, head=H, lane="web", issues=[9], after=[]),
        dict(owner="o", root="c", pr=8, head=H2, lane="web", issues=[], after=[]),
    ]
    offer(fleet, int(fleet.clock.now()) - 1, queue=queue)
    col.local_pass()
    assert codes(fleet, "d", "landing") == []
    assert codes(fleet, "c", "landing") == [("landing", "offer-expired")]


# --- board identity and rotation ---------------------------------------------


def test_multiple_open_boards_are_a_gap_and_keep_work(fleet):
    col = fleet.boot()
    fleet.watermark("c", "web", 0)
    fleet.forge.board(100)
    fleet.forge.directive(100, 11, "web")
    col.forge_pass()
    col.local_pass()
    assert subjects(fleet, "c") == ["directive:100:11"]
    fleet.forge.board(101, created="2026-12-16T00:00:00Z", previous=100)  # a half-done rotation
    col.out = io.StringIO()
    col.forge_pass()
    col.local_pass()
    assert "WATCH-GAP|board|board authority mismatch or multiple active boards" in col.out.getvalue()
    assert subjects(fleet, "c") == ["directive:100:11"]


def test_cold_start_reconciles_the_previous_board_first(fleet):
    col = fleet.boot()
    fleet.watermark("c", "web", 5)
    fleet.forge.board(100, open_=False)
    fleet.forge.directive(100, 11, "web")
    fleet.forge.board(101, created="2026-12-16T00:00:00Z", previous=100)
    fleet.forge.directive(101, 21, "web")
    col.forge_pass()
    col.local_pass()
    assert subjects(fleet, "c") == ["directive:100:11", "directive:101:21"]
    reads = [c[1].split("/issues/")[1].split("/")[0] for c in fleet.forge.calls if c[0] == "rest" and "/comments" in c[1]]
    assert reads.index("100") < reads.index("101")


def test_two_rotations_between_reads_keep_both_predecessors(fleet):
    col = fleet.boot()
    fleet.watermark("c", "web", 0)
    fleet.forge.board(100)
    fleet.forge.directive(100, 11, "web")
    col.forge_pass()
    fleet.forge.directive(100, 12, "web")  # late on the first board
    fleet.forge.boards[100]["open"] = False
    fleet.forge.board(101, created="2026-12-16T00:00:00Z", previous=100)
    fleet.forge.directive(101, 21, "web")
    fleet.forge.boards[101]["open"] = False
    fleet.forge.board(102, created="2026-12-17T00:00:00Z", previous=101)
    fleet.forge.directive(102, 31, "all")
    for _ in range(3):
        col.forge_pass()
    col.local_pass()
    assert subjects(fleet, "c") == [f"directive:{b}:{c}" for b, c in [(100, 11), (100, 12), (101, 21), (102, 31)]]
    assert subjects(fleet, "c2") == []  # no ops mark: a reconciliation request instead
    fleet.watermark("c", "web", 31)
    col.local_pass()
    assert subjects(fleet, "c") == []


def test_an_edited_unacknowledged_directive_is_a_new_revision(fleet):
    col = fleet.boot()
    fleet.watermark("c", "web", 0)
    fleet.forge.board(100)
    fleet.forge.directive(100, 11, "web")
    col.forge_pass()
    col.local_pass()
    (before,) = fleet.reasons("c")
    fleet.forge.edit(100, 11, tag("directive", "pr-director", "d", "order 11: hold instead", lane="web"))
    col.forge_pass()
    col.local_pass()
    (after,) = fleet.reasons("c")
    assert after["subject"] == before["subject"] and after["revision"] != before["revision"]


def test_an_unverified_mark_asks_for_reconciliation_instead_of_hiding_directives(fleet):
    col = fleet.boot()
    fleet.watermark("c", "web", 10**9)  # newer than any comment
    fleet.watermark("c2", "ops", 0)
    fleet.forge.board(100)
    fleet.forge.directive(100, 11, "web")
    col.forge_pass()
    col.local_pass()
    assert subjects(fleet, "c") == []
    assert [(r["subject"], r["code"]) for r in fleet.reasons("d")] == [("reconcile:c", "reconcile-directives")]


def test_evidence_for_a_lane_between_seats_is_kept(fleet):
    col = fleet.boot()
    fleet.watermark("c2", "ops", 12)
    fleet.forge.board(100)
    fleet.forge.directive(100, 11, "web")
    fleet.forge.directive(100, 12, "ops")
    with fleet.edit() as d:
        d["seats"]["c"]["status"] = "completed"
    col.forge_pass()
    col.local_pass()
    assert sorted(evidence("directive")) == ["100:11"]
    with fleet.edit() as d:
        d["seats"]["c"]["status"] = "active"
    fleet.watermark("c", "web", 5)
    col.local_pass()
    assert subjects(fleet, "c") == ["directive:100:11"]


def test_a_v1_tag_never_makes_the_collector_write_fleet_state(fleet):
    col = fleet.boot()
    fleet.watermark("c", "web", 0)
    fleet.forge.board(100)
    v1 = "<!-- @aos action=directive lane=web skill=pr-director agent={0} -->\norder\n{0}"
    fleet.forge.post(100, 11, v1.format("bot[web|abc]@box"))
    before = aos_state.path().read_bytes()
    col.forge_pass()
    assert aos_state.path().read_bytes() == before
    col.local_pass()
    assert subjects(fleet, "c") == []  # an unmapped owner is for the reader to resolve, never an order
    with fleet.edit() as d:
        d["aliases"]["old[web|abc]@box"] = "hist-old"
        d["history"]["hist-old"] = "old[web|abc]@box"
    fleet.forge.post(100, 12, v1.format("old[web|abc]@box"))
    col.forge_pass()
    col.local_pass()
    assert subjects(fleet, "c") == ["directive:100:12"]


def test_board_directives_follow_the_reader_quarantine_rules(fleet):
    col = fleet.boot()
    fleet.watermark("c", "web", 5)
    fleet.forge.board(100)
    fleet.forge.directive(100, 11, "web", agent="nonexistent")  # unknown v2 seat
    fleet.forge.post(100, 12, tag("directive", "pr-owner", "d", "order", lane="web"))  # role mismatch
    fleet.forge.post(100, 13, tag("directive", "pr-director", "d", "order", lane="web", **{"for": "nobody"}))
    fleet.forge.post(100, 14, "<!-- @aos action=directive lane=web agent=bad-owner -->\norder")  # invalid v1 owner
    fleet.forge.post(100, 15, "<!-- @aos action=directive lane=web agent=x[web|abc]@box v=3 -->\norder")
    fleet.forge.post(100, 16, "<!-- @aos action=directive lane=web agent=x[web|abc]@box -->\norder\nx[web|abc]@box")
    fleet.forge.directive(100, 17, "web")
    col.forge_pass()
    col.local_pass()
    assert subjects(fleet, "c") == ["directive:100:17"]
    assert sorted(evidence("directive")) == ["100:17"]
    col.forge_pass()
    alerts = [line for line in col.out.getvalue().splitlines() if line.startswith("WATCH-UNRESOLVED")]
    assert sorted(alerts) == ["WATCH-UNRESOLVED|board=100|comment=15", "WATCH-UNRESOLVED|board=100|comment=16"]
    with store.locked() as data:
        read = sources.read_board(fleet.forge, data, {})
    assert {d[1] for d in read.directives} == {17}
    assert {d[1] for d in read.unresolved} == {15, 16}  # kept apart: an unknown version and an unmapped owner


def test_a_late_order_on_the_caught_up_predecessor_still_arrives(fleet):
    col = fleet.boot()
    fleet.watermark("c", "web", 5)
    fleet.forge.board(100, open_=False)
    fleet.forge.board(101, created="2026-12-16T00:00:00Z", previous=100)
    fleet.forge.directive(101, 21, "web")
    col.forge_pass()
    col.local_pass()
    assert subjects(fleet, "c") == ["directive:101:21"]
    fleet.forge.directive(100, 22, "web")  # after the predecessor was caught up
    calls = len(fleet.forge.calls)
    col.forge_pass()
    col.local_pass()
    assert subjects(fleet, "c") == ["directive:101:21", "directive:100:22"]
    assert len([c for c in fleet.forge.calls[calls:] if c[0] == "rest" and "/issues/100/" in c[1]]) == 1  # one bounded probe
    fleet.forge.edit(100, 22, tag("directive", "pr-director", "d", "order 22: hold instead", lane="web"))
    (before,) = [r for r in fleet.reasons("c") if r["subject"] == "directive:100:22"]
    calls = len(fleet.forge.calls)
    col.forge_pass()
    col.local_pass()
    probes = [c[1] for c in fleet.forge.calls[calls:] if c[0] == "rest" and "/issues/100/" in c[1]]
    assert len(probes) == 1 and "since=" in probes[0]
    (after,) = [r for r in fleet.reasons("c") if r["subject"] == "directive:100:22"]
    assert after["revision"] != before["revision"]
    # A rotation retires the old predecessor: the reader no longer reads it.
    fleet.forge.boards[101]["open"] = False
    fleet.forge.board(102, created="2026-12-17T00:00:00Z", previous=101)
    fleet.forge.directive(101, 23, "web")
    for _ in range(2):
        col.forge_pass()
    fleet.forge.directive(100, 24, "web")
    fleet.forge.directive(101, 25, "web")
    calls = len(fleet.forge.calls)
    for _ in range(2):
        col.forge_pass()
    col.local_pass()
    got = subjects(fleet, "c")
    assert "directive:101:23" in got and "directive:101:25" in got and "directive:100:24" not in got
    assert not [c for c in fleet.forge.calls[calls:] if c[0] == "rest" and "/issues/100/" in c[1]]


def test_board_reads_stay_in_budget_through_rotation(fleet, monkeypatch):
    monkeypatch.setattr(sources, "PAGE", 2)
    col = fleet.boot()
    fleet.watermark("c", "web", 0)
    fleet.forge.board(100, open_=False)
    for cid in range(1, 8):
        fleet.forge.directive(100, cid, "web")
    fleet.forge.board(101, created="2026-12-16T00:00:00Z", previous=100)
    for cid in range(20, 26):
        fleet.forge.directive(101, cid, "web")
    for _ in range(6):
        before = len(fleet.forge.calls)
        col.forge_pass()
        assert len([c for c in fleet.forge.calls[before:] if c[0] == "rest"]) <= sources.PAGES
    col.local_pass()
    got = [int(s.rsplit(":", 1)[1]) for s in subjects(fleet, "c")]
    assert got == [*range(1, 8), *range(20, 26)]


# --- pull request evidence ----------------------------------------------------


def test_review_threads_past_the_first_page_are_counted_before_publishing(fleet, monkeypatch):
    col = fleet.boot()
    fleet.forge.board(100)
    fleet.forge.pr(7, H)
    fleet.forge.prs[7]["reviewThreads"]["nodes"] = [fleet.forge.thread(i, True) for i in range(100)]
    fleet.forge.threads[7] = [fleet.forge.thread(i) for i in range(100, 230)]
    monkeypatch.setattr(sources, "PAGES", 1)
    col.forge_pass()
    assert "7" not in evidence("pr")  # no false green from the first page
    # The head moves while the pager waits: drop it, start over at the new head, never publish a mix.
    fleet.forge.prs[7]["headRefOid"] = H2
    fleet.forge.prs[7]["commits"]["nodes"][0]["commit"]["oid"] = H2
    col.forge_pass()
    assert "7" not in evidence("pr")
    fleet.clock.sleep(60)  # Retry the interrupted snapshot on the next sweep.
    monkeypatch.setattr(sources, "PAGES", 4)
    col.forge_pass()
    col.forge_pass()
    assert evidence("pr")["7"]["unresolved"] == 130 and evidence("pr")["7"]["head"] == H2


def test_ci_of_another_commit_is_unknown(fleet):
    col = fleet.boot()
    fleet.forge.board(100)
    fleet.forge.pr(7, H)
    fleet.forge.prs[7]["commits"]["nodes"][0]["commit"]["oid"] = H2
    col.forge_pass()
    assert evidence("pr")["7"]["ci"] is None


def test_a_partial_graphql_answer_keeps_the_other_prs(fleet):
    col = fleet.boot()
    with fleet.edit() as d:
        d["assignments"]["o"]["prs"] = [7, 8]
    fleet.forge.board(100)
    fleet.forge.pr(7, H)
    fleet.forge.pr(8, H)
    col.forge_pass()
    fleet.forge.pr(7, H2)
    fleet.forge.pr(8, H2)
    fleet.forge.errors.add(8)
    col.forge_pass()
    ev = evidence("pr")
    assert ev["7"]["head"] == H2 and ev["8"]["head"] == H  # the last good evidence stands


def gh_run(status, body, code):
    def run(args, **kw):
        text = f"HTTP/2.0 {status} OK\r\nContent-Type: application/json\r\n\r\n{json.dumps(body)}"
        return subprocess.CompletedProcess(args, code, stdout=text, stderr="")

    return run


def test_gh_keeps_a_partial_answer_only_when_each_error_names_a_pr():
    partial = {"data": {"repository": {"p7": {"number": 7}, "p8": None}},
               "errors": [{"type": "NOT_FOUND", "path": ["repository", "p8"], "message": "x"}]}
    r = sources.GhForge("x/y", run=gh_run(200, partial, 1)).graphql("q", {})
    assert r.body["data"]["repository"] == {"p7": {"number": 7}, "p8": None}
    broad = {"data": {"repository": None}, "errors": [{"type": "FORBIDDEN", "path": ["repository"]}]}
    for body in (broad, {"errors": [{"message": "x"}]}):
        try:
            sources.GhForge("x/y", run=gh_run(200, body, 1)).graphql("q", {})
        except sources.SourceError:
            continue
        raise AssertionError(body)
    try:
        sources.GhForge("x/y", run=gh_run(200, partial, 1)).rest("repos/x/y/issues")
    except sources.SourceError:
        pass
    else:
        raise AssertionError("a failed REST call is never partial")


def test_tagged_review_acts_reach_the_owner_without_a_pr_state_change(fleet):
    col = fleet.boot()
    fleet.forge.board(100)
    fleet.forge.pr(7, H)
    col.forge_pass()
    col.local_pass()
    assert not codes(fleet, "o", "pr")
    # Unverified acts change nothing: another seat's signoff, a stale head, a role mismatch.
    fleet.forge.post(7, 501, tag("signoff", "pr-owner", "c", head=H))
    fleet.forge.post(7, 502, tag("signoff", "pr-owner", "o", head=H2))
    fleet.forge.post(7, 503, tag("finding", "pr-owner", "ru", head=H))
    col.forge_pass()
    col.local_pass()
    assert evidence("pr")["7"]["acts"] == {}
    assert not codes(fleet, "o", "pr")
    fleet.forge.post(7, 504, tag("signoff", "pr-owner", "o", "LGTM", head=H))
    col.forge_pass()
    col.local_pass()
    assert evidence("pr")["7"]["acts"] == {"signoff": [504, H]}
    (now,) = [r for r in fleet.reasons("o") if r["source"] == "pr"]
    assert now["code"] == "pr-change"
    fleet.forge.post(7, 505, tag("review-release", "pr-owner", "o"))
    fleet.forge.post(7, 506, tag("finding", "pr-reviewer", "o", head=H))  # role mismatch
    col.forge_pass()
    assert evidence("pr")["7"]["acts"] == {"signoff": [504, H], "release": 505}
    # A public tag never manufactures landing authority.
    col.local_pass()
    assert codes(fleet, "o", "landing") == [] and codes(fleet, "o", "review") == []


def test_pr_reads_share_one_budget_and_resume_comment_scans(fleet, monkeypatch):
    monkeypatch.setattr(sources, "PAGE", 2)
    col = fleet.boot()
    with fleet.edit() as d:
        d["assignments"]["o"]["prs"] = [7, 8, 9]
    fleet.forge.board(100)
    for n in (7, 8, 9):
        fleet.forge.pr(n, H)
    for cid in range(600, 607):
        fleet.forge.post(7, cid, tag("finding", "pr-owner", "o", head=H))
    for _ in range(5):
        before = len(fleet.forge.calls)
        col.forge_pass()
        mine = [c for c in fleet.forge.calls[before:] if c[0] == "graphql" or "/issues/7/" in c[1]]
        assert len(mine) <= sources.PAGES
    assert evidence("pr")["7"]["acts"] == {"findings": list(range(600, 607))}
    assert {"8", "9"} <= set(evidence("pr"))


# --- pull request evidence: identity, labels, mergeability, deletions --------


def pr_revision(fleet, seat="o"):
    (r,) = [r for r in fleet.reasons(seat) if r["source"] == "pr"]
    return r["revision"]


def test_a_replaced_review_thread_at_equal_count_is_new_evidence(fleet):
    col = fleet.boot()
    fleet.forge.board(100)
    fleet.forge.pr(7, H)
    t = fleet.forge.thread
    fleet.forge.prs[7]["reviewThreads"]["nodes"] = [t(i, True) for i in range(99)] + [t(99)]
    fleet.forge.threads[7] = [t(i) for i in range(100, 130)]
    for _ in range(2):
        col.forge_pass()
    col.local_pass()
    first = evidence("pr")["7"]
    assert first["unresolved"] == 31
    # One thread on the second page is resolved and a new one opens: the same count, another identity.
    fleet.forge.threads[7][5] = t(105, True)
    fleet.forge.threads[7].append(t(500))
    for _ in range(2):
        col.forge_pass()
    col.local_pass()
    second = evidence("pr")["7"]
    assert second["unresolved"] == 31 and second["threads"] != first["threads"]
    revision = pr_revision(fleet)
    # A resolved thread that moves the page split changes nothing.
    fleet.forge.prs[7]["reviewThreads"]["nodes"].insert(0, t(900, True))
    for _ in range(2):
        col.forge_pass()
    col.local_pass()
    assert evidence("pr")["7"]["threads"] == second["threads"] and pr_revision(fleet) == revision


def test_the_ci_signoff_label_is_evidence_and_a_long_label_list_is_unknown(fleet):
    col = fleet.boot()
    fleet.forge.board(100)
    fleet.forge.pr(7, H)
    col.forge_pass()
    col.local_pass()
    assert evidence("pr")["7"]["ci_signoff"] is False
    assert not codes(fleet, "o", "pr")
    fleet.forge.prs[7]["labels"] = ["lane:web", "ci-signoff"]
    col.forge_pass()
    col.local_pass()
    assert evidence("pr")["7"]["ci_signoff"] is True and pr_revision(fleet)
    fleet.forge.prs[7]["labels"] = [f"x{i}" for i in range(101)]  # the label is past the first page, or absent
    col.forge_pass()
    assert evidence("pr")["7"]["ci_signoff"] is None


def test_transient_unknown_mergeability_keeps_the_last_known_value_at_the_same_head(fleet):
    col = fleet.boot()
    fleet.forge.board(100)
    fleet.forge.pr(7, H)
    col.forge_pass()
    col.local_pass()
    assert not codes(fleet, "o", "pr")
    for value in ("UNKNOWN", "MERGEABLE", "UNKNOWN"):
        fleet.forge.prs[7]["mergeable"] = value
        col.forge_pass()
        col.local_pass()
        assert evidence("pr")["7"]["mergeable"] == "MERGEABLE" and not codes(fleet, "o", "pr")
    fleet.forge.prs[7]["mergeable"] = "CONFLICTING"
    col.forge_pass()
    fleet.forge.prs[7]["mergeable"] = "UNKNOWN"
    col.forge_pass()
    assert evidence("pr")["7"]["mergeable"] == "CONFLICTING"
    # A new head has no known value yet: UNKNOWN stands, and the old head's value never carries over.
    fleet.forge.pr(7, H2)
    fleet.forge.prs[7]["mergeable"] = "UNKNOWN"
    col.forge_pass()
    assert evidence("pr")["7"]["mergeable"] == "UNKNOWN"


def test_a_partial_pr_record_keeps_good_evidence_and_is_retried_first(fleet, monkeypatch):
    monkeypatch.setattr(sources, "PAGE", 2)
    col = fleet.boot()
    with fleet.edit() as d:
        d["assignments"]["o"]["prs"] = [7, 8, 9, 10]
    fleet.forge.board(100)
    for n in (7, 8, 9, 10):
        fleet.forge.pr(n, H)
    col.forge_pass()
    good = evidence("pr")["9"]
    real = fleet.forge.prs[9]
    fleet.forge.prs[9] = dict(number=9, headRefOid=H2)  # an answer with only the matching number and a head
    fleet.forge.calls.clear()
    col.forge_pass()
    assert evidence("pr")["9"] == good
    with store.locked() as data, store.database(data, write=False) as db:
        assert store.cursor(db, "pr")["retry"] == ["9"]
        assert store.health(db, "pr-records")["failing"] is not None
    fleet.clock.sleep(5)
    fleet.forge.prs[9] = dict(real, headRefOid=H2)
    fleet.forge.prs[9]["commits"] = {"nodes": [{"commit": {"oid": H2, "statusCheckRollup": {"state": "SUCCESS"}}}]}
    fleet.forge.calls.clear()
    col.forge_pass()
    assert evidence("pr")["9"]["head"] == H2
    # The retried PR leads the next base page, ahead of the rotation.
    first = next(c for c in fleet.forge.calls if c[0] == "graphql")
    assert first == ("graphql", 2)


def test_a_deleted_signoff_leaves_the_evidence(fleet):
    col = fleet.boot()
    fleet.forge.board(100)
    fleet.forge.pr(7, H)
    fleet.forge.post(7, 700, "plain prose")
    fleet.forge.post(7, 701, tag("signoff", "pr-owner", "o", "LGTM", head=H, **{"seat-lane": "web"}))
    col.forge_pass()
    assert evidence("pr")["7"]["acts"] == {"signoff": [701, H]}
    fleet.forge.delete(7, 701)
    col.forge_pass()
    assert evidence("pr")["7"]["acts"] == {}
    # A deletion hidden by a new comment at an equal count is found on the next read.
    fleet.forge.post(7, 702, tag("signoff", "pr-owner", "o", "LGTM", head=H))
    col.forge_pass()
    assert evidence("pr")["7"]["acts"] == {"signoff": [702, H]}
    fleet.forge.delete(7, 702)
    fleet.forge.post(7, 703, "more prose")
    for _ in range(2):
        col.forge_pass()
    assert evidence("pr")["7"]["acts"] == {}


def test_a_short_full_rescan_keeps_the_last_good_acts_and_reports_a_gap(fleet, monkeypatch):
    monkeypatch.setattr(sources, "RECONCILE", 1)
    col = fleet.boot()
    fleet.forge.board(100)
    fleet.forge.pr(7, H)
    fleet.forge.post(7, 41, tag("finding", "pr-owner", "o", "1. a defect", head=H))
    fleet.forge.review(7, 51, tag("hold", "pr-implementer", "i", head=H))
    col.forge_pass()
    good = evidence("pr")["7"]
    assert good["acts"] == {"findings": [41], "holds": ["i"]}
    real = fleet.forge.rest
    for channel in ("/issues/7/comments", "/pulls/7/reviews"):
        # GitHub answers 200 with an empty page while GraphQL still counts the row: the wire form `gh api` reads.
        def empty(path, channel=channel):
            if channel in path:
                return sources.GhForge("example/example", run=gh_run(200, [], 0)).rest(path)
            return real(path)

        monkeypatch.setattr(fleet.forge, "rest", empty)
        col.out = io.StringIO()
        for _ in range(2):
            fleet.clock.sleep(5)
            col.forge_pass()
        assert evidence("pr")["7"] == good, channel
        assert "WATCH-GAP|pr-records|incomplete PR evidence" in col.out.getvalue()
        with store.locked() as data, store.database(data, write=False) as db:
            assert store.cursor(db, "pr")["retry"] == ["7"]
        monkeypatch.setattr(fleet.forge, "rest", real)
        col.out = io.StringIO()
        fleet.clock.sleep(600)
        for _ in range(2):
            col.forge_pass()
        assert evidence("pr")["7"]["acts"] == good["acts"]
        assert "WATCH-RESTORED|pr-records" in col.out.getvalue()


def test_an_edited_tag_is_reconciled_in_the_background(fleet, monkeypatch):
    monkeypatch.setattr(sources, "RECONCILE", 2)
    col = fleet.boot()
    fleet.forge.board(100)
    fleet.forge.pr(7, H)
    fleet.forge.post(7, 701, tag("signoff", "pr-owner", "o", "LGTM", head=H))
    col.forge_pass()
    assert evidence("pr")["7"]["acts"] == {"signoff": [701, H]}
    fleet.forge.edit(7, 701, "withdrawn")  # the same count and newest ID
    col.forge_pass()
    assert evidence("pr")["7"]["acts"] == {"signoff": [701, H]}
    for _ in range(3):
        col.forge_pass()
    assert evidence("pr")["7"]["acts"] == {}


def test_a_background_rescan_never_holds_back_new_base_evidence(fleet, monkeypatch):
    monkeypatch.setattr(sources, "RECONCILE", 1)
    monkeypatch.setattr(sources, "PAGE", 2)
    monkeypatch.setattr(sources, "PAGES", 2)
    col = fleet.boot()
    fleet.forge.board(100)
    fleet.forge.pr(7, H)
    for cid in range(700, 709):
        fleet.forge.post(7, cid, "prose")
    for _ in range(6):
        before = len(fleet.forge.calls)
        col.forge_pass()
        assert len([c for c in fleet.forge.calls[before:] if c[0] == "graphql" or "/7/" in c[1]]) <= sources.PAGES
    fleet.forge.prs[7]["commits"]["nodes"][0]["commit"]["statusCheckRollup"] = {"state": "FAILURE"}
    col.forge_pass()  # a rescan of five pages is due, but the base page publishes at once
    assert evidence("pr")["7"]["ci"] == "FAILURE"


def test_tagged_acts_in_pr_reviews_count_in_time_order(fleet):
    col = fleet.boot()
    fleet.forge.board(100)
    fleet.forge.pr(7, H)
    fleet.forge.post(7, 900, tag("signoff", "pr-owner", "o", "LGTM", head=H))
    fleet.forge.review(7, 50, tag("finding", "pr-owner", "o", "1. a defect", head=H), state="CHANGES_REQUESTED")
    col.forge_pass()
    # The review is newer than the signoff although its ID is smaller: it voids the signoff.
    assert evidence("pr")["7"]["acts"] == {"findings": [50]}
    fleet.forge.post(7, 901, tag("finding-ack", "pr-owner", "o", ids="50", head=H))
    col.forge_pass()
    assert evidence("pr")["7"]["acts"] == {}


def test_a_coordinator_release_wakes_the_owner_without_landing_authority(fleet):
    col = fleet.boot()
    fleet.forge.board(100)
    fleet.forge.pr(7, H)
    fleet.forge.post(7, 800, tag("review-claim", "pr-owner", "o", **{"seat-lane": "web"}))
    col.forge_pass()
    col.local_pass()
    assert evidence("pr")["7"]["acts"] == {"claims": ["o"]}
    before = pr_revision(fleet)
    fleet.forge.post(7, 801, tag("review-release", "pr-coordinator", "c", "owner gone", **{"for": "o"}))
    col.forge_pass()
    col.local_pass()
    assert evidence("pr")["7"]["acts"] == {"release": 801}
    assert pr_revision(fleet) != before
    assert codes(fleet, "o", "landing") == [] and codes(fleet, "o", "review") == []


def test_the_act_fold_matches_board_core():
    import board_core

    data = {"seats": {s: {"skill": k} for s, k in [("o", "pr-owner"), ("c", "pr-coordinator"), ("i", "pr-implementer")]},
            "history": {}}
    script = [
        ("review-claim", "pr-owner", "o", {}),
        ("finding", "pr-owner", "o", dict(head=H)),
        ("finding", "pr-owner", "o", dict(head=H)),
        ("hold", "pr-implementer", "i", {}),
        ("finding-ack", "pr-implementer", "i", dict(ids="2", head=H)),
        ("hold-clear", "pr-implementer", "i", dict(head=H)),
        ("signoff", "pr-owner", "o", dict(head=H)),
        ("review-release", "pr-owner", "o", {}),
        ("review-claim", "pr-coordinator", "c", {}),
        ("review-release", "pr-coordinator", "c", {}),
        ("signoff", "pr-owner", "o", dict(head=H)),
    ]
    for cut in range(1, len(script) + 1):
        state = sources.empty_review()
        acts = []
        for i, (action, skill, agent, fields) in enumerate(script[:cut], 1):
            body = tag(action, skill, agent, **fields)
            act = sources.pr_act(dict(id=i, at=f"t{i:02d}", body=body), data)
            sources.fold(state, act)
            acts.append(dict(id=i, at=act[0], action=action, fields=dict(fields, agent=agent, skill=skill), agent=agent, lines=[]))
        want = board_core.pr_review(acts, H)
        got = sources.review_state(state, H, "o")
        assert sorted(state["claims"]) == want["claims"] and sorted(state["holds"]) == want["holds"], cut
        assert got.get("findings", []) == want["findings"], cut
        assert ("signoff" in got) == want["signed_off"], cut


def test_pr_act_follows_the_reader_quarantine_rules():
    data = {"seats": {"o": {"skill": "pr-owner"}}, "history": {"hist-x": {}}}
    row = lambda body: dict(id=1, at="t", body=body)  # noqa: E731
    assert sources.pr_act(row(tag("signoff", "pr-owner", "o", head=H)), data)[-1] is True
    assert sources.pr_act(row(tag("signoff", "pr-reviewer", "o", head=H)), data) is None  # role mismatch
    assert sources.pr_act(row(tag("signoff", "pr-owner", "ghost", head=H)), data) is None  # unknown seat
    assert sources.pr_act(row(tag("review-release", "pr-owner", "o", **{"for": "nobody"})), data) is None
    assert sources.pr_act(row(tag("review-release", "pr-owner", "o", **{"for": "hist-x"})), data)[6] == "hist-x"
    assert sources.pr_act(row("see <!-- @aos action=signoff skill=pr-owner agent=o v=2 --> inline"), data) is None
    legacy = sources.pr_act(row("<!-- @aos action=finding agent=bot head=x -->\nbody\nbot"), data)
    assert legacy[2] == "finding" and legacy[-1] is False  # a v1 act counts, but never as authority


def test_edited_directive_loses_authority_without_clearing_unread_work(fleet):
    col = fleet.boot()
    fleet.watermark("c", "web", 5)
    fleet.forge.board(100)
    fleet.forge.directive(100, 11, "web")
    fleet.forge.directive(100, 12, "web")
    col.forge_pass()
    col.local_pass()
    assert subjects(fleet, "c") == ["directive:100:11", "directive:100:12"]
    fleet.forge.edit(100, 11, None)  # A partial record is not a withdrawal.
    col.forge_pass()
    col.local_pass()
    assert subjects(fleet, "c") == ["directive:100:11", "directive:100:12"]
    fleet.clock.sleep(60)  # Respect the failed page retry deadline.
    fleet.forge.edit(100, 11, tag("directive", "pr-director", "nonexistent", lane="web"))
    col.forge_pass()
    col.local_pass()
    assert subjects(fleet, "c") == ["directive:100:12"]
    fleet.forge.edit(100, 12, "withdrawn")
    col.forge_pass()
    col.local_pass()
    assert not subjects(fleet, "c")


def test_switch_read_after_pr_reassignment_keeps_baseline_for_collector(fleet):
    col = fleet.boot()
    fleet.enable("o")
    fleet.forge.pr(7, H, ci="FAILURE")
    col.forge_pass()
    col.local_pass()
    assert subjects(fleet, "o", "pr")
    with fleet.edit() as d:
        d["assignments"]["o"]["prs"] = []
    assert fleet.cli(None, "switch")[0] == 0
    with store.locked() as data, store.database(data, write=False) as db:
        assert "7" in store.flag(db, "pr-baselines")


def test_short_scans_cannot_starve_later_prs(fleet, monkeypatch):
    col = fleet.boot()
    with fleet.edit() as d:
        d["assignments"]["o"]["prs"] = [7, 8, 9, 10]
    for n in (7, 8, 9, 10):
        fleet.forge.pr(n, H)
        fleet.forge.post(n, 41 + n, tag("finding", "pr-owner", "o", head=H))
    rest = fleet.forge.rest

    def short(path):
        if any(f"/{n}/comments" in path for n in (7, 8, 9)):
            return sources.Response(200, {}, [], 2)
        return rest(path)

    monkeypatch.setattr(fleet.forge, "rest", short)
    for _ in range(2):
        col.forge_pass()
        fleet.clock.sleep(60)
    assert evidence("pr")["10"]["acts"]["findings"] == [51]
