"""Stable, stdlib-only entry for pr-telemetry. Always emits a single JSON value."""

import sys

sys.dont_write_bytecode = True


def main():
    import os
    from pathlib import Path

    for name in tuple(os.environ):
        if name.startswith("AOS_"):
            del os.environ[name]
    here = Path(__file__).resolve().parent
    source = here / "runtime" if here.name == ".aos-pr-skills" else here.parent
    # Import the stdlib-only projection without loading the CLI or its plugins.
    sys.path[:0] = [str(source), str(source / "aos/plugins")]
    from telemetry.adapter import dump, respond

    code, result = respond(sys.argv[1:])
    print(dump(result))
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001 - isolate all failures at the API boundary
        print('{"api":1,"error":"internal_error"}')
        sys.exit(2)
