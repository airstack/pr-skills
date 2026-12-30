import fcntl
lazy import json
import os
from contextlib import closing, contextmanager
from pathlib import Path
lazy import tempfile

lazy from aos.core import location, store
lazy from aos.core.content import sync_dir

lazy from . import config
lazy from .catalog import TIMING, Providers


def has_link():
    import aos

    try:
        series = ".".join((aos.VERSION or "0.10").split(".")[:2])
        return (config.home() / "link" / series / "link.json").is_file()
    except ValueError:
        return False


def save(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as file:
        json.dump(value, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, path)
    sync_dir(path.parent)


def read_registry(path):
    """Keep the shared project ID to display name map unchanged."""
    if not path.exists():
        return {}
    try:
        data = config.load(path)
        for project, name in data.items():
            config.label(project)
            config.label(name)
        return data
    except ValueError:
        raise ValueError(
            f"Repair {path}. Expected project IDs mapped to names."
        ) from None


def identity(path):
    try:
        data = config.load(path)
        config.label(data.get("id"))
        config.label(data.get("alias"))
        return data
    except ValueError:
        raise ValueError(f"Repair {path}. Expected a machine ID and alias.") from None


def pin_roots(add=None):
    """Bootstrap can precede project IDs. Read the live ID and pin from each root."""
    path = config.home() / "checkout-pins.json"
    location.check(path, location.mounts())
    try:
        data = config.load(path) if path.exists() else {"roots": []}
        roots = data.get("roots")
        if not isinstance(roots, list) or any(
            not isinstance(root, str) or not Path(root).is_absolute() or "\x00" in root
            for root in roots
        ):
            raise ValueError
    except ValueError:
        raise ValueError(
            f"Repair {path}. Expected roots to list absolute checkout paths."
        ) from None
    if add is not None and str(add) not in roots:
        roots.append(str(add))
        save(path, data)
    return roots


def check_registered_directory(root, registry):
    try:
        root.lstat()
    except FileNotFoundError:
        raise ValueError(
            f"Registered project directory is missing: {root}. "
            f"Restore it or remove the {root.name} entry from {registry} "
            "and run aos project init to re-register."
        ) from None
    state = root / "state"
    try:
        state.lstat()
    except FileNotFoundError:
        raise ValueError(f"Missing project state directory. Restore {state}.") from None


@contextmanager
def locked():
    home = config.home()
    table = location.mounts()
    if not home.parent.exists():
        location.check(home.parent, table, directory=True)
        home.parent.mkdir(mode=0o700, parents=True)
    location.private(home, table, True)
    registry, machine = home / "projects.json", home / "machine.json"
    for path in (registry, machine, home / "register.lock"):
        location.check(path, table)
    fd = os.open(home / "register.lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "r+") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        yield table


def register(cwd, alias, name):
    config.label(alias)
    config.label(name)
    project = config.checkout(cwd)["project"]["id"]
    home = config.home()
    registry, machine = home / "projects.json", home / "machine.json"
    with locked() as table:
        if config.checkout(cwd)["project"]["id"] != project:
            raise ValueError("Project ID changed during registration")
        location.private(home / "projects", table, True)
        projects = read_registry(registry)
        root = home / "projects" / project
        if projects and not machine.exists():
            raise ValueError(f"Repair {machine}")
        ident = identity(machine) if machine.exists() else {"id": store.uid()}
        if project in projects:
            check_registered_directory(root, registry)
        else:
            if root.exists():
                raise ValueError(f"Repair conflicting directory {root}")
            store.create(root, project)
            save(root / "config.jsonc", {})
        with closing(store.Store(root, project)) as db:
            config.validate("machine", config.load(root / "config.jsonc"))
            save(machine, ident | {"alias": alias})
            projects[project] = name
            common, gitdir, top = config.git_layout(cwd)
            if common == gitdir and common != top / ".git":
                mapping = home / "checkouts.json"
                location.check(mapping, table)
                paths = config.load(mapping) if mapping.exists() else {}
                paths[str(common)] = str(top)
                save(mapping, paths)
            save(registry, projects)
            return db.identity


class Resolved(dict):
    """Keep provider instances out of the printable config."""

    def __init__(self, layers):
        super().__init__(layers)
        self.providers = Providers(
            Path(self["directory"]), self["project"]["adapters"], self
        )


def resolve(cwd=None, *, pinned=None, settings_only=False, warn=print):
    if pinned is not None:
        return Resolved(pinned)
    layers = config.checkout(cwd or Path.cwd(), warn=warn)
    table = load_settings(layers, settings_only)
    if settings_only:
        return layers
    root = Path(layers["directory"])
    path = root / "state/state.sqlite"
    location.check(path, table)
    if not path.is_file():
        raise ValueError(f"Repair missing {path}")
    with closing(store.Store(root, layers["project"]["id"])) as db:
        layers["database_uuid"] = db.identity[1]
    return Resolved(layers)


def machine_settings(layers, settings):
    sources = layers["sources"]
    effective = layers["machine"] = {}
    config.merge(effective, config.MACHINE, "built-in default", sources, "machine")
    for provider in layers["project"]["adapters"].values():
        if defaults := TIMING.get(provider):
            config.merge(effective, defaults, provider, sources, "machine")
    if settings is not None:
        config.merge(effective, config.load(settings), settings, sources, "machine")
    config.validate("machine", effective)


def adapter_defaults(layers):
    slots = layers["project"]["adapters"]
    if slots.get("forge") == "github":
        if "tracker" not in slots:
            slots["tracker"] = "github-issues"
            layers["sources"]["project.adapters.tracker"] = "GitHub adapter default"


def load_settings(layers, settings_only=False, inspecting=None):
    adapter_defaults(layers)
    project = layers["project"]["id"]
    home = config.home()
    root = home / "projects" / project
    table = location.mounts()
    registry, machine, settings = (
        home / "projects.json",
        home / "machine.json",
        root / "config.jsonc",
    )
    location.check(registry, table)
    projects = read_registry(registry)
    if project not in projects:
        raise ValueError(
            f"Project {project} is not registered. Run project initialization for {project}."
        )
    if settings_only:
        return
    check_registered_directory(root, registry)
    for directory in (
        home,
        home / "projects",
        root,
        root / "state",
        root / "messages",
        root / "messages/bodies",
        root / "messages/attachments",
    ):
        location.private(directory, table)
    if inspecting:
        inspecting("machine")
    for path in (machine, settings):
        location.check(path, table)
        if not path.is_file():
            raise ValueError(f"Repair missing {path}")
    machine_settings(layers, settings)
    sources = layers["sources"]
    ident = identity(machine)
    layers.update(
        directory=str(root),
        name=projects[project],
        machine_id=ident["id"],
        alias=ident["alias"],
    )
    sources.update(
        directory="home + committed ID",
        database_uuid=str(root / "state/state.sqlite"),
        name=str(registry),
        machine_id=str(machine),
        alias=str(machine),
    )
    return table
