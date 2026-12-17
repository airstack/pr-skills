# Validator experiment

Keep msgspec in the spike for typed, repeated work. Avoid eager plugin
imports on help and short commands. A few microseconds saved on one signal
cannot make up for milliseconds of process startup.

## Reproduce

From the checkout root, provision the locked environment once. The second
command runs offline. It reads only the [public sample](../tests/fixtures/synthetic.jsonl),
writes to an in-memory SQLite database and prints JSON lines.

```sh
uv sync --locked
uv run --offline --frozen python benchmarks/validator.py --samples 20
```

The [probe](validator.py) defaults to five starts per case for quick iteration.
Use at least 20 for a rough p95. It stays outside the default suites.

## Measurements

One Linux run on CPython 3.14.4 and msgspec 0.23.0 with Click 8.5.1 took
about 13 seconds. Both paths round-tripped five valid signals and rejected
35 malformed inputs, including unknown fields, missing keys, nulls, invalid
numbers and trailing newlines on digests. The newline case needed exact
length bounds in the spike. The corpus is a smoke check. It does not
establish a duplicate JSON key policy.

Warm timings cover decode, strict validation into compact records and JSON
encoding. Each row uses the median of five timed groups with a reused codec.
The invalid case adds an unknown field to the last signal. It measures time
to refusal. Peak memory is a separate single round trip under Python's
`tracemalloc`, excluding the existing payload and codec. Native allocations
can fall outside this measure.

| Input | Codec | Round trip (µs) | MiB/s | Refusal (µs) | Peak traced bytes |
|---|---|---:|---:|---:|---:|
| One review result | stdlib | 14.55 | 10.23 | 4.48 | 2,190 |
| One review result | msgspec | 2.49 | 59.68 | 3.01 | 1,575 |
| 32 mixed signals | stdlib | 151.00 | 23.75 | 91.81 | 29,018 |
| 32 mixed signals | msgspec | 48.36 | 74.17 | 40.84 | 11,786 |
| 6,144 keyed results | stdlib | 53,578 | 18.55 | 35,717 | 8,958,608 |
| 6,144 keyed results | msgspec | 15,364 | 64.69 | 12,953 | 3,523,776 |

The standard-library baseline checks types, fields, ranges and patterns,
builds named tuples and converts them back to dictionaries for encoding.
The typed path uses the bundled signal union and msgspec's JSON codec.
Payloads are 156, 3,761 and 1,042,267 bytes respectively. The last shape
approximates a large export by varying PR numbers. It omits real fleet data
and the cost of reading persisted rows.

Each cold sample starts a fresh isolated Python process with a minimal Click
command. Both paths eagerly initialize a validator. The read round-trips
one signal. The write adds a guarded SQLite insert. Timings include process
exit, exclude setup and discard a first process per cell. The order
alternates. All values are wall milliseconds, nearest rank.

| Command | stdlib p50 | msgspec p50 | stdlib p95 | msgspec p95 |
|---|---:|---:|---:|---:|
| Help | 73.11 | 81.94 | 97.17 | 112.85 |
| Read | 62.89 | 74.37 | 84.89 | 98.35 |
| Write | 65.42 | 75.80 | 71.03 | 104.82 |

The extra 9–11 ms at the median includes loading bundled Python classes.
Repeat on an idle host before setting budgets. A fresh process can still
use a warm OS cache. The minimal harness excludes actual seat checks,
durable commits and the complete command tree.

## Open decisions

- Run the [waiter probe](waits.py) separately for Linux memory and CPU.
  Blocked `watch` clients replace the CLI with a standard-library process.
  Per-record peaks cannot predict their memory or compare two service builds.
- Verify provisioned offline startup and wheel availability across supported
  Python versions and operating systems. This run checks one local environment.
- Repeat with final result, batch and export schemas before deciding on the
  distribution dependency. Keep the second validator confined to this probe.
