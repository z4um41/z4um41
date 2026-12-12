import SwiftUI
import ZaumCore

struct ConsoleView: View {
    @Environment(AppState.self) private var appState

    var body: some View {
        NavigationStack {
            List {
                if let err = appState.errorMessage {
                    Section {
                        Text(err)
                            .foregroundStyle(.red)
                            .font(.footnote)
                    }
                }

                if let snap = appState.console {
                    Section("Spend Bar") {
                        LabeledContent("24h Spend", value: "$\(snap.spend.spend24hUsd)")
                        LabeledContent("Projected / Month", value: "$\(snap.spend.projectedMonthlyUsd)")
                    }

                    Section("Pending Exact-Action Approvals") {
                        if snap.pendingActions.isEmpty {
                            Text("No pending approvals.")
                                .foregroundStyle(.secondary)
                        } else {
                            ForEach(snap.pendingActions) { req in
                                VStack(alignment: .leading, spacing: 8) {
                                    Text("\(req.being) -> \(req.action)")
                                        .font(.headline)
                                    Text(req.requestEventId)
                                        .font(.caption.monospaced())
                                        .foregroundStyle(.secondary)
                                    HStack {
                                        Button("Allow Once") {
                                            Task { await appState.decideAction(req, decision: .allow, grantStanding: false) }
                                        }
                                        .buttonStyle(.borderedProminent)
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
                                .padding(.vertical, 4)
                            }
                        }
                    }

                    Section("Beings & Sleep Switches") {
                        if snap.network.nodes.isEmpty {
                            Text("No beings registered yet.")
                                .foregroundStyle(.secondary)
                        } else {
                            ForEach(snap.network.nodes) { node in
                                HStack {
                                    VStack(alignment: .leading) {
                                        Text(node.being)
                                            .font(.headline)
                                        Text("\(node.state) • \(node.room)")
                                            .font(.caption.monospaced())
                                            .foregroundStyle(.secondary)
                                    }
                                    Spacer()
                                    Button(node.state == "asleep" ? "Wake" : "Sleep") {
                                        Task { await appState.toggleSleep(node) }
                                    }
                                    .buttonStyle(.bordered)
                                    .tint(node.state == "asleep" ? .green : .orange)
                                }
                            }
                        }
                    }

                    Section("Held History Witness") {
                        LabeledContent("Status", value: snap.witness.configured ? "Active" : "Unconfigured")
                        LabeledContent("Commits", value: "\(snap.witness.commitCount)")
                        LabeledContent("OTS Anchor", value: snap.witness.otsStatus)
                        if let head = snap.witness.head {
                            Text(head)
                                .font(.caption2.monospaced())
                                .foregroundStyle(.secondary)
                                .textSelection(.enabled)
                        }
                    }

                    Section("Credentials (Metadata Only)") {
                        if snap.credentials.isEmpty {
                            Text("No external credentials declared.")
                                .foregroundStyle(.secondary)
                        } else {
                            ForEach(snap.credentials) { cred in
                                LabeledContent("\(cred.name) (v\(cred.version))", value: "\(cred.being) • \(cred.provider)")
                            }
                        }
                    }
                } else {
                    Section {
                        Text("Pull down or tap Refresh to load console snapshot.")
                            .foregroundStyle(.secondary)
                    }
                }
            }
            .navigationTitle("Owner Console")
            .refreshable {
                await appState.refreshConsole()
            }
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        Task { await appState.refreshConsole() }
                    } label: {
                        Image(systemName: "arrow.clockwise")
                    }
                }
            }
        }
    }
}
