# Installation inside-turn acceptance

This implements the approved `e2e-inside-turn` change (#225, corrected by
#226). Run one real inside turn after each successful primary-host deployment.
The only substituted component is inference: both model pointers select the
existing `mock/openai/gpt-oss-120b` host through the live Zaum API.

## Host setup

Run `sudo /opt/zaum/zaum/venv/bin/python -m tools.e2e.setup` from the deployed
repository. Setup creates two Matrix accounts, an invite-only nonfederating
room, signing credentials, the dedicated `e2e_inside` database and its roles.
It applies the repository's Prime **schema migrations**, replacing the role
and database names; it never copies Prime data. The schema migration ledger
makes setup repeatable. A partial birth fails visibly and requires inspection.
The standing allowance has explicit owned-route limits of 100 calls and
36,000 seconds per hour. There is no test funding envelope. Each model attempt
uses the installation envelope, attributed to `e2e_inside`, at zero cost.

Credentials live under root-only `/etc/zaum/e2e-inside-turn`. Setup adds only
`@zaum-e2e-inside:zaum.ai` → `e2e_inside` to `/etc/zaum/api/config.json`, backing
up that file first. Recreate the existing Compose container using its current
image and its recorded environment file to load the mapping. On the verified
host the Compose environment file is `/etc/zaum/api/compose.env` (confirmed
from the container labels), not in the release directory. Do not rebuild or
change the API image for this configuration update.

Install `deploy/ci/zaum-e2e-inside-turn` root:root 0755 at
`/usr/local/sbin/zaum-e2e-inside-turn`. Validate `deploy/ci/zaum-e2e-sudoers`
with `visudo -cf`, then install it root:root 0440 in `/etc/sudoers.d/`.
The workflow calls only this fixed command, with no arguments, after Deploy.
A failed test fails the primary-host job and prevents the dependent workstation job.

## Run and inspect

Run `sudo /usr/local/sbin/zaum-e2e-inside-turn`. The wrapper runs the deployed
code with a four-minute deadline; the turn itself has a three-minute deadline.
Concurrent test runs are refused by a host lock. Step names identify where a
failure occurred. Missing/stopped/expired funding fails before the test sends
a message; other funding refusals remain real inside work outcomes.

The current inside still uses a per-being work store. The harness starts only
the production being API as a temporary loopback process for that store.
Context, history authorization and memory recall use the live Zaum API. Both
test users must belong to exactly the test room, whose only joined members must
be those two identities. The test starts the real `Inside`, queues the
homeserver's event, claims it from Postgres, executes `turn`, and records its
outcome through the signed being client. The API's reviewed fixture settings
and memory grant must name this same room; mismatches stop the test.

The test person must receive the exact recorded reply event in Matrix sync,
from the inside, related to this run's message. Ledger checks require a
successful zero-dollar mock call under the work reference and a finished
owned-call reservation against an installation envelope. The run also requires
`context-completed` and `memory-search-completed` records from the API container
for this inside and work reference. These logs contain identity and work IDs,
not message/query content. Passive recall performs one local embedding search;
its limits are 100 calls and 36,000 seconds per hour, under the same envelope. Records, failed work,
and per-run evidence remain under `/var/lib/zaum/e2e-inside-turn`; the database
and Matrix room are retained too. A failed pending work item is not silently
skipped or cleared: inspect it before rerunning. The temporary process stops
on success and failure. Prime's room, work and configuration are not accessed.

This proves the current deployed model-call path, not future architecture
migration, paid-provider behavior or arbitrary tool execution. The context path
and passive semantic search are exercised; a newly created test room may have
no indexed matches.
When the legacy work-store dependency retires, update this harness with the
inside instead of retaining legacy production routes for testing.


The task 2.3 acceptance turn uses `mock-tools/openai/gpt-oss-120b`, the separate
mock tool endpoint. Before release, apply API migration 003 and stage its host
and fit-profile configuration as documented in `api/README.md`. This issues only
the fixture's no-expiry `search_memory` grant. Each turn performs one brokered
search in addition to passive context searches. The saved result, embedding
operation, attributed finished admission and API completion log are all required
for PASS. Local embedding executions consume the installation envelope's tool
count without a USD reservation; model calls remain zero cost. Ordinary mock
rehearsals retain the original text-only endpoint.
