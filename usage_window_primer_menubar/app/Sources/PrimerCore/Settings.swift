import Foundation
import MenubarKitCore

/// How reading one small file ended. The live layer's reader produces it; the core turns it
/// into a value or a problem description.
public enum FileRead: Equatable, Sendable {
  /// The file's whole content.
  case data(Data)
  /// There is no file at the path.
  case missing
  /// The file is larger than the limit given.
  case tooLarge
  /// The file could not be read, for the reason given.
  case failed(String)
}

/// Why the settings file could not be used, as the line the menu shows.
public struct SettingsProblem: Error, Equatable, Sendable {
  /// The problem description.
  public let text: String

  /// Create a settings problem with `text`.
  public init(text: String) {
    self.text = text
  }
}

/// The installer's `settings.json`: the interpreter, scripts, state paths, and launchd label.
public struct Settings: Codable, Equatable, Sendable {
  /// The largest settings file read, in bytes.
  public static let sizeLimit = 64 * 1024
  /// The one format this build reads.
  public static let supportedFormat = 1
  /// The app's display name shown in the menu title and accessibility labels.
  public static let displayName = "Usage Window Primer"
  /// The default launchd label of the primer agent.
  public static let defaultPrimerLabel = "local.usage-window-primer"
  /// The launchd label of the menu-bar app's own agent.
  public static let loginLabel = "local.usage-window-primer.menubar"
  /// The custom URL scheme registered for alert notification hand-off.
  public static let alertScheme = "usage-window-primer"
  /// The default settings path relative to the user's home directory.
  public static let settingsRelativePath =
    "Library/Application Support/usage-window-primer-menubar/settings.json"
  /// The default state directory relative to the user's home directory.
  public static let defaultStateDirRelativePath = ".usage_window_primer"

  /// The format number.
  public let format: Int
  /// The Python interpreter that runs both scripts.
  public let python: String
  /// The installed `menubar.py`, which the switches call.
  public let menubar: String
  /// The `usage_window_primer.py` script, which Ping Now and status rendering call.
  public let primerScript: String
  /// The state directory holding `state.json` and `config.json`.
  public let stateDir: String
  /// The HTML status page path.
  public let statusHTML: String
  /// The primer log file path.
  public let logFile: String
  /// The primer agent's launchd label.
  public let primerLabel: String

  /// Construct settings from explicit fields.
  public init(
    format: Int,
    python: String,
    menubar: String,
    primerScript: String,
    stateDir: String,
    statusHTML: String,
    logFile: String,
    primerLabel: String
  ) {
    self.format = format
    self.python = python
    self.menubar = menubar
    self.primerScript = primerScript
    self.stateDir = stateDir
    self.statusHTML = statusHTML
    self.logFile = logFile
    self.primerLabel = primerLabel
  }

  private enum CodingKeys: String, CodingKey {
    case format, python, menubar
    case primerScript = "primer_script"
    case stateDir = "state_dir"
    case statusHTML = "status_html"
    case logFile = "log_file"
    case primerLabel = "primer_label"
  }

  /// Encode this `Settings` value as sorted, pretty-printed UTF-8 JSON with trailing newline.
  public func encodedJSON() throws -> Data {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
    var data = try encoder.encode(self)
    data.append(0x0A)
    return data
  }

  /// Build and validate a repaired format-1 `Settings` pointing at `python` and `primerScript`.
  public static func repaired(
    python: String,
    menubar: String,
    primerScript: String,
    home: String,
    primerLabel: String = defaultPrimerLabel
  ) -> Result<Settings, SettingsProblem> {
    let stateDir = (home as NSString).appendingPathComponent(defaultStateDirRelativePath)
    let statusHTML = (stateDir as NSString).appendingPathComponent("status.html")
    let logFile = (stateDir as NSString).appendingPathComponent("usage_window_primer.log")
    let candidate = Settings(
      format: supportedFormat,
      python: python,
      menubar: menubar,
      primerScript: primerScript,
      stateDir: stateDir,
      statusHTML: statusHTML,
      logFile: logFile,
      primerLabel: primerLabel)
    guard let data = try? candidate.encodedJSON() else {  // coverage: ignore: encode cannot fail
      return .failure(SettingsProblem(text: "could not encode repaired settings"))
    }
    return read(.data(data))
  }

  /// Decode `read` into validated `Settings`, or return a `SettingsProblem`.
  public static func read(_ read: FileRead) -> Result<Settings, SettingsProblem> {
    switch read {
    case .missing:
      .failure(SettingsProblem(text: "settings file missing"))
    case .tooLarge:
      .failure(SettingsProblem(text: "settings file too large"))
    case .failed(let reason):
      .failure(SettingsProblem(text: "settings unreadable: \(reason)"))
    case .data(let data):
      decode(data)
    }
  }

  /// Decode and validate `data`, refusing malformed, invalid, or unsupported format versions.
  private static func decode(_ data: Data) -> Result<Settings, SettingsProblem> {
    guard let settings = try? JSONDecoder().decode(Settings.self, from: data) else {
      return .failure(SettingsProblem(text: "settings file malformed"))
    }
    guard settings.format == supportedFormat else {
      return .failure(
        SettingsProblem(text: "settings file format \(settings.format) is not supported"))
    }
    guard isValid(settings) else {
      return .failure(SettingsProblem(text: "settings file malformed"))
    }
    return .success(settings)
  }

  /// Whether `value` contains any Unicode control character (C0, DEL, or C1).
  private static func hasControlChar(_ value: String) -> Bool {
    value.unicodeScalars.contains { $0.properties.generalCategory == .control }
  }

  /// Whether `path` is a non-empty absolute path free of control characters.
  private static func isValidAbsolutePath(_ path: String) -> Bool {
    path.hasPrefix("/") && !hasControlChar(path)
  }

  /// Whether `label` is a non-empty launchd label free of control characters and leading `-`.
  private static func isValidLabel(_ label: String) -> Bool {
    !label.isEmpty && !label.hasPrefix("-") && !hasControlChar(label)
  }

  /// Whether every path and label in `settings` is safe to pass to child commands.
  private static func isValid(_ settings: Settings) -> Bool {
    let paths = [
      settings.python, settings.menubar, settings.primerScript,
      settings.stateDir, settings.statusHTML, settings.logFile,
    ]
    return paths.allSatisfy(isValidAbsolutePath) && isValidLabel(settings.primerLabel)
  }

  /// Resolved settings plus an optional synthesized Homebrew `PATH`.
  public struct Loaded: Equatable, Sendable {
    /// The resolved tray settings.
    public let settings: Settings
    /// Synthesized child `PATH` when loaded from bundled Homebrew metadata, else `nil`.
    public let path: String?

    /// Construct a loaded settings result.
    public init(settings: Settings, path: String?) {
      self.settings = settings
      self.path = path
    }
  }

  /// Injectable filesystem and environment lookup used when resolving Homebrew metadata.
  public struct HomebrewLookup: Sendable {
    /// The user's home directory path.
    public let home: String
    /// Homebrew roots searched in order.
    public let roots: [String]
    /// Inherited `PATH` environment value, if any.
    public let inheritedPath: String?
    /// Injectable directory, regular-file, and executable probes.
    public let probes: HomebrewProbes

    /// Construct a lookup configuration.
    public init(
      home: String,
      roots: [String] = HomebrewRuntime.defaultRoots,
      inheritedPath: String? = nil,
      probes: HomebrewProbes
    ) {
      self.home = home
      self.roots = roots
      self.inheritedPath = inheritedPath
      self.probes = probes
    }
  }

  /// Build `Settings` from a resolved portable Homebrew runtime and user `home`.
  public static func fromHomebrewRuntime(
    _ runtime: ResolvedHomebrewRuntime,
    home: String
  ) -> Result<Settings, SettingsProblem> {
    guard let primerScript = runtime.scripts["primer"] else {
      return .failure(SettingsProblem(text: "bundled homebrew runtime missing primer script"))
    }
    let stateDir = (home as NSString).appendingPathComponent(defaultStateDirRelativePath)
    let statusHTML = (stateDir as NSString).appendingPathComponent("status.html")
    let logFile = (stateDir as NSString).appendingPathComponent("usage_window_primer.log")
    return .success(
      Settings(
        format: supportedFormat,
        python: runtime.python,
        menubar: runtime.script,
        primerScript: primerScript,
        stateDir: stateDir,
        statusHTML: statusHTML,
        logFile: logFile,
        primerLabel: defaultPrimerLabel
      ))
  }

  /// Load local `settings.json` when present; otherwise fall back to bundled
  /// `homebrew-runtime.json` and resolve the backing Homebrew formula at runtime.
  public static func load(
    settingsExists: Bool,
    loadSettings: () -> Result<Settings, SettingsProblem>,
    readBundledRuntime: () -> FileRead,
    lookup: HomebrewLookup
  ) -> Result<Loaded, SettingsProblem> {
    HomebrewRuntime.loadWithFallback(
      settingsExists: settingsExists,
      loadSettings: { loadSettings().map { Loaded(settings: $0, path: nil) } },
      loadBundledRuntime: {
        switch readBundledRuntime() {
        case .missing:
          return .failure(SettingsProblem(text: "settings file missing"))
        case .tooLarge:
          return .failure(SettingsProblem(text: "bundled homebrew runtime too large"))
        case .failed(let reason):
          return .failure(SettingsProblem(text: "bundled homebrew runtime unreadable: \(reason)"))
        case .data(let data):
          switch HomebrewRuntimeSpec.decode(data) {
          case .failure(let error):
            return .failure(SettingsProblem(text: error.description))
          case .success(let runtimeConfig):
            switch HomebrewRuntime.resolve(
              runtimeConfig,
              roots: lookup.roots,
              inheritedPath: lookup.inheritedPath,
              probes: lookup.probes
            ) {
            case .failure(let error):
              return .failure(SettingsProblem(text: error.description))
            case .success(let resolved):
              return fromHomebrewRuntime(resolved, home: lookup.home).map {
                Loaded(settings: $0, path: resolved.path)
              }
            }
          }
        }
      }
    )
  }
}
