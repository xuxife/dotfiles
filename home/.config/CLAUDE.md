# Dotfiles repo (`~/.dotfiles`)

This repo is cloned to `~/.dotfiles` and contains personal config files under
`home/`.

## Symlinks

Files in this repo that need to be symlinked into `$HOME` (or elsewhere) are
managed by `scripts/link.sh`. Run it after cloning:

```sh
~/.dotfiles/home/.config/scripts/link.sh           # create/refresh links
~/.dotfiles/home/.config/scripts/link.sh --dry-run # preview only
```

**When adding a new file to this repo that should be symlinked into place,
append an entry to the `LINKS` array in `scripts/link.sh`** (format:
`"<repo-relative-src>:<absolute-target>"`) and keep this note in sync if the
script's interface changes.

Personal agent skills under `home/.agents/skills/<name>` are linked one by one
to `$HOME/.agents/skills/<name>` (currently `recall` and the vendored VS Code
Agents built-in skills described in
`home/.copilot/instruction-references/vscode-builtin-skills.md`); do not link
the whole `~/.agents/skills` directory, which also holds skills from other
sources.

The knowledge router (`home/.local/lib/knowledge/`, exposed as `amcp find`) is
injected into every Copilot prompt by `home/.copilot/hooks/knowledge-router.sh`,
linked to `~/.copilot/hooks/knowledge-router.sh`. Register it in the untracked
`~/.copilot/settings.json` under `hooks.userPromptSubmitted` as
`{"type": "command", "bash": "f=\"$HOME/.copilot/hooks/knowledge-router.sh\"; [ -r \"$f\" ] && bash \"$f\"; exit 0", "timeoutSec": 5}`
so a missing link also fails open.
The hook always exits 0 and prints nothing on error; set `KL_ROUTER_DISABLE=1` to
turn it off. Tests: `python3 -m unittest discover -s home/.local/lib/knowledge/tests`.
