import SwiftUI
import ZaumCore

@main
struct ZaumApp: App {
    @State private var appState = AppState()

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environment(appState)
                .preferredColorScheme(appState.brand.style.preferDarkMode ? .dark : nil)
                .tint(BrandPalette(config: appState.brand).accent)
        }
    }
}

struct ContentView: View {
    @Environment(AppState.self) private var appState

    private var palette: BrandPalette { BrandPalette(config: appState.brand) }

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
                            Label("Brand & Pair", systemImage: "slider.horizontal.3")
                        }
                }
                .tint(palette.accent)
            } else {
                OnboardingView(isSettingsMode: false)
            }
        }
        .background(palette.background.ignoresSafeArea())
        .task {
            await appState.bootstrapOnLaunch()
        }
    }
}
