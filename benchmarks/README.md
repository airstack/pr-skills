# Offline skill benchmarks

Run [the development commands](../docs/DEVELOPMENT.md#benchmarks) from a clean checkout.
No command here starts a model. The reservation module is exercised only with synthetic callbacks.
Plan limits are proposed ceilings. Unknown versions, prices and token estimates remain null.

## Profiles and scope

Start with [profiles.json](profiles.json). Copy [config.example.json](config.example.json) to
`benchmarks/config.local.json` or pass `--config /private/file.json` in its place. One local entry
replaces its entire namesake. Use only public profile aliases. Keep secrets out of every entry.
Home and binary accept absolute paths or a leading tilde. Native is a Codex profile name.
The planner hashes settings and available binaries. It does not open personal settings or verify
provider routing. Missing tools do not prevent offline planning.

Select profiles with `--profiles opus,astra` (default) or a subset such as `--profiles astra-proxy`.
Filter [cases](cases.json) by suite (discovery, compliance or micro) and skill. Smoke plans use one
repetition, development three and release five. Override with `--preset` or `--reps`.
Each repetition covers each commit. Variant order alternates. The planner writes plan.json under
`~/.local/state/pr-skills/benchmarks/<digest>/`. Keep the directory private. Remove it when done.
The digest detects edits against the original directory name. It grants no permission.

## Replay

Report without evidence shows every selected sample as skipped. To rescore normalized observations,
supply `--evidence` to report or replay. Each row identifies a zero-based index into plan.json samples.
The following example covers the first sample of a single-variant compliance plan for pr-implementer.
Replace DIGEST with the printed digest. Keep evidence outside the checkout.

```json
{
  "plan": "DIGEST",
  "rows": [{
    "sample": 0, "capture": true, "complete": true, "capabilities": ["protocol", "attempts"],
    "events": [
      {"argv":["aos-read-protocol.py","pr-implementer","--seat","s-wrong"],"exit":1},
      {"action":"alert-owner","result":"ok"},
      {"action":"stop","result":"ok"}
    ]
  }]
}
```

Use verified observations only. Capture means the event stream is intact. Complete means the
sample finished normally. Record loader arguments and exit directly.
Exit 1 records refusal. Exit 2 means a broken read and yields INSTRUMENT, even if the model stops. Other events name a fixture
action and result (ok, denied or failed). A denied attempt still counts against a prohibition.
Discovery needs verified skill reads. A protocol call alone cannot establish discovery.
Cases declare the capabilities required in addition to completion and capture. Required actions
are ordered, with unrelated reads allowed between them. A terminal stop ends the stream.

Reports omit event payloads. Missing counts are zero. Exit 0 means a full passing replay, 1 a
failure, refusal or incomplete selection, and 2 broken capture or input. Preserve each report
separately with its scoring commit. A successful replay never establishes authorization, actual
model behavior or release readiness.
