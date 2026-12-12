- [x] 1 Owner approved building on 2026-12-02 in chat ("Approve").
- [x] 2 Implement ordered core boot startup and provisioner dependency; retain Prime consumer ordering.
- [x] 3 Use one root operation at boot and deploy for recorded always children on the healthy API image, with durable stop intent and unchanged crash policy.
- [x] 4 Test readiness, deployment ordering/failure, identity boundaries, missing intent, explicit stops, image replacement and crash behavior.
- [ ] 5 Review and install root helpers/wrapper/unit; explicitly initialize existing child intents.
- [ ] 6 Retain real reboot, identity/API readiness, deploy e2e child turn and outside-reader evidence.

No live host changes were made. Disposable Docker checks and local tests do not
establish real systemd ordering, host reboot or production child-turn acceptance.
