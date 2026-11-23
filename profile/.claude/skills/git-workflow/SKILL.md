---
name: git-workflow
description: Apply personal Git and PR workflow when creating a PR or changing branches, the index, commits, or remote history.
---

# Git Workflow

Use these rules for PR creation and Git state changes. A read-only Git command does not require this skill.

## Commits

- Commit each self-contained change automatically after running all relevant validation that is available and practical; commits need no user approval.
- If validation is unavailable or cannot run, report the limitation and commit only when the inspected change is internally consistent.
- Commit directly to the active branch, including `main` or `master`, except for PR work. Do not create or switch branches merely because it is the default branch.
- Prefer the smallest commit that leaves the repository valid. Do not accumulate independently valid changes into a large commit, commit broken states, or split tightly coupled changes.
- Inspect the intended diff first. Never stage or commit unrelated pre-existing changes.
- When writing a commit message, use the `caveman-commit` skill, including for commits made by subagents.
- The active agent may commit directly. A subagent may perform the entire commit operation when delegation enables parallel work.

## Corrections and History

- For fixes, corrections, or changes of mind to work committed in the same session, amend the relevant commit. If the commit was pushed or shared, prepare and validate the correction, then request explicit approval to amend and rewrite the history; do not create a follow-up commit as a workaround. Keep independent changes in separate commits.
- When undoing a commit, use `git reset` instead of creating a revert commit. Preserve unrelated commits and uncommitted work; use `--hard` only when explicitly authorized to discard the affected work.
- Rewriting pushed or shared history, including amendments and resets, requires explicit user approval.
- Never push without explicit user approval.

## PR Work

- When asked to create a PR, create its branch and worktree with `wt switch --create <branch>`. Use `wt list` to find merged worktrees, and remove clean ones with `wt remove <branch>`.
- If an explicit repository workflow requires one large, squashed, or batched commit, tell the user before deviating from the small-commit default.
- After code or commits change on a PR branch, update the PR description if it no longer matches the change.
