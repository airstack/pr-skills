# Contribute to pr-skills

Thank you for your help.

- **Report a problem.** Open an [issue](https://github.com/airstack/pr-skills/issues). Say what you did, what you expected
  and what happened. Add the output of `aos --version`. Remove private names, session IDs and paths.
- **Report a security problem.** Use a
  [private report](https://github.com/airstack/pr-skills/security/advisories/new), not a public issue.
- **Propose a feature.** Open an issue before you write code.
- **Send a change.** Fork the repository, make a branch and open a pull request against `main`.

Read [Development](docs/DEVELOPMENT.md) for the layout, tests and release steps. Before you open a pull request:

1. Add a test that fails without your change.
2. Run the focused tests, then `scripts/test.sh` once.
3. Update the documentation and add a line to the `unreleased` section of [CHANGELOG.md](CHANGELOG.md).

Never commit real transcripts, credentials, account names or machine settings.
