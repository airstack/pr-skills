# Composable AOS commands and repository plugins

**Status** — Draft for owner review · **Target** — v0.9.0 · **Baseline** — [spike 06a3ff9](https://github.com/airstack/pr-skills-0.9-spike/tree/06a3ff9)

This is a proposed contract. The [current commands](../../commands.md) and [installer](../../packaging.md) still describe the running spike.

| Question | Design |
|---|---|
| What will an agent type? | [Help, grouping and compatibility](commands.md) |
| How does a repo extend the installation? | [Layout, manifests, precedence and updates](plugins.md) |
| What happens when a command runs? | [Arguments, hooks, results, tracing and dry runs](execution.md) |
| Can this replace the long merger procedure? | [Merger walkthrough and Airship example](merger.md) |
| How do we know it works? | [Implementation order and gates](validation.md) |

## Decision

Give agents one command for the ordinary task and individual operations for inspection, recovery and unusual work. Automate deterministic steps up to the next decision or permission boundary. Put repository guidance in the result that makes it relevant. Keep responsibilities and judgment in the skill. Measure the number of agent turns, required reads and successful recoveries alongside process latency.

The spike has 47 command roots. A single PR workflow crosses several of them. A repository currently needs upstream changes or a local fork to add an instruction after one operation. A new command should require one local implementation, registration and help. Adding a version report should require no changes to landing or to the shared skill.

## Composition

```mermaid
flowchart LR
    S[Skill or operator] --> L[Checkout launcher]
    L --> I[Prepared command index]
    R[Ordered repo manifests] --> I
    B[Bundled manifests] --> I
    I --> C[Command dispatcher]
    C --> H[Before hooks]
    H --> W[Workflow or individual handler]
    W --> A[After hooks]
    A --> O[Result and relevant guidance]
    W -->|ctx.run| C
    W -->|Typed request| D[Authority]
    SDK[SDK and RPC] --> D
    D --> V[Domain validation and commit]
    V --> T[(State and obligations)]
    D -. Optional diagnostics .-> E[(Events)]
    C -. Optional diagnostics .-> E
```

A **command** is a user task. An **operation** is a versioned domain request. A **hook** extends an invocation. An **event** describes a fact. A plugin may contribute commands to several groups. Several plugins may contribute to one group. Neither the public spelling nor the Python directory selects an authority provider.

### Three different extension points

| Need | Mechanism | Failure boundary |
|---|---|---|
| Customize inputs, run additional work or offer guidance | Repository command hooks | Synchronous, outside state transactions |
| Enforce a rule on every caller, including RPC | Bundled domain validation | Recheck affected state under the writer lock |
| React to a committed fact | Existing domain obligations for required work, optional diagnostic reader for analysis | Required work commits with its cause. A reader can miss pruned events. |

v0.9 adds trusted local commands and command hooks. It keeps one shared watcher. It adds no general plugin daemon, dynamic transaction subscribers, remote package manager or distributed execution. A future remote client can run local presentation hooks and send the same typed operations to an authority. A remote authority must never rely on client hooks for enforcement.

### Relationship to prior decisions

This amends [the upstream architecture](https://github.com/airstack/pr-skills/tree/13ab13e2c636c630a0f5d64bf97a2a56a9c24fab/docs/specs/2026-12-15-aos-architecture) for the proposed port. It changes the installed runtime location, allows pinned repo extensions, and replaces blanket command collision rejection with reviewed precedence. Slot uniqueness, service ownership, fencing, disposable history, the existing [authority contracts](../../contracts.md) and the single-machine scope stand. Compatible updates also replace exact writer-pin equality with contract compatibility. A trusted local extension does not acquire a domain slot by registering a command.

We considered a flat command tree, a separate top-level group per plugin, and replacing whole providers for local changes. All three expose internal boundaries to skill authors. The chosen design pays one extra word for frequent review commands and keeps individual help pages short. We considered arbitrary middleware, priorities and conditional config. Ordered hooks plus ordinary code cover the examples with fewer interaction rules.

## Decisions from the first design review

The [first draft](https://github.com/airstack/pr-skills-0.9-spike/tree/48673ea/docs/specs/0.9-cli) was reviewed independently by Opus, Astra and Fable. The following choices are proposed for owner sign-off.

| Question | Recommendation | Why |
|---|---|---|
| Can a hook run another command? | Yes, including writes in either phase. Prefer named commands for reusable steps. | A second uncertain write must never disappear into a warning. |
| How does a local edit become active? | Approve one immutable extension digest independently from the runtime. | Editing a message should not stop a fleet. |
| Does an update require a pause? | No. The director decides from the changelog and migration guide. | Installation must work even when fleet state is stale. |
| How does an agent recover? | Warn first. Offer a scoped `--force` for overridable checks. | Stale bookkeeping should not require a patch. |
| Which command wins? | First configured compatible provider, with a reviewed collision list. Keep state overrides separate. | Preserve explicit order and reveal new upstream conflicts before activation. |
| How many manifest forms? | One explicit namespace map and Python wrappers for scripts. | Avoid duplicate registration and preview rules. |
| What happens when CI is slow? | Bound the wait, check the journal and resume the same live grant before intent. | Harness deadlines must not produce duplicate writes or unnecessary reconciliations. |
| Can a repo add mandatory reads with an after hook? | Bind required pages to reviewed policy. Hooks add optional guidance. | An unavailable hook must not remove a prerequisite. |

No implementation or consumer migration is authorized by the status of this draft. Acceptance settles the design boundary. Runtime behavior still requires the [validation gates](validation.md).
