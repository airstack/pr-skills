# Local credential sources

**Status:** Accepted

**Issues:** #387

**Tag:** v0.9.0

## Summary

Keep the RC26 identity contract for 0.9. Reserve a separate local lookup
for future credential managers. This decision requires no runtime change
or migration. RC26 only supports gh and rejects the proposed local key.
Do not set it until an implementation ships.

## Shared policy

A login answers who should act. Keep these strings in the trusted
default branch's `.aos/config/config.jsonc`.

```jsonc
{
  "forge": {
    "accounts": {
      "github": {
        "default": "example-owner",
        "roles": { "pr-reviewer": "example-reader" }
      }
    }
  }
}
```

Keep the [review routing](2026-12-18-github-review-routing.md) precedence.
A login is never a URI. A reference such as `op://...` in a role would
tie every machine to one vault and remove the expected identity check.

## Future local file

Reserve `credentials.<provider>.<login>` in the primary checkout's ignored
`.aos/config/config.local.jsonc`. Never accept it in shared policy. The
provider identifies the service that receives the credential. The source
identifies where the local operator stores it.

```jsonc
{
  "credentials": {
    "github": {
      "example-owner": { "source": "keyring", "service": "aos.github" },
      "example-reader": {
        "source": "op",
        "reference": "op://Engineering/Reviewer/token"
      },
      "example-director": { "source": "gh" }
    }
  }
}
```

For a selected GitHub login, omission means gh. Match login keys
case-insensitively and reject duplicates. Keyring uses the service and
selected login as its lookup pair. The op reference names a single field.
Other providers can define their own identity rules without changing
these bindings. Allow only known source-specific fields. Reject raw
tokens, shell expressions as commands, executable paths and unknown
sources. Never execute a configuration string.

## Trust and failures

Treat a local file as a request, not proof of authorization. Require
operator approval outside the checkout for each new or changed external
binding, scoped to clone, provider, login and source details. Never use
a PR checkout or plugin to choose a secret. After resolving a credential,
verify its login with the provider before any repository operation under
that credential. Discovery under a different login has its own binding.
Keep the explicit current-account bypass independent of this mechanism.

When the source is locked, missing, unsupported, times out or returns a
different login, refuse the mapped call. Never fall back to another
account. Bound lookups and suppress interactive prompts during unattended
work. Redact references and values in diagnostics, configuration output,
events, transcripts and logs. Limit delivery to the intended client.
Before enabling a source for native passthrough, address credential
inheritance by Git helpers, aliases, hooks and subprocesses. This design
does not isolate processes running as the same OS user.

## Rollout and tests

Ship the unchanged RC26 login shape in 0.9. Leave #387 open for
implementation. Add backends independently with offline fake providers.
Test unchanged gh defaults, different sources for one login on two hosts,
a role override, invalid fields, case collisions, missing approval,
changed references, timeout, wrong identity, private output and child
environment isolation. Test that shared files cannot select a vault.
Remove local bindings before downgrading to a validator without this key.
