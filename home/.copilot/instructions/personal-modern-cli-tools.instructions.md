# Personal instructions: shell CLI defaults

Prefer the modern local tools when shelling out: `rg` over `grep`, `fd` over
`find`, `eza` over `ls`, `bat -pp` over `cat`, and `sd` over `sed`. Use built-in
code search and file-view tools instead when they fit.

The agent shell is non-interactive. Always give `eza` an explicit path (`eza .`);
bare `eza` reads empty stdin and falsely looks like an empty directory. Ripgrep is
recursive and uses extended regex by default: do not pass grep-style `-r` or `-E`
(`-r` means replace and `-E` means encoding). Use `rg -P` for look-around or
backreferences and `rg -F` for literals. When unreadable paths may produce stderr,
shell out with `rg ... 2>/dev/null` so valid stdout matches are not lost.

`sd` edits in place with regex matching and no backup, so preview with `sd -p`
before applying and use `-F` for literals. `fd` patterns are regex unless `-F` or
`-g` is used. Use `jq -e` or `yq -e` when a missing/null result must fail.
`procs` matches the whole command line and may match the agent's own shell.

For additional examples and verified edge cases, read
`/home/xingfeixu/.dotfiles/home/.copilot/instruction-references/modern-cli-tools.md`.
