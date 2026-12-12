HF documents `model:provider` as a single-provider route. The model API already
passes its route's model component unchanged in the request body; the defect is
that quote lookup treats the suffix as part of the Hub model id.

For a pinned chat route, split the final `:<provider>` suffix only for the
catalog lookup. Query by the unsuffixed model id and the exact `serving_provider`.
Use the existing quote calculation and its full-context price bound over the
matching active rows. If the provider has no complete active price or context
row, refuse before dispatch. Keep the original full route in the quote, call
record and fit-profile lookup. This means the selected provider and the
accounting evidence are the same route identity.

The router call keeps the suffix. A provider error therefore remains an error;
the API's explicit pointer fallback list is a separate mechanism. The trial
must use one pointer route and no pointer fallbacks, so a failed attempt stops
that work item. Tests use disposable price rows and `httpx.MockTransport`; they
make no network request. HF routing contract: [Routing and Providers](https://huggingface.co/docs/inference-providers/routing).
