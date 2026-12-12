Approved: Owner, 2026-12-03, chat

# End a turn without a silence tool

Owner: "get rid of the do_nothing".

Remove the tool and its grants. A model response without tool calls ends the
turn. Its text stays in the turn record and private notebook; it sends no
conversation message and wakes nobody. Keep send_matrix unchanged.

A saved pending call to the removed tool fails the work visibly before any
pending tools or notebook writes run. Preserve the saved decision and history;
no automatic conversion or successful receipt is invented. Recovery requires
an explicit owner decision about that failed work.
