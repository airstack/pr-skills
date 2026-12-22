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
    parser.add_argument("--alias")
    parser.add_argument("--id")
    parser.add_argument("--name")
    opts = parser.parse_args(words)
    cwd = Path.cwd()
    machine = config.home() / "machine.json"
    alias = opts.alias or (
        projects.identity(machine)["alias"]
        if machine.exists()
        else input("Machine alias: ").strip()
    )
    config.label(alias)
    file = installation.project_file(cwd)
    path = file.parent
    if VERSION:
        with projects.locked():
            data = config.load(file) if file.exists() else {}
            version = pin.version(data.get("aos", VERSION))
            with installation.runtime(version, False):
                installation.prepare(file, version)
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
    group = commands.add_parser("skills", exit_on_error=False)
    group.add_argument("operation", choices=("install", "update"))
    group.add_argument("tag", nargs="?", metavar="TAG")
    return cli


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
        if action in ("list", "prune"):
            rows, warnings, cleanup = installation.inventory(action == "prune", dry_run)
            lines = []
            for row in rows:
                projects_text = ", ".join(row["projects"]) or "unpinned"
                detail = " · running" if row["running"] else ""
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

        if action != "install":
            path = installation.project_file(Path.cwd())
            root = path.parents[2]
            settings = config.load(path) if path.exists() else {}
            if "aos" not in settings:
                raise ValueError(
                    f"No AOS project at {root}. Run scripts/install.sh {root} vTAG from a release checkout."
                )
            current = pin.version(settings["aos"])
        version = (
            current
            if action == "skills" and not args.tag
            else installation.target(args.tag)
        )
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
                if not dry_run:
                    installation.prepare(path, version)
                result["previous"] = current
                lines.append(describe("pin", f"AOS {version} in {path}"))
                if warning := skills.note(root, version):
                    warnings.append(warning)
            elif action == "skills":
                result["kept"] = skills.install(root, release, version, dry_run)
                warnings.extend(result["kept"])
                lines.append(describe(args.operation, f"skills {version}"))
            return result, lines, warnings


def bootstrap(consumer, tag, source, python):
    version = installation.target(tag)
    path = installation.project_file(consumer)
    root = path.parents[2]
    with projects.locked():
        if path.exists() and config.load(path).get("aos", version) != version:
            raise ValueError(
                "Different project pin. Use aos setup update to change it."
            )
        with installation.runtime(version, False, source=source, python=python) as (
            release,
            _,
        ):
            installation.prepare(path, version)
            if not skills.manifest(root)[0]:
                skills.install(root, release, version, False)
    print(f"Installed {tag}. Run .aos/aos project init in the primary checkout.")


if __name__ == "__main__":
    try:
        bootstrap(*sys.argv[1:])
    except (ValueError, OSError) as error:
        sys.exit(str(error))
