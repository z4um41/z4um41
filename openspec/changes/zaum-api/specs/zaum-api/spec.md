## ADDED Requirements

### Requirement: One API documents itself
ZAUM SHALL expose exactly one API, served by FastAPI under `/v1`, with
its OpenAPI document at `/openapi.json` and interactive documentation at
`/docs`, generated from the route declarations.

#### Scenario: A developer reads the API
- **WHEN** a developer opens `/docs`
- **THEN** every route appears with its callers' authentication, request model and response model

### Requirement: Every caller is authenticated
The API SHALL authenticate every request except `/healthz` as an inside,
an outside, the owner or the homeserver, and SHALL refuse and record any
request it cannot authenticate.

#### Scenario: Unauthenticated request
- **WHEN** a request without valid credentials calls a `/v1` route
- **THEN** the API answers 401 with a problem document and records the refusal

### Requirement: Failures name themselves
The API SHALL answer every failure with an `application/problem+json`
document naming what failed, and SHALL never substitute a default result.

#### Scenario: Model unreachable
- **WHEN** a model call names a model that cannot be reached
- **THEN** the API answers with a problem document naming the model and records the failure
