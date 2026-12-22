---
keywords: [host networking, node bootstrap, konnectivity, cni, storage, azure rp ownership, crp, nrp, vm to node, nodes not ready]
last_verified: 2026-09-15
verified_by: file last edited (baseline 2026-12-22)
freshness_days: 180
---

# Reference: Azure internals — host networking, the RPs, and how a VM becomes an AKS node

A standing reference so an investigation does not have to rebuild this from
scratch. Written up after IcM 21000001771303 (an `mlx5_core` TX-queue stall that
presented as cluster-wide API-server latency), where not knowing the VF/synthetic
NIC split cost hours.

**Trust levels used below**: ✅ verified against a repo path or a live query in
this environment · 📄 from a public Microsoft paper · ⚠️ architectural
understanding, worth re-verifying before quoting to a partner team.

---

## 1. The Azure host: what actually runs on the physical machine

```
┌──────────────────── Physical host (a "node" in Fabric terms) ─────────────────┐
│                                                                               │
│  ┌── Host OS / root partition ──────────────────────────────────────────┐     │
│  │  Hyper-V              VM lifecycle, vCPU/memory, VMBus               │     │
│  │  VFP                  programmable virtual switch = SDN DATA plane   │     │
│  │  NMAgent              SDN CONTROL-plane agent; programs VFP; owns VF │     │
│  │  Host Agent           VM health, extension (CSE) delivery            │     │
│  │  Wireserver 168.63.129.16   endpoint exposed to guests               │     │
│  └──────────────────────────────────────────────────────────────────────┘     │
│                                                                               │
│  ┌── SmartNIC (FPGA) + ConnectX ────────────────────────────────────────┐     │
│  │  offloaded VFP flow tables; SR-IOV PF and its VFs                    │     │
│  └──────────────────────────────────────────────────────────────────────┘     │
│                                                                               │
│  ┌── Guest VM ──────────────────────────────────────────────────────────┐     │
│  │  eth0  (synthetic, hv_netvsc)  ← holds the IP, always present        │     │
│  │   └─ enPXXXXsY (VF, mlx5_core) ← real hardware, can vanish           │     │
│  │  waagent  → talks to Wireserver                                      │     │
│  └──────────────────────────────────────────────────────────────────────┘     │
└───────────────────────────────────────────────────────────────────────────────┘
```

### 1.1 SR-IOV, PF and VF

**SR-IOV** is a PCIe standard letting one physical NIC present itself as many
independent PCIe devices.

| Term | Meaning |
|---|---|
| **PF** (Physical Function) | the NIC itself; owned by the host, does configuration |
| **VF** (Virtual Function) | a slice of the PF — own queues, own DMA, own MAC — that can be **passed through** directly to one guest |

A VF passed into a guest means **the guest driver talks to hardware directly and
the host CPU is not on the data path at all**. That is Accelerated Networking.

### 1.2 The two-NIC bond — the single most important thing to know

Because a VF is real hardware, it cannot follow a VM through live migration or
host maintenance. Azure's answer is a bond:

| | `eth0` | `enPXXXXsY` |
|---|---|---|
| What | Hyper-V synthetic device | SR-IOV VF, real hardware |
| Driver | `hv_netvsc` | `mlx5_core` (NVIDIA/Mellanox ConnectX) |
| Path | via host vSwitch (slow) | direct to hardware (fast) |
| Has the IP? | ✅ yes | ❌ no |
| Can disappear? | ❌ never | ✅ at any time |

`eth0` is primary and holds the IP; the VF is enslaved to it. Healthy ⇒ all
traffic rides the VF. VF revoked ⇒ `hv_netvsc` silently takes over, apps never
notice, connections survive. VF returns ⇒ traffic moves back.

📄 *"Azure Accelerated Networking: SmartNICs in the Public Cloud"*, NSDI 2018.

> ⚠️ **Failure mode that defeats the failover** (this is what bit us): if the VF
> is **still present but internally broken** — e.g. one TX queue frozen — the
> kernel considers it healthy and **never fails over**. The stall persists
> indefinitely. Failover only covers *removal*, not *malfunction*.

### 1.3 Reading `mlx5_core` TX timeout logs

```
mlx5_core 7671:00:02.0 enP30321s1: TX timeout on queue: 24, SQ: 0x1f8, CQ: 0xaed,
    SQ Cons: 0xe4ae SQ Prod: 0xe5a0, usecs since last trans: 2739460000
```

| Field | Meaning |
|---|---|
| `queue: 24` | NICs are multi-queue (≈ one per CPU). A TCP flow is hashed to **one** queue by 5-tuple. **One dead queue ⇒ some connections die, others are perfectly fine.** |
| `SQ` Send Queue | ring where the **driver** posts descriptors to transmit |
| `CQ` Completion Queue | ring where the **hardware** posts "sent" notifications |
| `Prod` producer index | how many the software has posted |
| `Cons` consumer index | how many the hardware has completed |
| `Prod − Cons` | packets in flight. `0xe5a0 − 0xe4ae = 242` stuck. |
| `usecs since last trans` | time since the last successful transmit on that queue |

**Diagnostic rules:**

- **`Cons` unchanged across two samples ⇒ the queue is frozen, not slow.** If
  `Prod` is also unchanged, the ring is full and the driver has given up too.
- The netdev watchdog re-logs every **15 s** per queue (mlx5 default), so a
  15-second cadence is the watchdog, not 15-second-spaced incidents.
- `usecs since last trans` deltas should match wall-clock deltas between log
  lines — if they do, it is **one continuous stall**, not repeated events.
- **Per-queue failure explains bimodal (0% / 100%) symptoms.** If something fails
  totally for minutes then works perfectly, suspect per-queue/per-flow hashing
  before suspecting overload; overload degrades gradually.
- Microsoft/NVIDIA framing is **"transmit-completion processing" stall**, not
  "transmit" stall: packets may leave, but completions are not processed, so the
  driver never advances `Cons`. Under suspicion: `mlx5_core`, NAPI completion
  handling, **BQL** (Byte Queue Limits — if its byte accounting leaks, the kernel
  believes the queue is permanently full), kernel scheduling.

### 1.4 VFP — the host SDN data plane

**VFP** (Virtual Filtering Platform) is Azure's programmable vSwitch. Everything
you configure in the portal ends up as VFP rules.

📄 *"VFP: A Virtual Switch Platform for Host SDN in the Public Cloud"*, NSDI 2017.

**Model: layered match-action tables.** A packet traverses an ordered stack of
*layers*; each layer holds *groups* of *rules*; each rule is match + action. Each
layer may rewrite the packet, and the next layer sees the rewritten version.

| Layer (typical order, outbound) | Owner concept | Does |
|---|---|---|
| VNET | virtual network | encap: guest `10.224.x.x` → host physical address (overlay) |
| NAT / LB | Load Balancer | VIP ↔ DIP, SNAT port allocation |
| ACL | NSG | 5-tuple allow/deny |
| Routing | UDR / route table | next-hop selection, e.g. → NVA |
| Metering | billing | counters |

Inbound traverses the same layers in reverse, decapsulating and un-NATing.

**Flow caching — why this matters for debugging:**

```
first packet of a flow  → full layer-by-layer evaluation (slow path, host CPU)
                        → result compiled into a single "unified flow" entry
subsequent packets      → one hash lookup, action applied directly (fast path)
with AccelNet           → the unified flow is offloaded to the SmartNIC FPGA,
                          host CPU sees zero packets
```

Consequences worth remembering:

- **Connection *establishment* is expensive, steady-state is nearly free.** A host
  under flow-table pressure shows up as *new connections* failing while existing
  ones are fine.
- Rules are **stateful per direction**: a rule can create the paired reverse-flow
  entry, which is how NSG "allow established" behaves without an explicit rule.
- A VFP reprogram (NSG edit, NMAgent update, migration) can **invalidate cached
  flows**, forcing re-evaluation — a latency spike with no config error visible.
- **SNAT port exhaustion** lives in the NAT layer. Symptom: outbound connections
  to *one* destination fail while everything else works, because SNAT ports are
  allocated per destination endpoint.

### 1.5 NMAgent, Wireserver, IMDS — three different things

| | NMAgent | Wireserver | IMDS |
|---|---|---|---|
| Where | host process | host endpoint `168.63.129.16` | host endpoint `169.254.169.254` |
| Plane | SDN **control** | VM control | metadata |
| Serves | programs VFP, manages VF attach/detach | goal state, extensions (**CSE arrives here**), certs, DNS forwarding | VM metadata, **Scheduled Events**, MSI tokens |
| Guest client | none (invisible to guest) | `waagent` | anything doing HTTP with `Metadata:true` |

> 🔑 **IMDS is link-local (RFC 3927).** It does **not** traverse UDRs, NVAs,
> firewalls, or the VNet at all. **An IMDS timeout therefore excludes all customer
> network configuration and localises the fault to the node/host.** This is one of
> the highest-value discriminators available in an AKS investigation — and in
> 21000001771303 it was correct from the first 20 minutes.

Corollaries: `NoVMEventScheduled: Unable to verify scheduled events (IMDS
unavailable)` is a *node-local* signal. `WireserverUnreachable` is weaker —
`168.63.129.16` is host-served but not link-local.

---

## 2. The resource providers, and who owns what

```
                     user / az / Portal
                              ↓
                    ┌───────────────────┐
                    │        ARM        │  auth, RBAC, quota, routing, resource graph
                    └─────────┬─────────┘  (knows nothing about any domain)
             routed by provider namespace
   ┌──────────┬───────────┬───────────┬────────────┐
   ↓          ↓           ↓           ↓            ↓
 CRP        NRP         SRP       AKS RP        others
 Compute    Network     Storage   ContainerService
   │          │           │           │
   │          │           │           └─ owns no hardware; orchestrates the others
   └──────────┴───────────┴─── Fabric Controller ──→ physical hosts
                                (placement, fault/update domains, power)
```

| RP | Namespace | Owns |
|---|---|---|
| **CRP** | `Microsoft.Compute/*` | VM, VMSS, Disk, Image/SIG, Extensions |
| **NRP** | `Microsoft.Network/*` | VNet, Subnet, NIC, NSG, LB, PublicIP, RouteTable |
| **SRP** | `Microsoft.Storage/*` | StorageAccount, File share, Blob |
| **AKS RP** | `Microsoft.ContainerService/*` | ManagedCluster, AgentPool — a *client* of the above |

**Fabric Controller** is the datacenter-level scheduler: which physical host, which
rack, which fault domain / update domain, power and cooling envelopes.

Practical notes:

- AKS puts every derived resource in the **managed resource group**
  `MC_<customerRG>_<clusterName>_<region>`. ✅ Admin/Geneva actions that address the
  *ManagedCluster* take the **customer** RG; `MC_` yields 404.
- A failure at any layer surfaces upward with the *outer* RP's error text, which
  is often unhelpful — go to the owning RP's telemetry.

---

## 3. VM → AKS node, end to end

### Phase 1 — RP resolves intent

`PUT .../agentPools/<name>` → 202 → Service Bus → HCP runs **goal resolvers**
✅ [`resourceprovider/server/microsoft.com/asyncoperationsprocessor/goalresolvers/`](/home/xingfeixu/repo/aks-rp/resourceprovider/server/microsoft.com/asyncoperationsprocessor/goalresolvers)
— one per concern (`vmss_agentpool_*`, `agentpool_configmap_*`,
`azure_policy_addon_goal_resolver.go`, …).

### Phase 2 — AgentBaker produces the bootstrap payload

✅ [`.github/.copilot/domain_knowledge/agentbaker_integration.md`](/home/xingfeixu/repo/aks-rp/.github/.copilot/domain_knowledge/agentbaker_integration.md)

| Output | What it is |
|---|---|
| **CustomData** | base64+gzip **cloud-init** (Linux) |
| **CSE** | Custom Script Extension command — the script that actually joins the node |

AgentBaker is both a vendored library and a versioned service; RP can pin an older
version for e.g. security patching.

### Phase 3 — CRP/NRP/Fabric build the VM

```
AKS RP → CRP   create VMSS in MC_… (SKU, count, image=AKSUbuntu-…, CustomData, CSE ext)
CRP    → NRP   NICs on the customer subnet (+ secondary IPs if Azure CNI)
CRP    → Fabric placement across fault/update domains
Fabric → host  OS disk as a COW clone of the SIG node image; VM powered on
NRP    → NMAgent  VNet/NSG/route intent → VFP tables → offload to SmartNIC
NMAgent        carve a VF off the PF, PCIe-attach it   ← enPXXXXsY is born here
```

### Phase 4 — inside the guest

```
kernel  → hv_netvsc → eth0 ; mlx5_core → enPXXXXsY, enslaved to eth0
waagent → Wireserver: fetch goal state
cloud-init (CustomData) → /etc/kubernetes/*, kubelet unit, CA + bootstrap token
Wireserver → CSE → configure containerd, install CNI, start kubelet
```

### Phase 5 — join

```
kubelet → API server FQDN <cluster>-<hash>.hcp.<region>.azmk8s.io
TLS bootstrap: CSR → auto-approved → own client cert
create Node object, report capacity/labels/taints
renew Lease in kube-node-lease every 10s            ← the heartbeat
CNI ready → Node Ready → scheduler starts placing pods
```

> 🔑 The heartbeat is a **write** to `coordination.k8s.io/leases` in
> `kube-node-lease`. It therefore traverses (a) the node's NIC and (b) **every
> admission webhook that matches it**. Both are failure surfaces for NodeNotReady.

---

## 4. AKS networking modes — concrete comparison

Take a cluster with VNet `10.224.0.0/16`, node subnet `10.224.0.0/20`, 3 nodes,
30 pods per node.

### 4.1 kubenet (legacy)

- Pod CIDR is **internal** (e.g. `10.244.0.0/16`), invisible to the VNet.
- Each node gets a `/24` slice; a bridge + UDR per node routes between nodes.
- Pod → outside is **SNATed to the node IP**.

| | |
|---|---|
| VNet IPs used | 3 (just the nodes) |
| Pod reachable from VNet? | ❌ no |
| Limits | UDR table caps cluster size; extra hop; being retired |

### 4.2 Azure CNI (node subnet / "traditional")

Every pod gets a **real VNet IP**, pre-provisioned as **secondary IPs on the node's
NIC**.

```
node nic  10.224.0.4  (primary)
          10.224.0.5 … 10.224.0.35   ← 31 secondary IPs, reserved at node creation
pod A     10.224.0.7   ← a real VNet address
```

| | |
|---|---|
| VNet IPs used | 3 × (1 + 31) = **96**, reserved whether or not pods exist |
| Pod reachable from VNet? | ✅ yes, directly — peered VNets, on-prem via ER can reach the pod |
| No SNAT for east-west | NSG/route rules can target pod IPs |
| Cost | **IP exhaustion** — subnet must be sized `nodes × (maxPods+1)`; a /20 supports ~130 nodes at 31 pods |

Use when pods must be addressable from outside the cluster.

### 4.3 Azure CNI Overlay

Pods get IPs from a **private overlay CIDR** that is *not* part of the VNet;
node-to-node pod traffic is encapsulated. Nodes still hold VNet IPs.

```
node       10.224.0.4        (VNet)
pod A      10.244.1.7        (overlay, per-node /24 from 10.244.0.0/16)
pod → pod across nodes: encapsulated between node IPs
pod → outside VNet: SNAT to node IP
```

| | |
|---|---|
| VNet IPs used | **3** — only the nodes |
| Scale | pod CIDR is independent of the VNet; hundreds of thousands of pods |
| Pod reachable from VNet? | ❌ not directly |
| Trade-off | small encap overhead; loses direct pod addressability |

✅ Feature flags in this repo:
[`toolkit/constvalues/features/containernetworking.go`](/home/xingfeixu/repo/aks-rp/toolkit/constvalues/features/containernetworking.go)
(`AzureOverlayPreview`, `AzureOverlayDualStackPreview`, `AppGatewayWithOverlayPreview`).

**This is the default choice today** unless direct pod addressability is required.

### 4.4 Swift / pod subnet (dynamic IP allocation)

Nodes and pods sit on **separate subnets**, and pod IPs are allocated **on demand**
rather than reserved up front — by a dedicated control plane, **DNC** (Delegated
Network Controller), which *owns a delegated subnet*.

```
node subnet   10.224.0.0/24   ← 3 node IPs
pod subnet    10.225.0.0/16   ← delegated to DNC; pods draw from here dynamically
```

Components ✅ [`swift/README.md`](/home/xingfeixu/repo/aks-rp/swift/README.md):

| Component | Role |
|---|---|
| **DNC / DNC-RC** | allocates Network Containers (NCs) and pod IPs on the delegated subnet |
| **CNS** (Container Network Service) | node-side agent; requests IP batches from DNC, hands them to the CNI plugin |
| **subnet-handler** | ✅ holds the token bound to a delegated subnet; tracks which agent pools still use it, so RP knows when the *last* pool is gone and the subnet can be **undelegated** |
| **dnc-cleanup-svc** | ✅ wipes a DNC partition (Azure Storage/Cosmos Table) during cluster deletion — must finish before undelegation |

✅ RP-side integration lives in `vmss_agentpool_reconciler.go` and
`vmss_subnet_delegation.go`; the networking components are deployed to customer
clusters via **Eno synthesizers** under `swift/synths/` so AKS/Traffic can release
independently.

| | |
|---|---|
| VNet IPs used | 3 nodes + **only the pod IPs actually in use** |
| Pod reachable from VNet? | ✅ yes |
| Best of | real VNet IPs *and* no over-reservation; separate NSG/policy per pod subnet |
| Cost | most moving parts — DNC, CNS, delegation state, cleanup ordering |

> ⚠️ **Operational gotchas seen in real incidents:** subnet **undelegation blocks
> cluster deletion** if `dnc-cleanup-svc` has not finished its partition (a `202`
> from `/clean/<ccpid>` means still cleaning, `404` means done); a wedged DNC
> master-election lease can leave a cluster with no working networking for weeks.
> ACN telemetry is readable from AKS: cluster `https://aznwsdn.kusto.windows.net`,
> database `ACN`, table **`DNCCNSLogs`** (`Timestamp`, not `TIMESTAMP`; region
> casing is mixed).

### 4.5 Quick chooser

| Need | Mode |
|---|---|
| Maximum pod scale, VNet IPs scarce | **Azure CNI Overlay** |
| Pods must be reachable from peered VNet / on-prem | **Azure CNI** or **Swift** |
| Both scale *and* addressability, willing to run more moving parts | **Swift / pod subnet** |
| Legacy only | kubenet |

Orthogonal: the **dataplane** can be `iptables`, `ebpf`/**Cilium** (`azure` +
Cilium, ✅ `EnableCiliumNodeSubnet`), affecting how service/NetworkPolicy is
implemented but not IP allocation.

---

## 5. Konnectivity — connecting a managed control plane to the customer's network

### 5.1 Why it exists

AKS runs the control plane (**CCP**) in Microsoft's tenant while nodes live in the
customer's VNet. Most Kubernetes traffic is **node → API server**, which is fine.
But a few flows are **API server → cluster network**, and there is no route for
them:

| Flow | Why the API server must reach in |
|---|---|
| `kubectl exec` / `attach` / `port-forward` | streams to the kubelet |
| `kubectl logs` | fetches from the kubelet |
| **admission webhooks** | calls a Service/pod inside the cluster |
| aggregated API servers (e.g. metrics-server) | proxies to a Service |

### 5.2 How it works

Upstream **apiserver-network-proxy** (`konnectivity-server` + `konnectivity-agent`),
a Kubernetes SIG project.

```
CCP (Microsoft tenant)                    customer VNet
┌────────────────────────┐                ┌───────────────────────────┐
│ kube-apiserver         │                │  konnectivity-agent × N    │
│   │ egress-selector    │                │   (Deployment, kube-system)│
│   ↓ (unix socket/grpc) │                │        │                   │
│ konnectivity-server ◄──┼── TLS :443 ────┼────────┘ agent DIALS OUT   │
└────────────────────────┘   reverse tunnel└──────────┼────────────────┘
                                                      ↓
                                          kubelet, webhook Services, pods
```

**The agent dials out; the server never dials in.** That is the whole trick — no
inbound path into the customer VNet is required.

✅ Agent args in this repo
([`_konnectivity-agent-deployment.yaml`](/home/xingfeixu/repo/aks-rp/ccp/control-plane-core/charts/kube-control-plane/charts/kube-addons/templates/addons/system-addons/_konnectivity-agent-deployment.yaml)):
`--proxy-server-host=<cluster FQDN or PrivateConnect IP>`, `--proxy-server-port=443`,
`--alpn-proto=konnectivity`, `--agent-identifiers=default-route=true`,
`--health-server-port=8082`, plus `--keepalive-time` / `--xfr-channel-size` /
`--sync-forever` knobs. Auth is either a client cert or a projected
`--service-account-token-path`.

The API server side is wired by an **EgressSelectorConfiguration**, which routes
each traffic class (`cluster` / `master` / `etcd`) to the proxy or direct.

Each proxied connection is a **dial** multiplexed over the agents' gRPC streams.
✅ Server components: `ccp/konnectivity-server-synth/`; autoscaler:
`ccp/konnectivity-agent-autoscaler/`.

### 5.3 Capacity — and the failure mode we hit

Historically the agent count scaled on a **`nodesToReplicas` ladder** in the
`konnectivity-agent-autoscaler` ConfigMap (cluster-proportional-autoscaler,
`--target=deployment/konnectivity-agent`, polled every 10 s so edits apply without
a restart). ✅ Shipped non-e2e default ladder:

```
[1,2] [100,3] [250,4] [500,5] [1000,6] [1500,7] [2000,8] [5000,10]
```

> ⚠️ **Node count is a poor proxy for tunnel load.** A cluster with a wildcard
> admission webhook pushes *every write* through the tunnel — node heartbeats
> alone were ~147k/hour at ~420 nodes — while the ladder still says "4 agents".
> ✅ A **traffic-based autoscaler** (scales on packet pressure, not node count)
> exists in this repo at `ccp/konnectivity-agent-autoscaler/pkg/scaler/` with
> signals like `ScaleUpGatePacketCoverageMissing` / `ScaleUpGatePacketIdleCapacity`
> and a `konnectivity-agent-custom-autoscaler-config` ConfigMap
> (`min_replicas`, `max_replicas`, `packet_threshold_multiplier`,
> `replica_override`, downscale timers).

**Tunnel saturation looks like**: `p50` latency sitting *exactly* on a webhook's
configured timeout, `failed-open` annotations, while the webhook backend's own CPU
is idle — i.e. **the request never arrived**. Do not read that as "the callee is
overloaded".

### 5.4 Admission webhooks are the expensive tenant of this tunnel

Azure Policy ships `gatekeeper-mutating-webhook-configuration` with a **wildcard
rule** (`apiGroups: ["*"]`, `apiVersions: ["*"]`, `resources: ["*"]`,
`operations: [CREATE, UPDATE]`) and a `namespaceSelector` excluding only
✅ `DefaultGatekeeperWebhookExcludedNamespacesV2 = "kube-system,gatekeeper-system"`
([`toolkit/constvalues/addons/azurepolicy/azurepolicy.go`](/home/xingfeixu/repo/aks-rp/toolkit/constvalues/addons/azurepolicy/azurepolicy.go)).

Measured share of gatekeeper webhook calls on one 420-node cluster:

| Resource | Share |
|---|---|
| `leases` in `kube-node-lease` (node heartbeats) | **36.5%** |
| `subjectaccessreviews` (cluster-scoped) | **36.1%** |
| `tokenreviews` (cluster-scoped) | 11.0% |
| everything else incl. real workloads | < 17% |

> ⚠️ Two structural problems worth knowing: `kube-node-lease` is **not** excluded
> by default, so node heartbeats are admission-gated; and **cluster-scoped
> resources cannot be excluded by `namespaceSelector` at all**, so
> `subjectaccessreviews`/`tokenreviews` always traverse it.
>
> The exclusion list is changed **RP-side** via
> `properties.azurePolicyProfile.webhookExclusionList` (Geneva:
> `Edit Json control plane`, `NoCustomerContent`) **+ a reconcile**. ⚠️ Editing the
> webhook object with `kubectl` is futile — it carries
> `addonmanager.kubernetes.io/mode: Reconcile` and is reverted in **2–20 seconds**,
> and the edit+revert pair is itself two disruptive reprogram events.

### 5.5 How the industry solves control-plane / data-plane separation

| Approach | Who | Mechanism | Trade-off |
|---|---|---|---|
| **Reverse tunnel (agent dials out)** | AKS (konnectivity), GKE (konnectivity), earlier AKS `tunnelfront`/`aks-link`, OpenShift `ovn-kubernetes` for HyperShift | agent in the customer network opens a persistent gRPC/TLS stream; server multiplexes dials over it | no inbound path needed; **tunnel is a shared bottleneck and a SPOF** |
| **VNet/VPC integration of the control plane** | EKS (ENIs in the customer VPC), AKS **API Server VNet Integration** | the control plane gets NICs *inside* the customer network; traffic is native routing | no tunnel; consumes customer IPs, tighter coupling to customer network changes |
| **Private Link / private endpoint** | AKS private clusters | solves *inbound* to the API server; **does not** solve API server → cluster | complementary, not a substitute |
| **Peering / dedicated links** | some managed offerings | VNet peering between tenants | operationally heavy at scale |
| **Push-only architecture** | Cluster API, GitOps-style, Karmada pull mode | eliminate API-server→cluster flows by design | cannot support `exec`/`logs`/webhooks the same way |

AKS's own direction is **API Server VNet Integration**, which removes the tunnel
for the traffic that matters by putting the API server on a delegated subnet in the
customer VNet.

---

## 6. Storage / CSI

| Service | Protocol | Driver | Access modes |
|---|---|---|---|
| Azure Disk | block (SCSI/NVMe) | `disk.csi.azure.com` | **RWO** (one node) |
| Azure File | SMB / NFS | `file.csi.azure.com` | **RWX** |
| Blob | fuse | `blob.csi.azure.com` | RWX |

CSI splits in two: ✅ controllers run in the **AKS-managed control plane**
([`overlaymgr/csicontrollers/`](/home/xingfeixu/repo/aks-rp/overlaymgr/csicontrollers)),
node plugins run as a DaemonSet on customer nodes.

**Disk attach path:**

```
PVC → csi-provisioner → CRP: create Managed Disk
    → csi-attacher   → CRP: VM.Update(dataDisks += disk)
    → Fabric/host    : map the disk to that VM
    → guest kernel   : /dev/sdX appears
    → csi-node NodeStageVolume   : mkfs if new, mount to globalmount
    → csi-node NodePublishVolume : bind-mount into the pod dir
    → kubelet        : mount into the container
```

Because a Disk attaches to exactly one VM, **pod rescheduling requires
detach→attach**, which is slow and produces `Multi-Attach error` when the old node
is unreachable (it cannot confirm detach). Azure File needs no attach — it mounts
over the network, which means **File mounts ride the same NIC** and will hang when
the node's network path is broken.

---

## 7. Investigation cheat-sheet

| Observation | Most likely reading |
|---|---|
| IMDS (`169.254.169.254`) times out | **node/host-local** — link-local, excludes UDR/NVA/firewall/customer config |
| Wireserver `168.63.129.16` unreachable | host agent path degraded (weaker signal than IMDS) |
| Bimodal 0%/100% failure, uncorrelated with load | per-queue / per-flow hashing — look for a stalled NIC queue |
| `p50` exactly equals a configured timeout | callee never answered — look at the **path**, not the callee |
| Webhook slow but its pods idle at 0 restarts | requests are not arriving; suspect the tunnel or the NIC |
| New connections fail, established ones fine | flow-table / SNAT-port pressure at VFP |
| One destination unreachable, others fine | SNAT port exhaustion (allocated per destination) |
| `NodeNotReady` + healthy sibling in the same pool at zero | **node-local**; a same-pool sibling at zero is the strongest such signal |
| Cluster deletion stuck on a Swift cluster | DNC partition cleanup / subnet undelegation ordering |
| `Multi-Attach error` on a StatefulSet | old node unreachable so Disk detach cannot be confirmed |

**Useful Kusto** (`akshuba.centralus` / `AKSccplogs`):

```kql
// Which resources dominate a cluster's admission-webhook load
KubeAudit
| where PreciseTimeStamp > ago(3h) and cluster_id == "<id>"
| where stage == "ResponseComplete"
| where tostring(annotations) has "gatekeeper-mutating-webhook"
| summarize calls=count() by resource=tostring(objectRef.resource),
                             ns=tostring(objectRef.namespace)
| order by calls desc

// Natural control group: same object, admission-gated verb vs not
KubeAudit
| where cluster_id == "<id>" and tostring(objectRef.resource) == "leases"
| where stage == "ResponseComplete"
| extend dur_ms = datetime_diff("millisecond", todatetime(stageTimestamp),
                                              todatetime(requestReceivedTimestamp))
| summarize p50=percentile(dur_ms,50), p99=percentile(dur_ms,99),
            c504=countif(toint(responseStatus.code)==504) by verb   // get vs update
```

The per-request `annotations` field carries the full server-side latency breakdown
(`apiserver.latency.k8s.io/total`, `/mutating-webhook`, `/validating-webhook`,
`/apf-queue-wait`, plus `failed-open.*` markers) — it is usually the fastest way to
attribute latency without touching the cluster.
