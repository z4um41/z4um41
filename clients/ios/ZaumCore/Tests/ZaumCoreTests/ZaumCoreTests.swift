import CryptoKit
import Foundation
import Testing
@testable import ZaumCore

@Suite("ZaumCore iOS Protocol & Signing")
struct ZaumCoreTests {
    @Test("Canonical JSON sorts keys deterministically without escaping slashes or UTF-8")
    func canonicalJSONSorting() throws {
        let value: JSONValue = .object([
            "z": .string("hello/world"),
            "a": .int(1),
            "m": .bool(true),
            "n": .null,
            "u": .string("заумь"),
        ])
        let s = try CanonicalJSON.serialize(value)
        #expect(s == #"{"a":1,"m":true,"n":null,"u":"заумь","z":"hello/world"}"#)
    }

    @Test("SomaObservationQueue maintains monotonic seq and prev_device_hash across restarts")
    func offlineChainPersistence() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("zaum-ios-test-\(UUID().uuidString)")
        let queueFile = dir.appendingPathComponent("soma-queue.json")
        defer { try? FileManager.default.removeItem(at: dir) }

        let key = Curve25519.Signing.PrivateKey()
        let signer = SomaSigner(privateKey: key)
        let queue1 = try SomaObservationQueue(deviceId: "iphone-test-1", signer: signer, fileURL: queueFile)

        let obs1 = try await queue1.appendObservation(
            recordedAt: Date(timeIntervalSince1970: 1_700_000_000),
            phoneState: PhoneState(motion: "stationary", charging: true, batteryPct: 80.0),
            couplingState: CouplingState(mode: .chargingDesk, pAttached: 0.2, signals: ["charging"]),
            personState: PersonState(status: .unobserved, locationConfidence: 0.3, unobservedSince: "2026-12-12T00:00:00Z"),
            worldState: WorldState(pressureHpa: 1013.25)
        )
        #expect(obs1.devicePubkeyPem.hasPrefix("-----BEGIN PUBLIC KEY-----\n"))
        #expect(obs1.observationHash.count == 64)

        // Recreate queue from disk and append seq=2
        let queue2 = try SomaObservationQueue(deviceId: "iphone-test-1", signer: signer, fileURL: queueFile)
        let obs2 = try await queue2.appendObservation(
            recordedAt: Date(timeIntervalSince1970: 1_700_000_060),
            phoneState: PhoneState(motion: "walking", charging: false, batteryPct: 79.0),
            couplingState: CouplingState(mode: .inHand, pAttached: 0.92, distanceM: 0.35, signals: ["foreground_ui"]),
            personState: PersonState(status: .observed, activity: "walking", locationConfidence: 0.85)
        )
        let snapBeforeAck = await queue2.snapshot()
        #expect(snapBeforeAck.lastSeq == 2)
        #expect(snapBeforeAck.pending.count == 2)

        if case .object(let dict) = obs2.observation {
            #expect(dict["seq"] == .int(2))
            #expect(dict["prev_device_hash"] == .string(obs1.observationHash))
        } else {
            Issue.record("Expected observation object")
        }

        try await queue2.acknowledgeSynced(count: 1)
        let queue3 = try SomaObservationQueue(deviceId: "iphone-test-1", signer: signer, fileURL: queueFile)
        let snapAfterAck = await queue3.snapshot()
        #expect(snapAfterAck.lastSeq == 2)
        #expect(snapAfterAck.lastHash == obs2.observationHash)
        #expect(snapAfterAck.pending.count == 1)
    }

    @Test("Decodes /v1/console snapshot and /ws/voice event contracts cleanly")
    func decodesConsoleAndVoiceContracts() throws {
        let consoleJSON = #"""
        {
          "network": {
            "nodes": [
              {
                "being": "prime",
                "inside": "@zaum-prime:zaum.local",
                "outside": "@zaum-outside-prime:zaum.local",
                "room": "!pair-prime:zaum.local",
                "indexer": "@memory:zaum.local",
                "state": "awake",
                "state_reason": "startup",
                "state_updated_at": "2026-12-12T06:00:00Z"
              }
            ],
            "edges": [{"from": "owner", "to": "prime", "kind": "control"}]
          },
          "spend": {
            "envelope": {"max_usd": "25.00", "spend_usd": "0.75"},
            "spend_24h_usd": "0.75",
            "projected_monthly_usd": "22.50"
          },
          "credentials": [
            {"name": "google-oauth", "provider": "google", "kind": "oauth2", "version": 1, "being": "gmail"}
          ],
          "pending_actions": [
            {
              "request_id": "req-1",
              "being": "gmail",
              "action": "gmail.send",
              "request_event_id": "$ev1",
              "arguments_json": {"to": "alice@example.com"}
            }
          ],
          "recent_receipts": [
            {"receipt_id": 7, "being": "gmail", "kind": "action", "matrix_event_id": "$mx1"}
          ],
          "witness": {
            "configured": true,
            "head": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "commit_count": 3,
            "latest_timestamp": "2026-12-12T06:00:00Z",
            "ots_status": "pending"
          },
          "face_url": "http://localhost:8090"
        }
        """#
        let snap = try JSONDecoder().decode(ConsoleSnapshot.self, from: Data(consoleJSON.utf8))
        #expect(snap.network.nodes.count == 1)
        #expect(snap.pendingActions.first?.action == "gmail.send")
        #expect(snap.witness.commitCount == 3)

        let voiceJSON = #"{"type":"greeting","text":"Hi, I'm your Zaum.","mode":"mock","greeting":"Hi, I'm your Zaum."}"#
        let ev = try JSONDecoder().decode(VoiceEvent.self, from: Data(voiceJSON.utf8))
        #expect(ev.type == "greeting")
        #expect(ev.mode == "mock")
    }

    @Test("VoiceFaceClient decodes greeting audio_b64 and delivers audio to transcript and onAssistantSpeech")
    @MainActor
    func greetingAudioPlaybackWiring() throws {
        let rawAudio = Data([0x49, 0x44, 0x33, 0x04, 0x00])
        let greetingJSON = """
        {"type":"greeting","text":"Welcome back.","mode":"elevenlabs","greeting":"Welcome back.","audio_b64":"\(rawAudio.base64EncodedString())","audio_mime":"audio/mpeg"}
        """
        let event = try JSONDecoder().decode(VoiceEvent.self, from: Data(greetingJSON.utf8))
        let client = VoiceFaceClient()
        var spokenText: String?
        var spokenAudio: Data?
        client.onAssistantSpeech = { text, audio in
            spokenText = text
            spokenAudio = audio
        }

        client.handleEvent(event)

        #expect(client.connectionState == .live(mode: "elevenlabs"))
        #expect(client.transcript.count == 1)
        #expect(client.transcript.first?.role == .zaum)
        #expect(client.transcript.first?.text == "Welcome back.")
        #expect(client.transcript.first?.audioData == rawAudio)
        #expect(spokenText == "Welcome back.")
        #expect(spokenAudio == rawAudio)
    }

    @Test("VoiceEvent decodes turn_wait and turn_ignore and VoiceFaceClient handles them cleanly")
    @MainActor
    func turnWaitAndTurnIgnoreHandling() throws {
        let waitJSON = #"{"type":"turn_wait","reason":"trailing_continuer","suggested_wait_ms":1500}"#
        let waitEvent = try JSONDecoder().decode(VoiceEvent.self, from: Data(waitJSON.utf8))
        #expect(waitEvent.type == "turn_wait")
        #expect(waitEvent.reason == "trailing_continuer")
        #expect(waitEvent.suggestedWaitMs == 1500)

        let ignoreJSON = #"{"type":"turn_ignore","reason":"filler_only"}"#
        let ignoreEvent = try JSONDecoder().decode(VoiceEvent.self, from: Data(ignoreJSON.utf8))
        #expect(ignoreEvent.type == "turn_ignore")
        #expect(ignoreEvent.reason == "filler_only")

        let client = VoiceFaceClient()
        var waitCallback: (String, Int)?
        var ignoreCallback: String?
        client.onTurnWait = { reason, ms in
            waitCallback = (reason, ms)
        }
        client.onTurnIgnore = { reason in
            ignoreCallback = reason
        }

        client.livePartialText = "I'm being told that"
        client.handleEvent(waitEvent)
        #expect(client.isAwaitingReply == false)
        #expect(client.livePartialText == "I'm being told that")
        #expect(client.lastTurnWaitReason == "trailing_continuer")
        #expect(client.lastSuggestedWaitMs == 1500)
        #expect(waitCallback?.0 == "trailing_continuer")
        #expect(waitCallback?.1 == 1500)

        client.handleEvent(ignoreEvent)
        #expect(client.isAwaitingReply == false)
        #expect(client.livePartialText.isEmpty)
        #expect(client.lastTurnWaitReason == nil)
        #expect(ignoreCallback == "filler_only")
    }

    @Test("VoiceFaceClient replaces pending sendAudio placeholder with user_text or removes when empty")
    @MainActor
    func sendAudioPendingBubbleReplacement() throws {
        let client = VoiceFaceClient()
        let placeholderID = client.beginPendingAudioPlaceholder()
        #expect(client.transcript.count == 1)
        #expect(client.transcript.first?.id == placeholderID)
        #expect(client.transcript.first?.text == "Transcribing…")
        #expect(client.isAwaitingReply == true)

        let replyJSON = #"{"type":"reply","user_text":"Check my calendar","text":"You have two meetings today."}"#
        let replyEvent = try JSONDecoder().decode(VoiceEvent.self, from: Data(replyJSON.utf8))
        client.handleEvent(replyEvent)

        #expect(client.isAwaitingReply == false)
        #expect(client.transcript.count == 2)
        #expect(client.transcript[0].id == placeholderID)
        #expect(client.transcript[0].role == .you)
        #expect(client.transcript[0].text == "Check my calendar")
        #expect(client.transcript[1].role == .zaum)
        #expect(client.transcript[1].text == "You have two meetings today.")

        // Empty user_text (e.g. silent audio ignored by Whisper) removes placeholder cleanly
        _ = client.beginPendingAudioPlaceholder()
        #expect(client.transcript.count == 3)
        let emptyReplyJSON = #"{"type":"reply","user_text":"","text":""}"#
        let emptyReply = try JSONDecoder().decode(VoiceEvent.self, from: Data(emptyReplyJSON.utf8))
        client.handleEvent(emptyReply)
        #expect(client.transcript.count == 2)
    }

    @Test("RadioState encodes platform-withheld signals as unavailable and round-trips through CanonicalJSON")
    @MainActor
    func radioStateCanonicalJSONAndCollectorDefaults() throws {
        let collector = SomaSensorCollector()
        let draft = collector.captureDraft(inForeground: true, now: Date(timeIntervalSince1970: 1_765_520_000))
        #expect(draft.radioState.cell == .unavailable)
        #expect(draft.radioState.wifi == .unavailable)
        #expect(draft.radioState.bluetooth == .unavailable)
        #expect(draft.radioState.satellite == .unavailable)

        let radio = RadioState(
            cell: .unavailable,
            wifi: .observed([["bssid_sha256": .string("a" + String(repeating: "0", count: 63)), "rssi_dbm": .int(-61)]]),
            bluetooth: .observed([]),
            satellite: .unavailable
        )
        let canon = try CanonicalJSON.serialize(radio.toJSONValue())
        #expect(
            canon == #"{"bluetooth":[],"cell":"unavailable","satellite":"unavailable","wifi":[{"bssid_sha256":"a000000000000000000000000000000000000000000000000000000000000000","rssi_dbm":-61}]}"#
        )

        let encoded = try JSONEncoder().encode(radio)
        let decoded = try JSONDecoder().decode(RadioState.self, from: encoded)
        #expect(decoded == radio)

        let badJSON = Data(#"{"cell":"absent","wifi":"unavailable","bluetooth":"unavailable","satellite":"unavailable"}"#.utf8)
        #expect(throws: DecodingError.self) {
            _ = try JSONDecoder().decode(RadioState.self, from: badJSON)
        }
    }

    @Test("Emits verifiable signed observation JSON fixture when ZAUM_EXPORT_SIGNED_FIXTURE is set")
    func emitsCrossLanguageSignedFixture() async throws {
        let key = Curve25519.Signing.PrivateKey()
        let signer = SomaSigner(privateKey: key)
        let queue = try SomaObservationQueue(deviceId: "iphone-cross-check", signer: signer)
        let signed = try await queue.appendObservation(
            recordedAt: Date(timeIntervalSince1970: 1_765_520_000),
            phoneState: PhoneState(lat: 37.7749, lon: -122.4194, motion: "walking", charging: false, batteryPct: 87.5, thermalBiasC: 0.0),
            couplingState: CouplingState(mode: .inHand, pAttached: 0.92, distanceM: 0.35, signals: ["foreground_ui"]),
            personState: PersonState(status: .observed, activity: "walking", locationConfidence: 0.85),
            worldState: WorldState(pressureHpa: 1014.2),
            radioState: RadioState(
                cell: .unavailable,
                wifi: .observed([["bssid_sha256": .string(String(repeating: "a", count: 64)), "rssi_dbm": .int(-61)]]),
                bluetooth: .observed([]),
                satellite: .unavailable
            )
        )
        let data = try JSONEncoder().encode(signed)
        #expect(data.count > 100)
        if let outPath = ProcessInfo.processInfo.environment["ZAUM_EXPORT_SIGNED_FIXTURE"] {
            try data.write(to: URL(fileURLWithPath: outPath))
        }
    }

    @Test("Live end-to-end smoke test against running Docker Compose ZAUM stack (when ZAUM_LIVE_* env is set)")
    @MainActor
    func liveComposeEndToEnd() async throws {
        let env = ProcessInfo.processInfo.environment
        guard let apiRaw = env["ZAUM_LIVE_API_URL"],
              let faceRaw = env["ZAUM_LIVE_FACE_URL"],
              let token = env["ZAUM_LIVE_OWNER_TOKEN"],
              !apiRaw.isEmpty, !faceRaw.isEmpty, !token.isEmpty
        else {
            return
        }

        let apiURL = try #require(URL(string: apiRaw))
        let faceURL = try #require(URL(string: faceRaw))
        let client = ZaumAPIClient(config: APIConfiguration(apiBaseURL: apiURL, faceBaseURL: faceURL, bearerToken: token))

        // 1. Health & Console
        let health = try await client.healthz()
        #expect(health.status == "alive")

        let console = try await client.fetchConsole()
        #expect(console.witness.configured)
        #expect(console.witness.commitCount >= 1)

        // 2. Chained hardware-signed soma observations + Witness anchoring + replay idempotency
        let deviceId = "ios-live-\(UUID().uuidString.prefix(8).lowercased())"
        let signer = try SomaSigner(keyStore: InMemoryDeviceKeyStore())
        let queue = try SomaObservationQueue(deviceId: deviceId, signer: signer)
        _ = try await queue.appendObservation(
            recordedAt: Date(timeIntervalSince1970: 1_765_520_100),
            phoneState: PhoneState(motion: "stationary", charging: true, batteryPct: 95.0, thermalBiasC: 0.0),
            couplingState: CouplingState(mode: .chargingDesk, pAttached: 0.15, signals: ["charging", "stationary"]),
            personState: PersonState(status: .unobserved, locationConfidence: 0.25, unobservedSince: "2026-12-12T06:15:00Z"),
            worldState: WorldState(pressureHpa: 1013.5)
        )
        _ = try await queue.appendObservation(
            recordedAt: Date(timeIntervalSince1970: 1_765_520_160),
            phoneState: PhoneState(motion: "walking", charging: false, batteryPct: 94.5, thermalBiasC: 0.0),
            couplingState: CouplingState(mode: .inHand, pAttached: 0.92, distanceM: 0.35, signals: ["foreground_ui"]),
            personState: PersonState(status: .observed, activity: "walking", locationConfidence: 0.85),
            worldState: WorldState(pressureHpa: 1013.4)
        )

        let batch = try #require(await queue.pendingBatch())
        let ingest = try await client.ingestSomaBatch(batch)
        #expect(ingest.accepted == 2)
        #expect(ingest.replayed == 0)
        #expect(!ingest.witnessCommits.isEmpty)
        #expect(ingest.witnessHead != nil)

        let replay = try await client.ingestSomaBatch(batch)
        #expect(replay.accepted == 0)
        #expect(replay.replayed == 2)

        let latest = try await client.fetchSomaState(deviceId: deviceId)
        #expect(latest.totalObservations == 2)
        #expect(latest.anchoredObservations == 2)

        // 3. Voice Face WebSocket speaks-first greeting + live turn
        let voice = VoiceFaceClient()
        voice.connect(faceBaseURL: faceURL)
        defer { voice.disconnect() }

        for _ in 0 ..< 100 {
            if !voice.transcript.isEmpty { break }
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        #expect(voice.transcript.first?.role == .zaum)

        try await voice.sendText("hello from ios live e2e")
        for _ in 0 ..< 100 {
            if voice.transcript.contains(where: { $0.role == .zaum && $0.text.contains("hello from ios live e2e") }) {
                break
            }
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        #expect(voice.transcript.contains(where: { $0.role == .zaum && $0.text.contains("hello from ios live e2e") }))
    }

    @Test("BrandConfig supports whitelabel JSON round-trip, presets, and hex RGB parsing")
    func brandConfigWhitelabelRoundTrip() throws {
        let defaultBrand = BrandConfig.zaumObsidian
        #expect(defaultBrand.identity.appName == "ZAUM")
        #expect(defaultBrand.identity.wordmark == "заумь")
        #expect(BrandConfig.builtInPresets.count >= 4)
        #expect(BrandConfig.preset(id: "corporate-slate")?.identity.markStyle == "monogram")

        var custom = BrandConfig.corporateSlate
        custom.identity.appName = "Acme AI"
        custom.identity.organizationName = "Acme Corp"
        custom.palette.accentHex = "#FF5500"
        let encoded = try JSONEncoder().encode(custom)
        let decoded = try BrandConfig.decode(from: encoded)
        #expect(decoded == custom)

        let rgb = try #require(BrandConfig.parseHexRGB("#FF5500"))
        #expect(abs(rgb.0 - 1.0) < 0.001)
        #expect(abs(rgb.1 - (85.0 / 255.0)) < 0.001)
        #expect(abs(rgb.2 - 0.0) < 0.001)
        #expect(BrandConfig.parseHexRGB("not-a-hex") == nil)
    }
}
