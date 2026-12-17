from time import monotonic, sleep


def until(check):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        if check():
            return
        sleep(0.01)
    raise AssertionError("watcher condition timed out")
