import Foundation

public struct ProblemDetail: Codable, Equatable, Sendable, Error {
    public var type: String
    public var title: String
    public var status: Int
    public var detail: String
    public var instance: String?
}

public enum ZaumAPIError: Error, LocalizedError, Sendable {
    case invalidURL(String)
    case httpError(Int, String)
    case problem(ProblemDetail)

    public var errorDescription: String? {
        switch self {
        case .invalidURL(let raw):
            return "Invalid ZAUM URL: \(raw)"
        case .httpError(let code, let body):
            return "HTTP \(code): \(body)"
        case .problem(let p):
            return "\(p.title) (\(p.status)): \(p.detail)"
        }
    }
}

public struct APIConfiguration: Equatable, Sendable {
    public var apiBaseURL: URL
    public var faceBaseURL: URL
    public var bearerToken: String

    public init(apiBaseURL: URL, faceBaseURL: URL, bearerToken: String) {
        self.apiBaseURL = apiBaseURL
        self.faceBaseURL = faceBaseURL
        self.bearerToken = bearerToken
    }

    public var originHeaderValue: String {
        var components = URLComponents()
        components.scheme = apiBaseURL.scheme
        components.host = apiBaseURL.host
        components.port = apiBaseURL.port
        return components.string ?? apiBaseURL.absoluteString
    }
}

public struct ZaumAPIClient: Sendable {
    public let config: APIConfiguration
    private let session: URLSession

    public init(config: APIConfiguration, session: URLSession = .shared) {
        self.config = config
        self.session = session
    }

    public func healthz() async throws -> HealthResponse {
        try await request("GET", path: "/healthz", authenticated: false)
    }

    public func fetchConsole() async throws -> ConsoleSnapshot {
        try await request("GET", path: "/v1/console", authenticated: true)
    }

    @discardableResult
    public func decideAction(
        requestId: String,
        decision: ActionDecision,
        grantStanding: Bool,
        reason: String
    ) async throws -> [String: JSONValue] {
        struct Payload: Encodable {
            let operation: String
            let decision: String
            let grant_standing: Bool
            let reason: String
        }
        let encodedId = requestId.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? requestId
        let op = "ios-dec-\(encodedId)-\(Int(Date().timeIntervalSince1970 * 1000))"
        return try await request(
            "POST",
            path: "/v1/outside/action-requests/\(encodedId)/decision",
            body: Payload(operation: op, decision: decision.rawValue, grant_standing: grantStanding, reason: reason),
            authenticated: true
        )
    }

    @discardableResult
    public func setOutsideState(
        being: String,
        state: OutsideSleepState,
        reason: String
    ) async throws -> [String: JSONValue] {
        struct Payload: Encodable {
            let operation: String
            let state: String
            let reason: String
        }
        let encodedBeing = being.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? being
        let op = "ios-state-\(encodedBeing)-\(Int(Date().timeIntervalSince1970 * 1000))"
        return try await request(
            "PUT",
            path: "/v1/beings/\(encodedBeing)/outside-state",
            body: Payload(operation: op, state: state.rawValue, reason: reason),
            authenticated: true
        )
    }

    public func ingestSomaBatch(_ batch: SomaIngestBatch) async throws -> SomaIngestResponse {
        let data = try CanonicalJSON.serializeData(batch.toJSONValue())
        return try await requestWithOptionalBody("POST", path: "/v1/soma/observations", queryItems: [], bodyData: data, authenticated: true)
    }

    public func fetchSomaState(deviceId: String? = nil) async throws -> SomaLatestResponse {
        var queryItems: [URLQueryItem] = []
        if let deviceId {
            queryItems.append(URLQueryItem(name: "device_id", value: deviceId))
        }
        return try await request("GET", path: "/v1/soma/state", queryItems: queryItems, authenticated: true)
    }

    public func startConnectorOAuth(id: String, returnScheme: String = "zaum") async throws -> ConnectorConnectResponse {
        struct Payload: Encodable {
            let return_scheme: String
        }
        let encoded = id.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? id
        return try await request(
            "POST",
            path: "/v1/connectors/\(encoded)/connect",
            body: Payload(return_scheme: returnScheme),
            authenticated: true
        )
    }

    public func disconnectConnector(id: String) async throws -> ConnectorDisconnectResponse {
        struct Empty: Encodable {}
        let encoded = id.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? id
        return try await request(
            "POST",
            path: "/v1/connectors/\(encoded)/disconnect",
            body: Empty(),
            authenticated: true
        )
    }

    private func request<Response: Decodable>(
        _ method: String,
        path: String,
        queryItems: [URLQueryItem] = [],
        authenticated: Bool
    ) async throws -> Response {
        try await requestWithOptionalBody(method, path: path, queryItems: queryItems, bodyData: nil, authenticated: authenticated)
    }

    private func request<Body: Encodable, Response: Decodable>(
        _ method: String,
        path: String,
        queryItems: [URLQueryItem] = [],
        body: Body,
        authenticated: Bool
    ) async throws -> Response {
        let data = try JSONEncoder().encode(body)
        return try await requestWithOptionalBody(method, path: path, queryItems: queryItems, bodyData: data, authenticated: authenticated)
    }

    private func requestWithOptionalBody<Response: Decodable>(
        _ method: String,
        path: String,
        queryItems: [URLQueryItem],
        bodyData: Data?,
        authenticated: Bool
    ) async throws -> Response {
        var components = URLComponents(url: config.apiBaseURL, resolvingAgainstBaseURL: false)
        let basePath = components?.path.hasSuffix("/") == true ? String(components!.path.dropLast()) : (components?.path ?? "")
        components?.path = basePath + path
        if !queryItems.isEmpty {
            components?.queryItems = queryItems
        }
        guard let url = components?.url else {
            throw ZaumAPIError.invalidURL(path)
        }

        var req = URLRequest(url: url)
        req.httpMethod = method
        req.timeoutInterval = 15
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        if authenticated {
            req.setValue("Bearer \(config.bearerToken)", forHTTPHeaderField: "Authorization")
        }
        if method != "GET" && method != "HEAD" {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.setValue(config.originHeaderValue, forHTTPHeaderField: "Origin")
            req.httpBody = bodyData
        }

        let (data, response) = try await session.data(for: req)
        guard let http = response as? HTTPURLResponse else {
            throw ZaumAPIError.httpError(0, "Non-HTTP response")
        }
        guard (200 ..< 300).contains(http.statusCode) else {
            if let problem = try? JSONDecoder().decode(ProblemDetail.self, from: data) {
                throw ZaumAPIError.problem(problem)
            }
            let text = String(data: data, encoding: .utf8) ?? "<binary>"
            throw ZaumAPIError.httpError(http.statusCode, text)
        }
        return try JSONDecoder().decode(Response.self, from: data)
    }
}
