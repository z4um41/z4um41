## 1. Network

- [x] 1.1 Inventory each API's callers from keys.json, units and access logs; confirm primary-host and workstation-1 are the only nodes that need API ports.
- [x] 1.2 Write the tailnet policy (hosts by tailnet address; the API ports from primary-host and workstation-1 only; Owner's devices to primary-host's pages, Matrix and SSH, and to every other node as before) in this repository.
- [x] 1.3 Apply it with a Tailscale API key Owner creates, an OAuth client limited to policy write and read-only device, route, DNS, service, audit-log and networking scopes, held root-only on primary-host; add a check that compares the applied policy with the repository's.
- [x] 1.4 Add an exposure check: listening sockets and serve/funnel status on primary-host.

## 2. Refusals

- [x] 2.1 Count refusals by API and cause, with source address, in the being and model APIs.
- [x] 2.2 Export the counts to home-ops monitoring and alert Owner on any refusal. (`services/refusal_exporter`, `infrastructure/home-ops`; resources and unit require reviewed operator activation.)

## 3. Tests

- [x] 3.1 A node outside the policy cannot connect to an API port. (Policy tests cover all eight ports for IPv4/IPv6; `tests/test_tailnet_policy.py` checks the grant boundary offline. No new live connectivity check.)
- [x] 3.2 An unsigned, mis-signed, replayed and stale request are each refused, counted under their cause, and alerted. (Offline handler-to-export coverage in `tests/test_api_edge_pipeline.py`; live journal/cloud metric/email delivery remains untested by this check and requires Owner's OK.)
