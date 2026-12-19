"""Bounded JSON with comments and trailing commas, preserving source positions."""

import math

_SPACE = " \r\n\t"


def _error(message, text, pos):
    import json

    return json.JSONDecodeError(message, text, pos)


def _clean(text):
    # Ignore delimiters inside strings. A comment is whitespace, so stripping
    # it cannot join adjacent numbers. Delay commas until the next token.
    chars = list(text)
    i = 0
    comma = None
    previous = None
    while i < len(text):
        c = text[i]
        if c in _SPACE:
            i += 1
            continue
        if text.startswith(("//", "/*"), i):
            if text[i + 1] == "*":
                end = text.find("*/", i + 2)
                if end < 0:
                    raise _error("unterminated comment", text, i)
                end += 2
            else:
                end = i + 2
                while end < len(text) and text[end] not in "\r\n":
                    end += 1
            while i < end:
                if text[i] not in "\r\n":
                    chars[i] = " "
                i += 1
            continue
        if c in "}]" and comma is not None:
            chars[comma] = " "
        comma = i if c == "," and previous not in ("[", "{", ",", None) else None
        previous = c
        i += 1
        if c == '"':
            while i < len(text):
                if text[i] == '"':
                    i += 1
                    break
                i += 2 if text[i] == "\\" else 1
    return "".join(chars)


def _object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate configuration key")
    return result


def _number(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite number")
    return value


class _Decoder:
    # Same hooks as json.loads. On CPython the built-in scanner lets the
    # native launcher avoid importing the encoder and regular expressions.
    strict = True
    object_hook = array_hook = None
    object_pairs_hook = staticmethod(_object)
    parse_int = int
    parse_float = parse_constant = staticmethod(_number)


def loads(text):
    if isinstance(text, bytes):
        text = text.decode("utf8")
    if len(text.encode("utf8")) > 65536:
        raise ValueError("configuration exceeds 64 KiB")
    clean = _clean(text)
    try:
        from _json import make_scanner

        start = len(clean) - len(clean.lstrip(_SPACE))
        value, end = make_scanner(_Decoder())(clean, start)
        if not clean[end:].strip(_SPACE):
            return value
    except (
        ImportError,
        AttributeError,
        TypeError,
        ValueError,
        StopIteration,
        RecursionError,
    ):
        pass
    # Portable fallback and standard diagnostics for malformed documents.
    import json

    try:
        return json.loads(
            clean,
            object_pairs_hook=_object,
            parse_float=_number,
            parse_constant=_number,
        )
    except RecursionError as exc:
        raise ValueError("configuration nesting too deep") from exc
