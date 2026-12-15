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

/// Uncanny translucent shapeshifting presence with subtle faciality & emotional affect.
struct PresenceBeingView: View {
    let primaryColor: Color
    let secondaryColor: Color
    let level: CGFloat
    let isListening: Bool
    let isThinking: Bool
    let isSpeaking: Bool
    let isMuted: Bool
    var seed: Double = 0.37

    var body: some View {
        TimelineView(.animation) { timeline in
            let t = timeline.date.timeIntervalSinceReferenceDate
            Canvas { context, size in
                var ctx = context
                drawBeing(in: &ctx, size: size, t: t)
            }
        }
    }

    private func drawBeing(in context: inout GraphicsContext, size: CGSize, t: Double) {
        let minDim = min(size.width, size.height)
        let scale = Double(minDim) / 360.0

        // Natural organic blink cadence (~4.6s period, 0.22s blink)
        let blinkCycle = t.truncatingRemainder(dividingBy: 4.6)
        let blink: Double = blinkCycle < 0.22 ? sin((blinkCycle / 0.22) * .pi) : 0.0

        // Subtle living gaze drift (contemplative up-right when thinking, gentle presence otherwise)
        let gazeX: Double = isThinking
            ? (0.32 + sin(t * 0.7) * 0.10)
            : (sin(t * 0.44) * 0.14)
        let gazeY: Double = isThinking
            ? (-0.24 + cos(t * 0.6) * 0.08)
            : (cos(t * 0.33) * 0.09)

        let baseEnergy: Double = {
            if isMuted { return 0.04 }
            if isSpeaking { return 0.48 + Double(level) * 0.42 + sin(t * 7.6) * 0.12 }
            if isThinking { return 0.30 + sin(t * 3.0) * 0.06 }
            if isListening { return 0.16 + Double(level) * 0.55 }
            return 0.09 + sin(t * 1.15) * 0.03
        }()

        let cx = Double(size.width) * 0.5 + gazeX * 7.0 * scale
        let cy = Double(size.height) * 0.5 + (gazeY * 5.0 + sin(t * 1.1) * 3.0) * scale
        let breathe = (sin(t * 1.25) * 5.0 + baseEnergy * 22.0) * scale
        let morph = (9.0 + baseEnergy * 24.0) * scale

        drawMembranes(in: &context, cx: cx, cy: cy, scale: scale, t: t, breathe: breathe, morph: morph, baseEnergy: baseEnergy)
        drawFaciality(in: &context, cx: cx, cy: cy, scale: scale, t: t, gazeX: gazeX, gazeY: gazeY, blink: blink, baseEnergy: baseEnergy)
    }

    private func membranePath(
        cx: Double,
        cy: Double,
        time: Double,
        radius: Double,
        amp: Double,
        phase: Double,
        baseEnergy: Double,
        t: Double
    ) -> Path {
        let steps = 84
        let driftX = 0.90 + seed.truncatingRemainder(dividingBy: 0.14) + sin(t * 0.27 + seed * 6.0) * 0.04
        let driftY = 1.02 + (1.0 - seed).truncatingRemainder(dividingBy: 0.12) + cos(t * 0.23 + seed * 5.0) * 0.04
        var p = Path()
        for i in 0...steps {
            let a = (Double(i) / Double(steps)) * .pi * 2.0
            let w1 = sin(a * 2.0 + time * 0.85 + phase) * amp
            let w2 = cos(a * 3.0 - time * 1.25 + phase * 1.7) * (amp * 0.54)
            let w3 = sin(a * 5.0 + time * 1.95 - phase) * (amp * 0.22 * (0.35 + baseEnergy))
            let r = radius + w1 + w2 + w3
            let x = cx + cos(a) * r * driftX
            let y = cy + sin(a) * r * driftY
            if i == 0 {
                p.move(to: CGPoint(x: x, y: y))
            } else {
                p.addLine(to: CGPoint(x: x, y: y))
            }
        }
        p.closeSubpath()
        return p
    }

    private func drawMembranes(
        in context: inout GraphicsContext,
        cx: Double,
        cy: Double,
        scale: Double,
        t: Double,
        breathe: Double,
        morph: Double,
        baseEnergy: Double
    ) {
        let outer = membranePath(cx: cx, cy: cy, time: t * 0.82, radius: 132.0 * scale + breathe, amp: morph, phase: 0.0, baseEnergy: baseEnergy, t: t)
        context.fill(
            outer,
            with: .radialGradient(
                Gradient(colors: [primaryColor.opacity(isMuted ? 0.08 : 0.20), secondaryColor.opacity(0.03), .clear]),
                center: CGPoint(x: cx - 18.0 * scale, y: cy - 22.0 * scale),
                startRadius: 8.0 * scale,
                endRadius: 164.0 * scale
            )
        )
        context.stroke(outer, with: .color(.white.opacity(isMuted ? 0.08 : 0.18)), lineWidth: 1.1)

        let mid = membranePath(cx: cx, cy: cy, time: t * 1.12, radius: 102.0 * scale + breathe * 0.78, amp: morph * 0.82, phase: 2.1, baseEnergy: baseEnergy, t: t)
        context.fill(
            mid,
            with: .radialGradient(
                Gradient(colors: [primaryColor.opacity(isMuted ? 0.10 : 0.26), secondaryColor.opacity(0.07), .clear]),
                center: CGPoint(x: cx - 12.0 * scale, y: cy - 16.0 * scale),
                startRadius: 6.0 * scale,
                endRadius: 124.0 * scale
            )
        )
        context.stroke(mid, with: .color(.white.opacity(isMuted ? 0.12 : 0.24)), lineWidth: 1.1)

        let core = membranePath(cx: cx, cy: cy, time: t * 1.48, radius: 68.0 * scale + breathe * 0.52, amp: morph * 0.42, phase: 4.3, baseEnergy: baseEnergy, t: t)
        context.fill(
            core,
            with: .radialGradient(
                Gradient(colors: [.white.opacity(isMuted ? 0.12 : 0.28), primaryColor.opacity(0.10), .clear]),
                center: CGPoint(x: cx, y: cy - 8.0 * scale),
                startRadius: 4.0 * scale,
                endRadius: 84.0 * scale
            )
        )
    }

    private func drawFaciality(
        in context: inout GraphicsContext,
        cx: Double,
        cy: Double,
        scale: Double,
        t: Double,
        gazeX: Double,
        gazeY: Double,
        blink: Double,
        baseEnergy: Double
    ) {
        let emergence = min(1.0, max(0.42, 0.66 + sin(t * 0.52 + seed * 5.0) * 0.14 + baseEnergy * 0.35))
        context.opacity = emergence

        let eyeSep = (32.0 + seed * 8.0 + sin(t * 0.35) * 2.0 + baseEnergy * 2.5) * scale
        let eyeY = cy - (14.0 - gazeY * 6.0) * scale
        let eyeCenterX = cx + gazeX * 8.0 * scale
        let openScale = max(0.06, 1.0 - blink)
        let eyeRx = (12.0 + (isListening ? 1.6 : 0.0)) * scale
        let eyeRy = (7.8 + (isListening ? 1.8 : 0.0) - (isThinking ? 1.5 : 0.0)) * openScale * scale

        let browLift: Double = isListening ? 4.5 : (isThinking ? -2.0 : (isSpeaking ? 2.2 : 0.8))
        let browTilt: Double = isThinking ? 3.0 : (isListening ? -1.8 : -0.8)

        for side in [-1.0, 1.0] {
            let ex = eyeCenterX + side * eyeSep
            let bw = 22.0 * scale
            let by = eyeY - 17.0 * scale - browLift * scale
            let tiltOffset = side * browTilt * scale

            var brow = Path()
            brow.move(to: CGPoint(x: ex - bw * 0.5, y: by - tiltOffset))
            brow.addQuadCurve(
                to: CGPoint(x: ex + bw * 0.5, y: by + tiltOffset),
                control: CGPoint(x: ex, y: by - 5.5 * scale)
            )
            context.stroke(brow, with: .color(.white.opacity(isMuted ? 0.10 : 0.26)), lineWidth: 1.5)

            let haloRect = CGRect(x: ex - eyeRx * 1.9, y: eyeY - eyeRx * 1.5, width: eyeRx * 3.8, height: eyeRx * 3.0)
            context.fill(
                Path(ellipseIn: haloRect),
                with: .radialGradient(
                    Gradient(colors: [.white.opacity(isMuted ? 0.08 : 0.22), .clear]),
                    center: CGPoint(x: ex, y: eyeY),
                    startRadius: 1.0,
                    endRadius: eyeRx * 1.9
                )
            )

            let eyeRect = CGRect(x: ex - eyeRx, y: eyeY - eyeRy, width: eyeRx * 2.0, height: eyeRy * 2.0)
            context.fill(
                Path(ellipseIn: eyeRect),
                with: .radialGradient(
                    Gradient(colors: [.white.opacity(isMuted ? 0.32 : 0.92), secondaryColor.opacity(0.45), .clear]),
                    center: CGPoint(x: ex + gazeX * 3.0 * scale, y: eyeY + gazeY * 2.0 * scale),
                    startRadius: 1.0,
                    endRadius: eyeRx * 1.1
                )
            )

            if openScale > 0.35 && !isMuted {
                let dotR = max(1.3, eyeRx * 0.14)
                let dotX = ex + gazeX * 3.2 * scale - eyeRx * 0.22
                let dotY = eyeY + gazeY * 2.0 * scale - eyeRy * 0.24
                context.fill(
                    Path(ellipseIn: CGRect(x: dotX - dotR, y: dotY - dotR, width: dotR * 2.0, height: dotR * 2.0)),
                    with: .color(.white.opacity(0.82 * openScale))
                )
            }
        }

        // Minimalist vocal resonance aperture (KITT-meets-organic-light)
        let mouthOpen: Double = isSpeaking ? (0.36 + abs(sin(t * 8.4)) * 0.54 + Double(level) * 0.25) : 0.03
        let smileAmt: Double = isSpeaking ? 0.42 : (isListening ? 0.24 : (isThinking ? 0.04 : 0.16))
        let mx = cx + gazeX * 5.5 * scale
        let my = cy + (34.0 + gazeY * 4.0) * scale
        let halfW = (24.0 + mouthOpen * 12.0 + smileAmt * 5.0) * scale
        let bend = smileAmt * 8.0 * scale
        let vAmp = (1.1 + mouthOpen * 10.5) * scale

        var ribbon = Path()
        let mSteps = 28
        for i in 0...mSteps {
            let u = (Double(i) / Double(mSteps)) * 2.0 - 1.0
            let env = cos(u * .pi * 0.5)
            let x = mx + u * halfW
            let wave = sin(u * 5.2 + t * 10.5) * (mouthOpen * 2.2 * scale) * env
            let y = my + (1.0 - u * u) * bend - env * vAmp * 0.55 + wave
            if i == 0 {
                ribbon.move(to: CGPoint(x: x, y: y))
            } else {
                ribbon.addLine(to: CGPoint(x: x, y: y))
            }
        }
        for i in stride(from: mSteps, through: 0, by: -1) {
            let u = (Double(i) / Double(mSteps)) * 2.0 - 1.0
            let env = cos(u * .pi * 0.5)
            let x = mx + u * halfW
            let wave = cos(u * 4.4 - t * 9.2) * (mouthOpen * 1.8 * scale) * env
            let y = my + (1.0 - u * u) * bend + env * vAmp * 0.65 + wave
            ribbon.addLine(to: CGPoint(x: x, y: y))
        }
        ribbon.closeSubpath()
        context.fill(
            ribbon,
            with: .linearGradient(
                Gradient(colors: [.white.opacity(0.04), .white.opacity(isMuted ? 0.12 : (0.28 + mouthOpen * 0.40)), .white.opacity(0.04)]),
                startPoint: CGPoint(x: mx - halfW, y: my),
                endPoint: CGPoint(x: mx + halfW, y: my)
            )
        )

        var line = Path()
        line.move(to: CGPoint(x: mx - halfW * 0.85, y: my))
        line.addQuadCurve(
            to: CGPoint(x: mx + halfW * 0.85, y: my),
            control: CGPoint(x: mx, y: my + bend * 1.05)
        )
        context.stroke(line, with: .color(.white.opacity(isMuted ? 0.14 : (0.30 + mouthOpen * 0.34))), lineWidth: 1.2)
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
