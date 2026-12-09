# RealityEngine BACnet behind-the-meter provider

Owner direction, 6 December 2026: this stack provides the **full simulated behind-the-meter plant and its operations**. BACnet supplies the observable Sources to RealityEngine. Agentic dispatches provide operational actuation through the independent native authorization/safety boundary. The loop is:

`simulated assets → BACnet/SC values/quality → normalized PE Sources → governed agentic dispatch → authorized simulator actuation → BACnet/SC readback`

MCP/A2A are agent integration interfaces; MCP discovery does not replace BACnet observations, and a tool response does not prove actuation. ASHRAE Standard 201 FSGIM remains the umbrella for every applicable asset/function; existing OPC UA DI and BEDES/BuildingSync identity/attribute/metric mappings remain required. Full coverage is the target, not a claim that the upstream stack alone or this first component implements every class.

## Implemented first vertical slice

- `provider.json`: universe identity, ownership, complete behind-meter target and separate observation/actuation paths. Recognizes the owner shorthand `localBACnetStack` and actual fork/directory `localBACnetSstack`.
- `btm_simulator.py`: deterministic, explicitly stepped reduced-order electrical component. PV/load/storage balance, storage energy limits, signed run/asset/operation/deadline-bound dispatch, replay conflict rejection, protection hold and explicit unqualified island balance. It is neither a complete electrical/thermal plant nor a production authority service.
- `apps/realityengine-btm/main.c`: SC-only, TLS1.3-only build, read-only Analog Input observation publisher. Receives bounded atomic local snapshots; exposes values, units and unreliable/out-of-service status on stale or malformed input. All confirmed remote services except ReadProperty/ReadPropertyMultiple are rejected; agent actuation changes the simulator through its separate governed boundary. No unsafe sample-script certificate bypass or silent BACnet/IP fallback.
- `universe.py`: read-only provider description and optional bounded MCP capability probe with TLS1.3/mTLS, correlated JSON/SSE responses and no tool calls. This is discovery evidence, not native Source delivery or operational actuation.

RealityEngine_CI owns `scripts/build-bacnet-stack.py`, the isolated toolchain/build and `scripts/test-bacnet-btm.py`. Build controls require libwebsockets `LWS_MAX_SMP=32`. User-approved tool installation is isolated under `.ei-task-runs/`; secrets/trust never enter source or global trust stores. Existing upstream defaults stay unchanged outside the explicit RealityEngine TLS1.3 build.

## Source and control contracts to complete

For every declared asset, bind BACnet device/object/property to a stable Source identity, standard asset/function class, unit, sign/scale, precision, quality/reliability, observation and receipt clocks, epoch/sequence and freshness. Allocate Source/vector regions through existing domain/native contracts, as MQTT does; never invent allocation from an object number. Wrong/stale/unknown/overridden observations cannot silently become healthy zeroes.

Agent tasks propose operations. The native gate independently checks identity, resource/party scope, revision, deadline, freshness, protection, feasibility and idempotency. Only a scoped actuator may change simulator state. Its receipt remains pending until correlated BACnet readback independently proves the expected result. Timeout or uncertain completion requires reconciliation, not blind retries. No agent can sign its own operating authority or waive acceptance.

The initial signed-harness test does **not** exercise real MCP/A2A dispatch or PE Source ingestion. Those remain explicit BNS07/BNS11 work. The first plant model does not implement complete EV/EVSE, HVAC/thermal, inverter/transformer, island/black-start, scheduling or protection dynamics. Complete these per-asset models, applicable class/property mappings, independent numerical oracles and operations before claiming full behind-meter simulation. A generic Analog Input is only a point representation, not a standards-class implementation.

## Universe usage

From RealityEngine_CI:

```bash
RE_FREE_PORTS=true ./startUniverse.sh --engines=cpp:1,lsp:1,scala:1 --bacnet --dry-run
# Optional configured specialist control endpoint, with explicit CA/client identities:
RE_FREE_PORTS=true ./startUniverse.sh --engines=cpp:1,lsp:1,scala:1 --bacnet --bacnet-url=https://HOST:PORT/mcp
```

`--bacnet` without a running endpoint registers the provider's selection and reports REGISTERED_NOT_RUNNING; it does not advertise false readiness or allocate Sources. `--bacnet-repo=PATH` overrides either checkout spelling. `--no-bacnet` opts out. The optional control endpoint is capability-probed before attachment and published in the instance registry only after that probe. The provider is externally owned, like the MQTT broker: universe teardown does not kill it or delete its data. Full provider lifecycle, source collection, native delivery and governed actuation remain workplan requirements.

See [the V0.0.4 roadmap](../../doc/realityengine_v0_0_4_roadmap.md) and [machine-readable backlog](roadmap.json). Component execution is separate from BSAC fork qualification and Energy AC01–AC43 admission. All hardware remains simulated.

## Native Source and MCP readback extension

`source_control.py` now supplies the explicitly allocated Source adapter and the
single-intent readback boundary. `mcp_control.py` exposes `bacnet.observe`,
`bacnet.dispatch` and `bacnet.readback` over stateless MCP 2025-11-25 Streamable
HTTP, with a pinned mTLS peer and validated Origin. CI injects the canonical
transport-profile TLS context; the fork does not define a competing profile.
See the [MCP transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
and [tool](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)
contracts. These are bounded integration tools, not a complete MCP conformance claim.

The CI RPM reader obtains actual values, units, reliability and out-of-service
flags in one native BACnet/SC ReadPropertyMultiple response. The Source adapter
requires explicit identity/cell mappings and positive scale/bias normalization;
it refuses nonfinite, unhealthy, missing, out-of-service or out-of-envelope data.
Raw engineering values remain in observation receipts. PE vectors are in [0,1]:
the isolated fixture maps -10..10 kW to 0..1; this is not an activated domain
allocation. Collector epochs, collection sequences, receipt clocks and bounded
read duration are explicit. These are **not device event timestamps or native
BACnet event sequence numbers**. A partial delivery failure invalidates the
owned Source set; this is not a cross-service atomic transaction. Native Source
TTL bounds the effect of a crashed adapter. Retirement touches only owned IDs.

The agent has no authority or actuator key. A separate owner grant binds the
exact command, pinned agent certificate, collector epoch and observation
revision. The control boundary independently checks fresh native Source state,
then reserves the existing energy domain's `CommandIntentStore` before asking
the simulator's separately signed actuator to apply. The simulator checks its
own asset, deadline, envelope and protection constraints. The MCP dispatch
result is PENDING. Only a subsequent qualified BACnet read whose collection
started after actuation, with matching battery and PCC values, can durably
acknowledge the exact intent. Expected values come from trusted dispatch state,
never from the agent. A mismatch, crash or lost reply leaves the intent consumed
and requires reconciliation; neither reconnect nor replay re-applies it.

The verified first loop uses the actual existing local C++ PE binary, explicit
TEST_ONLY allocation, private CA, scripted MCP agent client, signed synthetic
storage dispatch and BACnet readback. It does not exercise an LLM/A2A runtime,
three-engine parity, accepted-domain activation, the existing operating-service
candidate, every FSGIM asset or full plant dynamics. The optional `durable_plant.py` and `readback_recovery.py` components now
persist committed simulated effects and trusted readback context. They reuse the
actual energy-domain intent store. Reopening never dispatches: a matching
committed receipt and exact original pending grant permit only a new observation
and acknowledgement. Missing or changed state fails closed; unapplied reservations
still require explicit owner reconciliation. This is software simulation recovery,
not a distributed transaction over physical equipment.

`provisioning.py` validates an explicit two-device/five-point manifest. Source
ownership recovery requires the persisted creation configuration and pinned PE
identity in `source_enrollment.py`; names alone confer no ownership. Fleet
qualification and retirement preserve foreign Sources. The current scope remains
reduced-order load/PV/storage, not every declared asset class or operating mode.

The CI managed-service fixture verifies process SIGKILL after committed storage
actuation, Source enrollment recovery, fresh native readback, unchanged applied
receipt and owned retirement. Its separate topology fixture covers owned native
child cleanup, including supervisor death during initialization. Canonical TLS
profile and CRL enforcement apply to the explicit RealityEngine build on both
BSD and Linux source paths; Linux execution remains to be qualified.

Full crash-boundary coverage, native universe lifecycle wiring, broader asset
models, fresh-source all-engine proof, and real specialist integration remain
BNS07/BNS11 follow-up work. Formal BSAC cases and admission remain unchanged.

## Owner-selected BACnet surrogate coverage

BACnet is the working surrogate for FSGIM asset/attribute coverage under the 8 December 2026 owner instruction. `fsgim-surrogate-policy.json` records the exact directive, source-pinned BACnet object/property identifiers and ten explicit coverage families. Missing formal FSGIM text does not block implementation, simulation, provisioning or qualification of this surrogate. Actual per-family models, semantics and native Source/actuation/readback evidence are still required; neither the policy nor an Analog Input alone proves complete family coverage. Formal FSGIM equivalence and domain admission are not claimed.

Owner reconciliation of an unapplied reservation uses an exact independently signed `OWNER_ABANDON_UNAPPLIED` decision, bound to owner, manifest, intent/context, applied-set digest, peer and deadline. The original ledger remains consumed and unacknowledged. The model atomically fences the abandoned intent against late dispatch; only a separately authorized distinct intent may proceed. Applied effects require fresh readback recovery, not abandonment. No MCP tool grants itself this owner authority. Changed recovery source/schema refuses old private state; automatic migration/reseed is not performed.

## Complete nominal asset-model inventory

`all-assets-profile.json` supplies a generic, coupled template for each of the
sixteen simulator kinds. `asset-model-contract.json` records signed operations,
actual observations/units, relationships, equations, source digests and the
independent hand-derived oracle tests. `all-assets-manifest.json` explicitly maps
49 observations across three balanced native devices into 128 isolated PE cells.
Reproduce/check these tracked artifacts with `python3 build_asset_template.py
--write` / `python3 build_asset_template.py` from this directory.

Models cover PCC/directional meters, critical/flexible loads, curtailed PV,
inverter conversion/disable, storage efficiency/reserve/SOC, EV connection and
EVSE charging to target capacity, heating/cooling with lumped temperature,
thermal-store charge/discharge/standing loss, transformer losses in import and
export, contact isolation, latched kW protection, and profile-owned schedules
with exact boundary integration and logical clocks. Schedules only derate a
signed/default setpoint; they never create signing authority. Whole-step failure
leaves every model state, counter and logical clock unchanged.

Positive AC power consumes from the facility bus; positive storage dispatch
exports electrical/thermal energy. Heat-pump ambient exchange is disclosed
separately from electrical input, zone leakage and stored energy. A disconnected
bus supplies no electrical load and drains no battery; passive zone cooling and
thermal-store standing loss continue. Every disconnected observation is marked
unqualified; this model does not establish islanded supply or grid-forming.
Power observations describe the last integration subinterval and energy counters
integrate all subintervals. Decimal arithmetic uses a `1e-24` oracle tolerance;
BACnet REAL readback needs its separately stated floating-point tolerance.

Independent device collection uses at most sixteen workers, joins all workers
before any failed-fleet return, and retains every member's freshness/Source
checks. Within one durable store object, explicit local locking serializes SQLite
connections; it adds no command replay, busy retries or distributed transaction.
Journal mode is established on creation and required on reopen. New model/source
bindings intentionally refuse old private state; there is no automatic migration
or reset. Retain old state for owner-reviewed reconciliation.

`RealityEngine_CI/scripts/test-bacnet-asset-models.py` qualifies actual SC RPM and
native PE Sources plus signed scripted model effects. The current generic native
surface is read-only Analog Inputs with explicit semantics, including numeric
contact/schedule states; it does not claim native Binary Output, Schedule or
Calendar object/service qualification. The existing storage-only MCP control
capability is unchanged. Wider per-asset MCP/A2A capability adapters, full
operating modes, current-source all-engine proof, physical accuracy, standards
class qualification and domain admission remain separate work. Formal FSGIM text
is not a prerequisite for this nominal surrogate implementation.

For a battery linked to an inverter, battery `loss_kw` is the complete chemical-to-AC (or AC-to-chemical) path rollup; inverter `loss_kw` is only its converter detail. These overlapping scopes must not be added. A hand-derived linked-path test distinguishes both loss values in charge and discharge.

The source-pinned final model/native results and converter follow-up are published in `all-asset-model-evidence.json`; the original sixteen-kind qualification and retained freshness/concurrency failures live in CI `docs/handoffs/energy-infrastructure/bacnet-all-asset-model-evidence.json`.

## Opt-in per-asset governed control

Set private managed operator configuration `controlProfile` to
`PER_ASSET_NOMINAL_V1` to select manifest-scoped controls for storage, flexible
load, EVSE, HVAC, thermal storage, PV curtailment, EV connection and inverter
enablement. Omission retains storage-only control and its three legacy tools.
A different control profile cannot reopen existing owner state. Source/policy
changes refuse old journals; no automatic authority migration, reset or retry.

`bacnet.capabilities` describes only operations with every required explicit
readback mapping. It supplies the owner-selected native OWL-S 1.1 RDF/XML
Service/Profile/AtomicProcess/delegated-grounding representation and its digest.
This structurally checked representation is not a semantic-reasoner proof,
standard WSDL grounding for A2A, authenticated live binding or certificate.
Discovery grants no permission. Critical loads, meters, transformer, clock,
controller edits and protection reset have no remote operation in this profile.
Breaker switching remains denied pending separate contact/reclosure qualification.

The independently signed grant still binds the exact run, asset, operation,
decimal value, deadline, peer and fresh collector epoch/sequence. Native policy
checks power/thermal/capacity bounds using trusted profile and observations; the
simulator independently enforces its envelope and protection. A committed effect
stays pending until fresh BACnet observations confirm the exact per-asset
postcondition. Binary states compare exactly; numeric readback has the declared
BACnet REAL tolerance. This confirms the asset postcondition, not a new whole-
facility electrical or metering qualification. Changed/clipped effects do not
become false ACKs. Non-storage reopen uses the original committed receipt and
new readback, without redispatch.

`specialist_adapter.py` supplies a signature-preserving mapping at the existing
MCP/A2A gateway's **post-authorization** stage. It requires the existing Guardian
hook and a pinned authenticated MCP transport, consumes each task attempt once,
and maps dispatch to working, not completed. Completion requires the native
readback receipt joined to the original intent, command digest and capability.
The adapter has no signing key and implements no A2A wire server or external task
durability. Lost task context needs accountable native recovery. Existing domain
A2A/OpenClaw advisory adapters remain advisory-only with no tool access; their
model outputs must not be routed directly into this actuator stage. No live
specialist, authority-role reassignment or organizational certificate is created.

CI `scripts/test-bacnet-per-asset-control.py` tests actual pinned mTLS MCP, native
SC and PE Sources with a deterministic stepped plant and scripted gateway caller.
The managed-service suite separately checks explicit profile persistence and
downgrade refusal. Full continuously operating universe, A2A wire/live-specialist
bindings, wide operating modes, certification and admission remain separate.
