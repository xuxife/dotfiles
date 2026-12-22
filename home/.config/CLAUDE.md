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
to `$HOME/.agents/skills/<name>` (currently `recall`); do not link the whole
`~/.agents/skills` directory, which also holds skills from other sources.
