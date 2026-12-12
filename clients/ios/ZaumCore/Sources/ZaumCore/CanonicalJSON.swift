import CryptoKit
import Foundation

public enum CanonicalJSONError: Error, LocalizedError, Sendable {
    case nonFiniteNumber(Double)

    public var errorDescription: String? {
        switch self {
        case .nonFiniteNumber(let value):
            return "Cannot canonically serialize non-finite float \(value)"
        }
    }
}

/// Recursive JSON value guaranteeing exact key-sorted serialization matching Python `witness.store.canonical_json`.
public enum JSONValue: Codable, Equatable, Sendable {
    case null
    case bool(Bool)
    case int(Int)
    case double(Double)
    case string(String)
    case array([JSONValue])
    case object([String: JSONValue])

    public init(from decoder: any Decoder) throws {
        let container = try decoder.singleValueContainer()
        if container.decodeNil() {
            self = .null
        } else if let b = try? container.decode(Bool.self) {
            self = .bool(b)
        } else if let i = try? container.decode(Int.self) {
            self = .int(i)
        } else if let d = try? container.decode(Double.self) {
            self = .double(d)
        } else if let s = try? container.decode(String.self) {
            self = .string(s)
        } else if let a = try? container.decode([JSONValue].self) {
            self = .array(a)
        } else if let o = try? container.decode([String: JSONValue].self) {
            self = .object(o)
        } else {
            throw DecodingError.dataCorruptedError(in: container, debugDescription: "Unsupported JSONValue")
        }
    }

    public func encode(to encoder: any Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .null:
            try container.encodeNil()
        case .bool(let b):
            try container.encode(b)
        case .int(let i):
            try container.encode(i)
        case .double(let d):
            try container.encode(d)
        case .string(let s):
            try container.encode(s)
        case .array(let a):
            try container.encode(a)
        case .object(let o):
            try container.encode(o)
        }
    }
}

public enum CanonicalJSON {
    /// Serialize `JSONValue` matching Python `json.dumps(..., sort_keys=True, ensure_ascii=False, separators=(",", ":"))`.
    public static func serialize(_ value: JSONValue) throws -> String {
        switch value {
        case .null:
            return "null"
        case .bool(let b):
            return b ? "true" : "false"
        case .int(let i):
            return String(i)
        case .double(let d):
            guard d.isFinite else {
                throw CanonicalJSONError.nonFiniteNumber(d)
            }
            if d == 0.0 {
                return "0"
            }
            if d.rounded(.towardZero) == d, d >= -9_007_199_254_740_991, d <= 9_007_199_254_740_991 {
                return String(Int64(d))
            }
            return String(d)
        case .string(let s):
            return escapeString(s)
        case .array(let arr):
            let parts = try arr.map { try serialize($0) }
            return "[" + parts.joined(separator: ",") + "]"
        case .object(let dict):
            let parts = try dict.keys.sorted().map { key -> String in
                let serializedVal = try serialize(dict[key] ?? .null)
                return "\(escapeString(key)):\(serializedVal)"
            }
            return "{" + parts.joined(separator: ",") + "}"
        }
    }

    public static func serializeData(_ value: JSONValue) throws -> Data {
        Data(try serialize(value).utf8)
    }

    public static func sha256Hex(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    public static func sha256Hex(_ string: String) -> String {
        sha256Hex(Data(string.utf8))
    }

    private static func escapeString(_ s: String) -> String {
        var out = "\""
        out.reserveCapacity(s.count + 2)
        for scalar in s.unicodeScalars {
            switch scalar.value {
            case 0x22: out += "\\\""
            case 0x5C: out += "\\\\"
            case 0x08: out += "\\b"
            case 0x0C: out += "\\f"
            case 0x0A: out += "\\n"
            case 0x0D: out += "\\r"
            case 0x09: out += "\\t"
            case 0x00 ..< 0x20:
                out += String(format: "\\u%04x", scalar.value)
            default:
                out.unicodeScalars.append(scalar)
            }
        }
        out += "\""
        return out
    }
}
