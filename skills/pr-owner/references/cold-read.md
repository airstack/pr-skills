# Cold read

The PR owner runs this round after the last fix and before signoff ([Rounds](../SKILL.md#stage-2-rounds)).

## The bar

Follow `Review depth:` ({{AOS_DOC_PR_REVIEW}}, "Review depth").
If it omits the cold read, require one for code PRs that meet any condition below.

- New verb, config key or frontmatter key
- New subsystem or engine
- Security or confinement change
- About 300 or more changed source lines, excluding tests and docs

## The round

1. Dispatch a FRESH pr-reviewer with the Cold read block: whole PR (`aos pr review-package <pr>`), brief, issue,
   no thread.
2. Post its verdict per Stage 2, steps 4 and 5.
3. A BLOCKS gets a fix round. Use fresh cold readers for the next plan.
4. Each NON-BLOCKING finding: a fix round or a follow-up, your choice.
