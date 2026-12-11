Approved: Owner, 2026-11-29, chat

# Turn facts

## Why

The inside's context lists its tools and its situation, and nowhere says
how a turn works: what starts and ends one, where its words go, and what
is kept between turns. The inside cannot use well what it is not told.

## What changes

The situation gains one `turn` entry of facts: what each call receives,
what starts a turn, how a turn ends, where text goes, and the places that
keep what the inside writes (its self text, its self room with its members
and whether shared memory indexes it, its rooms, its record).

## Impact

`inside/context.py` only. No behavior changes: closing text is still sent
as a reply, and the self room's membership is unchanged. Replaces the
mechanism proposed in #236.
