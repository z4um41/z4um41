import Foundation

/// Declarative whitelabel brand configuration for ZAUM mobile clients.
///
/// Open-source operators and companies can rebrand the entire app by replacing
/// `BrandConfig.json` (or supplying a brand override) without modifying Swift UI code.
public struct BrandConfig: Codable, Equatable, Sendable {
    public struct Identity: Codable, Equatable, Sendable {
        public var appName: String
        public var wordmark: String
        public var assistantName: String
        public var tagline: String
        public var organizationName: String
        public var markStyle: String // "sigil" | "monogram" | "symbol"
        public var symbolName: String

        public init(
            appName: String = "ZAUM",
            wordmark: String = "заумь",
            assistantName: String = "Zaum",
            tagline: String = "Sovereign personal intelligence",
            organizationName: String = "",
            markStyle: String = "sigil",
            symbolName: String = "waveform"
        ) {
            self.appName = appName
            self.wordmark = wordmark
            self.assistantName = assistantName
            self.tagline = tagline
            self.organizationName = organizationName
            self.markStyle = markStyle
            self.symbolName = symbolName
        }
    }

    public struct Palette: Codable, Equatable, Sendable {
        public var backgroundHex: String
        public var surfaceHex: String
        public var surfaceElevatedHex: String
        public var accentHex: String
        public var accentSecondaryHex: String
        public var speakingHex: String
        public var listeningHex: String
        public var recordingHex: String
        public var warningHex: String
        public var textPrimaryHex: String
        public var textSecondaryHex: String

        public init(
            backgroundHex: String = "#07080D",
            surfaceHex: String = "#11131C",
            surfaceElevatedHex: String = "#1A1D2B",
            accentHex: String = "#7C6CFF",
            accentSecondaryHex: String = "#2DD4BF",
            speakingHex: String = "#A855F7",
            listeningHex: String = "#10B981",
            recordingHex: String = "#F43F5E",
            warningHex: String = "#F59E0B",
            textPrimaryHex: String = "#F4F6FB",
            textSecondaryHex: String = "#8E95A9"
        ) {
            self.backgroundHex = backgroundHex
            self.surfaceHex = surfaceHex
            self.surfaceElevatedHex = surfaceElevatedHex
            self.accentHex = accentHex
            self.accentSecondaryHex = accentSecondaryHex
            self.speakingHex = speakingHex
            self.listeningHex = listeningHex
            self.recordingHex = recordingHex
            self.warningHex = warningHex
            self.textPrimaryHex = textPrimaryHex
            self.textSecondaryHex = textSecondaryHex
        }
    }

    public struct Style: Codable, Equatable, Sendable {
        public var cornerRadius: Double
        public var orbStyle: String // "aurora" | "minimal"
        public var preferDarkMode: Bool

        public init(
            cornerRadius: Double = 20,
            orbStyle: String = "aurora",
            preferDarkMode: Bool = true
        ) {
            self.cornerRadius = cornerRadius
            self.orbStyle = orbStyle
            self.preferDarkMode = preferDarkMode
        }
    }

    public var presetId: String
    public var identity: Identity
    public var palette: Palette
    public var style: Style

    public init(
        presetId: String = "zaum-obsidian",
        identity: Identity = Identity(),
        palette: Palette = Palette(),
        style: Style = Style()
    ) {
        self.presetId = presetId
        self.identity = identity
        self.palette = palette
        self.style = style
    }

    /// Flagship ZAUM (`z4um41`) obsidian + aurora violet look.
    public static let zaumObsidian = BrandConfig()

    /// Clean enterprise slate & cobalt preset for corporate deployments.
    public static let corporateSlate = BrandConfig(
        presetId: "corporate-slate",
        identity: Identity(
            appName: "Workspace AI",
            wordmark: "WORKSPACE",
            assistantName: "Assistant",
            tagline: "Private company intelligence",
            organizationName: "Your Company",
            markStyle: "monogram",
            symbolName: "building.2.fill"
        ),
        palette: Palette(
            backgroundHex: "#0B0F17",
            surfaceHex: "#131926",
            surfaceElevatedHex: "#1C2536",
            accentHex: "#3B82F6",
            accentSecondaryHex: "#38BDF8",
            speakingHex: "#6366F1",
            listeningHex: "#10B981",
            recordingHex: "#EF4444",
            warningHex: "#F59E0B",
            textPrimaryHex: "#F8FAFC",
            textSecondaryHex: "#94A3B8"
        ),
        style: Style(cornerRadius: 16, orbStyle: "aurora", preferDarkMode: true)
    )

    /// Warm editorial amber & espresso preset.
    public static let warmEditorial = BrandConfig(
        presetId: "warm-editorial",
        identity: Identity(
            appName: "ZAUM",
            wordmark: "заумь",
            assistantName: "Zaum",
            tagline: "Sovereign personal intelligence",
            organizationName: "",
            markStyle: "sigil",
            symbolName: "sparkles"
        ),
        palette: Palette(
            backgroundHex: "#0E0C0A",
            surfaceHex: "#191512",
            surfaceElevatedHex: "#241E19",
            accentHex: "#E09F5A",
            accentSecondaryHex: "#D97757",
            speakingHex: "#C084FC",
            listeningHex: "#34D399",
            recordingHex: "#FB7185",
            warningHex: "#FBBF24",
            textPrimaryHex: "#FAF6F0",
            textSecondaryHex: "#A89B8C"
        ),
        style: Style(cornerRadius: 22, orbStyle: "aurora", preferDarkMode: true)
    )

    /// Deep forest emerald & jade preset.
    public static let midnightEmerald = BrandConfig(
        presetId: "midnight-emerald",
        identity: Identity(
            appName: "ZAUM",
            wordmark: "заумь",
            assistantName: "Zaum",
            tagline: "Sovereign personal intelligence",
            organizationName: "",
            markStyle: "sigil",
            symbolName: "waveform"
        ),
        palette: Palette(
            backgroundHex: "#060D0B",
            surfaceHex: "#0E1A16",
            surfaceElevatedHex: "#162822",
            accentHex: "#10B981",
            accentSecondaryHex: "#2DD4BF",
            speakingHex: "#34D399",
            listeningHex: "#22C55E",
            recordingHex: "#F43F5E",
            warningHex: "#F59E0B",
            textPrimaryHex: "#ECFDF5",
            textSecondaryHex: "#86A89B"
        ),
        style: Style(cornerRadius: 20, orbStyle: "aurora", preferDarkMode: true)
    )

    public static let builtInPresets: [BrandConfig] = [
        .zaumObsidian,
        .corporateSlate,
        .warmEditorial,
        .midnightEmerald,
    ]

    public static func preset(id: String) -> BrandConfig? {
        builtInPresets.first { $0.presetId == id }
    }

    public static func decode(from data: Data) throws -> BrandConfig {
        try JSONDecoder().decode(BrandConfig.self, from: data)
    }

    /// Parses `#RRGGBB` or `RRGGBB` into normalized `(r, g, b)` components in `0...1`.
    public static func parseHexRGB(_ hex: String) -> (Double, Double, Double)? {
        let cleaned = hex.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: "#"))
        guard cleaned.count == 6, let value = UInt64(cleaned, radix: 16) else {
            return nil
        }
        let r = Double((value >> 16) & 0xFF) / 255.0
        let g = Double((value >> 8) & 0xFF) / 255.0
        let b = Double(value & 0xFF) / 255.0
        return (r, g, b)
    }
}
