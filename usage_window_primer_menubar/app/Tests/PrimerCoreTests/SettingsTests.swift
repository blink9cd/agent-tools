import Foundation
import Testing

@testable import PrimerCore

private func validSettingsJSON(
  format: Int = 1,
  python: String = "/usr/bin/python3",
  menubar: String = "/opt/primer/menubar.py",
  primerScript: String = "/opt/primer/usage_window_primer.py",
  stateDir: String = "/var/tmp/primer",
  statusHTML: String = "/var/tmp/primer/status.html",
  logFile: String = "/var/tmp/primer/usage_window_primer.log",
  primerLabel: String = "local.usage-window-primer"
) -> Data {
  Data(
    """
    {
      "format": \(format),
      "python": "\(python)",
      "menubar": "\(menubar)",
      "primer_script": "\(primerScript)",
      "state_dir": "\(stateDir)",
      "status_html": "\(statusHTML)",
      "log_file": "\(logFile)",
      "primer_label": "\(primerLabel)"
    }
    """.utf8)
}

@Test func validFormatOneSettingsDecode() throws {
  let settings = try Settings.read(.data(validSettingsJSON())).get()
  #expect(settings.format == 1)
  #expect(settings.python == "/usr/bin/python3")
  #expect(settings.menubar == "/opt/primer/menubar.py")
  #expect(settings.primerScript == "/opt/primer/usage_window_primer.py")
  #expect(settings.stateDir == "/var/tmp/primer")
  #expect(settings.statusHTML == "/var/tmp/primer/status.html")
  #expect(settings.logFile == "/var/tmp/primer/usage_window_primer.log")
  #expect(settings.primerLabel == "local.usage-window-primer")
}

@Test func failedReadsProduceSpecificProblems() {
  #expect(Settings.read(.missing) == .failure(SettingsProblem(text: "settings file missing")))
  #expect(Settings.read(.tooLarge) == .failure(SettingsProblem(text: "settings file too large")))
  #expect(
    Settings.read(.failed("Permission denied"))
      == .failure(SettingsProblem(text: "settings unreadable: Permission denied")))
  #expect(Settings.sizeLimit == 65_536)
  #expect(
    Settings.settingsRelativePath
      == "Library/Application Support/usage-window-primer-menubar/settings.json")
}

@Test func malformedOrUnsupportedFormatSettingsAreRefused() {
  #expect(
    Settings.read(.data(Data("{}".utf8)))
      == .failure(SettingsProblem(text: "settings file malformed")))
  #expect(
    Settings.read(.data(validSettingsJSON(format: 2)))
      == .failure(SettingsProblem(text: "settings file format 2 is not supported")))
}

@Test func invalidPathsAndPrimerLabelAreRefused() {
  let malformed = SettingsProblem(text: "settings file malformed")
  let badPaths = ["", "relative/path", "/bad\\npath", "/bad\\u0000path", "/bad\\u007fpath"]
  for bad in badPaths {
    #expect(Settings.read(.data(validSettingsJSON(python: bad))) == .failure(malformed))
    #expect(Settings.read(.data(validSettingsJSON(menubar: bad))) == .failure(malformed))
    #expect(Settings.read(.data(validSettingsJSON(primerScript: bad))) == .failure(malformed))
    #expect(Settings.read(.data(validSettingsJSON(stateDir: bad))) == .failure(malformed))
    #expect(Settings.read(.data(validSettingsJSON(statusHTML: bad))) == .failure(malformed))
    #expect(Settings.read(.data(validSettingsJSON(logFile: bad))) == .failure(malformed))
  }
  let badLabels = ["", "-leading-dash", "bad\\nlabel", "bad\\u0000label", "bad\\u007flabel"]
  for bad in badLabels {
    #expect(Settings.read(.data(validSettingsJSON(primerLabel: bad))) == .failure(malformed))
  }
}
