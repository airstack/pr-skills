# Fleet commands

Run `aos GROUP COMMAND --help` to see the arguments, flags and an
example. Global options work anywhere before the forwarding separator `--`. Use `--option=VALUE` for literal values resembling flags. The installed launcher supplies the checkout and reads the assigned AOS_SEAT and AOS_EXECUTION. Unbound readers can run `aos fleet status`, `aos seat inventory` and `aos service watcher status` without operator mode. These calls skip repository hooks and history. Add `--live` to fleet status for GitHub counts and visible root receivers. Use `aos seat inventory --live` to inspect receivers on the current page. The T3 adapter requests no messages and checks up to four threads concurrently within a shared five-second budget. Missing evidence means unknown. Settlement and run status are independent of registration. Treat links as private. Neither command refreshes fleet state. The roster shows up to 32 registrations. Continue with `aos seat inventory --after SEAT`. Reserve `--operator` for explicit operator tasks. The development entry point accepts `--repo-root .` and `--as SEAT EXECUTION`.
Use `--workspace NAME` for an isolated offline example. Commands print readable text by default, including when piped. Use
`aos --json setup check` for the result envelope and inspect its exit code,
`code` and `data`. Existing scripts that parse the original payload can use
`--raw-json` or set `AOS_RAW_JSON=1` for that process. API commands keep
their machine formats. Trace steps go to stderr in text mode.

| Group | Commands | Purpose |
| --- | --- | --- |
| `seat` | `bind`, `status`, `retire`, `retire-batch`, `continue` | Bind or replace a verified receiver under its supervisor. |
| `fleet assignment` | `admit`, `refer`, `receive` | Route incoming work and acknowledge referrals. |
| `fleet` | `reset` | [Preview and confirm a fresh local fleet](managed.md#reset-a-local-fleet) with a private backup. |
| `fleet` | `sync` | Refresh scheduler evidence. |
| `fleet assignment` | `snapshot`, `inspect`, `observe` | Refresh and read PR evidence. Manual observation is offline only. |
| `fleet assignment` | `reserve`, `dispatch`, `expand`, `bind`, `status`, `release` | Manage assignments under a stable request ID. |
| `fleet` | `hold`, `release` | Restrict a single scope or the whole fleet using the same token and action. |
| `inbox` | `send`, `list`, `read`, `ack`, `status`, `clear`, `cancel` | Publish private instructions and track acknowledgments. |
| `fleet effect` | `prepare`, `status`, `reconcile` | Reserve a manual external action, then record the destination's proof. |
| `fleet decision` | `ask`, `answer`, `status`, `close`, `escalate` | Track revision-specific questions and rulings. |
| `seat handoff` | `begin`, `inventory`, `disable`, `bind`, `attest`, `complete`, `abort` | Replace one receiver while its work stays frozen. |
| `protocol` | `ROLE --skill-version VERSION` | Show [supplementary pages](scheduler.md#required-reads) and record the matching version for a bound execution. |
| `state prune` | `preview`, `apply` | Inspect cleanup of terminal work and confirm the exact preview digest. |

For a verified receiver lookup use `aos --operator seat status SEAT`. Treat the route as private and verify the thread before sending anything. For multiple confirmed shutdowns, follow [seat recovery](seat-cutover.md).

## Assign work offline

Use a fresh workspace. The sample uses a simulated PR and makes no
GitHub requests.

```sh
aos --workspace demo7 seat bind d --role director --identity lead --execution d1
aos --workspace demo7 --as d d1 seat bind o --role owner --identity jo --parent d --execution o1
aos --workspace demo7 fleet assignment observe 7 --state open --head aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa --branch feature --generation 1 --issue 42
aos --workspace demo7 --as d d1 fleet assignment reserve o --request task7 --terminal land --pr 7
aos --workspace demo7 --as d d1 fleet assignment dispatch o --request task7
aos --workspace demo7 --as o o1 fleet assignment status o
```

The reservation includes issue 42. In an enrolled checkout, use
`scheduler sync --repo OWNER/REPOSITORY` to refresh GitHub evidence.
Repeat `--issue` and `--pr` on commands that accept several targets.
See [assignment and decision rules](scheduler.md).

## Private inputs and retries

- Use `inbox send MESSAGE --target seat/o --subject brief --body-file -`
  with UTF-8 text on stdin. Use `inbox ack MESSAGE ...` after reading.
  Keep the output of `inbox read` private.
- Follow the [handoff procedure](seats.md). Give `handoff disable` the
  digest in `--claim-sha256`. Repeat `--survivor SEAT EXECUTION` or
  `--lost SEAT EXECUTION` for each descendant. The successor pipes the
  private hexadecimal claim to `handoff bind SEAT TRANSFER` on stdin.
  Never put the raw claim on the command line.
- A pending effect needs a destination check before any retry.
  Reconcile provider-managed writes through their provider. The
  [landing procedure](review.md) covers a lost merge response.
- Use `aos schema GROUP.COMMAND` to inspect operation types. The
  [operation API](contracts.md) and these commands share the same
  authorization and transaction rules.

### PR comment signatures

Set this in the primary checkout’s `.aos-pr-skills/config/pr-skills.env` or
`pr-skills.local.env` to append a public footer to PR feedback and signoff.

```bash
AOS_SIGNATURE="– From {SKILL} | {RUNTIME}/{HARNESS} | {MODEL} on {EFFORT}"
```

`{RUNTIME}` prints `t3` for a T3 route and `native` for a direct Claude or Codex
route. Missing values print `-`. This never prints the route address.
An empty template disables the footer. See [configuration](configuration.md#public-pr-comments) for default attribution.
The footer is independent of the hidden v2 tag.
