# Offline checks

From the repository root, run `benchmarks/bench gates`. Add focused role and runtime tests via
`scripts/test.sh test-file`. A zero-test selection is an error. Use disposable fixtures only.

Use the commands in [Development](../../../../docs/DEVELOPMENT.md#benchmarks) to plan and replay.
Compare the same profile, case and repetition on both commits. For a new role, keep the control
where the role is absent. Review the full expansion with the owner before requesting any calls.
A simulated pass gives no model coverage. Never run the fleet here.
