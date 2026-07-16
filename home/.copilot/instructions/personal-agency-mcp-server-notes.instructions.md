# Personal instructions: Agency MCP server notes

Per-server notes:
- **ado** requires `-- --org msazure`.
- **kusto** is native/fast; pass `cluster_uri` + `database` in call args.
  Common AKS clusters: `akshuba.centralus` / `akshubb.westus3` (db `AKSprod`),
  `aksccplogs.centralus` (db `AKSccplogs`), `aksinfra.centralus` (`AKSinfra`),
  `azcore.centralus` (`Fa`, `Crp`), `armprodgbl.eastus` (`ARMProd`),
  `icmcluster` (`IcmDataWarehouse`), `aksminfradm.centralus` (`AKSmetrics`).
- For **icm**, prefer the live `icm` server over backfilled Kusto.

**Headless auth is automatic — just call `amcp` normally.** Several remote servers
(icm, workiq, ecs, atlas, service-tree, top, s360-breeze, enghub, engage, cloudbuild,
smart-dri) can't authenticate headlessly on their own: in an agent session az goes
"agentic", bypasses its token cache, and dead-ends on an interactive login. `amcp`
transparently works around this — on an auth hang it discovers the server's
url/scope/client from the agency session log, mints a token via
`azureauth --mode devicecode` (never pops a browser), proxies through
`agency mcp remote --header`, and caches the `(url, scope, client_id)` triple in
`~/.local/agency/amcp_header_auth.json` (later calls ~2-3s). Per-server client differs
(agent365 `aebc6443`, az-default `04b07795`, or a server-specific one); using the wrong
one gives AADSTS65002, so `amcp` discovers/tries candidates and caches the winner. If no
candidate can mint silently it fails fast (exit 3) with the exact `azureauth` command to
run once interactively, and negative-caches (re-probed after 6h or by deleting the entry).
An interactive terminal needs none of this (no `COPILOT_AGENT_SESSION_ID` → az serves a
cached token).

When a task clearly needs one of these (incidents, Kusto, ADO, Graph, etc.),
just call it via `amcp` rather than asking me to wire up MCP config.
