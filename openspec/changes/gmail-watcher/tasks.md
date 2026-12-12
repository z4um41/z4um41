## 1. Google connector outside

- [ ] 1.1 OAuth consent flow for the person; refresh token in the outside's secret store
- [ ] 1.2 Gmail watch against a Pub/Sub topic, pulled subscription, renewal before expiry
- [ ] 1.3 History reading from the stored id; pass each new message to the inside once
- [ ] 1.4 The outside's memory and expectations; pass inward only surprises and standing-request matches
- [ ] 1.5 Answer the inside's questions about expectations from the outside's memory
- [ ] 1.6 Visible stop on renewal failure, expired history id or revoked token

## 2. Watcher inside

- [ ] 2.1 Birth the watcher through being management
- [ ] 2.2 Judge each message against Prime's requests; report to Prime's room with the message id
- [ ] 2.3 Fetch a full message when Prime asks for it

## 3. Prime

- [ ] 3.1 Prime's room with the watcher; Prime conveys what to watch for

## 4. Tests

- [ ] 4.1 A new message reaches the inside exactly once across restarts
- [ ] 4.2 A revoked token stops the outside visibly
- [ ] 4.3 An expected message passes nothing inward; a surprising one passes once with its reason
- [ ] 4.4 No email content is visible to a collective being
