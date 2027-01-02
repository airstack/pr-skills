# Extensions

AOS has a fixed set of built-in extensions. It does not load code from a consumer repository.
To add one, change this repository. There are three kinds:

| Kind | Adds | Registered in |
|---|---|---|
| Plugin | Commands, report sections, advice | `aos/plugins/__init__.py` |
| Integration | A thread provider, runtime settings or commands that run before project setup | `aos/integrations/__init__.py` |
| Adapter | Access to a forge, tracker, chat service or harness | `aos/host/catalog.py` |

Shared records are in `aos/sdk.py`. Read [Architecture](architecture.md) before you add a write.

## Adapters in 0.10

| Slot | Available in project config | Test doubles only |
|---|---|---|
| Forge | `github` | `fake-github`, `gitlab` |
| Tracker | `github-issues` | None |
| Chat | None | `slack` |
| Harness | `local`, `claude`, `codex`, `t3` | `fake` |

The default harness, `local`, uses process identity. A thread provider such as T3 replaces it when its
identity variable is present, or when `adapters.harness` names it.

## Plugins

A plugin has an `id` and a `register` method:

```python
class Memory:
    id = "memory"

    def register(self, registry):
        registry.command("memory list", "read", run, parse=parse_list)
```

| Method | Purpose |
|---|---|
| `registry.command(path, mode, handler, …)` | Add a command. `mode` is `read`, `write` or `wait`. |
| `registry.section(kind, name, handler)` | Add a section to `aos report` for one address kind. |
| `registry.hook(path, phase, fn)` | Add advice before or after a command. |
| `registry.routing_policy(policy)` | Set the routing rules. Only one plugin can do this. |

- One plugin owns each noun, such as `pr`. The exception is `pr tests publish`, which belongs to `test-broker`.
- A duplicate path or an ambiguous prefix stops the start.
- A hook runs in its own process with 100 ms and returns a tuple of strings. A failed hook becomes a warning.
  A hook cannot stop or change a command.
- A write handler runs inside the state transaction and can run twice. It returns its external work as a plan.

## Integrations

Add `aos/integrations/<name>/registration.py` and list the module in `REGISTRATIONS`. The module must not import
other AOS code, because every command reads it. All fields are optional:

| Field | Content |
|---|---|
| `RUNTIME_SECTIONS` | Setting name to `(defaults, validator)` |
| `EARLY_COMMANDS` | Command prefix to `"module:function"` |
| `THREADS` | Harness name to `"module:factory"` |
| `DETECT` | Thread provider name to the environment variable that identifies it |
| `PRIVATE_ENV` | More identity variables that background workers must not inherit |

The [T3 registration](../aos/integrations/t3/registration.py) is a complete example.

### Thread providers

The factory returns an object with:

| Member | Purpose |
|---|---|
| `label`, `process_names` | Display name and harness process names |
| `current_thread()`, `is_child()` | Identity of the caller |
| `observe(thread, timeout)` | Current evidence, including `availability` and `latest_run`. Never return message text. |
| `summaries(project, timeout)` | Evidence for the threads of one project |
| `send(thread, message, timeout, *, alias)` | Send one message, once |
| `hint(thread)`, `reason(availability)` | Text for the supervisor |
| `available(*, wake)` | Optional. Return `False` when the provider cannot run here. No network. |
| `for_wake(deadline)` | Optional. Return one fixed route for check, send and verification. |
| `extend(deadline)` | Optional, on that route. Move its limit, because the reservation before the send took time. |

`send` raises `ValueError` for a certain refusal, `aos.sdk.WakeBudgetExpired` if time ran out before it sent anything,
and `aos.sdk.SendUncertain` if the message may have arrived. AOS counts a wake as delivered only when the thread's
latest run ID changes.

AOS saves the provider name with each seat. Later reads and wakes use that provider, also from a plain shell.

## Adapters

`aos/adapters/github.py` is the reference. An adapter reads pages, sends an attempt once and inspects an attempt
without sending.

- Return normalized records from `aos/sdk.py`. Keep provider fields out of plugins.
- Disable transport retries. One attempt is one request.
- Report `uncertain` when a request may have arrived.
- State what a complete listing proves. A partial list never proves that an object is missing.
- Set `limited_until` on an error that is a rate limit.
- Add an offline fake and replay tests.
