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
def test_foreground_recorder():
    with tempfile.TemporaryDirectory(dir="/tmp") as d:
        process = subprocess.Popen([sys.executable, BENCH/"cli_shadow.py", "record", d], stdout=subprocess.PIPE)
        try:
            assert process.stdout.readline().startswith(b"Listening")
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
                for i in range(3):
                    client.sendto(json.dumps(dict(schema=1,kind="end",id=i,lost=1,exit=1)).encode(),d+"/cli.sock")
            # Wait for the receiver to process the queue before interrupting it.
            import time
            for _ in range(100):
                if len(list(cli_shadow.records(Path(d))))==3:
                    break
                time.sleep(0.01)
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=5)==0
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        assert not (Path(d)/"cli.sock").exists()
        result=cli_shadow.report(cli_shadow.records(Path(d)))
        assert result["orphan_ends"]==3 and result["reported_lost"]==3
