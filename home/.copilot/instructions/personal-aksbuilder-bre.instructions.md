# Personal instructions: aksbuilder Bazel Remote Execution (BRE)

When running the aks-rp Bazel wrapper `./hack/aksbuilder.sh` (`build` / `test`,
and the `mazel` self-build it triggers on first run), I run with **Bazel Remote
Execution (BRE) enabled**. My shell may NOT have the env var exported, and the
wrapper **defaults BRE to OFF**:

```sh
# hack/aksbuilder.sh:
export MAZEL_BAZEL_REMOTE_EXECUTION_DISABLED="${MAZEL_BAZEL_REMOTE_EXECUTION_DISABLED:-"true"}"
```

With it unset (default `true`), aksbuilder builds the whole monorepo **locally**,
which is slow and can fail outright (e.g. `error happened: exit status 1` during
`build`). So: **always enable BRE for aksbuilder commands** by exporting the var
in the same command (env does not persist across separate tool calls):

```sh
# Enable BRE for the command:
MAZEL_BAZEL_REMOTE_EXECUTION_DISABLED=false ./hack/aksbuilder.sh build -w test/e2ev3
MAZEL_BAZEL_REMOTE_EXECUTION_DISABLED=false ./hack/aksbuilder.sh test  -w test/e2ev3
# tidy is local-only (go mod tidy + gazelle) and does NOT need BRE.
```

`MAZEL_BAZEL_REMOTE_EXECUTION_FORCE_ENABLED=true` is an equivalent force-on
switch the wrapper also honors.

**Scope caveat — do NOT bake this into the aks-rp repo.** I have not confirmed
BRE works for everyone (auth/endpoint availability), so keep it a personal
runtime setting for now. Only after we validate BRE broadly should the repo
default / repo instructions flip it on for all users. Until then, this stays
here in my personal instructions, not in `aks-rp/.github/…`.
