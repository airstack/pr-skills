# Install pr-skills

Use this guide from the upstream release checkout. Choose a published,
annotated v0.9 tag. Never install a development branch or rehearsal package.
Use a release candidate, such as `v0.9.0-rc.12`, only in a fresh test repository.
This guide does not cover an upgrade between candidates.
Use Linux with Git, uv, CPython 3.14 and an authenticated GitHub CLI.

## Prepare the release

Use a clean unbound shell. Set `consumer` to the absolute path of the
primary consumer checkout. Run these commands outside it. Replace the
example tag with the approved release.

```sh
tag=v0.9.0
scratch=$(mktemp -d)
# For a test repository, use a candidate tag such as v0.9.0-rc.12.
upstream="$scratch/upstream"
candidate="$scratch/package"
git clone --branch "$tag" https://github.com/airstack/pr-skills.git "$upstream"
cd "$upstream"
uv sync --locked --python 3.14
.venv/bin/python scripts/candidate.py "$candidate" --tag "$tag"
.venv/bin/python scripts/package.py verify --candidate "$candidate"
```

For an existing v0.8.5 checkout, stop here. Follow `migrations/v0.9.0/README.md` in
the release checkout. For earlier versions follow `migrations/README.md`.
Never initialize a second fleet over an older store.

## First install

Use `.aos` unless that directory already contains unrelated files.
For a custom location, commit `AOS_DIR=tools/aos` in the consumer root's `.aos.env` before installation.
An explicit process `AOS_DIR` takes precedence. Keep that choice consistent across shells, harnesses and CI.
AOS ignores the root `.env`. Use an empty, checkout-relative directory without symlinks.

In the upstream guide, replace the launcher placeholder with the chosen directory followed by `/aos`.
The installer renders this path in installed instructions.

If Git stores its directory separately, record the primary checkout first.
Follow the marker procedure in `docs/workspace.md` in the release checkout.
If you copied skills by hand without a lock, back up those folders outside the checkout.
Move only the copied `.agents/skills/pr-*` folders aside. Preserve custom changes for review.

Use the release checkout's CLI to preview the change. Inspect the proposed
files and digest. Use that digest as `approval` in the second command.

```sh
.venv/bin/aos --repo-root "$consumer" --operator setup init --from "$candidate"
.venv/bin/aos --repo-root "$consumer" --operator setup init --from "$candidate" --apply "$approval"
cd "$consumer"
{{AOS_CLI}} --operator setup doctor
git status --short
```

If doctor reports group or other write access, inspect the adapter permissions.
To remove those write bits, run `{{AOS_CLI}} --operator setup repair-adapter`.
Run `{{AOS_CLI}} --operator setup doctor` again to verify.

Native, issue and PR commands work as soon as this install is ready. They need
no host enrollment, seat or fleet. Enrollment is only for a managed fleet.

The preview shows the Claude discovery link. Setup creates
`.claude/skills -> ../.agents/skills` only when the path is free.
Commit the relative link so each Git worktree uses its own installed skills.

Review the shared defaults and the ignore rules before creating any
machine settings. See `docs/configuration.md` in the release checkout.
Commit the launcher, runtime, locks, shared config, policies and
`.agents/skills/pr-*` files. Keep local files private. On each machine
prepare the runtime from the matching release with
`"$upstream/.venv/bin/python" "$upstream/scripts/package.py" prepare "$consumer"`.
Keep the private cache outside the checkout.

Use the [machine setup procedure](machine.md) for host
enrollment. For a new fleet, follow [setup](setup.md).
Use `docs/managed.md` for the identity and storage requirements.

## Update an installed 0.9 pair

Review the changelog and migration actions. The director decides whether to
pause. From the consumer's primary checkout, preview the new package.
Apply only the reviewed digest. Verify the installation before dispatch.

```sh
{{AOS_CLI}} --operator setup update --from "$candidate"
{{AOS_CLI}} --operator setup update --from "$candidate" --apply "$approval"
{{AOS_CLI}} --operator setup doctor
{{AOS_CLI}} --operator setup check
```

For an interrupted update or a writer contract change, use `docs/packaging.md`
in the release checkout. Reverting the package does not revert fleet state.


## Restore Claude skill discovery

From the checkout root run `{{AOS_CLI}} --operator setup check`.
If the link is missing, preview `{{AOS_CLI}} --operator setup repair-skills`.
After approval, repeat with `--apply` and commit `.claude/skills`.
For a conflict or broken link, preserve local content and ask the owner to reconcile the paths.
Setup never replaces a file, directory or unexpected link.
