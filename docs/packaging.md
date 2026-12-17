# Offline package rehearsal

Use the repository's locked development environment on Linux with CPython
3.11–3.14. The packager needs the exact Click and msgspec versions from
`uv.lock` installed locally. The steps below never fetch dependencies,
update an existing checkout or enroll a machine.

```sh
scratch=$(mktemp -d)
checkout="$scratch/rehearsal"
export AOS_RUNTIME_CACHE="$scratch/cache"
.venv/bin/python scripts/package.py build "$checkout"
.venv/bin/python scripts/package.py verify "$checkout"
.venv/bin/python scripts/package.py prepare "$checkout"
(cd "$checkout" && .aos-pr-skills/aos --help)
```

`build` accepts only a new destination. It copies the launcher, Python source,
plugin selection, project metadata and dependency lock. The manifest lists
each file's SHA-256. Its own digest in `runtime.sha256` identifies a specific
build for preparation, diagnostics and migration fencing. `verify` rehashes
the package and checks for extra files.
These checks identify bytes. Trust in the source still comes from review of
the checkout and the installed development environment.

`prepare` verifies the checkout, copies runtime packages from the locked
environment using their installed RECORD hashes, precompiles Python modules
and checks the resulting build digest. It publishes a private virtual
environment by rename. All linked checkouts at this digest reuse one
environment. Repeating `prepare` checks its files again.
Use a private cache directory with mode 0700 outside the checkout, on the same Python
minor version throughout. The default is `.cache/aos/runtimes` under the
local account's home directory. A different interpreter or damaged cache
requires a new private cache location and another prepare. The cache
contains host paths and native extensions. Keep it out of Git.

Run `.aos-pr-skills/aos` from the invoking checkout. It reads the pin and
readiness marker, then executes the cached CLI with `--repo-root` for this
checkout. The CLI resolves the shared Git common directory for fleet state.
Set both `AOS_SEAT` and `AOS_EXECUTION` for a bound caller. Only an unbound
caller can supply `--operator` explicitly. No call installs or updates code.
Only advisory `hook` calls return quietly on launch failure or timeout.
Use `verify` and `prepare` for full checks outside the command path.

## Install a reviewed local package

Use a disposable Git repository for this rehearsal. Select the local package
from a reviewed source. A digest identifies bytes and cannot establish who
published them. Neither the packager nor the updater fetches a release or
checks a GitHub tag. An upstream release still needs a verified tag.

```sh
git init -q "$scratch/consumer"
target="$scratch/consumer"
.venv/bin/aos --repo-root "$target" --operator setup init --from "$checkout"
# Review the proposed files, release notes and migration guide first.
.venv/bin/aos --repo-root "$target" --operator setup init --from "$checkout" --apply DIGEST
(cd "$target" && .aos-pr-skills/aos --operator setup version)
(cd "$target" && .aos-pr-skills/aos --operator setup doctor)
```

`setup version` identifies the running writer, contract, installed runtime
and optional skills. `setup doctor` verifies the installed bytes and local
cache without opening fleet state. Use the development CLI with
`--repo-root "$target"` if the installed launcher is unavailable.
`setup check` separately inspects routing and fleet readiness.

To include skills, run `scripts/package.py build DEST --skills SOURCE`
with the locked development interpreter. SOURCE is a local distribution
with a `.aos-pr-skills/config/pr-skills.lock` containing one `tag v0.9.x`
and Git blob entries of the form `file SHA1 .agents/skills/pr-ROLE/PATH`.
The packager copies just the listed files and lock. Check the pair with
`scripts/package.py verify DEST`. The runtime and skills have separate
digests within one approval. Updating a paired installation requires a
paired candidate. Use the [install procedure](../skills/pr-protocol/references/install.md) for the paired release.

## Update and recover

From the primary checkout, preview the next local package. The director
decides whether to pause after reading the release notes. Preview needs
no prepared candidate, launches no candidate code and writes no files.
Adding `--dry-run` keeps the preview behavior even with `--apply`.

```sh
.aos-pr-skills/aos --operator setup update --from /tmp/next
.aos-pr-skills/aos --operator setup update --from /tmp/next --apply DIGEST
.aos-pr-skills/aos --operator setup update --rollback
.aos-pr-skills/aos --operator setup update --rollback --apply ROLLBACK_DIGEST
```

The preview digest covers the current and proposed pair, action and
interruption status. Apply rechecks the files under a local install lock,
prepares the runtime, and checks the command catalog against approved
extensions. It never activates tracked plugin edits. Configuration, policy,
unlisted skill files and plugin source stay with the repository. An edited
managed file or a collision with an unmanaged file requires inspection.
An unreadable fleet database, outstanding work or a stopped watcher does
not prevent an update.

If a candidate changes the contract of a hooked command, the active
extension may fail the catalog check even when the change adds an optional
flag. Review the change with `setup explain`. To proceed, save the plugin
list, remove the affected entries from `pr-skills.json`, then run
`setup check` and `setup activate DIGEST` with the current runtime.
Update, restore the list, adapt the hooks and repeat the check and activation
with the new runtime. During this interval the removed hooks do not run.
Coordinate any work that relies on them before changing the list.

The updater keeps verified snapshots and a journal under
`<git-common-dir>/aos-install/`. Place the checkout and Git directory on
the same local filesystem. Files are replaced individually. The final
atomic switch of `runtime.sha256` selects the prepared runtime for new
calls. Existing calls keep their cached Python code. Readers of skill
files may see an intermediate state until publication finishes. Commit
the complete checkout change together after verification. Other linked
checkouts keep their own selection until they take that commit.

If interrupted, inspect `setup doctor`, then repeat the original preview
or preview `setup update --rollback`. A fresh approval finishes the
interrupted installation or restores the prior files. For a first install
there is no previous release, so repeat `setup init` with the original
package from the development CLI. Recovery refuses to overwrite an unrelated
edit. It never restores fleet data. Keep the old runtime cache and private
snapshots available for rollback. The runtime has no automatic pruning for
these copies. If rollback itself stops, repeat the rollback preview and
approve its new digest. It resumes toward the original rollback target.
While the journal is pending, required page checks suspend merger renewals
and new merge attempts. Recording an already observed outcome remains available.

## Change writers on an enrolled store

If only the package bytes changed, prepare the new build and use it. The
old watcher and in-flight commands can finish on the previous build. The
director can choose to pause based on the release notes. No fleet upgrade,
state rewrite or empty queue is required. An optional `fleet upgrade` check
reports `unchanged` even with a running watcher and outstanding work.

`aos api schema` reports two identities. The `writer` field names the exact
build. The `pin` field identifies the shared writer contract, including
provider selection, operation schemas, hooks and writer semantics. Bump
`WRITER_CONTRACT` for incompatible changes to semantics that the schemas
cannot describe. Verify the storage format separately at enrollment.

Only use the following procedure if the **contract** changed and the release
guide confirms that existing data is valid under the new contract. Installing
the package does not perform this transition. Keep the original runtime
available to resolve outstanding effects, leases and handoffs. For the
explicit transition, pause the fleet and stop old writers, receivers and the
watcher. Run the target launcher as an unbound local operator.

```sh
.aos-pr-skills/aos --operator fleet upgrade
.aos-pr-skills/aos --operator fleet upgrade --apply DIGEST --stopped
```

Compare the fleet, source and target pins in the preview before applying.
The apply step checks the service lock, fleet pause, exact revision and
delivery generation together. A stale preview needs a fresh inspection.
The authority retains the epoch, grants no new permissions and leaves the
pause in force. A storage format change requires a separate migration.
Earlier packaged spike builds included the artifact digest in their
contract pin. Use the explicit transition once for these test stores.

## Skill-owned tools

A paired package includes the private report generator and selected session
utilities. Run them as the unbound operator. Their native output and exit
status pass through. Inputs and reports stay local.

```sh
.aos-pr-skills/aos --operator events session analyze-aos-calls -- --help
.aos-pr-skills/aos --operator pr report -- --help
```

The previous fleet and document-read analyzers depend on retired files.
Use the old release in isolation for archived diagnostics. For current
activity use `events summary` and `events trace`. Reports no longer
estimate deviations from the old model picker log.
