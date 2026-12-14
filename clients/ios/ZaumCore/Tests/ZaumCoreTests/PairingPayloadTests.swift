import XCTest
@testable import ZaumCore

final class PairingPayloadTests: XCTestCase {
    func testParsesCompactJSONPayload() throws {
        let raw = #"{"api":"https://zaum.example.com/","face":"https://face.example.com","token":"tok_abc123"}"#
        let parsed = try PairingPayload.parse(raw)
        XCTAssertEqual(parsed.apiURL, "https://zaum.example.com")
        XCTAssertEqual(parsed.faceURL, "https://face.example.com")
        XCTAssertEqual(parsed.bearerToken, "tok_abc123")
    }

    func testDefaultsFaceToAPIWhenOmitted() throws {
        let raw = #"{"api":"https://zaum.example.com","token":"tok_xyz"}"#
        let parsed = try PairingPayload.parse(raw)
        XCTAssertEqual(parsed.apiURL, "https://zaum.example.com")
        XCTAssertEqual(parsed.faceURL, "https://zaum.example.com")
        XCTAssertEqual(parsed.bearerToken, "tok_xyz")
    }

    func testParsesZaumURIFormat() throws {
        let raw = "zaum://connect?api=https://zaum.example.com&face=https://zaum.example.com&token=tok_uri"
        let parsed = try PairingPayload.parse(raw)
        XCTAssertEqual(parsed.apiURL, "https://zaum.example.com")
        XCTAssertEqual(parsed.faceURL, "https://zaum.example.com")
        XCTAssertEqual(parsed.bearerToken, "tok_uri")
    }

    func testRejectsInvalidSchemeOrGarbage() {
        XCTAssertThrowsError(try PairingPayload.parse("")) { err in
            XCTAssertEqual(err as? PairingPayloadError, .empty)
        }
        XCTAssertThrowsError(try PairingPayload.parse("not a qr payload")) { err in
            XCTAssertEqual(err as? PairingPayloadError, .invalidFormat)
        }
        XCTAssertThrowsError(try PairingPayload.parse(#"{"api":"javascript:alert(1)"}"#)) { err in
            XCTAssertEqual(err as? PairingPayloadError, .invalidEndpointURL)
        }
    }
}
