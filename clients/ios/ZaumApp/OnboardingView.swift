import SwiftUI

struct OnboardingView: View {
    @Environment(AppState.self) private var appState
    let isSettingsMode: Bool

    var body: some View {
        @Bindable var state = appState
        NavigationStack {
            Form {
                Section {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("ZAUM Sovereign Mobile")
                            .font(.headline)
                        Text("Pair directly with your personal ZAUM API and Voice Face over HTTPS, Tailscale, or local compose.")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                    .padding(.vertical, 4)
                }

                Section("Server Endpoints") {
                    TextField("ZAUM API URL", text: $state.apiBaseURLString)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    TextField("Voice Face URL", text: $state.faceBaseURLString)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                }

                Section("Owner / Claim Token") {
                    SecureField("Bearer owner token", text: $state.bearerToken)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    LabeledContent("Device ID", value: appState.deviceId)
                        .font(.caption.monospaced())
                }

                if let err = appState.errorMessage {
                    Section {
                        Text(err)
                            .foregroundStyle(.red)
                            .font(.footnote)
                    }
                }

                Section {
                    Button {
                        Task { await appState.pairAndConnect() }
                    } label: {
                        HStack {
                            Spacer()
                            if appState.isBusy {
                                ProgressView()
                            } else {
                                Text(isSettingsMode ? "Verify & Reconnect" : "Pair & Connect")
                                    .fontWeight(.semibold)
                            }
                            Spacer()
                        }
                    }
                    .disabled(appState.isBusy || appState.bearerToken.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)

                    if isSettingsMode {
                        Button("Disconnect & Clear Token", role: .destructive) {
                            appState.unpair()
                        }
                    }
                }
            }
            .navigationTitle(isSettingsMode ? "Pairing" : "Connect ZAUM")
        }
    }
}
