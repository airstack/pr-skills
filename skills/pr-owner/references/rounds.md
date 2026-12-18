# Review rounds

Use `.aos-pr-skills/aos` from the checkout root for `aos`. Follow [owner review](../SKILL.md#review).

## Start readers

1. Read the openings from `aos pr ready <pr>` or `aos pr status <pr>`. One reader covers every requirement they are qualified for.
   Add a reader only for uncovered work or a separation that policy requires.
2. For a correction, prefer the qualified reader who reviewed before. Resume that session when it is available.
3. [Start each new reader](../../pr-protocol/protocol.md#start-a-participant) with role `reviewer` or `security-reviewer`.
   Give a brief such as “Run `aos pr review <pr> --kind security`”. Add `--cold` for a fresh final read.
4. A final security read runs fresh and cold after ordinary findings clear. Leave earlier findings out of its brief.

AOS reports large plans and repeated cold reads. Continue useful work. Never relaunch identical work without new input.

## Handle findings

1. Read the findings with `aos pr reviews <pr>`. Give one fix brief to the original implementer where possible.
2. The implementer checks the whole fix, related callers and test coverage before the next `aos pr ready <pr>`.
3. AOS keeps unresolved findings visible and decides which approvals carry. Return the delta to the same reader when the result asks.
4. For a disputed requirement, ask the requester for a ruling. Keep other work moving.
5. A reader who stopped before publishing leaves the opening unfilled. Check for unpublished work before you start another reader.

## Use test evidence

- Inspect results with `aos pr tests <pr>`. Reuse a result that covers the current head or candidate.
- With automatic test-broker publication enabled, ready and review verdicts attach matching results. Skip manual publication on success.
- If a suite finishes later, run `aos test-broker publish <pr>` where the broker recorded it.
- If publication is uncertain, inspect `aos pr tests <pr>` before retrying. Publication starts no tests.
- Never trigger paid CI without the instruction the repository guidance requires.
