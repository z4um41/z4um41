# Design

## The outside: Google connector

The outside holds one OAuth client for the installation's Google Cloud
project and the person's refresh token, in its own secret store. Scopes
start read-only: `gmail.readonly`, then `calendar.readonly` and
`drive.readonly` as their slices land.

New mail: the outside calls Gmail `users.watch` against a Pub/Sub topic in
the installation's project and pulls from a subscription on it. Each
notification carries a history id; the outside lists history since its
last stored id, fetches each added message, and passes it to its inside.
It renews the watch before Gmail's seven-day expiry. A failed renewal, an
expired history id or a revoked token stops the outside visibly, posts the
failure to its pair room, and waits for repair; nothing substitutes a poll
or a guess.

## The outside's expectations

The outside keeps its own memory of every message it reads: who sent it,
to whom, when, in which thread, with which labels, and an embedding of its
content. From that history it holds expectations per kind of input: which
senders write and how often, which threads are active, when mail
usually arrives, what a sender's mail is usually about.

Each new message is compared with those expectations. Deterministic
comparisons come first and cost nothing: a sender never seen, a known
sender at an unusual hour or rate, a dormant thread waking, a label never
used on this sender. Content comparison follows: the message's embedding
against the history for its sender and thread. A model weighs the
remaining cases only when the cheap comparisons leave it open, with kind
of work `watcher.email.surprise`, so real learning can retire it.

The outside passes a message inward when it surprises the outside or
matches one of its inside's standing requests. Everything else stays in
the outside's memory, where the inside can ask about it: "did the
landlord write this week?" gets a confirmation or a denial with the
evidence. How surprising something must be to pass inward is set through
being management, and the outside records every message's comparison
result, so the setting can be judged against what the person later cared
about.

What it passes per message: Gmail message id, thread id, from, to, cc,
date, subject, labels, the plain-text body, and attachment names and
sizes. Attachment contents stay in Gmail until asked for.

## The inside: judgment

The inside's context holds facts: what Prime has asked it to watch for,
the person's recent replies and corrections that reached it through
Prime, and the message in front of it. It decides whether the message is
worth reporting and how urgent it is, and posts a report to Prime's room
naming the Gmail message id. It does not reply to email.

Its model is set through being management, and its calls are recorded
with kind of work `watcher.email.judge`, so real learning can move this
judgment to a cheaper model or to code once it is repetitive.

## Prime and the watcher

They share one Matrix room. Prime posts what it wants watched for; the
watcher posts reports. Reports carry the Gmail message id so Prime can ask
for the full message, which the watcher fetches through its outside.

## Disconnected operation

Email needs internet. While a link is down, the outside stops visibly; on
reconnection it resumes from its stored history id and reports what
arrived meanwhile.
