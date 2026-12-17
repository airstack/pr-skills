# Coordinate lanes

Run `.aos-pr-skills/aos` for `aos`. Follow the [shared write procedure](protocol.md#write-and-finish).

## Give and receive orders

1. The director checks `aos board show --plan` against the current goal and repository.
   If multiple boards exist or identity cannot be verified, resolve that before publishing.
   Confirm absence independently before opening a new board.
   If the plan is missing, run `aos board plan <board> --expect <version> --intent <id> --file <plan.md> --publish`.
2. Publish one public directive with
   `aos board directive --repo <repo> --lane <lane> --intent <id> --body-file <file> --publish`.
   Include scope, dependencies, priority, capacity and the stopping condition.
   Use `--lane all` only for the currently bound lanes. Brief later arrivals separately.
3. Coordinators check `aos board orders` in comment order. Run `aos board read <order> --ack` for each verified directive.
   Repeat until no unread items remain. An edited or unverified comment cannot authorize a change.
   Ask the director for a fresh directive when the scope changes.
4. Report results with `aos board report --lane <lane> --intent <id> --body-file <file> --publish`.
   Include PRs, exact heads, remaining risks and decisions needed. Keep sensitive details in private mail.
   The director reads and acknowledges these reports with the same orders and read commands.
5. When rotating, the director runs `aos board rotate --previous <board> --intent <id> --publish`.
   Verify the successor, carried plan and previous closure. Continue processing unread orders from the prior board.

## Recover publication

Keep the original command, intent and content. An interrupted directive or report can be retried unchanged.
On `board.reconcile_creation` or an uncertain close, stop and keep the original intent.
A bound director must not switch to operator mode to resolve its own write. Ask the unbound operator to run `aos --operator board pending`.
Match the sender, marker, board and pending step. Verify the sender and its in-flight requests stopped.

- For an applied board creation, edit, terminal report or close, use
  `aos --operator board reconcile <marker> --publisher-stopped --evidence <ref>`.
- For a proven absent write, use
  `aos --operator board abandon <marker> --publisher-stopped --evidence <ref>`.
  A missing or deleted comment, timeout or partial response does not establish absence.
- For `retry_close`, the director on the same logical seat repeats the original command unchanged.
  Resolve the close before retiring that seat. Use handoff if the execution is gone.
- For `absent`, use a fresh intent if the action is still needed.
  For `confirmed`, verify state without publishing again. Escalate unresolved evidence to the user.
