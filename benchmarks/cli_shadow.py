"""Record local AOS_CLI_SHADOW datagrams in the foreground, or summarize a stopped capture.

Use a fresh, private local directory. Writes cli.sock, current.jsonl and previous.jsonl.
No network access, environment configuration, commands, replay or fleet state access.
"""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import socket
import stat

LIMIT = 4 * 1024 * 1024
MAX_RECORD = 2048


def records(directory):
    for name in ("previous.jsonl", "current.jsonl"):
        path = directory / name
        if not path.is_file():
            continue
        try:
            stream = path.open("rb")
        except FileNotFoundError:
            continue  # The recorder rotated this segment.
        with stream:
            for line in stream:
                try:
                    yield json.loads(line)
                except (ValueError, RecursionError):
                    yield None  # A crash or a full disk can truncate the final line.


def report(rows):
    starts = {}
    exits = {}
    writes = Counter()
    routes = Counter()
    lost = invalid = 0
    for row in rows:
        if row is None:
            invalid += 1
            continue
        ident = row["id"]
        lost += row["lost"]
        if row["kind"] == "change":
            writes[row["source"]] += 1
        elif row["kind"] == "start":
            starts[ident] = row
        elif row["kind"] == "end":
            exits[ident] = row["exit"]
    for row in starts.values():
        level = "child" if row["parent"] else "root"
        routes[f"{level}/{row['entry']}/{row['route']}"] += 1
    return dict(
        starts=routes,
        changes=writes,
        unknown=sum(exits.get(i) is None for i in starts),
        orphan_ends=len(exits.keys() - starts.keys()),
        reported_lost=lost,
        invalid_lines=invalid,
    )


def record(directory):
    address = directory / "cli.sock"
    current = directory / "current.jsonl"
    previous = directory / "previous.jsonl"
    if any(directory.iterdir()):
        raise ValueError("use a fresh empty directory")
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.bind(str(address))
        try:
            print("Listening. Stop with Ctrl-C.", flush=True)
            size = 0
            while True:
                raw = sock.recv(MAX_RECORD + 1)
                if len(raw) > MAX_RECORD:
                    continue
                try:
                    row = json.loads(raw)
                    if row["schema"] != 1 or row["kind"] not in ("start", "end", "change"):
                        continue
                except (ValueError, KeyError, TypeError, RecursionError):
                    continue
                line = raw + b"\n"
                if size + len(line) > LIMIT:
                    current.replace(previous)
                    size = 0
                with current.open("ab") as stream:
                    stream.write(line)
                size += len(line)
        except KeyboardInterrupt:
            pass
        finally:
            address.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("record", "report"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    directory = args.directory
    info = directory.lstat()
    if (
        os.name != "posix"
        or not directory.is_absolute()
        or not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
        or len(os.fsencode(directory / "cli.sock")) >= 104
    ):
        parser.error("use a short absolute path to your private POSIX directory (mode 0700)")
    if args.action == "record":
        import signal

        # The foreground recorder promises Ctrl-C shutdown even under a job runner
        # that ignores or blocks SIGINT. Do this only in the standalone command.
        signal.signal(signal.SIGINT, signal.default_int_handler)
        if hasattr(signal, "pthread_sigmask"):
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGINT})
        record(directory)
    else:
        print(json.dumps(report(records(directory)), indent=2))


if __name__ == "__main__":
    main()
