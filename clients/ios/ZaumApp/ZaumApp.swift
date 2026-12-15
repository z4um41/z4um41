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
                VoiceFaceView()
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
