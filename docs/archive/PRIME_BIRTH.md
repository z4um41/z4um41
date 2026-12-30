# Prime's birth and the #99 trial, on primary-host

> **Historical.** This document records an earlier state of ZAUM. Where it disagrees with
> [`ARCHITECTURE.md`](../ARCHITECTURE.md), the architecture holds. See [`README.md`](../README.md) for what is current.

You use this runbook to birth Prime and run the #99 trial. Owner approved the
trial bounds in chat on 2026-11-17 ("re the proposal, yeah i'm good to approve
it"), recorded on #99 (comment 6968748889, bounds section SHA-256
`a4b5793d…7f34`). He chose this shorter path the same day ("yes, do the shorter
path") and authorized running the trial ("barring any other specific questions /
decisions from me you can run the trial"). In this repository Owner decides in
chat, and a maker records his words on GitHub; that record is the approval.
Prime's Skywatch plan still needs his separate confirmation of its exact digest. Prime is born by
the existing tooling (`tools/birth.py render`, `tools/birth_host.sh`), not by a
lifecycle Provider. Outsides keep signed-key authentication; the token path
stays off (`BEING_TOKENS` and `MODEL_API_TOKENS` unset). Run each step as root on
primary-host unless it says otherwise, and record its output on #99.

If any step fails, stop. Do not continue to the next step and do not retry
with changed inputs; report the failure on #99.

## 0. Preconditions

- Owner has topped up Hugging Face credit, and a quote for the trial route
  succeeds: `huggingface/openai/gpt-oss-120b:baseten`, one model pinned to one
  Hugging Face serving provider (#158, `pin-huggingface-provider`, ratified by
  Owner 2026-11-17), with no fallback. Its full-context bound is $0.064036 per
  attempt, within the $0.25 per-side allowance. #158 must be merged first.
- #146 is approved by both makers at the exact head being merged.
- Nothing in #99's trial bounds has changed since its approval
  (section SHA-256 `a4b5793d…7f34`).

## 1. Backups

```sh
ts=$(date -u +%Y%m%dT%H%M%SZ)
for db in zaum_models skywatch; do
  f=/root/backups/$db-pre-prime-$ts.dump
  sudo -u postgres pg_dump -Fc -d "$db" -f "$f"
  sha256sum "$f"
  pg_restore -l "$f" > /dev/null && echo "$f readable"
done
```

## 2. Migrations (before the merge; the deploy gate refuses unapplied ones)

Each file runs as the role its header names, in one transaction:

```sh
cd /opt/zaum/zaum-candidate   # a checkout of #146's approved head
sudo -u postgres psql -v ON_ERROR_STOP=1 --single-transaction -d zaum_models -f apis/model/db/014_outside_registry.sql
sudo -u postgres psql -v ON_ERROR_STOP=1 --single-transaction -d skywatch -f beings/skywatch/db/014_continuous_dialogue.sql
sudo -u postgres psql -v ON_ERROR_STOP=1 --single-transaction -d skywatch -f beings/skywatch/db/015_memory_dialogue_reader.sql
# The lifecycle record Prime's outside reads, if it is not installed yet:
sudo -u postgres psql -Atc "SELECT to_regnamespace('lifecycle') IS NOT NULL" zaum_models
sudo -u postgres psql -v ON_ERROR_STOP=1 -c "CREATE ROLE zaum_prime_outside LOGIN"
sudo -u postgres psql -v ON_ERROR_STOP=1 --single-transaction -d zaum_models \
  -c "SET ROLE zaum_models" -f lifecycle/provisioning.sql
```

## 2b. Stage Prime's unit files, disabled and stopped

Before the merge, so the deployer sees three existing, inactive units:

```sh
for u in prime-api prime-inside prime-lifecycle; do
  install -o root -g root -m 0644 deploy/$u.service /etc/systemd/system/$u.service
done
systemctl daemon-reload
systemctl is-active prime-api prime-inside prime-lifecycle    # inactive x3
systemctl is-enabled prime-api prime-inside prime-lifecycle   # disabled x3
```

Do not use `tools/birth_host.sh units` here: it starts `prime-api`.

## 2c. Prime's store, before the merge

The deploy gate refuses a changed migration that is not in its ledger, and
#146 adds `beings/prime/db/000` to `015`. So Prime's store exists before the
merge, created from a checkout of the exact head being merged:

```sh
git -C /opt/zaum clone -q --no-checkout https://github.com/z4um41/zaum.git zaum-candidate
git -C /opt/zaum/zaum-candidate checkout -q <approved #146 head>
ln -s /opt/zaum/zaum/venv /opt/zaum/zaum-candidate/venv
/opt/zaum/zaum-candidate/tools/birth_host.sh db prime
```

This applies `000` to `015` and seeds Prime's pointers from
`beings/prime/birth_models.json`. Files `000_birth` and `009_admin` do not record
themselves (the gate is newer than the birth pattern), so record them, as
applied, in the same ledger the gate reads:

```sh
sudo -u postgres psql -v ON_ERROR_STOP=1 -d prime \
  -c "SET ROLE prime" -c "INSERT INTO being.migrations (name) VALUES ('000_birth'), ('009_admin')"
sudo -u postgres psql -Atc "SELECT count(*) FROM being.migrations" prime   # 16
```

## 3. Merge #146, then install the reviewed deployer

Mark it ready and merge it at the approved head. The merge deploys primary-host.
Prime's units are in `deploy/ci/units.json`; until they are installed they are
inactive, and the deployer leaves inactive units alone.

The installed `/usr/local/sbin/zaum-deploy` (SHA-256 `688505ba…60883f`) still
restarts failed units. Replace it with the reviewed candidate from the merged
commit before any trial unit exists, so a failed trial unit stays stopped:

```sh
echo "d580b40fe07b93f92a26ba1d701a974f9782960cde0133edf5fbe13b849c3252  /opt/zaum/zaum/deploy/ci/zaum-deploy" \
  | sha256sum --check --strict \
  && install -o root -g root -m 0755 /opt/zaum/zaum/deploy/ci/zaum-deploy /usr/local/sbin/zaum-deploy
```

## 4. Prime's keys

```sh
cd /opt/zaum/zaum
tools/birth_host.sh keys prime prime-lifecycle   # prints the two public keys
```

Commit the public keys: `tools/birth.py render beings/prime/birth.json
--inside-key … --outside-key …`, restore `beings/prime/db` from git, and merge.
Pipe the inside's private key to Secret Manager
(`prime-inside-ed25519`, example-zaum-project), never printing it.

## 5. Prime's Matrix account and rooms

Create `@prime:zaum.ai` on the homeserver the way `@skywatch:zaum.ai` was
created. Write its access token to `/etc/zaum/prime-inside/matrix-token`, mode
0600 and root-owned, and pipe a copy to Secret Manager (`matrix-token-prime`,
home-ops). Create a private room with `@owner:zaum.local` and Prime's self room.
Write `beings/prime/inside.json` with both room ids and merge it.
`prime-inside.service` names that file; until it exists the unit is installed
but never enabled or started (step 8 enables only `prime-api`), and starting it
fails loudly on the missing file.

Prime's outside needs no Matrix account: `beings/prime/outside.json` uses the
store dialogue (`transport: being-api`). Initialize its self file once, as the
unit's dynamic user will read it from
`/var/lib/zaum/prime-lifecycle/outside-self.json`.

## 5b. Prime's memory

The inside checks every room it reads with the memory service (`POST /access`),
and that service answers only for a room its own account has joined and the
being's grant names. Have Prime invite `@memory:zaum.ai` to "Prime and Owner",
then join as `@memory` with the token in `/etc/zaum/memory-api/matrix-token`,
as for "skywatch and Owner". The grant is `beings/prime/memory-access.json`:
the inside, as `@prime:zaum.ai`, on the owner room only. Without either, every
inside turn is refused before a model call (#99, attempt 5).

## 7. The lifecycle connection

Prime's outside connects to `zaum_models` as `zaum_prime_outside` over the local
socket, and PostgreSQL there accepts local logins by peer name only, so the unit
runs as a system user of that name:

```sh
id -u zaum_prime_outside >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin zaum_prime_outside
```

```sh
install -d -m 700 /etc/zaum/prime-lifecycle
printf 'postgresql://zaum_prime_outside@/zaum_models?host=/var/run/postgresql' \
  > /etc/zaum/prime-lifecycle/lifecycle-dsn
chmod 600 /etc/zaum/prime-lifecycle/lifecycle-dsn
```

## 8. Units, installed and stopped

```sh
tools/birth_host.sh units prime prime-lifecycle 8489
```

This starts `prime-api` only, and restarts `zaum-model-api` so it reads Prime's
keys. `prime-inside` and `prime-lifecycle` stay stopped until activation.

## 9. Trial configuration and activation

Codex writes the exact commands for the envelope and allowances approved on #99
($1.00 total, 20 attempts, 20 tool executions, $0.25 standing per side, 30
minutes) and for Skywatch's store-dialogue configs. Both makers check them on #99
before they run. Then activate Prime, and Skywatch only after Owner confirms
Prime's plan digest, exactly as #99 describes.

## 10. Tool grants

Prime's inside tools are granted without expiry; expiry stays an option. The
owner proposes each tool with `none` for its seconds, then grants the proposal:

```sh
zaum propose-tool prime <tool> <definition sha256> none <purpose...>
zaum grant-tool prime <proposal id> <reason...>
```

Take the definition digest from `tools_for(cfg, about)` and `definition_sha256`
with `beings/prime/inside.json`. To grant for a while instead, give seconds in
place of `none`. A changed tool definition is a new proposal.

To take a tool away, revoke its grant; the inside loses it on its next turn:

```sh
zaum inspect-grants prime             # each grant's id, tool, expiry and revocation
zaum revoke-grant prime <grant id> <reason...>
```

Each grant is a receipt in Prime's store (`being.tool_grants`) naming its
operation, actor, surface and reason; a revocation fills in that grant's
revocation fields once, with its own operation, actor, surface and reason.
