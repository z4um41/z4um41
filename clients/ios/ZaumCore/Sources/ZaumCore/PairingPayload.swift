import Foundation

public enum PairingPayloadError: Error, Equatable, LocalizedError {
    case empty
    case invalidFormat
    case invalidEndpointURL

    public var errorDescription: String? {
        switch self {
        case .empty:
            return "QR code is empty."
        case .invalidFormat:
            return "Unrecognized QR code. Scan the Pair Phone QR from your ZAUM Owner Console."
        case .invalidEndpointURL:
            return "QR code contains an invalid API or Voice Face URL."
        }
    }
}

public struct PairingPayload: Equatable, Sendable {
    public let apiURL: String
    public let faceURL: String
    public let bearerToken: String?

    public init(apiURL: String, faceURL: String, bearerToken: String?) {
        self.apiURL = apiURL
        self.faceURL = faceURL
        self.bearerToken = bearerToken
    }

    public static func parse(_ raw: String) throws -> PairingPayload {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw PairingPayloadError.empty
        }

        if trimmed.hasPrefix("{") {
            return try parseJSON(trimmed)
        }
        if trimmed.lowercased().hasPrefix("zaum://") {
            return try parseURI(trimmed)
        }
        throw PairingPayloadError.invalidFormat
    }

    private struct RawJSON: Decodable {
        let api: String?
        let face: String?
        let token: String?
    }

    private static func parseJSON(_ text: String) throws -> PairingPayload {
        guard let data = text.data(using: .utf8),
              let decoded = try? JSONDecoder().decode(RawJSON.self, from: data),
              let rawAPI = decoded.api else {
            throw PairingPayloadError.invalidFormat
        }
        return try build(api: rawAPI, face: decoded.face, token: decoded.token)
    }

    private static func parseURI(_ text: String) throws -> PairingPayload {
        guard let components = URLComponents(string: text),
              components.scheme?.lowercased() == "zaum",
              let items = components.queryItems else {
            throw PairingPayloadError.invalidFormat
        }
        let lookup = Dictionary(items.compactMap { item -> (String, String)? in
            guard let val = item.value else { return nil }
            return (item.name.lowercased(), val)
        }, uniquingKeysWith: { _, latest in latest })
        guard let rawAPI = lookup["api"] else {
            throw PairingPayloadError.invalidFormat
        }
        return try build(api: rawAPI, face: lookup["face"], token: lookup["token"])
    }

    private static func build(api: String, face: String?, token: String?) throws -> PairingPayload {
        let cleanAPI = normalizeURL(api)
        guard isValidHTTPURL(cleanAPI) else {
            throw PairingPayloadError.invalidEndpointURL
        }
        let cleanFace: String
        if let rawFace = face?.trimmingCharacters(in: .whitespacesAndNewlines), !rawFace.isEmpty {
            cleanFace = normalizeURL(rawFace)
            guard isValidHTTPURL(cleanFace) else {
                throw PairingPayloadError.invalidEndpointURL
            }
        } else {
            cleanFace = cleanAPI
        }
        let cleanToken = token?.trimmingCharacters(in: .whitespacesAndNewlines)
        return PairingPayload(
            apiURL: cleanAPI,
            faceURL: cleanFace,
            bearerToken: (cleanToken?.isEmpty == false) ? cleanToken : nil
        )
    }

    private static func normalizeURL(_ raw: String) -> String {
        var out = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        while out.hasSuffix("/") {
            out.removeLast()
        }
        return out
    }

    private static func isValidHTTPURL(_ s: String) -> Bool {
        guard let url = URL(string: s),
              let scheme = url.scheme?.lowercased(),
              (scheme == "http" || scheme == "https"),
              let host = url.host,
              !host.isEmpty else {
            return false
        }
        return true
    }
}
