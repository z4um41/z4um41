Approved: no

## Why

The current admin table puts JSON-quoted archive IDs directly inside a quoted
HTML onclick attribute. Even `capture-20261114-abc` produces malformed HTML:
`onclick="showItem("capture-20261114-abc")"`. This is separate from the obsolete
UI in closed PR #20.

## What Changes

HTML-escape the serialized argument before inserting it into the double-quoted
attribute. Preserve the original string when the browser decodes the attribute
and JavaScript evaluates its JSON literal. Numeric turn/work IDs stay numeric.

## Impact

One admin page and a standalone Node regression test. No data, permissions,
agent behavior or outside changes. Deployment restarts roevweight-admin only.
