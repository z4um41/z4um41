# Whitelabeling the ZAUM iOS App

The ZAUM iOS app (`clients/ios/ZaumApp`) ships with the default **ZAUM Obsidian (`заумь`)** look and is built to be rebranded for any company or personal deployment in minutes — without modifying Swift UI code.

## 1. Edit `BrandConfig.json`

Replace [clients/ios/ZaumApp/BrandConfig.json](../clients/ios/ZaumApp/BrandConfig.json) with your organization's identity and palette:

```json
{
  "presetId": "acme-workspace",
  "identity": {
    "appName": "Acme Assistant",
    "wordmark": "ACME AI",
    "assistantName": "Acme",
    "tagline": "Private company intelligence",
    "organizationName": "Acme Corp",
    "markStyle": "monogram",
    "symbolName": "building.2.fill"
  },
  "palette": {
    "backgroundHex": "#0B0F17",
    "surfaceHex": "#131926",
    "surfaceElevatedHex": "#1C2536",
    "accentHex": "#3B82F6",
    "accentSecondaryHex": "#38BDF8",
    "speakingHex": "#6366F1",
    "listeningHex": "#10B981",
    "recordingHex": "#EF4444",
    "warningHex": "#F59E0B",
    "textPrimaryHex": "#F8FAFC",
    "textSecondaryHex": "#94A3B8"
  },
  "style": {
    "cornerRadius": 16,
    "orbStyle": "aurora",
    "preferDarkMode": true
  }
}
```

- `markStyle`: `"sigil"` (default geometric diamond-halo), `"monogram"` (company initial), or `"symbol"` (any SF Symbol in `symbolName`).
- You can also preview built-in themes and test custom app names, company labels, and `#RRGGBB` accent colors live on-device under **Brand & Pair → Whitelabel & Theme**.

## 2. Replace the App Icon

Swap the single 1024×1024 PNG at:

```text
clients/ios/ZaumApp/Assets.xcassets/AppIcon.appiconset/AppIcon.png
```

## 3. Build with Your Bundle ID & Endpoints

Pass your company bundle identifier, team ID, and optional bootstrap endpoints on the `xcodebuild` command line (keeping secrets out of git):

```bash
xcodebuild \
  -project clients/ios/ZaumApp.xcodeproj \
  -scheme ZaumApp \
  -destination 'generic/platform=iOS' \
  DEVELOPMENT_TEAM=YOUR_TEAM_ID \
  PRODUCT_BUNDLE_IDENTIFIER=com.acme.assistant \
  ZAUM_BOOTSTRAP_API_URL=https://zaum.acme.internal \
  ZAUM_BOOTSTRAP_FACE_URL=https://face.acme.internal \
  build
```
