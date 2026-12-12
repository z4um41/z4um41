// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "ZaumCore",
    platforms: [
        .iOS(.v17),
        .macOS(.v14),
    ],
    products: [
        .library(name: "ZaumCore", targets: ["ZaumCore"]),
    ],
    targets: [
        .target(name: "ZaumCore"),
        .testTarget(
            name: "ZaumCoreTests",
            dependencies: ["ZaumCore"]
        ),
    ]
)
