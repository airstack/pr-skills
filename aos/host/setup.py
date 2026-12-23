"""Setup runs before managed resolution. Never create state on ordinary calls."""

import json
import sys
from contextlib import nullcontext
from pathlib import Path

from aos import VERSION
from aos.arguments import argument_parser

from . import config, installation, pin, projects, skills


def initialize(words):
    parser = argument_parser(
        prog="aos project init", allow_abbrev=False, exit_on_error=False
    )
    parser.add_argument("--exact", action="store_true")
    parser.add_argument("--alias")
    parser.add_argument("--id")
    parser.add_argument("--name")
    opts = parser.parse_args(words)
    cwd = Path.cwd()
    file = installation.project_file(cwd)
    if opts.exact and file.exists():
        existing = config.load(file).get("aos")
        if existing and pin.SERIES.fullmatch(pin.project_pin(existing)):
            release = installation.previous(existing) or VERSION
            raise ValueError(f'Already pinned to series {existing}. '
                             f'Run scripts/install.sh "{file.parents[2]}" v{release} --exact.')
    machine = config.home() / "machine.json"
    alias = opts.alias or (
        projects.identity(machine)["alias"]
        if machine.exists()
        else input("Machine alias: ").strip()
    )
    config.label(alias)
    path = file.parent
    if VERSION:
        with projects.locked():
            data = config.load(file) if file.exists() else {}
            current = pin.project_pin(data.get("aos", VERSION if opts.exact else pin.series(VERSION)))
            version = current
            if pin.SERIES.fullmatch(current):
                previous = installation.previous(current)
                version = previous or VERSION
                if not previous:
                    installation.select(current, version)
            with installation.runtime(version, False):
                installation.prepare(file, current, version)
    if opts.id:
        config.label(opts.id)
        path.mkdir(parents=True, exist_ok=True)
        settings = config.load(file) if file.exists() else {}
        if "id" not in settings:
            if not file.exists():
                settings.update(installation.DOC_DEFAULTS)
            settings["id"] = opts.id
            installation.write(file, json.dumps(settings) + "\n")
        runtime = path / "runtime.jsonc"
        if not runtime.exists():
            defaults = {"roles": {"*": {"startup": {"inject": ["@protocol"]}}}}
            runtime.write_text(json.dumps(defaults if "protocol" in settings.get("docAliases", {}) else {}) + "\n")
    layers = config.checkout(cwd)
    project = layers["project"]["id"]
    if opts.id and project != opts.id:
        raise ValueError("Project ID mismatch")
    registry = config.home() / "projects.json"
    name = opts.name or projects.read_registry(registry).get(project, project)
    projects.register(cwd, alias, name)
    print(f"Registered {project} on {alias}")
    from aos.integrations.t3 import advice

    if item := advice.suggestion(config.home() / "t3", layers):
        print(advice.line(item))
    return 0


def restore(words, warn):
    """Build a verified replacement alongside the stopped project. Never swap it live."""
    from contextlib import closing

    from aos.core import backup, store, sync

    from .registry import build

    parser = argument_parser(
        prog="aos project restore", allow_abbrev=False, exit_on_error=False
    )
    parser.add_argument("bundle", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--ledger", type=Path)
    args = parser.parse_args(words)
    layers = config.checkout(Path.cwd(), warn=warn)
    project = layers["project"]["id"]
    bundle = args.bundle.resolve()
    destination = args.destination.absolute()
    manifest = backup.verify(bundle, project)
    machine = projects.identity(config.home() / "machine.json")
    if projects.identity(bundle / "machine.json")["id"] != machine["id"]:
        raise ValueError("Machine identity mismatch")
    settings = config.MACHINE | config.load(bundle / "config.jsonc")
    config.validate("machine", settings)
    backup.restore(bundle, destination, project)
    with closing(store.Store(destination, project)) as target:
        if args.ledger:
            with closing(store.Store(args.ledger.absolute(), project)) as ledger:
                layers.update(directory=str(ledger.root), machine=settings)
                resolved = projects.Resolved(layers)
                target.routing = build(resolved, ledger.root).routing
                policy = sync.Policy(
                    **{key: settings[key] for key in vars(sync.Policy())}
                )
                backup.reconcile(target, resolved.providers, policy, ledger=ledger)
        pending = target.db.execute(
            "SELECT count(*) FROM outbox WHERE quarantine"
        ).fetchone()[0]
        print(
            f"Verified {manifest['identity'][1]} · staged {destination} · {pending} messages quarantined"
        )
    return 0


def parser():
    cli = argument_parser(prog="aos setup", exit_on_error=False)
    commands = cli.add_subparsers(dest="action", required=True)
    commands.add_parser("steering", help="Preview role steering migration")
    for name in ("list", "prune", "install", "update"):
        command = commands.add_parser(name, exit_on_error=False)
        if name in ("install", "update"):
            command.add_argument("tag", nargs="?", metavar="TAG")
    fork = commands.add_parser("fork", exit_on_error=False)
    fork.add_argument("operation", nargs="?", metavar="DIR|apply|drop")
    fork.add_argument("--from", dest="base", metavar="VERSION")
    group = commands.add_parser("skills", exit_on_error=False)
    group.add_argument("operation", choices=("install", "update"))
    group.add_argument("tag", nargs="?", metavar="TAG")
    return cli


def selection_change(previous, version):
    def order(value):
        core, _, suffix = value.partition("-")
        parts = tuple((0, int(s)) if s.isdigit() else (1, s) for s in suffix.split("."))
        return int(core.split(".")[2]), not suffix, parts

    if not previous:
        return version
    downgrade = " (downgrade)" if order(version) < order(previous) else ""
    return f"{previous} → {version}{downgrade}"


def fork_update(root, launcher, version, dry_run):
    """Compare the installed commit even if the working branch has moved."""
    import shlex
    import subprocess
    import tempfile

    record = config.load(config.git_layout(root)[0] / "aos-fork.json")
    directory = Path(record["applied"])
    commit = installation.installed_commit(config.home() / "cli" / launcher)
    base = "v" + launcher.split("-fork.")[0]
    tag = "v" + version

    def git(repo, *args):
        return subprocess.check_output(["git", "-C", repo, *args], text=True, stderr=subprocess.DEVNULL).strip()

    try:
        with tempfile.TemporaryDirectory() as tmp:
            repo = directory
            target = f"refs/tags/{tag}"
            if not git(repo, "tag", "--list", tag):
                # Compare a newer release without changing the user's clone, even in a preview.
                git(directory, "clone", "--bare", "--shared", ".", tmp)
                git(tmp, "fetch", "--no-tags", git(directory, "remote", "get-url", "origin"), target)
                repo, target = tmp, "FETCH_HEAD"
            missing = git(repo, "log", "--oneline", "--right-only", "--cherry-pick",
                          f"{target}...{commit}", f"^{base}").splitlines()
    except (OSError, subprocess.CalledProcessError):
        raise ValueError(f"Kept {launcher}. Fetch {tag} in {directory} and retry, or run aos setup fork drop.") from None
    cd = f"git -C {shlex.quote(str(directory))}"
    lines = [f"Kept AOS {launcher}. Local commits missing from {tag}:",
             *(missing or ["None"]), f"Run {cd} fetch origin tag {tag} and {cd} rebase {tag}, then aos setup fork apply.",
             "Or run aos setup fork drop, then aos setup update."]
    return dict(version=version, fork=launcher, missing=missing, preview=dry_run), lines, []


def manage(words, dry_run):
    args = parser().parse_args(words)

    def describe(verb, subject):
        if dry_run:
            return f"Would {verb} {subject}"
        past = {"install": "Installed", "update": "Updated", "pin": "Pinned"}
        return f"{past[verb]} {subject}"

    action = args.action
    if action == "steering":
        from aos.docs.steering import migration
        proposal = migration(installation.project_file(Path.cwd()).parent)
        return proposal, [json.dumps(proposal, indent=2)], []
    if action == "skills":
        skills.destination(installation.project_file(Path.cwd()).parents[2])
    with nullcontext() if dry_run or action == "list" else projects.locked():
        if action == "fork":
            from .fork import manage_fork

            return manage_fork(args, dry_run)
        if action in ("list", "prune"):
            rows, warnings, cleanup = installation.inventory(action == "prune", dry_run)
            lines = []
            for row in rows:
                projects_text = ", ".join(row["projects"]) or "unpinned"
                detail = " · running" if row["running"] else ""
                if row["selected"]:
                    detail += f" · selected for {row['selected']}"
                if row["remove"]:
                    detail = " · would remove" if dry_run else " · removed"
                lines.append(
                    f"{row['version']} · {projects_text}{detail} · {row['commit']}"
                )
            for name in cleanup:
                lines.append(f"{'Would remove' if dry_run else 'Removed'} {name}")
            return (
                dict(versions=rows, preview=dry_run, cleanup=cleanup),
                lines or ["No installed versions"],
                warnings,
            )

        series = None
        if action != "install":
            path = installation.project_file(Path.cwd())
            root = path.parents[2]
            settings = config.load(path) if path.exists() else {}
            if "aos" not in settings:
                raise ValueError(
                    f"No AOS project at {root}. Run scripts/install.sh {root} vTAG from a release checkout."
                )
            current = pin.project_pin(settings["aos"])
            if pin.SERIES.fullmatch(current):
                series = current
        if action == "skills" and not args.tag:
            version = installation.selected(series) if series else current
            if not version:
                raise ValueError(f"No AOS {series} selected. Run aos setup update.")
        else:
            version = installation.target(args.tag, series)
        if series and action == "update":
            previous = installation.previous(series)
        if action == "update" and "-fork." in (launcher := installation.shim_version(root) or ""):
            return fork_update(root, launcher, version, dry_run)
        warnings = []
        with installation.runtime(version, dry_run, verify=action == "install") as (
            release,
            new,
        ):
            result = dict(version=version, install=new, preview=dry_run)
            lines = [
                describe("install", f"AOS {version}")
                if new
                else f"AOS {version} already installed"
            ]
            if action == "update":
                result["checkout"] = str(root)
                if series:
                    result["previous"] = previous
                    pins, warnings = installation.checkout_pins()
                    name = settings.get("id")
                    if not isinstance(name, str) or not config.NAME.fullmatch(name):
                        name = str(root)
                    affected = sorted(pins.get(series, set()) | {name})
                    result.update(series=series, projects=affected)
                    if not dry_run:
                        installation.select(series, version)
                    lines.append(f"Primary checkout {root}")
                    change = selection_change(previous, version)
                    lines.append(f"{'Would select' if dry_run else 'Selected'} AOS {change} "
                                 f"for {series} on this machine · {', '.join(affected)}")
                else:
                    if not dry_run:
                        installation.prepare(path, version)
                    result["previous"] = current
                    lines.append(describe("pin", f"AOS {version} in {path}"))
                if warning := skills.note(root, version, release):
                    warnings.append(warning)
            elif action == "skills":
                result["kept"] = skills.install(root, release, version, dry_run)
                warnings.extend(result["kept"])
                lines.append(describe(args.operation, f"skills {version} in {root}"))
            return result, lines, warnings


def bootstrap(consumer, tag, source, python, mode=""):
    version = installation.target(tag)
    path = installation.project_file(consumer)
    root = path.parents[2]
    with projects.locked():
        settings = config.load(path) if path.exists() else {}
        series = pin.series(version)
        old = pin.project_pin(settings.get("aos", series))
        if mode not in ("", "--exact", "--series"):
            raise ValueError("Expected --exact or --series")
        current = {"": old, "--exact": version, "--series": series}[mode]
        if old not in (series, version) and not (mode == "--series" and pin.series(old) == series):
            raise ValueError(
                "Different project pin. Use aos setup update to change it."
            )
        if current == series:
            installation.check_series(series, version)
            previous = installation.previous(series)
        with installation.runtime(version, False, source=source, python=python) as (
            release,
            _,
        ):
            if current == series:
                installation.select(series, version)
            installation.prepare(path, current, version)
            if current == series:
                pins, warnings = installation.checkout_pins()
                change = selection_change(previous, version)
                print(f"Selected AOS {change} for {series} on this machine · {', '.join(sorted(pins[series]))}")
                for warning in warnings:
                    print(warning, file=sys.stderr)
            if not skills.manifest(root)[0]:
                skills.install(root, release, version, False)
            elif warning := skills.note(root, version, release):
                print(warning, file=sys.stderr)
    print(f"Installed {tag} in {root}. Run .aos/aos project init in the primary checkout.")


if __name__ == "__main__":
    try:
        bootstrap(*sys.argv[1:])
    except (ValueError, OSError) as error:
        sys.exit(str(error))
