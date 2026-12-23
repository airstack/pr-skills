# Fix a blocking AOS bug

Use a fork when a bug blocks work and you have no workaround. For other problems, open an
[issue](https://github.com/airstack/pr-skills/issues).

## Make the fix

1. In the project, run `.aos/aos setup fork`. AOS clones the full repository into `.aos/cli` in the
   primary checkout. It starts a branch at the running release. To choose another directory or release,
   run `.aos/aos setup fork DIR --from VERSION`. Relative paths start at the primary checkout.
   Run the command again to see the branch and any edits.
2. Read the clone’s `AGENTS.md`. Edit only in the clone. Never run a fleet there. Keep the change small.
   Keep the state schema, stored event and JSON formats, and installed skills unchanged.
3. Add a test that fails without the fix. Run `scripts/test.sh test-file tests.test_host` in the clone.
   Fix the bug, run the test again and commit the change.
4. Return to the project first. AOS commands do not work inside the clone.
   Run `.aos/aos setup fork apply --dry-run`, then `.aos/aos setup fork apply`.
   Check `.aos/aos --version`. Each apply installs a snapshot of the commit. New commands use it.
   Running waits keep their code. Edits have no effect until you commit and apply again.

The launcher in the primary checkout selects the fork. The project pin and machine selection stay intact.
Git ignores the clone through the local exclude file. Other projects keep their launchers.

After a reinstall or `git clean -fdx`, run `aos setup fork apply` again from the project.
If Git removed the launcher, use the installed release launcher shown below with `setup fork apply`.
Never run `git clean -ffdx`. It deletes the clone and its commits.

## If the fork breaks AOS

Save the recovery command that `aos setup fork apply` prints. It runs an installed release directly.
Run it from the project if the fork fails or lacks the drop command. For example, run
`~/.airstack/aos/cli/0.10.3/aos setup fork drop`. Prune keeps that release while the fork is active.

## Send the fix upstream

Attach a patch to an issue or open a pull request if the project accepts them.
This repository is public. Keep private names, paths and IDs out of commits, tests and reports.

## Return to a release

Run `.aos/aos setup update` to see which applied commits the release lacks.
To keep the fix, follow the printed commands to rebase. Test again before you apply.

Once a release includes the fix, run these commands in the project.

```sh
.aos/aos setup fork drop
.aos/aos setup update
```

Drop restores the current project pin. It keeps the clone and all your commits.
With an exact pin, review and commit the pin change from the update.
