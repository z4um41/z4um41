import SwiftUI
import ZaumCore

struct OnboardingView: View {
    @Environment(AppState.self) private var appState
    let isSettingsMode: Bool

    @State private var customOrgName: String = ""
    @State private var customAppName: String = ""
    @State private var customAccentHex: String = ""
    @State private var showQRScanner: Bool = false
    @State private var qrErrorMessage: String?

    private var palette: BrandPalette { BrandPalette(config: appState.brand) }

    var body: some View {
        @Bindable var state = appState
        NavigationStack {
            ZStack {
                ambientBackdrop

                ScrollView {
                    VStack(spacing: 18) {
                        heroHeader
                        endpointsCard(state: $state)
                        brandingCard
                        actionsCard
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 14)
                }
            }
            .navigationTitle(isSettingsMode ? "Brand & Pairing" : appState.brand.identity.appName)
            .navigationBarTitleDisplayMode(.inline)
            .toolbarBackground(palette.background.opacity(0.85), for: .navigationBar)
            .toolbar {
                if isSettingsMode {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button("Done") {
                            appState.selectedTab = 0
                        }
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(palette.accent)
                    }
                }
            }
            .onAppear {
                customOrgName = appState.brand.identity.organizationName
                customAppName = appState.brand.identity.appName
                customAccentHex = appState.brand.palette.accentHex
            }
            .sheet(isPresented: $showQRScanner) {
                QRScannerSheet(palette: palette) { raw in
                    handleScannedQR(raw)
                }
            }
        }
    }

    private func handleScannedQR(_ raw: String) {
        do {
            let payload = try PairingPayload.parse(raw)
            qrErrorMessage = nil
            appState.apiBaseURLString = payload.apiURL
            appState.faceBaseURLString = payload.faceURL
            if let token = payload.bearerToken {
                appState.bearerToken = token
                Task { await appState.pairAndConnect() }
            }
        } catch {
            qrErrorMessage = error.localizedDescription
        }
    }

    private var ambientBackdrop: some View {
        ZStack {
            palette.background.ignoresSafeArea()
            RadialGradient(
                colors: [palette.accent.opacity(0.22), palette.accentSecondary.opacity(0.06), .clear],
                center: .top,
                startRadius: 20,
                endRadius: 380
            )
            .ignoresSafeArea()
        }
    }

    private var heroHeader: some View {
        VStack(spacing: 10) {
            BrandSigil(config: appState.brand, size: 64)
            Text(appState.brand.identity.wordmark)
                .font(.system(size: 26, weight: .semibold, design: .rounded))
                .tracking(2.5)
                .foregroundStyle(palette.textPrimary)
            Text(appState.brand.identity.tagline)
                .font(.subheadline)
                .foregroundStyle(palette.textSecondary)
                .multilineTextAlignment(.center)
            if !appState.brand.identity.organizationName.isEmpty {
                BrandStatusPill(
                    text: appState.brand.identity.organizationName.uppercased(),
                    dotColor: palette.accentSecondary,
                    palette: palette
                )
            }
        }
        .padding(.vertical, 10)
    }

    private func endpointsCard(state: Bindable<AppState>) -> some View {
        BrandGlassCard(palette: palette) {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    Label("Connection", systemImage: "network")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(palette.accentSecondary)
                        .textCase(.uppercase)
                    Spacer()
                    Button {
                        qrErrorMessage = nil
                        showQRScanner = true
                    } label: {
                        Label("Scan QR", systemImage: "qrcode.viewfinder")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(palette.accent)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 6)
                            .background(
                                Capsule().fill(palette.accent.opacity(0.14))
                            )
                    }
                }

                if let qrErrorMessage {
                    Text(qrErrorMessage)
                        .font(.footnote)
                        .foregroundStyle(palette.recording)
                }

                VStack(alignment: .leading, spacing: 6) {
                    Text("API Endpoint")
                        .font(.caption2)
                        .foregroundStyle(palette.textSecondary)
                    TextField("https://zaum.example.com", text: state.apiBaseURLString)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                        .padding(11)
                        .background(RoundedRectangle(cornerRadius: 12).fill(palette.surfaceElevated))
                        .foregroundStyle(palette.textPrimary)
                }

                VStack(alignment: .leading, spacing: 6) {
                    Text("Voice Face Endpoint")
                        .font(.caption2)
                        .foregroundStyle(palette.textSecondary)
                    TextField("https://face.example.com", text: state.faceBaseURLString)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                        .padding(11)
                        .background(RoundedRectangle(cornerRadius: 12).fill(palette.surfaceElevated))
                        .foregroundStyle(palette.textPrimary)
                }

                VStack(alignment: .leading, spacing: 6) {
                    Text("Owner Bearer Token")
                        .font(.caption2)
                        .foregroundStyle(palette.textSecondary)
                    SecureField("Paste owner token", text: state.bearerToken)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .padding(11)
                        .background(RoundedRectangle(cornerRadius: 12).fill(palette.surfaceElevated))
                        .foregroundStyle(palette.textPrimary)
                }

                HStack {
                    Text("Device ID")
                        .font(.caption2)
                        .foregroundStyle(palette.textSecondary)
                    Spacer()
                    Text(appState.deviceId)
                        .font(.caption2.monospaced())
                        .foregroundStyle(palette.textSecondary)
                }

                if let err = appState.errorMessage {
                    Text(err)
                        .font(.footnote)
                        .foregroundStyle(palette.recording)
                }
            }
        }
    }

    private var brandingCard: some View {
        BrandGlassCard(palette: palette) {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    Label("Whitelabel & Theme", systemImage: "paintpalette.fill")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(palette.accent)
                        .textCase(.uppercase)
                    Spacer()
                    Button("Reset") {
                        appState.resetBrandToDefault()
                        customOrgName = appState.brand.identity.organizationName
                        customAppName = appState.brand.identity.appName
                        customAccentHex = appState.brand.palette.accentHex
                    }
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(palette.textSecondary)
                }

                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 10) {
                        ForEach(BrandConfig.builtInPresets, id: \.presetId) { preset in
                            let p = BrandPalette(config: preset)
                            let selected = appState.brand.presetId == preset.presetId
                            Button {
                                appState.applyBrand(preset)
                                customOrgName = preset.identity.organizationName
                                customAppName = preset.identity.appName
                                customAccentHex = preset.palette.accentHex
                            } label: {
                                VStack(spacing: 6) {
                                    Circle()
                                        .fill(
                                            LinearGradient(
                                                colors: [p.accent, p.accentSecondary],
                                                startPoint: .topLeading,
                                                endPoint: .bottomTrailing
                                            )
                                        )
                                        .frame(width: 28, height: 28)
                                        .overlay(
                                            Circle().strokeBorder(.white.opacity(selected ? 0.9 : 0.2), lineWidth: selected ? 2 : 1)
                                        )
                                    Text(preset.presetId.replacingOccurrences(of: "-", with: " ").capitalized)
                                        .font(.caption2.weight(selected ? .semibold : .regular))
                                        .foregroundStyle(selected ? palette.textPrimary : palette.textSecondary)
                                }
                                .padding(.horizontal, 12)
                                .padding(.vertical, 10)
                                .background(
                                    RoundedRectangle(cornerRadius: 14)
                                        .fill(selected ? palette.surfaceElevated : palette.background.opacity(0.6))
                                )
                                .overlay(
                                    RoundedRectangle(cornerRadius: 14)
                                        .strokeBorder(selected ? palette.accent.opacity(0.8) : .white.opacity(0.08), lineWidth: 1)
                                )
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }

                VStack(spacing: 10) {
                    HStack(spacing: 10) {
                        TextField("App Name", text: $customAppName)
                            .padding(10)
                            .background(RoundedRectangle(cornerRadius: 10).fill(palette.surfaceElevated))
                            .font(.caption)
                        TextField("Company (optional)", text: $customOrgName)
                            .padding(10)
                            .background(RoundedRectangle(cornerRadius: 10).fill(palette.surfaceElevated))
                            .font(.caption)
                    }
                    HStack(spacing: 10) {
                        TextField("Accent #RRGGBB", text: $customAccentHex)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .padding(10)
                            .background(RoundedRectangle(cornerRadius: 10).fill(palette.surfaceElevated))
                            .font(.caption.monospaced())
                        Button("Apply Brand") {
                            var updated = appState.brand
                            updated.presetId = "custom"
                            if !customAppName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                                updated.identity.appName = customAppName.trimmingCharacters(in: .whitespacesAndNewlines)
                                updated.identity.wordmark = updated.identity.appName
                            }
                            updated.identity.organizationName = customOrgName.trimmingCharacters(in: .whitespacesAndNewlines)
                            if BrandConfig.parseHexRGB(customAccentHex) != nil {
                                updated.palette.accentHex = customAccentHex.trimmingCharacters(in: .whitespacesAndNewlines)
                            }
                            appState.applyBrand(updated)
                        }
                        .font(.caption.weight(.semibold))
                        .padding(.horizontal, 14)
                        .padding(.vertical, 10)
                        .background(RoundedRectangle(cornerRadius: 10).fill(palette.accent))
                        .foregroundStyle(.white)
                    }
                }
            }
        }
    }

    private var actionsCard: some View {
        VStack(spacing: 12) {
            if let err = appState.errorMessage {
                Text(err)
                    .font(.footnote)
                    .foregroundStyle(palette.recording)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 8)
            }

            Button {
                Task { await appState.pairAndConnect() }
            } label: {
                HStack {
                    Spacer()
                    if appState.isBusy {
                        ProgressView().tint(.white)
                    } else {
                        Text(isSettingsMode ? "Verify & Reconnect" : "Pair & Connect")
                            .font(.headline)
                            .foregroundStyle(.white)
                    }
                    Spacer()
                }
                .padding(.vertical, 15)
                .background(
                    RoundedRectangle(cornerRadius: 16, style: .continuous)
                        .fill(
                            LinearGradient(
                                colors: [palette.accent, palette.accentSecondary.opacity(0.85)],
                                startPoint: .leading,
                                endPoint: .trailing
                            )
                        )
                )
                .shadow(color: palette.accent.opacity(0.35), radius: 12, y: 4)
            }
            .disabled(appState.isBusy || appState.bearerToken.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)

            if isSettingsMode {
                Button(role: .destructive) {
                    appState.unpair()
                } label: {
                    Text("Disconnect & Clear Token")
                        .font(.footnote.weight(.medium))
                        .foregroundStyle(palette.recording)
                        .padding(.vertical, 8)
                }
            }
        }
    }
}
