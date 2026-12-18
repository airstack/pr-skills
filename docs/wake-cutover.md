# Wake and offer checks for 0.8 fleets

> Historical managed workflow. Its board recovery and watch commands are unavailable in the scoped launcher. For current procedures see [scoped commands](commands.md) and [board guidance](../skills/pr-protocol/board.md).

These checks use a disposable enrolled store and a simulated forge. They
exercise the watcher’s delivery lookup and the production confirmation
paths. A harness turning the returned hint into a model turn still needs
verification in the target environment.

| Report | 0.9 behavior | Regression coverage |
| --- | --- | --- |
| [#262](https://github.com/airstack/pr-skills/issues/262) | Confirming a directive commits a lane wake. The coordinator’s ordinary watch includes that lane. Acknowledging the wake leaves the order in the board inbox until the coordinator reads it. | [Coordinator wait](../tests/integration/test_cutover_wakes.py), [interrupted posts and rotation](../tests/integration/test_publication.py) |
| [#263](https://github.com/airstack/pr-skills/issues/263) | Confirmed owner signoff and review release wake the owner and its current supervisor immediately. Verification after a lost reply produces the same wake once. The next forge sweep can also detect a new PR comment at an unchanged head. | [Pending review confirmations](../tests/integration/test_cutover_wakes.py), [fixed-head forge changes](../tests/integration/test_scheduler.py) |
| [#264](https://github.com/airstack/pr-skills/issues/264) | Offers remain valid for five minutes. A four-minute relay can claim the same ticket once scheduler evidence is fresh. The worker reminds once at expiry. The separate merger lease is still 60 seconds. | [Delayed claim and expiry](../tests/integration/test_review_landing.py), [queue rotation](../tests/unit/test_landing.py) |
| [#266](https://github.com/airstack/pr-skills/issues/266) | An independent schedule can run `aos --operator watch overdue` from the checkout with no seat binding. The check reports an unavailable service without starting it or consuming pending work. | [Unbound installed-mode switch](../tests/integration/test_cutover_wakes.py), [supervision and alarms](../tests/integration/test_supervision.py) |

Use the unified watcher with [watch.unified](configuration.md#local-switches). In
manual mode, an ordinary watch checks current deliveries and returns
immediately. Keep checking the original sources. A new hint replaces the
pending hint for that same PR. A later forge observation can wake an
already-acknowledged seat again. Inspect the current PR before acting.

A local board publication must go through the board command for the
immediate lane wake. Posting a comment by hand does not commit a local
order. Neither a PR comment nor a wake grants merge authority. The owner
still enqueues eligible work and the supervisor checks the current offer
and grant.
