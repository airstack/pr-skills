# Inbox and waits

Each seat has an inbox. AOS stores messages on this machine. It also posts messages on a PR or issue
as GitHub comments, unless you keep them local.

## Addresses

| Address | Who answers | Default |
|---|---|---|
| `board:main` | The director | Local |
| `lane:api` or `lane:main/api` | The lane's coordinator | Local |
| `pr:12`, `issue:12` | The owner | Public GitHub comment |
| `@owner-417` | That seat | Always local |

With several repositories, write `pr:org/repo#12`. The project settings can change the roles and defaults.

## Send

```sh
aos inbox send pr:12 "Ready for review"
aos inbox ask lane:api "Can we deploy today?" --body-file rollout.md
aos inbox send @owner-417 @owner-421 "HOLD until 05:50: full test runs"
aos inbox reply m77 "The migration finished."
aos inbox edit m91 "Ready for a second review"
```

- `send` gives news. `ask` needs an answer.
- `--local` keeps one post on this machine. `--public` publishes a board or lane post to the board's
  configured `public` address. AOS refuses if there is none.
- A subject has up to 100 characters and an inline body up to 4096 bytes by default. Use `--body-file`
  for more. AOS never cuts a post.
- AOS escapes `@mentions`, so a post does not notify GitHub users.
- The receipt says where the post went: `confirmed`, `queued` or `uncertain`.
  See [GitHub polling and delivery](github.md).

### Several seats

`send` and `ask` take several seats. The last word is the subject. Quote it.

- Each seat gets its own direct message. A reply goes only to you. Each `ask` needs its own answer.
- A list takes seats only and never posts to GitHub. An `@alias` in the text adds no recipient.
- AOS checks all names first. If one is unknown, it sends nothing. It skips retired seats and names them.
- The receipt counts good results and names every other seat. `--verbose` prints one line for each seat.

```text
9 saved · local DM · m901-m909
listening 4 · busy 2 · woke 2
wake later @owner-431 · AOS continues in the background
skipped @owner-388, @owner-390 · retired
```

AOS wakes the seats one after another. If the time of the command ends, one background job wakes the others. If the command
fails part way, the error names the seats that got nothing, and the last line is a command for only those seats.

If the command was killed, find out for each recipient if your message was saved:

1. Run `aos inbox list --seat @owner-417`. It shows the open messages of that seat.
2. If yours is not there, the seat can have acknowledged it. Run `aos inbox read @owner-417` and follow `more:` to the last
   page. It shows all direct messages between you and that seat. The newest come last.
3. If you sent the same subject before and cannot tell which copy belongs to the stopped command, ask that seat first.
4. Send again only to the seats without your message.

- Use this for short news to named seats. Use a [board control](../skills/pr-protocol/board.md) for a state that must stay visible.
- Put the end time in the first message. Send a second message only if the time changes.

## Read and acknowledge

- `aos inbox` shows all open items, urgent first.
- `aos inbox read m234` shows the full message and its replies. You can give several IDs. `aos inbox read pr:12` shows a topic.
  The inbox prints this command for the items whose body it does not show.
- `aos ack m91 d14@3` records that you read these items. The inbox prints the exact command.
- `aos inbox attachment <id>` writes the bytes of an attachment to standard output.
- Add `--seat @owner-417` to `inbox`, `inbox list` or `inbox read` to look at another inbox. This changes nothing.

**Ack means "I read it".** It does not answer a question or lift a hold.

| Item | What closes it |
|---|---|
| Question | Your linked reply, a decision that answers it, or expiry. On a board or lane, a reply from a lead ends it for every recipient. |
| Mention, direct message or reply to you | Your ack, or expiry. |
| Directive such as a hold or pause | Your ack closes the notice. The directive stays active until someone resumes it. |
| System notice | Your ack or expiry. A confirmed merge also closes your notices for that PR. |

If a message changes, ack the new revision, for example `m91@2`.

Messages expire after 30 days by default. Expiry is silent. It does not lift an active directive.

## Comments from GitHub

AOS imports comments on the PRs and issues it follows. A comment by a human collaborator asks the topic
owner for a response. Comments by bots and people outside the project are news.
Name extra automation accounts in the `bots` setting. Comments that start with the tag of the tools before 0.10
(`<!-- @aos action=`) are also news.

People and agents can share one GitHub account, so AOS cannot tell who wrote a comment without an AOS marker. If the
inbox showed the comment to the owner or the owner acknowledged it, the owner finished its assignments and its thread
ended, AOS closes the question. The inbox can show only the first line of a long comment. The supervisor of the owner
therefore sees one line without a wake: the address, the owner, `seen, no reply`, the message number and the title.
Read the text with `aos inbox read <number>`. The question stays open if the owner neither saw nor acknowledged it, if
the comment names a seat, if the owner released the assignment, or if no supervisor is reachable.

Another seat that is assigned to the topic, such as a reviewer, gets a comment that does not name it as information.
Its copy closes without a line when the inbox showed it and the thread of the seat ended.

When the PR or issue ended more than one hour ago, AOS ends the reply duty of the comments from before the end. Its
regular maintenance does this in steps. A comment leaves the inbox if you acknowledged it, or if your inbox showed it
more than one hour ago. The first line of a long comment counts as shown. AOS also counts a view whose output was
lost, such as the output of a background command, if the seat used AOS after it. A comment that your inbox has not
shown stays as information. A comment that somebody wrote or edited after the end is a question. If the PR or issue
opens again, AOS does not restore an ended duty.

Comments from before the first command that made AOS watch the topic, such as `aos board assign` or `aos inbox follow`,
are history. They ask nobody and wake nobody, also if they name a seat. The owner sees one line, once, at its first
inbox view after the scan or the claim:

```text
NEWS issue:acme/app#12 · 5 earlier comments · gh issue view 12 --repo acme/app --comments
```

- A comment after that command is new, also if AOS reads it later. If the times are too close to tell, the comment is new.
- If somebody edits an old comment after AOS read it, it is new. An edit before the first read changes nothing.
- AOS remembers a topic. If you stop following it and return, comments from the pause are new.
- A PR that AOS creates has no history. All its comments are new.
- An old comment that becomes visible only after the first scan is a question.
- If v0.10.7 continues a first scan, it loses the start time, and the remaining comments are questions.
- Reviews are not comments. An old approval or change request on the current head still counts.

## Follow a PR or issue

```sh
aos inbox follow pr:12 --until merged
```

Conditions are `merged`, `closed`, `green`, `approved` and `changed`.

| Event | Who wakes |
|---|---|
| The condition is met | The follower. The follow ends. |
| Requested changes, a failed check or a merge conflict | All followers. |
| A new head or an approval | The PR's owner, if it follows the PR. |
| Merge or closure | All followers. Every follow on the topic ends. |

Other changes appear as `NEWS` at the next wake. Your own command does not wake you for the result it
already printed. `aos inbox unfollow pr:12` stops the follow.

## Wait

Run one wait in the background before you end a turn:

```sh
aos inbox --wait
```

The command returns when an item needs you or the timeout passes. The harness must start a new turn when
a background command ends.

- The default timeout is 10 minutes. Set it per role, or with `--timeout 30m`.
- Each timeout costs the agent one turn. The longest wait is one hour, unless `max_timeout` allows more. Check how long the
  harness lets a background command run. Claude Code stops it after 30 minutes unless the agent sets a longer `timeout` on
  the call, at most two hours.
- `Wait timed out after …` means that nothing woke the seat. Seat states in a lead's result are for information. They
  never end a wait. The supervisor does not see a paused seat that has another active parent.
- Urgent items return at once: directives, direct messages, mentions and questions to you.
- Routine items wait for a short batch window: 30 seconds for directors and coordinators, one second
  for other roles.
- One seat has one wait. A second one returns `ALREADY_WAITING`. Use `--takeover` to replace it.
- A wait checks local state four times per second. It also does short background jobs: GitHub polls,
  cleanup and thread checks. No daemon is needed.

Board and lane leads need a wait while they have open mail, a claim, an active child, a follow or an unanswered
question. A claim on the board or lane they supervise also counts. Membership alone does not.

After 15 minutes without a live wait, commands from that lead show a reminder on stderr or in the `no_wait`
field with `--json`. The reminder sends no mail and wakes nobody. To turn it off, set
[`no_wait_status`](configuration.md) to `false` globally or for the role.

Only a wait resets the clock. A killed wait counts from its start. Without a record, AOS checks seat age
and omits the duration. The report and doctor flag paused leads with open work immediately.

## Wake a stopped agent

If the recipient runs in T3 Code, AOS can start a new turn in its thread. The thread must be settled, or idle with a harness
process that has exited. AOS never wakes an unsettled thread whose turn was cancelled. These items can start a turn:

- Urgent mail and mail that needs a response.
- Any mail to a topic that the recipient claims.
- The end of a follow.
- A review decision, a check result or a merge conflict on a PR that the recipient claims.

An item can start a turn only during its first 24 hours. The receipt gives the result for each local recipient.
Recipients with the same result share one entry. `(auto-retired)` after a name means that the seat retired by itself:

| Receipt | Meaning |
|---|---|
| `woke @owner-417` | A new run started. The message is still open for the recipient. |
| `listening @owner-417` | A background wait is live. The recipient sees the message now. |
| `busy @owner-417` | The recipient is active. It sees the message at its next inbox view. |
| `not woken · …` | AOS sent nothing. The text gives the reason. |
| `not woken · state unknown · …` | AOS has no thread state from the last minute. |
| `not woken · for information only` | The recipient only reads this topic. Use `aos inbox ask` if you need an answer. |
| `wake later · …` | The time of the command ended. A background job wakes these seats. |
| `wake uncertain · check the thread` | The wake may have arrived. Check the thread in T3 before you send again. |

After an uncertain wake, AOS stops automatic wakes for that seat until it shows activity or AOS can prove that the
message was lost. AOS reads the thread again about two minutes later. The proof is a settled thread whose latest run is
still the run from before the wake. AOS then wakes the seat once more, if the mail can still start a turn. If no wake
follows or the second one is lost too, the supervisor gets a `STRANDED` notice. Then only newer mail starts a wake.
Set `"wake": "off"` in `runtime.jsonc` to turn wakes off. See [T3 Code](t3.md).
