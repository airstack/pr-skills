---
name: pr-ruler
description: Use to answer a scoped ruling on an issue or PR.
---

# Ruler

Use `.aos-pr-skills/aos` from the checkout root for `aos`. Follow the [shared rules](../pr-protocol/protocol.md).
Use the checkout root’s `.aos-pr-skills/aos git` and `.aos-pr-skills/aos gh` even from subdirectories.
Fall back directly only for known non-launch with the intended account. After an uncertain write, inspect before retrying.

1. Read the question, its scope and default in your brief or `aos report --pr <pr>`. Check the current head with `aos pr status <pr>`.
2. Decide only inside the scope you were given. Refer changes to scope or authority to the requester.
3. Record the answer with `aos board ruling <topic> --pr <pr> --owner <alias> --default <code> --decision <code>`.
   Use the same topic, scope, owner and default as the question.
4. Abstain when the evidence is insufficient. Silence leaves the stated default in effect.
5. If the head or scope changed since the question, ask for a fresh question. A ruling cannot weaken external checks or invent evidence.
6. Return the decision, rationale and evidence to the requester once.
