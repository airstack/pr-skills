"""One 64-process local fan-out, with an independent home and a hard stop."""

from contextlib import closing
import json
import signal
import time

from aos.core import claims
from aos.host.cli import Host
from aos.sdk import Instance
from .contention.run import setup, launch, receive, stats


def listener(layers, index, pipe):
    caller = Instance(layers["machine_id"], claims.identity(), str(index))
    with closing(Host(layers)) as host:
        pipe.send(caller)
        pipe.recv()
        text, _ = host.dispatch(
            ["inbox", "--wait", "--timeout", "15s", "--batch-window", "0"],
            instance=caller,
        )
        pipe.send(
            (
                time.monotonic(),
                "fanout" in text and text.endswith("This is your full inbox view."),
            )
        )


def run(layers):
    processes = []
    try:
        with closing(Host(layers)) as host:
            db = host.store.db
            author = Instance(layers["machine_id"], claims.identity(), "sender")
            for index in range(64):
                processes.append(launch(listener, layers, index))
            for pair in processes:
                caller = receive(pair, 10)
                host.dispatch(
                    ["inbox", "follow", "pr:19", "--until", "closed"], instance=caller
                )
                pair[1].send(True)
                time.sleep(0.005)
            limit = time.monotonic() + 5
            while db.execute("SELECT count(*) FROM waits").fetchone()[0] != 64:
                if time.monotonic() > limit:
                    raise TimeoutError("Could not arm 64 waiters")
                time.sleep(0.01)
            spans = []
            host.store.timing = lambda *span: spans.append(span)
            host.dispatch(
                ["inbox", "send", "pr:19", "fanout", "--local"], instance=author
            )
            committed = next(span[3] for span in spans if span[-1] == "committed")
            results = [receive(pair, 17) for pair in processes]
            count = db.execute(
                "SELECT count(*) FROM obligations WHERE opened IS NOT NULL AND shown_at IS NOT NULL AND closed IS NULL"
            ).fetchone()[0]
            outstanding = db.execute("SELECT count(*) FROM waits").fetchone()[0]
        host.writer.worker.wait(timeout=3)
        for process, _ in processes:
            process.join(1)
            assert process.exitcode == 0
        delays = [t - committed for t, ok in results if ok]
        print(
            json.dumps(
                dict(
                    waiters=64,
                    woken=len(delays),
                    open=count,
                    left=outstanding,
                    wake_ms=stats(delays),
                    elapsed_s=round(time.monotonic() - start, 3),
                )
            )
        )
        assert len(delays) == count == 64 and outstanding == 0
    finally:
        for process, pipe in processes:
            pipe.close()
            if process.is_alive():
                process.kill()
            process.join()


if __name__ == "__main__":

    def stop(*args):
        raise TimeoutError("60 s smoke limit")

    start = time.monotonic()
    signal.signal(signal.SIGALRM, stop)
    signal.alarm(58)
    with setup(True) as (_, layers, _):
        run(layers)
