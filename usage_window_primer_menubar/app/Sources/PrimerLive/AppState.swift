// The SwiftUI side's state: state.json and config.json read and drawn, FileWatch on state_dir,
// 60-second MenubarClock tick, LaunchdOverrides refresh, Ping Now, Open Status Window, Open Log,
// and the Primer agent / Start at login switches.
//
// Excluded from coverage as a real-host seam: it wires files, processes, run-loop timers, and
// launchd overrides together. Pure logic lives in PrimerCore; wiring is driven by
// PrimerLiveSmokeTests over a scripted runner and temporary directory.
import Foundation
import MenubarKitCore
import MenubarKitViews
import PrimerCore

/// Reads one small regular file without following symlinks and under an explicit byte cap.
enum LocalFileReader {
  static let notRegularFile = "not a regular file"
  private static let chunkSize = 64 * 1024

  static func read(_ path: String, limit: Int) -> FileRead {
    let descriptor = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW)
    guard descriptor >= 0 else {
      return errno == ENOENT ? .missing : .failed(reason(errno))
    }
    defer { close(descriptor) }
    var info = stat()
    guard fstat(descriptor, &info) == 0 else { return .failed(reason(errno)) }
    guard info.st_mode & S_IFMT == S_IFREG else { return .failed(notRegularFile) }
    guard info.st_size <= limit else { return .tooLarge }
    return readAll(descriptor, limit: limit)
  }

  private static func readAll(_ descriptor: Int32, limit: Int) -> FileRead {
    var kept = Data()
    var buffer = [UInt8](repeating: 0, count: chunkSize)
    while true {
      let count = Darwin.read(descriptor, &buffer, buffer.count)
      if count < 0, errno == EINTR { continue }
      guard count >= 0 else { return .failed(reason(errno)) }
      guard count > 0 else { return .data(kept) }
      kept.append(contentsOf: buffer[0..<count])
      if kept.count > limit { return .tooLarge }
    }
  }

  private static func reason(_ code: Int32) -> String {
    String(cString: strerror(code))
  }
}

/// Host seams injected into `AppState` so tests never spawn real processes or quit the test host.
struct AppSeams {
  let runner: any CommandRunner
  let clock: any MenubarClock
  let uid: UInt32
  let today: @MainActor () -> Date
  let version: String
  let openPath: @MainActor (String) -> Void
  let quit: @MainActor () -> Void
}

/// Observable menu-bar state driving `MenuView` and `BarLabelImage`.
@MainActor
public final class AppState: ObservableObject {
  /// Minute tick interval for refreshing countdowns and window boundaries.
  static let tickSeconds: Double = 60
  /// Launchd label for the menu-bar app's own Start at login switch.
  static let loginID = Settings.loginLabel

  /// Switch identifier for a per-target toggle in `pending` and `failures`.
  static func targetSwitchID(_ targetID: String) -> String {
    "target:\(targetID)"
  }

  /// Derived menu model redrawn on every state, config, switch, or clock change.
  @Published private(set) var menu: PrimerCore.Menu
  /// Whether `Ping Now` is currently running.
  @Published private(set) var pingInFlight = false
  /// Last `Ping Now` failure line, cleared on the next attempt.
  @Published private(set) var pingFailure: String?
  /// Last `Open Status Window` render failure line, cleared on the next attempt.
  @Published private(set) var openStatusFailure: String?
  /// Whether the Settings disclosure is expanded.
  @Published var settingsOpen = false
  /// Switch identifiers whose command or read-back is currently running.
  @Published private(set) var pending: Set<String> = []
  /// Failure lines keyed by switch identifier.
  @Published private(set) var failures: [String: String] = [:]
  /// Last-read launchd disabled override table.
  @Published private(set) var disabled: [String: Bool] = [:]

  /// Parsed `settings.json` or the problem preventing it from loading.
  let settings: Result<Settings, SettingsProblem>
  /// Directory holding `state.json` and `config.json`.
  let stateDir: String
  /// Path to `status.html`.
  let statusHTMLPath: String
  /// Path to `usage_window_primer.log`.
  let logFilePath: String
  /// Launchd label for the primer agent switch.
  let primerLabel: String

  private let seams: AppSeams
  private var watch: FileWatch?
  private var tick: (any Cancellable)?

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
    menu = Self.buildMenu(
      stateDir: resolvedStateDir,
      primerOn: true,
      pingInFlight: false,
      canRunCommands: loadedSettings != nil,
      seams: seams)
  }

  /// Create and start the live application state reading from the user's home directory.
  public static func live() -> AppState {
    let home = FileManager.default.homeDirectoryForCurrentUser
    let settingsPath = home.appendingPathComponent(Settings.settingsRelativePath).path
    let settings = Settings.read(LocalFileReader.read(settingsPath, limit: Settings.sizeLimit))
    let fallbackStateDir = home.appendingPathComponent(Settings.defaultStateDirRelativePath).path
    let seams = AppSeams(
      runner: ProcessCommandRunner(),
      clock: RunLoopClock(),
      uid: getuid(),
      today: { Date() },
      version: bundleVersion(),
      openPath: { MenuActions.open($0) },
      quit: { MenuActions.quit() })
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

  /// Re-read `state.json` and `config.json` and rebuild `menu`.
  func reload() {
    menu = Self.buildMenu(
      stateDir: stateDir,
      primerOn: primerOn,
      pingInFlight: pingInFlight,
      canRunCommands: loaded != nil,
      seams: seams)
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

  private var loaded: Settings? { try? settings.get() }

  /// Open `status.html` in the in-app window, rendering it first if absent.
  func openStatusWindow() {
    openStatusFailure = nil
    if FileManager.default.fileExists(atPath: statusHTMLPath) {
      seams.openPath(statusHTMLPath)
      return
    }
    guard let loaded else {
      seams.openPath(statusHTMLPath)
      return
    }
    seams.runner.run(Commands.renderStatus(loaded)) { [weak self] outcome in
      guard let self else { return }
      if let failure = Commands.commandFailure(for: outcome) {
        openStatusFailure = failure
      } else {
        seams.openPath(statusHTMLPath)
      }
    }
  }

  /// Open the primer log file via `MenuActions.open` (`PageOpenRoute.external`).
  func openLog() {
    seams.openPath(logFilePath)
  }

  /// Trigger an immediate primer tick via `Commands.pingNow`.
  func pingNow() {
    guard let loaded, !pingInFlight else { return }
    pingInFlight = true
    pingFailure = nil
    reload()
    seams.runner.run(Commands.pingNow(loaded)) { [weak self] outcome in
      guard let self else { return }
      pingInFlight = false
      pingFailure = Commands.commandFailure(for: outcome)
      reload()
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

  /// Toggle the primer launchd agent on or off.
  func togglePrimer() {
    guard let loaded, !pending.contains(primerLabel) else { return }
    let target = !primerOn
    perform(primerLabel, Commands.switchPrimer(loaded, on: target)) {}
  }

  /// Enable or disable one priming target via `Commands.setTarget`.
  func toggleTarget(_ targetID: String) {
    let key = Self.targetSwitchID(targetID)
    guard let loaded, !pending.contains(key) else { return }
    let current = menu.targetToggles.first(where: { $0.id == targetID })?.enabled ?? false
    let nextEnabled = !current
    pending.insert(key)
    failures[key] = nil
    seams.runner.run(
      Commands.setTarget(settings: loaded, targetID: targetID, enabled: nextEnabled)
    ) { [weak self] outcome in
      guard let self else { return }
      if let failure = Commands.commandFailure(for: outcome) {
        failures[key] = failure
      }
      pending.remove(key)
      reload()
    }
  }

  /// Toggle Start at login on or off, quitting after a successful disable.
  func toggleLogin() {
    guard let loaded, !pending.contains(Self.loginID) else { return }
    let target = !loginOn
    perform(Self.loginID, Commands.switchLogin(loaded, on: target)) { [weak self] in
      if LoginToggle.quitsAfter(turningOn: target) { self?.seams.quit() }
    }
  }

  private func perform(
    _ id: String, _ command: Command, succeeded: @escaping @MainActor () -> Void
  ) {
    pending.insert(id)
    failures[id] = nil
    seams.runner.run(command) { [weak self] outcome in
      guard let self else { return }
      if let failure = Commands.switchFailure(for: outcome) {
        failures[id] = failure
      } else {
        succeeded()
      }
      refreshSwitches { [weak self] in self?.pending.remove(id) }
    }
  }

  private static func buildMenu(
    stateDir: String,
    primerOn: Bool,
    pingInFlight: Bool,
    canRunCommands: Bool,
    seams: AppSeams
  ) -> PrimerCore.Menu {
    let statePath = (stateDir as NSString).appendingPathComponent("state.json")
    let configPath = (stateDir as NSString).appendingPathComponent("config.json")
    let state = PrimerStateSnapshot.read(
      LocalFileReader.read(statePath, limit: PrimerStateSnapshot.sizeLimit))
    let config = PrimerConfigSnapshot.read(
      LocalFileReader.read(configPath, limit: PrimerConfigSnapshot.sizeLimit))
    return MenuModel.build(
      MenuInput(
        primerOn: primerOn,
        state: state,
        config: config,
        now: seams.today(),
        calendar: .autoupdatingCurrent,
        version: seams.version,
        pingInFlight: pingInFlight,
        canRunCommands: canRunCommands))
  }
}
