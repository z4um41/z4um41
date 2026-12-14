import AVFoundation
import Foundation
import Observation
import Security
import Speech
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
    var brand: BrandConfig = .zaumObsidian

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
    private(set) var bargeInVoiceLevel: CGFloat = 0
    var enableVoiceBargeIn: Bool = true
    var onAssistantSpeechFinished: (@MainActor () -> Void)?
    var onAssistantBargeIn: (@MainActor (String) -> Void)?
    var errorMessage: String?

    let voiceClient = VoiceFaceClient()
    let sensorCollector = SomaSensorCollector()

    private var somaQueue: SomaObservationQueue?
    private let synthesizer = AVSpeechSynthesizer()
    private var audioPlayer: AVAudioPlayer?
    private var playbackDelegate: SpeechPlaybackDelegate?
    private var speechRevealTask: Task<Void, Never>?
    private var vpioWatchdogTask: Task<Void, Never>?
    private var vpioEngine: AVAudioEngine?
    private var vpioPlayerNode: AVAudioPlayerNode?
    private var vpioDuration: TimeInterval = 0
    private var vpioPlaybackStartedAt: Date = Date()
    private var currentFullSpokenText: String = ""
    private var bargeInEngine: AVAudioEngine?
    private var bargeInRequest: SFSpeechAudioBufferRecognitionRequest?
    private var bargeInTask: SFSpeechRecognitionTask?
    private var playbackGeneration: Int = 0
    private var currentSpokenWords: Set<String> = []
    private var bargeInStartedAt: Date = Date()
    private var bargeInBaselineSamples: [Float] = []
    private var bargeInEchoFloor: Float?
    private var bargeInHotSince: Date?
    private var hasBootstrapped = false

    init() {
        let env = ProcessInfo.processInfo.environment
        let defaults = UserDefaults.standard
        func bundleBootstrap(_ key: String) -> String? {
            guard let raw = Bundle.main.object(forInfoDictionaryKey: key) as? String else { return nil }
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.isEmpty || trimmed.hasPrefix("$(") { return nil }
            return trimmed
        }
        let bootstrapAPI = env["ZAUM_API_URL"] ?? bundleBootstrap("ZaumBootstrapAPIURL")
        let bootstrapFace = env["ZAUM_FACE_URL"] ?? bundleBootstrap("ZaumBootstrapFaceURL")
        let bootstrapToken = env["ZAUM_OWNER_TOKEN"] ?? bundleBootstrap("ZaumBootstrapOwnerToken")

        if let bootstrapAPI, !bootstrapAPI.isEmpty {
            defaults.set(bootstrapAPI, forKey: "zaum.apiBaseURL")
        }
        if let bootstrapFace, !bootstrapFace.isEmpty {
            defaults.set(bootstrapFace, forKey: "zaum.faceBaseURL")
        }
        let savedAPI = bootstrapAPI ?? defaults.string(forKey: "zaum.apiBaseURL") ?? "http://localhost:8000"
        let savedFace = bootstrapFace ?? defaults.string(forKey: "zaum.faceBaseURL") ?? "http://localhost:8090"
        let savedDevice = defaults.string(forKey: "zaum.deviceId") ?? "iphone-\(UUID().uuidString.prefix(8).lowercased())"
        defaults.set(savedDevice, forKey: "zaum.deviceId")

        let envToken = bootstrapToken ?? ""
        if !envToken.isEmpty {
            OwnerTokenStore.save(envToken)
        }
        let storedToken = envToken.isEmpty ? OwnerTokenStore.load() : envToken

        self.apiBaseURLString = savedAPI
        self.faceBaseURLString = savedFace
        self.bearerToken = storedToken
        self.deviceId = savedDevice
        self.isPaired = !storedToken.isEmpty
        self.brand = Self.loadInitialBrand(defaults: defaults)

        voiceClient.onAssistantSpeech = { [weak self] text, audioData in
            self?.playAssistantSpeech(text: text, wavData: audioData)
        }
    }

    private static func loadInitialBrand(defaults: UserDefaults) -> BrandConfig {
        if let raw = defaults.data(forKey: "zaum.brandConfig"),
           let decoded = try? BrandConfig.decode(from: raw)
        {
            return decoded
        }
        if let url = Bundle.main.url(forResource: "BrandConfig", withExtension: "json"),
           let data = try? Data(contentsOf: url),
           let decoded = try? BrandConfig.decode(from: data)
        {
            return decoded
        }
        return .zaumObsidian
    }

    func applyBrand(_ config: BrandConfig) {
        self.brand = config
        if let data = try? JSONEncoder().encode(config) {
            UserDefaults.standard.set(data, forKey: "zaum.brandConfig")
        }
    }

    func resetBrandToDefault() {
        UserDefaults.standard.removeObject(forKey: "zaum.brandConfig")
        self.brand = Self.loadInitialBrand(defaults: UserDefaults.standard)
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
        voiceClient.connect(faceBaseURL: faceURL, contextual: true)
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

    private static let explicitInterruptWords: Set<String> = [
        "stop", "wait", "hold", "hey", "pause", "quiet", "actually", "excuse", "hang", "zaum",
    ]

    var isUsingHeadphones: Bool {
        let outputs = AVAudioSession.sharedInstance().currentRoute.outputs
        return outputs.contains { out in
            switch out.portType {
            case .headphones, .bluetoothA2DP, .bluetoothHFP, .bluetoothLE, .usbAudio:
                return true
            default:
                return false
            }
        }
    }

    private func currentPlaybackRatio() -> Double? {
        if let player = audioPlayer, player.duration > 0.2 {
            return max(0.05, min(1.0, player.currentTime / player.duration))
        }
        if vpioDuration > 0.2, vpioPlayerNode != nil {
            let elapsed = Date().timeIntervalSince(vpioPlaybackStartedAt)
            return max(0.05, min(1.0, elapsed / vpioDuration))
        }
        return nil
    }

    func stopSpeech(interrupted: Bool = false) {
        if interrupted, !currentFullSpokenText.isEmpty, let ratio = currentPlaybackRatio(), ratio < 0.94 {
            voiceClient.updateLatestZaumTranscript(text: spokenPrefix(for: currentFullSpokenText, ratio: ratio) + " …")
        }
        playbackGeneration += 1
        speechRevealTask?.cancel()
        speechRevealTask = nil
        vpioWatchdogTask?.cancel()
        vpioWatchdogTask = nil
        stopBargeInListener()
        vpioPlayerNode?.stop()
        vpioPlayerNode = nil
        if let engine = vpioEngine {
            engine.inputNode.removeTap(onBus: 0)
            engine.stop()
            vpioEngine = nil
        }
        vpioDuration = 0
        audioPlayer?.stop()
        audioPlayer = nil
        synthesizer.stopSpeaking(at: .immediate)
        isAssistantSpeaking = false
        currentFullSpokenText = ""
        currentSpokenWords = []
        bargeInVoiceLevel = 0
    }

    private func spokenPrefix(for fullText: String, ratio: Double) -> String {
        let words = fullText.split(whereSeparator: { $0.isWhitespace })
        guard !words.isEmpty else { return fullText }
        let count = max(1, min(words.count, Int(ceil(Double(words.count) * ratio))))
        return words.prefix(count).joined(separator: " ")
    }

    private func startSpeechRevealLoop(fullText: String, generation: Int) {
        speechRevealTask?.cancel()
        let words = fullText.split(whereSeparator: { $0.isWhitespace })
        guard words.count > 4 else { return }
        voiceClient.updateLatestZaumTranscript(text: String(words[0]) + " …")
        speechRevealTask = Task { @MainActor in
            while !Task.isCancelled && self.playbackGeneration == generation && self.isAssistantSpeaking {
                if let ratio = self.currentPlaybackRatio() {
                    let partial = self.spokenPrefix(for: fullText, ratio: ratio)
                    self.voiceClient.updateLatestZaumTranscript(text: ratio < 0.98 ? partial + " …" : fullText)
                }
                try? await Task.sleep(for: .milliseconds(120))
            }
        }
    }

    private func stopBargeInListener() {
        bargeInTask?.cancel()
        bargeInTask = nil
        bargeInRequest?.endAudio()
        bargeInRequest = nil
        if let engine = bargeInEngine {
            engine.inputNode.removeTap(onBus: 0)
            engine.stop()
            bargeInEngine = nil
        }
        bargeInVoiceLevel = 0
    }

    private func playAssistantSpeech(text: String, wavData: Data?) {
        guard speechOutputEnabled else {
            onAssistantSpeechFinished?()
            return
        }
        stopSpeech(interrupted: false)
        let generation = playbackGeneration
        currentFullSpokenText = text
        currentSpokenWords = Set(
            text.lowercased()
                .replacingOccurrences(of: "'", with: "")
                .replacingOccurrences(of: "’", with: "")
                .components(separatedBy: CharacterSet.alphanumerics.inverted)
                .filter { $0.count >= 2 }
        )

        let audioSession = AVAudioSession.sharedInstance()
        try? audioSession.setCategory(.playAndRecord, mode: .voiceChat, options: [.defaultToSpeaker, .allowBluetooth])
        try? audioSession.setActive(true)
        if !isUsingHeadphones {
            try? audioSession.overrideOutputAudioPort(.speaker)
        }

        if let wavData, !wavData.isEmpty,
           !String(decoding: wavData.prefix(8), as: UTF8.self).hasPrefix("MOCK_WAV"),
           startFallbackAudioPlayer(audioData: wavData, fullText: text, generation: generation)
        {
            return
        }

        let delegate = SpeechPlaybackDelegate { [weak self] in
            Task { @MainActor in
                guard let self, self.playbackGeneration == generation else { return }
                self.finishAssistantSpeech(generation: generation)
            }
        }
        self.playbackDelegate = delegate
        synthesizer.delegate = delegate
        isAssistantSpeaking = true
        let utterance = AVSpeechUtterance(string: text)
        synthesizer.speak(utterance)
        if enableVoiceBargeIn {
            startBargeInListener(generation: generation)
        }
    }

    private func finishAssistantSpeech(generation: Int) {
        guard playbackGeneration == generation else { return }
        let full = currentFullSpokenText
        speechRevealTask?.cancel()
        speechRevealTask = nil
        vpioWatchdogTask?.cancel()
        vpioWatchdogTask = nil
        if !full.isEmpty {
            voiceClient.updateLatestZaumTranscript(text: full)
        }
        stopBargeInListener()
        vpioPlayerNode?.stop()
        vpioPlayerNode = nil
        if let engine = vpioEngine {
            engine.inputNode.removeTap(onBus: 0)
            engine.stop()
            vpioEngine = nil
        }
        vpioDuration = 0
        audioPlayer = nil
        isAssistantSpeaking = false
        currentFullSpokenText = ""
        currentSpokenWords = []
        onAssistantSpeechFinished?()
    }

    private func startFallbackAudioPlayer(audioData: Data, fullText: String, generation: Int) -> Bool {
        let delegate = SpeechPlaybackDelegate { [weak self] in
            Task { @MainActor in
                self?.finishAssistantSpeech(generation: generation)
            }
        }
        self.playbackDelegate = delegate
        guard let player = try? AVAudioPlayer(data: audioData) else { return false }
        self.audioPlayer = player
        player.delegate = delegate
        player.prepareToPlay()
        isAssistantSpeaking = true
        if player.play() {
            startSpeechRevealLoop(fullText: fullText, generation: generation)
            if enableVoiceBargeIn {
                startBargeInListener(generation: generation)
            }
            return true
        }
        return false
    }

    private func startFullDuplexVPIOPlayback(audioData: Data, fullText: String, generation: Int) -> Bool {
        let isWav = String(decoding: audioData.prefix(4), as: UTF8.self) == "RIFF"
        let ext = isWav ? "wav" : "mp3"
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("zaum-vpio-\(UUID().uuidString).\(ext)")
        defer { try? FileManager.default.removeItem(at: url) }

        do {
            try audioData.write(to: url)
            let file = try AVAudioFile(forReading: url)
            let format = file.processingFormat
            let capacity = AVAudioFrameCount(max(file.length, 16384)) + 8192
            guard let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: capacity) else { return false }
            try file.read(into: buffer)
            guard buffer.frameLength > 0, format.sampleRate > 0 else { return false }

            let duration = Double(buffer.frameLength) / format.sampleRate
            let engine = AVAudioEngine()
            let playerNode = AVAudioPlayerNode()

            try engine.inputNode.setVoiceProcessingEnabled(true)
            engine.attach(playerNode)
            engine.connect(playerNode, to: engine.mainMixerNode, format: format)

            var request: SFSpeechAudioBufferRecognitionRequest?
            let recognizer: SFSpeechRecognizer?
            if SFSpeechRecognizer.authorizationStatus() == .authorized,
               let rec = SFSpeechRecognizer(locale: Locale.current),
               rec.isAvailable
            {
                let req = SFSpeechAudioBufferRecognitionRequest()
                req.shouldReportPartialResults = true
                req.taskHint = .dictation
                request = req
                recognizer = rec
            } else {
                recognizer = nil
            }

            self.bargeInStartedAt = Date()
            self.bargeInBaselineSamples = []
            self.bargeInEchoFloor = nil
            self.bargeInHotSince = nil

            Self.installBargeInTap(on: engine.inputNode, request: request) { [weak self] db in
                Task { @MainActor in
                    guard let self, self.playbackGeneration == generation, self.isAssistantSpeaking else { return }
                    let elapsed = Date().timeIntervalSince(self.bargeInStartedAt)
                    if elapsed < 0.35 { return }
                    if self.bargeInEchoFloor == nil {
                        if db > -110.0 {
                            self.bargeInBaselineSamples.append(db)
                        }
                        if elapsed >= 0.65 || self.bargeInBaselineSamples.count >= 8 {
                            let sorted = self.bargeInBaselineSamples.sorted()
                            self.bargeInEchoFloor = sorted.isEmpty ? -48.0 : sorted[sorted.count / 2]
                        }
                        return
                    }
                    let floor = self.bargeInEchoFloor ?? -48.0
                    self.bargeInVoiceLevel = CGFloat(max(0, min(1, (db - floor) / 22.0)))
                }
            }

            engine.prepare()
            try engine.start()

            self.vpioEngine = engine
            self.vpioPlayerNode = playerNode
            self.vpioDuration = duration
            self.vpioPlaybackStartedAt = Date()
            self.bargeInRequest = request
            self.isAssistantSpeaking = true

            if let recognizer, let request {
                self.bargeInTask = Self.startBargeInRecognition(recognizer: recognizer, request: request) { [weak self] heard in
                    Task { @MainActor in
                        guard let self, self.playbackGeneration == generation, self.isAssistantSpeaking else { return }
                        guard Date().timeIntervalSince(self.bargeInStartedAt) >= 0.40 else { return }
                        let rawTokens = heard.split(whereSeparator: { $0.isWhitespace }).map(String.init)
                        let nonEchoTokens = rawTokens.filter { token in
                            let cleaned = token.lowercased()
                                .replacingOccurrences(of: "'", with: "")
                                .replacingOccurrences(of: "’", with: "")
                                .trimmingCharacters(in: CharacterSet.alphanumerics.inverted)
                            guard cleaned.count >= 2 else { return false }
                            if self.currentSpokenWords.contains(cleaned) { return false }
                            if cleaned.count >= 3 && self.currentSpokenWords.contains(where: { $0.hasPrefix(cleaned) || cleaned.hasPrefix($0) }) {
                                return false
                            }
                            return true
                        }
                        let hasExplicit = nonEchoTokens.contains { token in
                            let cleaned = token.lowercased()
                                .replacingOccurrences(of: "'", with: "")
                                .replacingOccurrences(of: "’", with: "")
                                .trimmingCharacters(in: CharacterSet.alphanumerics.inverted)
                            return Self.explicitInterruptWords.contains(cleaned)
                        }
                        // With hardware VPIO AEC active, both explicit interrupt words AND any 2+ non-echo words work cleanly.
                        if hasExplicit || nonEchoTokens.count >= 2 {
                            self.triggerBargeIn(generation: generation, heardPrefix: nonEchoTokens.joined(separator: " "))
                        }
                    }
                }
            }

            playerNode.scheduleBuffer(buffer, at: nil, options: [], completionCallbackType: .dataPlayedBack) { [weak self] _ in
                Task { @MainActor in
                    self?.finishAssistantSpeech(generation: generation)
                }
            }
            playerNode.play()
            startSpeechRevealLoop(fullText: fullText, generation: generation)

            // Safety watchdog: if VPIO player fails to render within 0.75s, fall back seamlessly to AVAudioPlayer.
            vpioWatchdogTask = Task { @MainActor in
                try? await Task.sleep(for: .milliseconds(750))
                guard !Task.isCancelled, self.playbackGeneration == generation, self.isAssistantSpeaking else { return }
                let rendered = playerNode.lastRenderTime != nil
                if !rendered {
                    self.vpioPlayerNode?.stop()
                    self.vpioPlayerNode = nil
                    if let eng = self.vpioEngine {
                        eng.inputNode.removeTap(onBus: 0)
                        eng.stop()
                        self.vpioEngine = nil
                    }
                    self.vpioDuration = 0
                    self.stopBargeInListener()
                    _ = self.startFallbackAudioPlayer(audioData: audioData, fullText: fullText, generation: generation)
                }
            }
            return true
        } catch {
            return false
        }
    }

    private func startBargeInListener(generation: Int) {
        stopBargeInListener()
        Task { @MainActor in
            // Let playback start cleanly before tapping inputNode.
            try? await Task.sleep(for: .milliseconds(450))
            guard self.playbackGeneration == generation, self.isAssistantSpeaking, self.enableVoiceBargeIn else { return }

            let engine = AVAudioEngine()
            let inputNode = engine.inputNode
            let format = inputNode.outputFormat(forBus: 0)
            guard format.sampleRate > 0, format.channelCount > 0 else { return }

            var request: SFSpeechAudioBufferRecognitionRequest?
            let recognizer: SFSpeechRecognizer?
            if SFSpeechRecognizer.authorizationStatus() == .authorized,
               let rec = SFSpeechRecognizer(locale: Locale.current),
               rec.isAvailable
            {
                let req = SFSpeechAudioBufferRecognitionRequest()
                req.shouldReportPartialResults = true
                req.taskHint = .dictation
                request = req
                recognizer = rec
            } else {
                recognizer = nil
            }
            let hasSpeechRecognizer = recognizer != nil

            self.bargeInStartedAt = Date()
            self.bargeInBaselineSamples = []
            self.bargeInEchoFloor = nil
            self.bargeInHotSince = nil

            Self.installBargeInTap(on: inputNode, request: request) { [weak self] db in
                Task { @MainActor in
                    guard let self, self.playbackGeneration == generation, self.isAssistantSpeaking else { return }
                    let elapsed = Date().timeIntervalSince(self.bargeInStartedAt)
                    if self.bargeInEchoFloor == nil {
                        if db > -110.0 {
                            self.bargeInBaselineSamples.append(db)
                        }
                        if elapsed >= 0.45 || self.bargeInBaselineSamples.count >= 12 {
                            let sorted = self.bargeInBaselineSamples.sorted()
                            // Use 75th percentile of speaker playback so ZAUM's own peaks stay below trigger.
                            let idx = min(sorted.count - 1, (sorted.count * 3) / 4)
                            self.bargeInEchoFloor = sorted.isEmpty ? -32.0 : sorted[max(0, idx)]
                        }
                        return
                    }

                    let floor = self.bargeInEchoFloor ?? -32.0
                    self.bargeInVoiceLevel = CGFloat(max(0, min(1, (db - floor) / 20.0)))

                    // On headphones, rely on clean SFSpeechRecognizer (zero speaker bleed).
                    // On loudspeaker, also allow sustained louder speech above ZAUM's speaker peak to interrupt.
                    if !self.isUsingHeadphones || !hasSpeechRecognizer {
                        let triggerDb = min(-6.0, max(-18.0, floor + 7.5))
                        if db > triggerDb {
                            let now = Date()
                            if let since = self.bargeInHotSince {
                                if now.timeIntervalSince(since) >= 0.22 {
                                    self.triggerBargeIn(generation: generation, heardPrefix: "")
                                }
                            } else {
                                self.bargeInHotSince = now
                            }
                        } else {
                            self.bargeInHotSince = nil
                        }
                    }
                }
            }

            do {
                engine.prepare()
                try engine.start()
                self.bargeInEngine = engine
                self.bargeInRequest = request
                if let recognizer, let request {
                    let headphones = self.isUsingHeadphones
                    self.bargeInTask = Self.startBargeInRecognition(recognizer: recognizer, request: request) { [weak self] heard in
                        Task { @MainActor in
                            guard let self, self.playbackGeneration == generation, self.isAssistantSpeaking else { return }
                            let rawTokens = heard.split(whereSeparator: { $0.isWhitespace }).map(String.init)
                            let nonEchoTokens = rawTokens.filter { token in
                                let cleaned = token.lowercased()
                                    .replacingOccurrences(of: "'", with: "")
                                    .replacingOccurrences(of: "’", with: "")
                                    .trimmingCharacters(in: CharacterSet.alphanumerics.inverted)
                                guard cleaned.count >= 2 else { return false }
                                if self.currentSpokenWords.contains(cleaned) { return false }
                                // Filter near-match echo stems (e.g. "sound" vs "sounded", "are" vs "arent").
                                if cleaned.count >= 3 && self.currentSpokenWords.contains(where: { $0.hasPrefix(cleaned) || cleaned.hasPrefix($0) }) {
                                    return false
                                }
                                return true
                            }
                            let hasExplicit = nonEchoTokens.contains { token in
                                let cleaned = token.lowercased()
                                    .replacingOccurrences(of: "'", with: "")
                                    .replacingOccurrences(of: "’", with: "")
                                    .trimmingCharacters(in: CharacterSet.alphanumerics.inverted)
                                return Self.explicitInterruptWords.contains(cleaned)
                            }
                            if hasExplicit || (headphones && nonEchoTokens.count >= 2) {
                                // Only pass through prefix when on headphones (zero echo bleed);
                                // on loudspeaker, let the fresh post-interrupt recognizer capture cleanly.
                                let prefix = headphones ? nonEchoTokens.joined(separator: " ") : ""
                                self.triggerBargeIn(generation: generation, heardPrefix: prefix)
                            }
                        }
                    }
                }
            } catch {
                engine.inputNode.removeTap(onBus: 0)
                engine.stop()
            }
        }
    }

    private func triggerBargeIn(generation: Int, heardPrefix: String) {
        guard playbackGeneration == generation, isAssistantSpeaking else { return }
        stopSpeech(interrupted: true)
        onAssistantBargeIn?(heardPrefix)
    }

    private nonisolated static func startBargeInRecognition(
        recognizer: SFSpeechRecognizer,
        request: SFSpeechAudioBufferRecognitionRequest,
        onText: @escaping @Sendable (String) -> Void
    ) -> SFSpeechRecognitionTask {
        recognizer.recognitionTask(with: request) { result, _ in
            if let text = result?.bestTranscription.formattedString, !text.isEmpty {
                onText(text)
            }
        }
    }

    private nonisolated static func installBargeInTap(
        on inputNode: AVAudioInputNode,
        request: SFSpeechAudioBufferRecognitionRequest?,
        onDb: @escaping @Sendable (Float) -> Void
    ) {
        inputNode.removeTap(onBus: 0)
        inputNode.installTap(onBus: 0, bufferSize: 1024, format: nil) { buffer, _ in
            request?.append(buffer)
            guard let channelData = buffer.floatChannelData?[0] else { return }
            let frames = Int(buffer.frameLength)
            guard frames > 0 else { return }
            var sum: Float = 0
            for i in 0..<frames {
                let s = channelData[i]
                sum += s * s
            }
            let rms = sqrt(sum / Float(frames))
            let db = 20.0 * log10(max(rms, 1e-6))
            onDb(db)
        }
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
