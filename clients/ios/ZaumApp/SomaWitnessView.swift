import SwiftUI
import ZaumCore

struct SomaWitnessView: View {
    @Environment(AppState.self) private var appState

    var body: some View {
        NavigationStack {
            List {
                Section("Hardware Chain & Offline Queue") {
                    LabeledContent("Device ID", value: appState.deviceId)
                        .font(.caption.monospaced())
                    LabeledContent("Chain Seq", value: "\(appState.lastSeq)")
                    LabeledContent("Pending Sync", value: "\(appState.pendingSomaCount)")
                    if let hash = appState.lastObsHash {
                        Text("Tip: \(hash)")
                            .font(.caption2.monospaced())
                            .foregroundStyle(.secondary)
                    }
                    if let head = appState.lastWitnessHead {
                        Text("Witness HEAD: \(head)")
                            .font(.caption2.monospaced())
                            .foregroundStyle(.green)
                    }
                }

                Section("Live Soma Instruments") {
                    LabeledContent("Motion", value: appState.sensorCollector.motionLabel)
                    LabeledContent("Charging", value: appState.sensorCollector.isCharging ? "Yes" : "No")
                    if let batt = appState.sensorCollector.batteryPct {
                        LabeledContent("Battery", value: String(format: "%.0f%%", batt))
                    }
                    if let pressure = appState.sensorCollector.pressureHpa {
                        LabeledContent("Barometer", value: String(format: "%.2f hPa", pressure))
                    } else {
                        LabeledContent("Barometer", value: "Unavailable (Simulator / no sensor)")
                    }
                }

                if let draft = appState.lastDraft {
                    Section("Latest Signed State Model") {
                        LabeledContent("Coupling Mode", value: draft.couplingState.mode.rawValue)
                        LabeledContent("Attachment Prob", value: String(format: "%.2f", draft.couplingState.pAttached))
                        LabeledContent("Person Status", value: draft.personState.status.rawValue)
                        LabeledContent("Location Conf", value: String(format: "%.2f", draft.personState.locationConfidence))
                        if let unobs = draft.personState.unobservedSince {
                            LabeledContent("Unobserved Since", value: unobs)
                                .font(.caption2.monospaced())
                        }
                    }
                }

                if let latest = appState.somaLatest {
                    Section("Server Anchored Summary") {
                        LabeledContent("Total Stored", value: "\(latest.totalObservations)")
                        LabeledContent("Witness Anchored", value: "\(latest.anchoredObservations)")
                    }
                }

                Section {
                    Button("Capture & Sign Observation Window") {
                        Task { await appState.captureAndSignSomaWindow() }
                    }
                    Button("Sync Signed Batch to Witness") {
                        Task { await appState.syncSomaQueue() }
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(appState.isBusy || appState.pendingSomaCount == 0)
                }
            }
            .navigationTitle("Soma & Witness")
        }
    }
}
