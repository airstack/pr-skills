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
    body = "<!-- @aos action=directive lane=web skill=pr-director agent=bot[web|abc]@box -->\norder\nbot[web|abc]@box"
    fleet.forge.post(100, 11, body)
    before = aos_state.path().read_bytes()
    col.forge_pass()
    assert aos_state.path().read_bytes() == before
    col.local_pass()
    assert subjects(fleet, "c") == ["directive:100:11"]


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
    fleet.forge.prs[7]["reviewThreads"]["nodes"] = [dict(isResolved=True)] * 100
    fleet.forge.threads[7] = [dict(isResolved=False)] * 130
    monkeypatch.setattr(sources, "PAGES", 1)
    col.forge_pass()
    assert "7" not in evidence("pr")  # no false green from the first page
    # The head moves while the pager waits: drop it, start over at the new head, never publish a mix.
    fleet.forge.prs[7]["headRefOid"] = H2
    fleet.forge.prs[7]["commits"]["nodes"][0]["commit"]["oid"] = H2
    col.forge_pass()
    assert "7" not in evidence("pr")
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
    (first,) = [r for r in fleet.reasons("o") if r["source"] == "pr"]
    # Unverified acts change nothing: another seat's signoff, a stale head, a role mismatch.
    fleet.forge.post(7, 501, tag("signoff", "pr-owner", "c", head=H))
    fleet.forge.post(7, 502, tag("signoff", "pr-owner", "o", head=H2))
    fleet.forge.post(7, 503, tag("finding", "pr-owner", "ru", head=H))
    col.forge_pass()
    col.local_pass()
    assert evidence("pr")["7"]["acts"] == {}
    assert [r["revision"] for r in fleet.reasons("o") if r["source"] == "pr"] == [first["revision"]]
    fleet.forge.post(7, 504, tag("signoff", "pr-owner", "o", "LGTM", head=H))
    col.forge_pass()
    col.local_pass()
    assert evidence("pr")["7"]["acts"] == {"signoff": [504, 1, H]}
    (now,) = [r for r in fleet.reasons("o") if r["source"] == "pr"]
    assert now["revision"] != first["revision"]
    fleet.forge.post(7, 505, tag("review-release", "pr-owner", "o"))
    fleet.forge.post(7, 506, tag("finding", "pr-reviewer", "o", head=H))  # role mismatch
    col.forge_pass()
    assert set(evidence("pr")["7"]["acts"]) == {"signoff", "review-release"}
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
    assert evidence("pr")["7"]["acts"] == {"finding": [606, 7, H]}
    assert {"8", "9"} <= set(evidence("pr"))
