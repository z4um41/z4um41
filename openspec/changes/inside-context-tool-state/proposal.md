Approved: Owner, 2026-11-18, chat ("Yeah, I think this is simpler for the model and better instrumentation for us", after shaping this change in the same conversation)

# An inside's context is the state of its tools

## Why

Owner, 2026-11-18, in chat: each inside half's context consists of descriptions
of and instructions for calling each tool, the status of each tool alongside
its description, and the current value or return of each tool (for a previous
search, metadata about the request and its results), including memory tools
(results of queries made against memory systems in prior rounds). The prompt
is the Matrix message and its metadata, conceptually just another tool, so the
inside's state from round to round is the result of Matrix API calls for
recent updates to its DMs and rooms with the rest of the agent insides.

Today's inside builds a facts block (identity, installation, origin, rooms,
models, spend, settings, time, delivery notes), then incoming events and
conversation windows, then tools, then results. This change replaces that with
one uniform shape. It supersedes the unapproved `assemble-four-field-context`.

## What changes

- An inside's context is a list of tool slots and nothing else. Each slot has
  what the tool is and what you can do with it (its parameters), its status, and its current value:
  the return of its most recent call with that call's metadata.
- Matrix is a tool. Its value is the result of Matrix API calls for recent
  updates to the inside's DMs and rooms, with each message's metadata. That is
  the prompt. Matrix is the only bus between insides.
- Memory tools hold the results of queries from earlier rounds.
- The model tool's status carries the route, the open envelope and spend.
- `ask_outside` holds the outside's latest answer over the store dialogue.
- Every round of inference produces output. The output goes back toward where
  the input came from: a reply in the room or DM the message arrived in.
  Choosing not to reply, or to end the conversation, is itself an output: the
  Matrix slot offers it as something you can do, and when the model chooses it
  the harness records the choice and sends nothing. This replaces the delivery
  notes ("assistant text is a private turn note", "announcing silence is a
  send"), from Owner, 2026-11-18: "One of the outputs you can produce is to say I
  don't want to say anything … The only way to do it is for the model to
  respond to saying it would like to end the conversation and then the harness
  ends the Conversation by actually not saying anything back."
- The installation's name, center, purpose, origin text and owner statements
  are removed from the context. The inside's own Matrix ID is in the Matrix
  slot's metadata.
- The facts block, the separate situation and results sections, and the
  delivery notes are removed.

## Impact

`inside/runtime.py` (`_context`, `_input`, request assembly), the tool
definitions, and the inside tests. Outsides are unchanged.
