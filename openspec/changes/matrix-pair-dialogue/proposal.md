Approved: Owner, 2026-11-29, chat

# Pair dialogue in Matrix

## Why

An outside reaches its inside only through the Zaum API and its virtual
Matrix user (ARCHITECTURE.md). Prime's dialogue still goes through
Postgres.

## What changes

- The Zaum API registers with Matrix as an application service.
- Each outside has a virtual user that only the API controls, a member of
  exactly one room: the pair room with its inside.
- `POST /v1/dialogue` posts as that user; `GET /v1/dialogue/events`
  streams the inside's messages in the pair room.
- The API takes the room and sender from the caller's identity, never
  from the request.
- Prime moves first: its Postgres dialogue history is imported into its
  pair room, then the Postgres path is turned off.

## Impact

Zaum API dialogue routes; inside runner reads the pair room like any
room; zaumai's Prime outside calls the new routes.
