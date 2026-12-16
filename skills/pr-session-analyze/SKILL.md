---
name: pr-session-analyze
description: >
  Use when asked to analyze Claude Code session transcripts for this repo:
  the daily fleet digest, token burn by role/skill/tool/subagent, cache hit
  and rebuilds, context size and compactions, idle seats, slow or failing
  commands, docs re-read, or one session's Bash commands. Also on a schedule.
---

# Session Analyze

Stay in your worktree. For `aos` and `<aos>`, use your brief’s path or the skill checkout’s `.aos-pr-skills/aos`. Then use the value after `AOS|launcher=`.

Run `aos session analyze-fleet` across this repo's checkouts. Add findings to the digest for pr-skills-improve.
Edit only `<reports>/analyze/<YYYY-MM-DDTHHMM>.md`.

Only Claude Code transcripts are supported. On `ANALYZE|unsupported|<harness>` (exit 1), tell the owner and stop.

## Before you start

Paths are from this skill's directory. The window starts at the last digest's end:

```sh
<aos> reports last --kind analyze --field until
```

Exit 1, or a time older than 7 days: use `24h`.

## Daily run

1. Write the digest (Markdown plus JSON beside it; a `WROTE|` line for each):

   ```sh
   <aos> session analyze-fleet --since <the time, or 24h> --write
   ```

   Exit 1 ("none with a turn in the window"): stop.

2. Read the digest. Read the JSON only through a script.
3. Before you name an outlier's cause, check its session with a per-session script ("Other questions"; 8-character
   id from the digest). Only `usage` sums are real tokens; chars/4 is an estimate.
4. Put `## Findings` just under the `# Fleet digest` title. At most 10 bullets, biggest cost first (weighted tokens,
   or hours):

   ```markdown
   - [<target>] <what the numbers show>. Evidence: <digest section and figure, or the command you ran>. Change: <the
     edit that would help>.
   ```

   `<target>` is a skill, a repo path or a script. Look for:
   - a doc many sessions read whole (Files read most); a command many seats failed (Failing tool calls);
   - a role or model whose seats skip their required reads (`aos session doc-reads`, "Required reads");
   - a role with low cache hit, many rebuilds or a high peak context. "Compaction points" counts sessions past their
     role's `compactAt` (`config.json`, `compaction`, current values); many past max means seats ignore notices or
     the hook is off. "Compactions" splits them by starter: harness, seat, or seat hook (`autoCompact`). `aos session compact-payback` gives their net cost;
   - turn waste ("Turn waste"): a role with most turns at one tool call (reads not batched); turns and tokens
     past its compact point (from each seat's record, else the current config); repeated reads and their top paths;
     messages per seat-hour and the share that repeat the standing rule (`AOS_DIGEST_STANDING_RULE`); shell commands
     that start with `export AOS_`; wakes per seat-hour and turns per wake by source; the cost split;
   - deviations ("Deviations"): recorded `pick --use` deviations and their source, and seats that ran another
     model or effort than `pick` printed with no record;
   - cache TTL drift: a group's TTL differs from `AOS_EXPECT_CACHE_TTL`;
   - a role or skill whose weighted tokens grew since the last digest;
   - whole-suite runs (the `AOS_HEAVY_RECIPES` commands with no path; none when that key is empty) by implementers
     or reviewers (Whole-suite runs) against {{AOS_DOC_TESTING}}, "Test economy": find the brief or doc line that
     asked for them;
   - a session with no role skill that ran whole suites ("Sessions with no role skill that ran a whole suite").
     Find the brief that started it. Check that the brief opened with `Use the <role> skill.`;
   - when the digest has a test-run usage section (the repo sets `AOS_TEST_USAGE_CMD`; test-broker's
     `test-broker-usage/2`): test runs that fell back to this machine (by `whereReason`), a provider's billed
     units over its day target ("Today, by provider"), or long test waits.

## Other questions

| Question | Run |
| :--- | :--- |
| Tokens by tool, skill, model or subagent type over dates | `aos session analyze-transcripts --since YYYY-MM-DD --until YYYY-MM-DD` |
| One session's Bash command families by output size | `aos session analyze-bash-tools <session-id>` |
| One session's wall time: model, tools, idle, test runs | `aos session analyze-wallclock <session-id> [--agent <substr>]` |
| A model swap's cost (same tokens, the other model's price) | `aos session cost-whatif price <digest.json> --swap <role>=<model>[:<effort>]` |
| Turns per effort at one PR size | `aos session cost-whatif effort <digest.json>` |
| Cites followed by a whole-file read; seats that read their required files | `aos session doc-reads <digest.json>` |
| Did compactions cost less than they saved (summary call + cache write after, against smaller reads) | `aos session compact-payback --since <time>` |
| A failing command's real output: each `sed`, `echo "==="` or fleet-script call in one session | Run `aos session analyze-sed-calls <session-id>`. For other calls use `analyze-echo-calls` or `analyze-aos-calls`. |

## Scheduling

The owner sets it: a daily task at a fixed time (`OP|schedule`, `../pr-protocol/runtime/t3.md`; UNSUPPORTED: the
owner runs it by hand) with the prompt `Use the pr-session-analyze skill.`, before the pr-skills-improve run
(pr-skills-improve, "Scheduling").

## Then stop

Print the digest's path, and stop. Never edit a skill, doc or issue: that is pr-skills-improve's job.
