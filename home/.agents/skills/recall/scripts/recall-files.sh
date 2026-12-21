#!/usr/bin/env bash
# Search the file-based memory layers (hub state + instruction references) for
# any of the given keywords and print compact "path:line: text" hits, ranked by
# how many distinct keywords each file matches.
#
# Usage: recall-files.sh <keyword> [keyword ...]
# Env:   RECALL_MAX_FILES (default 6), RECALL_MAX_LINES_PER_FILE (default 3)

set -euo pipefail

if (($# == 0)); then
  echo "usage: $(basename "$0") <keyword> [keyword ...]" >&2
  exit 2
fi

max_files="${RECALL_MAX_FILES:-6}"
max_lines="${RECALL_MAX_LINES_PER_FILE:-3}"
dirs=()
for d in "$HOME/hub/state" "$HOME/.dotfiles/home/.copilot/instruction-references"; do
  [[ -d "$d" ]] && dirs+=("$d")
done
((${#dirs[@]})) || exit 0

args=()
for k in "$@"; do args+=(-e "$k"); done

# Score each file by the number of distinct keywords it contains.
declare -A score=()
for k in "$@"; do
  while IFS= read -r f; do
    score["$f"]=$((${score["$f"]:-0} + 1))
  done < <(rg -l -i -F -e "$k" "${dirs[@]}" 2>/dev/null || true)
done
((${#score[@]})) || { echo "(no matches in ~/hub/state or instruction-references for: $*)"; exit 0; }

for f in "${!score[@]}"; do printf '%s\t%s\n' "${score[$f]}" "$f"; done |
  sort -t$'\t' -k1,1nr -k2,2 | head -n "$max_files" |
  while IFS=$'\t' read -r s f; do
    echo "## $f  (keywords matched: $s/$#)"
    rg -n -i -F "${args[@]}" -m "$max_lines" "$f" 2>/dev/null |
      cut -c1-220 | sed "s|^|$f:|"
  done
