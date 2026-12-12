import SwiftUI

@main
struct ZaumApp: App {
    @State private var appState = AppState()

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environment(appState)
                .preferredColorScheme(.dark)
        }
    }
}

struct ContentView: View {
    @Environment(AppState.self) private var appState

    var body: some View {
        Group {
            if appState.isPaired {
                TabView {
                    VoiceFaceView()
                        .tabItem {
                            Label("Face", systemImage: "waveform.circle.fill")
                        }
                    ConsoleView()
                        .tabItem {
                            Label("Console", systemImage: "shield.lefthalf.filled")
                        }
                    SomaWitnessView()
                        .tabItem {
                            Label("Soma", systemImage: "sensor.tag.radiowaves.forward.fill")
                        }
                    OnboardingView(isSettingsMode: true)
                        .tabItem {
                            Label("Pairing", systemImage: "link.circle")
                        }
                }
            } else {
                OnboardingView(isSettingsMode: false)
            }
        }
        .task {
            await appState.bootstrapOnLaunch()
        }
    }
}
