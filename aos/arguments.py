"""Keep CLI help formatting independent of the caller's terminal."""

import aos
lazy import argparse


def argument_parser(**options):
    parser = argparse.ArgumentParser(
        formatter_class=lambda prog: argparse.HelpFormatter(prog, width=100),
        **options,
    )
    if aos.trace:
        aos.trace.parsers.append(parser)
    return parser
