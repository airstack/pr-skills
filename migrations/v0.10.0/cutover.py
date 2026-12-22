"""Back up 0.8, check it before removal, and return to it. Copies or moves files. Never deletes one.

Run from the primary checkout with Python 3.15:
  cutover.py backup BACKUP (--repository OWNER/REPO | --no-fleet) [--file PATH]...
  cutover.py check BACKUP      compare the installed 0.8 files with the lock, list what to remove
  cutover.py new-id BACKUP ID  confirm that no project on this machine uses this ID
  cutover.py clear BACKUP      move uncommitted 0.10 files away, before git reset
  cutover.py restore BACKUP    put 0.8 state and private settings back, after git reset or git revert
Exit 0 means done, 1 means stop and read the message.
"""

import argparse
import filecmp
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from aos.host import config, pin, projects  # noqa: E402

HOME = ".aos-pr-skills"
SKILLS = ".agents/skills"
HELPER = SKILLS + "/pr-protocol/scripts/aos_env.py"
# Asked of the installed 0.8 helper, so its own rules decide: environment, both env files, `~` and the primary checkout.
ASK = """import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import aos_env
here = Path.cwd()
print(json.dumps(dict(primary=str(aos_env.primary_root(here)), state=os.path.abspath(aos_env.aos_dir(here)),
                      lock=os.path.abspath(aos_env.lock_file(here)), env=os.path.abspath(aos_env.env_file(here)))))"""


class Stop(Exception):
    pass


def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def load(backup):
    try:
        return json.loads((backup / "backup.json").read_text())
    except (OSError, ValueError):
        raise Stop(f"No finished backup in {backup}. Run backup first.") from None


def save(backup, data):
    draft = backup / "backup.draft"
    draft.write_text(json.dumps(data, indent=2) + "\n")
    draft.replace(backup / "backup.json")


def registered():
    return dict(projects.read_registry(pin.home() / "projects.json"))


def tree(root):
    """Relative path to content for each file and link. Ignore Python caches."""
    return {
        str(path.relative_to(root)): os.readlink(path).encode() if path.is_symlink() else path.read_bytes()
        for path in root.rglob("*")
        if "__pycache__" not in path.parts and (path.is_symlink() or path.is_file())
    }


def copy(source, target):
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, target, symlinks=True)
        if tree(source) != tree(target):
            raise Stop(f"Copy of {source} differs. Stop writers and use a new backup directory.")
    else:
        shutil.copy2(source, target)
        if not filecmp.cmp(source, target, shallow=False):
            raise Stop(f"Copy of {source} differs")


def move(source, target):
    if os.path.lexists(target):
        raise Stop(f"{target} exists. Move it aside first.")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(source, target)


def hook_files(root):
    """Settings that the guide asks people to edit. Git cannot restore those outside the checkout."""
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    codex = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    return [
        root / ".gitignore", root / "t3.json",
        root / ".claude/settings.json", root / ".claude/settings.local.json",
        root / ".codex/config.toml", root / ".codex/hooks.json",
        claude / "settings.json", codex / "config.toml", codex / "hooks.json",
    ]


def backup(root, dest, args):
    if (dest / "backup.json").exists():
        raise Stop(f"{dest} already holds a finished backup")
    if any(dest.iterdir()):
        raise Stop(f"{dest} is not empty. Use a new directory.")
    if dest.is_relative_to(root):
        raise Stop("Put the backup outside the checkout")
    if not (root / HELPER).is_file():
        raise Stop(f"No 0.8 installation: {HELPER} is missing")
    answer = subprocess.run([sys.executable, "-B", "-c", ASK, str(root / HELPER).removesuffix("/aos_env.py")],
                            capture_output=True, text=True)
    if answer.returncode:
        raise Stop("The 0.8 helper cannot find its state: " + answer.stderr.strip().splitlines()[-1])
    found = json.loads(answer.stdout)
    if Path(found["primary"]).resolve() != root:
        raise Stop(f"Run this in the primary checkout: {found['primary']}")
    state, lock, env = (Path(found[key]) for key in ("state", "lock", "env"))
    if state.is_symlink():
        raise Stop(f"{state} is a link. Use the real directory as AOS_DIR.")
    if root.is_relative_to(state):
        raise Stop(f"{state} contains the checkout")
    fleet = state / "fleet.json"
    if args.no_fleet:
        if fleet.exists():
            raise Stop(f"{fleet} exists. Name its repository with --repository.")
    else:
        try:
            repository = json.loads(fleet.read_text())["repository"]
        except (OSError, ValueError, KeyError, TypeError):
            raise Stop(f"No fleet in {state}. Check AOS_DIR, or use --no-fleet if none was started.") from None
        if not isinstance(repository, str) or repository.lower() != args.repository.lower():
            raise Stop(f"{state} belongs to {repository}")
    if not lock.is_file():
        raise Stop(f"No lock at {lock}")
    copy(root / SKILLS, dest / "skills")
    inside = state.is_relative_to(root / HOME)
    shutil.copytree(root / HOME, dest / "aos-pr-skills", symlinks=True,
                    ignore=lambda folder, names: [n for n in names if inside and Path(folder, n) == state])
    copy(lock, dest / "lock")
    files = []
    extra = [Path(p).expanduser().absolute() for p in args.file]
    for path in extra:
        if not path.is_file():
            raise Stop(f"No file {path}")
    custom = [] if env.is_relative_to(root / HOME) or not env.is_file() else [env]
    for path in dict.fromkeys([*hook_files(root), *custom, *extra]):
        if path.is_file():
            name = f"files/{len(files)}-{path.name}"
            copy(path, dest / name)
            files.append([str(path), name])
    exported = sorted(k for k, v in os.environ.items() if k.startswith("AOS_") and v)
    data = dict(commit=git("rev-parse", "HEAD").strip(), root=str(root), state=str(state), files=files,
                had_state=state.is_dir(), env=str(env), exported=exported, projects=registered(),
                link=os.path.lexists(root / ".claude/skills"))
    # The state moves last. A failure before this point leaves 0.8 as it was.
    draft = dest / "backup.draft"
    draft.write_text(json.dumps(data, indent=2) + "\n")
    if data["had_state"]:
        move(state, dest / "aos-state")
    draft.rename(dest / "backup.json")
    print(f"State: {state if data['had_state'] else 'none'}")
    print(f"Settings: {env}")
    for path, _ in files:
        print(f"Saved: {path}")
    if exported:
        print("Exported 0.8 settings: " + ", ".join(exported))
    print("Backup complete")


def check(root, dest, args):
    load(dest)
    want, rendered = {}, {}
    for line in (dest / "lock").read_text().splitlines():
        kind, _, rest = line.partition(" ")
        if kind in ("file", "rendered"):
            blob, _, path = rest.partition(" ")
            (want if kind == "file" else rendered)[path] = blob
    if not want:
        raise Stop("The lock lists no files")
    tracked = set(git("ls-files", "-z", SKILLS).split("\0"))
    edited, remove = [], []
    for path, blob in sorted(want.items()):
        file = root / path
        if not os.path.lexists(file):
            print(f"missing {path}")
            continue
        data = os.readlink(file).encode() if file.is_symlink() else file.read_bytes()
        if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != rendered.get(path, blob):
            edited.append(path)
        if path in tracked:
            remove.append(path)
        elif path.startswith(SKILLS):
            print(f"untracked {path} · remove it by hand")
    for path in sorted(tree(root / SKILLS)):
        if f"{SKILLS}/{path}" not in want:
            print(f"keep {SKILLS}/{path}")
    for path in edited:
        print(f"edited {path}")
    if edited and not args.accept_edits:
        raise Stop("These files differ from the release. Keep the changes you need. The backup has a copy of each. "
                   "Then repeat with --accept-edits.")
    if not remove:
        raise Stop("No tracked 0.8 skill files")
    (dest / "installed-files").write_text("\n".join(remove) + "\n")
    print(f"{len(remove)} files to remove")


def new_id(root, dest, args):
    data = load(dest)
    config.label(args.id)
    if args.id in registered() or os.path.lexists(pin.home() / "projects" / args.id):
        raise Stop(f"{args.id} is in use on this machine. Choose another ID.")
    save(dest, data | {"project": args.id})
    print(f"{args.id} is free")
    machine = pin.home() / "machine.json"
    if machine.exists():
        print(f"This machine already has the alias {projects.identity(machine)['alias']}")


def managed(root):
    """Files that the 0.10 installer owns, with the protocol directory at its configured place."""
    path = root / SKILLS / ".aos-skills"
    if not path.exists():
        return []
    data = json.loads(path.read_text())
    place = Path(data.get("pr", SKILLS + "/pr-protocol"))
    names = [place / n.removeprefix("pr-protocol/") if n.startswith("pr-protocol/") else Path(SKILLS, n)
             for n in data["files"]]
    return [*names, Path(SKILLS, ".aos-skills")]


def remember(root, dest, data):
    """Prefer the ID in the settings. After git revert only the ID from new-id is left."""
    path = root / ".aos/config/project.jsonc"
    if path.is_file():
        data["project"] = config.load(path).get("id") or data.get("project")
        save(dest, data)


def clear(root, dest, args):
    data = load(dest)
    if git("rev-parse", "HEAD").strip() != data["commit"]:
        raise Stop("The upgrade is committed. Use git revert, then restore.")
    remember(root, dest, data)
    for name in managed(root):
        if os.path.lexists(root / name):
            move(root / name, dest / "new" / name)
    if os.path.lexists(root / ".aos"):
        move(root / ".aos", dest / "new/.aos")
    if not data["link"] and (root / ".claude/skills").is_symlink():
        move(root / ".claude/skills", dest / "new/.claude-skills")
    print(f"Moved the 0.10 files to {dest / 'new'}. Now run: git reset --hard {data['commit']}")


def restore(root, dest, args):
    data = load(dest)
    state = Path(data["state"])
    if not (root / HELPER).is_file():
        raise Stop("The 0.8 files are not back. Run git reset or git revert first.")
    if (root / SKILLS / ".aos-skills").exists():
        raise Stop("0.10 skills are still installed. Run clear, or revert the upgrade commit.")
    remember(root, dest, data)
    if os.path.lexists(root / ".aos"):
        move(root / ".aos", dest / "new/.aos")
    for path in (dest / "aos-pr-skills").rglob("*"):
        target = root / HOME / path.relative_to(dest / "aos-pr-skills")
        if path.is_file() and not os.path.lexists(target):
            copy(path, target)
    old, now = tree(dest / "skills"), tree(root / SKILLS)
    # A skill that the consumer added after the backup is not a fault.
    wrong = sorted(p for p in old if old[p] != now.get(p))
    extra = sorted(now.keys() - old.keys())
    if data["had_state"]:
        if os.path.lexists(state):
            raise Stop(f"{state} exists. Move it aside, then run restore again.")
        copy(dest / "aos-state", state)
    project = data.get("project")
    if project and project not in data["projects"]:
        with projects.locked():
            names = registered()
            store = pin.home() / "projects" / project
            if store.is_dir():
                move(store, dest / "new/project")
            if project in names:
                del names[project]
                projects.save(pin.home() / "projects.json", names)
        print(f"Moved the 0.10 project {project} into the backup")
    elif project:
        print(f"Kept project {project}. It existed before this migration.")
    if left := registered().keys() - data["projects"].keys():
        print("Projects registered since the backup, not moved: " + ", ".join(sorted(left)))
    for path, name in data["files"]:
        if not Path(path).is_file():
            print(f"Missing {path} · saved copy {dest / name}")
        elif not filecmp.cmp(path, dest / name, shallow=False):
            print(f"Differs: diff {dest / name} {path}")
    for path in extra:
        print(f"Not in the backup: {SKILLS}/{path}")
    if wrong:
        raise Stop("These skills differ from the backup: " + ", ".join(wrong))
    print("0.8 files and state are back")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, run in (("backup", backup), ("check", check), ("new-id", new_id), ("clear", clear),
                      ("restore", restore)):
        command = commands.add_parser(name)
        command.set_defaults(run=run)
        command.add_argument("backup", type=Path)
        if name == "backup":
            fleet = command.add_mutually_exclusive_group(required=True)
            fleet.add_argument("--repository", help="the repository that the 0.8 fleet belongs to")
            fleet.add_argument("--no-fleet", action="store_true", help="0.8 never started a fleet here")
            command.add_argument("--file", action="append", default=[], help="another file you will edit")
        elif name == "check":
            command.add_argument("--accept-edits", action="store_true")
        elif name == "new-id":
            command.add_argument("id")
    args = parser.parse_args()
    root = Path(git("rev-parse", "--show-toplevel").strip()).resolve()
    dest = args.backup.expanduser().resolve()
    if not dest.is_dir():
        raise Stop(f"No directory {dest}")
    args.run(root, dest, args)


if __name__ == "__main__":
    try:
        main()
    except (Stop, ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"STOP: {error}")
