#!/usr/bin/env bash
# Create symlinks from $HOME into this dotfiles repo (~/.config).
#
# Usage: ./scripts/link.sh [--dry-run]
#
# When adding a new file/dir to the repo that should be symlinked from
# elsewhere on the system, append an entry to the LINKS array below AND
# document it in ../CLAUDE.md.

set -euo pipefail

REPO_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../../.." && pwd)"
DRY_RUN=0
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN=1

# Format: "<source-relative-to-repo>:<target-absolute-path>"
LINKS=(
  "home/.gitconfig:$HOME/.gitconfig"
  "home/.claude/CLAUDE.md:$HOME/.claude/CLAUDE.md"
  "home/.claude/settings.json:$HOME/.claude/settings.json"
  "home/.claude/hooks:$HOME/.claude/hooks"
  "home/.local/bin/bazel-output-cleanup:$HOME/.local/bin/bazel-output-cleanup"
  "home/.config/systemd/user/bazel-output-cleanup.service:$HOME/.config/systemd/user/bazel-output-cleanup.service"
  "home/.config/systemd/user/bazel-output-cleanup.timer:$HOME/.config/systemd/user/bazel-output-cleanup.timer"
)

# Link personal skills one by one: ~/.agents/skills also holds skills from
# other sources, so never replace the whole directory.
LINKS+=(
  "home/.agents/skills/recall:$HOME/.agents/skills/recall"
  # VS Code Agents built-in skills for sessions with no VS Code client attached;
  # see home/.copilot/instruction-references/vscode-builtin-skills.md.
  "home/.agents/skills/vscode-ui:$HOME/.agents/skills/vscode-ui"
  "home/.agents/skills/html-preview:$HOME/.agents/skills/html-preview"
  "home/.agents/skills/commit:$HOME/.agents/skills/commit"
  "home/.agents/skills/create-pr:$HOME/.agents/skills/create-pr"
  "home/.agents/skills/create-draft-pr:$HOME/.agents/skills/create-draft-pr"
  "home/.agents/skills/update-pr:$HOME/.agents/skills/update-pr"
  "home/.agents/skills/sync:$HOME/.agents/skills/sync"
  "home/.agents/skills/sync-upstream:$HOME/.agents/skills/sync-upstream"
  "home/.agents/skills/update-skills:$HOME/.agents/skills/update-skills"
)

link_one() {
  local src="$REPO_DIR/$1"
  local dst="$2"

  if [[ ! -e "$src" ]]; then
    echo "skip (missing source): $src" >&2
    return
  fi

  mkdir -p "$(dirname "$dst")"

  if [[ -L "$dst" && "$(readlink "$dst")" == "$src" ]]; then
    echo "ok:   $dst -> $src"
    return
  fi

  if ((DRY_RUN)); then
    echo "would link: $dst -> $src"
  else
    ln -sfn "$src" "$dst"
    echo "link: $dst -> $src"
  fi
}

for entry in "${LINKS[@]}"; do
  link_one "${entry%%:*}" "${entry#*:}"
done
