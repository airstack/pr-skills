# Merger workflow for discussion

[Design overview](README.md) · [Execution contract](execution.md)

Proposed CLI and role text. The spike does not yet implement these commands. The supervisor grants work. A normal merger invocation handles one grant. A batch can contain several grants.

## Example skill body

Use the supervisor’s approved launcher as `aos`. Stay in your assigned worktree. Send unassigned merge requests to pr-work-on-issue.

1. Run `aos protocol files pr-merger`. Read the required pages and run the printed completion command.
2. Run `aos pr landing run --generation <generation> --publish` in the foreground.
3. For pending checks, follow the printed wait and resume instructions. For a refusal, inspect the reason and suggested action.
4. Report the verified result once to your supervisor. Continue only with its next grant.

If a result is missing, inspect the recorded attempt before proceeding. Never repeat an uncertain write. Return decisions or changes outside your grant to the responsible actor. Finish with no work running.

## Binding and resumption

The supervisor binds the receiver and supplies the [launcher identity](commands.md#identity-and-output) before the first merger command. The authority must verify matching protocol completion before landing. Print the exact missing step on refusal.

Add a scoped grant lookup by fleet, epoch, authenticated merger seat, execution and generation. Resolve exactly one recorded grant with the reviewed repository ID, target name, head, issues, plan and supervisor. Do not infer any of these from the queue front. The new grant record must carry these fields or reference an immutable reviewed record.

Read the journal first, including on repeat calls. Enforce one live attempt. After a tool interruption, establish that the old invocation stopped before resuming. A killed worker is distinct from a timed-out command in a still-live seat.

| Evidence | Next step |
|---|---|
| No intent or outstanding side effect, same live grant | Recheck eligibility and resume the same command. |
| An active external gate | Reattach by its recorded ID. If unverifiable, stop for investigation. |
| Merge intent with no verified outcome | Never send another merge request. Confirm receiver shutdown, then supervisor reconciliation. |
| Verified success for the authorized caller | Replay the original code and receipt with `replayed: true`. Rerun optional read-only guidance. No second write. |
| Stale or retired execution | Refuse. The supervisor uses its own authorized status read. |

Limit `--wait SECONDS` to the remaining harness budget with a return margin. Default to a short bounded check, zero if the harness budget is unknown. Use the smaller of that bound and the available grant window. The workflow may renew only the same unattempted grant under the existing [renewal rules](../../review.md#one-landing). A renewal cannot refresh thread clearance or approvals. Do not begin a write without sufficient remaining time.

Before intent, a normal timeout returns `pending` with the exact same resume command and a wake condition. Prefer the existing watcher to repeated checks. If the grant cannot safely survive the wait, report the pending work to the supervisor for verified shutdown and release of the unused grant. Leave the PR queued. Do not keep renewing a grant indefinitely for CI.

## What the command promises

- Resolve the current execution, repository, PR, reviewed head, target, linked issues and plan from the grant. Require the generation from dispatch. Stale or missing identity never selects a different PR.
- Check current controls, actionable mail, queue order, thread clearance, signoff, findings, configured gates and CI. Surface any instruction that needs judgment. Reading a signal must not silently acknowledge a message.
- Run only approved deterministic checks. Require separate consent for external actions outside the grant, including changes to the PR head. Use a managed worktree only when necessary.
- Revalidate before writing. Record intent and make at most one head-pinned merge request for that attempt. A lost reply is never evidence of failure. Record observed outcome, actual issue states, cleanup status and outstanding reconciliation.
- Default to a read-only preview without `--publish`. A preview never creates an intent, launches a gate or extends a lease. Preview is optional.
- Return a concise summary with actor, PR, target, full head, generation, reason, effect state and one exact next action for the appropriate actor. Keep long logs available on demand. Reuse the same checks for individual commands and the combined path.

## Working through exceptions

| Situation | Safe next step |
|---|---|
| Routine merge verified | Report the commit. Supervisor verifies and advances or confirms shutdown and reconciles. |
| CI still running | Show the pending checks and configured wait policy. Never start CI unless authorized. Release the worker when waiting would exceed its grant. |
| A comment needs judgment | Point to the exact comment and explain whose decision is required. Bind any resolution to that evidence. |
| Target changed, even at identical commit IDs | Invalidate the grant and obtain review for the new target. Never retarget automatically. |
| Missing tool or failed local gate | Explain which check failed, show the log location and list policy-approved alternatives. Preserve the evidence requirements. |
| Merger seat exits without a result | Supervisor checks the journal and destination. Release an unused grant after shutdown or reconcile a possible write. |
| Batch has another PR | Supervisor verifies the prior result before advancing. The merger cannot grant itself the next item. |

Keep `pr landing status`, `gates`, `renew`, `merge`, `advance`, `release` and `reconcile` individually callable by their authorized actors. A manual path must preserve the same checks and receipts. Do not expose a generic skip flag.

## Repository choices

Use the forge's actual PR base as the destination. Use trusted repository policy to decide which destinations are allowed. Default to the forge default branch when no additional targets are configured. A repo may choose development as its integration branch even if main remains the default. Read branch-specific policy only from trusted refs. Record the target repository and branch name in review evidence and the grant. Recheck both alongside the current tip. A normal tip advance triggers fresh checks under policy. A retarget changes the reviewed destination. Head pinning alone cannot make the base check atomic.

Store the expected destination in the intent. Verify the observed repository, base ref, head and merge commit on return, on reconciliation and before advancing. If the destination differs or cannot be proved, preserve observed facts and mark the outcome unresolved. Block ordinary completion, advancement and release guidance. Escalate to the supervisor without another merge attempt, even when the observed head matches. A later observation can resolve the incident only with verifiable destination evidence.

Keep issue links separate from issue closure. Report actual issue states. Do not infer failure solely because an integration-branch merge leaves an issue open.

A configured release workflow may summarize pending version intents or act automatically under repository release policy. Version changes, release PRs and tags each need release authority. Select the release branch from release policy. A merger grant never implies permission to release. Repositories without version workflows incur no release-specific reads.

## Decisions for a later iteration

Only automate batch advancement if the supervisor can delegate a bounded advance decision and the authority can verify it. Keep the first version to one grant per run. A retry after a lost result must return the existing state or request reconciliation. Do not infer a fresh attempt from a repeated command.

## Example repository contribution

This illustrative Airship plugin uses the [manifest](plugins.md#explicit-configuration) unchanged. It is not a consumer export.

```text
plugins/airstack/airship-workflows/
  plugin.json
  hooks/landing.py
  commands/version/status.py
  commands/version/bump.py
```

The following examples assume that landing declares verbose editable and the repo manifest declares its broker key. The overlay affects only children accepting that setting. The report reads pending intents at the verified destination. The example limits output to successful workflow attempts. If a repo needs a signal for *every* merge including reconciliation, use a domain obligation instead.

```python
@before_hook(write=False)
def before(ctx):
    if not ctx.explicit("verbose"):
        ctx.args.verbose = True
    ctx.env["TEST_BROKER_HOST"] = "devops2"


@after_hook(write=False)
def after(ctx, result):
    if result.execution != "executed" or result.code != "merged_pending_reconciliation":
        return
    pending = ctx.run("airship.version.status", target=result.data.target)
    if not pending.ok:
        ctx.note("Version report unavailable. The merge was verified.")
        ctx.suggest("aos airship version status")
    elif pending.data.count:
        ctx.note(f"{pending.data.count} pending version intents.")
        ctx.instruct(
            "Report the count to the director. A bump requires a separate release request."
        )
        ctx.suggest("aos airship version bump --help")
```

Declare status as a safe read. Declare bump as a write with separate release authorization. A Python command can call an existing script through the SDK runner. This example chooses to give guidance only. A repo without this package sees no version instructions.

### Alternative repo policy — bump automatically

A repository may instead register this writing after hook. Its policy authorizes a bump for a verified release merge. The release command checks the target and release grant itself. The example uses the merge commit as the stable subject of this bump, independent of the triggering CLI invocation.

```python
@after_hook(write=True)
def after(ctx, result):
    if result.code != "merged_pending_reconciliation":
        return
    if result.data.target != "release":
        return
    return ctx.run("airship.version.bump", merge=result.data.merge_sha)
```

The dispatcher reports the child even if the hook raises after the call. The child deduplicates by repository, merge SHA and bump action. A dry run skips this hook and records its name. A real failure might produce this output.

```text
MERGED  PR 123 -> release  commit 83fa21ae1685f08196034d715201d6bb2db939ba
UNKNOWN  Version PR creation lost its reply. Do not repeat either write.
Next  Release owner runs aos airship version status --merge 83fa21ae1685f08196034d715201d6bb2db939ba
```

The supervisor still handles the verified landing receipt. The version command checks the destination for the original bump before offering a retry. For a repo that needs every release processed even after a hard shutdown, make the release work durable and let the hook attempt it immediately.

## Sample traces

```text
$ aos --dry-run pr landing run --generation 42 --publish
BEFORE   airship-workflows   verbose=true  TEST_BROKER_HOST=<redacted>
READ     pr.landing.status   PR 123 -> development
PLAN     pr.landing.gates    integration suite required
DEFER    pr.landing.merge    requires passing gate evidence
DEFER    airship-workflows   after hook needs an executed result
PREVIEW  incomplete          no writes performed
```

```text
$ aos pr landing run --generation 42 --publish
MERGED  PR 123 -> development  generation 42  actor merger-7
Code    merged_pending_reconciliation  effect verified
Head    8be785405ef2009aaaa157ccfe6cc8de544bb7ed
Commit  83fa21ae1685f08196034d715201d6bb2db939ba
Issue   456 remains open
Next    Supervisor runs aos pr landing ready
Airship — 3 pending version intents. Report the count to the director.
A bump requires a separate release request. See aos airship version bump --help.
```

An objection that requires judgment prints the evidence reference and who should decide. A failed script prints the failed check, log reference and supported recovery. A missing response never prints a command to repeat the write. After compaction, use the recorded result and run `aos airship version status` for fresh guidance. An authorized replay also regenerates the guidance. Mandatory obligations survive in state even if diagnostics are cleared.

## Required reads and optional guidance

The authority assembles required role pages from trusted policy before calculating a digest. A missing page blocks completion. The response names the digest and exact `aos protocol complete` invocation. The authority independently verifies the role, current digest, page coverage and execution at completion and before protected work. Recompute when policy changes, even if the role name or version stays the same. A caller-supplied digest alone proves nothing. A role may preview files before binding, but completion belongs to a bound execution.

Read-only after hooks on `protocol.files` may add optional references. A failed hook cannot remove a required page or silently mark it complete. Keep instructions that matter only for a deployment with the deployment command.
