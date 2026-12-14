import SwiftUI
import ZaumCore

extension Color {
    init(brandHex hex: String, fallback: Color = .accentColor) {
        if let (r, g, b) = BrandConfig.parseHexRGB(hex) {
            self.init(red: r, green: g, blue: b)
        } else {
            self = fallback
        }
    }
}

struct BrandPalette {
    let config: BrandConfig

    var background: Color { Color(brandHex: config.palette.backgroundHex, fallback: .black) }
    var surface: Color { Color(brandHex: config.palette.surfaceHex, fallback: Color(.secondarySystemBackground)) }
    var surfaceElevated: Color { Color(brandHex: config.palette.surfaceElevatedHex, fallback: Color(.tertiarySystemBackground)) }
    var accent: Color { Color(brandHex: config.palette.accentHex, fallback: .indigo) }
    var accentSecondary: Color { Color(brandHex: config.palette.accentSecondaryHex, fallback: .teal) }
    var speaking: Color { Color(brandHex: config.palette.speakingHex, fallback: .purple) }
    var listening: Color { Color(brandHex: config.palette.listeningHex, fallback: .green) }
    var recording: Color { Color(brandHex: config.palette.recordingHex, fallback: .red) }
    var warning: Color { Color(brandHex: config.palette.warningHex, fallback: .orange) }
    var textPrimary: Color { Color(brandHex: config.palette.textPrimaryHex, fallback: .primary) }
    var textSecondary: Color { Color(brandHex: config.palette.textSecondaryHex, fallback: .secondary) }
    var cornerRadius: CGFloat { CGFloat(config.style.cornerRadius) }
}

/// Iconic geometric ZAUM / whitelabel brand mark.
struct BrandSigil: View {
    let config: BrandConfig
    var size: CGFloat = 56

    private var palette: BrandPalette { BrandPalette(config: config) }

    var body: some View {
        ZStack {
            Circle()
                .fill(
                    RadialGradient(
                        colors: [palette.accent.opacity(0.35), palette.accentSecondary.opacity(0.08), .clear],
                        center: .center,
                        startRadius: size * 0.1,
                        endRadius: size * 0.8
                    )
                )
                .frame(width: size * 1.45, height: size * 1.45)

            Circle()
                .fill(
                    LinearGradient(
                        colors: [palette.surfaceElevated, palette.surface],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                )
                .frame(width: size, height: size)
                .overlay(
                    Circle()
                        .strokeBorder(
                            LinearGradient(
                                colors: [palette.accent.opacity(0.9), palette.accentSecondary.opacity(0.6), .white.opacity(0.12)],
                                startPoint: .topLeading,
                                endPoint: .bottomTrailing
                            ),
                            lineWidth: 1.5
                        )
                )
                .shadow(color: palette.accent.opacity(0.35), radius: 14, y: 4)

            if config.identity.markStyle == "monogram" {
                Text(String(config.identity.appName.prefix(1)).uppercased())
                    .font(.system(size: size * 0.44, weight: .bold, design: .rounded))
                    .foregroundStyle(
                        LinearGradient(
                            colors: [palette.textPrimary, palette.accentSecondary],
                            startPoint: .topLeading,
                            endPoint: .bottomTrailing
                        )
                    )
            } else if config.identity.markStyle == "symbol" {
                Image(systemName: config.identity.symbolName)
                    .font(.system(size: size * 0.38, weight: .semibold))
                    .foregroundStyle(palette.accent)
            } else {
                // Default flagship ZAUM geometric diamond-halo sigil
                ZStack {
                    RoundedRectangle(cornerRadius: size * 0.12)
                        .stroke(
                            LinearGradient(
                                colors: [palette.accent, palette.accentSecondary],
                                startPoint: .topLeading,
                                endPoint: .bottomTrailing
                            ),
                            lineWidth: 2
                        )
                        .frame(width: size * 0.42, height: size * 0.42)
                        .rotationEffect(.degrees(45))

                    Circle()
                        .fill(palette.textPrimary)
                        .frame(width: size * 0.14, height: size * 0.14)
                        .shadow(color: palette.accentSecondary, radius: 6)
                }
            }
        }
    }
}

/// Multi-ring animated Aurora Voice Orb driven by live audio levels and conversation state.
struct AuroraVoiceOrb: View {
    let color: Color
    let secondaryColor: Color
    let level: CGFloat
    let icon: String
    let isActive: Bool
    let isThinking: Bool

    @State private var breathe: Bool = false

    var body: some View {
        ZStack {
            // Outer atmospheric aura
            Circle()
                .fill(
                    RadialGradient(
                        colors: [color.opacity(isActive ? 0.38 : 0.18), secondaryColor.opacity(0.08), .clear],
                        center: .center,
                        startRadius: 16,
                        endRadius: 68 + level * 26
                    )
                )
                .frame(width: 126 + level * 40, height: 126 + level * 40)
                .scaleEffect(breathe ? 1.06 : 0.96)
                .animation(.easeInOut(duration: 2.2).repeatForever(autoreverses: true), value: breathe)
                .animation(.easeOut(duration: 0.1), value: level)

            // Reactive pulse ring
            Circle()
                .strokeBorder(
                    AngularGradient(
                        colors: [color.opacity(0.85), secondaryColor.opacity(0.6), color.opacity(0.25), color.opacity(0.85)],
                        center: .center
                    ),
                    lineWidth: isActive ? 2.2 : 1.2
                )
                .frame(width: 84 + level * 26, height: 84 + level * 26)
                .opacity(isActive ? 0.9 : 0.45)
                .animation(.easeOut(duration: 0.1), value: level)

            // Core glass sphere
            Circle()
                .fill(
                    LinearGradient(
                        colors: [color, color.opacity(0.75), secondaryColor.opacity(0.65)],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                )
                .frame(width: 70, height: 70)
                .overlay(
                    Circle()
                        .strokeBorder(.white.opacity(0.32), lineWidth: 1)
                )
                .shadow(color: color.opacity(0.55), radius: isActive ? 20 : 10, y: 4)

            if isThinking {
                ProgressView()
                    .tint(.white)
                    .scaleEffect(1.1)
            } else {
                Image(systemName: icon)
                    .font(.title2.weight(.semibold))
                    .foregroundStyle(.white)
                    .symbolEffect(.pulse, isActive: isActive)
            }
        }
        .onAppear {
            breathe = true
        }
    }
}

/// Frosted dark-glass card with subtle specular hairline border.
struct BrandGlassCard<Content: View>: View {
    let palette: BrandPalette
    @ViewBuilder let content: () -> Content

    var body: some View {
        content()
            .padding(16)
            .background(
                RoundedRectangle(cornerRadius: palette.cornerRadius, style: .continuous)
                    .fill(palette.surface.opacity(0.92))
            )
            .overlay(
                RoundedRectangle(cornerRadius: palette.cornerRadius, style: .continuous)
                    .strokeBorder(
                        LinearGradient(
                            colors: [.white.opacity(0.14), .white.opacity(0.04)],
                            startPoint: .topLeading,
                            endPoint: .bottomTrailing
                        ),
                        lineWidth: 1
                    )
            )
    }
}

struct BrandStatusPill: View {
    let text: String
    let dotColor: Color
    let palette: BrandPalette

    var body: some View {
        HStack(spacing: 6) {
            Circle()
                .fill(dotColor)
                .frame(width: 7, height: 7)
                .shadow(color: dotColor.opacity(0.8), radius: 4)
            Text(text)
                .font(.caption2.monospaced().weight(.medium))
                .foregroundStyle(palette.textSecondary)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 5)
        .background(
            Capsule()
                .fill(palette.surfaceElevated.opacity(0.9))
                .overlay(Capsule().strokeBorder(.white.opacity(0.08), lineWidth: 1))
        )
    }
}
