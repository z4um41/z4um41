package org.z4um41.zaum.core

import java.io.File
import java.nio.file.Files
import java.time.Instant
import java.util.Base64
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNotNull
import org.junit.jupiter.api.Assertions.assertThrows
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

class ZaumCoreTest {
    @Test
    fun canonicalJsonSortsKeysWithoutEscapingSlashesOrUtf8() {
        val obj = JsonObject(
            mapOf(
                "z" to JsonPrimitive("hello/world"),
                "a" to JsonPrimitive(1),
                "m" to JsonPrimitive(true),
                "n" to JsonNull,
                "u" to JsonPrimitive("заумь"),
                "w" to CanonicalJSON.numberPrimitive(80.0),
                "f" to CanonicalJSON.numberPrimitive(87.5),
            ),
        )
        val serialized = CanonicalJSON.serialize(obj)
        assertEquals(
            """{"a":1,"f":87.5,"m":true,"n":null,"u":"заумь","w":80,"z":"hello/world"}""",
            serialized,
        )
    }

    @Test
    fun canonicalJsonRejectsNonFiniteFloats() {
        assertThrows(CanonicalJSONException::class.java) {
            CanonicalJSON.numberPrimitive(Double.NaN)
        }
        assertThrows(CanonicalJSONException::class.java) {
            CanonicalJSON.numberPrimitive(Double.POSITIVE_INFINITY)
        }
    }

    @Test
    fun somaObservationQueueMaintainsChainAndPersistsAcrossRestarts() {
        val dir = Files.createTempDirectory("zaum-android-test-").toFile()
        val queueFile = File(dir, "soma-queue.json")
        try {
            val signer = SomaSigner(InMemoryDeviceKeyStore())
            val queue1 = SomaObservationQueue(deviceId = "android-test-1", signer = signer, file = queueFile)

            val obs1 = queue1.appendObservation(
                recordedAt = Instant.ofEpochSecond(1_700_000_000L),
                phoneState = PhoneState(motion = "stationary", charging = true, batteryPct = 80.0),
                couplingState = CouplingState(
                    mode = CouplingMode.CHARGING_DESK,
                    pAttached = 0.2,
                    signals = listOf("charging"),
                ),
                personState = PersonState(
                    status = PersonStatus.UNOBSERVED,
                    locationConfidence = 0.3,
                    unobservedSince = "2026-12-12T00:00:00Z",
                ),
                worldState = WorldState(pressureHpa = 1013.25),
            )
            assertTrue(obs1.devicePubkeyPem.startsWith("-----BEGIN PUBLIC KEY-----\n"))
            assertEquals(64, obs1.observationHash.length)
            assertTrue(signer.verifyLocal(obs1))

            // Reload from disk and append seq=2
            val queue2 = SomaObservationQueue(deviceId = "android-test-1", signer = signer, file = queueFile)
            val obs2 = queue2.appendObservation(
                recordedAt = Instant.ofEpochSecond(1_700_000_060L),
                phoneState = PhoneState(motion = "walking", charging = false, batteryPct = 79.0),
                couplingState = CouplingState(
                    mode = CouplingMode.IN_HAND,
                    pAttached = 0.92,
                    distanceM = 0.35,
                    signals = listOf("foreground_ui"),
                ),
                personState = PersonState(
                    status = PersonStatus.OBSERVED,
                    activity = "walking",
                    locationConfidence = 0.85,
                ),
            )
            val snapBeforeAck = queue2.snapshot()
            assertEquals(2, snapBeforeAck.lastSeq)
            assertEquals(2, snapBeforeAck.pending.size)
            assertEquals(2, obs2.observation["seq"]?.jsonPrimitive?.int)
            assertEquals(obs1.observationHash, obs2.observation["prev_device_hash"]?.jsonPrimitive?.content)
            assertTrue(signer.verifyLocal(obs2))

            queue2.acknowledgeSynced(1)
            val queue3 = SomaObservationQueue(deviceId = "android-test-1", signer = signer, file = queueFile)
            val snapAfterAck = queue3.snapshot()
            assertEquals(2, snapAfterAck.lastSeq)
            assertEquals(obs2.observationHash, snapAfterAck.lastHash)
            assertEquals(1, snapAfterAck.pending.size)
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun decodesConsoleAndVoiceContractsIncludingAudioPayloads() {
        val consoleJson = """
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
                  "request_event_id": "${'$'}ev1",
                  "arguments_json": {"to": "alice@example.com"}
                }
              ],
              "recent_receipts": [
                {"receipt_id": 7, "being": "gmail", "kind": "action", "matrix_event_id": "${'$'}mx1"}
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
        """.trimIndent()

        val snap = ZaumJson.decodeFromString(ConsoleSnapshot.serializer(), consoleJson)
        assertEquals(1, snap.network.nodes.size)
        assertEquals("gmail.send", snap.pendingActions.first().action)
        assertEquals(3, snap.witness.commitCount)

        val voiceClient = VoiceFaceClient()
        val sampleMp3 = Base64.getEncoder().encodeToString(byteArrayOf(0x49, 0x44, 0x33, 0x03))
        val sampleWav = Base64.getEncoder().encodeToString("RIFF".toByteArray(Charsets.US_ASCII))

        voiceClient.handleRawMessage(
            """{"type":"greeting","text":"Hi, I'm your Zaum.","mode":"mock","greeting":"Hi, I'm your Zaum."}""",
        )
        voiceClient.handleRawMessage(
            """{"type":"reply","user_text":"hello","text":"ElevenLabs voice","audio_b64":"$sampleMp3","audio_mime":"audio/mpeg"}""",
        )
        voiceClient.handleRawMessage(
            """{"type":"reply","user_text":"ping","text":"Mock wav voice","audio_b64":"$sampleWav","audio_mime":"audio/wav"}""",
        )
        voiceClient.handleRawMessage("""{"type":"clear"}""")

        assertEquals(VoiceConnectionState.Live("mock"), voiceClient.connectionState.value)
        val items = voiceClient.transcript.value
        assertEquals(4, items.size)
        assertEquals("audio/mpeg", items[1].audioMime)
        assertNotNull(items[1].audioData)
        assertEquals("audio/wav", items[2].audioMime)
        assertNotNull(items[2].audioData)
        assertEquals(VoiceTranscriptItem.Role.SYSTEM, items[3].role)

        assertEquals("ws://10.0.2.2:8090/ws/voice", VoiceFaceClient.webSocketUrl("http://10.0.2.2:8090/"))
        assertEquals("wss://face.example.org/ws/voice", VoiceFaceClient.webSocketUrl("https://face.example.org"))
    }

    @Test
    fun radioStateEncodesUnavailableAndObservedSignalsCanonically() {
        val radio = RadioState(
            cell = RadioSignal.Unavailable,
            wifi = RadioSignal.Observed(
                listOf(
                    JsonObject(
                        mapOf(
                            "bssid_sha256" to JsonPrimitive("a".repeat(64)),
                            "rssi_dbm" to JsonPrimitive(-61),
                        ),
                    ),
                ),
            ),
            bluetooth = RadioSignal.Observed(emptyList()),
            satellite = RadioSignal.Unavailable,
        )
        val canon = CanonicalJSON.serialize(radio.toJsonElement())
        assertEquals(
            """{"bluetooth":[],"cell":"unavailable","satellite":"unavailable","wifi":[{"bssid_sha256":"${"a".repeat(64)}","rssi_dbm":-61}]}""",
            canon,
        )
        val encoded = ZaumJson.encodeToString(RadioState.serializer(), radio)
        val decoded = ZaumJson.decodeFromString(RadioState.serializer(), encoded)
        assertEquals(radio, decoded)

        assertThrows(kotlinx.serialization.SerializationException::class.java) {
            ZaumJson.decodeFromString(
                RadioState.serializer(),
                """{"cell":"absent","wifi":"unavailable","bluetooth":"unavailable","satellite":"unavailable"}""",
            )
        }
    }

    @Test
    fun emitsVerifiableSignedObservationFixtureWhenEnvSet() {
        val signer = SomaSigner(InMemoryDeviceKeyStore())
        val queue = SomaObservationQueue(deviceId = "android-cross-check", signer = signer)
        val signed = queue.appendObservation(
            recordedAt = Instant.ofEpochSecond(1_765_520_000L),
            phoneState = PhoneState(
                lat = 37.7749,
                lon = -122.4194,
                motion = "walking",
                charging = false,
                batteryPct = 87.5,
                thermalBiasC = 0.0,
            ),
            couplingState = CouplingState(
                mode = CouplingMode.IN_HAND,
                pAttached = 0.92,
                distanceM = 0.35,
                signals = listOf("foreground_ui"),
            ),
            personState = PersonState(
                status = PersonStatus.OBSERVED,
                activity = "walking",
                locationConfidence = 0.85,
            ),
            worldState = WorldState(pressureHpa = 1014.2),
            radioState = RadioState(
                cell = RadioSignal.Observed(
                    listOf(
                        JsonObject(
                            mapOf(
                                "mcc" to JsonPrimitive(310),
                                "mnc" to JsonPrimitive(410),
                                "rssi_dbm" to JsonPrimitive(-85),
                            ),
                        ),
                    ),
                ),
                wifi = RadioSignal.Observed(
                    listOf(
                        JsonObject(
                            mapOf(
                                "bssid_sha256" to JsonPrimitive("b".repeat(64)),
                                "rssi_dbm" to JsonPrimitive(-58),
                            ),
                        ),
                    ),
                ),
                bluetooth = RadioSignal.Observed(emptyList()),
                satellite = RadioSignal.Unavailable,
            ),
        )
        assertTrue(signer.verifyLocal(signed))
        val encoded = CanonicalJSON.serialize(signed.toJsonElement())
        assertTrue(encoded.length > 100)
        val outPath = System.getenv("ZAUM_EXPORT_SIGNED_FIXTURE")
        if (!outPath.isNullOrBlank()) {
            File(outPath).writeText(encoded, Charsets.UTF_8)
        }
    }
}
