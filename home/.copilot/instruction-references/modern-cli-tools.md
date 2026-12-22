---
keywords: [rg, ripgrep, eza, sd, fd, jq, yq, procs, bat, cli tools]
last_verified: 2026-09-15
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 180
---

# Reference: modern CLI tools

My devbox has faster, modern replacements for the classic Unix tools installed
via linuxbrew (see `~/.dotfiles/home/.config/Brewfile`). When running shell
commands, **prefer the modern tool over its legacy equivalent** unless the
legacy one is specifically required (e.g. a script targeting POSIX, or a flag
the modern tool lacks).

## Correct invocations — copy these

The agent shell is **non-interactive** (no TTY, empty stdin), which is exactly
where several of these tools misbehave. Default to these forms:

```sh
eza .                       # NEVER bare `eza` — prints nothing, exit 0
rg -n 'pat' --no-heading 2>/dev/null    # no -E, no -r; mute stderr
rg -P 'pat(?!x)'            # -P only when you need look-around/backrefs
rg -F 'literal.string'      # literal
fd -e go 'name'             # regex; -F literal, -g glob
sd -p 'pat' 'rep' file      # ALWAYS -p first — sd writes in place, no backup
jq -e '.path' f.json        # -e so a missing key exits non-zero
bat -pp file                # plain output for piping
fzf --filter=pat            # headless fzf; bare `fzf` needs a TTY
```

Rule of thumb: **pass an explicit path, don't assume grep/sed flag semantics
carry over, and preview before any in-place edit.**

## Tool mapping

| Legacy | Use instead | Notes |
| --- | --- | --- |
| `find` | `fd` | e.g. `fd -e go foo` instead of `find . -name '*foo*.go'` — pattern is a **regex** (`-F` literal, `-g` glob) |
| `grep` | `rg` (ripgrep) | recursive by default, respects `.gitignore` — **but see "rg vs grep flag traps" below; the flags are NOT drop-in** |
| `cat` | `bat` | syntax highlighting; use `bat -pp` for plain/pipe output |
| `ls` | `eza` | **always pass a path: `eza .`** — bare `eza` prints nothing in agent shells (see below) |
| `sed` | `sd` | simpler find/replace, e.g. `sd 'foo' 'bar' file` — **regex + in-place, no backup**; preview with `-p` |
| `ps` | `procs` | e.g. `procs <name>` — matches the **whole command line**, so it can match the agent's own `bash -c` |
| `du` | (not installed) | fall back to `du` |
| `df` | (not installed) | fall back to `df` |
| `man` / "how do I use X" | `tldr` | quick example-driven cheat sheets (tlrc client) |
| `curl` (JSON APIs) | `httpie` (`http`) | for readable API calls; `curl` still fine for scripts |
| — | `fzf` | interactive fuzzy finder — interactive mode fails in agent bash (`inappropriate ioctl for device`), but **`fzf --filter=PAT` works headless** |
| — | `jq` / `yq` | JSON / YAML processing — missing keys return `null` + **exit 0**; use `jq -e` |
| — | `glow` | render markdown in the terminal |
| — | `lazygit`, `k9s` | git / k8s TUIs — the **interactive UI** needs a TTY, but subcommands/flags work headless; `k9s` version is `k9s version` (no `--version`) |

## rg vs grep flag traps

`rg` is **not** a drop-in for `grep`. Three flags differ in ways that cause
almost all real-world breakage (verified against my session logs: 47
`regex parse error` + 14 `error parsing flag -E` retries):

| Need | GNU `grep` | `rg` equivalent |
| --- | --- | --- |
| Extended regex | `-E` | **default** — do NOT pass `-E` |
| Perl regex / look-around / backrefs | `-P` | `-P` (alias of `--pcre2`) |
| Fixed string | `-F` | `-F` (same) |
| Case-insensitive | `-i` | `-i` (same) |
| Recurse a dir | `-r` | **default** — do NOT pass `-r`; in rg `-r` is `--replace` |

### Trap 1: `-E` means something completely different

In `rg`, **`-E` is `--encoding`**, not extended-regex. So `rg -E 'foo.*\.yaml'`
tries to load an *encoding* named `foo.*\.yaml` and dies with a totally
misleading message:

```
rg: error parsing flag -E: grep config error: unknown encoding: [A-Za-z0-9._-]+\.yaml
```

**Fix: just drop `-E`** — rg's default syntax is already extended regex.

Same class of trap: **`-r` is `--replace`, not "recursive"** (rg recurses by
default). `grep -r pattern dir` habits become `rg -r pattern dir`, which
silently *rewrites* every match to the literal text `pattern` instead of
erroring — corrupted output that looks plausible:

```sh
rg -r X needle /tmp/vtd    # prints "X here"  ← silently replaced, no error
rg needle /tmp/vtd         # ✅ prints "needle here"
```

### Trap 2: no look-around / backrefs by default

rg's default engine is Rust `regex` (linear-time guarantee), which rejects
`(?=)`, `(?!)`, `(?<=)`, `(?<!)` and `\1`:

```
rg: regex parse error:
    (?:"akse2erl"|akse2erl\b(?!-)|...)
                            ^^^
error: look-around, including look-ahead and look-behind, is not supported
```

**Fix: add `-P`.** My rg (15.1.0) is built with `+pcre2` (PCRE2 10.45, JIT
available), so this always works — never fall back to GNU grep for this:

```sh
rg -P 'akse2erl\b(?!-)'    # ✅ look-around works
rg 'func \w+\('            # ✅ extended regex by default, no -E
```

### Trap 3: stderr warnings can swallow results (built-in grep tool)

When rg hits an unreadable path it warns on stderr and exits **2** — but stdout
still has valid matches. The agent's built-in `grep` tool treats exit 2 as fatal
and returns **only the stderr line, discarding every match** (silent false
negative). Common when searching `/tmp`, mount points, or any tree with
root-owned dirs.

**Fix: shell out and mute stderr** — this also sidesteps the built-in tool's
byte-budget truncation (`[omitted N match(es)]`), which drops matches with no
way to retrieve the full result:

```sh
rg -n "pattern" --no-heading 2>/dev/null
```

Use `rg -c` or `rg --stats` first to size a result set before dumping it.

## Other tool traps (all verified on this box)

### `eza` — empty output with no args in agent shells ⚠ worst one

`eza` **reads file names from stdin** when stdin isn't a TTY (it has a `--stdin`
flag, but does this even *without* the flag). In an agent `bash` call stdin is
empty/`/dev/null`, so bare `eza` gets **zero paths** → prints nothing, **exits
0**, no stderr. It looks exactly like an empty directory:

```sh
cd /tmp/x && eza          # (empty), exit 0   ← silent false "empty dir"
cd /tmp/x && eza .        # ✅ f1  f2
printf 'f1\n' | eza       # lists f1          ← proof: stdin is read as paths
echo x | eza              # "x": No such file or directory
```

It is **stdin**, not stdout: under `script(1)` (pty stdin) with stdout
redirected to a *file*, `eza` works fine. Not a config issue either — reproduces
under `env -i` and with `EZA_CONFIG_DIR` pointed at an empty dir, and eza is
already at the latest brew version (v0.23.4).

**Always pass an explicit path (`eza .`) when shelling out.** Redirecting stdin
does *not* help (`eza < /dev/null` is still empty) — only an explicit path arg
does. **This trap is eza-specific**: `rg needle` and `fd -e txt` with no path
argument correctly search the cwd in the same agent shell.

### `sd` — regex by default, edits in place, no backup

`sd 'foo.bar' X file` treats `.` as *any char*, so it also rewrites `fooXbar`.
There is no `-i` flag to opt into in-place — **in-place is the default**, with no
`.bak`. Preview first:

```sh
sd -p 'pat' 'rep' file      # -p/--preview: show diff, write nothing
sd -F 'foo.bar' X file      # -F/--fixed-strings: literal
```

### `fd` — pattern is a regex, and `.gitignore` only applies inside a git repo

- `fd 'a.txt'` also matches `aXtxt`. Use `-F` (literal) or `-g` (glob).
- `.gitignore` is honored **only when the dir is a git repo**. In a plain
  directory the same `.gitignore` is ignored, so results differ between a repo
  and a scratch dir. `-I` = no-ignore, `-H` = include hidden.

### `jq` / `yq` — missing keys are silent, exit 0

Both return `null` and **exit 0** for a key that doesn't exist, so a typo'd path
looks like "no data" instead of an error. jq errors like
`Cannot iterate over null` also still **exit 0** (204 such errors in my session
logs — the single noisiest tool):

```sh
jq -e '.maybe' f.json    # -e: exit 1 when result is null/false
```

`yq` here is **mikefarah v4** (Go, jq-like syntax), *not* the python jq-wrapper —
so no `-y` flag, and `-i` means in-place.

### `procs` — matches the whole command line, not just the process name

`procs sleep` also matches the agent's own `bash -c ...` invocation if the word
appears anywhere in its command line. Expect self-matches; filter accordingly.

### Fine as-is

`bat` (auto-disables paging/decoration when piped — `-pp` still good for
explicit plain output), `httpie` (no stdin hang in non-TTY; `--ignore-stdin` is
belt-and-braces), `glow` (renders plain when piped), `tldr` (first run downloads
a ~3 MB cache, then offline).

## Notes

- These live in linuxbrew at `/home/linuxbrew/.linuxbrew/bin`. The agent's tool
  runtime already prefers built-in `grep`/`glob`/`view` tools; this guidance is
  for when I actually shell out (`bash`).
- `zoxide`/`delta`/`difftastic`/`dust`/`duf`/`bottom`/`hyperfine`/`tokei` are
  **not** installed. Don't assume they exist; add to the Brewfile first if I ask.
- When I ask to install a new CLI tool, also add it to
  `~/.dotfiles/home/.config/Brewfile` (in the matching section) so it's tracked
  and reproducible, then confirm the binary resolves.
