Approved: no

# Private encrypted storage for each being

## Why

Owner asked whether agents have their own identity/wallet and encrypted key-value
storage, then clarified the use case: an agent signs up for something and needs
to retain the data it acquires. Current beings have Matrix/API identities and
operator-provisioned credentials, but no agent-facing encrypted store is verified.
An earlier architecture names this capability; older wallet code is not evidence
of current integration. Track delivery in #76.

## What changes

Specify a private, persistent namespace for each installation/member, with scoped
storage and credential-use operations. Cover acquisition, encryption, retrieval,
logging, revocation and recovery together. Connect it through the standard Zaum
API/MCP boundary; Matrix can carry coordination, not secret values.

This proposal distinguishes arbitrary private data from credentials that adapters
can consume by reference. It establishes no new wallet, funds, signing authority
or production service. Human lifecycle-approval custody remains separate.

## Impact

New capability: `member-private-storage`. Integration touches authentication,
inside/outside tools, capture/archive pipelines, model diagnostics and lifecycle
readiness. Existing source-memory access rules do not automatically grant access.
This is a proposed contract, not implemented behavior.
