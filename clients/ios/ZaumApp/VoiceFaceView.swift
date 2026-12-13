import AVFoundation
import Speech
import SwiftUI
import UIKit
import ZaumCore

struct VoiceFaceView: View {
    @Environment(AppState.self) private var appState
    @State private var draftText: String = ""
    @State private var handsFreeActive: Bool = true
    @State private var isRecording: Bool = false
    @State private var speechDetected: Bool = false
    @State private var voiceLevel: CGFloat = 0

    // Live on-device speech recognition state
    @State private var usingLiveSpeech: Bool = false
    @State private var speechEngine: AVAudioEngine?
    @State private var recognitionRequest: SFSpeechAudioBufferRecognitionRequest?
    @State private var recognitionTask: SFSpeechRecognitionTask?
    @State private var lastSpeechUpdate: Date?
    @State private var turnCheckTask: Task<Void, Never>?
    @State private var awaitingTurnDecision: Bool = false
    @State private var waitingForMoreThought: Bool = false
    @State private var lastCheckedText: String = ""
    @State private var bargeInPrefix: String = ""
    @State private var speechRecognizerUnavailable: Bool = false
    @State private var openGraceTask: Task<Void, Never>?
    @State private var hasRequestedOpening: Bool = false
    @State private var showResetMemoryConfirm: Bool = false

    // Fallback AVAudioRecorder + Whisper WAV state
    @State private var recorder: AVAudioRecorder?
    @State private var recordingURL: URL?
    @State private var vadTask: Task<Void, Never>?

    var body: some View {
        @Bindable var state = appState
        NavigationStack {
            VStack(spacing: 0) {
                statusBar

                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 12) {
                            ForEach(appState.voiceClient.transcript) { item in
                                transcriptBubble(item)
                                    .id(item.id)
                            }
                            if !appState.voiceClient.livePartialText.isEmpty {
                                liveStreamingBubble(appState.voiceClient.livePartialText)
                                    .id("live-partial-bubble")
                            }
                        }
                        .padding()
                    }
                    .onChange(of: appState.voiceClient.transcript.count) {
                        if appState.voiceClient.transcript.last?.role == .zaum && isRecording {
                            cancelActiveRecording()
                        }
                        if let last = appState.voiceClient.transcript.last {
                            withAnimation {
                                proxy.scrollTo(last.id, anchor: .bottom)
                            }
                        }
                    }
                    .onChange(of: appState.voiceClient.livePartialText) { _, newText in
                        if !newText.isEmpty {
                            withAnimation(.easeOut(duration: 0.15)) {
                                proxy.scrollTo("live-partial-bubble", anchor: .bottom)
                            }
                        }
                    }
                }

                Divider()

                voiceOrbDeck

                composerBar
            }
            .navigationTitle("Voice Face")
            .onAppear {
                UIApplication.shared.isIdleTimerDisabled = handsFreeActive
                appState.enableVoiceBargeIn = handsFreeActive
                appState.onAssistantSpeechFinished = {
                    resumeHandsFreeAfterCooldown()
                }
                appState.onAssistantBargeIn = { heardPrefix in
                    guard handsFreeActive else { return }
                    bargeInPrefix = heardPrefix.trimmingCharacters(in: .whitespacesAndNewlines)
                    startListeningCycle()
                }
                appState.voiceClient.onReady = {
                    scheduleContextualOpen()
                }
                appState.voiceClient.onResetAck = { scope in
                    appState.stopSpeech(interrupted: false)
                    cancelActiveRecording()
                    hasRequestedOpening = false
                    if scope == "memory" || scope == "conversation" {
                        scheduleContextualOpen(delayMs: 250)
                    } else if handsFreeActive {
                        resumeHandsFreeAfterCooldown()
                    }
                }
                appState.voiceClient.onTurnWait = { _, _ in
                    awaitingTurnDecision = false
                    waitingForMoreThought = true
                }
                appState.voiceClient.onTurnIgnore = { _ in
                    awaitingTurnDecision = false
                    waitingForMoreThought = false
                    lastCheckedText = ""
                    speechDetected = false
                    lastSpeechUpdate = nil
                }
                if handsFreeActive && !appState.isAssistantSpeaking && !isRecording && !appState.voiceClient.isAwaitingReply {
                    if case .live = appState.voiceClient.connectionState, !hasRequestedOpening {
                        scheduleContextualOpen()
                    } else {
                        resumeHandsFreeAfterCooldown()
                    }
                }
            }
            .onChange(of: appState.isAssistantSpeaking) { _, speaking in
                if speaking && isRecording {
                    cancelActiveRecording()
                }
            }
            .onChange(of: appState.voiceClient.isAwaitingReply) { wasWaiting, nowWaiting in
                if wasWaiting && !nowWaiting {
                    awaitingTurnDecision = false
                    if !appState.isAssistantSpeaking && !isRecording {
                        resumeHandsFreeAfterCooldown()
                    }
                }
            }
            .onChange(of: handsFreeActive) { _, active in
                UIApplication.shared.isIdleTimerDisabled = active
                appState.enableVoiceBargeIn = active
            }
            .onDisappear {
                openGraceTask?.cancel()
                openGraceTask = nil
                UIApplication.shared.isIdleTimerDisabled = false
                stopHandsFree()
            }
            .alert("Reset ZAUM Memory?", isPresented: $showResetMemoryConfirm) {
                Button("Reset Memory", role: .destructive) {
                    appState.stopSpeech(interrupted: false)
                    cancelActiveRecording()
                    Task {
                        try? await appState.voiceClient.sendReset(scope: "memory")
                    }
                }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("This clears persisted conversation turns, extracted facts, bio, and session state for a fresh test.")
            }
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Button("New Conversation (Keep Bio)") {
                            appState.stopSpeech(interrupted: false)
                            cancelActiveRecording()
                            Task {
                                try? await appState.voiceClient.sendReset(scope: "conversation")
                            }
                        }
                        Button("Clear Chat Screen") {
                            appState.voiceClient.clearLocalTranscript()
                        }
                        Button("Full Wipe (Turns + Bio + Facts)…", role: .destructive) {
                            showResetMemoryConfirm = true
                        }
                        Divider()
                        Button("Reconnect Voice") {
                            hasRequestedOpening = false
                            appState.connectVoice()
                        }
                    } label: {
                        Image(systemName: "arrow.counterclockwise")
                            .font(.caption)
                    }
                    .accessibilityLabel("Reset or Reconnect")
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Toggle("TTS", isOn: $state.speechOutputEnabled)
                        .toggleStyle(.button)
                        .font(.caption)
                }
            }
        }
    }

    private var statusBar: some View {
        HStack {
            Circle()
                .fill(statusColor)
                .frame(width: 9, height: 9)
            Text(statusText)
                .font(.caption.monospaced())
            Spacer()
            if handsFreeActive {
                Button("Mute") {
                    stopHandsFree()
                }
                .font(.caption)
                .buttonStyle(.bordered)
            }
        }
        .padding(.horizontal)
        .padding(.vertical, 8)
        .background(Color(.secondarySystemBackground))
    }

    private var statusColor: Color {
        switch appState.voiceClient.connectionState {
        case .live: return .green
        case .connecting: return .yellow
        case .failed: return .red
        case .disconnected: return .gray
        }
    }

    private var statusText: String {
        switch appState.voiceClient.connectionState {
        case .live(let mode): return "Voice Live (\(mode))"
        case .connecting: return "Connecting..."
        case .failed(let msg): return "Error: \(msg)"
        case .disconnected: return "Disconnected"
        }
    }

    @ViewBuilder
    private func transcriptBubble(_ item: VoiceTranscriptItem) -> some View {
        HStack {
            if item.role == .you { Spacer(minLength: 36) }
            VStack(alignment: .leading, spacing: 4) {
                Text(item.role.rawValue.uppercased())
                    .font(.caption2.bold())
                    .foregroundStyle(.secondary)
                Text(item.text)
                    .font(.body)
            }
            .padding(12)
            .background(bubbleColor(item.role))
            .clipShape(RoundedRectangle(cornerRadius: 12))
            if item.role != .you { Spacer(minLength: 36) }
        }
    }

    @ViewBuilder
    private func liveStreamingBubble(_ text: String) -> some View {
        HStack {
            Spacer(minLength: 36)
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Circle()
                        .fill(waitingForMoreThought ? Color.orange : Color.red)
                        .frame(width: 6, height: 6)
                    Text(waitingForMoreThought ? "YOU · GO ON…" : "YOU · LIVE")
                        .font(.caption2.bold())
                        .foregroundStyle(.secondary)
                }
                Text(text)
                    .font(.body)
            }
            .padding(12)
            .background(Color.blue.opacity(0.16))
            .overlay(
                RoundedRectangle(cornerRadius: 12)
                    .strokeBorder(Color.blue.opacity(0.35), style: StrokeStyle(lineWidth: 1, dash: [4, 3]))
            )
            .clipShape(RoundedRectangle(cornerRadius: 12))
        }
    }

    private func bubbleColor(_ role: VoiceTranscriptItem.Role) -> Color {
        switch role {
        case .you: return Color.blue.opacity(0.25)
        case .zaum: return Color(.secondarySystemBackground)
        case .system: return Color.orange.opacity(0.2)
        }
    }

    private var voiceOrbDeck: some View {
        VStack(spacing: 6) {
            Button {
                handleOrbTap()
            } label: {
                ZStack {
                    let activeLevel = appState.isAssistantSpeaking ? appState.bargeInVoiceLevel : voiceLevel
                    Circle()
                        .fill(orbColor.opacity((isRecording || appState.isAssistantSpeaking) ? 0.25 : 0.14))
                        .frame(width: 84 + activeLevel * 28, height: 84 + activeLevel * 28)
                        .animation(.easeOut(duration: 0.1), value: activeLevel)
                    Circle()
                        .fill(orbColor)
                        .frame(width: 68, height: 68)
                        .shadow(color: orbColor.opacity(0.45), radius: isRecording ? 14 : 6)
                    if appState.voiceClient.isAwaitingReply && !isRecording {
                        ProgressView()
                            .tint(.white)
                    } else {
                        Image(systemName: orbIcon)
                            .font(.title2.weight(.semibold))
                            .foregroundStyle(.white)
                    }
                }
            }
            .buttonStyle(.plain)
            .accessibilityLabel(orbCaption)

            Text(orbCaption)
                .font(.caption.weight(.medium))
                .foregroundStyle(speechDetected ? .red : .secondary)
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 10)
        .padding(.bottom, 4)
        .background(Color(.systemBackground))
    }

    private var orbColor: Color {
        if waitingForMoreThought { return .orange }
        if speechDetected { return .red }
        if isRecording { return .green }
        if appState.isAssistantSpeaking { return .purple }
        if appState.voiceClient.isAwaitingReply { return .indigo }
        return .accentColor
    }

    private var orbIcon: String {
        if appState.isAssistantSpeaking { return "speaker.wave.2.fill" }
        if speechDetected { return "waveform" }
        if isRecording { return "ear.fill" }
        return "waveform"
    }

    private var orbCaption: String {
        if appState.isAssistantSpeaking { return "Speaking… just talk (or tap) to interrupt" }
        if appState.voiceClient.isAwaitingReply { return "Thinking…" }
        if waitingForMoreThought { return "Listening… finish your thought" }
        if speechDetected { return usingLiveSpeech ? "Hearing you live… (tap to send)" : "Hearing you… (auto-sends on pause)" }
        if isRecording { return "Listening hands-free… just speak" }
        return "Tap once for hands-free voice"
    }

    private var composerBar: some View {
        HStack(spacing: 8) {
            TextField("Or type to ZAUM...", text: $draftText)
                .textFieldStyle(.roundedBorder)
                .onSubmit { sendTextTurn() }

            Button("Send") {
                sendTextTurn()
            }
            .buttonStyle(.borderedProminent)
            .disabled(draftText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
        .padding(.horizontal)
        .padding(.vertical, 10)
        .background(Color(.systemBackground))
    }

    private func scheduleContextualOpen(delayMs: Int = 750) {
        openGraceTask?.cancel()
        hasRequestedOpening = true
        if handsFreeActive && !isRecording && !appState.isAssistantSpeaking {
            startListeningCycle()
        }
        openGraceTask = Task { @MainActor in
            try? await Task.sleep(for: .milliseconds(delayMs))
            guard !Task.isCancelled else { return }
            let userAlreadySpeaking = speechDetected
                || !appState.voiceClient.livePartialText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            guard !userAlreadySpeaking,
                  !appState.isAssistantSpeaking,
                  !appState.voiceClient.isAwaitingReply
            else {
                return
            }
            try? await appState.voiceClient.sendOpen()
        }
    }

    private func sendTextTurn() {
        let msg = draftText
        draftText = ""
        appState.stopSpeech()
        Task {
            try? await appState.voiceClient.sendText(msg)
        }
    }

    private func handleOrbTap() {
        // 1. If ZAUM is speaking, tap interrupts and immediately listens.
        if appState.isAssistantSpeaking {
            appState.stopSpeech(interrupted: true)
            handsFreeActive = true
            startListeningCycle()
            return
        }
        // 2. If mid-sentence while recording, tap flushes & sends immediately.
        if isRecording && speechDetected {
            if usingLiveSpeech {
                let text = appState.voiceClient.livePartialText.trimmingCharacters(in: .whitespacesAndNewlines)
                cancelActiveRecording(clearLivePartial: false)
                if !text.isEmpty {
                    Task {
                        try? await appState.voiceClient.sendPartialTranscript(text, silenceMs: 3200)
                    }
                }
            } else {
                finishAndSendRecording()
            }
            return
        }
        // 3. Otherwise toggle hands-free continuous listening on/off.
        if handsFreeActive {
            stopHandsFree()
        } else {
            handsFreeActive = true
            startListeningCycle()
        }
    }

    private func resumeHandsFreeAfterCooldown() {
        guard handsFreeActive, !isRecording, !appState.isAssistantSpeaking, !appState.voiceClient.isAwaitingReply else {
            return
        }
        Task {
            try? await Task.sleep(for: .milliseconds(500))
            if handsFreeActive && !isRecording && !appState.isAssistantSpeaking && !appState.voiceClient.isAwaitingReply {
                startListeningCycle()
            }
        }
    }

    private func cancelActiveRecording(clearLivePartial: Bool = true) {
        turnCheckTask?.cancel()
        turnCheckTask = nil
        recognitionTask?.cancel()
        recognitionTask = nil
        recognitionRequest?.endAudio()
        recognitionRequest = nil
        if let engine = speechEngine {
            engine.stop()
            engine.inputNode.removeTap(onBus: 0)
            speechEngine = nil
        }

        vadTask?.cancel()
        vadTask = nil
        recorder?.stop()
        recorder = nil
        if let url = recordingURL {
            try? FileManager.default.removeItem(at: url)
            recordingURL = nil
        }

        usingLiveSpeech = false
        isRecording = false
        speechDetected = false
        voiceLevel = 0
        lastSpeechUpdate = nil
        awaitingTurnDecision = false
        waitingForMoreThought = false
        lastCheckedText = ""
        bargeInPrefix = ""
        if clearLivePartial {
            appState.voiceClient.livePartialText = ""
        }
    }

    private func stopHandsFree() {
        handsFreeActive = false
        appState.enableVoiceBargeIn = false
        cancelActiveRecording()
    }

    private func startListeningCycle() {
        guard handsFreeActive, !isRecording, !appState.isAssistantSpeaking else { return }
        Task { @MainActor in
            let granted = await Self.requestRecordPermission()
            guard granted else {
                handsFreeActive = false
                appState.errorMessage = "Microphone permission is required for voice capture."
                return
            }
            guard handsFreeActive, !isRecording, !appState.isAssistantSpeaking else { return }

            var speechStatus = SFSpeechRecognizer.authorizationStatus()
            if speechStatus == .notDetermined {
                speechStatus = await Self.requestSpeechAuthorization()
            }
            guard handsFreeActive, !isRecording, !appState.isAssistantSpeaking else { return }
            if !speechRecognizerUnavailable,
               speechStatus == .authorized,
               let recognizer = SFSpeechRecognizer(locale: Locale.current),
               recognizer.isAvailable
            {
                startLiveSpeechRecognition(recognizer: recognizer)
            } else {
                startFallbackWAVRecording()
            }
        }
    }

    private nonisolated static func requestRecordPermission() async -> Bool {
        await withCheckedContinuation { continuation in
            AVAudioSession.sharedInstance().requestRecordPermission { granted in
                continuation.resume(returning: granted)
            }
        }
    }

    private nonisolated static func requestSpeechAuthorization() async -> SFSpeechRecognizerAuthorizationStatus {
        await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { status in
                continuation.resume(returning: status)
            }
        }
    }

    private nonisolated static func startRecognitionTask(
        recognizer: SFSpeechRecognizer,
        request: SFSpeechAudioBufferRecognitionRequest,
        onUpdate: @escaping @Sendable (String?, Bool, Bool) -> Void
    ) -> SFSpeechRecognitionTask {
        recognizer.recognitionTask(with: request) { result, error in
            let formatted = result?.bestTranscription.formattedString
                .trimmingCharacters(in: .whitespacesAndNewlines)
            let isFinal = result?.isFinal ?? false
            let hasError = error != nil
            onUpdate(formatted, isFinal, hasError)
        }
    }

    // MARK: - Live On-Device Streaming Speech Recognition

    private func startLiveSpeechRecognition(recognizer: SFSpeechRecognizer) {
        let audioSession = AVAudioSession.sharedInstance()
        do {
            try audioSession.setCategory(.playAndRecord, mode: .voiceChat, options: [.defaultToSpeaker, .allowBluetooth])
            try audioSession.setActive(true, options: .notifyOthersOnDeactivation)

            let engine = AVAudioEngine()
            let inputNode = engine.inputNode
            let format = inputNode.outputFormat(forBus: 0)
            guard format.sampleRate > 0, format.channelCount > 0 else {
                startFallbackWAVRecording()
                return
            }

            let request = SFSpeechAudioBufferRecognitionRequest()
            request.shouldReportPartialResults = true
            request.taskHint = .dictation

            Self.installAudioTap(on: inputNode, format: format, request: request) { level in
                Task { @MainActor in
                    guard isRecording && usingLiveSpeech else { return }
                    voiceLevel = level
                }
            }

            engine.prepare()
            try engine.start()

            self.speechEngine = engine
            self.recognitionRequest = request
            self.usingLiveSpeech = true
            self.isRecording = true
            self.speechDetected = false
            self.voiceLevel = 0
            self.lastSpeechUpdate = nil
            self.awaitingTurnDecision = false
            self.waitingForMoreThought = false
            self.lastCheckedText = ""
            if !bargeInPrefix.isEmpty {
                self.appState.voiceClient.livePartialText = bargeInPrefix
                self.speechDetected = true
                self.lastSpeechUpdate = Date()
            } else {
                self.appState.voiceClient.livePartialText = ""
            }

            let task = Self.startRecognitionTask(recognizer: recognizer, request: request) { formatted, isFinal, hasError in
                Task { @MainActor in
                    guard isRecording && usingLiveSpeech && !appState.isAssistantSpeaking else { return }
                    if let text = formatted, !text.isEmpty {
                        let combined = bargeInPrefix.isEmpty ? text : "\(bargeInPrefix) \(text)"
                        let changed = combined != appState.voiceClient.livePartialText
                        appState.voiceClient.livePartialText = combined
                        speechDetected = true
                        if changed {
                            lastSpeechUpdate = Date()
                            waitingForMoreThought = false
                            lastCheckedText = ""
                        }
                        if isFinal && !awaitingTurnDecision && !appState.voiceClient.isAwaitingReply {
                            submitPartialTranscript(combined, silenceMs: 3600)
                            return
                        }
                    }
                    if hasError && !awaitingTurnDecision && !appState.voiceClient.isAwaitingReply {
                        let pending = appState.voiceClient.livePartialText.trimmingCharacters(in: .whitespacesAndNewlines)
                        if !pending.isEmpty {
                            submitPartialTranscript(pending, silenceMs: 3200)
                        } else {
                            // Simulator / unavailable Siri dictation errors immediately with no words:
                            // fall back cleanly to Whisper WAV instead of looping.
                            speechRecognizerUnavailable = true
                            cancelActiveRecording()
                            startFallbackWAVRecording()
                        }
                    }
                }
            }
            self.recognitionTask = task
            startSemanticTurnLoop()
        } catch {
            cancelActiveRecording()
            startFallbackWAVRecording()
        }
    }

    private nonisolated static func installAudioTap(
        on inputNode: AVAudioInputNode,
        format: AVAudioFormat,
        request: SFSpeechAudioBufferRecognitionRequest,
        onLevel: @escaping @Sendable (CGFloat) -> Void
    ) {
        inputNode.removeTap(onBus: 0)
        inputNode.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            request.append(buffer)
            guard let channelData = buffer.floatChannelData?[0] else { return }
            let frames = Int(buffer.frameLength)
            guard frames > 0 else { return }
            var sum: Float = 0
            for i in 0..<frames {
                let sample = channelData[i]
                sum += sample * sample
            }
            let rms = sqrt(sum / Float(frames))
            let db = 20.0 * log10(max(rms, 1e-6))
            let normalized = CGFloat(max(0, min(1, (db + 55.0) / 45.0)))
            onLevel(normalized)
        }
    }

    private func startSemanticTurnLoop() {
        turnCheckTask?.cancel()
        turnCheckTask = Task { @MainActor in
            while !Task.isCancelled && isRecording && usingLiveSpeech {
                let currentText = appState.voiceClient.livePartialText
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                if !currentText.isEmpty,
                   let lastUpdate = lastSpeechUpdate,
                   !awaitingTurnDecision,
                   !appState.voiceClient.isAwaitingReply,
                   !appState.isAssistantSpeaking
                {
                    let silenceMs = Int(Date().timeIntervalSince(lastUpdate) * 1000)
                    if !waitingForMoreThought && silenceMs >= 1500 && currentText != lastCheckedText {
                        submitPartialTranscript(currentText, silenceMs: silenceMs)
                    } else if waitingForMoreThought && silenceMs >= 3600 {
                        submitPartialTranscript(currentText, silenceMs: silenceMs)
                    }
                }
                try? await Task.sleep(for: .milliseconds(150))
            }
        }
    }

    private func submitPartialTranscript(_ text: String, silenceMs: Int) {
        awaitingTurnDecision = true
        lastCheckedText = text
        Task {
            do {
                try await appState.voiceClient.sendPartialTranscript(text, silenceMs: silenceMs)
            } catch {
                awaitingTurnDecision = false
            }
        }
    }

    // MARK: - Fallback AVAudioRecorder + Whisper WAV Capture

    private func startFallbackWAVRecording() {
        let audioSession = AVAudioSession.sharedInstance()
        do {
            try audioSession.setCategory(.playAndRecord, mode: .voiceChat, options: [.defaultToSpeaker, .allowBluetooth])
            try audioSession.setActive(true)
            let url = FileManager.default.temporaryDirectory.appendingPathComponent("zaum-voice-\(UUID().uuidString).wav")
            let settings: [String: Any] = [
                AVFormatIDKey: Int(kAudioFormatLinearPCM),
                AVSampleRateKey: 16000,
                AVNumberOfChannelsKey: 1,
                AVLinearPCMBitDepthKey: 16,
                AVLinearPCMIsFloatKey: false,
            ]
            let rec = try AVAudioRecorder(url: url, settings: settings)
            rec.isMeteringEnabled = true
            rec.record()
            self.recordingURL = url
            self.recorder = rec
            self.usingLiveSpeech = false
            self.isRecording = true
            self.speechDetected = false
            self.voiceLevel = 0
            self.startVADLoop(for: rec)
        } catch {
            handsFreeActive = false
            appState.errorMessage = "Audio capture unavailable: \(error.localizedDescription)"
        }
    }

    private func startVADLoop(for rec: AVAudioRecorder) {
        vadTask?.cancel()
        vadTask = Task { @MainActor in
            let minSpeechSeconds: TimeInterval = 0.35
            let silenceToSendSeconds: TimeInterval = 1.35
            var noiseFloorDb: Float = -45.0
            var calibrated = false
            var calibrationSamples: [Float] = []
            var speechStart: Date?
            var lastVoice: Date?

            while !Task.isCancelled && isRecording && recorder === rec {
                rec.updateMeters()
                let power = rec.averagePower(forChannel: 0)

                // Calibrate room noise floor during the first 400ms (4 samples).
                if !calibrated {
                    if power > -120.0 {
                        calibrationSamples.append(power)
                    }
                    if calibrationSamples.count >= 4 {
                        let sorted = calibrationSamples.sorted()
                        let median = sorted[sorted.count / 2]
                        noiseFloorDb = max(-55.0, min(-18.0, median))
                        calibrated = true
                    }
                    try? await Task.sleep(for: .milliseconds(100))
                    continue
                }

                let startThreshold = min(-10.0, noiseFloorDb + 8.5)
                let continueThreshold = min(-12.0, noiseFloorDb + 4.5)
                let normalized = CGFloat(max(0, min(1, (power - noiseFloorDb) / 28.0)))
                voiceLevel = normalized

                let now = Date()
                if !speechDetected {
                    if power > startThreshold {
                        speechDetected = true
                        speechStart = now
                        lastVoice = now
                    } else if power > -120.0 {
                        // Slowly track ambient noise floor while idle.
                        noiseFloorDb = max(-55.0, min(-18.0, noiseFloorDb * 0.92 + power * 0.08))
                    }
                } else {
                    if power > continueThreshold {
                        lastVoice = now
                    } else if let start = speechStart, let last = lastVoice {
                        if now.timeIntervalSince(start) >= minSpeechSeconds,
                           now.timeIntervalSince(last) >= silenceToSendSeconds
                        {
                            finishAndSendRecording()
                            return
                        }
                    }
                }
                try? await Task.sleep(for: .milliseconds(100))
            }
        }
    }

    private func finishAndSendRecording() {
        vadTask?.cancel()
        vadTask = nil
        recorder?.stop()
        recorder = nil
        isRecording = false
        speechDetected = false
        voiceLevel = 0
        if let url = recordingURL, let data = try? Data(contentsOf: url) {
            try? FileManager.default.removeItem(at: url)
            recordingURL = nil
            Task {
                try? await appState.voiceClient.sendAudio(data, mimeType: "audio/wav")
            }
        }
    }
}
