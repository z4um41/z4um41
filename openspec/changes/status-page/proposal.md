Approved: Owner, 2026-11-28, PR #211 review

# The status page

## Why

Owner needs a developer tool for his installation while ZAUM is being
built: to see its state and every being's settings, to change a setting by
hand, and to sign an outside back in when its connection lapses. Regular
users manage ZAUM by talking to Prime; this page is for the owner. ARCHITECTURE.md ("The status page", #210) records
the decision.

## What changes

- The Zaum API serves one plain web page to the owner.
- For each being: inside and outside running or stopped, last turn, recent
  failures and stops, and each outside connection's state.
- For the installation: the open funding envelope and its spend.
- For each being: its settings as being management holds them (models,
  tools and grants, context facts, cadences, triggers).
- The owner changes any of those settings from the page. The change goes
  through the being-management interface, like Prime's changes, and is
  recorded as the owner's.
- A sign-in-again button for each lapsed outside connection.

## Impact

- Zaum API: one page route and one read endpoint over existing records;
  setting changes call the being-management interface.
- Depends on the being-management change for reading and changing
  settings; the state, connection and funding sections do not.
- Outsides: each reports its connection state to the API.
- No new service.
