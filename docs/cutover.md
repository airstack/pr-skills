# Rehearse a 0.8.5 consumer cutover

This candidate pairs the [role guides](../skills/) with the runtime for a disposable rehearsal.
Its local lock uses a fixture tag. It cannot establish release provenance.
Install in a consumer only from a published upstream release after checking
the [remaining integration work](implementation.md).

The real cutover follows the [v0.9.0 upgrade](../migrations/v0.9.0/README.md).
It is a hard cutover from v0.8.5 only. The old fleet is paused, backed up and
fenced, and its state is not imported. Only a consumer on v0.8.5 needs it.
The release candidates have no migration path. Test a fresh candidate install
with the [install guide](../skills/pr-protocol/setup/install.md).

## Check a candidate

Run from the release checkout with its locked development environment.
Use the actual target revision for the static check, including in repositories
that land on a development branch.

```sh
.venv/bin/python scripts/check-consumer.py /path/to/checkout --ref origin/develop

scratch=$(mktemp -d)
export AOS_RUNTIME_CACHE="$scratch/cache"
.venv/bin/python scripts/candidate.py "$scratch/repo"
git init -q "$scratch/repo"
.venv/bin/python scripts/package.py verify "$scratch/repo"
.venv/bin/python scripts/package.py prepare "$scratch/repo"
(
    cd "$scratch/repo"
    .aos-pr-skills/aos --operator setup doctor
    .aos-pr-skills/aos --operator protocol pr-merger
)
.venv/bin/python scripts/rehearse.py --upstream .
```

The static check reads committed files using Git. It never runs a consumer
script or contacts a provider. It checks review pages, landing settings
and tracked executable paths. It assumes no extra gate IDs from a signoff.
A runner whose gates all come from signoffs needs a separate preview with
an actual signoff. Check the [gate manifest](review.md) against the runner,
the target revision, and the commands owners actually request. Missing
approval or a missing manifest leaves the head unverified.

## Decide whether to switch

1. Run the local package checks and all six [rehearsal stages](migration.md).
   Verify model choices in a private fixture with the consumer's own policy
   and local inventory. Check a routed role and a missing route in each harness.
2. Inventory a consistent stopped backup, including the configured state
   location, linked writers, mailbox, board, queue, pauses and external work.
   Verify actual receivers separately. A stored seat count does not prove liveness.
3. If inventory reports unsupported state, the fence refuses and 0.8.5 stays
   authoritative. Resolve outstanding reviews, messages and grants with the
   original tools. Preserve a private archive. Never remove rows or drop
   sidecars just to pass inventory. The cutover does not import the fleet, but
   the fence still requires settled work.
4. Rehearse the real transition in isolation with `scripts/rehearse.py`. It
   covers the fence, the installation and rollback of both the distribution
   and the paused store. Confirm old writers refuse before and after the
   install and that `git status` shows no residue after rollback. Rollback never
   restarts automation. A detached conversion alone cannot establish this.
   Importing the fleet (promotion) is a separate, optional step.
5. With approval, verify one real delegated child, one wake into a model turn,
   timeout and manual fallback, and one supervised landing against the intended
   target. Keep the fallback available until those checks pass. The current
   automated checks use offline substitutes for the forge and harnesses.

## Recent upstream reports

The review covers issues filed around the 0.8 rollout through
[#305](https://github.com/airstack/pr-skills/issues/305), with selected older
reports for the same paths. Numbers refer to [pr-skills issues](https://github.com/airstack/pr-skills/issues).
The evidence below applies to this branch. Upstream issue status is separate.

| Reports | What the candidate covers | Evidence or outstanding difference |
| --- | --- | --- |
| 305 | Promote the same build owner before releasing the assignment. Preserve the roster and all attestations. | [Build to landing](../tests/integration/test_review_cutover.py). A different logical owner still needs a new plan. |
| 301, 303 | Validate reviewer independence before the read. Allow the same reader to clear every recorded blocker after a body-only fix. | [Review cases](../tests/integration/test_review_cutover.py). A shared execution still cannot attest. |
| 284, 302, 304 | Preserve plans across cosmetic edits. Report policy drift in the queue. Only the root can carry a verified signoff across equivalent prose. | [Recovery procedure](review-cutover.md). Tests advance the target while keeping the merge base. |
| 246, 265, 270 | Enforce findings-only roles, expose current classification and avoid repeat requests. | [Review tests](../tests/integration/test_review_landing.py). Classification stays with the root. Delegation remains open. |
| 295, 298, 289 | Fold related issues, bind follow-ups after verified closure and ask the scoped ruler for advice. | [Assignment cases](../tests/integration/test_scheduler.py) |
| 274, 290, 234, 214, 232 | Direct supervisors retire their own children. Inventory distinguishes holds, lost and retired receivers. | [Seat recovery](seat-cutover.md). No bulk retirement or direct v0.5 import. |
| 291, 202 | Check worktree isolation including nested dependency links and Git directories outside the main checkout. | [Workspace checks](../tests/integration/test_workspace.py) |
| 262, 263, 264, 266 | Deliver local orders and review changes, extend offers to five minutes and run the independent alarm without a seat. | [Wake tests and limits](wake-cutover.md). Offer duration is separate from the merger lease. |
| 279, 196, 245 | Check delegated placement, stop on a draft and distinguish manual CI from a stale branch. | [Supervisor procedure](../skills/pr-protocol/landing.md), [workflow](../tests/integration/test_landing_run.py) and [policy](../tests/integration/test_landing_policy.py). T3 settlement still needs live confirmation. |
| 236, 215 | Use trusted target settings for CI. Enforce post and update controls inside board operations. | A shell override cannot relax landing policy. Check the target configuration before retrying. |
| 250, 268 | Represent a legacy header pause as a named control in detached conversion. | [Migration scope](migration.md). Resolve unsupported sidecars in the original installation before promotion. |
| 251, 252, 267 | Resolve model roles and aliases without provider discovery, retain harness JSON and summarize setup in text. | [Runtime checks](../tests/integration/test_runtime.py). Context consumption in a live director session remains unmeasured. |
| 212, 220 | Diagnose telemetry adapter permissions and repair only verified targets by explicit operator action. | [Installed candidate](../tests/installation/test_candidate.py) |
| 239, 249, 294 | Exercise the checkout launcher, stopped upgrade and optional observations. | [Migration](migration.md) and [telemetry](telemetry.md). The 0.8 observation patch is specific to the older distribution. |

## Try repository instructions after landing

In the scratch checkout, copy [the example](../examples/version-intents/)
to `.aos-pr-skills/plugins/example/version-intents/`. Register it in
`.aos-pr-skills/config/pr-skills.json` with the following content.

```json
{"schema":1,"aos":{"path":"runtime"},"plugins":["plugins/example/version-intents"]}
```

Review the selection with `aos --operator setup check`. An empty fixture
also reports absent enrollment and model configuration. Approve the
reviewed selection with `aos --operator setup activate DIGEST`. Inspect
`aos --operator setup explain pr.landing.run`. The hook suggests
`aos release version pending --commit SHA` after a verified merge.
The command reads changesets from the named local commit. Replaying the
receipt repeats the guidance without another merge. Versioning stays
outside the shared merger instructions.
