## 1. API

- [ ] 1.1 Connection-state report endpoint for outsides
- [ ] 1.2 Owner-only read endpoint assembling beings, connections and funding
- [ ] 1.3 Server-rendered page over that endpoint
- [ ] 1.4 Sign-in-again control and its record
- [ ] 1.5 Settings view and hand changes through being management

## 2. Outsides

- [ ] 2.1 Prime's face reports its state
- [ ] 2.2 The Gmail outside reports authorization and watch expiry

## 3. Tests

- [ ] 3.1 A stopped inside shows as stopped with its failure
- [ ] 3.2 An unreadable section shows its error and no value
- [ ] 3.3 A non-owner request is refused and recorded
- [ ] 3.4 A hand change is recorded as the owner's and takes effect on the next turn

First slice implements the inside-record/funding portions of 1.2 and 1.3, with
offline coverage for 3.2–3.3. It lists the API's registered insides and separates
unreadable sections. Running/stopped and test 3.1 remain deferred until insides
have a liveness record or run under Compose; neither work leases nor last-turn
timestamps stand in for process state. The response and page omit that field.
The deploy e2e uses the same reader without HTTP or deliberate refusals; owner
HTTP acceptance runs from the Mac. 1.1 and the connection section wait for outside
identity. 1.4, 1.5 and 3.4 wait for approved being management. Outside reports
remain separate work. Boxes stay open until their complete scope and reviewed
live acceptance are established.
