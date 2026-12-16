"""Bounded foreground recording and gap accounting. No real command traffic."""

import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile

import pytest

BENCH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BENCH))
import cli_shadow


@pytest.mark.skipif(os.name != "posix", reason="POSIX local socket only")
@pytest.mark.parametrize("rotate", [False, True])
def test_foreground_recorder(rotate):
    with tempfile.TemporaryDirectory(dir="/tmp") as d:
        # A one-record segment exercises both rotations with three real datagrams.
        command = [sys.executable, "cli_shadow.py"]
        if rotate:
            # Noninteractive runners can pass down an ignored interrupt.
            command = [sys.executable, "-c", "import signal, cli_shadow as c; "
                       "signal.signal(signal.SIGINT, signal.SIG_IGN); c.LIMIT=64; c.main()"]
        process = subprocess.Popen([*command, "record", d], cwd=BENCH, stdout=subprocess.PIPE)
        try:
            assert process.stdout.readline().startswith(b"Listening")
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
                for i in range(3):
                    client.sendto(json.dumps(dict(schema=1,kind="end",id=i,lost=1,exit=1)).encode(),d+"/cli.sock")
            # Wait for the receiver to process the queue before interrupting it.
            import time
            for _ in range(100):
                if [r["id"] for r in cli_shadow.records(Path(d)) if r] == ([1, 2] if rotate else [0, 1, 2]):
                    break
                time.sleep(0.01)
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=5)==0
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        assert not (Path(d)/"cli.sock").exists()
        assert [r["id"] for r in cli_shadow.records(Path(d))] == ([1, 2] if rotate else [0, 1, 2])
        with (Path(d) / "current.jsonl").open("ab") as stream:
            stream.write(b'{"id":')
        result = cli_shadow.report(cli_shadow.records(Path(d)))
        assert result["orphan_ends"] == result["reported_lost"] == (2 if rotate else 3)
        assert result["invalid_lines"] == 1
