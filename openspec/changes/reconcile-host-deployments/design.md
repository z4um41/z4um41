## State and authority

Keep host state outside the deployment checkout. Primary-Host uses root-owned
`/var/lib/zaum-deployment-state/primary-host.json`; Workstation uses
`D:\zaum\deployment-state\workstation.json`, writable only by its deployment operator.
The journal records version, host, successful commit/evidence and pending plan.
The legacy DEPLOYED file is presentation only; never import it automatically.

Initialization requires a full commit digest on origin/main and an explicit
operator evidence reference. Verify the host's files and affected service/task
versions before initializing. The helper cannot establish that verification
itself; access to initialization and completion is trusted operator authority.
Do not expose these commands to beings. Existing state cannot be reinitialized.

## Forward reconciliation

Begin validates checkout HEAD and forward ancestry from both successful and any
pending target. A stale queued run cannot roll a newer host back. Missing or corrupt
state and missing Git history fail loudly; there is no push-parent fallback.
Every journal read validates exact fields, types, digests, UTC timestamps,
operation IDs, phases, host/baseline consistency and pending reconciliation lists.
Retained paths and service names receive validation before reuse, including
traversal and control-character refusal; removed paths must belong to changed
paths. Duplicate JSON fields fail instead of silently replacing earlier values.
Malformed records are left intact for operator diagnosis, not repaired or reset.

Changed paths combine the successful-baseline diff, pending changed paths and
the pending-target diff. Removed paths are that union minus tracked paths in the
new target. This catches a file copied in an interrupted attempt and removed in
the next target even if it exists in neither successful baseline nor final tree.
Changes reverted after an interrupted copy still retain their restart needs.

Primary-Host combines current and baseline restart maps and any pending restart set.
Workstation combines both path maps and its pending restart decision. Pending migrations
still enter Primary-Host's existing ledger preflight when present in the target. This
is not a database rollback mechanism: deleting/reverting an already applied
migration requires a separate reviewed migration plan.

Persist pending intent before copy. Advance planned → copied → restarting. Only
completion after required health checks advances the successful baseline and
clears pending state. Each begin gets a new operation ID; stale completion calls
cannot mark a replacement attempt successful. A retry may conservatively repeat
a restart after an interrupted or uncertain attempt; it must not silently skip it.

## Locking and durability

Primary-Host holds flock on a file in the private state directory for the entire shell
invocation. Workstation holds a named host mutex; an abandoned mutex is an explicit
recovery event, followed by normal pending reconciliation. A second deployer
fails before copying instead of racing. Manual deployment tools must honor these
locks; they are not a claim to fence arbitrary root processes.

Journal writes use a temporary file, file fsync and atomic replacement; POSIX also
fsyncs the directory. Windows directory durability remains subject to the platform
filesystem guarantees. State-write errors propagate. DEPLOYED is written only
after successful completion, through replacement of a temporary marker. A crash
between journal completion and marker publication can leave a stale display, but
cannot turn an incomplete restart into successful journal state.

## Host behavior

Both hosts copy the checked-out target, remove obsolete tracked files and retain
the existing selective restart behavior. Workstation now copies non-runtime commits
as well, without restarting the outside when no cumulative runtime prefix changed.
Tests still gate copies that affect the outside. The journal covers the entire
copied tree, not only the last outside restart.

Readiness checks retain their existing scope: systemd active on Primary-Host and task
Running on Workstation. They are not end-to-end application health or proof that every
external effect works. Unit-file installation and infrastructure changes remain
manual gates. The deployed Primary-Host wrapper and helper must be installed together.

## Verification and activation

Synthetic Git histories exercise skipped commits, interruptions in every phase,
reverted changes, removed transient files, mapping changes, migration retention,
stale operations and backward deployment refusal. The shell integration harness
uses disposable paths and fake copy/service commands; it verifies ordering,
failed copy/health recovery and lock exclusion without contacting live services.

The Workstation script passes the real PowerShell parser. An isolated functional
harness on workstation-1 also passes success, failed copy, failed health, reverted
partial copy/removal and mutex-exclusion scenarios. It substitutes temporary
paths and guarded copy/task functions, uses a synthetic task name and mutex, and
never calls the real scheduled task. Peer review and operator bootstrap/activation
remain prerequisites before deploying this version.
