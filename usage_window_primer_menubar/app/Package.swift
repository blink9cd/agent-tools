// swift-tools-version: 6.0
// Usage Window Primer's menu-bar tray: rolling-window status from state.json and config.json,
// a native template menu-bar glyph, a tested core, the live layer, and the executable.
import PackageDescription

let package = Package(
  name: "UsageWindowPrimerMenubar",
  platforms: [.macOS(.v14)],
  products: [
    .executable(name: "usage-window-primer-menubar", targets: ["usage-window-primer-menubar"])
  ],
  dependencies: [.package(path: "../../menubar_kit/swift")],
  targets: [
    .target(
      name: "PrimerCore",
      dependencies: [.product(name: "MenubarKitCore", package: "swift")]),
    .target(
      name: "PrimerLive",
      dependencies: [
        "PrimerCore",
        .product(name: "MenubarKitCore", package: "swift"),
        .product(name: "MenubarKitViews", package: "swift"),
      ]),
    .executableTarget(
      name: "usage-window-primer-menubar",
      dependencies: [
        "PrimerCore",
        "PrimerLive",
        .product(name: "MenubarKitCore", package: "swift"),
        .product(name: "MenubarKitViews", package: "swift"),
      ]),
    .testTarget(
      name: "PrimerCoreTests",
      dependencies: [
        "PrimerCore",
        .product(name: "MenubarKitCore", package: "swift"),
      ]),
    .testTarget(
      name: "PrimerLiveSmokeTests",
      dependencies: [
        "PrimerCore",
        "PrimerLive",
        .product(name: "MenubarKitCore", package: "swift"),
        .product(name: "MenubarKitViews", package: "swift"),
      ]),
  ]
)
