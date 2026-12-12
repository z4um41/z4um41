import AVFoundation
import SwiftUI
import ZaumCore

struct VoiceFaceView: View {
    @Environment(AppState.self) private var appState
    @State private var draftText: String = ""
    @State private var isRecording: Bool = false
    @State private var recorder: AVAudioRecorder?
    @State private var recordingURL: URL?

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
                        }
                        .padding()
                    }
                    .onChange(of: appState.voiceClient.transcript.count) {
                        if let last = appState.voiceClient.transcript.last {
                            withAnimation {
                                proxy.scrollTo(last.id, anchor: .bottom)
                            }
                        }
                    }
                }

                Divider()

                composerBar
            }
            .navigationTitle("Voice Face")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Toggle("TTS", isOn: $state.speechOutputEnabled)
                        .toggleStyle(.button)
                        .font(.caption)
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Reconnect") {
                        appState.connectVoice()
                    }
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
            Button("Interrupt") {
                Task { try? await appState.voiceClient.interrupt() }
            }
            .font(.caption)
            .buttonStyle(.bordered)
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

    private func bubbleColor(_ role: VoiceTranscriptItem.Role) -> Color {
        switch role {
        case .you: return Color.blue.opacity(0.25)
        case .zaum: return Color(.secondarySystemBackground)
        case .system: return Color.orange.opacity(0.2)
        }
    }

    private var composerBar: some View {
        HStack(spacing: 8) {
            Button {
                toggleRecording()
            } label: {
                Image(systemName: isRecording ? "stop.circle.fill" : "mic.circle.fill")
                    .font(.title2)
                    .foregroundStyle(isRecording ? .red : .accentColor)
            }
            .accessibilityLabel(isRecording ? "Stop Recording" : "Record Audio")

            TextField("Speak or type to ZAUM...", text: $draftText)
                .textFieldStyle(.roundedBorder)
                .onSubmit { sendTextTurn() }

            Button("Send") {
                sendTextTurn()
            }
            .buttonStyle(.borderedProminent)
            .disabled(draftText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
        .padding()
        .background(Color(.systemBackground))
    }

    private func sendTextTurn() {
        let msg = draftText
        draftText = ""
        Task {
            try? await appState.voiceClient.sendText(msg)
        }
    }

    private func toggleRecording() {
        if isRecording {
            recorder?.stop()
            recorder = nil
            isRecording = false
            if let url = recordingURL, let data = try? Data(contentsOf: url) {
                try? FileManager.default.removeItem(at: url)
                Task { try? await appState.voiceClient.sendAudio(data, mimeType: "audio/wav") }
            }
            return
        }

        let audioSession = AVAudioSession.sharedInstance()
        audioSession.requestRecordPermission { granted in
            Task { @MainActor in
                guard granted else {
                    appState.errorMessage = "Microphone permission is required for voice capture."
                    return
                }
                do {
                    try audioSession.setCategory(.playAndRecord, mode: .voiceChat, options: [.defaultToSpeaker])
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
                    rec.record()
                    self.recordingURL = url
                    self.recorder = rec
                    self.isRecording = true
                } catch {
                    appState.errorMessage = "Audio capture unavailable: \(error.localizedDescription)"
                }
            }
        }
    }
}
