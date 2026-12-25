# The ZAUM Atlas

A standalone, zero-dependency hypertext explorer for ZAUM's concepts. One page per concept; enter at any `#<id>` (or land on a random concept with no fragment) and follow inline `[[id|link]]` references and automatic backlinks at your own pace.

- **Open locally:** serve `docs/atlas/` with any static HTTP server (for example `python -m http.server -d docs/atlas 8080`) and visit `http://localhost:8080`.
- **Deep link:** append `#three-d`, `#witness-protocol`, `#doorman`, `#memory`, or any concept ID.

## How pages are written

- **Declarative.** Each page states facts about its concept.
- **One thesis.** One standalone sentence at the top of each page.
- **One mode per page.** Distinct presentation modes (cases, matrix, tree, timeline, flow, spec sheet, glossary, definition, contract, etc.).
- **Its own scope.** Rather than repeating another concept, link to it with `[[id|text]]`.
- **Status.** Every page carries `built`, `decided`, `proposed`, or `open`.

## Editing

`concepts.json` holds all acts, links, and concept nodes. `index.html` renders every block type (`t`) and computes backlinks automatically from `related` and inline `[[id|text]]` references.
