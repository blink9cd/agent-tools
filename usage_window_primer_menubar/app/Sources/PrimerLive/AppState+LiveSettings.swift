// Extension of `AppState` that finds the live app's settings on this Mac.
//
// Excluded from coverage as a real-host seam: it only wires file probes into the tested
// `Settings.load`.
import Foundation
import MenubarKitCore
import PrimerCore

extension AppState {
  /// Load local `settings.json` or fall back to bundled `homebrew-runtime.json`.
  static func loadLiveSettings(home: URL) -> Result<Settings, SettingsProblem> {
    let settingsPath = home.appendingPathComponent(Settings.settingsRelativePath).path
    let bundledURL = Bundle.main.url(
      forResource: HomebrewRuntimeSpec.resourceName, withExtension: nil)
    let probes = HomebrewProbes(
      isDirectory: { path in
        var isDir: ObjCBool = false
        return FileManager.default.fileExists(atPath: path, isDirectory: &isDir) && isDir.boolValue
      },
      fileExists: { path in
        var isDir: ObjCBool = false
        return FileManager.default.fileExists(atPath: path, isDirectory: &isDir) && !isDir.boolValue
      },
      isExecutable: { path in
        var isDir: ObjCBool = false
        return FileManager.default.fileExists(atPath: path, isDirectory: &isDir)
          && !isDir.boolValue
          && FileManager.default.isExecutableFile(atPath: path)
      }
    )
    let lookup = Settings.HomebrewLookup(
      home: home.path,
      inheritedPath: ProcessInfo.processInfo.environment["PATH"],
      probes: probes
    )
    let loaded = Settings.load(
      settingsExists: FileManager.default.fileExists(atPath: settingsPath),
      loadSettings: {
        Settings.read(LocalFileReader.read(settingsPath, limit: Settings.sizeLimit))
      },
      readBundledRuntime: {
        guard let bundledURL else { return .missing }
        return LocalFileReader.read(bundledURL.path, limit: HomebrewRuntimeSpec.maxBytes)
      },
      lookup: lookup
    )
    if case .success(let resolved) = loaded, let path = resolved.path {
      setenv("PATH", path, 1)
    }
    return loaded.map(\.settings)
  }
}
