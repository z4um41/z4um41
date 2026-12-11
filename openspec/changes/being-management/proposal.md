Approved: Owner, 2026-11-29, chat

# Managing beings

## Why

Prime grows children by conversation and the owner changes settings from
the status page, both through one interface (ARCHITECTURE.md).

## What changes

- `/v1/beings` in the Zaum API: birth, retire, and read and change a
  being's models, tools and grants, context facts, cadences and triggers.
- Prime uses it within its own grants; the owner uses it directly or
  from the status page.
- Birth creates the being's Matrix identity, its pair room and its room
  with Prime, and registers its outside's identity.
- Every change is recorded with its actor.

## Impact

Zaum API being routes; inside runner picks up settings changes; Prime
gets a tool for them.
