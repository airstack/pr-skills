# Security review

Use `.aos-pr-skills/aos` from the checkout root for `aos`. Follow the [review procedure](reviewer.md) with these additions.

- Start with `aos pr review <pr> --kind security`. Add `--cold` for the final fresh full read.
- A final cold read covers the whole proposed change after ordinary findings clear. Work at high effort unless policy says otherwise.
  Early security advice is welcome, but the adviser cannot be the final cold reader.
- Check the authorization boundary, inputs, state changes, failure paths and privacy impact.
- Verify the repository's security policy and reader restrictions before you start. Limit the read to the returned scope.
- Use the repository's private reporting channel for sensitive details. Keep exploit details out of public findings.
- For each finding give a number, affected boundary, impact, evidence and a verification step.
  Separate confirmed findings from open questions. Record what you checked and what remains unexamined.
- For a correction, compare against your earlier finding numbers. Explain any change in severity.
- Report evidence and uncertainty. Make no edits during a cold read.
