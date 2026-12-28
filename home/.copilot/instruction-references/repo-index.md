---
keywords: [repo layout, clone, worktree, which repo, ~/repo, aks-rp clone, partial clone, lazy fetch]
last_verified: 2026-11-26
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 90
---

# Reference: `~/repo` layout and repo index

All my clones live flat under `~/repo`. Two kinds of entries, always paired:

| Entry | What it is |
| --- | --- |
| `~/repo/<name>` | The **main clone**, parked on its default branch (whatever `origin/HEAD` says — usually `master`/`main`, but e.g. `aks-wiki` uses `wikiMaster`) |
| `~/repo/<name>.worktrees/<topic>` | **Linked worktrees** for feature/agent work on that repo |

Rules:

- **Never do feature work in the main clone** — it is kept on the default branch
  and hard-reset to `origin` hourly (see below). Create a worktree instead.
- Worktrees go in the **sibling** `~/repo/<name>.worktrees/` directory. The older
  in-repo `~/repo/<name>/.worktrees/` convention is retired — don't recreate it.
- Worktree branch names follow `xuxife/yy/mm/dd/<feature>`; agent-created ones use
  `agents/<topic>`.
- **Never run `git fetch <remote> <bare-commit-sha>` or probe an unverified
  commit SHA without `GIT_NO_LAZY_FETCH=1` in partial (`blob:none`) clones**
  (especially `aks-rp` against Azure DevOps). Even a seemingly local check like
  `git cat-file -e <sha>^{commit}` silently triggers Git's promisor lazy fetch
  (`git -c fetch.negotiationAlgorithm=noop fetch origin --filter=blob:none --stdin`)
  when `<sha>` is not present locally (e.g., an ADO build's temporary PR merge
  commit `sourceVersion`). Because `fetch.negotiationAlgorithm=noop` disables
  delta negotiation, ADO re-sends the entire commit+tree graph (~2.57M objects,
  ~0.85 GiB per SHA) as a new promisor pack, quickly filling the root disk.
  Instead:
  - Fetch named branches/refs (`git fetch origin master`, `official/v2026...`), or
  - For ancestry checks (`merge-base --is-ancestor <fix> <sha>`), check locally
    first **with `GIT_NO_LAZY_FETCH=1`** (`GIT_NO_LAZY_FETCH=1 git cat-file -e <sha>^{commit}`),
    and if absent query the ADO Git REST API using full 40-char SHAs:
    `GET /_apis/git/repositories/aks-rp/commits?searchCriteria.itemVersion.version=<sha>&searchCriteria.itemVersion.versionType=commit&searchCriteria.compareVersion.version=<fix>&searchCriteria.compareVersion.versionType=commit&$top=1&api-version=7.1`
    (`count == 0` means `<fix>` is an ancestor of `<sha>`).

## Task routing — which repo to reach for

- **On call / triaging a live issue** → consult **`aks-troubleshooting-guide`** first.
  It backs the published AKS TSG (aka.ms/aks/tsg), so it is the canonical answer
  rather than something I have to reconstruct. Pair it with the `aks-skills` runbooks.
- **"Write/publish a personal wiki (page)"** → work in **`pp-wiki`**, and do it in a
  **worktree** (`~/repo/pp-wiki.worktrees/<topic>`), never in the main clone. Notes
  live under my alias directory (`Xingfei-Xu`). Open a PR as usual; content that turns
  out to be broadly useful gets promoted to the team wiki afterwards.
- **Team-wide / official wiki content** → **`aks-wiki`**, the real CloudNativeCompute
  wiki (`msazure.visualstudio.com/CloudNativeCompute/_wiki/wikis/CloudNativeCompute.wiki`).
  Same worktree rule. Its default branch is `wikiMaster`, not `master`/`main`.

## Auto-sync (systemd user timer)

`repo-autopull.timer` → `repo-autopull.service` → `~/.local/bin/repo-autopull.sh`,
hourly (`OnUnitActiveSec=1h`, `Persistent=true`). Config:
`~/.config/repo-autopull/repos.list` (`scan <dir>` auto-discovers every clone under
a directory; `pin <path>` excludes one).

Per repo it: fetches the default branch → **checks the default branch back out** →
**fast-forward-only** resets to `origin`. Committed work is never lost — a repo is
skipped, never forced, when the current branch has unpushed commits or no upstream,
or when HEAD is detached.

Uncommitted work (staged/unstaged tracked changes **and** untracked, non-ignored
files) is **parked**, not left to block syncing: once no dirty file has been touched
for 24h (`REPO_AUTOPULL_PARK_IDLE_HOURS`), the script copies everything to
`~/repo-parked/<repo>/<UTC-timestamp>/`, verifies each copy byte-for-byte, then
`reset --hard`s and deletes the originals. Each park dir holds `files/` (exact copies,
repo-relative paths), `tracked.patch` (`git diff --binary HEAD`, incl. deletions),
`status.txt`, and `INFO` (branch, HEAD sha, restore commands). Trees touched within
24h, or over 500 MiB of dirty files, are left alone and that repo is skipped. Nothing
under `~/repo-parked` is auto-deleted. To find a lost file:
`fd <name> ~/repo-parked` or `rg <text> ~/repo-parked/<repo>`.

Two gotchas that were fixed and must not regress:

- The unit **must** set `Environment=PATH=%h/.local/bin:/home/linuxbrew/.linuxbrew/bin:…`.
  systemd's default user PATH has neither, so `git-credential-aztoken` (Azure DevOps)
  and `gh` (GitHub) aren't found and *every* fetch fails silently as "skip: fetch failed".
- Personal `github.com/xuxife/*` repos need a per-repo credential helper, because `gh`'s
  *active* account is `xingfeixu_microsoft` and the corporate token 404s on them:
  `git config --local credential.https://github.com.helper '!f() { test "$1" = get && printf "username=xuxife\npassword=%s\n" "$(gh auth token -u xuxife)"; }; f'`

The two wiki repos (`aks-wiki`, `pp-wiki`) are **shallow** clones. If one falls far
enough behind that its tip drops out of the fetched window, ancestry is unknowable and
the sync reports `outside shallow window`; recover with
`git -C <repo> reset --hard origin/<default>` (there is no local work on those branches).

## Repo index

### AKS RP / product
| Repo | Host | Default | What it is |
| --- | --- | --- | --- |
| `aks-rp` | ADO `CloudNativeCompute` | `master` | **The monorepo.** AKS resource provider + E2E (`test/e2ev3`), deployer charts, and `devinfraservices/` (the dev-infra services + their `openspec`/`GLOSSARY` docs, absorbed from the retired `aks-devinfra` repo). Bazel via `./hack/aksbuilder.sh`. By far the largest (~17G, plus worktrees). |
| `aks-rp-alerts` | ADO `CloudNativeCompute` | `master` | adx-mon alerts + Kusto views for AKS components. Alerts in `charts/rp-alerts/templates`, views in `charts/rp-views/templates`. |
| `aks-region-config` | ADO `CloudNativeCompute` | `master` | Go service/config for AKS region + cloud environment definitions. |

### E2E / dev infra
| Repo | Host | Default | What it is |
| --- | --- | --- | --- |
| `aks-e2e-infra` | ADO `CloudNativeCompute` | `main` | E2E **infrastructure as code**: bicep, Grafana dashboards-as-code, Kusto, `openspec`. Migrated off GitHub — the GitHub copy is gone, this is the live one. |
| `aks-e2e-spec-runner` | ADO `CloudNativeCompute` | `main` | "Knowledge-driven verification workspace" — the maintained E2E spec/knowledge-map runner. Superseded the GitHub `aks-rp-e2e` repo. |
| `aks-pipelines` | GitHub `azure-management-and-platforms` | `main` | CI/CD tooling to validate/run `aks-rp` PRs outside ADO; migrating ADO branch policies to local scripts. |
| `aksiknife` | ADO `CloudNativeCompute` | `master` | AKS Infra tooling: `aksiknife` (create/upgrade underlays + infra-api clusters), `aks-prod-tools`, deployer, DRI helpers. |
| `aks-infra-deployer` | ADO `CloudNativeCompute` | `master` | Go deployer executable + EV2 assets for infra services. |
| `aks-infra-mage` | ADO `CloudNativeCompute` | `master` | `go.goms.io/aks/inframage/ci` — shared golang/mage build automation (replaced aks-ci). |

### Build systems
| Repo | Host | Default | What it is |
| --- | --- | --- | --- |
| `mazel` | GitHub `azure-management-and-platforms` | `main` | `mz` — single entry point for AKS build/test/search/release, local or RBE, with an MCP interface; treats many repos as one workspace. |
| `buildfarm` | GitHub `xuxife` (fork) | `main` | Fork of bazelbuild buildfarm (remote cache + execution). **The one pinned repo** — deliberately kept on the `ado/aks-patch-*` branch, so autopull never touches it. |
| `bazel-gazelle` | ADO `CloudNativeCompute` | `master` | Vendored/patched Gazelle BUILD-file generator. |

### Knowledge / docs / agents
| Repo | Host | Default | What it is |
| --- | --- | --- | --- |
| `aks-skills` | ADO `CloudNativeCompute` | `main` | Shared coding-agent **skills** for AKS engineering (TSGs, runbooks, query patterns, review checklists). Source of the `aks-*` skills I use. |
| `aks-troubleshooting-guide` | ADO `CloudNativeCompute` | `master` | Powers the AKS Troubleshooting Guide on Engineering Hub (aka.ms/aks/tsg). **First stop when on call.** |
| `aks-wiki` | ADO `CloudNativeCompute` | **`wikiMaster`** | The **team wiki** — the `CloudNativeCompute.wiki` repo behind `_wiki/wikis/CloudNativeCompute.wiki`. Shallow clone (`--depth 50`); ~31k pages. Edit via a worktree + PR. |
| `pp-wiki` | ADO `CloudNativeCompute/personalplayground` | `main` | **Personal wiki.** Notes filed per alias (mine: `Xingfei-Xu`). Shallow clone. Broadly useful docs get promoted to `aks-wiki`. |
| `ostc-sfi` | GitHub `azure-management-and-platforms` | `main` | SFI tracker: S360 action items for `OSTC_SubscriptionContainer`, `yudian_team`, `huishao_team`. |
| `copilot-canvas` | GitHub `xuxife` (private) | `main` | Canvas-centric personal agent app built on Copilot (Agent Host / AHP canvases, short hidden sessions, Mac + iOS). Started 2026-12-24; design and upstream research under `docs/`. |
| `vscode-agent-ios` | GitHub `xuxife` (private) | `main` | Native SwiftUI iOS client for remote Agent Hosts, plus Go `tools/agent-notify`. Since 2026-12-28 develop on the devbox (worktrees here, push branches); the Mac (`~/repo/vscode-agent-ios`) only does Apple-only steps: `swift test` (PoCCore imports Security/Network/CryptoKit), xcodebuild, simulator, Release IPA, phone install. Every pushed branch runs `.github/workflows/mac-ci.yml` on self-hosted runner `xuxife-macbook` (`make test`, `make build`, agent-notify `go test`); read results with `gh run list/view -R xuxife/vscode-agent-ios` as `xuxife`. Release and device steps go to a Mac Agent Host remote session (`create_remote_session`), not SSH. Read the repo's `AGENTS.md` first. |

### Upstream / external
| Repo | Host | Default | What it is |
| --- | --- | --- | --- |
| `eno` | GitHub `Azure` | `main` | Dynamic Kubernetes config management (synthesize / reconcile / react). |
| `go-workflow` | GitHub `Azure` | `main` | Go DAG workflow library (retry/timeout/conditions/interceptors). |
| `Networking-Aquarius` | ADO `One` | `master` | Azure networking service repo (CNI / CNS / DNC packaging, metrics, monitors). |
| `devbox` | GitHub `xuxife` | `main` | This devbox itself: bicep for the Ubuntu VM + Tailscale + `bootstrap/bootstrap.sh`. |
