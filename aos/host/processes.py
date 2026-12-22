"""The single-threaded fork server imports code only. It never opens a project."""

import multiprocessing as mp

mp.set_forkserver_preload([
    "aos.host.cli",
    "aos.core.claims",
    "aos.host.sync",
    "aos.plugins.foundation",
    "aos.adapters.github",
    "aos.adapters.fake",
    "hashlib",
    "urllib.parse",
    "email.utils",
])
workers = mp.get_context("forkserver")
