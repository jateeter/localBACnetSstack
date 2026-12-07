# localBACnetStack / localBACnetSstack

Independent BACnet implementation fork at `jateeter/localBACnetSstack`; the owner shorthand is `localBACnetStack`. Do not rename the checkout or remote implicitly. Read CONTRIBUTING.md and preserve upstream C89 portability and per-file licenses.

- `src/bacnet/`, `ports/`: upstream protocol implementation. `RE_BACNET_SC_TLS13_ONLY` changes the BSD SC TLS profile only in the explicit CI provider build.
- `apps/realityengine-btm/`: SC-only, read-only synthetic plant observation surface. Agent actuation belongs in the separately governed simulator path, not remote BACnet property writes.
- `integration/realityengine/`: owner-selected provider contract, reduced-order component simulator, read-only universe/MCP capability probe, tests, retained component evidence and BNS backlog. `source_control.py` / `mcp_control.py` add explicit TEST_ONLY native Source bindings and separately authorized single-intent MCP/BACnet readback; the canonical durable intent store is injected from Machines.
- `doc/realityengine_v0_0_4_roadmap.md`: full behind-the-meter simulation and actual native Sources/agentic actuation work. Initial component evidence is not full asset coverage or Energy admission.

CI owns builds and isolation through `RealityEngine_CI/scripts/build-bacnet-stack.py` and `scripts/test-bacnet-btm.py`. No global toolchain or trust changes. Use task-owned out-of-tree builds, fresh loopback-only topologies and CA-issued peer identities. Never use sample-script self-signed bypass, silent BACnet/IP fallback, unscoped actuation or false healthy-zero readback.
