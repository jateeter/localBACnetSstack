# RealityEngine synthetic BACnet integration analysis

Inspection date: 2026-12-02. Fork: jateeter/localBACnetSstack, local directory
`/Users/johnt/workspace/GitHub/localBACnetSstack`. The supplied shorthand
localBACnetStack refers to this existing fork; no directory or remote was renamed.
Inspected HEAD: `23d0fbf9756932569c8ac9611d36101642f31c1a` (upstream source).

The fork is a useful implementation base for BACnet synthetic sources, but it is
not yet a provisioned RealityEngine integration service. The target **V0.0.4**
below versions this fork's integration capability. Upstream BACnet Stack reports
**1.8.0** in CMakeLists.txt; those are separate version identities.

## Existing implementation and gaps

| Area | Source inspected | Finding and integration gap |
| --- | --- | --- |
| Build/profile | CMakeLists.txt, src/bacnet/datalink/bsc/README.md | BACnet/SC is optional and off by default. Build uses libwebsockets, pkg-config and OpenSSL. Pin dependencies, confirm LWS_MAX_SMP requirements, disable unintended links and measure the selected TLS profile. |
| Synthetic objects | apps/server-basic/main.c | Creates analog objects and updates a temperature using a seeded RNG and wall timer. This is a demonstration, not a versioned multi-device scenario manifest or deterministic logical-clock scheduler. |
| Provisioning hooks | apps/server/main.c, src/bacnet/basic/object/device.c | Object creation and property handlers exist. The generic demo creates broad object types and registers write/create/delete handlers. A read-only client alone is insufficient: the synthetic receiver needs an allowlisted object set and server-side service denial. |
| Asset points | src/bacnet/basic/object/ai.c, av.c, acc.c, bi.c, bv.c, msv.c, sc_netport.c | Concrete building blocks for selected values, counters, states and identity exist. Their presence does not establish complete class/property coverage, usable numeric precision or energy boundary mappings. |
| Secure peers | ports/bsd/websocket-cli.c, websocket-srv.c | Client hostname/self-signed bypass defaults off; server requires client certificates. Enforce these paths and test hub/node/device identity binding. Do not infer TLS 1.3 suite/group policy or certificate lifecycle from these settings. |
| Lifecycle | BACnet/SC README, apps/sc-hub/README.md | Hub/client examples exist. Certificate-management properties are unsupported/read-only in the documented implementation. Add explicit local provisioning, rotation/restart and revocation procedures with measured behavior. |
| macOS tests | .github/workflows/bsc-tests-macos.yml | Workflow leaves node and datalink test execution disabled with comments about noncompletion. Require bounded local/CI runs and preserve timeout logs before claiming readiness. |
| Security/rights | SECURITY.md, license/readme.txt, source SPDX headers | Upstream documents security fixes and mixed per-file licensing. Review applicable advisories, exact files and transitive dependencies; upstream badges or a repository label do not certify our binary. |

## Local environment observation

The current Bash PATH resolves `/opt/homebrew/bin/openssl` and `/usr/bin/cc`.
CMake and pkg-config did not resolve; libwebsockets was not discoverable through
pkg-config. This is a bounded PATH observation, not proof that no copy exists
elsewhere. No build, package installation, hook installation, device discovery,
service startup or network operation was performed for this analysis. Resolve the
toolchain gate before execution; global installation changes require owner approval.

## Integration boundary

Use this fork for BACnet object hosting, scoped SC topology and synthetic device
lifecycle. Proposed owned extensions belong under `integration/realityengine/`
and a focused `apps/synthetic_source/` application; retain upstream core portability
and per-file licenses. Neither extension exists yet.

RealityEngine_Machines owns asset/domain contracts and admission; RealityEngine_CI
owns orchestration, instance registry integration, transport evidence and native
regression. Energy remains a consumer of this service, with FSGIM as the energy
asset/function umbrella, OPC UA DI identity facets and BEDES/BuildingSync point
mappings. Cross-repo interfaces must be reviewed in every affected implementation
before implementation. The fork supplies synthetic sources, not an operating
microgrid controller, independent physical truth or Energy domain acceptance.

The selected security path is BACnet/SC with actual measured peer behavior.
Plain BACnet/IP must not silently replace it. Do not repackage the custom Energy
JSON protection peer as BACnet/SC. Gateway-signed observation receipts attest what
the gateway received; they must not be described as signatures made by a BACnet
device unless that device actually implements the signing contract.

The [V0.0.4 roadmap](realityengine_v0_0_4_roadmap.md) defines implementation order,
contracts, provisioning and release acceptance separately from Energy V0.0.3.
