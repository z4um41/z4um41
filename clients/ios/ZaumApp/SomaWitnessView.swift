import SwiftUI
import ZaumCore

struct SomaWitnessView: View {
    @Environment(AppState.self) private var appState

    private var palette: BrandPalette { BrandPalette(config: appState.brand) }

    var body: some View {
        NavigationStack {
            ZStack {
                palette.background.ignoresSafeArea()
                RadialGradient(
                    colors: [palette.accentSecondary.opacity(0.14), .clear],
                    center: .topLeading,
                    startRadius: 20,
                    endRadius: 340
                )
                .ignoresSafeArea()

                ScrollView {
                    VStack(spacing: 16) {
                        chainCard
                        instrumentsCard
                        if let draft = appState.lastDraft {
                            stateModelCard(draft)
                        }
                        if let latest = appState.somaLatest {
                            anchoredCard(latest)
                        }
                        actionButtons
                    }
                    .padding(16)
                }
            }
            .navigationTitle("Soma & 3d")
            .navigationBarTitleDisplayMode(.inline)
        }
    }

    private var chainCard: some View {
        BrandGlassCard(palette: palette) {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Label("Hardware Chain", systemImage: "link")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(palette.accentSecondary)
                        .textCase(.uppercase)
                    Spacer()
                    BrandStatusPill(
                        text: "SEQ \(appState.lastSeq)",
                        dotColor: palette.accentSecondary,
                        palette: palette
                    )
                }
                HStack(spacing: 12) {
                    tile("Pending Sync", "\(appState.pendingSomaCount)")
                    tile("Device", String(appState.deviceId.prefix(12)))
                }
                if let hash = appState.lastObsHash {
                    Text("Tip: \(hash)")
                        .font(.caption2.monospaced())
                        .foregroundStyle(palette.textSecondary)
                }
                if let head = appState.lastWitnessHead {
                    Text("3d HEAD: \(head)")
                        .font(.caption2.monospaced())
                        .foregroundStyle(palette.listening)
                }
            }
        }
    }

    private var instrumentsCard: some View {
        BrandGlassCard(palette: palette) {
            VStack(alignment: .leading, spacing: 12) {
                Label("Live Soma Instruments", systemImage: "waveform.path.ecg")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(palette.accent)
                    .textCase(.uppercase)
                HStack(spacing: 12) {
                    tile("Motion", appState.sensorCollector.motionLabel)
                    tile("Power", appState.sensorCollector.isCharging ? "Charging" : "Battery")
                }
                HStack(spacing: 12) {
                    tile("Battery", appState.sensorCollector.batteryPct.map { String(format: "%.0f%%", $0) } ?? "—")
                    tile("Barometer", appState.sensorCollector.pressureHpa.map { String(format: "%.1f hPa", $0) } ?? "N/A")
                }
            }
        }
    }

    private func stateModelCard(_ draft: SomaSnapshotDraft) -> some View {
        BrandGlassCard(palette: palette) {
            VStack(alignment: .leading, spacing: 12) {
                Label("Latest Signed State", systemImage: "person.wave.2.fill")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(palette.accentSecondary)
                    .textCase(.uppercase)
                HStack(spacing: 12) {
                    tile("Coupling", draft.couplingState.mode.rawValue)
                    tile("Person", draft.personState.status.rawValue)
                }
                HStack(spacing: 12) {
                    tile("Attached P", String(format: "%.2f", draft.couplingState.pAttached))
                    tile("Loc Conf", String(format: "%.2f", draft.personState.locationConfidence))
                }
            }
        }
    }

    private func anchoredCard(_ latest: SomaLatestResponse) -> some View {
        BrandGlassCard(palette: palette) {
            VStack(alignment: .leading, spacing: 12) {
                Label("3d Anchored Summary", systemImage: "checkmark.seal.fill")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(palette.listening)
                    .textCase(.uppercase)
                HStack(spacing: 12) {
                    tile("Stored", "\(latest.totalObservations)")
                    tile("Anchored", "\(latest.anchoredObservations)")
                }
            }
        }
    }

    private func tile(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label)
                .font(.caption2)
                .foregroundStyle(palette.textSecondary)
            Text(value)
                .font(.subheadline.weight(.semibold).monospaced())
                .foregroundStyle(palette.textPrimary)
                .lineLimit(1)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(11)
        .background(RoundedRectangle(cornerRadius: 12).fill(palette.surfaceElevated))
    }

    private var actionButtons: some View {
        VStack(spacing: 10) {
            Button {
                Task { await appState.captureAndSignSomaWindow() }
            } label: {
                Text("Capture & Sign Observation Window")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(palette.textPrimary)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 14)
                    .background(
                        RoundedRectangle(cornerRadius: 14)
                            .fill(palette.surfaceElevated)
                            .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(.white.opacity(0.12), lineWidth: 1))
                    )
            }

            Button {
                Task { await appState.syncSomaQueue() }
            } label: {
                Text("Sync Signed Batch to 3d")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(.white)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 14)
                    .background(
                        RoundedRectangle(cornerRadius: 14)
                            .fill(LinearGradient(colors: [palette.accent, palette.accentSecondary], startPoint: .leading, endPoint: .trailing))
                    )
            }
            .disabled(appState.isBusy || appState.pendingSomaCount == 0)
            .opacity((appState.isBusy || appState.pendingSomaCount == 0) ? 0.5 : 1)
        }
    }
}
