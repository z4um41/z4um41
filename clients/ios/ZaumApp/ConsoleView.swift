import AuthenticationServices
import SwiftUI
import UIKit
import ZaumCore

struct ConsoleView: View {
    @Environment(AppState.self) private var appState
    @State private var authSession: ASWebAuthenticationSession?
    @State private var authPresenter = WebAuthPresenter()

    private var palette: BrandPalette { BrandPalette(config: appState.brand) }

    var body: some View {
        NavigationStack {
            ZStack {
                palette.background.ignoresSafeArea()
                RadialGradient(
                    colors: [palette.accent.opacity(0.14), .clear],
                    center: .topTrailing,
                    startRadius: 20,
                    endRadius: 340
                )
                .ignoresSafeArea()

                ScrollView {
                    VStack(spacing: 16) {
                        if let err = appState.errorMessage {
                            BrandGlassCard(palette: palette) {
                                HStack(spacing: 10) {
                                    Image(systemName: "exclamationmark.triangle.fill")
                                        .foregroundStyle(palette.recording)
                                    Text(err)
                                        .font(.footnote)
                                        .foregroundStyle(palette.textPrimary)
                                    Spacer()
                                }
                            }
                        }

                        if let snap = appState.console {
                            spendCard(snap)
                            if let connectors = snap.connectors, !connectors.isEmpty {
                                connectorsCard(connectors)
                            }
                            approvalsCard(snap)
                            beingsCard(snap)
                            witnessCard(snap)
                            credentialsCard(snap)
                        } else {
                            BrandGlassCard(palette: palette) {
                                VStack(spacing: 10) {
                                    Image(systemName: "shield.lefthalf.filled")
                                        .font(.largeTitle)
                                        .foregroundStyle(palette.accent)
                                    Text("Pull to refresh your owner console snapshot.")
                                        .font(.subheadline)
                                        .foregroundStyle(palette.textSecondary)
                                }
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 24)
                            }
                        }
                    }
                    .padding(16)
                }
                .refreshable {
                    await appState.refreshConsole()
                }
            }
            .navigationTitle("Owner Console")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        Task { await appState.refreshConsole() }
                    } label: {
                        Image(systemName: "arrow.clockwise")
                            .foregroundStyle(palette.textPrimary)
                    }
                }
            }
        }
    }

    private func spendCard(_ snap: ConsoleSnapshot) -> some View {
        BrandGlassCard(palette: palette) {
            VStack(alignment: .leading, spacing: 12) {
                Label("Spend", systemImage: "chart.bar.fill")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(palette.accentSecondary)
                    .textCase(.uppercase)
                HStack(spacing: 12) {
                    metricTile(title: "24h Spend", value: "$\(snap.spend.spend24hUsd)")
                    metricTile(title: "Monthly Est.", value: "$\(snap.spend.projectedMonthlyUsd)")
                }
            }
        }
    }

    private func metricTile(title: String, value: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.caption2)
                .foregroundStyle(palette.textSecondary)
            Text(value)
                .font(.title3.weight(.semibold).monospacedDigit())
                .foregroundStyle(palette.textPrimary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 12).fill(palette.surfaceElevated))
    }

    private func connectorsCard(_ connectors: [ConnectorSummary]) -> some View {
        BrandGlassCard(palette: palette) {
            VStack(alignment: .leading, spacing: 12) {
                Label("Connectors (Outsides)", systemImage: "link.circle.fill")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(palette.accentSecondary)
                    .textCase(.uppercase)

                ForEach(connectors) { conn in
                    HStack(spacing: 12) {
                        VStack(alignment: .leading, spacing: 3) {
                            HStack(spacing: 6) {
                                Text(conn.name)
                                    .font(.subheadline.weight(.semibold))
                                    .foregroundStyle(palette.textPrimary)
                                Circle()
                                    .fill(conn.connected ? palette.listening : palette.textSecondary.opacity(0.4))
                                    .frame(width: 7, height: 7)
                            }
                            Text(conn.description)
                                .font(.caption2)
                                .foregroundStyle(palette.textSecondary)
                        }
                        Spacer()
                        if conn.connected {
                            Button("Disconnect") {
                                Task { await appState.disconnectConnector(id: conn.id) }
                            }
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(palette.recording)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 6)
                            .background(Capsule().fill(palette.recording.opacity(0.15)))
                        } else if conn.kind == "oauth" && conn.configured {
                            Button("Connect") {
                                Task { await launchConnectorOAuth(id: conn.id) }
                            }
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.white)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 6)
                            .background(Capsule().fill(palette.accent))
                        } else if conn.kind == "oauth" {
                            Text("Setup Env")
                                .font(.caption2)
                                .foregroundStyle(palette.textSecondary)
                        } else {
                            Text("API")
                                .font(.caption2)
                                .foregroundStyle(palette.textSecondary)
                        }
                    }
                    .padding(11)
                    .background(RoundedRectangle(cornerRadius: 12).fill(palette.surfaceElevated))
                }
            }
        }
    }

    private func launchConnectorOAuth(id: String) async {
        guard let url = await appState.requestConnectorAuthURL(id: id) else { return }
        let session = ASWebAuthenticationSession(url: url, callbackURLScheme: "zaum") { _, _ in
            Task { @MainActor in
                self.authSession = nil
                await appState.refreshConsole()
            }
        }
        session.presentationContextProvider = authPresenter
        session.prefersEphemeralWebBrowserSession = false
        self.authSession = session
        session.start()
    }

    private func approvalsCard(_ snap: ConsoleSnapshot) -> some View {
        BrandGlassCard(palette: palette) {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Label("Exact-Action Approvals", systemImage: "checkmark.shield.fill")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(palette.accent)
                        .textCase(.uppercase)
                    Spacer()
                    BrandStatusPill(
                        text: "\(snap.pendingActions.count) PENDING",
                        dotColor: snap.pendingActions.isEmpty ? palette.listening : palette.warning,
                        palette: palette
                    )
                }

                if snap.pendingActions.isEmpty {
                    Text("No pending actions awaiting owner decision.")
                        .font(.footnote)
                        .foregroundStyle(palette.textSecondary)
                } else {
                    ForEach(snap.pendingActions) { req in
                        VStack(alignment: .leading, spacing: 8) {
                            Text("\(req.being) → \(req.action)")
                                .font(.subheadline.weight(.semibold))
                                .foregroundStyle(palette.textPrimary)
                            Text(req.requestEventId)
                                .font(.caption2.monospaced())
                                .foregroundStyle(palette.textSecondary)
                            HStack(spacing: 8) {
                                Button("Allow Once") {
                                    Task { await appState.decideAction(req, decision: .allow, grantStanding: false) }
                                }
                                .buttonStyle(.borderedProminent)
                                .tint(palette.accent)
                                Button("Standing") {
                                    Task { await appState.decideAction(req, decision: .allow, grantStanding: true) }
                                }
                                .buttonStyle(.bordered)
                                Button("Deny", role: .destructive) {
                                    Task { await appState.decideAction(req, decision: .deny, grantStanding: false) }
                                }
                                .buttonStyle(.bordered)
                            }
                            .font(.caption)
                        }
                        .padding(12)
                        .background(RoundedRectangle(cornerRadius: 12).fill(palette.surfaceElevated))
                    }
                }
            }
        }
    }

    private func beingsCard(_ snap: ConsoleSnapshot) -> some View {
        BrandGlassCard(palette: palette) {
            VStack(alignment: .leading, spacing: 12) {
                Label("Beings & Sleep Switches", systemImage: "cpu.fill")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(palette.accentSecondary)
                    .textCase(.uppercase)

                if snap.network.nodes.isEmpty {
                    Text("No beings registered yet.")
                        .font(.footnote)
                        .foregroundStyle(palette.textSecondary)
                } else {
                    ForEach(snap.network.nodes) { node in
                        HStack {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(node.being)
                                    .font(.subheadline.weight(.semibold))
                                    .foregroundStyle(palette.textPrimary)
                                Text("\(node.state) • \(node.room)")
                                    .font(.caption2.monospaced())
                                    .foregroundStyle(palette.textSecondary)
                            }
                            Spacer()
                            Button(node.state == "asleep" ? "Wake" : "Sleep") {
                                Task { await appState.toggleSleep(node) }
                            }
                            .font(.caption.weight(.semibold))
                            .buttonStyle(.bordered)
                            .tint(node.state == "asleep" ? palette.listening : palette.warning)
                        }
                        .padding(12)
                        .background(RoundedRectangle(cornerRadius: 12).fill(palette.surfaceElevated))
                    }
                }
            }
        }
    }

    private func witnessCard(_ snap: ConsoleSnapshot) -> some View {
        BrandGlassCard(palette: palette) {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Label("3d · Witness", systemImage: "seal.fill")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(palette.accent)
                        .textCase(.uppercase)
                    Spacer()
                    BrandStatusPill(
                        text: snap.witness.configured ? "ACTIVE" : "OFF",
                        dotColor: snap.witness.configured ? palette.listening : palette.textSecondary,
                        palette: palette
                    )
                }
                HStack(spacing: 12) {
                    metricTile(title: "Commits", value: "\(snap.witness.commitCount)")
                    metricTile(title: "OTS Anchor", value: snap.witness.otsStatus)
                }
                if let head = snap.witness.head {
                    Text(head)
                        .font(.caption2.monospaced())
                        .foregroundStyle(palette.textSecondary)
                        .textSelection(.enabled)
                }
            }
        }
    }

    private func credentialsCard(_ snap: ConsoleSnapshot) -> some View {
        BrandGlassCard(palette: palette) {
            VStack(alignment: .leading, spacing: 10) {
                Label("Credentials (Metadata)", systemImage: "key.fill")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(palette.textSecondary)
                    .textCase(.uppercase)
                if snap.credentials.isEmpty {
                    Text("No external credentials declared.")
                        .font(.footnote)
                        .foregroundStyle(palette.textSecondary)
                } else {
                    ForEach(snap.credentials) { cred in
                        HStack {
                            Text("\(cred.name) (v\(cred.version))")
                                .font(.caption.weight(.medium))
                                .foregroundStyle(palette.textPrimary)
                            Spacer()
                            Text("\(cred.being) • \(cred.provider)")
                                .font(.caption2.monospaced())
                                .foregroundStyle(palette.textSecondary)
                        }
                    }
                }
            }
        }
    }
}

@MainActor
private final class WebAuthPresenter: NSObject, ASWebAuthenticationPresentationContextProviding {
    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        let scene = UIApplication.shared.connectedScenes
            .compactMap { $0 as? UIWindowScene }
            .first
        if let window = scene?.windows.first(where: { $0.isKeyWindow }) ?? scene?.windows.first {
            return window
        }
        return ASPresentationAnchor()
    }
}
