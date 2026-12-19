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
    @State private var micPermissionGranted: Bool = false
    @State private var speechRecognizerUnavailable: Bool = false
    @State private var openGraceTask: Task<Void, Never>?
    @State private var hasRequestedOpening: Bool = false
    @State private var showResetMemoryConfirm: Bool = false
    @State private var showDrawer: Bool = false
    @State private var drawerTab: Int = 0
    @State private var presenceSeed: Double = Double(Calendar.current.component(.hour, from: Date()) * 17 + Calendar.current.component(.minute, from: Date())) / 408.0

    // Fallback AVAudioRecorder + Whisper WAV state
    @State private var recorder: AVAudioRecorder?
    @State private var recordingURL: URL?
    @State private var vadTask: Task<Void, Never>?

    private var palette: BrandPalette { BrandPalette(config: appState.brand) }

    private var activeCaption: String {
        let partial = appState.voiceClient.livePartialText.trimmingCharacters(in: .whitespacesAndNewlines)
        if !partial.isEmpty {
            return partial
        }
        return appState.voiceClient.transcript.last(where: { $0.role == .zaum })?.text ?? ""
    }

    private var isCaptionFromUser: Bool {
        !appState.voiceClient.livePartialText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    var body: some View {
        let activeLevel = appState.isAssistantSpeaking ? appState.bargeInVoiceLevel : voiceLevel
        ZStack {
            palette.background.ignoresSafeArea()
            RadialGradient(
                colors: [orbColor.opacity(0.16), palette.accentSecondary.opacity(0.05), .clear],
                center: .center,
                startRadius: 24,
                endRadius: 380
            )
            .ignoresSafeArea()
            .animation(.easeInOut(duration: 0.6), value: orbColor)

            // Full-screen pure presence — zero buttons, zero chrome
            VStack(spacing: 0) {
                Spacer()

                PresenceBeingView(
                    primaryColor: orbColor,
                    secondaryColor: palette.accentSecondary,
                    level: activeLevel,
                    isListening: isRecording || speechDetected,
                    isThinking: appState.voiceClient.isAwaitingReply && !isRecording,
                    isSpeaking: appState.isAssistantSpeaking,
                    isMuted: !handsFreeActive && !appState.isAssistantSpeaking && !appState.voiceClient.isAwaitingReply,
                    seed: presenceSeed
                )
                .frame(width: 280, height: 280)
                .contentShape(Circle())
                .onTapGesture {
                    handleOrbTap()
                }
                .accessibilityLabel(orbCaption)

                // Soft fading live caption — auto-scrolls smoothly so long turns never clip
                ScrollViewReader { captionProxy in
                    ScrollView(.vertical, showsIndicators: false) {
                        VStack(spacing: 0) {
                            Text(activeCaption)
                                .font(.system(size: 18, weight: .light, design: .default))
                                .lineSpacing(5)
                                .multilineTextAlignment(.center)
                                .foregroundStyle(isCaptionFromUser ? palette.textSecondary : palette.textPrimary.opacity(0.92))
                                .fixedSize(horizontal: false, vertical: true)
                                .frame(maxWidth: .infinity)
                            Color.clear
                                .frame(height: 1)
                                .id("caption-bottom")
                        }
                        .padding(.horizontal, 28)
                        .padding(.vertical, 8)
                    }
                    .frame(maxHeight: 190)
                    .opacity(activeCaption.isEmpty ? 0 : 1)
                    .animation(.easeInOut(duration: 0.35), value: activeCaption)
                    .onChange(of: activeCaption) { _, _ in
                        withAnimation(.easeOut(duration: 0.2)) {
                            captionProxy.scrollTo("caption-bottom", anchor: .bottom)
                        }
                    }
                }

                Spacer()

                // Whisper-quiet hairline affordance to pull up the drawer
                Capsule()
                    .fill(.white.opacity(0.16))
                    .frame(width: 38, height: 4)
                    .padding(.vertical, 14)
                    .contentShape(Rectangle())
                    .onTapGesture {
                        showDrawer = true
                    }
                    .accessibilityLabel("Open conversation and controls")
            }
            .contentShape(Rectangle())
            .gesture(
                DragGesture(minimumDistance: 28, coordinateSpace: .local)
                    .onEnded { value in
                        if value.translation.height < -44 {
                            showDrawer = true
                        }
                    }
            )
        }
        .sheet(isPresented: $showDrawer) {
            powerDrawerSheet
                .presentationDetents([.large])
                .presentationDragIndicator(.visible)
                .presentationBackground(palette.background)
        }
        .onChange(of: appState.selectedTab) { _, tab in
            if tab == 0 && showDrawer {
                showDrawer = false
            }
        }
        .onAppear {
            UIApplication.shared.isIdleTimerDisabled = handsFreeActive
            appState.enableVoiceBargeIn = handsFreeActive
            appState.onBeforeAssistantSpeech = {
                if isRecording {
                    cancelActiveRecording()
                }
            }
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
            appState.voiceClient.onVoiceSampleRequested = {
                guard let wav = OwnerVoiceRingBuffer.shared.exportWAV() else { return }
                Task {
                    try? await appState.voiceClient.sendVoiceSample(wav, mimeType: "audio/wav")
                }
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
        .alert("Reset \(appState.brand.identity.appName) Memory?", isPresented: $showResetMemoryConfirm) {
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
    }

    private var powerDrawerSheet: some View {
        @Bindable var state = appState
        return TabView(selection: $drawerTab) {
            NavigationStack {
                ZStack {
                    palette.background.ignoresSafeArea()
                    VStack(spacing: 0) {
                        statusBar
                        ScrollViewReader { proxy in
                            ScrollView {
                                LazyVStack(alignment: .leading, spacing: 14) {
                                    if appState.voiceClient.transcript.isEmpty && appState.voiceClient.livePartialText.isEmpty {
                                        emptyHero
                                    }
                                    ForEach(appState.voiceClient.transcript) { item in
                                        transcriptBubble(item)
                                            .id(item.id)
                                    }
                                    if !appState.voiceClient.livePartialText.isEmpty {
                                        liveStreamingBubble(appState.voiceClient.livePartialText)
                                            .id("live-partial-bubble")
                                    }
                                }
                                .padding(.horizontal, 16)
                                .padding(.vertical, 14)
                            }
                            .onChange(of: appState.voiceClient.transcript.count) {
                                if let last = appState.voiceClient.transcript.last {
                                    withAnimation {
                                        proxy.scrollTo(last.id, anchor: .bottom)
                                    }
                                }
                            }
                        }
                        composerBar
                    }
                }
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) {
                        Button("Done") { showDrawer = false }
                            .foregroundStyle(palette.accent)
                    }
                    ToolbarItem(placement: .principal) {
                        Text("Transcript")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(palette.textPrimary)
                    }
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
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(palette.textPrimary)
                        }
                    }
                    ToolbarItem(placement: .topBarTrailing) {
                        Button {
                            state.speechOutputEnabled.toggle()
                        } label: {
                            Image(systemName: state.speechOutputEnabled ? "speaker.wave.2.fill" : "speaker.slash.fill")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(state.speechOutputEnabled ? palette.accentSecondary : palette.textSecondary)
                        }
                    }
                }
            }
            .tabItem {
                Label("Chat", systemImage: "text.bubble")
            }
            .tag(0)

            ConsoleView()
                .tabItem {
                    Label("Console", systemImage: "shield.lefthalf.filled")
                }
                .tag(1)

            SomaWitnessView()
                .tabItem {
                    Label("Soma", systemImage: "sensor.tag.radiowaves.forward.fill")
                }
                .tag(2)

            OnboardingView(isSettingsMode: true)
                .tabItem {
                    Label("Brand & Pair", systemImage: "slider.horizontal.3")
                }
                .tag(3)
        }
        .tint(palette.accent)
    }

    private var emptyHero: some View {
        VStack(spacing: 12) {
            BrandSigil(config: appState.brand, size: 58)
            Text(appState.brand.identity.tagline)
                .font(.subheadline)
                .foregroundStyle(palette.textSecondary)
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 56)
        .padding(.bottom, 24)
    }

    private var statusBar: some View {
        HStack {
            BrandStatusPill(text: statusText, dotColor: statusColor, palette: palette)
            Spacer()
            if handsFreeActive {
                Button {
                    stopHandsFree()
                } label: {
                    Label("Mute", systemImage: "mic.slash.fill")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(palette.textSecondary)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(Capsule().fill(palette.surfaceElevated))
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
    }

    private var statusColor: Color {
        switch appState.voiceClient.connectionState {
        case .live: return palette.listening
        case .connecting: return palette.warning
        case .failed: return palette.recording
        case .disconnected: return palette.textSecondary
        }
    }

    private var statusText: String {
        switch appState.voiceClient.connectionState {
        case .live(let mode): return "LIVE · \(mode.uppercased())"
        case .connecting: return "CONNECTING…"
        case .failed(let msg): return "ERROR: \(msg)"
        case .disconnected: return "DISCONNECTED"
        }
    }

    @ViewBuilder
    private func transcriptBubble(_ item: VoiceTranscriptItem) -> some View {
        let isUser = item.role == .you
        let speakerLabel = isUser ? "YOU" : (item.role == .zaum ? appState.brand.identity.assistantName.uppercased() : "SYSTEM")
        HStack {
            if isUser { Spacer(minLength: 40) }
            VStack(alignment: .leading, spacing: 5) {
                Text(speakerLabel)
                    .font(.caption2.weight(.bold))
                    .tracking(0.8)
                    .foregroundStyle(isUser ? .white.opacity(0.78) : palette.accentSecondary)
                Text(item.text)
                    .font(.body)
                    .foregroundStyle(isUser ? .white : palette.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 11)
            .background(
                Group {
                    if isUser {
                        RoundedRectangle(cornerRadius: 18, style: .continuous)
                            .fill(
                                LinearGradient(
                                    colors: [palette.accent, palette.accent.opacity(0.82)],
                                    startPoint: .topLeading,
                                    endPoint: .bottomTrailing
                                )
                            )
                    } else {
                        RoundedRectangle(cornerRadius: 18, style: .continuous)
                            .fill(palette.surface.opacity(0.92))
                            .overlay(
                                RoundedRectangle(cornerRadius: 18, style: .continuous)
                                    .strokeBorder(.white.opacity(0.09), lineWidth: 1)
                            )
                    }
                }
            )
            if !isUser { Spacer(minLength: 40) }
        }
    }

    @ViewBuilder
    private func liveStreamingBubble(_ text: String) -> some View {
        HStack {
            Spacer(minLength: 40)
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 6) {
                    Circle()
                        .fill(waitingForMoreThought ? palette.warning : palette.recording)
                        .frame(width: 6, height: 6)
                    Text(waitingForMoreThought ? "YOU · GO ON…" : "YOU · LIVE")
                        .font(.caption2.weight(.bold))
                        .tracking(0.8)
                        .foregroundStyle(palette.textSecondary)
                }
                Text(text)
                    .font(.body)
                    .foregroundStyle(palette.textPrimary)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 11)
            .background(
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .fill(palette.accent.opacity(0.18))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .strokeBorder(palette.accent.opacity(0.55), style: StrokeStyle(lineWidth: 1, dash: [5, 3]))
            )
        }
    }

    private var voiceOrbDeck: some View {
        let activeLevel = appState.isAssistantSpeaking ? appState.bargeInVoiceLevel : voiceLevel
        return VStack(spacing: 8) {
            Button {
                handleOrbTap()
            } label: {
                AuroraVoiceOrb(
                    color: orbColor,
                    secondaryColor: palette.accentSecondary,
                    level: activeLevel,
                    icon: orbIcon,
                    isActive: isRecording || appState.isAssistantSpeaking,
                    isThinking: appState.voiceClient.isAwaitingReply && !isRecording
                )
            }
            .buttonStyle(.plain)
            .accessibilityLabel(orbCaption)

            Text(orbCaption)
                .font(.caption.weight(.medium))
                .foregroundStyle(speechDetected ? palette.recording : palette.textSecondary)
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 4)
        .padding(.bottom, 6)
    }

    private var orbColor: Color {
        if waitingForMoreThought { return palette.warning }
        if speechDetected { return palette.recording }
        if isRecording { return palette.listening }
        if appState.isAssistantSpeaking { return palette.speaking }
        if appState.voiceClient.isAwaitingReply { return palette.accent }
        return palette.accent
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
        HStack(spacing: 10) {
            TextField("Message \(appState.brand.identity.assistantName)…", text: $draftText)
                .padding(.horizontal, 14)
                .padding(.vertical, 10)
                .background(
                    Capsule()
                        .fill(palette.surfaceElevated.opacity(0.95))
                        .overlay(Capsule().strokeBorder(.white.opacity(0.1), lineWidth: 1))
                )
                .foregroundStyle(palette.textPrimary)
                .onSubmit { sendTextTurn() }

            Button {
                sendTextTurn()
            } label: {
                Image(systemName: "arrow.up.circle.fill")
                    .font(.system(size: 32))
                    .foregroundStyle(
                        draftText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                            ? palette.textSecondary.opacity(0.45)
                            : palette.accent
                    )
            }
            .disabled(draftText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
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
            try? await Task.sleep(for: .milliseconds(250))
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
        // Fast synchronous path once permissions are already granted (eliminates handoff gap on barge-in).
        if micPermissionGranted,
           !speechRecognizerUnavailable,
           SFSpeechRecognizer.authorizationStatus() == .authorized,
           let recognizer = SFSpeechRecognizer(locale: Locale.current),
           recognizer.isAvailable
        {
            startLiveSpeechRecognition(recognizer: recognizer)
            return
        }
        Task { @MainActor in
            let granted = await Self.requestRecordPermission()
            guard granted else {
                handsFreeActive = false
                appState.errorMessage = "Microphone permission is required for voice capture."
                return
            }
            micPermissionGranted = true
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
            try audioSession.setCategory(.playAndRecord, mode: .voiceChat, options: [.defaultToSpeaker, .allowBluetooth, .allowBluetoothA2DP])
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
            if db > -46.0 {
                OwnerVoiceRingBuffer.shared.append(
                    samples: channelData,
                    count: frames,
                    sampleRate: format.sampleRate
                )
            }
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
                    let pauseThreshold = appState.isUsingHeadphones ? 1150 : 950
                    let longThreshold = appState.isUsingHeadphones ? 2500 : 2300
                    if !waitingForMoreThought && silenceMs >= pauseThreshold && currentText != lastCheckedText {
                        submitPartialTranscript(currentText, silenceMs: silenceMs)
                    } else if waitingForMoreThought && silenceMs >= longThreshold {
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
            try audioSession.setCategory(.playAndRecord, mode: .voiceChat, options: [.defaultToSpeaker, .allowBluetooth, .allowBluetoothA2DP])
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

/// Rolling in-RAM 16 kHz mono Int16 ring buffer of clean owner mic speech (~60 s max).
/// Raw audio never leaves the device during normal chat; it is exported as WAV only when
/// the server sends `request_voice_sample` after explicit owner consent to clone their voice.
final class OwnerVoiceRingBuffer: @unchecked Sendable {
    static let shared = OwnerVoiceRingBuffer()

    private let lock = NSLock()
    private let targetSampleRate: Double = 16_000
    private let maxSamples: Int = 16_000 * 60
    private var ring: [Int16] = []
    private var writeIndex: Int = 0
    private var isFull: Bool = false

    private init() {
        ring.reserveCapacity(16_000 * 15)
    }

    func append(samples: UnsafePointer<Float>, count: Int, sampleRate: Double) {
        guard count > 0, sampleRate > 0 else { return }
        let stride = max(1, Int((sampleRate / targetSampleRate).rounded()))
        lock.lock()
        defer { lock.unlock() }
        var i = 0
        while i < count {
            let clamped = max(-1.0, min(1.0, samples[i]))
            let pcm = Int16(clamped * Float(Int16.max))
            if ring.count < maxSamples {
                ring.append(pcm)
            } else {
                ring[writeIndex] = pcm
                writeIndex = (writeIndex + 1) % maxSamples
                isFull = true
            }
            i += stride
        }
    }

    func exportWAV() -> Data? {
        lock.lock()
        let ordered: [Int16]
        if isFull {
            ordered = Array(ring[writeIndex..<maxSamples]) + Array(ring[0..<writeIndex])
        } else {
            ordered = ring
        }
        lock.unlock()

        // Require at least ~1.5 seconds of captured owner speech
        guard ordered.count >= 24_000 else { return nil }

        let sampleRate = UInt32(targetSampleRate)
        let channels: UInt16 = 1
        let bitsPerSample: UInt16 = 16
        let byteRate = sampleRate * UInt32(channels) * UInt32(bitsPerSample / 8)
        let blockAlign = channels * (bitsPerSample / 8)
        let dataSize = UInt32(ordered.count * MemoryLayout<Int16>.size)
        let riffSize = UInt32(36) + dataSize

        var wav = Data(capacity: 44 + Int(dataSize))
        wav.append(contentsOf: "RIFF".utf8)
        wav.append(Self.le32(riffSize))
        wav.append(contentsOf: "WAVE".utf8)
        wav.append(contentsOf: "fmt ".utf8)
        wav.append(Self.le32(16))
        wav.append(Self.le16(1)) // PCM
        wav.append(Self.le16(channels))
        wav.append(Self.le32(sampleRate))
        wav.append(Self.le32(byteRate))
        wav.append(Self.le16(blockAlign))
        wav.append(Self.le16(bitsPerSample))
        wav.append(contentsOf: "data".utf8)
        wav.append(Self.le32(dataSize))
        ordered.withUnsafeBufferPointer { ptr in
            if let base = ptr.baseAddress {
                wav.append(UnsafeBufferPointer(start: UnsafeRawPointer(base).assumingMemoryBound(to: UInt8.self), count: Int(dataSize)))
            }
        }
        return wav
    }

    private static func le16(_ v: UInt16) -> Data {
        var le = v.littleEndian
        return Data(bytes: &le, count: 2)
    }

    private static func le32(_ v: UInt32) -> Data {
        var le = v.littleEndian
        return Data(bytes: &le, count: 4)
    }
}
