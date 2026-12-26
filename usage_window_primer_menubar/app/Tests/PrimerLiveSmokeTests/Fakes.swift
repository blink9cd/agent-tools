import Foundation
import MenubarKitCore
import PrimerCore

@testable import PrimerLive

/// Scripted command runner that records commands and delivers outcomes on demand.
@MainActor
final class ScriptedRunner: CommandRunner {
  private(set) var commands: [Command] = []
  private var owed: [@MainActor @Sendable (CommandOutcome) -> Void] = []

  func run(_ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void) {
    commands.append(command)
    owed.append(done)
  }

  func answer(_ outcome: CommandOutcome) {
    owed.removeFirst()(outcome)
  }

  static func success(_ text: String = "") -> CommandOutcome {
    .exited(code: 0, output: Data(text.utf8), errorTail: "")
  }
}

/// No-op timer handle for tests.
@MainActor
final class NoTimer: Cancellable {
  private(set) var canceled = false
  func cancel() { canceled = true }
}

/// Clock whose repeating timer can be triggered manually by tests.
@MainActor
final class ManualClock: MenubarClock {
  var now: Double { 0 }
  private var callbacks: [@MainActor () -> Void] = []

  func repeating(every seconds: Double, _ body: @escaping @MainActor () -> Void)
    -> any Cancellable
  {
    callbacks.append(body)
    return NoTimer()
  }

  func once(after seconds: Double, _ body: @escaping @MainActor () -> Void) -> any Cancellable {
    NoTimer()
  }

  func fireRepeating() {
    for callback in callbacks { callback() }
  }
}

/// Acknowledgments kept in memory, so no test reaches the real defaults.
@MainActor
final class MemoryAcknowledgments: AcknowledgmentStore {
  private var kept = Acknowledgments().stored
  func load() -> Acknowledgments { Acknowledgments(stored: kept) }
  func save(_ acknowledgments: Acknowledgments) { kept = acknowledgments.stored }
}

/// Recorder for opened paths and quit calls.
@MainActor
final class HostRecorder {
  var openedPaths: [String] = []
  var quitCount = 0
}

let testUID: UInt32 = 4242
let fixedNow = Date(timeIntervalSince1970: 1_781_524_800)  // 2026-06-15T12:00:00Z
let testVersion = "1.2.3"

/// A `config.json` that sends pings to Claude alone.
let claudeConfig = """
  {"format": 2, "poll_minutes": 5, "start": null, "targets": {
  "claude": {"enabled": true, "binary_path": null, "model": "m", "prompt": "p", "weekly_floor": 0}}}
  """

/// Isolated temporary directory cleaned up when the test ends.
struct Scratch: ~Copyable {
  let folder: URL

  init() throws {
    folder = FileManager.default.temporaryDirectory
      .appendingPathComponent("uwp-tray-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  }

  deinit {
    try? FileManager.default.removeItem(at: folder)
  }

  var statePath: String { folder.appendingPathComponent("state.json").path }
  var configPath: String { folder.appendingPathComponent("config.json").path }
  var statusHTMLPath: String { folder.appendingPathComponent("status.html").path }
  var logFilePath: String { folder.appendingPathComponent("usage_window_primer.log").path }

  func write(_ text: String, to path: String) throws {
    try Data(text.utf8).write(to: URL(fileURLWithPath: path), options: .atomic)
  }

  func settings() -> Settings {
    Settings(
      format: 1,
      python: "/usr/bin/false",
      menubar: folder.appendingPathComponent("menubar.py").path,
      primerScript: folder.appendingPathComponent("usage_window_primer.py").path,
      stateDir: folder.path,
      statusHTML: statusHTMLPath,
      logFile: logFilePath,
      primerLabel: Settings.defaultPrimerLabel)
  }
}

/// Bundled test doubles for an `AppState` smoke test.
@MainActor
struct StateHarness {
  let state: AppState
  let runner: ScriptedRunner
  let clock: ManualClock
  let recorder: HostRecorder
}

@MainActor
func makeState(
  _ scratch: borrowing Scratch,
  settings: Result<Settings, SettingsProblem>,
  acknowledgments: MemoryAcknowledgments = MemoryAcknowledgments()
) -> StateHarness {
  let runner = ScriptedRunner()
  let clock = ManualClock()
  let recorder = HostRecorder()
  let seams = AppSeams(
    runner: runner,
    clock: clock,
    uid: testUID,
    today: { fixedNow },
    awakeSince: { nil },
    version: testVersion,
    acknowledgments: acknowledgments,
    openPath: { recorder.openedPaths.append($0) },
    quit: { recorder.quitCount += 1 })
  let state = AppState(settings: settings, fallbackStateDir: scratch.folder.path, seams: seams)
  return StateHarness(state: state, runner: runner, clock: clock, recorder: recorder)
}

@MainActor
func eventually(within seconds: Double = 5, _ condition: () -> Bool) async -> Bool {
  let polls = Int(seconds / 0.05)
  for _ in 0..<polls {
    if condition() { return true }
    try? await Task.sleep(for: .milliseconds(50))
  }
  return condition()
}
