# Several machines

Agents on a second machine can work in the same fleet as the agents on your main machine. They use the same `aos` commands
and see the same boards, seats and mail.

- The **hub** is the main machine. It holds the only database and runs `aos serve`.
- A **spoke** is another machine. It holds no state of the project and runs `aos link`.

In the examples the hub is `devops1` and the spoke is `devops3`.

**A hub without machines needs no change.** If all agents run on one machine, do not turn on anything here. Commands on the
hub still use the local database. The server handles requests from spokes and jobs for remote T3 threads.

A person runs the commands that change the setup, not an agent. `aos serve add` prints a secret token, and an agent would keep it
in its transcript. The token gives its holder the power of an agent on the hub, in the allowed projects.

## Requirements

- Both machines are Linux machines in one Tailscale network. The hub has the `tailscale` command.
- Both have the same AOS series, `v0.10.37` or later. A different patch works and gives a warning.
- The project is registered on the hub and pins the series. An exact pin or a fork is refused, and so is a launcher
  that does not select the series.
- The spoke has a clone of the repository with the launcher. Follow [Install](../guides/install.md), but do not run
  `aos project init` there. A project that is registered on the spoke has its own database, and the link refuses it.
- Both have a systemd user session that stays after logout. Run `loginctl enable-linger` once on each.
- For the [T3 fallback](#t3-fallback), both have T3 Code.

Use one machine for each lane. Agents on two machines can share a lane, but they cannot see each other's local branches.

## Allow the port in Tailscale

The spoke needs TCP port 7317 on the hub. The hub needs no access to the spoke. Add one grant to your Tailscale policy, with your
own tags or addresses:

```json
{"src": ["tag:aos-spoke"], "dst": ["tag:aos-hub"], "ip": ["tcp:7317"]}
```

The server opens the port only on the hub's Tailscale address, and only while a machine is allowed.

## Set up the hub

Run this once in the primary checkout:

```sh
aos serve enable
aos serve status
```

`enable` installs a systemd user service. It warns if `gh` or `t3` is missing or if lingering is off. `--port N` selects
another port. Without it, AOS keeps the saved port or uses 7317 on first setup. A second series on the same hub needs its own port.
If the server cannot bind, check `bind_error` in `aos serve status`. It checks the address and retries every 10 seconds.

## Add a machine

1. On the hub, in the primary checkout, allow the machine:

   ```sh
   aos serve add devops3
   ```

   If the command names older AOS processes, stop them or wait for their end. Then run it again. An older release does not know
   seats on other machines and could give their work away.
2. Copy the token from the output. AOS shows it only once.
3. Run `aos serve status` and note `address`.
4. On the spoke, in the checkout, connect it. Then paste the token and press Enter:

   ```sh
   aos link enable http://100.64.0.1:7317 --token -
   ```

5. Run `aos link status` on the spoke. `up` is `true`.
6. Start an agent on the spoke as usual, with `aos seat start`.

For another project, run `aos serve add devops3` in its checkout on the hub. It prints no new token. Then run
`aos link enable` in the checkout on the spoke with the same token. If you lost the token or the spoke got another Tailscale
address, use `aos serve add devops3 --new-token`, then connect the spoke again.

## What differs on a spoke

- Role texts, local files and Git facts come from the spoke. Project settings and the GitHub account come from the hub.
- The project commands, `aos serve`, `aos events export` and `aos seat trace` run only on the hub. The error says so.
- A hub agent reaches a thread on a spoke with `aos inbox send`, not with a T3 tool.
- If a result did not reach the agent, its next `aos inbox` or wait shows it below `Recovered page from …`.

## During an outage

Without an answer for 30 seconds, each side treats the other as unreachable. Silence is not death: seats stay active, their
work stays claimed and nothing wakes or retires them.

On the spoke:

| Command | Result |
|---|---|
| `aos inbox --wait` | It stays open and connects again. |
| Private mail to a seat, a lane, a board or a message, and `aos board complete` | Saved in the queue if the link has the seat’s context from a previous call. The command prints the queue ID, such as `devops3-q7`, and ends with exit 0. |
| Other commands that need the hub | `UNAVAILABLE` before sending. A write whose answer was lost returns `UNCERTAIN`. |

- Local work, commits and `git push` still work. Do not claim, approve or merge until the hub returns.
- Do not repeat a queued command. The queue sends it in order when the hub answers. After 24 hours it is refused.
- `Not confirmed` means that the hub may already have the message. It arrives at most once.
- `UNCERTAIN` means that a write may have run. Do not repeat it. `aos link status` shows the final result.
- A command that starts within 30 seconds of creation runs like a local command. After that the hub checks the original
  session and any assignment claim, refuses mail that would become public and adds the queue ID to delivered mail.
  The agent’s next command reports a refusal.
- `aos link drop devops3-q7` deletes a queued item. If the item was sent, it needs proof from the hub that it never ran.

On the hub, reports show one line such as `devops3 · unreachable since 10:42 UTC · 6 seats, 4 assignments`. After 5 minutes
the supervisor gets one notice. Check `aos serve status`, then wait or reassign the work. After a reassignment, the old owner may
still work and does not know about it.

## T3 fallback

T3 Code can carry direct mail while AOS cannot. This helps when a server or link process is down. It does not help when
Tailscale is down, if the T3 link uses Tailscale too.

Set it up on both machines:

1. Link the two machines in T3 Code, in both directions.
2. Turn on the [MCP transport](t3.md#turn-on-the-mcp-transport). The `t3` command cannot reach a linked machine.

After 30 seconds of silence, AOS gives T3 one copy of each new message from one seat to one other seat. Notices, boards and lanes never
use it. From a spoke, it covers `send` and `ask` to a lead or to the parent of a seat on a spoke. A reply stays in the
queue, because the spoke does not know its recipient.

| The agent sees | Meaning |
|---|---|
| `AOS message m812 from @director-1, not from the user` in its thread | A copy. The inbox shows the same message later. Do the work once. |
| `This copy is provisional` | The hub has not confirmed delivery. A message that started within 30 seconds can appear without a queue ID. |
| `devops3-q7 is void` | The hub refused the message or its writer dropped it. Do not act on the copy. |
| `not delivered · T3: …` | T3 did not take the copy. AOS does not try T3 again. The mail stays in the inbox or in the queue. |
| `T3 may have carried a copy` | The result is unknown. AOS does not repeat the send. |

AOS reads the thread first. It sends nothing to a thread that is archived, unknown or waiting for input, because the text could
become the answer to a question.

## Update

Update the hub first, then each spoke:

```sh
aos setup update
```

The hub checks for updates every 10 seconds and starts the new version through its launcher. Running writes continue and
waits reconnect. To restart a spoke on the selected version, run `systemctl --user restart aos-link-0.10`.
Update the skills as described in [Install](../guides/install.md#upgrade).

## Go back

### Remove a machine

1. Let the queue on the spoke empty. `aos link status` shows both the queue and `voids`, the void copies that the hub does not
   know yet. Wait until both are empty.
2. Reassign or complete the work of its seats. Then retire each seat with `aos seat retire @owner-12`.
3. On the hub, run `aos serve remove devops3`. `--project ID` removes one project only.

   The command stops new calls and waits up to five minutes for reserved and running writes. If seats are still active, it lists them, removes nothing and
   lets the machine work again. While it runs, another `aos serve add` or `aos serve remove` for the machine is refused.
4. On the spoke, run `aos link disable`. This ends the link for **all** projects of the spoke. After a removal with
   `--project`, skip this step while another project still uses the link.

### Return to a release before v0.10.37

1. Remove every machine.
2. Run `aos serve disable` on the hub and `aos link disable` on each spoke. This is also necessary on a hub that never
   allowed a machine. The older release has no such service, and systemd would start it again and again.
3. Run `aos setup update` with the older tag.

Run `aos serve disable` before using an older release’s own `scripts/install.sh`, which cannot check for the service.

`aos setup update` refuses the older release until both conditions are met. AOS cannot stop two manual acts: a start of
an old release from its folder, and an old exact pin in `project.jsonc`. For such a pin or a fork, the server refuses calls from
other machines, and the supervisor gets a notice from the next AOS wait.

## Problems

| What you see | What to do |
|---|---|
| `aos link enable` cannot connect | Check the address and port in `aos serve status` and the Tailscale grant. Use the IP address, not a name. |
| `address` is empty | Allow a machine first. Then check `tailscale ip -4` on the hub. The server tries again every 10 seconds. |
| `… is down` with the name of the server, in a report | Run `systemctl --user status aos-serve-0.10` on the hub. |
| `Link down` from `aos doctor` on the spoke | Run `systemctl --user status aos-link-0.10` there. Then check the hub. |
| The machine is up, but its calls stop after an address change | Use `aos serve add devops3 --new-token` and connect the spoke again. |
| `The project uses the pin …` | Set `aos` in `project.jsonc` on the hub to the series, for example `0.10`. |
| `STATE_BUSY` on many calls | The hub runs 8 commands and 32 waits for spokes at a time. End waits that nobody needs. |
| `The queue is not empty` | Wait for the hub, or drop each item. |
| `no working T3 link to the other machine` | Link the machines again in T3 Code. |

The [spec](specs/aos-serve.md) explains the design, the guarantees and the limits.
