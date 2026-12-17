"""A client with only JSON and a pipe can retry a command across process restarts."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4


class Pipe(unittest.TestCase):
    def test_clean_process_and_lost_reply(self):
        name = "rpc" + uuid4().hex
        root = Path(__file__).resolve().parents[2] / "local"
        root.mkdir(exist_ok=True, mode=0o700)
        (root / name).mkdir(mode=0o700)
        self.addCleanup(shutil.rmtree, root / name)
        with tempfile.TemporaryDirectory() as cwd:
            args = [
                sys.executable,
                "-I",
                "-m",
                "aos",
                "--raw-json",
                "--workspace",
                name,
            ]

            def run(*command, rows=()):
                out = subprocess.run(
                    [*args, *command],
                    text=True,
                    check=True,
                    cwd=cwd,
                    timeout=5,
                    env={"HOME": cwd, "LANG": "C.UTF-8"},
                    input="".join(json.dumps(row) + "\n" for row in rows),
                    capture_output=True,
                )
                return [json.loads(line) for line in out.stdout.splitlines()]

            (meta,) = run("state", "describe")
            request = {
                "aos": 1,
                "v": 1,
                "fleet": meta["fleet"],
                "epoch": meta["epoch"],
                "op": "seat.bind",
                "caller": {"seat": "operator", "execution": "local"},
                "payload": {
                    "seat": "d",
                    "execution": "e",
                    "identity": "alex",
                    "role": "director",
                },
            }
            run("rpc", rows=[request])
            bad, wrong, retry = run(
                "rpc",
                rows=[
                    {**request, "v": 2},
                    {**request, "caller": {"seat": "d", "execution": "e"}},
                    request,
                ],
            )
            self.assertEqual(
                [r["code"] for r in (bad, wrong, retry)],
                ["unsupported_version", "caller_mismatch", "duplicate"],
            )
            self.assertEqual(retry["rev"], 1)
