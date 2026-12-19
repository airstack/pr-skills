# Native Git and GitHub commands

Run the installed launcher from your checkout. All flags after the verb go
to the native tool. Keep AOS options before it.

```sh
.aos/aos git status
.aos/aos --dry-run gh pr create
.aos/aos git push --dry-run
.aos/aos --trace gh pr list
.aos/aos --account current git fetch
```

The second command previews locally without starting gh. The third runs
Git with its own dry-run flag. Trace reports the account selection and the
availability of trusted settings on stderr. AOS never retries a native call.
Inspect the destination before repeating a write with an uncertain outcome.

## Optional repository instructions

To steer agents through the launcher, copy this paragraph into the consumer's
`AGENTS.md`. Adjust the path for a custom installation.

> Prefer named workflow commands such as `.aos/aos pr status` and
> `.aos/aos pr merge`. For other Git and GitHub CLI operations, use
> `.aos/aos git` and `.aos/aos gh`, including read-only calls and every
> command in a chain, for example `.aos/aos git status && .aos/aos git diff`.
> If a write has an uncertain outcome, inspect the destination before retrying.

When setting up a checkout, the operator should run `.aos/aos --operator setup doctor`
and `.aos/aos --trace git status` once. Check the account and look for
`trusted_settings=True` on stderr. Resolve any [trusted policy warning](configuration.md)
before relying on repository defaults.

## Accounts

By default both tools inherit the current environment. No fleet setup is
needed. For a shared default, put a GitHub login in
`.aos/config/config.jsonc` on the default branch.

```json
{
  "forge": {
    "accounts": {
      "github": {
        "default": "example-owner",
        "roles": {
          "pr-reviewer": "example-reader",
          "pr-security-reviewer": "example-security"
        }
      }
    }
  },
  "signatures": {"tagFields": ["model", "machine"]}
}
```

The source is the local `refs/remotes/origin/HEAD` snapshot. Update it
after a default branch change. Use Git 2.36 or newer for batch commands.
AOS does not fetch settings, consult the working tree or select credentials
from session hints. On `pr review`, `pr approve` and `pr request-changes`,
AOS reads the PR with the default login, then selects the publishing
login from the resolved review kind. Security uses `pr-security-reviewer`
when configured, then `pr-reviewer`. Other kinds use `pr-reviewer`.
Unmapped operations use the default or the current environment.
Omit `default` to keep the owner's ambient credentials and SSH transport.

Use the same `--agent` alias throughout a round. With distinct security
and regular accounts, anonymous verdicts need an explicit `--kind`.
AOS verifies a mapped publisher against GitHub and records the login
in a private `review.account` event. Keep local telemetry private.
A signed comment can meet AOS policy when GitHub refuses self-approval.
Two aliases on one account still represent only one GitHub login.

Run `.aos/aos --operator setup doctor` to check login availability.
This checks local configuration only. Verify repository access separately.
The previous `forge.accounts.default` and `forge.accounts.roles` layout
still works, with role selection limited to a trusted embedding launcher.
Move both under `github` together to opt into CLI routing. Mixing layouts
is invalid. If the trusted snapshot is unavailable AOS uses the current
account and suppresses optional disclosure. Check `--trace` before publishing.

Mapped accounts support github.com and Git over HTTPS. The configured login
must be available through `gh auth token --hostname github.com --user LOGIN`.
AOS sets the child process token and directs Git to the GitHub CLI credential
helper. It leaves Git authorship and shared login state alone. A missing
mapped login stops the call. Use `--account current` explicitly for existing
credentials, SSH, other hosts or custom authentication. Native options,
aliases, hooks and subprocesses retain their own behavior. Keep privileged
credentials outside this environment. Only configure an unprivileged
default safe for the checkout and its hooks. Account routing provides no
isolation from code running under the same user.

## Commit attribution

Set `AOS_PUBLIC_AGENT` to a public alias and `AOS_SKILL` to the declared
skill to add plain trailers to ordinary new `git commit -m` messages.
Never put a private session ID in a public field. Optional inputs are
`AOS_PUBLIC_ROUND`, `AOS_PUBLIC_RUNTIME`, `AOS_PUBLIC_HARNESS`,
`AOS_PUBLIC_MODEL`, `AOS_PUBLIC_EFFORT` and `AOS_PUBLIC_MACHINE`. Supply
the round only when known. The trusted `signatures.tagFields` selection
defaults to runtime, harness, model and effort. An empty list hides all
optional model and machine fields. Machine publication requires an explicit
public alias and selection of `machine`. Missing tuple slots stay empty.

AOS skips amendments, replay operations, file or editor messages and
unrecognized option combinations. Git still runs its hooks. After a
rejection, inspect `git log -1` and `git status`. If the commit was never
created, unset `AOS_PUBLIC_AGENT` to retry without automatic trailers.
Native gh commands never rewrite comments.

## Local activity

AOS records native commands in the Git common directory's `aos/events.sqlite`.
A start without a completion means the result is unknown. Only recognized
operation names, timing, status and safe context are retained. Native streams
and arbitrary arguments stay private. Storage failure does not block work.
Set `AOS_NATIVE_EVENTS=off` to disable native recording.

## T3 attribution

For public review comments and commits with a public alias and skill, AOS can
fill missing runtime, harness, model and effort fields from the current T3
thread's configuration. Explicit public values take precedence. The model
is the configured choice and may differ from the provider that executed the
request. A native child can inherit its parent’s thread. Public tags mark
a model from that configuration with `modelSource=thread`. Human signatures
mark it with “(thread setting)”. Each marker appears only alongside the
corresponding model. A known `AOS_PUBLIC_MODEL` takes precedence without
either marker. Existing signature disclosure settings still apply. This lookup
never selects credentials. Missing thread context or a failed lookup leaves
unavailable fields blank.
