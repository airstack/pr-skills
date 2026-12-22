import re
from . import scrub


def typed_topic(value):
    if isinstance(value, str) and scrub(value) == value and re.fullmatch(r"(pr|issue):(?:[\w.-]+/[\w.-]+#)?[0-9]+", value):
        return value
