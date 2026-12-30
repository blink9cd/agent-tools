import Foundation

/// Parsed major.minor Python interpreter version for runtime-floor checks.
public struct PythonVersion: Equatable, Comparable, Sendable {
  /// Minimum supported Python runtime matching `requires-python = ">=3.12"`.
  public static let minimum = PythonVersion(major: 3, minor: 12)

  public let major: Int
  public let minor: Int

  public init(major: Int, minor: Int) {
    self.major = major
    self.minor = minor
  }

  public static func < (lhs: PythonVersion, rhs: PythonVersion) -> Bool {
    if lhs.major != rhs.major { return lhs.major < rhs.major }
    return lhs.minor < rhs.minor
  }
}

/// Pure version-parsing and candidate-selection helpers for locating Python 3.12+ and
/// CLI executables on macOS.
public enum PythonDiscovery {
  /// Standard python.org framework versions directory on macOS.
  public static let frameworkVersionsRoot = "/Library/Frameworks/Python.framework/Versions"
  /// Standard Homebrew binary directories in preference order.
  public static let homebrewSearchDirs = [
    "/opt/homebrew/bin",
    "/usr/local/bin",
  ]
  /// Default system search directories for general executables.
  public static let defaultSearchDirs = homebrewSearchDirs + ["/usr/bin"]

  /// Parse the `major.minor` version from `python3 --version` output (for example
  /// `"Python 3.12.4\n"` or `"3.13.1"`).
  public static func parseVersion(_ output: String) -> PythonVersion? {
    for token in output.split(whereSeparator: { $0.isWhitespace }) {
      let parts = token.split(separator: ".")
      guard parts.count >= 2,
        let major = Int(parts[0]),
        let minor = Int(parts[1]),
        major >= 0,
        minor >= 0
      else { continue }
      return PythonVersion(major: major, minor: minor)
    }
    return nil
  }

  /// Return whether `version` meets the Python 3.12+ runtime floor.
  public static func isSupported(_ version: PythonVersion) -> Bool {
    version >= PythonVersion.minimum
  }

  /// Build python.org framework `bin` directories from version folder names, newest first.
  public static func frameworkBinDirs(
    versionNames: [String],
    root: String = frameworkVersionsRoot
  ) -> [String] {
    var parsed: [(version: PythonVersion, name: String)] = []
    for name in versionNames {
      let parts = name.split(separator: ".")
      guard parts.count == 2,
        let major = Int(parts[0]),
        let minor = Int(parts[1]),
        major >= 0,
        minor >= 0
      else { continue }
      parsed.append((version: PythonVersion(major: major, minor: minor), name: name))
    }
    parsed.sort { lhs, rhs in
      if lhs.version != rhs.version { return lhs.version > rhs.version }
      return lhs.name > rhs.name
    }
    return parsed.map { "\(root)/\($0.name)/bin" }
  }

  /// Build the deduplicated search directory list for `name`.
  ///
  /// For `python3`, Homebrew and python.org framework installs precede inherited `PATH`
  /// entries and `/usr/bin` so macOS's older system Python does not shadow a 3.12+ install.
  public static func candidateSearchDirs(
    name: String,
    inheritedPath: String?,
    home: String,
    frameworkVersionNames: [String] = []
  ) -> [String] {
    let envDirs = (inheritedPath ?? "").unicodeScalars
      .split(separator: ":")
      .map { String(String.UnicodeScalarView($0)) }
      .filter { entry in
        entry.hasPrefix("/")
          && !entry.unicodeScalars.contains { $0.properties.generalCategory == .control }
      }
    let userDirs = [
      (home as NSString).appendingPathComponent(".local/bin"),
      (home as NSString).appendingPathComponent(".npm-global/bin"),
    ]
    let rawDirs: [String]
    if name == "python3" {
      let frameworkDirs = frameworkBinDirs(versionNames: frameworkVersionNames)
      rawDirs = homebrewSearchDirs + frameworkDirs + envDirs + ["/usr/bin"] + userDirs
    } else {
      rawDirs = envDirs + defaultSearchDirs + userDirs
    }
    var seen = Set<String>()
    return rawDirs.filter { seen.insert($0).inserted }
  }

  /// Pick the first `python3` in `dirs` that is executable and reports Python 3.12+.
  public static func selectPython(
    in dirs: [String],
    isExecutable: (String) -> Bool,
    probeVersion: (String) -> PythonVersion?
  ) -> String? {
    for dir in dirs {
      let candidate = (dir as NSString).appendingPathComponent("python3")
      guard isExecutable(candidate),
        let version = probeVersion(candidate),
        isSupported(version)
      else { continue }
      return candidate
    }
    return nil
  }
}
