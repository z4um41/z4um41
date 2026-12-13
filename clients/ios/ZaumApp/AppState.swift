import AVFoundation
import Foundation
import Observation
import Security
import ZaumCore

enum OwnerTokenStore {
    private static let service = "org.z4um41.zaum.owner"
    private static let account = "bearer-token"

    static func load() -> String {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var item: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess,
              let data = item as? Data,
              let str = String(data: data, encoding: .utf8)
        else {
            return ""
        }
        return str
    }

    static func save(_ token: String) {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
        guard !token.isEmpty, let data = token.data(using: .utf8) else { return }
        var add = query
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        add[kSecValueData as String] = data
        SecItemAdd(add as CFDictionary, nil)
    }
}

@MainActor
@Observable
final class AppState {
    var apiBaseURLString: String
    var faceBaseURLString: String
    var bearerToken: String
    var deviceId: String

    private(set) var isPaired: Bool = false
    private(set) var healthStatus: String?
    private(set) var console: ConsoleSnapshot?
    private(set) var somaLatest: SomaLatestResponse?
    private(set) var lastDraft: SomaSnapshotDraft?
    private(set) var lastSeq: Int = 0
    private(set) var pendingSomaCount: Int = 0
    private(set) var lastObsHash: String?
    private(set) var lastWitnessHead: String?
    private(set) var isBusy: Bool = false
    var speechOutputEnabled: Bool = true
    private(set) var isAssistantSpeaking: Bool = false
    var onAssistantSpeechFinished: (@MainActor () -> Void)?
    var errorMessage: String?

    let voiceClient = VoiceFaceClient()
    let sensorCollector = SomaSensorCollector()

    private var somaQueue: SomaObservationQueue?
    private let synthesizer = AVSpeechSynthesizer()
    private var audioPlayer: AVAudioPlayer?
    private var playbackDelegate: SpeechPlaybackDelegate?
    private var hasBootstrapped = false

    init() {
        let env = ProcessInfo.processInfo.environment
        let defaults = UserDefaults.standard
        let savedAPI = env["ZAUM_API_URL"] ?? defaults.string(forKey: "zaum.apiBaseURL") ?? "http://localhost:8000"
        let savedFace = env["ZAUM_FACE_URL"] ?? defaults.string(forKey: "zaum.faceBaseURL") ?? "http://localhost:8090"
        let savedDevice = defaults.string(forKey: "zaum.deviceId") ?? "iphone-\(UUID().uuidString.prefix(8).lowercased())"
        defaults.set(savedDevice, forKey: "zaum.deviceId")

        let envToken = env["ZAUM_OWNER_TOKEN"] ?? ""
        let storedToken = envToken.isEmpty ? OwnerTokenStore.load() : envToken

        self.apiBaseURLString = savedAPI
        self.faceBaseURLString = savedFace
        self.bearerToken = storedToken
        self.deviceId = savedDevice
        self.isPaired = !storedToken.isEmpty

        voiceClient.onAssistantSpeech = { [weak self] text, audioData in
            self?.playAssistantSpeech(text: text, wavData: audioData)
        }
    }

    func bootstrapOnLaunch() async {
        guard !hasBootstrapped else { return }
        hasBootstrapped = true
        sensorCollector.startMonitoring()
        await setupSomaQueue()
        if isPaired {
            connectVoice()
            await refreshConsole()
            await refreshSomaState()
        }
    }

    private func setupSomaQueue() async {
        do {
            let store = KeychainDeviceKeyStore()
            let signer = try SomaSigner(keyStore: store)
            let appSupport = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
                ?? FileManager.default.temporaryDirectory
            let queueFile = appSupport.appendingPathComponent("zaum/soma-queue.json")
            let queue = try SomaObservationQueue(deviceId: deviceId, signer: signer, fileURL: queueFile)
            self.somaQueue = queue
            let snap = await queue.snapshot()
            self.lastSeq = snap.lastSeq
            self.pendingSomaCount = snap.pending.count
            self.lastObsHash = snap.lastHash
        } catch {
            self.errorMessage = "Device witness key setup failed: \(error.localizedDescription)"
        }
    }

    func makeClient() throws -> ZaumAPIClient {
        guard let apiURL = URL(string: apiBaseURLString.trimmingCharacters(in: .whitespacesAndNewlines)),
              let faceURL = URL(string: faceBaseURLString.trimmingCharacters(in: .whitespacesAndNewlines))
        else {
            throw ZaumAPIError.invalidURL("\(apiBaseURLString) / \(faceBaseURLString)")
        }
        let cfg = APIConfiguration(
            apiBaseURL: apiURL,
            faceBaseURL: faceURL,
            bearerToken: bearerToken.trimmingCharacters(in: .whitespacesAndNewlines)
        )
        return ZaumAPIClient(config: cfg)
    }

    func pairAndConnect() async {
        errorMessage = nil
        isBusy = true
        defer { isBusy = false }
        do {
            let client = try makeClient()
            let health = try await client.healthz()
            healthStatus = health.status
            let snap = try await client.fetchConsole()
            console = snap

            UserDefaults.standard.set(client.config.apiBaseURL.absoluteString, forKey: "zaum.apiBaseURL")
            UserDefaults.standard.set(client.config.faceBaseURL.absoluteString, forKey: "zaum.faceBaseURL")
            OwnerTokenStore.save(client.config.bearerToken)
            isPaired = true
            connectVoice()
            await refreshSomaState()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func unpair() {
        voiceClient.disconnect()
        OwnerTokenStore.save("")
        bearerToken = ""
        console = nil
        isPaired = false
    }

    func connectVoice() {
        guard let faceURL = URL(string: faceBaseURLString.trimmingCharacters(in: .whitespacesAndNewlines)) else {
            return
        }
        voiceClient.connect(faceBaseURL: faceURL)
    }

    func refreshConsole() async {
        do {
            let client = try makeClient()
            console = try await client.fetchConsole()
            lastWitnessHead = console?.witness.head
            errorMessage = nil
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func decideAction(_ action: PendingAction, decision: ActionDecision, grantStanding: Bool) async {
        isBusy = true
        defer { isBusy = false }
        do {
            let client = try makeClient()
            _ = try await client.decideAction(
                requestId: action.requestId,
                decision: decision,
                grantStanding: grantStanding,
                reason: "iOS owner console decision"
            )
            await refreshConsole()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func toggleSleep(_ node: BeingNode) async {
        let next: OutsideSleepState = node.state == "asleep" ? .awake : .asleep
        isBusy = true
        defer { isBusy = false }
        do {
            let client = try makeClient()
            _ = try await client.setOutsideState(being: node.being, state: next, reason: "iOS sleep toggle")
            await refreshConsole()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func captureAndSignSomaWindow() async {
        let draft = sensorCollector.captureDraft(inForeground: true)
        lastDraft = draft
        if somaQueue == nil {
            await setupSomaQueue()
        }
        guard let somaQueue else { return }
        do {
            let signed = try await somaQueue.appendObservation(
                phoneState: draft.phoneState,
                couplingState: draft.couplingState,
                personState: draft.personState,
                worldState: draft.worldState
            )
            let snap = await somaQueue.snapshot()
            lastSeq = snap.lastSeq
            pendingSomaCount = snap.pending.count
            lastObsHash = signed.observationHash
            errorMessage = nil
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func syncSomaQueue() async {
        guard let somaQueue else { return }
        guard let batch = await somaQueue.pendingBatch() else {
            await refreshSomaState()
            return
        }
        isBusy = true
        defer { isBusy = false }
        do {
            let client = try makeClient()
            let res = try await client.ingestSomaBatch(batch)
            try await somaQueue.acknowledgeSynced(count: batch.observations.count)
            let snap = await somaQueue.snapshot()
            pendingSomaCount = snap.pending.count
            if let head = res.witnessHead {
                lastWitnessHead = head
            }
            await refreshSomaState()
            await refreshConsole()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func refreshSomaState() async {
        do {
            let client = try makeClient()
            somaLatest = try await client.fetchSomaState(deviceId: deviceId)
        } catch {
            // Do not overwrite user-visible console errors with background soma poll failures.
        }
    }

    func stopSpeech() {
        audioPlayer?.stop()
        audioPlayer = nil
        synthesizer.stopSpeaking(at: .immediate)
        isAssistantSpeaking = false
    }

    private func playAssistantSpeech(text: String, wavData: Data?) {
        guard speechOutputEnabled else {
            onAssistantSpeechFinished?()
            return
        }
        stopSpeech()
        let delegate = SpeechPlaybackDelegate { [weak self] in
            Task { @MainActor in
                self?.isAssistantSpeaking = false
                self?.audioPlayer = nil
                self?.onAssistantSpeechFinished?()
            }
        }
        self.playbackDelegate = delegate
        if let wavData, !wavData.isEmpty,
           !String(decoding: wavData.prefix(8), as: UTF8.self).hasPrefix("MOCK_WAV"),
           let player = try? AVAudioPlayer(data: wavData)
        {
            self.audioPlayer = player
            player.delegate = delegate
            isAssistantSpeaking = true
            player.play()
            return
        }
        synthesizer.delegate = delegate
        isAssistantSpeaking = true
        let utterance = AVSpeechUtterance(string: text)
        synthesizer.speak(utterance)
    }
}

private final class SpeechPlaybackDelegate: NSObject, AVAudioPlayerDelegate, AVSpeechSynthesizerDelegate, @unchecked Sendable {
    private let onFinished: @Sendable () -> Void

    init(onFinished: @escaping @Sendable () -> Void) {
        self.onFinished = onFinished
    }

    func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        onFinished()
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        onFinished()
    }
}
