import os
import sys
import time

started = time.monotonic()

from aos import VERSION, release_fds

if __name__ == "__main__":
    release_fds()
    if sys.argv[1:2] in (["git"], ["gh"]):
        os.execvp(sys.argv[1], sys.argv[1:])
    if sys.argv[1:] == ["--version"]:
        print("aos " + ("v" + VERSION if VERSION else "0.10.0-dev"))
        sys.exit(0)
    from aos.host.cli import main

    sys.exit(main(sys.argv[1:], started=started))
