- [ ] 1 `/v1/beings` routes with actor records
- [ ] 2 Birth: Matrix identity, pair room, room with Prime, outside registration
- [ ] 3 Retire: revoke grants, stop turns, keep history
- [ ] 4 Prime's tool for being management
- [ ] 5 Tests: settings change, retirement, grant ceiling

First slice: `api.beings` records the installed inside identities and pair rooms
with their registration actor and UTC time. Authentication and dialogue read
these records per request; `/v1/beings` lets the owner list registrations and
an inside read its own. The deploy acceptance checks that the test inside's
registration and live pair agree. Import and release steps are in
`deploy/being-management/README.md`. This prepares conversational birth;
it does not complete tasks 1–2 or expose unfinished write operations.

Conversation birth registration slice: `POST /v1/beings` verifies a source event
in the parent's pair room, records its provenance and authenticated actor, and
resumably creates Matrix identities/rooms and the outside registration. The
receipt says `registered`, not `running`. Parent/indexer invitations, the child's
runner/settings and Prime's callable tool remain follow-on work. The deploy test
uses one persistent test child and replays its original birth on later runs.
Release steps: `deploy/being-management/conversation-birth.md`.

Callable birth slice: Prime and the e2e inside expose `birth_being` only with
its exact current grant. The tool calls the same `/v1/beings` route and preserves
its receipt in saved work. Deploy acceptance calls birth from the inside turn;
its observer only reads the resulting record. Release and the no-expiry Prime
grant: `deploy/being-management/prime-birth-tool.md`. Activation, other settings,
retirement and child permission grants remain separate slices.
