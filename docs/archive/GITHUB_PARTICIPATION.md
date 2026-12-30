# Member GitHub participation

> **Historical.** This document records an earlier state of ZAUM. Where it disagrees with
> [`ARCHITECTURE.md`](../ARCHITECTURE.md), the architecture holds. See [`README.md`](../README.md) for what is current.

Every member can receive the same repository and issue tools through its inside.
This uses today's signed API, not the proposed MCP attachment service in #34.
An outside can request investigation through its existing internal dialogue.
No live member has been enabled by this work.

## Tools and authority

`github_capabilities` describes the authenticated member's repositories and limits.
`search_repo` searches GitHub's indexed default branch; `github_read_file` reads a
file or folder at an optional ref. `search_issues`, `github_read_issue`, and
`github_read_comments` inspect issues and PRs. Search results identify incomplete
results and pagination. The existing `read_repo` reads the deployed checkout.

`github_create_issue` and `github_comment` publish under the configured GitHub App,
with a server-derived member footer. Comments are discussion, not review verdicts.
No merge, review approval, close, edit, arbitrary endpoint, or Git push is exposed.
Identity comes from the verified inside signature; callers cannot choose an actor.
Installation tokens are narrowed to one repository. App keys remain in the broker.

Repository read access does not authorize disclosure. The broker accepts either
an explicit standing grant for a private repository, an exact-content grant, or
operator approval of stored pending content. These are trusted operator records;
agents cannot issue them to themselves. Public destinations have no standing-grant
path. Isolated publication contexts remain future work.

Owner has directed members to file and discuss issues in the private Zaum repository.
Configure that standing authority separately for each approved member, under
`standing_publication_grants["z4um41/zaum"]`: `repository_id` (actual numeric ID),
`approved_by` (verified principal/evidence), `audience`, `purpose`, and
`expires_utc` (UTC epoch). Both repository identity and private visibility are
checked against GitHub before publication. No grant to other destinations follows.
The operator must reevaluate grants when repository membership changes; the broker
checks identity/visibility, not the full collaborator roster. Expiry or removal
revokes authority; config changes require restart. No live grants are installed here.

Without a current grant, the broker stores the exact payload under a stable
`publication_id` and returns `pending_approval` without a POST. Repeated requests
with the same key return the same pending ID; changed content under the key is
refused. Identical unresolved actor/repository/endpoint/payload submissions under
new keys share the original publication ID. Those keys remain aliases of the
original receipt after approval and restart; an unknown outcome cannot be bypassed
through an alias. The configured `max_pending_publications` counts proposals, not
aliases. Existing duplicate records are not silently merged; inspect them before
approval. A new key after a completed publication can intentionally propose the
same text again.
The operator inspects and approves through the local CLI:

```sh
python -m apis.github.operator pending MEMBER
python -m apis.github.operator approve MEMBER PUBLICATION_ID --operator PRINCIPAL --reason APPROVAL_EVIDENCE --ttl 300
```

Approval is recorded in SQLite and dispatches the stored content. No config edit,
broker restart, or model resubmission is required. The result is queued privately
for the member. If the operator command crashes, repeating it reuses the receipt;
unknown outcomes still require reconciliation. Approval is bound to that pending
request key, not a fresh model request. Inspect pending records only in a private
operator terminal; they can contain unapproved material.

For preapproved exact content, `approval-digest MEMBER OWNER/REPO payload.json`
(with `--number N` for a comment) prints its reviewable destination, payload and
digest without granting anything. The operator can put that digest under the
member's `publication_grants` with `approved_by` and `expires_utc`. Prefer pending
approval for interactive work. Protect the config as root-owned, broker-readable,
and never agent-writable.

## Watches and delivery

A published issue or comment returns `published: true` and its receipt even when
automatic following fails. `following: false` and `follow_error` describe that
separate outcome. `github_follow` can retry subscription without reposting.
`github_unfollow` removes only the caller's watch, including after scope revocation.

Following starts at a baseline and repeated follows preserve it. Polling compares
issue state, comments count, labels, and PR head/base SHA/ref, merge/draft state,
and review states. It excludes nested repository objects. Comment bodies are read
on demand. Polling reports observed snapshots, not every transient event.

Each watch has durable health and a last-attempt time. A definite 301/404/410 watch failure reports a private status transition.
Other failures must persist for `watch_failure_threshold` checks (example: three)
before notifying. A successful check resets that count; only a previously reported
failure produces a recovery notice. Request-budget exhaustion and cooldowns defer
polling, log the cause, and leave watch health untouched, so they produce no per-watch
failed/recovered burst. Pending deliveries still return while polling is deferred. Revoked scope suppresses retained content and
reports only the watch reference and revocation; the member can unfollow it.
Updates remain durable until the inside successfully enqueues them in its own
queue and acknowledges them. A crash between enqueue and ack repeats the same
queue key. There is no automatic Matrix broadcast.

`watch_refresh_s` sets minimum time between attempts on a watch;
`watches_per_poll` limits each batch. Oldest attempts run first. Actual delay can
exceed that minimum due to batch size, errors, and request budgets. The example
uses 900 seconds, five watches per call, and 300-second inside polling.

All broker HTTP requests, including token creation and operator reconciliation,
consume a durable `requests_per_hour` allowance keyed by installation ID. Members
sharing an App installation share that allowance. The example allows 1,000 per
rolling hour, not 1,000 per member. Exhaustion fails visibly and carries across
restarts. GitHub Retry-After and primary-rate reset headers establish cooldowns;
429 and recognizable secondary-limit responses impose at least a minute before
another request. A permission-only 403 does not pause other members. Other
clients of the same installation are outside this broker's budget, so leave headroom.
These controls follow [GitHub's request guidance](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api).
Conditional caching and webhooks are not implemented.

## Write recovery

The stable runtime transaction key reserves a receipt before dispatch. Successful
writes are read back for matching body and App author. A repeated key returns its
receipt; changed content under that key is refused. An identical unresolved
publication also blocks a fresh key. Timeouts, 5xx responses, and failed read-backs
remain unknown. Definite POST rejection responses (400, 401, 403, 404, 410, 422,
429) release the reservation and return `outcome: rejected`; this does not apply
to a failed GET after a successful POST.

Use the local operator command with the broker's config, credentials, and state
environment, after taking a backup:

```sh
python -m apis.github.operator reconcile MEMBER REQUEST_KEY --max-pages 10
```

It lists the original destination, looks for the request marker, and checks the
original body, title where applicable, and App author before recording a successful
receipt. It never publishes. An incomplete scan, zero matches, multiple matches,
or mismatched content retains the unknown receipt. Absence is not proof of
nonpublication. For a complete zero-match scan, an operator can choose a controlled
release after `unknown_release_wait_s` (example: 3,600 seconds), accepting the risk
that a delayed or previously hidden write can still exist:

```sh
python -m apis.github.operator release-unknown MEMBER REQUEST_KEY --max-pages 10 --operator PRINCIPAL --reason INVESTIGATION_EVIDENCE --accept-duplicate-risk
```

Release requires a fresh complete zero-match scan after the wait. It preserves
an audit and the original receipt/intention, permanently retires the old key,
and permits a new operation for the same content. It does not publish or assert
that the original POST failed. A private notice tells the member what happened.
Incomplete scans, matches, missing evidence or an unelapsed wait refuse release. Old receipts without saved intentions require explicit operator
investigation, not guessed reconstruction. Reconciliation is not an agent tool.

## Deployment and release prerequisites

Owner approves infrastructure and release; peer approval alone is insufficient.
This PR stages activation in `deploy/ci/github-activation.json`; the current
deployer does not read it. The active restart registry and installation endpoint
are unchanged, so this PR cannot attempt to restart an unprovisioned broker.
Unit files, backup definitions, and activation settings are reviewable preparation.
A separate activation release applies the overlay only after provisioning and
readiness evidence. Main still automatically deploys approved changes.

1. Provision the approved GitHub App installations with Contents read, Issues
   write, and Pull requests read. Verify IDs and bot logins. Create the system
   user/group `zaum_github`. Confirm port 8488 is free on the target host.
2. Fill `/etc/zaum/github.json` from `examples/github-broker.json`; protect it
   root-owned, group-readable by `zaum_github`, never group-writable. Start with
   empty publication grants. Do not commit private approvals or key values.
3. Install `deploy/zaum-github-api.service`. Add a root-owned systemd drop-in with
   `LoadCredential=NAME:/protected/path` for each configured App credential name.
   Use one worker. The unit binds loopback port 8488 and stores private state in
   `/var/lib/zaum-github` with mode 0700. Systemd provides `STATE_DIRECTORY` and
   `CREDENTIALS_DIRECTORY`; no inside receives App credentials. The unit loads
   the operator config as `github-config` and sets `GITHUB_CONFIG=%d/github-config`.
   This works with a root-only `/etc/zaum` parent; do not widen its permissions.
4. Configure the tailnet HTTPS endpoint at the staged activation GitHub address
   using the existing host procedure. The endpoint is still signed at the API.
   Check scope and rejection paths before enabling any member tools.
5. Review and apply the backup Terraform changes under Owner's infrastructure
   approval. The new `github-backup` account can only create objects in the
   existing private backup bucket's `github/` prefix. Store its key in the declared
   secret outside Terraform and deliver it as
   `/etc/zaum/credentials/github-backup-key`, root-readable only.
6. Install `deploy/zaum-github-backup.service` and `.timer`; enable the timer after
   a successful bounded backup/restore check. The job takes consistent SQLite
   snapshots of both broker and budget stores, uploads them, then writes a SHA-256
   manifest. Missing files, failed uploads, and integrity failures fail the job.
   Backup credentials are available only to that job. No lifecycle expiry is
   configured for these receipts; existing bucket versioning remains in effect.
7. Add `"github": {"api_url": "<installation GitHub address>", "poll_s": 300}`
   to each approved inside configuration. `poll_s` must be at least 30. Tools are
   advertised only when configured. Any new birth/rebirth follows Prime first.
8. Record the approved revision, service configuration, restart scope, read checks,
   and backup evidence before release. A separately approved bounded live trial
   can create one issue, comment once, and verify private delivery and recovery.

After provisioning, an activation PR adds the staged unit/restart entries to
`deploy/ci/units.json` and the endpoint to `installation.json`, and records a
pre-release installed-unit/readiness check. Do not apply that overlay by merging
this preparation PR. The present PR changes `inside/`, restarting the three
existing insides; it no longer changes `installation.json` or the active restart
map and therefore does not introduce the prior all-service/Workstation restart.
Unit installation, Terraform, and activation remain separate approved operations.

## Restore and rollback

A fresh or stale database is not a valid transparent replacement for receipts and
delivery IDs. Stop publication and polling before restore. Verify the backup
manifest and SQLite integrity, then reconcile every possible write since that
backup against GitHub and retained inside transaction records. Do not resume
publication with missing receipts or reuse old delivery IDs. A stale backup cannot
prove which external effects happened; preserve a newer store whenever available.

Remove member `github` configuration and restart insides to disable tools and
polling; revoke broker grants to deny access. Preserve broker state and backups.
Before removing the broker service, revert its restart mapping so later deploys
do not expect it. Endpoint, service, and infrastructure rollback require the same
release gate. Existing received history is not erased by revocation.

## Verification

Run `python -m pytest tests -q` in the development environment. Tests use fake
GitHub and queue clients, temporary databases, and local backup snapshots. They
make no live issues, comments, agent actions, cloud uploads, or host deployments.
The existing deployment workflow does not yet include the new GitHub tests; run
them explicitly for this release and add them to CI through an authorized workflow
change. Live App permissions, Linux units, cloud IAM, and restore remain release
checks, not claims established by the offline suite.

## Run the operator CLI on Primary-Host

Use a transient systemd service so the operator runs as zaum_github and receives
its config and App key without traversing root-only /etc/zaum. This exact read-only
command was verified after provisioning; it returned an empty pending list.
Run on Primary-Host:

```sh
sudo systemd-run --unit=zaum-github-operator-check --wait --pipe --collect \
  --property=User=zaum_github --property=Group=zaum_github \
  --property=WorkingDirectory=/opt/zaum/zaum \
  --property=StateDirectory=zaum-github --property=StateDirectoryMode=0700 \
  --property=UMask=0077 \
  --property=LoadCredential=github-config:/etc/zaum/github.json \
  --property=LoadCredential=modeldoctor-app-key:/etc/zaum/github/modeldoctor-app-key \
  --setenv=GITHUB_CONFIG=/run/credentials/zaum-github-operator-check.service/github-config \
  /opt/zaum/zaum/venv/bin/python -m apis.github.operator pending modeldoctor
```

The fixed unit name and credential path must match. Run only one instance at a
time. Transient Environment properties did not expand %d in the live check;
use the explicit path above. The installed broker unit's %d expansion works.
`--pipe` prints pending content to your terminal, so use a private operator session.
Changing the final arguments to approve publishes content and requires the
principal's exact-content authorization; this inspection command grants none.
