## Investigation

- [x] 1.1 Test disposable Tuwunel 1.9.4: exclusive registration, admin create/reset
  plus password login, login-token/JWT candidates and ordinary registration.
  Ordinary registration and the room invite/join/handoff sequence pass, including
  denied AS impersonation after removing inside namespaces; evidence is in
  proposal.md. No live
  homeserver was touched.

## Implementation

- [x] 2.1 Carry over shared stores and the standard Inside without assignments;
  initialize settings, recorded run mode, notebook configuration/inside-only memory access and parent-bounded basic grants.
- [x] 2.2 Add automatic provisioner birth dispatch, ordinary registration/private secret handling and
  one Compose process per child; preserve confirmed tokens across retries. Remove
  inside AS namespaces with the new birth flow; preserve old e2e_birth history
  and use a new e2e_child birth/provenance.
- [x] 2.3 Test secret isolation, absence of credentials in logs/history, ambiguous
  issuance, restart reuse, failed starts and grant ceiling/expiry.
- [x] 2.4 Extend deploy e2e with conversational birth, an independent child turn,
  explicit send and silence; list backups and privileged release steps for review, including birth-tool re-grants and a short local/cloud setup guide.

Deployment execution remains pending review: no live migrations, grants, AS change
or provisioner installation has been performed by this PR.
