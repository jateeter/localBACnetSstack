# V0.0.4 BACnet synthetic source provisioning roadmap

Tracking: [V0.0.4 milestone](https://github.com/jateeter/localBACnetSstack/milestone/1).
Issues are disabled in this fork; the versioned backlog and milestone-associated
roadmap PR provide tracking without changing repository settings.

Status: initial components implemented; full simulation and integrations in progress. Target: this fork's RealityEngine integration capability V0.0.4,
using a separately pinned upstream BACnet library version. Analysis is in
[the inspection record](realityengine_integration_analysis.md); the machine-readable
backlog is [roadmap.json](../integration/realityengine/roadmap.json).

V0.0.4 will provision isolated BACnet/SC hub/device/client topologies from versioned
manifests, publish deterministic synthetic points and faults, and deliver measured,
identity-bound observations to RealityEngine's native perception pipeline. Every
source and evidence record must remain explicitly SYNTHETIC. No production-device
control, physical certification or Energy V0.0.3 admission is included or implied.
All existing Energy acceptance obligations remain unchanged.

## Required contracts

**Provisioning manifest:** schema/integration/library versions; run identity;
synthetic-only flag; topology and scenario hashes; bounded device/object counts;
unique Device instances and VMAC bindings; selected object/property IDs; units,
scale/sign, accounting boundaries and precision policy; logical sample clock and
host receipt clock; fault schedule; trust/credential references; owner resource
paths; ports, quotas and shutdown deadlines. Reject unknown fields, duplicates,
reserved identities and conflicting reconfiguration. A seed alone is insufficient
for deterministic behavior when wall timers or unrecorded randomness remain.

**Provisioning receipt:** exact input/source/build/dependency hashes, allocated
identities, endpoints, certificate fingerprints and roles, resource ownership,
actual negotiated transport and per-resource readiness/error. Start is transactional
at the orchestration level: a partial failure cleans only task-owned resources and
never reports the topology ready. Do not embed private keys in receipts or images.

**Observation envelope:** synthetic run/source/device/object/property identity,
actual peer/route binding, value or explicit null, engineering unit and precision,
BACnet status/reliability/out-of-service/override state, sample/receipt time and
uncertainty, sequence/epoch, profile/scenario revision and original wire-response
provenance. Bind replies to the requested device/property/transaction. Authorization
precedes retrieval/ingestion. Preserve source identity across reconnect; a clock
or source reset starts a reviewed new epoch, never a silent healthy history.

**Administrative boundary:** local authenticated run owner provisions objects,
advances scenarios and owns secrets. BACnet clients are read-only. Receiver-side
WriteProperty/WritePropertyMultiple/WriteGroup/CreateObject/DeleteObject and other
state-changing services must be denied unless a later explicit profile qualifies
them. Discovery is scoped to owned synthetic peers; it confers no trust. AI/model
output cannot enroll devices, change trust, publish healthy quality or re-enable
execution. Simulated actuator status is telemetry, not remote actuation permission.

## Initial synthetic asset profile

Start with a facility meter, PV inverter, battery/BMS, load and PCC/interlock role.
Provision only the object/property subset required by the reviewed profile:
Device and SC Network Port identity, selected Analog Input/Value measurements,
Accumulator import/export counters, and Binary/Multi-state indications. Confirm
actual support and numeric representation per selected type. REAL quantization,
32-bit counter bounds/rollover and unavailable properties need explicit oracles;
never convert them silently to exact arbitrary-precision energy or healthy zero.

Map voltage, frequency, active power, stored energy/SOC, separate import/export
energy and breaker/protection state to the existing FSGIM/DI/BEDES contracts.
A signed generic fixture is not calibrated hardware. Bounded read polling is the
first profile; COV/ReadPropertyMultiple is added only with declared subscription,
segmentation, payload and freshness behavior. No all-standard class-coverage claim
is made from this initial profile.

## Workstreams and dependency order

| ID | Deliverable and owner boundary | Exit evidence |
| --- | --- | --- |
| BNS01 | Fork baseline, source/dependency pins, license/advisory review and separate integration version | Reproducible source/SBOM receipt; applicable upstream fixes identified; upstream version files unchanged by integration planning. |
| BNS02 | Isolated macOS build and headless Linux test lane | Actual SC hub/node/datalink tests terminate within declared bounds; libwebsockets/OpenSSL flags and measured TLS profile retained. Preserve failures; no new global installs without approval. |
| BNS03 | Versioned provisioning/schema and identity allocator | Invalid manifests fail before startup; duplicate Device/VMAC/object identities and foreign resource paths rejected; two devices can be provisioned without collision. |
| BNS04 | Run-owned PKI, SC topology and lifecycle | Hub plus two synthetic devices and client authenticate; unapproved/missing/expired/revoked peers, rogue hubs and spoofed identity claims fail; partial startup cleans only owned resources. |
| BNS05 | Deterministic synthetic objects and fault scheduler | Versioned logical-clock traces reproduce values and quality; selected units/counters/status encode correctly; dropout, drift, bad units, out-of-service and source reset are explicit. |
| BNS06 | Read-only acquisition and normalized source envelope | Actual BACnet reads match independent oracles; stale/unknown/mismatched replies cannot become healthy; server denies state-changing services with zero effects. |
| BNS07 | RealityEngine source bridge and orchestration contracts | CI starts/stops owned topology and exports readiness/endpoints through its instance registry; actual PE/native Source ingest is checked on the required engines and applicable followers under CI policy. No direct actuator or domain-admission authority. |
| BNS08 | Adversarial, crash/restart and provenance qualification | Partition, replay, duplicate identity, malformed packet, queue flood, certificate lifecycle and restart matrices produce retained outcomes; no silent replay, identity reuse or healthy fallback. |
| BNS09 | Installable isolated runtime packaging and operations | Native/headless run commands and container packaging reproduce tested dependencies, keep secrets outside images, enforce synthetic-only mode and preserve foreign services/state on teardown. Image publication is a separate owner-authorized release step. |
| BNS10 | Tested-head review and V0.0.4 release evidence | All fork acceptance cases pass or receive an explicit scope decision; independent review, SBOM/rights, measured transport, native regression and recovery receipts identify exact sources. No release tag/image push is performed by this roadmap. |

Order: BNS01 → BNS02/BNS03 → BNS04/BNS05 → BNS06 → BNS07 → BNS08 → BNS09 →
BNS10. Schemas and fixture preparation can advance while the build dependency gate
is pending. Packaging preparation can run in parallel; final packaging acceptance
uses tested BNS08 outputs. All workstreams are currently PLANNED.

## Fork acceptance matrix

| Case | Required result |
| --- | --- |
| BSAC01 | Exact pinned SC build/dependency/provenance reproduced and bounded test processes complete. |
| BSAC02 | Manifest validation, unique identities, two-device provisioning and partial-failure cleanup verified. |
| BSAC03 | Actual approved TLS profile and bilateral peer/device bindings measured; unsafe conduit/identity variants refused. |
| BSAC04 | Selected wire reads, units, counter precision and property/status semantics match independent expectations. |
| BSAC05 | Same manifest/seed/logical-clock schedule produces the same semantic synthetic trace; run identities remain distinct. |
| BSAC06 | Stale, unknown, faulty, overridden and out-of-service points are excluded or explicitly degraded without zero substitution. |
| BSAC07 | Duplicate/spoofed identity, wrong transaction/property, replay and clock/source reset cannot forge a healthy observation. |
| BSAC08 | Disconnect, hub loss, crash and restart preserve declared bounds and produce explicit recovery/new-epoch evidence. |
| BSAC09 | Remote state-changing services are denied with unchanged object/device state; local fixture admin remains separate. |
| BSAC10 | Actual normalized source delivery reaches required PE/native implementations; engine/follower agreement follows CI policy. |
| BSAC11 | Teardown/restart acts only on owned resources, protects keys and never promotes a synthetic source to live status. |
| BSAC12 | Exact tested-head review, SBOM/rights, evidence authenticity and reproducible package/recovery instructions accepted. |

All BSAC cases are NOT_RUN. They are separate from Energy AC01–AC43; passing a
fork case cannot automatically pass an Energy case. Any supported physical-device
or writable deployment needs a separate profile, receiver fencing/deduplication,
independent readback, safety review and owner authorization.

## Immediate first implementation step

Implement BNS01/BNS02's read-only dependency/build plan: discover existing approved
tooling, pin a compatible SC dependency set and define an out-of-tree build. If
a missing tool requires changing the host installation, obtain that approval
before installation. Then run a bounded isolated hub/device read with exact
transport evidence. Do not begin with generic demo startup on a shared network.

## Owner architecture refinement — 6 December 2026

[The provider contract](../integration/realityengine/README.md) governs current implementation. BACnet is the behind-the-meter simulated plant and Source provider; governed agentic dispatch supplies operational actuation, followed by BACnet readback. This is not merely an MCP endpoint or a read-only data simulator. BNS11 adds the actual native Source/agentic actuation loop; BNS12 requires every applicable FSGIM behind-meter asset and operation, and BNS10 now depends on both. Component results do not close BSAC or Energy cases. The isolated SC toolchain was explicitly approved; no global installation/trust changes were made.

BSAC13 requires actual native Source ingestion and governed agentic operational actuation with BACnet readback. BSAC14 requires complete applicable behind-meter asset/function/operation simulation coverage. Both are NOT_RUN; initial eight-case SC component evidence does not close them.

### Native Source / scripted MCP readback component, 6 December 2026

BNS07 and BNS11 are IN_PROGRESS. Fourteen integrated cases now pass for actual
SC ReadPropertyMultiple → explicitly normalized native C++ PE Sources → signed
scripted MCP dispatch → independent simulator actuator → fresh BACnet readback
→ existing domain durable intent acknowledgement. The eight initial SC cases
also pass in the same isolated run; provider unit tests pass 28/28. The retained
`integration/realityengine/source-readback-evidence.json` records source digests
and explicit limitations. The full required-engine/follower lane, real LLM/A2A
agent, durable plant recovery, accepted allocation and existing operating-service
integration remain unqualified. BSAC13/14 and Energy cases remain unchanged.
