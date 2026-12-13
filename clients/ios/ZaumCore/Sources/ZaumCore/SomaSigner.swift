import CryptoKit
import Foundation
#if canImport(Security)
import Security
#endif

public protocol DeviceKeyStore: Sendable {
    func loadOrCreatePrivateKey() throws -> Curve25519.Signing.PrivateKey
}

public final class InMemoryDeviceKeyStore: DeviceKeyStore, @unchecked Sendable {
    private let lock = NSLock()
    private var key: Curve25519.Signing.PrivateKey?

    public init(initialKey: Curve25519.Signing.PrivateKey? = nil) {
        self.key = initialKey
    }

    public func loadOrCreatePrivateKey() throws -> Curve25519.Signing.PrivateKey {
        lock.lock()
        defer { lock.unlock() }
        if let key {
            return key
        }
        let created = Curve25519.Signing.PrivateKey()
        key = created
        return created
    }
}

#if canImport(Security)
public final class KeychainDeviceKeyStore: DeviceKeyStore, @unchecked Sendable {
    private let service: String
    private let account: String

    public init(service: String = "org.z4um41.zaum.soma", account: String = "device-ed25519") {
        self.service = service
        self.account = account
    }

    public func loadOrCreatePrivateKey() throws -> Curve25519.Signing.PrivateKey {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        if status == errSecSuccess, let data = item as? Data {
            return try Curve25519.Signing.PrivateKey(rawRepresentation: data)
        }
        if status != errSecItemNotFound {
            throw NSError(domain: NSOSStatusErrorDomain, code: Int(status))
        }

        let created = Curve25519.Signing.PrivateKey()
        let addQuery: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
            kSecValueData as String: created.rawRepresentation,
        ]
        let addStatus = SecItemAdd(addQuery as CFDictionary, nil)
        guard addStatus == errSecSuccess else {
            throw NSError(domain: NSOSStatusErrorDomain, code: Int(addStatus))
        }
        return created
    }
}
#endif

public enum Ed25519PEM {
    /// ASN.1 SubjectPublicKeyInfo prefix for raw 32-byte Ed25519 public keys (RFC 8410).
    private static let spkiPrefix: [UInt8] = [
        0x30, 0x2A,
        0x30, 0x05, 0x06, 0x03, 0x2B, 0x65, 0x70,
        0x03, 0x21, 0x00,
    ]

    public static func encodePublicKey(_ publicKey: Curve25519.Signing.PublicKey) -> String {
        let der = Data(spkiPrefix) + publicKey.rawRepresentation
        let b64 = der.base64EncodedString()
        var lines: [String] = []
        var idx = b64.startIndex
        while idx < b64.endIndex {
            let next = b64.index(idx, offsetBy: 64, limitedBy: b64.endIndex) ?? b64.endIndex
            lines.append(String(b64[idx..<next]))
            idx = next
        }
        return "-----BEGIN PUBLIC KEY-----\n" + lines.joined(separator: "\n") + "\n-----END PUBLIC KEY-----\n"
    }
}

public struct SomaSigner: Sendable {
    private let privateKey: Curve25519.Signing.PrivateKey
    public let publicKeyPEM: String

    public init(keyStore: any DeviceKeyStore = InMemoryDeviceKeyStore()) throws {
        self.privateKey = try keyStore.loadOrCreatePrivateKey()
        self.publicKeyPEM = Ed25519PEM.encodePublicKey(privateKey.publicKey)
    }

    public init(privateKey: Curve25519.Signing.PrivateKey) {
        self.privateKey = privateKey
        self.publicKeyPEM = Ed25519PEM.encodePublicKey(privateKey.publicKey)
    }

    public func signObservation(_ window: SomaObservationWindow) throws -> SignedSomaObservation {
        let obsValue = window.toJSONValue()
        let canonBytes = try CanonicalJSON.serializeData(obsValue)
        let obsHash = CanonicalJSON.sha256Hex(canonBytes)
        let signature = try privateKey.signature(for: canonBytes)
        return SignedSomaObservation(
            devicePubkeyPem: publicKeyPEM,
            observation: obsValue,
            observationHash: obsHash,
            deviceSignatureB64: Data(signature).base64EncodedString()
        )
    }
}

public struct SomaChainState: Codable, Equatable, Sendable {
    public var lastSeq: Int
    public var lastHash: String?
    public var pending: [SignedSomaObservation]

    public init(lastSeq: Int = 0, lastHash: String? = nil, pending: [SignedSomaObservation] = []) {
        self.lastSeq = lastSeq
        self.lastHash = lastHash
        self.pending = pending
    }
}

/// Persistent offline chain & queue ensuring monotonic `seq` and `prev_device_hash` continuity across app restarts.
public actor SomaObservationQueue {
    private let fileURL: URL?
    private let deviceId: String
    private let signer: SomaSigner
    private var state: SomaChainState

    public init(deviceId: String, signer: SomaSigner, fileURL: URL? = nil) throws {
        self.deviceId = deviceId
        self.signer = signer
        self.fileURL = fileURL
        if let fileURL, FileManager.default.fileExists(atPath: fileURL.path) {
            let data = try Data(contentsOf: fileURL)
            self.state = try JSONDecoder().decode(SomaChainState.self, from: data)
        } else {
            self.state = SomaChainState()
        }
    }

    public func snapshot() -> SomaChainState {
        state
    }

    @discardableResult
    public func appendObservation(
        recordedAt: Date = Date(),
        phoneState: PhoneState,
        couplingState: CouplingState,
        personState: PersonState,
        worldState: WorldState = WorldState(),
        radioState: RadioState? = nil
    ) throws -> SignedSomaObservation {
        let nextSeq = state.lastSeq + 1
        let window = SomaObservationWindow(
            deviceId: deviceId,
            seq: nextSeq,
            prevDeviceHash: state.lastHash,
            recordedAt: ZaumDateFormatter.isoUTCString(from: recordedAt),
            phoneState: phoneState,
            couplingState: couplingState,
            personState: personState,
            worldState: worldState,
            radioState: radioState
        )
        let signed = try signer.signObservation(window)
        state.lastSeq = nextSeq
        state.lastHash = signed.observationHash
        state.pending.append(signed)
        try persist()
        return signed
    }

    public func pendingBatch(maxCount: Int = 256) -> SomaIngestBatch? {
        guard !state.pending.isEmpty else { return nil }
        return SomaIngestBatch(observations: Array(state.pending.prefix(maxCount)))
    }

    public func acknowledgeSynced(count: Int) throws {
        guard count > 0 else { return }
        let removeCount = min(count, state.pending.count)
        state.pending.removeFirst(removeCount)
        try persist()
    }

    private func persist() throws {
        guard let fileURL else { return }
        let dir = fileURL.deletingLastPathComponent()
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let data = try JSONEncoder().encode(state)
        try data.write(to: fileURL, options: [.atomic])
    }
}
