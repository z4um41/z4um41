import Foundation
import Observation

public struct VoiceTranscriptItem: Identifiable, Equatable, Sendable {
    public enum Role: String, Sendable {
        case you
        case zaum
        case system
    }

    public let id: UUID
    public let role: Role
    public let text: String
    public let audioData: Data?
    public let timestamp: Date

    public init(id: UUID = UUID(), role: Role, text: String, audioData: Data? = nil, timestamp: Date = Date()) {
        self.id = id
        self.role = role
        self.text = text
        self.audioData = audioData
        self.timestamp = timestamp
    }
}

public enum VoiceConnectionState: Equatable, Sendable {
    case disconnected
    case connecting
    case live(mode: String)
    case failed(String)
}

@MainActor
@Observable
public final class VoiceFaceClient {
    public private(set) var connectionState: VoiceConnectionState = .disconnected
    public private(set) var transcript: [VoiceTranscriptItem] = []
    public private(set) var isAwaitingReply: Bool = false
    public var livePartialText: String = ""
    public private(set) var lastTurnWaitReason: String?
    public private(set) var lastSuggestedWaitMs: Int?
    public var onAssistantSpeech: (@MainActor (String, Data?) -> Void)?
    public var onReady: (@MainActor () -> Void)?
    public var onResetAck: (@MainActor (String) -> Void)?
    public var onTurnWait: (@MainActor (String, Int) -> Void)?
    public var onTurnIgnore: (@MainActor (String) -> Void)?
    public var onVoiceSampleRequested: (@MainActor () -> Void)?

    private var task: URLSessionWebSocketTask?
    private var receiveTask: Task<Void, Never>?
    private var lastFaceBaseURL: URL?
    private var lastContextual: Bool = false
    private var pendingAudioItemID: UUID?
    private var pendingPartialText: String?
    private let session: URLSession

    public init(session: URLSession = .shared) {
        self.session = session
    }

    public static func webSocketURL(from faceBaseURL: URL, contextual: Bool = false) throws -> URL {
        guard var components = URLComponents(url: faceBaseURL, resolvingAgainstBaseURL: false) else {
            throw ZaumAPIError.invalidURL(faceBaseURL.absoluteString)
        }
        switch components.scheme?.lowercased() {
        case "https":
            components.scheme = "wss"
        case "http":
            components.scheme = "ws"
        case "ws", "wss":
            break
        default:
            throw ZaumAPIError.invalidURL(faceBaseURL.absoluteString)
        }
        let basePath = components.path.hasSuffix("/") ? String(components.path.dropLast()) : components.path
        components.path = basePath + "/ws/voice"
        if contextual {
            var items = components.queryItems ?? []
            items.append(URLQueryItem(name: "mode", value: "contextual"))
            components.queryItems = items
        }
        guard let wsURL = components.url else {
            throw ZaumAPIError.invalidURL(faceBaseURL.absoluteString)
        }
        return wsURL
    }

    public func connect(faceBaseURL: URL, contextual: Bool = false) {
        disconnect()
        lastFaceBaseURL = faceBaseURL
        lastContextual = contextual
        do {
            let wsURL = try Self.webSocketURL(from: faceBaseURL, contextual: contextual)
            connectionState = .connecting
            let ws = session.webSocketTask(with: wsURL)
            self.task = ws
            ws.resume()
            receiveTask = Task { [weak self] in
                await self?.listen(on: ws)
            }
        } catch {
            connectionState = .failed(error.localizedDescription)
        }
    }

    private func ensureConnectedTask() -> URLSessionWebSocketTask? {
        if let task {
            switch connectionState {
            case .live, .connecting:
                return task
            case .disconnected, .failed:
                break
            }
        }
        if let url = lastFaceBaseURL {
            connect(faceBaseURL: url, contextual: lastContextual)
            return task
        }
        return nil
    }

    public func clearLocalTranscript() {
        transcript = []
        livePartialText = ""
        pendingPartialText = nil
        pendingAudioItemID = nil
    }

    public func updateLatestZaumTranscript(text: String) {
        guard let idx = transcript.lastIndex(where: { $0.role == .zaum }) else { return }
        let existing = transcript[idx]
        transcript[idx] = VoiceTranscriptItem(
            id: existing.id,
            role: existing.role,
            text: text,
            audioData: existing.audioData,
            timestamp: existing.timestamp
        )
    }

    public func disconnect() {
        receiveTask?.cancel()
        receiveTask = nil
        task?.cancel(with: .normalClosure, reason: nil)
        task = nil
        isAwaitingReply = false
        pendingAudioItemID = nil
        pendingPartialText = nil
        livePartialText = ""
        lastTurnWaitReason = nil
        lastSuggestedWaitMs = nil
        connectionState = .disconnected
    }

    public func sendText(_ text: String, txnId: String = UUID().uuidString) async throws {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let ws = ensureConnectedTask() else { return }
        transcript.append(VoiceTranscriptItem(role: .you, text: trimmed))
        isAwaitingReply = true
        let payload: [String: String] = ["type": "text", "text": trimmed, "txn_id": txnId]
        let data = try JSONEncoder().encode(payload)
        let str = String(decoding: data, as: UTF8.self)
        do {
            try await ws.send(.string(str))
        } catch {
            isAwaitingReply = false
            throw error
        }
    }

    @discardableResult
    internal func beginPendingAudioPlaceholder() -> UUID {
        let placeholder = VoiceTranscriptItem(role: .you, text: "Transcribing…")
        pendingAudioItemID = placeholder.id
        transcript.append(placeholder)
        isAwaitingReply = true
        return placeholder.id
    }

    public func sendAudio(_ audio: Data, mimeType: String = "audio/wav", txnId: String = UUID().uuidString) async throws {
        guard !audio.isEmpty, let ws = ensureConnectedTask() else { return }
        _ = beginPendingAudioPlaceholder()
        let payload: [String: String] = [
            "type": "audio",
            "audio_b64": audio.base64EncodedString(),
            "mime_type": mimeType,
            "txn_id": txnId,
        ]
        let data = try JSONEncoder().encode(payload)
        do {
            try await ws.send(.string(String(decoding: data, as: UTF8.self)))
        } catch {
            isAwaitingReply = false
            if let pid = pendingAudioItemID, let idx = transcript.firstIndex(where: { $0.id == pid }) {
                transcript[idx] = VoiceTranscriptItem(id: pid, role: .system, text: "Audio send failed — tap to retry")
            }
            pendingAudioItemID = nil
            throw error
        }
    }

    public func sendPartialTranscript(_ text: String, silenceMs: Int, txnId: String = UUID().uuidString) async throws {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let ws = ensureConnectedTask() else { return }
        livePartialText = trimmed
        pendingPartialText = trimmed
        isAwaitingReply = true
        struct PartialTranscriptPayload: Encodable {
            let type: String
            let text: String
            let silence_ms: Int
            let txn_id: String
        }
        let payload = PartialTranscriptPayload(
            type: "partial_transcript",
            text: trimmed,
            silence_ms: max(0, silenceMs),
            txn_id: txnId
        )
        let data = try JSONEncoder().encode(payload)
        do {
            try await ws.send(.string(String(decoding: data, as: UTF8.self)))
        } catch {
            isAwaitingReply = false
            pendingPartialText = nil
            throw error
        }
    }

    public func sendOpen(immediateText: String? = nil) async throws {
        guard let ws = ensureConnectedTask() else { return }
        let now = Date()
        let timeFmt = DateFormatter()
        timeFmt.timeStyle = .short
        timeFmt.dateStyle = .none
        let dayFmt = DateFormatter()
        dayFmt.dateFormat = "EEEE"
        var payload: [String: Any] = [
            "type": "open",
            "arrival_context": [
                "timezone": TimeZone.current.identifier,
                "local_time": timeFmt.string(from: now),
                "local_day": dayFmt.string(from: now),
                "language": Locale.current.identifier,
                "device": "ios",
            ],
        ]
        if let immediate = immediateText?.trimmingCharacters(in: .whitespacesAndNewlines), !immediate.isEmpty {
            payload["immediate_text"] = immediate
            isAwaitingReply = true
        }
        let data = try JSONSerialization.data(withJSONObject: payload)
        try await ws.send(.string(String(decoding: data, as: UTF8.self)))
    }

    public func sendReset(scope: String = "memory") async throws {
        guard let ws = ensureConnectedTask() else { return }
        let payload: [String: String] = ["type": "reset", "scope": scope]
        let data = try JSONEncoder().encode(payload)
        try await ws.send(.string(String(decoding: data, as: UTF8.self)))
    }

    public func sendVoiceSample(_ audio: Data, mimeType: String = "audio/wav") async throws {
        guard !audio.isEmpty, let ws = ensureConnectedTask() else { return }
        let payload: [String: String] = [
            "type": "voice_sample",
            "audio_b64": audio.base64EncodedString(),
            "mime_type": mimeType,
        ]
        let data = try JSONEncoder().encode(payload)
        try await ws.send(.string(String(decoding: data, as: UTF8.self)))
    }

    public func interrupt() async throws {
        guard let task else { return }
        let payload = #"{"type":"interrupt"}"#
        try await task.send(.string(payload))
    }

    private func listen(on ws: URLSessionWebSocketTask) async {
        while !Task.isCancelled {
            do {
                let message = try await ws.receive()
                let rawData: Data
                switch message {
                case .string(let text):
                    rawData = Data(text.utf8)
                case .data(let data):
                    rawData = data
                @unknown default:
                    continue
                }
                let event = try JSONDecoder().decode(VoiceEvent.self, from: rawData)
                handleEvent(event)
            } catch {
                if !Task.isCancelled {
                    connectionState = .failed(error.localizedDescription)
                }
                break
            }
        }
    }

    internal func handleEvent(_ event: VoiceEvent) {
        switch event.type {
        case "ready":
            connectionState = .live(mode: event.mode ?? "live")
            if transcript.isEmpty, let items = event.history, !items.isEmpty {
                transcript = items.map { item in
                    let role: VoiceTranscriptItem.Role = item.role == "user" ? .you : (item.role == "assistant" ? .zaum : .system)
                    return VoiceTranscriptItem(role: role, text: item.text)
                }
            }
            onReady?()
        case "opening":
            isAwaitingReply = false
            if event.silent == true {
                return
            }
            if let spoken = event.userText?.trimmingCharacters(in: .whitespacesAndNewlines), !spoken.isEmpty {
                transcript.append(VoiceTranscriptItem(role: .you, text: spoken))
            }
            let audio = event.audioB64.flatMap { Data(base64Encoded: $0) }
            if let text = event.text, !text.isEmpty {
                transcript.append(VoiceTranscriptItem(role: .zaum, text: text, audioData: audio))
                onAssistantSpeech?(text, audio)
            }
        case "reset_ack":
            isAwaitingReply = false
            clearLocalTranscript()
            onResetAck?(event.scope ?? "memory")
        case "greeting":
            connectionState = .live(mode: event.mode ?? "live")
            let audio = event.audioB64.flatMap { Data(base64Encoded: $0) }
            if let text = event.text ?? event.greeting, !text.isEmpty {
                transcript.append(VoiceTranscriptItem(role: .zaum, text: text, audioData: audio))
                onAssistantSpeech?(text, audio)
            }
        case "reply":
            isAwaitingReply = false
            lastTurnWaitReason = nil
            lastSuggestedWaitMs = nil
            if let pid = pendingAudioItemID,
               let idx = transcript.firstIndex(where: { $0.id == pid })
            {
                let spoken = event.userText?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                if !spoken.isEmpty {
                    transcript[idx] = VoiceTranscriptItem(id: pid, role: .you, text: spoken)
                } else {
                    transcript.remove(at: idx)
                }
                pendingAudioItemID = nil
            } else if let partial = pendingPartialText {
                let serverSpoken = event.userText?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                let spoken = serverSpoken.isEmpty ? partial : serverSpoken
                if !spoken.isEmpty {
                    transcript.append(VoiceTranscriptItem(role: .you, text: spoken))
                }
                pendingPartialText = nil
                livePartialText = ""
            }
            let text = event.text ?? ""
            let audio = event.audioB64.flatMap { Data(base64Encoded: $0) }
            if !text.isEmpty {
                transcript.append(VoiceTranscriptItem(role: .zaum, text: text, audioData: audio))
                onAssistantSpeech?(text, audio)
            }
        case "turn_wait":
            isAwaitingReply = false
            let reason = event.reason ?? "wait"
            let waitMs = event.suggestedWaitMs ?? 1200
            lastTurnWaitReason = reason
            lastSuggestedWaitMs = waitMs
            onTurnWait?(reason, waitMs)
        case "turn_ignore":
            isAwaitingReply = false
            pendingPartialText = nil
            livePartialText = ""
            lastTurnWaitReason = nil
            lastSuggestedWaitMs = nil
            onTurnIgnore?(event.reason ?? "ignore")
        case "request_voice_sample":
            onVoiceSampleRequested?()
        case "clear":
            isAwaitingReply = false
            pendingPartialText = nil
            livePartialText = ""
            lastTurnWaitReason = nil
            lastSuggestedWaitMs = nil
            transcript.append(VoiceTranscriptItem(role: .system, text: "Interrupted"))
        default:
            break
        }
    }
}
