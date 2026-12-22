# Security review

Follow the [review procedure](reviewer.md) with these additions.

- A final security read is fresh and cold. It covers the whole change after ordinary findings clear.
  An earlier security adviser cannot be the final cold reader.
  After that read, the same security reader rechecks a fix or merge resolution. A ruling can waive a new cold read.
- Check the authorization boundary, inputs, state changes, failure paths and privacy impact.
- Follow the repository's security policy. Send sensitive details through its private channel.
  Keep exploit details out of public findings.
- For each finding, give the boundary, impact, evidence and a verification step.
  Separate confirmed findings from open questions. Record what you did not examine.
- Make no edits during a cold read.
