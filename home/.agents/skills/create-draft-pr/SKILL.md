---
name: create-draft-pr
description: Create a draft pull request for the current session. Use when the user wants to open a draft PR with the session's changes.
upstream: microsoft/vscode src/vs/sessions/skills/create-draft-pr/SKILL.md
upstream_version: 1.151.1 (5333c1dd678257d8b3d71cbd683e0923ad2d3d0d)
upstream_sha256: 56ba0a34db1aff180e89c7e0e60256125a2ee2b2ebf81a796a655168bcc242d0
last_verified: 2026-12-30
freshness_days: 60
---
<!-- Customize this skill and select save to override its behavior. Delete that copy to restore the built-in behavior. -->

# Create Draft Pull Request

Use the GitHub MCP server to create a draft pull request if available, otherwise use `gh` CLI.

1. Run the compile task (fixing any errors)
2. If there are any uncommitted changes, use the `/commit` skill to commit them
3. Review all changes in the current session
4. Write a clear, concise PR title with a short area prefix (e.g. "sessions: …", "editor: …")
5. Write a description covering what changed, why, and anything reviewers should know
6. Create the draft pull request
