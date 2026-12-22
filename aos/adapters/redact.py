"""Remove secrets from captured text. A published report also drops paths and names."""

import re

SECRETS = [
    (re.compile(p, flags), "<secret>")
    for p, flags in (
        (r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
        (r"\b(?:gh[opsur]_|github_pat_|glpat-|xox[a-z]-|sk-|npm_|AIza)[A-Za-z0-9_\-]{10,}", 0),
        (r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b", 0),
        (r"\beyJ[\w-]+\.[\w-]+(?:\.[\w-]*)?", 0),
        (r"(?<=://)[^\s/@]+(?=@)", 0),
    )
]
# Keep the name of a credential and drop its value.
HEADER = re.compile(r"(?i)\b(authorization\\?[\"']?\s*[:=]\s*\\?[\"']?(?:(?:bearer|basic|token)\s+)?|bearer\s+)[^\s\"'\\]{6,}")
ASSIGNED = re.compile(
    r"(?i)((?<![\w-])[\w-]*(?:token|secret|passw(?:or)?d|api[_-]?key|credential)\\?[\"']?\s*[=:]\s*\\?[\"']?)"
    r"(?!<secret>)[^\s\"'\\,;&|)]{8,}"
)
OPTION = re.compile(
    r"""(?i)(--[\w-]*(?:token|secret|password|api[_-]?key|credential)\s+["']?)[^\s"'\\,;&|)]+"""
)
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
THREAD = re.compile(r"\bt3-thread:[^\s)\"'\\]+|\b(?:thread|node|run|message|command|mcp):[\w%:.-]{16,}")
SHA = re.compile(r"(?<![0-9a-fA-F])([0-9a-f]{8})(?:[0-9a-f]{32}|[0-9a-f]{56})(?![0-9a-fA-F])")
ENCODED = re.compile(r"(?<![\w-])-(?:home|Users)-[\w-]+")
HOME = re.compile(r"(?:~|\$HOME|\$\{HOME\})(?=/)(?:/[\w.@%+~-]+)*/?")
# An absolute path starts where no word, URL or placeholder precedes the slash.
PATH = re.compile(r"(?:(?<![\w:/.~$}*?\])%-])|(?=/(?:home|Users)/))(?<!<trial>)(?<!<worktree>)(?<!<path>)/(?!/)[\w.@%+~-]+(?:/[\w.@%+~-]+)*/?")
SYSTEM = re.compile(r"/(?:dev|bin|usr|sbin|lib|proc)(?:/|\Z)")
USER = re.compile(r"/(?:home|Users)/([^/\s\"']+)")


def secrets(text):
    for rx, to in SECRETS:
        text = rx.sub(to, text)
    text = OPTION.sub(r"\1<secret>", text)
    return ASSIGNED.sub(r"\1<secret>", HEADER.sub(r"\1<secret>", text))


class Redactor:
    """Rewrite paths, repository slugs and secrets. Paths inside the trial clone stay readable."""

    def __init__(self, series, trial, slugs=(), cwds=()):
        name = re.escape(trial)
        stem = r"(?<![\w:.~$}])(?:~|\$HOME)?/(?:[\w.@%+~-]+/)*?"
        self.trial = (
            (re.compile(stem + rf"{re.escape(series)}/{name}(?![\w.])"), "<trial>"),
            (re.compile(stem + rf"\.t3/worktrees/{name}/[\w.-]+"), "<worktree>"),
        )
        owners = {s.split("/")[0] for s in slugs}
        words = [(s, "<repo>") for s in sorted(slugs, key=len, reverse=True)]
        words += [(s, "<owner>") for s in sorted(owners, key=len, reverse=True)]
        users = {u for c in cwds for u in USER.findall(c)} - {"root"}
        words += [(s, "<user>") for s in sorted(users, key=len, reverse=True)]
        self.words = [(re.compile(rf"(?<![\w-]){re.escape(w)}(?![\w-])"), to) for w, to in words]

    @staticmethod
    def path(match):
        text = match.group()
        if USER.fullmatch(text):
            return "<path>"
        if SYSTEM.match(text):
            return text
        # A single component such as /help is a command or a pattern, except for a known root.
        if text.count("/") == 1 and text not in ("/home", "/root", "/tmp", "/Users"):
            return text
        last = text.rsplit("/", 1)[-1]
        return "<path>/" + last if re.fullmatch(r"[\w-]+\.[a-z]{1,8}", last) else "<path>"

    def __call__(self, text):
        text = secrets(text)
        text = EMAIL.sub("<email>", text)
        text = THREAD.sub("<thread>", text)
        text = text.replace("file:///", "/")
        for rx, to in self.trial:
            text = rx.sub(to, text)
        text = HOME.sub(self.path, text)
        text = PATH.sub(self.path, text)
        text = ENCODED.sub("<path>", text)
        text = re.sub(r"\b(pr|issue):[\w.-]+/[\w.-]+#(\d+)", r"\1:#\2", text)
        for rx, to in self.words:
            text = rx.sub(to, text)
        return SHA.sub(r"\1", text)
