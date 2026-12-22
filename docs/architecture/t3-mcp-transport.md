# T3 MCP transport

[Architecture](README.md) · Optional · design
[approved spec](../specs/2026-12-20-t3-mcp-transport.md)

AOS reads T3 thread state and wakes dormant threads through the T3 harness
adapter. By default it uses the `t3` CLI. Each CLI call takes about 1.2 s.
The optional MCP transport talks to T3's MCP server directly over HTTP with
its own sign-in. It avoids starting the CLI for each read. Live latency
and CPU measurements are pending.

The CLI stays the default and the fallback. Reachability states, wake
safety rules and STRANDED alerts are the same for both transports. See
[harness thread evidence](extensions.md#harness-thread-evidence) and
[inbox](inbox.md).

## How it works

**Same environment only.** A seat's thread ID comes from the T3 server that
started the agent. That is the server this machine's `t3` CLI manages. AOS
uses MCP only when the MCP endpoint is that same T3 environment. It checks
this with T3's public environment descriptor and caches the result per T3
home. If the CLI is absent at manual pairing, the operator asserts the environment.
A sign-in paired with the CLI present requires it to stay installed. A thread that
MCP reports as not found is marked missing only after the CLI's environment
is checked again.

**One transport per wake.** A wake uses either MCP or the CLI for its
preflight check, its send and its verification. A failed MCP preflight
can restart on the CLI before anything is sent. A send never switches
transport and is never repeated.

**The wake hold.** When AOS reserves a wake, it marks the seat. The mark
stays until the outcome is known:

- verified (the thread's latest run ID changed): the mark clears;
- not sent, or refused by T3 before dispatch: the mark clears;
- uncertain (the send may have arrived): the seat shows `wake uncertain`,
  the supervisor gets one STRANDED alert, and AOS sends no further automatic
  wake to that seat until the seat shows activity after the wake lease ends.

The hold applies to CLI wakes too.

**Fallback.** Reads fall back to the CLI on an MCP transport failure, within
the command's time budget. A failure opens a 60-second circuit breaker,
during which all AOS processes use the CLI. A send never falls back during
a wake.

**Sign-in.** T3 signs outside clients in with OAuth. A sign-in lasts 30
days and cannot be refreshed. AOS pairs again before expiry:

- `pairing: auto` (default): on the T3 host, AOS mints a one-time pairing
  code with the local `t3` CLI and pairs without a person. Renewal runs in
  the background refresh duty, never in a command.
- `pairing: manual`: you paste a pairing code from T3 (Settings → Sharing &
  access, or `t3 auth pairing create`). AOS warns 5 days before expiry.

If T3 rejects a sign-in before its expiry, AOS assumes an operator revoked
it. It uses the CLI and warns until you pair again.

## Configuration

MCP is used only when both the project and the machine allow it.

**Project** (`.aos/config/runtime.jsonc`, or `runtime.local.jsonc`):

```jsonc
{"t3": {"mcp": "auto"}}   // "auto" (default) or "off"
```

`auto` uses MCP whenever the machine has it enabled. Set `off` to keep a
project on the CLI.

**Machine** (`$AIRSTACK_AOS_HOME/t3/config.jsonc`, all projects):

| Key | Default | Meaning |
|---|---|---|
| `mcp.enabled` | `false` | Opt this machine in. |
| `mcp.url` | `"local"` | `local` is `http://127.0.0.1:3773/mcp`. Use an explicit `https://` URL, or another loopback port, for a custom or remote setup. |
| `mcp.pairing` | `"auto"` | `auto` or `manual`. A remote URL needs `manual`. |
| `mcp.access` | `"full-access"` | Access requested at pairing. MCP can message only threads whose mode is within the grant. With `read-only`, wakes use the CLI. |

You normally set these with the commands below, not by hand.

## Commands

| Command | What it does |
|---|---|
| `aos t3 status [--check]` | Show the CLI state, whether MCP is in use and why, the endpoint and its environment, the sign-in and its expiry. `--check` makes one live read with each transport. |
| `aos t3 mcp enable [--url URL] [--pairing auto\|manual] [--access LEVEL] [--code -]` | Pair, verify, then turn MCP on for this machine. A failure leaves the old setup in place. |
| `aos t3 mcp pair [--code -]` | Pair again, for example after a revocation or to renew early. |
| `aos t3 mcp disable` | Revoke the sign-ins, delete the credential and turn MCP off. |

`--code -` reads the pairing code from stdin, so it never appears in a
process list or shell history. These commands work outside a registered
project.

## Files

`$AIRSTACK_AOS_HOME/t3/` (mode 0700) belongs to the T3 extension:

| File | Content |
|---|---|
| `config.jsonc` | Machine settings above. |
| `credential.json` | The sign-in token and its metadata, mode 0600. |
| `credential.next.json` | Temporary sign-in during pairing, recovered under `pair.lock`. |
| `pair.lock`, `health.lock` | Serialize sign-in changes and best-effort telemetry updates separately. |
| `health.json` | Best-effort circuit breaker state. |
| `cli-env-<hash>.json` | Cached T3 environment ID per T3 home. |

The token never appears in AOS config, state, history, logs, receipts,
warnings, `aos config` output or backups. Anyone who can run `t3` as the
same OS user already has equal access to T3.

## When something is degraded

AOS shows a one-line warning where you already look: below `aos seat list`,
after wake receipts from `aos inbox send`, `ask` and `reply`, and at the
start of `aos inbox --wait`. Examples:

```text
T3 MCP unavailable (unreachable) · using CLI · aos t3 status
T3 MCP sign-in expires in 3d · run aos t3 mcp pair --code -
T3 MCP sign-in revoked or rejected · run aos t3 mcp pair
T3 MCP endpoint is a different T3 environment · using CLI · aos t3 status
```

Nothing is shown when MCP is off on purpose. A seat that shows
`wake uncertain` needs a person to check its thread in T3 before anyone
sends again.

## Limits

- MCP cannot approve permission requests or act as a calling thread.
- A sign-in lasts at most 30 days.
- Automatic pairing uses T3 routes that are not documented and can change
  with a T3 release. CLI operation is unaffected if they break.
- The CLI environment cache lasts two hours per resolved T3 home. After changing
  the server behind a home, run `aos t3 mcp pair` to refresh identity.
- The CLI path lists only the newest page of a project's threads. MCP follows
  up to ten pages per list, within the duty budget. T3 can return short pages:
  one live run read 251 threads in ten pages.
- No persistent process. A T3 watcher with an event stream may follow if
  measurements show a need.
