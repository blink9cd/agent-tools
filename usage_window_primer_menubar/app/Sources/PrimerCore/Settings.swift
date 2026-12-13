import Foundation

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
public struct Settings: Decodable, Equatable, Sendable {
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

  /// Whether `value` contains any ASCII control character (`0x00...0x1F` or `0x7F`).
  private static func hasControlChar(_ value: String) -> Bool {
    value.unicodeScalars.contains { $0.value <= 0x1F || $0.value == 0x7F }
  }

  /// Whether `path` is a non-empty absolute path free of ASCII control characters.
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
}
