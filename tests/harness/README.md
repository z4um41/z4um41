# Offline harness (#94)

Deterministic runs of the reference pair's real `Inside` and `Outside` code with scripted model decisions.
No provider credentials, no network, no live judge, no phone. A scripted decision is a fixture: it shows the
machinery handles that decision, not that a live model would make it.

Run the current offline conversation acceptance group from the repository root:

```sh
python -m pytest -q tests/harness tests/test_reference_pair.py tests/test_skywatch_scenarios.py tests/test_skywatch_reference_config.py tests/test_reference_funding_stop.py
```

## Pieces

- `inference.py`: `ScriptedModel`, a `ModelClient`-shaped stand-in passed through the existing constructor seam
  (`Inside(cfg, matrix, being, model, state)`, `Outside(cfg, being, model, spool)`). Each `Step` lists predicates
  the request must satisfy (`text_contains`, `offers_tool`, `withholds_tool`, `kind_is`, `last_message`) and the
  decision (`answer(...)` or `calls(...)`) or an error. A mismatch, an unexpected request, an exhausted script or
  an unscripted model API call, a predicate that raises, or a malformed step is recorded as a sticky failure,
  because production loops catch model exceptions. An intentional `Step(error=...)` is a scripted outcome, not a
  harness failure. Tool-call IDs are qualified by model request (`r<n>-...`), so repeated calls never alias.
  Every scenario ends with `assert_complete()`.
- `network.py`: `no_network()` refuses socket connections, every send (`send`, `sendall`, `sendto`, `sendmsg`,
  `sendfile`) on plain and TLS sockets, including connections opened before the guard, and DNS lookups
  (`getaddrinfo` and the `gethostby*`/`getnameinfo` helpers). It fails the run if any were attempted, even if
  production code caught the error. Unix-domain IPC still works. It patches Python's `socket` and `ssl` modules
  in this process only: subprocesses and C-level sockets are outside it, so scenarios don't start subprocesses
  that reach the network. Methods a platform lacks (Windows: `sendmsg`, `AF_UNIX`) are skipped, not assumed.

## Scenario evidence

The command runs the existing tests directly; there is no separate harness runner.
Pytest reports the scenario name, failing assertion and scripted step on failure.
Use `-v` to list every case instead of the compact progress output.

| Test file | What it checks |
|---|---|
| `tests/harness/test_inference.py` | Script exhaustion, unexpected requests, malformed scripts and sticky failures; network guard behavior; production loop injection. |
| `tests/test_reference_pair.py` | Both real runtime loops exchange a question, tool observation and reply through the fake Matrix bus, preserving request identity and checking the four context fields. |
| `tests/test_skywatch_scenarios.py` | Fresh, stale and unavailable receiver data; source times; silence; outside-initiated reports with owner history; traffic and ownership follow-ups with separate tool results; saved findings and refusal delivered through the pair after allowance exhaustion, without outside resynthesis or duplicate replay. Receiver files and SQL data are local fixtures. |
| `tests/test_skywatch_reference_config.py` | The checked-in inside example handles owner and outside messages, edits its own self description, and excludes legacy unscoped store tools at offer and dispatch. |
| `tests/test_reference_funding_stop.py` | Explicit funding refusal, retained findings, delivery retry without more inference, missing request authority and minimal owner notices. These cases use direct model mocks rather than the sticky scripted harness. |

The pair and Skywatch scenario/configuration runs use `no_network()` and finish
with `assert_complete()`. Funding-stop tests inject local fake clients; they do
not themselves install the socket guard. No test in this group calls a live
provider, Matrix server, phone or deployment service. The fake bus retains
sender, room, event identity, reply links and deterministic event timestamps;
it is not a Matrix server or evidence of production authentication.

## Remaining acceptance

This command is a conversation regression group, not the complete #94–#98
release gate. It does not provision Prime, create real identities or prove
owner authorization from fixture grants. Prime-first lifecycle, final configured
pair admission, aggregate resource bounds and the complete owner-control matrix
remain separate requirements. Real PostgreSQL admission/recovery tests are also
outside this lightweight group; see `docs/archive/REFERENCE_READINESS.md` for their
specific evidence and remaining gates.

Scripted prose demonstrates routing and context association, not model judgment,
summary quality or the desired live conversational experience. Those remain
questions for the owner-approved bounded trial.
