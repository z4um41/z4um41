Approved: Owner, 2026-12-12, PR #10

# The trace of one person, and what it lets them prove

The record is called 3d here (`openspec/changes/name-ed`); today's docs call it Held History.

## Why

Every person already gives off a large, varied stream of data, and other parties already keep pieces of it. The person is the only party placed to keep all of it. One stream can be faked. Many unrelated streams that agree cannot.

```
 phone, accounts, cards, car, home network, people nearby
                        │  everything from your point of view
                        ▼
              your record, sealed, on your hardware
                        │  only hashes leave
                        ▼
             public timestamps (OpenTimestamps)
                        │
   you show a reader one part, or a proof about the whole
```

## What changes

1. **The claim stays small.** The record claims one thing: this is what was recorded, as it was recorded, by that time. Anything stronger comes from what is inside an entry, such as a third party's signature.
2. **Every sign-in leaves a receipt in your record.** When you authenticate anywhere, the assistant keeps what the other party signed and commits its hash. You keep the receipt. Where the sign-in allows it, the request carries your latest commit, so the receipt also names your record: neither can then be dated before the other.
3. **The phone records its radio surroundings.** Cell, Wi-Fi, Bluetooth and satellite signals in view go into each signed observation, so the trace agrees with records that carriers and network operators hold independently. A biometric check is recorded only as the device's signed statement that its owner confirmed; the biometric never leaves the device. The assistant carries a prompt to you and can never answer one. Only the owner decides an outside action request or a standing grant; an inside, the prime's included, only relays it (issue #2).
4. **People nearby witness each other.** Each phone broadcasts a short-lived random identifier over Bluetooth and records the ones it hears, as the open covid exposure protocols did. Later, either person can show the other was there. Other people's devices are stored as hashes.
5. **No network between people.** Each install talks to its person and to the public timestamp calendars. A reader checks a disclosure offline. Nothing peer to peer is built.
6. **A long trace is the proof of a person.** A record cannot be made after the fact, so its length and density stand in for an identity check. No registry, and nobody asks who you are.
7. **Prove a property without showing the data.** You run a published program over your own sealed record and hand over its answer with a proof that it ran on the committed data.
8. **A different name at every door.** A site receives a pseudonym derived from your record and a proof that a real, long trace stands behind it. Two sites cannot link you. A site can use it as a signal to filter on; requiring it shuts out anyone without a record.
9. **Your prime can operate another install's prime.** A workplace install is one more place you sign in. Your prime treats it as an outside. The workplace decides what it serves at the door; what your prime later sends elsewhere is an outside action like any other.
10. **The prime has the main loop.** It starts every other loop and manages it. A loop is an inside and an outside that turn each other: only insides turn an inside, only the world turns an outside, and either may or may not engage the other.
11. **Entries are weighed by who else attests them.** Committing is free, so a person can seal many records and show the one that suits. An entry that is only your own report shows that you wrote it by then. An entry a third party signed, or holds independently, shows something happened. A disclosure states, for each entry, which it is. A stretch with no observation of the person is recorded as unobserved, and shows as a gap.

## What does not change

Entries stay sealed until you show them. Keys stay in hardware you hold. Slots stay a fixed size.

## Open questions

- Phones differ. Android exposes cell, Wi-Fi scan and raw satellite data; iOS exposes little of it.
- What you may disclose about other people who appear in your record.
- How to show part of a record when someone can compel you to show more.
- Which proof system runs the published programs, and how large a trace it can cover.
