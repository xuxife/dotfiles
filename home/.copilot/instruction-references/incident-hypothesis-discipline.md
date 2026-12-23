---
keywords: [hypothesis, root cause, rca, incident investigation discipline, evidence]
last_verified: 2026-09-15
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 180
---

# Reference: hypothesis discipline when investigating an incident

Applies to any live-site / IcM / debugging investigation. These are corrections
for specific failure modes I have actually committed, each with the evidence
that should have stopped me. Read this **before** proposing a root cause or a
mitigation.

## ⚠️ The one-line summary

**Impact being cluster-wide does NOT mean the cause is cluster-wide.** Most of
the failures below cascade from conflating those two, then manufacturing
evidence to justify the switch.

---

## 1. Never abandon a hypothesis because of social pressure

The single worst failure. Timeline from a real Sev2 (IcM 21000001771303):

| Time | What happened |
|---|---|
| T+0 | I identified 2 flapping nodes, noted IMDS (link-local, does **not** traverse UDR/NVA) was timing out on them, and recommended **cordon + drain + reimage**. This was correct. |
| T+20m | User relayed: *"客户不认为这是 single node issue"* |
| T+21m | I replied *"客户是对的，我前面聚焦两个节点是收窄了"* and abandoned it |
| T+14h | Bridge found `mlx5_core enP30321s1: TX timeout on queue: 24` — a stalled NIC TX queue on **exactly those nodes**. Mitigation: remove those nodes from the data path. |

**I was right at T+0 and talked myself out of it in one turn.** The customer's
objection was about the *scope of impact*; I treated it as refuting the *locus
of cause*. Those are different claims.

### The rule

When someone pushes back on a hypothesis, **first classify what they are
actually disputing**:

| They are disputing | Correct response |
|---|---|
| Scope of **impact** ("more than 2 nodes are affected") | Agree on impact, **keep** the cause hypothesis, and state the discriminating test |
| The **cause** itself, with new evidence | Re-evaluate genuinely |
| The **cause**, with no new evidence | Hold position, name the falsifiable test, and say what result would change your mind |

The answer I should have given:

> Impact is cluster-wide — agreed, ~33 nodes had heartbeat 504s. But the
> *source* may still be these 2 nodes, because every node's kubelet talks
> through shared paths. Discriminating test: if it were a systemic cause, the
> failure rate should be roughly uniform across nodes; if it is these 2, the
> distribution should be extremely skewed. Let me measure that.

**Agreeing to be agreeable is not humility — it discards evidence.** Genuine
humility is changing position when *data* changes, and holding it when only the
*conversation* changes.

## 2. Do not let a "fleet-wide" count be manufactured by a bad threshold

Immediately after abandoning the node hypothesis I went looking for support and
found it — by counting any node with **≥1** `WireserverUnreachable` /
`IMDSUnreachable` event as "affected". That turned 2 severely broken nodes into
"17 nodes / 12 pools / ~200 nodes", which looked like proof the problem was
systemic.

The real distribution was wildly skewed:

| Node | NotReady events (24h) |
|---|---|
| `aks-umesaz3-...-vmss000000` | 55 |
| `aks-imdmes3-...-vmss000003` | 54 |
| same-pool sibling `vmss000005` | **0** |

**Before claiming a problem is widespread:**

- Plot the **distribution**, not the count of entities crossing a threshold of 1.
- Report `p50 / p95 / max per entity`, or at minimum `top-N vs median`.
- Ask: *is this a population shift, or a few outliers plus background noise?*
- A same-pool, same-workload, same-SKU sibling at **zero** is the strongest
  possible signal that the cause is node-local. Do not explain it away.

## 3. When you find a strong physical signal, do not demote it to fit a narrative

I measured, on the failing node vs its healthy sibling:

| Metric | bad node | control | ratio |
|---|---|---|---|
| **VF NIC RX drops** (`enP30321s1`) | 71,587 | 1,051 | **68x** |
| TCP mem (pages) | 8,591 | 76 | **113x** |
| conntrack count/max | 4,419 / 2,097,152 | 4,197 / 2,097,152 | — |

`enP30321s1` is literally the interface that was later found stalling. I found
this, then wrote: *"现象真实（70x）但很可能是结果或并行因素，不是主因"* — because by
then I had adopted an admission-webhook narrative and this didn't fit.

**Rule:** a large, physical, hardware-level asymmetry between a broken host and
a matched control is **primary evidence**. A software-layer theory that cannot
explain it is incomplete. Explicitly ask *"does my current hypothesis explain
this 68x?"* — and if not, the hypothesis is wrong or partial.

## 4. Use the control group you already have — especially when it disproves you

I concluded the Azure Policy (gatekeeper) webhook was the root cause, and that
excluding `kube-node-lease` from it fixed the cluster. The data I had **already
pulled** disproves both:

| Hour (UTC) | ns | gatekeeper in path | p99 | 504 |
|---|---|---|---|---|
| 14:00 | kube-node-lease | 29% (rolling out) | 7,014 ms | 28 |
| 14:00 | elastic-system | **100%** | 5,008 ms | **356** |
| 15:00 | kube-node-lease | **0%** (excluded) | 201 ms | 7 |
| 15:00 | elastic-system | **100%** | 2,985 ms | **11** |
| 18:00 | kube-node-lease | 0% | 19 ms | 0 |
| 18:00 | elastic-system | **100%** | **94 ms** | **0** |
| 01:00 | elastic-system | **100%** | **39 ms** | **0** |

Two independent refutations sitting in one table:

1. **`elastic-system` recovered to 39–94 ms p99 with zero 504s while still 100%
   traversing the same gatekeeper webhook.** If the webhook were the cause, that
   is impossible. The webhook costs ~40 ms when the network is healthy; the
   5-second timeouts were the transport underneath failing.
2. **Both namespaces recovered at the same hour, but only one had my change.**
   So the recovery cannot be attributed to my change. The untouched namespace
   *was* the control group and it behaved identically.

**Rule:** before claiming an intervention worked, find something comparable that
you did **not** change and check whether it moved too. In a shared-infrastructure
system there is almost always a natural control (another namespace, another
node pool, a sibling cluster, a different verb on the same object). If the
control moved the same way, you measured the environment, not your fix.

Related cheap control that is almost always available: **same object, different
verb**. `get` on a Lease (no admission) vs `update` on the same Lease (admission)
isolates the webhook from everything else.

## 5. Latency pinned exactly at the timeout means "no answer", not "slow"

Observed `mutating-webhook: 2.000233731s` (timeout 2s) and
`validating-webhook: 2.994377515s` (timeout 3s), with p50 — not just p99 —
sitting on the timeout value, plus `failed-open` annotations.

That shape means the callee **never responded**. Combined with the callee's CPU
being near-idle, the correct reading is **the request never arrived** (transport
broken), not "the callee is overloaded".

I reached this conclusion first, then reversed it twice under conversational
pressure, then finally needed the kernel log to settle it.

**Rule:** `p50 == configured timeout` + low callee CPU ⇒ look at the path, not
the callee. And: **"CPU is low" is evidence, not an inconvenience.** If a
component is blamed for latency but is idle, the blame is misplaced.

## 6. Do not mutate a production cluster to test a hypothesis during a live Sev2

I recommended patching `timeoutSeconds` and `namespaceSelector` on the
gatekeeper webhook config. Both were reverted by addon-manager within 2–20
seconds (`addonmanager.kubernetes.io/mode: Reconcile`), so the object was
**changed twice** in 25 seconds — and a 819x-504 burst correlated with exactly
that window. My diagnostic action plausibly caused an outage spike.

**Rules:**

- Check for `addonmanager.kubernetes.io/mode: Reconcile` / managed-by labels
  **before** proposing an edit. Managed objects cannot be hand-edited; the edit
  plus its revert is two disruptive events, not zero.
- Prefer **read-only discrimination** (logs, counters, matched controls) over
  configuration changes.
- If a config change is genuinely the only discriminator, propose it on a
  **non-incident** cluster with the same symptom first. (This part I did do
  later, and it was the right instinct.)
- Never hand over a change you believe is wrong just because it was requested,
  without the objection, the risk, and the rollback trigger written down in the
  same message.

## 7. Track hypothesis state explicitly; do not silently re-litigate

Over ~4 hours I asserted, in order: node-local → not node-local → conntrack →
VF RX drops → konnectivity tunnel saturation → gatekeeper overload → gatekeeper
unreachable → tunnel again. Several reversals were triggered by a question, not
by data.

**Keep a running table and restate it whenever the position changes:**

| Hypothesis | Status | Evidence for | Evidence against | Test that would settle it |
|---|---|---|---|---|

Rules that fall out of it:

- A hypothesis marked **disproven** stays disproven unless new data revives it.
- When reversing, say **which new datum** caused the reversal. If you cannot
  name one, you are reacting to tone — don't reverse.
- Distinguish **trigger** / **amplifier** / **symptom** explicitly. In this
  incident: NIC TX queue stall = trigger; Azure Policy wildcard webhook forcing
  every write through the tunnel = amplifier; elastic-operator restarts =
  symptom. All three are real; only one is the root cause. Calling an amplifier
  the root cause sends the incident to the wrong team.

## 8. Mitigation-first: reversible and cheap beats elegant and explanatory

The eventual fix was what I proposed in the first 20 minutes — **take the bad
nodes out of the data path**. It is reversible, low-risk, and does not require
knowing the mechanism.

**When a small set of entities is disproportionately implicated, propose
removing them from service immediately, in parallel with (not after) root-cause
work.** A full mechanistic explanation is not a prerequisite for stopping
customer pain. Explicitly separate the two tracks when reporting:

> **Mitigation** (do now, reversible): drain/cordon nodes X and Y.
> **RCA** (in parallel): why did their NIC stall.

## 9. Writing to the incident record

- Distinguish **confirmed / suspected / disproven** in the text itself.
- State what would falsify the claim.
- Do not claim an intervention worked without a control (see §4).
- Prefer a shorter post you will not have to retract. Retractions on a customer-
  visible CRI cost far more credibility than an initial "we do not yet know".
