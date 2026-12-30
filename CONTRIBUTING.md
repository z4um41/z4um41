# Contributing

ZAUM has one maintainer, who directs the project and merges every pull
request. The design documents call the maintainer Owner.

## What you can send without asking

Open a pull request directly for any of these:

- A fix for behavior that contradicts the documents or the tests.
- A test for behavior that exists.
- A correction or clarification to documentation.
- A dependency update that changes no behavior.

## What to raise first

If your change adds or alters what the system does, open an issue before you
write the code. Describe the behavior, not the implementation. The
maintainer answers yes, no, or with a different shape. A pull request that
changes behavior without that answer may be closed however good the code is,
because the maintainer approves concepts, not code.

If the change is large, the maintainer may ask you for an OpenSpec change
under `openspec/changes/`. See [`openspec/README.md`](openspec/README.md).

## How to read the design records

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and
  [`docs/BUILD_PLAN.md`](docs/BUILD_PLAN.md) are the approved shape and
  plan. A pull request that contradicts either one changes that document
  first.
- Each folder under `openspec/changes/` records one behavior change. Its
  first line says whether the maintainer approved the concept. Its
  `tasks.md` says how far it is built.
- A change that reads `Approved: no` is a proposal. Don't build on it, and
  don't treat it as a description of the running system.
- No design record proves that behavior is implemented. The code and the
  tests do.

## How the maintainer works

The maintainer builds directly, often through coding agents that share one
GitHub account. When the maintainer merges a behavior change, the merge is
the approval. Not every such change has an OpenSpec folder. If you find
code that no record explains, or a record the code contradicts, open an
issue: that is a useful report.

## Rules for every change

- Changes land by pull request. Nothing is pushed directly to `main`.
- Fail loud. Add no fallback, default or swallowed error that hides what
  happened.
- Keep times in UTC inside the service. Convert only for presentation.
- Make each limit a setting the beings can see, and state its source.
- Write prose in the
  [Google developer documentation style](https://developers.google.com/style):
  direct, second person, active voice, present tense.
- Commit no secret, personal record or real telephone number.
  `scripts/check_public_hygiene.py` runs on every pull request.

## License

ZAUM is released under 0BSD. By contributing, you agree that your
contribution is released under the same license.
