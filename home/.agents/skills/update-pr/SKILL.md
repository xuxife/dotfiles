---
name: update-pr
description: Update the pull request for the current session. Use when the user wants to push new changes to an existing PR.
upstream: microsoft/vscode src/vs/sessions/skills/update-pr/SKILL.md
upstream_version: 1.151.1 (5333c1dd678257d8b3d71cbd683e0923ad2d3d0d)
upstream_sha256: 42d2c12b40a5fc972c836902005cb245b2b1659a038ffec05c2cea9f9cd5f3df
last_verified: 2026-12-30
freshness_days: 60
---
<!-- Customize this skill and select save to override its behavior. Delete that copy to restore the built-in behavior. -->

# Update Pull Request

Update the existing pull request for the current session.
The context block appended to the prompt contains the pull request information.

1. Check whether the pull request has any commits that are not yet present on the current branch (incoming changes). If there are any incoming changes, pull them into the current branch and resolve any merge conflicts
2. Run the compile and hygiene tasks (fixing any errors)
3. If there are any uncommitted changes, use the `/commit` skill to commit them
4. If the outgoing changes introduce significant changes to the pull request, update the pull request title and description to reflect those changes
5. Update the pull request with the new commits and information
