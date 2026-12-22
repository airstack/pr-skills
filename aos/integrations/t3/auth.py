"""Private credential journal and OAuth lifecycle. Only lock holders mutate it."""
lazy import base64
import hashlib
import json
import os
lazy import secrets
import shutil
import stat
lazy import subprocess
import time
lazy from urllib.parse import parse_qs, urlsplit

from .transport import T3Error, identifier, left
from . import health, settings
lazy from .transport.mcp import exchange, T3MCP, HTTPError

CURRENT = "credential.json"
NEXT = "credential.next.json"
CALLBACK = "http://127.0.0.1/aos/callback"
CLEANUP = "revoke it in T3 under Settings → Sharing & access, then retry"
BLOCKED = "an earlier sign-in is not cleaned up · " + CLEANUP
AUTO = "pairing auto needs this machine's T3 server · use --pairing manual"


def fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()[:12]


def load_secret(root, name=CURRENT):
    if not settings.private(root):
        return {}
    try:
        fd = os.open(root / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {}
    with os.fdopen(fd) as file:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode != stat.S_IFREG | 0o600:
            raise T3Error("Unsafe T3 credential")
        return json.load(file)


def load_metadata(root):
    data = load_secret(root)
    current = (data.get("current") or {}).copy()
    if current:
        current["fingerprint"] = fingerprint(current.pop("token"))
    return dict(current=current, state=data.get("state", {}), retired=len(data.get("retired", [])))


def cli(deadline, *args):
    try:
        result = subprocess.run(["t3", *args], stdin=subprocess.DEVNULL, capture_output=True,
                                check=True, timeout=left(deadline))
        if args[-1] == "--json":
            return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise T3Error("T3 unavailable") from None


def request(url, deadline, **kwargs):
    return exchange(url, deadline, **kwargs)[0]


def descriptor(url, deadline):
    return identifier(request(settings.origin(url)+"/.well-known/t3/environment", deadline)["environmentId"])


def revoke(entry, deadline):
    if entry["expires_at"] <= time.time():
        return True
    try:
        endpoint = entry["revocation_endpoint"]
        if settings.origin(endpoint) != settings.origin(entry["issuer"]):
            return False
        request(endpoint, deadline, form=True, data=dict(token=entry["token"], token_type_hint="access_token"))
        return True
    except (OSError, ValueError):
        return False


def retired(entry):
    return {k: entry[k] for k in ("issuer", "revocation_endpoint", "token", "expires_at")}


def discard(root, entry, deadline):
    data = load_secret(root)
    if entry["token"] != (data.get("current") or {}).get("token") and not revoke(entry, deadline):
        if retired(entry) not in data.setdefault("retired", []):
            data["retired"].append(retired(entry))
            try:
                settings.save(root / CURRENT, data)
            except OSError:
                raise T3Error(BLOCKED) from None
    (root / NEXT).unlink(missing_ok=True)


def recover(root, deadline):
    if staged := load_secret(root, NEXT):
        discard(root, staged, deadline)


def retry(root, data, deadline):
    old = data.get("retired", [])
    keep = [item for item in old if not revoke(item, deadline)]
    if keep != old:
        data["retired"] = keep
        settings.save(root / CURRENT, data)


def scopes(access):
    result = ["orchestration:read"]
    if access != "read-only":
        result.append("orchestration:operate")
    if access == "full-access":
        result.extend(["settings:write", "source-control:write"])
    return result


def grant(scope):
    if "settings:write" in scope:
        return "full"
    if "orchestration:operate" in scope:
        return "operate"
    if set(scope) == {"orchestration:read"}:
        return "read"


def verify(entry, deadline):
    client = T3MCP(entry)
    try:
        result = client.call("t3_environment_read", {}, deadline)
        if result.get("environmentId") != entry["environment_id"]:
            raise T3Error("T3 environment mismatch")
    finally:
        client.close()


def authorize(meta, resource, code, access, deadline):
    client = request(meta["registration_endpoint"], deadline, data=dict(
        client_name="aos", redirect_uris=[CALLBACK], token_endpoint_auth_method="none"))
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe()
    common = dict(client_id=client["client_id"], redirect_uri=CALLBACK, resource=resource)
    reply = request(meta["issuer"].rstrip("/")+"/oauth/mcp/decision", deadline, data=dict(
        authorization=dict(common, response_type="code", state=state, code_challenge=challenge,
                           code_challenge_method="S256"),
        decision={"_tag": "pairing-code", "access": access, "code": code}))
    redirect = urlsplit(reply["redirectTo"])
    query = parse_qs(redirect.query)
    if (redirect._replace(query="").geturl() != CALLBACK or "error" in query
            or query.get("state") != [state] or query.get("iss") != [meta["issuer"]]):
        raise T3Error("T3 sign-in refused")
    return request(meta["token_endpoint"], deadline, form=True, data=dict(
        common, grant_type="authorization_code", code=query["code"][0], code_verifier=verifier))


def pair(root, cfg, deadline, *, enable=False, code=None, warnings=None):
    if (root / NEXT).exists():
        raise T3Error(BLOCKED)
    auto = cfg["pairing"] == "auto"
    url, access = cfg["url"], cfg["access"]
    if auto and not settings.local(urlsplit(url).hostname):
        raise T3Error(AUTO)
    base = settings.origin(url)
    env = descriptor(url, deadline)
    present = bool(shutil.which("t3"))
    if (auto or present) and health.environment(root, deadline, force=True) != env:
        raise T3Error(AUTO if auto else "this URL is a different T3 environment than this machine's agents use")
    resource = request(base+"/.well-known/oauth-protected-resource/mcp", deadline)
    issuer = resource["authorization_servers"][0]
    if settings.origin(issuer) != base:
        raise T3Error("T3 issuer mismatch")
    meta = request(base+"/.well-known/oauth-authorization-server", deadline)
    if meta["issuer"] != issuer or any(settings.origin(v) != base for k, v in meta.items() if k.endswith("_endpoint")):
        raise T3Error("T3 issuer mismatch")
    endpoint = meta["revocation_endpoint"]
    if settings.origin(resource.get("resource", url)) != base:
        raise T3Error("T3 issuer mismatch")
    config = root / "config.jsonc"
    old = config.read_bytes() if config.exists() else None
    data = load_secret(root)
    session = entry = None
    changed = promoted = False
    try:
        if auto:
            flags = [arg for scope in ["access:write", *scopes(access)] for arg in ("--scope", scope)]
            session = cli(deadline-1, "auth", "session", "issue", *flags, "--ttl", "5m", "--label", "aos: pairing", "--json")
            cleanup_deadline = deadline
            deadline -= 1
            code = request(base+"/api/auth/pairing-token", deadline, token=session["token"],
                           data=dict(access=access, label="aos"))["credential"]
        if not code:
            raise T3Error("Manual pairing requires --code -")
        reply = authorize(meta, resource.get("resource", url), code, access, deadline)
        now = time.time()
        entry = dict(settings=settings.identity(cfg), issuer=issuer, revocation_endpoint=endpoint,
                     environment_id=env, cli_present=present, token=reply["access_token"],
                     issued_at=now, expires_at=now + 30 * 86400)
        settings.save(root / NEXT, entry)
        # Stage with the maximum lifetime so even malformed replies are recoverable.
        lifetime = reply.get("expires_in")
        if type(lifetime) is not int or not 0 < lifetime <= 30 * 86400:
            raise T3Error("Invalid T3 sign-in lifetime")
        entry["expires_at"] = now + lifetime
        entry["grant"] = grant(reply["scope"].split())
        if entry["grant"] != grant(scopes(access)) or reply["token_type"].lower() != "bearer":
            raise T3Error("T3 sign-in grant mismatch")
        verify(entry, deadline)
        if enable:
            changed = True
            settings.save_machine(root, cfg)
        if data.get("current"):
            data.setdefault("retired", []).append(retired(data["current"]))
        data.update(current=entry, state=dict(credential="ok", renewal=dict(
            last_attempt=None, failures=0, last_reason=None)))
        settings.save(root / CURRENT, data)
        promoted = True
        (root / NEXT).unlink()
        retry(root, data, deadline)
        health.update(root, deadline)
    finally:
        try:
            if entry and not promoted:
                try:
                    if changed:
                        if old is None:
                            config.unlink(missing_ok=True)
                        else:
                            settings.save(config, old)
                finally:
                    discard(root, entry, deadline)
        finally:
            if session:
                try:
                    cli(cleanup_deadline, "auth", "session", "revoke", identifier(session["sessionId"]))
                except (T3Error, KeyError, TypeError):
                    if warnings is not None:
                        warnings.append("T3 temporary pairing session expires in 5 min")


def disable(root, cfg, deadline):
    data = load_secret(root)
    entries = data.get("retired", [])
    if data.get("current"):
        entries.append(data["current"])
    settings.save_machine(root, dict(cfg, enabled=False))
    failed = [item for item in entries if not revoke(item, deadline)]
    (root / CURRENT).unlink(missing_ok=True)
    return ["T3 sign-in may still be active · " + CLEANUP] if failed else []


def maintain(root, deadline):
    if deadline <= time.monotonic() or not settings.machine(root)["enabled"]:
        return
    with settings.lock(root, "pair.lock", 0):
        cfg = settings.machine(root)
        recover(root, deadline)
        if not cfg["enabled"]:
            return
        data = load_secret(root)
        retry(root, data, deadline)
        health.environment(root, deadline)
        current = data.get("current")
        if not current or cfg["pairing"] != "auto" or current["settings"] != settings.identity(cfg):
            return
        state = data["state"]
        renewal = state["renewal"]
        remaining = current["expires_at"]-time.time()
        renew = remaining <= 432000 and time.time()-(renewal["last_attempt"] or 0) > 600
        suspect = health.read(root).get("breaker", {}).get("reason") == "sign-in rejected"
        if state["credential"] != "ok" or not (renew or suspect):
            return
        if renew:
            renewal["last_attempt"] = time.time()
            settings.save(root / CURRENT, data)
        try:
            if remaining > 300:
                try:
                    verify(current, deadline)
                except HTTPError as error:
                    if error.status != 401:
                        raise
                    if current["expires_at"]-time.time() > 300:
                        state["credential"] = "rejected"
                        settings.save(root / CURRENT, data)
                        return
                health.update(root, deadline)
            if renew:
                pair(root, cfg, deadline)
        except (ValueError, OSError, KeyError, TypeError, IndexError):
            if renew and load_secret(root).get("current") == current:
                updated = load_secret(root)
                renewal.update(failures=renewal["failures"]+1, last_reason="sign-in failed")
                updated["state"] = state
                settings.save(root / CURRENT, updated)
