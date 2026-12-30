import Foundation
import MenubarKitCore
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
  #expect(Settings.alertScheme == "usage-window-primer")
  #expect(
    AlertURL.isAlert(
      URL(string: "usage-window-primer://alert")!, scheme: Settings.alertScheme))
  #expect(
    !AlertURL.isAlert(
      URL(string: "other-scheme://alert")!, scheme: Settings.alertScheme))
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
  let badPaths = [
    "",
    "relative/path",
    "/bad\\npath",
    "/bad\\u0000path",
    "/bad\\u007fpath",
    "/bad\\u0085path",
    "/bad\\u009bpath",
  ]
  for bad in badPaths {
    #expect(Settings.read(.data(validSettingsJSON(python: bad))) == .failure(malformed))
    #expect(Settings.read(.data(validSettingsJSON(menubar: bad))) == .failure(malformed))
    #expect(Settings.read(.data(validSettingsJSON(primerScript: bad))) == .failure(malformed))
    #expect(Settings.read(.data(validSettingsJSON(stateDir: bad))) == .failure(malformed))
    #expect(Settings.read(.data(validSettingsJSON(statusHTML: bad))) == .failure(malformed))
    #expect(Settings.read(.data(validSettingsJSON(logFile: bad))) == .failure(malformed))
  }
  let badLabels = [
    "",
    "-leading-dash",
    "bad\\nlabel",
    "bad\\u0000label",
    "bad\\u007flabel",
    "bad\\u0085label",
    "bad\\u009blabel",
  ]
  for bad in badLabels {
    #expect(Settings.read(.data(validSettingsJSON(primerLabel: bad))) == .failure(malformed))
  }
}

private func emptyLookup() -> Settings.HomebrewLookup {
  Settings.HomebrewLookup(
    home: "/var/tmp/example",
    probes: HomebrewProbes(
      isDirectory: { _ in false },
      fileExists: { _ in false },
      isExecutable: { _ in false }
    )
  )
}

@Test func loadPrefersSettingsJsonOverBundledHomebrewRuntime() throws {
  var bundledRead = false
  let loaded = try Settings.load(
    settingsExists: true,
    loadSettings: { Settings.read(.data(validSettingsJSON())) },
    readBundledRuntime: {
      bundledRead = true
      return .missing
    },
    lookup: emptyLookup()
  ).get()
  #expect(!bundledRead)
  #expect(loaded.settings.python == "/usr/bin/python3")
  #expect(loaded.path == nil)
}

@Test func loadFallsBackToBundledHomebrewRuntimeWhenSettingsMissing() throws {
  let bundled = """
    {
      "formula": "agent-tools",
      "python_rel": "libexec/venv/bin/python",
      "script_rel": "libexec/usage_window_primer_menubar/menubar.py",
      "scripts": {
        "primer": "libexec/usage_window_primer/usage_window_primer.py"
      }
    }
    """
  let prefix = "/opt/homebrew/opt/agent-tools"
  let dirs: Set<String> = [prefix]
  let files: Set<String> = [
    "\(prefix)/libexec/usage_window_primer_menubar/menubar.py",
    "\(prefix)/libexec/usage_window_primer/usage_window_primer.py",
  ]
  let execs: Set<String> = ["\(prefix)/libexec/venv/bin/python"]
  let lookup = Settings.HomebrewLookup(
    home: "/var/tmp/example",
    inheritedPath: "/usr/bin:/bin",
    probes: HomebrewProbes(
      isDirectory: { dirs.contains($0) },
      fileExists: { files.contains($0) },
      isExecutable: { execs.contains($0) }
    )
  )

  let loaded = try Settings.load(
    settingsExists: false,
    loadSettings: { .failure(SettingsProblem(text: "unused")) },
    readBundledRuntime: { .data(Data(bundled.utf8)) },
    lookup: lookup
  ).get()

  #expect(loaded.settings.python == "\(prefix)/libexec/venv/bin/python")
  #expect(loaded.settings.menubar == "\(prefix)/libexec/usage_window_primer_menubar/menubar.py")
  #expect(
    loaded.settings.primerScript
      == "\(prefix)/libexec/usage_window_primer/usage_window_primer.py")
  #expect(loaded.settings.stateDir == "/var/tmp/example/.usage_window_primer")
  #expect(loaded.path == "\(prefix)/bin:/opt/homebrew/bin:/usr/bin:/bin")
}

@Test func loadReportsBundledRuntimeFileReadProblems() {
  let missing = Settings.load(
    settingsExists: false,
    loadSettings: { .failure(SettingsProblem(text: "unused")) },
    readBundledRuntime: { .missing },
    lookup: emptyLookup()
  )
  #expect(missing == .failure(SettingsProblem(text: "settings file missing")))

  let tooLarge = Settings.load(
    settingsExists: false,
    loadSettings: { .failure(SettingsProblem(text: "unused")) },
    readBundledRuntime: { .tooLarge },
    lookup: emptyLookup()
  )
  #expect(tooLarge == .failure(SettingsProblem(text: "bundled homebrew runtime too large")))

  let unreadable = Settings.load(
    settingsExists: false,
    loadSettings: { .failure(SettingsProblem(text: "unused")) },
    readBundledRuntime: { .failed("denied") },
    lookup: emptyLookup()
  )
  #expect(
    unreadable == .failure(SettingsProblem(text: "bundled homebrew runtime unreadable: denied")))
}

@Test func loadReportsBundledRuntimeDecodeResolveAndMissingPrimerScriptProblems() {
  let malformed = Settings.load(
    settingsExists: false,
    loadSettings: { .failure(SettingsProblem(text: "unused")) },
    readBundledRuntime: { .data(Data("{".utf8)) },
    lookup: emptyLookup()
  )
  #expect(malformed == .failure(SettingsProblem(text: HomebrewRuntimeError.malformed.description)))

  let noPrimerJSON = """
    {
      "formula": "agent-tools",
      "python_rel": "libexec/venv/bin/python",
      "script_rel": "libexec/usage_window_primer_menubar/menubar.py"
    }
    """
  let prefix = "/opt/homebrew/opt/agent-tools"
  let dirs: Set<String> = [prefix]
  let files: Set<String> = ["\(prefix)/libexec/usage_window_primer_menubar/menubar.py"]
  let execs: Set<String> = ["\(prefix)/libexec/venv/bin/python"]
  let lookup = Settings.HomebrewLookup(
    home: "/var/tmp/example",
    probes: HomebrewProbes(
      isDirectory: { dirs.contains($0) },
      fileExists: { files.contains($0) },
      isExecutable: { execs.contains($0) }
    )
  )
  let noPrimer = Settings.load(
    settingsExists: false,
    loadSettings: { .failure(SettingsProblem(text: "unused")) },
    readBundledRuntime: { .data(Data(noPrimerJSON.utf8)) },
    lookup: lookup
  )
  #expect(
    noPrimer == .failure(SettingsProblem(text: "bundled homebrew runtime missing primer script")))

  let missingFormula = Settings.load(
    settingsExists: false,
    loadSettings: { .failure(SettingsProblem(text: "unused")) },
    readBundledRuntime: { .data(Data(noPrimerJSON.utf8)) },
    lookup: emptyLookup()
  )
  if case .failure(let problem) = missingFormula {
    #expect(problem.text.contains("brew install agent-tools"))
  } else {
    Issue.record("expected missing formula failure")
  }
}

@Test func settingsRepairsAndRoundTripsAndLocalRecoveryProducesValidDefaults() throws {
  let repaired = try Settings.repaired(
    python: "/usr/bin/python3",
    menubar: "/opt/primer/menubar.py",
    primerScript: "/opt/primer/usage_window_primer.py",
    home: "/var/tmp/example"
  ).get()
  let encoded = try repaired.encodedJSON()
  #expect(try Settings.read(.data(encoded)).get() == repaired)

  let badRepair = Settings.repaired(
    python: "relative/python3",
    menubar: "/opt/primer/menubar.py",
    primerScript: "/opt/primer/usage_window_primer.py",
    home: "/var/tmp/example")
  if case .failure = badRepair {
  } else {
    Issue.record("expected invalid repair path to fail")
  }

  let sampleDate = try #require(ISOInstant.instant("2026-06-15T12:30:45Z"))
  #expect(
    LocalRecoveryModel.asideFilename(stem: "state", now: sampleDate)
      == "state.unreadable-20260615T123045Z.json")
  #expect(
    LocalRecoveryModel.asideFilename(stem: "config", now: sampleDate, attempt: 2)
      == "config.unreadable-20260615T123045Z-2.json")

  let defaultData = try LocalRecoveryModel.defaultConfigData()
  guard case .loaded(let cfg) = PrimerConfigSnapshot.read(.data(defaultData)) else {
    Issue.record("expected default config JSON to decode cleanly")
    return
  }
  #expect(cfg.pollMinutes == 5)
  #expect(cfg.enabledTargetIDs.isEmpty)
  #expect(PrimerTargets.all.allSatisfy { !cfg.showsUsage($0.id) })
}
