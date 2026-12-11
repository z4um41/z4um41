Approved: Owner, 2026-12-02, chat

# Start each child as its own inside

When Prime births a child, the API records its origin and a host provisioner registers
its ordinary Matrix account and starts its own Compose process.
The installation invokes the provisioner automatically for the recorded birth: it registers the ordinary inside account, stores its token for that being only and starts its process.
The provisioner has root filesystem/Docker privileges and the root-only homeserver
registration token, never shared with the API.

## Birth order

The API records `@zaum-child-<being>:<server>` before dispatching registration.
The provisioner uses ordinary registration, stores the returned access token for
that child only, discards the password and reports the account ID, not credentials.
Then the API registers only the outside virtual user and creates the pair room
as that outside, inviting child/indexer. It creates the parent room as its AS
sender, inviting child/parent/indexer; it never acts as an inside.

Birth records optional `run_mode`, default `always`; other values are refused in
this slice. On-demand execution follows on the same provisioner. Each child gets
notebook configuration and an inside-only memory grant; its own process creates
the notebook room. The birth tool definition changes, so release includes
Prime/e2e re-grants.

After registry/config preparation, the API gives child/parent control of the
parent room and its AS sender leaves. The provisioner starts the child’s process;
child startup joins both invites with its own token, and parent/indexer join
with theirs. The outside stays in exactly its pair room. Failures remain visible;
retries reuse confirmed accounts/tokens/rooms, never silently reissue credentials.

Remove `@zaum-inside-*` from the AS registration **in this slice**, coordinated
with the new birth flow, not later. Preserve existing `e2e_birth` records/rooms
as unstarted history; acceptance births `e2e_child` with a new operation and
conversation provenance. Do not rewrite the old receipt or reuse its account.

## Deployment

Owner approved the provisioner "as long as its well documented for being cloud deployed, and relatively easy to set up the provisioner." For run modes he chose "Param now, always first".

Locally, follow the [setup guide](../../../deploy/child-process/README.md) to install the root provisioner, its registration credential and its Compose template. The API has only the fixed birth interface, never a Docker socket or shell. In a cloud, the provisioner performs the same three jobs under its cloud identity: register the account, create that being’s Secret Manager entry, and create its platform workload. Only that workload identity can read the entry; the API receives no token. Platform-specific deployment follows the same interface.

## Disposable evidence

Tested on 2026-11-30 with the pinned Tuwunel 1.9.4 image in
`deploy/matrix-pair/integration.py`, outside-only AS namespace:

```text
POST /register (username=zaum-child-e2e_child, password, registration-token UIA)
=> 200, user_id=@zaum-child-e2e_child:pair.test, access_token present
POST /createRoom (AS outside: pair; AS sender: parent) => 200 each
GET /sync (child token) => two invites
POST /join/{room} (child/parent/indexer own tokens) => 200
PUT /rooms/{parent}/state/m.room.power_levels; POST /rooms/{parent}/leave (AS)
=> pair members: child,outside,indexer; parent members: child,parent,indexer
Child sends and repeated joins with saved token => 200
AS whoami/login as new child or legacy @zaum-inside-e2e_birth => 400 M_EXCLUSIVE
```

This follows Prime's ordinary-registration birth ([#160](https://github.com/z4um41/zaum/pull/160)).
Other candidate: console-reset/password-login worked, but is not selected.
Carry-over: [#247 assessment](https://github.com/z4um41/zaum/pull/247#issuecomment-7290496565),
with this ordinary-registration flow replacing its issuance assumption.
The experiment changed no live homeserver; disposable resources were removed.

Current implementation check: `deploy/child-process/integration.py` uses a disposable
Tuwunel 1.9.4 and the actual provisioner registration function. Registration/reuse,
handoff before joins, explicit child send and denied AS impersonation pass.
It preserves the room’s power state (room version 12 omits the creator from
`users`). No production host was contacted.


## Caller authority boundary

Birth remains a Zaum API operation. Authentication supplies a verified principal;
`authorize` checks current authority before the common birth/provisioning path.
The grant lookup reads that being's grant store without loading an inside config
or receiving its Matrix token. The current approved caller policy still admits
only the owner or a granted parent inside. #257's proposed internal outside is
not authorized by this PR: a later approved identity-grant policy can admit it
at this boundary without changing birth execution or the provisioner. Parent
links and the recorded run mode remain intact; no retire, delete or freeze path
is added here.
