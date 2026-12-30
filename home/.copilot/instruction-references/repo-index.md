---
keywords: [repo layout, clone, worktree, which repo, ~/repo, aks-rp clone, partial clone, lazy fetch, investigation, main clone, what is this repo]
last_verified: 2026-12-30
verified_by: listed every clone under ~/repo, read each README/AGENTS.md, checked repo-autopull.timer (2026-12-30)
freshness_days: 90
---

# Reference: `~/repo` layout and repo index

All my clones live flat under `~/repo`. Two kinds of entries, always paired:

| Entry | What it is |
| --- | --- |
| `~/repo/<name>` | The **main clone**, parked on its default branch (whatever `origin/HEAD` says — usually `master`/`main`, but e.g. `aks-wiki` uses `wikiMaster`) |
| `~/repo/<name>.worktrees/<topic>` | **Linked worktrees** for feature/agent work on that repo |

Rules:

- **Any repo I use more than once gets a main clone at `~/repo/<name>`** (named
  after the remote repo). Don't clone into `/tmp`, the session folder, or a second
  directory for the same remote. The autopull timer below `scan`s `~/repo`, so a new
  clone is kept on the latest default branch with no extra setup. Add a row to the
  index below when you clone something new.
- **Investigation uses the main clone; development uses a worktree.** Reading code,
  `rg`, `git log`/`blame`/`show`, and read-only tools run directly in
  `~/repo/<name>` (`git -C ~/repo/<name> fetch` first if you need minutes-fresh
  `origin`). As soon as the task will edit files, commit, or switch branches,
  create a worktree:
  `git -C ~/repo/<name> worktree add ~/repo/<name>.worktrees/<topic> -b xuxife/yy/mm/dd/<feature> origin/<default>`.
- **Never do feature work in the main clone.** Never edit files in it, commit to
  it, or check out another branch there. It is kept on the default branch and
  fast-forwarded to `origin` hourly (see below). Local commits or a feature
  branch there make autopull skip the repo, so it silently goes stale for every
  other session.
- Worktrees go **only** in the sibling `~/repo/<name>.worktrees/<topic>` directory.
  Don't use `~/repo/<name>-wt-*`, `~/repo/<name>-wt/`, `~/repo/<name>-worktrees/`,
  `~/repo/worktrees/`, or the retired in-repo `~/repo/<name>/.worktrees/`. Remove a
  worktree with `git worktree remove` once its branch is merged.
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
| `Compute-ContainerServices-GenevaActions` | ADO `One` | `master` | AKS **Geneva Actions** (operator actions run through Geneva) + EV2. Read `AGENTS.md` for the Key Vault ownership rules before touching certs. |
| `fleet-workload` | ADO `CloudNativeCompute` | `main` | Fleet's custom `kube-controller-manager` build (only the Deployment/DaemonSet controllers, scoped namespaces). |
| `fleet-networking` | GitHub `Azure` | `main` | Fleet multi-cluster networking: export a service from one cluster, multi-cluster services across member clusters. |
| `aro-quotaizer` | ADO `AzureRedHatOpenShift` | `main` | ARO **Quotaizer**: automated quota management service that allocates group quota to subscriptions and requests group-quota increases. |

### AKS sandbox / AI runtime / extensions
| Repo | Host | Default | What it is |
| --- | --- | --- | --- |
| `agent-sandbox-extension` | ADO `CloudNativeCompute` | `main` | AKS **Agent Sandbox** cluster extension: Helm chart (`charts/agent-sandbox-aks`) + Extension Manager registration. |
| `aks-sandbox-demo` | ADO `CloudNativeCompute` | `main` | Secure Sandbox Runtime on AKS: CLI quickstart, user/operator guides, docs index. |
| `pod-snapshot-restore-extension` | ADO `CloudNativeCompute` | `main` | **Pod Snapshot Restore (PSR)**: whole-pod snapshot/restore for Kata + Cloud Hypervisor and Managed VN2 sandboxes, shipped as an AKS core cluster extension. Pre-preview. |
| `aks-ai-runtime` | ADO `CloudNativeCompute` | `main` | AKS AI Runtime: AKS forks of the Kueue/KubeRay Helm charts (`microsoft.kueue`/`microsoft.kuberay` extensions) + the managed Kueue extension controller. Migrated from GitHub 2026-08. |
| `aks-agentic-workflows` | ADO `CloudNativeCompute` | `main` | Declarative deployment repo for AKS team agentic workflows on **Turn**: `Environment` declarations (via `aks-sandbox-operator`), governed resources, team apps. |
| `aks-dovetail` | ADO `CloudNativeCompute` | `main` | AKS packaging/deployment wrapper for upstream Dovetail: snapshots upstream revisions, builds the images for AKS ACR, emits infra-deployer components for `dt-*` underlays. |

### E2E / dev infra
| Repo | Host | Default | What it is |
| --- | --- | --- | --- |
| `aks-e2e-infra` | ADO `CloudNativeCompute` | `main` | E2E **infrastructure as code**: bicep, Grafana dashboards-as-code, Kusto, `openspec`. Migrated off GitHub — the GitHub copy is gone, this is the live one. |
| `aks-e2e-spec-runner` | ADO `CloudNativeCompute` | `main` | "Knowledge-driven verification workspace" — the maintained E2E spec/knowledge-map runner. Superseded the GitHub `aks-rp-e2e` repo. |
| `aks-pipelines` | GitHub `azure-management-and-platforms` | `main` | CI/CD tooling to validate/run `aks-rp` PRs outside ADO; migrating ADO branch policies to local scripts. |
| `aksiknife` | ADO `CloudNativeCompute` | `master` | AKS Infra tooling: `aksiknife` (create/upgrade underlays + infra-api clusters), `aks-prod-tools`, deployer, DRI helpers. |
| `aks-infra-deployer` | ADO `CloudNativeCompute` | `master` | Go deployer executable + EV2 assets for infra services. |
| `aks-infra-mage` | ADO `CloudNativeCompute` | `master` | `go.goms.io/aks/inframage/ci` — shared golang/mage build automation (replaced aks-ci). |
| `aks-infra-pipeline` | ADO `CloudNativeCompute` | `master` | Generator for EV2 artifacts + ADO release pipelines for components released with `aks-infra-deployer`. |
| `aks-managed-dalec` | ADO `CloudNativeCompute` | `main` | **Managed DALEC**: automated build/test/sign/publish pipeline for AKS container images and packages; partners onboard with `onboard.yml` + specfile. |
| `coerce` | ADO `CloudNativeCompute` | `main` | Plugins/workstreams built on the `coercion` workflow framework for safe, reportable multi-step automation. |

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
| `aks-handbook` | GHE `msft.ghe.com/azure-cloud-native` | `main` | AKS team handbook (mdBook): `prd/`, `rfd/`, `decisions/`, `design/`, `lrb/`, `communication/`, retirements and breaking changes. Use the `xingfeixu` GHE account. |
| `sreagent-teams-bot` | ADO `CloudNativeCompute` | `main` | Microsoft Teams bot that bridges chat messages to an Azure **SRE Agent**. |
| `esme-permissions` | ADO `esme/permissions` (repo `azuredevops`) | `main` | Production YAML for the **1ES Permission Service** (EngTenant access policies, `policies/EngTenant/`). Permission changes are security-sensitive: get explicit approval first. |
| `azure-devops-copilot-plugin` | GitHub `microsoft` | `main` | Azure DevOps plugin for the GitHub Copilot app (My Work, PRs, work items). Preview. |
| `copilot-canvas` | GitHub `xuxife` (private) | `main` | Canvas-centric personal agent app built on Copilot (Agent Host / AHP canvases, short hidden sessions, Mac + iOS). Started 2026-12-24; design and upstream research under `docs/`. |
| `vscode-agent-ios` | GitHub `xuxife` (private) | `main` | Native SwiftUI iOS client for remote Agent Hosts, plus Go `tools/agent-notify`. Since 2026-12-28 develop on the devbox (worktrees here, push branches); the Mac (`~/repo/vscode-agent-ios`) only does Apple-only steps: `swift test` (PoCCore imports Security/Network/CryptoKit), xcodebuild, simulator, Release IPA, phone install. Every pushed branch runs `.github/workflows/mac-ci.yml` on self-hosted runner `xuxife-macbook` (`make test`, `make build`, agent-notify `go test`); read results with `gh run list/view -R xuxife/vscode-agent-ios` as `xuxife`. Release and device steps go to a Mac Agent Host remote session (`create_remote_session`), not SSH. Read the repo's `AGENTS.md` first. |

### Upstream / external
| Repo | Host | Default | What it is |
| --- | --- | --- | --- |
| `eno` | GitHub `Azure` | `main` | Dynamic Kubernetes config management (synthesize / reconcile / react). |
| `go-workflow` | GitHub `Azure` | `main` | Go DAG workflow library (retry/timeout/conditions/interceptors). |
| `Networking-Aquarius` | ADO `One` | `master` | Azure networking service repo (CNI / CNS / DNC packaging, metrics, monitors). |
| `devbox` | GitHub `xuxife` | `main` | This devbox itself: bicep for the Ubuntu VM + Tailscale + `bootstrap/bootstrap.sh`. |
| `vscode` | GitHub `microsoft` | `main` | Code - OSS (VS Code) source. Reference for Agents window / Copilot SDK / canvas behavior; read `AGENTS.md` first. |
| `dsh-superagent-prototype` | GitHub `deepseek-ai` | `main` | DeepSeek research prototype of a proactive repo-level coding agent ("super-agent"). Reference reading only. |

### Personal / non-work
| Repo | Host | Default | What it is |
| --- | --- | --- | --- |
| `finance` | GitHub `xuxife` (private) | `main` | Personal finance workspace (`tax/`, `invest/`, `house/`, `research/`). Uses the `xuxife` credential helper above. |
| `AirSIM` | GitHub `kai-wu-cortex` | `main` | Third-party: Android-as-cellular-endpoint calling/SMS for iPhone + Apple Watch. Reading only. |
| `GestaltX` | GitHub `huami1314` | `main` | Third-party: MobileGestalt editor for iPhone/iPad. Reading only. |

## Layout cleanup (2026-12-30)

Old worktree paths were moved with `git worktree move`. A session that still
refers to an old path should use the new one:

- `~/repo/aks-rp-wt/<topic>` → `~/repo/aks-rp.worktrees/<topic>`;
  `~/repo/aks-rp-wt-<topic>` → `~/repo/aks-rp.worktrees/<topic>`.
- `~/repo/sreagent-teams-bot-wt-<topic>` → `~/repo/sreagent-teams-bot.worktrees/<topic>`.
- The feature branches that were checked out in the main clones of `aro-quotaizer`,
  `fleet-workload`, and `fleet-networking` now live in `<name>.worktrees/<topic>`; the
  main clones are back on `main`. `fleet-workload`'s `sync-from-kubernetes.sh` always
  shows as modified, because the committed file has CRLF while `.gitattributes` says
  `eol=lf`. That is line-ending noise, not work.
- The duplicate `azuredevops` clone (same remote as `esme-permissions`) was parked
  whole at `~/repo-parked/azuredevops/20261230T034208Z-duplicate-clone` because it
  holds five local-only `xuxife/*` branches; its `.INFO` file explains how to restore them.

Remaining debt: `invest.worktrees` (empty) and `prometheus-extensions.worktrees` have
no main clone.
