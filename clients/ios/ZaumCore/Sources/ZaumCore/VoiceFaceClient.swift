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
    public var onAssistantSpeech: (@MainActor (String, Data?) -> Void)?

    private var task: URLSessionWebSocketTask?
    private var receiveTask: Task<Void, Never>?
    private let session: URLSession

    public init(session: URLSession = .shared) {
        self.session = session
    }

    public static func webSocketURL(from faceBaseURL: URL) throws -> URL {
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
        guard let wsURL = components.url else {
            throw ZaumAPIError.invalidURL(faceBaseURL.absoluteString)
        }
        return wsURL
    }

    public func connect(faceBaseURL: URL) {
        disconnect()
        do {
            let wsURL = try Self.webSocketURL(from: faceBaseURL)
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

    public func disconnect() {
        receiveTask?.cancel()
        receiveTask = nil
        task?.cancel(with: .normalClosure, reason: nil)
        task = nil
        connectionState = .disconnected
    }

    public func sendText(_ text: String, txnId: String = UUID().uuidString) async throws {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let task else { return }
        transcript.append(VoiceTranscriptItem(role: .you, text: trimmed))
        let payload: [String: String] = ["type": "text", "text": trimmed, "txn_id": txnId]
        let data = try JSONEncoder().encode(payload)
        let str = String(decoding: data, as: UTF8.self)
        try await task.send(.string(str))
    }

    public func sendAudio(_ audio: Data, mimeType: String = "audio/wav", txnId: String = UUID().uuidString) async throws {
        guard !audio.isEmpty, let task else { return }
        transcript.append(VoiceTranscriptItem(role: .you, text: "[Audio turn: \(audio.count) bytes]"))
        let payload: [String: String] = [
            "type": "audio",
            "audio_b64": audio.base64EncodedString(),
            "mime_type": mimeType,
            "txn_id": txnId,
        ]
        let data = try JSONEncoder().encode(payload)
        try await task.send(.string(String(decoding: data, as: UTF8.self)))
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
        case "greeting":
            connectionState = .live(mode: event.mode ?? "live")
            let audio = event.audioB64.flatMap { Data(base64Encoded: $0) }
            if let text = event.text ?? event.greeting, !text.isEmpty {
                transcript.append(VoiceTranscriptItem(role: .zaum, text: text, audioData: audio))
                onAssistantSpeech?(text, audio)
            }
        case "reply":
            let text = event.text ?? ""
            let audio = event.audioB64.flatMap { Data(base64Encoded: $0) }
            if !text.isEmpty {
                transcript.append(VoiceTranscriptItem(role: .zaum, text: text, audioData: audio))
                onAssistantSpeech?(text, audio)
            }
        case "clear":
            transcript.append(VoiceTranscriptItem(role: .system, text: "Interrupted"))
        default:
            break
        }
    }
}
