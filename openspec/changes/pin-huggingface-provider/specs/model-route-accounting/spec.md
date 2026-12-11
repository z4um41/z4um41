## ADDED Requirements

### Requirement: A pinned route selects one Hugging Face provider
A pinned Hugging Face chat route SHALL be sent with its `:provider` suffix unchanged.

#### Scenario: Send a pinned route
- **WHEN** a call uses `huggingface/openai/pinned-model:baseten`
- **THEN** the router request names `openai/pinned-model:baseten`

#### Scenario: Pinned provider fails
- **WHEN** the pinned provider returns an error
- **THEN** that provider attempt fails and the router does not substitute another provider

### Requirement: A pinned route uses that provider's price row
For a pinned route, the allowance quote SHALL match the unsuffixed model id and exact serving provider. The API SHALL refuse before dispatch if that provider has no active complete price and context-length row.

#### Scenario: Active row exists
- **WHEN** a funded call uses `huggingface/openai/pinned-model:baseten` and a complete active `baseten` row exists for `openai/pinned-model`
- **THEN** the quote uses only that provider's row

#### Scenario: Active row is missing
- **WHEN** the pinned provider has no complete active row for the base model
- **THEN** the API refuses before dispatch without using another provider's price

### Requirement: Unpinned routes retain their current quote
An unpinned Hugging Face route SHALL keep its current conservative quote over all active serving-provider rows for the model.

#### Scenario: Unpinned quote
- **WHEN** a funded call uses an unsuffixed route
- **THEN** the quote uses the highest active input and output prices and the largest listed context length
