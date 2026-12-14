import Foundation

public enum ZaumDateFormatter {
    public static func isoUTCString(from date: Date) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter.string(from: date)
    }
}

public protocol JSONValueConvertible {
    func toJSONValue() -> JSONValue
}

// MARK: - Soma Models (`api/soma.py`)

public struct PhoneState: Codable, Equatable, Sendable, JSONValueConvertible {
    public var lat: Double?
    public var lon: Double?
    public var altitudeM: Double?
    public var motion: String?
    public var orientation: [String: Double]?
    public var charging: Bool
    public var batteryPct: Double?
    public var thermalBiasC: Double?

    public enum CodingKeys: String, CodingKey {
        case lat
        case lon
        case altitudeM = "altitude_m"
        case motion
        case orientation
        case charging
        case batteryPct = "battery_pct"
        case thermalBiasC = "thermal_bias_c"
    }

    public init(
        lat: Double? = nil,
        lon: Double? = nil,
        altitudeM: Double? = nil,
        motion: String? = nil,
        orientation: [String: Double]? = nil,
        charging: Bool = false,
        batteryPct: Double? = nil,
        thermalBiasC: Double? = nil
    ) {
        self.lat = lat
        self.lon = lon
        self.altitudeM = altitudeM
        self.motion = motion
        self.orientation = orientation
        self.charging = charging
        self.batteryPct = batteryPct
        self.thermalBiasC = thermalBiasC
    }

    public func toJSONValue() -> JSONValue {
        var obj: [String: JSONValue] = ["charging": .bool(charging)]
        if let lat { obj["lat"] = .double(lat) }
        if let lon { obj["lon"] = .double(lon) }
        if let altitudeM { obj["altitude_m"] = .double(altitudeM) }
        if let motion { obj["motion"] = .string(motion) }
        if let orientation {
            obj["orientation"] = .object(orientation.mapValues { .double($0) })
        }
        if let batteryPct { obj["battery_pct"] = .double(batteryPct) }
        if let thermalBiasC { obj["thermal_bias_c"] = .double(thermalBiasC) }
        return .object(obj)
    }
}

public enum CouplingMode: String, Codable, Equatable, Sendable, CaseIterable {
    case inHand = "in_hand"
    case onBody = "on_body"
    case nearbyStationary = "nearby_stationary"
    case chargingDesk = "charging_desk"
    case separated
    case unknown
}

public struct CouplingState: Codable, Equatable, Sendable, JSONValueConvertible {
    public var mode: CouplingMode
    public var pAttached: Double
    public var distanceM: Double?
    public var signals: [String]

    public enum CodingKeys: String, CodingKey {
        case mode
        case pAttached = "p_attached"
        case distanceM = "distance_m"
        case signals
    }

    public init(
        mode: CouplingMode,
        pAttached: Double,
        distanceM: Double? = nil,
        signals: [String] = []
    ) {
        self.mode = mode
        self.pAttached = pAttached
        self.distanceM = distanceM
        self.signals = signals
    }

    public func toJSONValue() -> JSONValue {
        var obj: [String: JSONValue] = [
            "mode": .string(mode.rawValue),
            "p_attached": .double(pAttached),
            "signals": .array(signals.map { .string($0) }),
        ]
        if let distanceM { obj["distance_m"] = .double(distanceM) }
        return .object(obj)
    }
}

public enum PersonStatus: String, Codable, Equatable, Sendable, CaseIterable {
    case observed
    case inferred
    case unobserved
}

public struct PersonState: Codable, Equatable, Sendable, JSONValueConvertible {
    public var status: PersonStatus
    public var activity: String?
    public var locationConfidence: Double
    public var unobservedSince: String?

    public enum CodingKeys: String, CodingKey {
        case status
        case activity
        case locationConfidence = "location_confidence"
        case unobservedSince = "unobserved_since"
    }

    public init(
        status: PersonStatus,
        activity: String? = nil,
        locationConfidence: Double,
        unobservedSince: String? = nil
    ) {
        self.status = status
        self.activity = activity
        self.locationConfidence = locationConfidence
        self.unobservedSince = unobservedSince
    }

    public func toJSONValue() -> JSONValue {
        var obj: [String: JSONValue] = [
            "status": .string(status.rawValue),
            "location_confidence": .double(locationConfidence),
        ]
        if let activity { obj["activity"] = .string(activity) }
        if let unobservedSince { obj["unobserved_since"] = .string(unobservedSince) }
        return .object(obj)
    }
}

public struct WorldState: Codable, Equatable, Sendable, JSONValueConvertible {
    public var pressureHpa: Double?
    public var tempC: Double?
    public var humidityPct: Double?
    public var lux: Double?
    public var splDb: Double?
    public var lidarMeshSha256: String?

    public enum CodingKeys: String, CodingKey {
        case pressureHpa = "pressure_hpa"
        case tempC = "temp_c"
        case humidityPct = "humidity_pct"
        case lux
        case splDb = "spl_db"
        case lidarMeshSha256 = "lidar_mesh_sha256"
    }

    public init(
        pressureHpa: Double? = nil,
        tempC: Double? = nil,
        humidityPct: Double? = nil,
        lux: Double? = nil,
        splDb: Double? = nil,
        lidarMeshSha256: String? = nil
    ) {
        self.pressureHpa = pressureHpa
        self.tempC = tempC
        self.humidityPct = humidityPct
        self.lux = lux
        self.splDb = splDb
        self.lidarMeshSha256 = lidarMeshSha256
    }

    public func toJSONValue() -> JSONValue {
        var obj: [String: JSONValue] = [:]
        if let pressureHpa { obj["pressure_hpa"] = .double(pressureHpa) }
        if let tempC { obj["temp_c"] = .double(tempC) }
        if let humidityPct { obj["humidity_pct"] = .double(humidityPct) }
        if let lux { obj["lux"] = .double(lux) }
        if let splDb { obj["spl_db"] = .double(splDb) }
        if let lidarMeshSha256 { obj["lidar_mesh_sha256"] = .string(lidarMeshSha256) }
        return .object(obj)
    }
}

public enum RadioSignal: Codable, Equatable, Sendable, JSONValueConvertible {
    case unavailable
    case observed([[String: JSONValue]])
    case reading([String: JSONValue])

    public init(from decoder: any Decoder) throws {
        let container = try decoder.singleValueContainer()
        if let s = try? container.decode(String.self) {
            guard s == "unavailable" else {
                throw DecodingError.dataCorruptedError(
                    in: container,
                    debugDescription: "RadioSignal string must be \"unavailable\", got \(s)"
                )
            }
            self = .unavailable
        } else if let arr = try? container.decode([[String: JSONValue]].self) {
            self = .observed(arr)
        } else if let dict = try? container.decode([String: JSONValue].self) {
            self = .reading(dict)
        } else {
            throw DecodingError.dataCorruptedError(
                in: container,
                debugDescription: "RadioSignal must be \"unavailable\", an array of objects, or an object"
            )
        }
    }

    public func encode(to encoder: any Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .unavailable:
            try container.encode("unavailable")
        case .observed(let items):
            try container.encode(items)
        case .reading(let dict):
            try container.encode(dict)
        }
    }

    public func toJSONValue() -> JSONValue {
        switch self {
        case .unavailable:
            return .string("unavailable")
        case .observed(let items):
            return .array(items.map { .object($0) })
        case .reading(let dict):
            return .object(dict)
        }
    }
}

public struct RadioState: Codable, Equatable, Sendable, JSONValueConvertible {
    public var cell: RadioSignal
    public var wifi: RadioSignal
    public var bluetooth: RadioSignal
    public var satellite: RadioSignal

    public init(
        cell: RadioSignal = .unavailable,
        wifi: RadioSignal = .unavailable,
        bluetooth: RadioSignal = .unavailable,
        satellite: RadioSignal = .unavailable
    ) {
        self.cell = cell
        self.wifi = wifi
        self.bluetooth = bluetooth
        self.satellite = satellite
    }

    public func toJSONValue() -> JSONValue {
        .object([
            "cell": cell.toJSONValue(),
            "wifi": wifi.toJSONValue(),
            "bluetooth": bluetooth.toJSONValue(),
            "satellite": satellite.toJSONValue(),
        ])
    }
}

public struct SomaObservationWindow: Codable, Equatable, Sendable, JSONValueConvertible {
    public var deviceId: String
    public var seq: Int
    public var prevDeviceHash: String?
    public var recordedAt: String
    public var phoneState: PhoneState
    public var couplingState: CouplingState
    public var personState: PersonState
    public var worldState: WorldState
    public var radioState: RadioState?

    public enum CodingKeys: String, CodingKey {
        case deviceId = "device_id"
        case seq
        case prevDeviceHash = "prev_device_hash"
        case recordedAt = "recorded_at"
        case phoneState = "phone_state"
        case couplingState = "coupling_state"
        case personState = "person_state"
        case worldState = "world_state"
        case radioState = "radio_state"
    }

    public init(
        deviceId: String,
        seq: Int,
        prevDeviceHash: String?,
        recordedAt: String,
        phoneState: PhoneState,
        couplingState: CouplingState,
        personState: PersonState,
        worldState: WorldState = WorldState(),
        radioState: RadioState? = nil
    ) {
        self.deviceId = deviceId
        self.seq = seq
        self.prevDeviceHash = prevDeviceHash
        self.recordedAt = recordedAt
        self.phoneState = phoneState
        self.couplingState = couplingState
        self.personState = personState
        self.worldState = worldState
        self.radioState = radioState
    }

    public func toJSONValue() -> JSONValue {
        var obj: [String: JSONValue] = [
            "device_id": .string(deviceId),
            "seq": .int(seq),
            "prev_device_hash": prevDeviceHash.map { .string($0) } ?? .null,
            "recorded_at": .string(recordedAt),
            "phone_state": phoneState.toJSONValue(),
            "coupling_state": couplingState.toJSONValue(),
            "person_state": personState.toJSONValue(),
            "world_state": worldState.toJSONValue(),
        ]
        if let radioState {
            obj["radio_state"] = radioState.toJSONValue()
        }
        return .object(obj)
    }
}

public struct SignedSomaObservation: Codable, Equatable, Sendable, JSONValueConvertible {
    public var devicePubkeyPem: String
    public var observation: JSONValue
    public var observationHash: String
    public var deviceSignatureB64: String

    public enum CodingKeys: String, CodingKey {
        case devicePubkeyPem = "device_pubkey_pem"
        case observation
        case observationHash = "observation_hash"
        case deviceSignatureB64 = "device_signature_b64"
    }

    public init(
        devicePubkeyPem: String,
        observation: JSONValue,
        observationHash: String,
        deviceSignatureB64: String
    ) {
        self.devicePubkeyPem = devicePubkeyPem
        self.observation = observation
        self.observationHash = observationHash
        self.deviceSignatureB64 = deviceSignatureB64
    }

    public func toJSONValue() -> JSONValue {
        .object([
            "device_pubkey_pem": .string(devicePubkeyPem),
            "observation": observation,
            "observation_hash": .string(observationHash),
            "device_signature_b64": .string(deviceSignatureB64),
        ])
    }
}

public struct SomaIngestBatch: Codable, Equatable, Sendable, JSONValueConvertible {
    public var observations: [SignedSomaObservation]

    public init(observations: [SignedSomaObservation]) {
        self.observations = observations
    }

    public func toJSONValue() -> JSONValue {
        .object([
            "observations": .array(observations.map { $0.toJSONValue() }),
        ])
    }
}

public struct SomaIngestResponse: Codable, Equatable, Sendable {
    public var accepted: Int
    public var replayed: Int
    public var witnessCommits: [String]
    public var witnessHead: String?

    public enum CodingKeys: String, CodingKey {
        case accepted
        case replayed
        case witnessCommits = "witness_commits"
        case witnessHead = "witness_head"
    }
}

public struct SomaLatestResponse: Codable, Equatable, Sendable {
    public var latest: JSONValue?
    public var totalObservations: Int
    public var anchoredObservations: Int

    public enum CodingKeys: String, CodingKey {
        case latest
        case totalObservations = "total_observations"
        case anchoredObservations = "anchored_observations"
    }
}

// MARK: - Owner Console & Custody Models (`api/ui.py`, `api/custody.py`)

public struct HealthResponse: Codable, Equatable, Sendable {
    public var status: String
}

public struct ConsoleNetwork: Codable, Equatable, Sendable {
    public var nodes: [BeingNode]
    public var edges: [NetworkEdge]
}

public struct BeingNode: Codable, Equatable, Sendable, Identifiable {
    public var being: String
    public var inside: String
    public var outside: String
    public var room: String
    public var indexer: String
    public var state: String
    public var stateReason: String?
    public var stateUpdatedAt: String?

    public var id: String { being }

    public enum CodingKeys: String, CodingKey {
        case being, inside, outside, room, indexer, state
        case stateReason = "state_reason"
        case stateUpdatedAt = "state_updated_at"
    }
}

public struct NetworkEdge: Codable, Equatable, Sendable {
    public var from: String
    public var to: String
    public var kind: String
}

public struct SpendSummary: Codable, Equatable, Sendable {
    public var envelope: JSONValue?
    public var spend24hUsd: String
    public var projectedMonthlyUsd: String

    public enum CodingKeys: String, CodingKey {
        case envelope
        case spend24hUsd = "spend_24h_usd"
        case projectedMonthlyUsd = "projected_monthly_usd"
    }
}

public struct CredentialMeta: Codable, Equatable, Sendable, Identifiable {
    public var name: String
    public var provider: String
    public var kind: String
    public var version: Int
    public var being: String

    public var id: String { "\(being):\(name)" }
}

public struct PendingAction: Codable, Equatable, Sendable, Identifiable {
    public var requestId: String
    public var being: String
    public var action: String
    public var requestEventId: String
    public var argumentsJson: JSONValue?

    public var id: String { requestId }

    public enum CodingKeys: String, CodingKey {
        case requestId = "request_id"
        case being
        case action
        case requestEventId = "request_event_id"
        case argumentsJson = "arguments_json"
    }
}

public struct OutsideReceipt: Codable, Equatable, Sendable, Identifiable {
    public var receiptId: Int?
    public var being: String
    public var kind: String
    public var matrixEventId: String

    public var id: String { "\(receiptId ?? 0)-\(matrixEventId)" }

    public enum CodingKeys: String, CodingKey {
        case receiptId = "receipt_id"
        case being
        case kind
        case matrixEventId = "matrix_event_id"
    }
}

public struct WitnessSummary: Codable, Equatable, Sendable {
    public var configured: Bool
    public var head: String?
    public var commitCount: Int
    public var latestTimestamp: String?
    public var otsStatus: String

    public enum CodingKeys: String, CodingKey {
        case configured
        case head
        case commitCount = "commit_count"
        case latestTimestamp = "latest_timestamp"
        case otsStatus = "ots_status"
    }
}

public struct ConnectorSummary: Codable, Equatable, Sendable, Identifiable {
    public var id: String
    public var name: String
    public var description: String
    public var kind: String
    public var configured: Bool
    public var missingEnv: [String]?
    public var connected: Bool
    public var version: Int?
    public var updatedAt: String?

    public enum CodingKeys: String, CodingKey {
        case id
        case name
        case description
        case kind
        case configured
        case missingEnv = "missing_env"
        case connected
        case version
        case updatedAt = "updated_at"
    }
}

public struct ConnectorConnectResponse: Codable, Equatable, Sendable {
    public var connectorId: String
    public var authorizeUrl: String
    public var callbackUrl: String

    public enum CodingKeys: String, CodingKey {
        case connectorId = "connector_id"
        case authorizeUrl = "authorize_url"
        case callbackUrl = "callback_url"
    }
}

public struct ConnectorDisconnectResponse: Codable, Equatable, Sendable {
    public var connectorId: String
    public var disconnected: Bool

    public enum CodingKeys: String, CodingKey {
        case connectorId = "connector_id"
        case disconnected
    }
}

public struct ConsoleSnapshot: Codable, Equatable, Sendable {
    public var network: ConsoleNetwork
    public var spend: SpendSummary
    public var credentials: [CredentialMeta]
    public var connectors: [ConnectorSummary]?
    public var pendingActions: [PendingAction]
    public var recentReceipts: [OutsideReceipt]
    public var witness: WitnessSummary
    public var faceUrl: String?

    public enum CodingKeys: String, CodingKey {
        case network
        case spend
        case credentials
        case connectors
        case pendingActions = "pending_actions"
        case recentReceipts = "recent_receipts"
        case witness
        case faceUrl = "face_url"
    }
}

public enum ActionDecision: String, Codable, Sendable {
    case allow
    case deny
}

public enum OutsideSleepState: String, Codable, Sendable {
    case awake
    case asleep
}

// MARK: - Voice Face WebSocket Models (`outsides/face/app.py`)

public struct VoiceHistoryItem: Codable, Equatable, Sendable {
    public var role: String
    public var text: String
    public var timestamp: String?

    public init(role: String, text: String, timestamp: String? = nil) {
        self.role = role
        self.text = text
        self.timestamp = timestamp
    }
}

public struct VoiceEvent: Codable, Equatable, Sendable {
    public var type: String
    public var text: String?
    public var userText: String?
    public var greeting: String?
    public var mode: String?
    public var audioB64: String?
    public var audioMime: String?
    public var reason: String?
    public var suggestedWaitMs: Int?
    public var silent: Bool?
    public var scope: String?
    public var history: [VoiceHistoryItem]?

    public enum CodingKeys: String, CodingKey {
        case type
        case text
        case userText = "user_text"
        case greeting
        case mode
        case audioB64 = "audio_b64"
        case audioMime = "audio_mime"
        case reason
        case suggestedWaitMs = "suggested_wait_ms"
        case silent
        case scope
        case history
    }
}
