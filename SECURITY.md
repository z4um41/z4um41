# Security policy

ZAUM holds credentials for other services, answers and places telephone
calls, and decides who counts as the owner of an installation. Report a
flaw in any of that privately, before you open a public issue.

## Report a vulnerability

Use GitHub's private reporting: on the repository's **Security** tab, select
**Report a vulnerability**. Only the maintainer sees the report.

Include:

- what an attacker can do, and what they need to start with;
- the steps to reproduce it, against a commit you name;
- whether you saw it on a local stack or a deployed one.

Don't test against an installation you don't own. A local stack from
`docker compose up` reproduces most of the system.

## What to expect

ZAUM has one maintainer. You get an acknowledgement as soon as the report is
read, and a fix or a stated plan after that. No response time is promised.
If you plan to publish, say when, and the maintainer works to that date
where possible.

## In scope

- Reading or releasing a credential held in custody without authorization.
- Being treated as the owner without the owner's token, session or verified
  telephone authentication.
- An outside acting, or reading the record, beyond its own pair.
- One person's data reaching another person on a shared host.
- An external action (a message, a call, a calendar event) taken without
  the approval the system claims to require.
- A forged or altered 3d commit, receipt or disclosure that verifies.

## Out of scope

- A deployment you configured to be open, such as an API bound to a public
  address with no TLS.
- Vulnerabilities in a third-party service that ZAUM calls. Report those to
  the service.
- Denial of service that needs an authenticated owner session.

## Supported versions

Only the `main` branch is supported. There are no maintained release
branches.
