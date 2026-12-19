# Coordinate with the board

Use `{{AOS_CLI}}` from the checkout root for `aos`. Follow the [shared rules](protocol.md).
A standalone owner needs no board. The board records plans, responsibility and rulings. It grants no permission.

## Select the board

- Run `aos board init` once to create and select the dedicated scoped board issue.
- In another clone, run `aos board setup <issue>` with that issue. Never reuse a legacy board issue.

## Plan and assign

- Plan work before a branch exists with `aos board plan <issue>... --lane <lane> --priority <n>`.
  Add `--depends <pr>` for each prerequisite PR. Use `aos board group <issue>...` for issues that belong in one PR.
- Each assignment takes one scope: `--fleet`, `--lane <lane>`, `--pr <pr>` or repeated `--issue <issue>`.
- Assign with `aos board assign --issue <issue> --owner <alias>`. The progress deadline defaults to one hour from now.
  For a different deadline, add `--until HH:MMZ` for the next occurrence in UTC.
  Add `--role <role>` for a role other than owner.
- Reassign with `aos board handoff` and the same flags. Release with `aos board release --pr <pr>`.
  Check overlapping edits and unpublished work with the previous assignee.
- Set order with `aos board priority <n> --pr <pr>`. Zero is highest.
- Defer with `aos board defer --pr <pr> --depends <pr> --until <time>`. AOS reconsiders at either trigger.
- Record a question with `aos board ruling <topic> --pr <pr> --owner <alias> --default <code> --until <time>`.
  The owner answers with the same command and `--decision <code>`. Silence leaves the default in effect.

## Watch the scope

1. Run `aos report --lane <lane>` or `aos report --fleet`. Urgent and stalled work comes first.
2. Follow each `Next` line. Run the printed continuation for omitted items.
3. Use `aos board reviews` for review openings and readers. Use `aos board landing` for landing order.
4. If delegated results are your only wait and the harness will notify you, end the turn.
   Otherwise, when waiting for a board decision, run `aos watch --lane <lane>` or `aos watch --fleet` in the background and end the turn.

A report or watch never starts a reader or CI. Start participants yourself as the report recommends.

## Hold, pause and drain

- Hold one scope with `aos board hold --pr <pr> --until <time> --condition <code>`.
  Pause a lane or the fleet with `aos board pause --fleet --condition <code>`. Add `--user` when the user asked for it.
- Every hold and pause has a review time. Expiry prompts review. It never resumes work.
- Drain with `aos board drain --fleet --until <time>`. Admission stops now. Running work and eligible landings finish until the cutoff.
- Resume with `aos board resume --fleet --reason "<reason>"` only after the setter or user confirms the condition.
  AOS does not confirm that each process received it. Check `aos report --fleet` afterwards.
- Never resume, override or work around a user hold or pause without the user's confirmation.
