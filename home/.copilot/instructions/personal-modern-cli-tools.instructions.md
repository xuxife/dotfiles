# Personal instructions: prefer modern CLI tools

My devbox has faster, modern replacements for the classic Unix tools installed
via linuxbrew (see `~/.dotfiles/home/.config/Brewfile`). When running shell
commands, **prefer the modern tool over its legacy equivalent** unless the
legacy one is specifically required (e.g. a script targeting POSIX, or a flag
the modern tool lacks).

## Tool mapping

| Legacy | Use instead | Notes |
| --- | --- | --- |
| `find` | `fd` | e.g. `fd -e go foo` instead of `find . -name '*foo*.go'` |
| `grep` | `rg` (ripgrep) | recursive by default, respects `.gitignore` |
| `cat` | `bat` | syntax highlighting; use `bat -pp` for plain/pipe output |
| `ls` | `eza` | e.g. `eza -la --git`; `eza --tree` for trees |
| `sed` | `sd` | simpler find/replace, e.g. `sd 'foo' 'bar' file` |
| `ps` | `procs` | e.g. `procs <name>` |
| `du` | (not installed) | fall back to `du` |
| `df` | (not installed) | fall back to `df` |
| `man` / "how do I use X" | `tldr` | quick example-driven cheat sheets (tlrc client) |
| `curl` (JSON APIs) | `httpie` (`http`) | for readable API calls; `curl` still fine for scripts |
| — | `fzf` | interactive fuzzy finder |
| — | `jq` / `yq` | JSON / YAML processing |
| — | `glow` | render markdown in the terminal |
| — | `lazygit`, `k9s` | git / k8s TUIs |

## Notes

- These live in linuxbrew at `/home/linuxbrew/.linuxbrew/bin`. The agent's tool
  runtime already prefers built-in `grep`/`glob`/`view` tools; this guidance is
  for when I actually shell out (`bash`).
- `zoxide`/`delta`/`difftastic`/`dust`/`duf`/`bottom`/`hyperfine`/`tokei` are
  **not** installed. Don't assume they exist; add to the Brewfile first if I ask.
- When I ask to install a new CLI tool, also add it to
  `~/.dotfiles/home/.config/Brewfile` (in the matching section) so it's tracked
  and reproducible, then confirm the binary resolves.
