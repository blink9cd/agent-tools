// The SwiftUI side's state: state.json and config.json read and drawn, FileWatch on state_dir,
// 60-second MenubarClock tick, LaunchdOverrides refresh, Ping Now, Open Status Window, Open Log,
// and what was acknowledged. The switches are in AppState+Switches.swift.
//
// Excluded from coverage as a real-host seam: it wires files, processes, run-loop timers, and
// launchd overrides together. Pure logic lives in PrimerCore; wiring is driven by
// PrimerLiveSmokeTests over a scripted runner and temporary directory.
import AppKit
import Foundation
import MenubarKitCore
import MenubarKitViews
import PrimerCore

/// Host seams injected into `AppState` so tests never spawn real processes or quit the test host.
struct AppSeams {
  let runner: any CommandRunner
  let clock: any MenubarClock
  let uid: UInt32
  let today: @MainActor () -> Date
  /// When the Mac last woke or started, or nil when that is not known.
  let awakeSince: @MainActor () -> Date?
  let version: String
  /// Where the acknowledged problems are kept between launches.
  let acknowledgments: any AcknowledgmentStore
  let openPath: @MainActor (String) -> Void
  let quit: @MainActor () -> Void
  /// Path to the tray's own `settings.json` for in-app repair.
  let settingsPath: String
  /// Prompt the user to choose a local file (returns selected path or nil if canceled).
  let pickFile: @MainActor (String) -> String?
  /// Locate an executable by bare name (returns path or nil if missing).
  let findExecutable: @MainActor (String) -> String?
  /// Reveal a directory or file in Finder.
  let revealPath: @MainActor (String) -> Void

  init(
    runner: any CommandRunner,
    clock: any MenubarClock,
    uid: UInt32,
    today: @escaping @MainActor () -> Date,
    awakeSince: @escaping @MainActor () -> Date?,
    version: String,
    acknowledgments: any AcknowledgmentStore,
    openPath: @escaping @MainActor (String) -> Void,
    quit: @escaping @MainActor () -> Void,
    settingsPath: String = FileManager.default.homeDirectoryForCurrentUser
      .appendingPathComponent(Settings.settingsRelativePath).path,
    pickFile: @escaping @MainActor (String) -> String? = { _ in nil },
    findExecutable: @escaping @MainActor (String) -> String? = {
      LocalRecovery.discoverExecutable($0)
    },
    revealPath: @escaping @MainActor (String) -> Void = { _ in }
  ) {
    self.runner = runner
    self.clock = clock
    self.uid = uid
    self.today = today
    self.awakeSince = awakeSince
    self.version = version
    self.acknowledgments = acknowledgments
    self.openPath = openPath
    self.quit = quit
    self.settingsPath = settingsPath
    self.pickFile = pickFile
    self.findExecutable = findExecutable
    self.revealPath = revealPath
  }
}

/// Observable menu-bar state driving `MenuView` and `BarLabelImage`.
@MainActor
public final class AppState: ObservableObject {
  /// Minute tick interval for refreshing countdowns and window boundaries.
  static let tickSeconds: Double = 60
  /// Launchd label for the menu-bar app's own Start at login switch.
  static let loginID = Settings.loginLabel

  /// A target's SEND PINGS switch in `pending` and `failures`.
  static func pingSwitchID(_ targetID: String) -> String {
    "pings:\(targetID)"
  }

  /// A target's SHOW USAGE switch in `pending` and `failures`.
  static func usageSwitchID(_ targetID: String) -> String {
    "usage:\(targetID)"
  }

  /// Derived menu model redrawn on every state, config, switch, or clock change.
  @Published private(set) var menu: PrimerCore.Menu
  /// Whether `Ping Now` is currently running.
  @Published private(set) var pingInFlight = false
  /// Why the last `Ping Now` failed, cleared on the next attempt, or that it was skipped,
  /// cleared once no check is running.
  @Published private(set) var pingFailure: String?
  /// Whether `state.json` is being moved aside.
  @Published var setAsideInFlight = false
  /// Why `state.json` was not moved aside, until the file changes or another button is used.
  @Published var setAsideNote: FileNote?
  /// Whether `config.json` is being reset, or waits its turn to be.
  @Published var resetInFlight = false
  /// Why `config.json` was not reset, kept as long as `setAsideNote` is.
  @Published var resetNote: FileNote?
  /// Whether `Open Status Window` is currently rendering `status.html`.
  @Published private(set) var openStatusInFlight = false
  /// Last `Open Status Window` render failure line, cleared on the next attempt.
  @Published private(set) var openStatusFailure: String?
  /// Whether the Settings disclosure is expanded.
  @Published var settingsOpen = false
  /// Switch identifiers whose command or read-back is currently running.
  @Published var pending: Set<String> = []
  /// Failure lines keyed by switch identifier.
  @Published var failures: [String: String] = [:]
  /// Last-read launchd disabled override table.
  @Published private(set) var disabled: [String: Bool] = [:]
  /// Whether an in-app Doctor preflight run is currently in flight.
  @Published var doctorInFlight = false
  /// Latest structured Doctor report, if available.
  @Published var doctorReport: DoctorReport?
  /// Latest Doctor launch or parse error, if any.
  @Published var doctorError: String?
  /// Error from a remediation button clicked inside `DoctorWindowView`.
  @Published var doctorActionError: String?
  /// Editable config draft bound to `SettingsEditorView`.
  @Published var configDraft = ConfigDraft(pollMinutes: 5, startText: "", targets: [])
  /// Error shown when `config.json` cannot be loaded into the editor.
  @Published var configLoadError: String?
  /// Whether `configLoadError` is specifically because `config.json` does not exist yet.
  @Published var configLoadMissing = false
  /// Optional `--last-run` timestamp string for in-app Install / Reinstall.
  @Published var lastRunText = ""
  /// Whether `poll_minutes` changed while the scheduler has not yet re-applied it.
  @Published var scheduleNeedsApply = false
  /// Client-side validation errors for `configDraft`.
  @Published var configValidationErrors: [String] = []
  /// Whether saving `configDraft` via `--mode set-config` is in flight.
  @Published var configSaveInFlight = false
  /// Confirmation message after saving `configDraft`.
  @Published var configSaveMessage: String?
  /// Backend error message if saving `configDraft` failed.
  @Published var configSaveError: String?
  /// Whether the user dismissed the top `settings.json` banner for the current session.
  @Published var settingsBannerDismissed = false

  /// Parsed `settings.json` or the problem preventing it from loading.
  @Published private(set) var settings: Result<Settings, SettingsProblem>
  /// Directory holding `state.json` and `config.json`.
  private(set) var stateDir: String
  /// Path to `status.html`.
  private(set) var statusHTMLPath: String
  /// Path to `usage_window_primer.log`.
  private(set) var logFilePath: String
  /// Launchd label for the primer agent switch.
  private(set) var primerLabel: String

  let seams: AppSeams
  /// The problems the user has acknowledged.
  var acknowledgments: Acknowledgments
  /// `configDraft` as last loaded or saved: a save sends only what differs from it.
  var configBaseline = ConfigDraft(pollMinutes: 5, startText: "", targets: [])
  private var watch: FileWatch?
  private var tick: (any Cancellable)?
  var configWrites: [ConfigWrite] = []

  /// Create state from parsed settings and injected seams, building the initial menu.
  init(settings: Result<Settings, SettingsProblem>, fallbackStateDir: String, seams: AppSeams) {
    self.settings = settings
    self.seams = seams
    let loadedSettings = try? settings.get()
    let resolvedStateDir = loadedSettings?.stateDir ?? fallbackStateDir
    stateDir = resolvedStateDir
    statusHTMLPath =
      loadedSettings?.statusHTML
      ?? (resolvedStateDir as NSString).appendingPathComponent("status.html")
    logFilePath =
      loadedSettings?.logFile
      ?? (resolvedStateDir as NSString).appendingPathComponent("usage_window_primer.log")
    primerLabel = loadedSettings?.primerLabel ?? Settings.defaultPrimerLabel
    acknowledgments = seams.acknowledgments.load()
    menu = Self.menu(
      for: Self.readFiles(
        stateDir: resolvedStateDir, primerOn: true, pingInFlight: false,
        canRunCommands: loadedSettings != nil, seams: seams),
      store: seams.acknowledgments, acknowledgments: &acknowledgments)
  }

  /// Create and start the live application state reading from the user's home directory.
  public static func live() -> AppState {
    let home = FileManager.default.homeDirectoryForCurrentUser
    let settings = loadLiveSettings(home: home)
    let fallbackStateDir = home.appendingPathComponent(Settings.defaultStateDirRelativePath).path
    let seams = AppSeams(
      runner: ProcessCommandRunner(),
      clock: RunLoopClock(),
      uid: getuid(),
      today: { Date() },
      awakeSince: { AwakeSince.now() },
      version: bundleVersion(),
      acknowledgments: UserDefaultsAcknowledgmentStore(defaults: .standard),
      openPath: { MenuActions.open($0) },
      quit: { MenuActions.quit() },
      settingsPath: home.appendingPathComponent(Settings.settingsRelativePath).path,
      pickFile: { prompt in
        let panel = NSOpenPanel()
        panel.message = prompt
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        return panel.runModal() == .OK ? panel.url?.path : nil
      },
      findExecutable: { LocalRecovery.discoverExecutable($0) },
      revealPath: { path in
        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
      })
    let state = AppState(settings: settings, fallbackStateDir: fallbackStateDir, seams: seams)
    state.start()
    return state
  }

  static func bundleVersion(_ bundle: Bundle = .main) -> String {
    bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""
  }

  /// Start watching `stateDir`, arm the 60-second clock tick, and query launchd overrides.
  func start() {
    let watchedFile = (stateDir as NSString).appendingPathComponent("state.json")
    let watch = FileWatch(file: watchedFile) { [weak self] in self?.reload() }
    watch.start()
    self.watch = watch
    tick = seams.clock.repeating(every: Self.tickSeconds) { [weak self] in self?.reload() }
    refreshSwitches()
  }

  /// Stop watching `stateDir` and cancel the clock tick.
  func stop() {
    watch?.stop()
    watch = nil
    tick?.cancel()
    tick = nil
  }

  /// Called when the user opens the menu: refresh files and launchd overrides.
  func menuOpened() {
    reload()
    refreshSwitches()
  }

  /// Re-read `state.json` and `config.json` and rebuild `menu`, dropping a skipped Ping Now's
  /// line once the check that was running has ended.
  func reload() {
    if pingFailure == Commands.skippedNote, !TickLock.isHeld(inStateDir: stateDir) {
      pingFailure = nil
    }
    redraw()
  }

  /// Rebuild `menu` from the files as they are now.
  func redraw() {
    menu = Self.menu(
      for: Self.readFiles(
        stateDir: stateDir, primerOn: primerOn, pingInFlight: pingInFlight,
        canRunCommands: loaded != nil, seams: seams),
      store: seams.acknowledgments, acknowledgments: &acknowledgments)
    dropOldFileNotes()
  }

  /// Menu-bar dot/count state.
  public var bar: BarState { menu.bar }

  /// Accessibility label for the menu-bar item.
  public var barSpoken: String { menu.barSpoken }

  /// Whether switches can execute commands.
  var canSwitch: Bool { loaded != nil }

  /// Whether the log file currently exists to open.
  var canOpenLog: Bool { FileManager.default.fileExists(atPath: logFilePath) }

  /// Whether the primer agent is currently switched on per launchd overrides.
  var primerOn: Bool { LaunchdOverrides.isOn(primerLabel, in: disabled) }

  /// Whether Start at login is currently switched on per launchd overrides.
  var loginOn: Bool { LaunchdOverrides.isOn(Self.loginID, in: disabled) }

  var loaded: Settings? { try? settings.get() }

  /// Apply newly loaded or repaired tray `settings` without restarting the app.
  func replaceSettings(_ updated: Settings) {
    let dirChanged = stateDir != updated.stateDir
    settings = .success(updated)
    stateDir = updated.stateDir
    statusHTMLPath = updated.statusHTML
    logFilePath = updated.logFile
    primerLabel = updated.primerLabel
    settingsBannerDismissed = false
    if dirChanged, watch != nil {
      watch?.stop()
      let watchedFile = (stateDir as NSString).appendingPathComponent("state.json")
      let nextWatch = FileWatch(file: watchedFile) { [weak self] in self?.reload() }
      nextWatch.start()
      watch = nextWatch
    }
    redraw()
  }

  /// Open `status.html` in the in-app window after refreshing it with the live agent state.
  func openStatusWindow() {
    guard !openStatusInFlight else { return }
    openStatusFailure = nil
    guard let loaded else {
      if FileManager.default.fileExists(atPath: statusHTMLPath) {
        openStatusFailure =
          "Showing saved status page (tray settings unavailable; repair settings to refresh)."
        seams.openPath(statusHTMLPath)
      } else {
        openStatusFailure = "Tray settings are unavailable; repair settings to render status."
      }
      return
    }
    openStatusInFlight = true
    seams.runner.run(Commands.renderStatus(loaded, agentEnabled: primerOn)) { [weak self] outcome in
      guard let self else { return }
      openStatusInFlight = false
      if let failure = Commands.commandFailure(for: outcome) {
        openStatusFailure = failure
      } else {
        seams.openPath(statusHTMLPath)
      }
    }
  }

  /// Reveal the state directory in Finder.
  func openStateFolder() {
    seams.revealPath(stateDir)
  }

  /// Clear sticky status-window failure banner.
  func dismissOpenStatusFailure() { openStatusFailure = nil }

  /// Clear sticky `Ping Now` failure banner.
  func dismissPingFailure() { pingFailure = nil }

  /// Clear sticky `Move Aside` error note.
  func dismissSetAsideNote() { setAsideNote = nil }

  /// Clear sticky `Reset Settings` error note.
  func dismissResetNote() { resetNote = nil }

  /// Clear a switch row's sticky error line.
  func dismissSwitchFailure(_ id: String) { failures[id] = nil }

  /// Clear `DoctorWindowView`'s error banner.
  func dismissDoctorError() { doctorError = nil }

  /// Clear `DoctorWindowView`'s remediation error banner.
  func dismissDoctorActionError() { doctorActionError = nil }

  /// Dismiss the top tray-settings recovery banner in `MenuView`.
  func dismissSettingsBanner() { settingsBannerDismissed = true }

  /// Clear `SettingsEditorView`'s save error banner.
  func dismissConfigSaveError() { configSaveError = nil }

  /// Clear `SettingsEditorView`'s save confirmation banner.
  func dismissConfigSaveMessage() { configSaveMessage = nil }

  /// Open the primer log file via `MenuActions.open` (`PageOpenRoute.external`).
  func openLog() {
    seams.openPath(logFilePath)
  }

  /// Trigger an immediate primer tick via `Commands.pingNow`.
  func pingNow(then finished: (@MainActor () -> Void)? = nil) {
    guard let loaded, !pingInFlight else { return }
    pingInFlight = true
    pingFailure = nil
    redraw()
    seams.runner.run(Commands.pingNow(loaded)) { [weak self] outcome in
      guard let self else { return }
      pingInFlight = false
      pingFailure = Commands.pingNote(for: outcome)
      // Not `reload`: a check that has just ended must not take the answer to this press away.
      redraw()
      finished?()
    }
  }

  /// Refresh launchd override state via `launchctl print-disabled`.
  func refreshSwitches(then finished: (@MainActor () -> Void)? = nil) {
    seams.runner.run(LaunchdOverrides.command(uid: seams.uid)) { [weak self] outcome in
      if case .exited(code: 0, output: let output, errorTail: _) = outcome {
        self?.disabled = LaunchdOverrides.parse(output)
        self?.reload()
      }
      finished?()
    }
  }

  /// The menu for `read`, dropping from `acknowledgments` whatever it shows to be over.
  private static func menu(
    for read: MenuInput, store: any AcknowledgmentStore,
    acknowledgments: inout Acknowledgments
  ) -> PrimerCore.Menu {
    store.update(&acknowledgments) { $0.reconcile(with: read) }
    var read = read
    read.acknowledgments = acknowledgments
    return MenuModel.build(read)
  }

  /// The files as they are now.
  private static func readFiles(
    stateDir: String, primerOn: Bool, pingInFlight: Bool, canRunCommands: Bool, seams: AppSeams
  ) -> MenuInput {
    let statePath = (stateDir as NSString).appendingPathComponent("state.json")
    let configPath = (stateDir as NSString).appendingPathComponent("config.json")
    return MenuInput(
      primerOn: primerOn,
      state: PrimerStateSnapshot.read(
        LocalFileReader.read(statePath, limit: PrimerStateSnapshot.sizeLimit)),
      config: PrimerConfigSnapshot.read(
        LocalFileReader.read(configPath, limit: PrimerConfigSnapshot.sizeLimit)),
      now: seams.today(),
      calendar: .autoupdatingCurrent,
      version: seams.version,
      pingInFlight: pingInFlight,
      canRunCommands: canRunCommands,
      awakeSince: seams.awakeSince())
  }
}
