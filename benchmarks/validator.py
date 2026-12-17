"""Opt-in comparison of the bundled signal codec and a strict stdlib baseline."""

import json
import sys


def encode(value):
    return json.dumps(value, separators=(",", ":")).encode()


def baseline(shape):
    import re
    from collections import namedtuple

    order = namedtuple("Directive", "type board comment lane")
    vote = namedtuple("Attestation", "type pr head plan reviewer verdict")
    digest = re.compile("[0-9a-f]{16}")
    head = re.compile("[0-9a-f]{40}")

    def number(n):
        return type(n) is int and 0 < n < 2**63

    order_fields = set(order._fields)
    vote_fields = set(vote._fields)

    def signal(row):
        if not isinstance(row, dict):
            raise TypeError("expected an object")
        if (
            row.get("type") == "board.directive"
            and row.keys() == order_fields
            and number(row["board"])
            and number(row["comment"])
            and digest.fullmatch(row["lane"])
        ):
            return order(**row)
        if (
            row.get("type") == "review.attested"
            and row.keys() == vote_fields
            and number(row["pr"])
            and head.fullmatch(row["head"])
            and digest.fullmatch(row["plan"])
            and digest.fullmatch(row["reviewer"])
            and row["verdict"] in ("LGTM", "NON-BLOCKING", "BLOCKS")
        ):
            return vote(**row)
        raise ValueError("invalid signal")

    def roundtrip(data):
        obj = json.loads(data)
        if shape == "result":
            return encode(signal(obj)._asdict())
        if shape == "batch" and isinstance(obj, list):
            records = [signal(item) for item in obj]
            return encode([item._asdict() for item in records])
        if shape == "export" and isinstance(obj, dict):
            entries = {k: signal(item) for k, item in obj.items()}
            return encode({k: item._asdict() for k, item in entries.items()})
        raise ValueError("invalid shape")

    return roundtrip


def codec(name, shape):
    if name == "stdlib":
        return baseline(shape)

    import msgspec

    from aos.plugins import Signal

    types = {"result": Signal, "batch": list[Signal], "export": dict[str, Signal]}
    read = msgspec.json.Decoder(types[shape]).decode
    write = msgspec.json.Encoder().encode
    return lambda wire: write(read(wire))


def fixtures():
    from pathlib import Path

    from aos.plugins.capture.reader import records

    sample = Path(__file__).resolve().parents[1] / "tests/fixtures/synthetic.jsonl"
    rows = list(records(sample))
    d = next(r for r in rows if r.get("action") == "directive")
    v = next(r for r in rows if r.get("source") == "review" and r["changed"])
    return (
        {
            "type": "board.directive",
            "board": d["target"],
            "comment": d["comment"],
            "lane": d["target_lane"],
        },
        {
            "type": "review.attested",
            **{k: v[k] for k in ("pr", "head", "plan", "reviewer", "verdict")},
        },
    )


def parity(order, vote):
    valid = [
        order,
        vote,
        dict(order, comment=2**63 - 1),
        dict(vote, verdict="BLOCKS"),
        dict(vote, verdict="NON-BLOCKING"),
    ]
    invalid = [b"{", b"null", b"[]", b"{}"]
    for obj in [order, vote]:
        invalid.append(encode(dict(obj, extra=0)))
        for key in obj:
            invalid.append(encode({k: v for k, v in obj.items() if k != key}))
            invalid.append(encode(dict(obj, **{key: None})))
    invalid.extend(encode(dict(order, board=x)) for x in [True, 0, -1, 2**63, "1", 1.0])
    invalid += [
        encode(dict(order, lane=order["lane"] + "\n")),
        encode(dict(vote, head=vote["head"] + "\n")),
        encode(dict(vote, verdict="MAYBE")),
    ]
    for name in ("stdlib", "msgspec"):
        check = codec(name, "result")
        for value in valid:
            if json.loads(check(encode(value))) != value:
                raise SystemExit(f"{name}: round-trip mismatch {value!r}")
        for data in invalid:
            try:
                check(data)
            except (ValueError, TypeError):
                continue
            raise SystemExit(f"{name}: accepted malformed record {data!r}")
    return {"valid": len(valid), "rejected": len(invalid)}


def warm(name, shape, wire):
    import statistics
    import timeit
    import tracemalloc

    check = codec(name, shape)
    if check(wire) != wire:
        raise SystemExit(f"{shape} output mismatch")
    # Corrupt only the last record so neither reader can stop at the first item.
    last = wire.rindex(b"}", 0, len(wire) - int(shape == "export"))
    bad = wire[:last] + b',"extra":0' + wire[last:]

    def reject():
        try:
            check(bad)
        except ValueError:
            return
        raise SystemExit(f"{shape}: accepted unknown field")

    n = max(2, min(3000, 600_000 // len(wire)))

    def micros(fn):
        return round(
            statistics.median(timeit.repeat(fn, number=n, repeat=5)) * 1e6 / n, 3
        )

    good_us = micros(lambda: check(wire))
    bad_us = micros(reject)
    tracemalloc.start()
    check(wire)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return {
        "bytes": len(wire),
        "roundtrip_us": good_us,
        "reject_us": bad_us,
        "mib_s": round(len(wire) * 1e6 / good_us / 2**20, 2),
        "traced_peak_bytes": peak,
    }


def child(name, action):
    """Same minimal Click harness for both codecs. No production store or authority."""
    import click

    check = codec(name, "result")

    @click.command()
    @click.option("--write", is_flag=True, help="Insert a validated record once.")
    def cli(write):
        data = check(sys.stdin.buffer.read())
        if write:
            import sqlite3
            from contextlib import closing

            with closing(sqlite3.connect(":memory:")) as db, db:
                db.execute("CREATE TABLE fact(id INTEGER PRIMARY KEY, body BLOB)")
                db.execute("INSERT OR IGNORE INTO fact VALUES(1,?)", (data,))
        sys.stdout.buffer.write(data)

    cli.main(
        args={"help": ["--help"], "read": [], "write": ["--write"]}[action],
        prog_name="probe",
    )


def cold(wire, samples):
    import math
    import subprocess
    from time import perf_counter_ns

    results = {}
    for action in ("help", "read", "write"):
        times = {"stdlib": [], "msgspec": []}
        for i in range(samples + 1):
            for name in reversed(times) if i % 2 else times:
                start = perf_counter_ns()
                output = subprocess.check_output(
                    [sys.executable, "-I", __file__, "child", name, action], input=wire
                )
                elapsed = (perf_counter_ns() - start) / 1e6
                if not output or (action != "help" and output != wire):
                    raise SystemExit("cold output mismatch")
                if i:
                    times[name].append(elapsed)
        for name, values in times.items():
            values.sort()
            results[f"{action}/{name}"] = {
                f"p{q}_ms": round(values[math.ceil(samples * q / 100) - 1], 2)
                for q in (50, 95)
            }
    return results


def main():
    import argparse

    import msgspec

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--samples",
        type=int,
        default=5,
        help="Fresh processes per codec and action. Use 20 or more for a tail estimate.",
    )
    count = parser.parse_args().samples
    if count < 1:
        parser.error("use at least one sample")
    order, vote = fixtures()
    print(
        json.dumps(
            {
                "python": sys.version.split()[0],
                "msgspec": msgspec.__version__,
                "parity": parity(order, vote),
            }
        )
    )
    payloads = {
        "result": vote,
        "batch": [order, vote] * 16,
        "export": {f"pr/{i}": dict(vote, pr=i) for i in range(1, 6145)},
    }
    for shape, obj in payloads.items():
        wire = encode(obj)
        for name in ("stdlib", "msgspec"):
            print(
                json.dumps({"shape": shape, "codec": name, **warm(name, shape, wire)}),
                flush=True,
            )
    print(json.dumps({"samples": count, "cold": cold(encode(vote), count)}))


if __name__ == "__main__":
    if sys.argv[1:2] == ["child"]:
        child(*sys.argv[2:])
    else:
        main()
