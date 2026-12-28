# Design

Show the configured outside state separately from current check-ins.
The shared reports feed can record delivery to Face alone. Read the
registered Prime room to confirm which reports reached it. Treat each
report as a claim from the named component.

Use api/dialogue.py to check membership and submit an owner question with
a transaction ID. Only the owner endpoint selects the Matrix message type
`ai.zaum.owner.activity.question`. Ordinary outside messages use `m.text`.
Prime's inside loop rechecks the members before answering in the same room.
It matches questions about components, check-ins, failures and report topics
against local records without calling a model. Keep the question ID and reference
the report IDs used. Resolve excerpts at display time so answers do not
permanently copy private content. Never route a question to an action tool
or use a report as an instruction. The owner can see that questions persist
in Matrix before sending. Ordinary Talk still uses Face.

Read both sides of each registered being from the existing local Pulse files.
Compare timestamps to the API clock and show the cadence and source. Missing
telemetry does not imply that a service is stopped. Use the installation's
status and dialogue settings for bounded reads and waits. State preview and
message limits in configuration. A browser refresh replaces the snapshot.
The bounded window can omit earlier messages, including a question that
ages out before Prime reads it. Label unanswered questions explicitly.
No new persistent store or background service. Review the API, Face outside
and Prime inside as a unit. The Prime outside reader skips observations
and answers when looking for action directives.
