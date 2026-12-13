import Foundation
import MenubarKitCore
import PrimerCore
import Testing

@testable import PrimerLive

@MainActor
@Test func fileWatchReloadsStateAndClockTickRefreshesMenu() async throws {
  let scratch = try Scratch()
  let harness = makeState(scratch, settings: .success(scratch.settings()))
  let state = harness.state
  let runner = harness.runner
  let clock = harness.clock
  state.start()
  defer { state.stop() }
  #expect(runner.commands == [LaunchdOverrides.command(uid: testUID)])
  runner.answer(ScriptedRunner.success())
  #expect(state.menu.badge == "No state yet")

  try scratch.write(
    """
    {
      "window_ends_at": "2026-06-15T14:00:00+00:00",
      "window_end_source": "server",
      "last_ping_at": "2026-06-15T11:55:00+00:00",
      "last_outcome": "ok",
      "consecutive_failures": 0
    }
    """,
    to: scratch.statePath)
  let updated = await eventually { state.menu.badge == "Open · 2h" }
  #expect(updated)
  #expect(state.bar == BarState(count: nil, dot: nil))

  clock.fireRepeating()
  #expect(state.menu.badge == "Open · 2h")
}

@MainActor
@Test func openStatusWindowRendersWhenMissingAndOpensDirectlyWhenPresent() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  let runner = harness.runner
  let recorder = harness.recorder

  // Missing status.html triggers render-status first.
  state.openStatusWindow()
  #expect(runner.commands == [Commands.renderStatus(settings)])
  #expect(recorder.openedPaths.isEmpty)
  runner.answer(ScriptedRunner.success())
  #expect(recorder.openedPaths == [scratch.statusHTMLPath])

  // Render failure records openStatusFailure and does not open.
  state.openStatusWindow()
  runner.answer(.exited(code: 1, output: Data(), errorTail: "render failed"))
  #expect(state.openStatusFailure == "render failed")
  #expect(recorder.openedPaths.count == 1)

  // Present status.html opens directly without spawning render-status.
  try scratch.write("<html></html>", to: scratch.statusHTMLPath)
  state.openStatusWindow()
  #expect(runner.commands.count == 2)
  #expect(recorder.openedPaths == [scratch.statusHTMLPath, scratch.statusHTMLPath])
}

@MainActor
@Test func openLogRoutesLogFileThroughOpenPath() throws {
  let scratch = try Scratch()
  let harness = makeState(scratch, settings: .success(scratch.settings()))
  let state = harness.state
  let recorder = harness.recorder
  #expect(!state.canOpenLog)
  try scratch.write("2026-06-15 ok\n", to: scratch.logFilePath)
  #expect(state.canOpenLog)
  state.openLog()
  #expect(recorder.openedPaths == [scratch.logFilePath])
}

@MainActor
@Test func pingNowTracksInFlightStateAndFailure() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  let runner = harness.runner

  state.pingNow()
  #expect(state.pingInFlight)
  #expect(state.menu.badge == "Pinging…")
  #expect(!state.menu.pingNowEnabled)
  #expect(runner.commands == [Commands.pingNow(settings)])

  // Second click while in flight is ignored.
  state.pingNow()
  #expect(runner.commands.count == 1)

  runner.answer(.exited(code: 1, output: Data(), errorTail: "network down"))
  #expect(!state.pingInFlight)
  #expect(state.pingFailure == "network down")
  #expect(state.menu.pingNowEnabled)
}

@MainActor
@Test func switchesTogglePrimerAndLoginWithLaunchdReadBack() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  let runner = harness.runner
  let recorder = harness.recorder

  state.togglePrimer()
  #expect(state.pending.contains(settings.primerLabel))
  #expect(runner.commands == [Commands.switchPrimer(settings, on: false)])
  runner.answer(ScriptedRunner.success())
  #expect(runner.commands.last == LaunchdOverrides.command(uid: testUID))
  runner.answer(ScriptedRunner.success("\"\(settings.primerLabel)\" => disabled\n"))
  #expect(!state.pending.contains(settings.primerLabel))
  #expect(!state.primerOn)
  #expect(state.menu.badge == "Off")

  // Switching Start at login off quits after success.
  state.toggleLogin()
  #expect(runner.commands.last == Commands.switchLogin(settings, on: false))
  runner.answer(ScriptedRunner.success())
  #expect(recorder.quitCount == 1)
  runner.answer(ScriptedRunner.success("\"\(AppState.loginID)\" => disabled\n"))
  #expect(!state.loginOn)
}

@MainActor
@Test func toggleTargetRunsSetTargetReloadsAndSurfacesFailure() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  try scratch.write(
    """
    {
      "format": 2,
      "poll_minutes": 5,
      "start": null,
      "targets": {
        "claude": {
          "enabled": true, "binary_path": "/usr/local/bin/claude",
          "model": "haiku", "prompt": "ok", "weekly_floor": 0.0
        },
        "agy_gemini": {
          "enabled": false, "binary_path": null,
          "model": "gemini-4-hydrogen-low", "prompt": "ok", "weekly_floor": 0.0
        },
        "agy_3p": {
          "enabled": false, "binary_path": null,
          "model": "claude-sonnet-5-5-low", "prompt": "ok", "weekly_floor": 0.0
        }
      }
    }
    """,
    to: scratch.configPath)
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  let runner = harness.runner
  let key = AppState.targetSwitchID(PrimerTargets.agyGemini)

  state.toggleTarget(PrimerTargets.agyGemini)
  #expect(state.pending.contains(key))
  #expect(
    runner.commands
      == [Commands.setTarget(settings: settings, targetID: PrimerTargets.agyGemini, enabled: true)])
  runner.answer(.exited(code: 2, output: Data(), errorTail: "ERROR: agy not found"))
  #expect(!state.pending.contains(key))
  #expect(state.failures[key] == "ERROR: agy not found")

  state.toggleTarget(PrimerTargets.agyGemini)
  #expect(state.failures[key] == nil)
  runner.answer(ScriptedRunner.success())
  #expect(!state.pending.contains(key))
  #expect(state.failures[key] == nil)
}

@Test func localFileReaderEnforcesSizeCapAndRegularFileCheck() throws {
  let scratch = try Scratch()
  #expect(LocalFileReader.read(scratch.statePath, limit: 64) == .missing)
  #expect(
    LocalFileReader.read(scratch.folder.path, limit: 64) == .failed(LocalFileReader.notRegularFile))
  try scratch.write(String(repeating: "a", count: 128), to: scratch.statePath)
  #expect(LocalFileReader.read(scratch.statePath, limit: 64) == .tooLarge)
  #expect(
    LocalFileReader.read(scratch.statePath, limit: 128) == .data(Data(repeating: 97, count: 128)))
}
