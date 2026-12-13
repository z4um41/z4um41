package org.z4um41.zaum.core

import java.time.Instant
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import kotlinx.serialization.KSerializer
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.encoding.Decoder
import kotlinx.serialization.encoding.Encoder
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

val ZaumJson: Json = Json {
    ignoreUnknownKeys = true
    encodeDefaults = true
}

object ZaumDateFormatter {
    private val formatter: DateTimeFormatter = DateTimeFormatter.ISO_INSTANT.withZone(ZoneOffset.UTC)

    fun isoUtcString(instant: Instant = Instant.now()): String = formatter.format(instant)
}

interface JsonElementConvertible {
    fun toJsonElement(): JsonElement
}

// --- Soma Models (api/soma.py) ---

@Serializable
data class PhoneState(
    val lat: Double? = null,
    val lon: Double? = null,
    @SerialName("altitude_m") val altitudeM: Double? = null,
    val motion: String? = null,
    val orientation: Map<String, Double>? = null,
    val charging: Boolean = false,
    @SerialName("battery_pct") val batteryPct: Double? = null,
    @SerialName("thermal_bias_c") val thermalBiasC: Double? = null,
) : JsonElementConvertible {
    override fun toJsonElement(): JsonObject {
        val map = linkedMapOf<String, JsonElement>(
            "charging" to JsonPrimitive(charging),
        )
        lat?.let { map["lat"] = CanonicalJSON.numberPrimitive(it) }
        lon?.let { map["lon"] = CanonicalJSON.numberPrimitive(it) }
        altitudeM?.let { map["altitude_m"] = CanonicalJSON.numberPrimitive(it) }
        motion?.let { map["motion"] = JsonPrimitive(it) }
        orientation?.let { orient ->
            map["orientation"] = JsonObject(orient.mapValues { (_, v) -> CanonicalJSON.numberPrimitive(v) })
        }
        batteryPct?.let { map["battery_pct"] = CanonicalJSON.numberPrimitive(it) }
        thermalBiasC?.let { map["thermal_bias_c"] = CanonicalJSON.numberPrimitive(it) }
        return JsonObject(map)
    }
}

@Serializable
enum class CouplingMode(val wireValue: String) {
    @SerialName("in_hand") IN_HAND("in_hand"),
    @SerialName("on_body") ON_BODY("on_body"),
    @SerialName("nearby_stationary") NEARBY_STATIONARY("nearby_stationary"),
    @SerialName("charging_desk") CHARGING_DESK("charging_desk"),
    @SerialName("separated") SEPARATED("separated"),
    @SerialName("unknown") UNKNOWN("unknown"),
}

@Serializable
data class CouplingState(
    val mode: CouplingMode,
    @SerialName("p_attached") val pAttached: Double,
    @SerialName("distance_m") val distanceM: Double? = null,
    val signals: List<String> = emptyList(),
) : JsonElementConvertible {
    override fun toJsonElement(): JsonObject {
        val map = linkedMapOf<String, JsonElement>(
            "mode" to JsonPrimitive(mode.wireValue),
            "p_attached" to CanonicalJSON.numberPrimitive(pAttached),
            "signals" to JsonArray(signals.map { JsonPrimitive(it) }),
        )
        distanceM?.let { map["distance_m"] = CanonicalJSON.numberPrimitive(it) }
        return JsonObject(map)
    }
}

@Serializable
enum class PersonStatus(val wireValue: String) {
    @SerialName("observed") OBSERVED("observed"),
    @SerialName("inferred") INFERRED("inferred"),
    @SerialName("unobserved") UNOBSERVED("unobserved"),
}

@Serializable
data class PersonState(
    val status: PersonStatus,
    val activity: String? = null,
    @SerialName("location_confidence") val locationConfidence: Double,
    @SerialName("unobserved_since") val unobservedSince: String? = null,
) : JsonElementConvertible {
    override fun toJsonElement(): JsonObject {
        val map = linkedMapOf<String, JsonElement>(
            "status" to JsonPrimitive(status.wireValue),
            "location_confidence" to CanonicalJSON.numberPrimitive(locationConfidence),
        )
        activity?.let { map["activity"] = JsonPrimitive(it) }
        unobservedSince?.let { map["unobserved_since"] = JsonPrimitive(it) }
        return JsonObject(map)
    }
}

@Serializable
data class WorldState(
    @SerialName("pressure_hpa") val pressureHpa: Double? = null,
    @SerialName("temp_c") val tempC: Double? = null,
    @SerialName("humidity_pct") val humidityPct: Double? = null,
    val lux: Double? = null,
    @SerialName("spl_db") val splDb: Double? = null,
    @SerialName("lidar_mesh_sha256") val lidarMeshSha256: String? = null,
) : JsonElementConvertible {
    override fun toJsonElement(): JsonObject {
        val map = linkedMapOf<String, JsonElement>()
        pressureHpa?.let { map["pressure_hpa"] = CanonicalJSON.numberPrimitive(it) }
        tempC?.let { map["temp_c"] = CanonicalJSON.numberPrimitive(it) }
        humidityPct?.let { map["humidity_pct"] = CanonicalJSON.numberPrimitive(it) }
        lux?.let { map["lux"] = CanonicalJSON.numberPrimitive(it) }
        splDb?.let { map["spl_db"] = CanonicalJSON.numberPrimitive(it) }
        lidarMeshSha256?.let { map["lidar_mesh_sha256"] = JsonPrimitive(it) }
        return JsonObject(map)
    }
}

@Serializable(with = RadioSignalSerializer::class)
sealed class RadioSignal : JsonElementConvertible {
    data object Unavailable : RadioSignal() {
        override fun toJsonElement(): JsonElement = JsonPrimitive("unavailable")
    }

    data class Observed(val readings: List<JsonObject>) : RadioSignal() {
        override fun toJsonElement(): JsonElement = JsonArray(readings)
    }

    data class Reading(val data: JsonObject) : RadioSignal() {
        override fun toJsonElement(): JsonElement = data
    }
}

object RadioSignalSerializer : KSerializer<RadioSignal> {
    override val descriptor: SerialDescriptor = JsonElement.serializer().descriptor

    override fun serialize(encoder: Encoder, value: RadioSignal) {
        encoder.encodeSerializableValue(JsonElement.serializer(), value.toJsonElement())
    }

    override fun deserialize(decoder: Decoder): RadioSignal {
        val elem = decoder.decodeSerializableValue(JsonElement.serializer())
        return when {
            elem is JsonPrimitive && elem.isString -> {
                if (elem.content == "unavailable") {
                    RadioSignal.Unavailable
                } else {
                    throw SerializationException("RadioSignal string must be \"unavailable\", got ${elem.content}")
                }
            }
            elem is JsonArray -> {
                val objects = elem.map { item ->
                    item as? JsonObject
                        ?: throw SerializationException("RadioSignal array elements must be JSON objects")
                }
                RadioSignal.Observed(objects)
            }
            elem is JsonObject -> RadioSignal.Reading(elem)
            else -> throw SerializationException("RadioSignal must be \"unavailable\", an array of objects, or an object")
        }
    }
}

@Serializable
data class RadioState(
    val cell: RadioSignal = RadioSignal.Unavailable,
    val wifi: RadioSignal = RadioSignal.Unavailable,
    val bluetooth: RadioSignal = RadioSignal.Unavailable,
    val satellite: RadioSignal = RadioSignal.Unavailable,
) : JsonElementConvertible {
    override fun toJsonElement(): JsonObject = JsonObject(
        linkedMapOf(
            "cell" to cell.toJsonElement(),
            "wifi" to wifi.toJsonElement(),
            "bluetooth" to bluetooth.toJsonElement(),
            "satellite" to satellite.toJsonElement(),
        ),
    )
}

@Serializable
data class SomaObservationWindow(
    @SerialName("device_id") val deviceId: String,
    val seq: Int,
    @SerialName("prev_device_hash") val prevDeviceHash: String? = null,
    @SerialName("recorded_at") val recordedAt: String,
    @SerialName("phone_state") val phoneState: PhoneState,
    @SerialName("coupling_state") val couplingState: CouplingState,
    @SerialName("person_state") val personState: PersonState,
    @SerialName("world_state") val worldState: WorldState = WorldState(),
    @SerialName("radio_state") val radioState: RadioState? = null,
) : JsonElementConvertible {
    override fun toJsonElement(): JsonObject {
        val map = linkedMapOf<String, JsonElement>(
            "device_id" to JsonPrimitive(deviceId),
            "seq" to JsonPrimitive(seq),
            "prev_device_hash" to (prevDeviceHash?.let { JsonPrimitive(it) } ?: JsonNull),
            "recorded_at" to JsonPrimitive(recordedAt),
            "phone_state" to phoneState.toJsonElement(),
            "coupling_state" to couplingState.toJsonElement(),
            "person_state" to personState.toJsonElement(),
            "world_state" to worldState.toJsonElement(),
        )
        radioState?.let { map["radio_state"] = it.toJsonElement() }
        return JsonObject(map)
    }
}

@Serializable
data class SignedSomaObservation(
    @SerialName("device_pubkey_pem") val devicePubkeyPem: String,
    val observation: JsonObject,
    @SerialName("observation_hash") val observationHash: String,
    @SerialName("device_signature_b64") val deviceSignatureB64: String,
) : JsonElementConvertible {
    override fun toJsonElement(): JsonObject = JsonObject(
        linkedMapOf(
            "device_pubkey_pem" to JsonPrimitive(devicePubkeyPem),
            "observation" to observation,
            "observation_hash" to JsonPrimitive(observationHash),
            "device_signature_b64" to JsonPrimitive(deviceSignatureB64),
        )
    )
}

@Serializable
data class SomaIngestBatch(
    val observations: List<SignedSomaObservation>,
) : JsonElementConvertible {
    override fun toJsonElement(): JsonObject = JsonObject(
        linkedMapOf(
            "observations" to JsonArray(observations.map { it.toJsonElement() }),
        )
    )
}

@Serializable
data class SomaIngestResponse(
    val accepted: Int,
    val replayed: Int,
    @SerialName("witness_commits") val witnessCommits: List<String> = emptyList(),
    @SerialName("witness_head") val witnessHead: String? = null,
)

@Serializable
data class SomaLatestResponse(
    val latest: JsonElement? = null,
    @SerialName("total_observations") val totalObservations: Int,
    @SerialName("anchored_observations") val anchoredObservations: Int,
)

// --- Owner Console & Custody Models (api/ui.py, api/custody.py) ---

@Serializable
data class HealthResponse(
    val status: String,
    val pipeline: String? = null,
)

@Serializable
data class ConsoleNetwork(
    val nodes: List<BeingNode>,
    val edges: List<NetworkEdge>,
)

@Serializable
data class BeingNode(
    val being: String,
    val inside: String,
    val outside: String,
    val room: String,
    val indexer: String,
    val state: String,
    @SerialName("state_reason") val stateReason: String? = null,
    @SerialName("state_updated_at") val stateUpdatedAt: String? = null,
)

@Serializable
data class NetworkEdge(
    val from: String,
    val to: String,
    val kind: String,
)

@Serializable
data class SpendSummary(
    val envelope: JsonElement? = null,
    @SerialName("spend_24h_usd") val spend24hUsd: String,
    @SerialName("projected_monthly_usd") val projectedMonthlyUsd: String,
)

@Serializable
data class CredentialMeta(
    val name: String,
    val provider: String,
    val kind: String,
    val version: Int,
    val being: String,
)

@Serializable
data class PendingAction(
    @SerialName("request_id") val requestId: String,
    val being: String,
    val action: String,
    @SerialName("request_event_id") val requestEventId: String,
    @SerialName("arguments_json") val argumentsJson: JsonElement? = null,
)

@Serializable
data class OutsideReceipt(
    @SerialName("receipt_id") val receiptId: Int? = null,
    val being: String,
    val kind: String,
    @SerialName("matrix_event_id") val matrixEventId: String,
)

@Serializable
data class WitnessSummary(
    val configured: Boolean,
    val head: String? = null,
    @SerialName("commit_count") val commitCount: Int,
    @SerialName("latest_timestamp") val latestTimestamp: String? = null,
    @SerialName("ots_status") val otsStatus: String,
)

@Serializable
data class ConsoleSnapshot(
    val network: ConsoleNetwork,
    val spend: SpendSummary,
    val credentials: List<CredentialMeta>,
    @SerialName("pending_actions") val pendingActions: List<PendingAction>,
    @SerialName("recent_receipts") val recentReceipts: List<OutsideReceipt>,
    val witness: WitnessSummary,
    @SerialName("face_url") val faceUrl: String? = null,
)

@Serializable
enum class ActionDecision(val wireValue: String) {
    @SerialName("allow") ALLOW("allow"),
    @SerialName("deny") DENY("deny"),
}

@Serializable
enum class OutsideSleepState(val wireValue: String) {
    @SerialName("awake") AWAKE("awake"),
    @SerialName("asleep") ASLEEP("asleep"),
}

// --- Voice Face WebSocket Models (outsides/face/app.py) ---

@Serializable
data class VoiceEvent(
    val type: String,
    val text: String? = null,
    @SerialName("user_text") val userText: String? = null,
    val greeting: String? = null,
    val mode: String? = null,
    @SerialName("audio_b64") val audioB64: String? = null,
    @SerialName("audio_mime") val audioMime: String? = null,
)
