import Foundation
import MenubarKitCore
import PrimerCore
import Testing

@testable import PrimerLive

@MainActor
@Test func fileWatchReloadsStateAndClockTickRefreshesMenu() async throws {
  let scratch = try Scratch()
  try scratch.write(claudeConfig, to: scratch.configPath)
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
@Test func openStatusWindowAlwaysRefreshesWithLiveAgentState() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  let runner = harness.runner
  let recorder = harness.recorder

  // Missing status.html triggers render-status with live agent state (on).
  state.openStatusWindow()
  // Second rapid call while rendering is ignored.
  state.openStatusWindow()
  #expect(state.openStatusInFlight)
  #expect(runner.commands == [Commands.renderStatus(settings, agentEnabled: true)])
  #expect(recorder.openedPaths.isEmpty)
  runner.answer(ScriptedRunner.success())
  #expect(!state.openStatusInFlight)
  #expect(recorder.openedPaths == [scratch.statusHTMLPath])

  // Render failure records openStatusFailure, dismiss clears it, and does not open.
  state.openStatusWindow()
  runner.answer(.exited(code: 1, output: Data(), errorTail: "render failed"))
  #expect(state.openStatusFailure == "render failed")
  #expect(recorder.openedPaths.count == 1)
  state.dismissOpenStatusFailure()
  #expect(state.openStatusFailure == nil)

  // Present status.html still refreshes with live agentEnabled state.
  try scratch.write("<html></html>", to: scratch.statusHTMLPath)
  state.openStatusWindow()
  #expect(runner.commands.count == 3)
  #expect(runner.commands.last == Commands.renderStatus(settings, agentEnabled: true))
  runner.answer(ScriptedRunner.success())
  #expect(recorder.openedPaths == [scratch.statusHTMLPath, scratch.statusHTMLPath])

  // Missing tray settings with an existing status.html warns that it is stale.
  let brokenHarness = makeState(
    scratch, settings: .failure(SettingsProblem(text: "settings file missing")))
  brokenHarness.state.openStatusWindow()
  #expect(brokenHarness.recorder.openedPaths == [scratch.statusHTMLPath])
  #expect((brokenHarness.state.openStatusFailure ?? "").contains("saved status page"))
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

  // A failure stays until the next attempt, whatever is redrawn.
  state.menuOpened()
  #expect(state.pingFailure == "network down")
  runner.answer(ScriptedRunner.success())

  // A skipped one says so, and the next one that runs clears the line.
  state.pingNow()
  runner.answer(.exited(code: Commands.skippedExitCode, output: Data(), errorTail: ""))
  #expect(state.pingFailure == Commands.skippedNote)
  state.pingNow()
  runner.answer(ScriptedRunner.success())
  #expect(state.pingFailure == nil)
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
  // A second click while the first runs does nothing.
  state.togglePrimer()
  #expect(runner.commands == [Commands.switchPrimer(settings, on: false)])
  runner.answer(ScriptedRunner.success())
  #expect(runner.commands.last == LaunchdOverrides.command(uid: testUID))
  runner.answer(ScriptedRunner.success("\"\(settings.primerLabel)\" => disabled\n"))
  #expect(!state.pending.contains(settings.primerLabel))
  #expect(!state.primerOn)
  #expect(state.menu.badge == "Off")

  // Switching Start at login off quits after success.
  state.toggleLogin()
  let started = runner.commands.count
  state.toggleLogin()
  #expect(runner.commands.count == started)
  #expect(runner.commands.last == Commands.switchLogin(settings, on: false))
  runner.answer(ScriptedRunner.success())
  #expect(recorder.quitCount == 1)
  runner.answer(ScriptedRunner.success("\"\(AppState.loginID)\" => disabled\n"))
  #expect(!state.loginOn)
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

@MainActor
@Test func doctorRunsCommandParsesReportAndHandlesSettingsFailure() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  let runner = harness.runner

  state.runDoctor()
  #expect(state.doctorInFlight)
  #expect(runner.commands == [Commands.doctor(settings)])
  let reportJSON = """
    {
      "overall": "ok",
      "healthy": true,
      "checks": [
        {"id": "python", "label": "Python runtime", "status": "ok", "detail": "Python 3.12", "fix": null}
      ]
    }
    """
  runner.answer(ScriptedRunner.success(reportJSON))
  #expect(!state.doctorInFlight)
  #expect(state.doctorReport?.healthy == true)
  #expect(state.doctorError == nil)

  // Re-running doctor clears any stale report while the new check is in flight
  state.runDoctor()
  #expect(state.doctorInFlight)
  #expect(state.doctorReport == nil)
  runner.answer(.exited(code: 2, output: Data(), errorTail: "bad state dir"))
  #expect(state.doctorReport == nil)
  #expect(state.doctorError == "bad state dir")

  // Missing tray settings synthesizes a failure report without spawning a process
  let missingHarness = makeState(
    scratch, settings: .failure(SettingsProblem(text: "settings file missing")))
  missingHarness.state.runDoctor()
  #expect(missingHarness.runner.commands.isEmpty)
  #expect(missingHarness.state.doctorReport?.overall == .fail)
}

private let sampleEditorConfigJSON = """
  {
    "format": 2,
    "poll_minutes": 5,
    "start": null,
    "targets": {
      "claude": {
        "enabled": true, "binary_path": "/usr/local/bin/claude",
        "model": "haiku", "prompt": "Reply with ok", "weekly_floor": 0.0
      },
      "agy_gemini": {
        "enabled": false, "binary_path": null,
        "model": "gemini-4-hydrogen-low", "prompt": "Reply with ok", "weekly_floor": 0.0
      },
      "agy_3p": {
        "enabled": false, "binary_path": null,
        "model": "claude-sonnet-5-5-low", "prompt": "Reply with ok", "weekly_floor": 0.0
      }
    }
  }
  """

@MainActor
@Test func settingsEditorLoadsValidatesAndSavesConfigAtomically() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  let runner = harness.runner

  // Missing config.json sets configLoadError without CLI-only "Run install first" copy.
  state.prepareSettingsEditor()
  #expect(state.configLoadError != nil)
  #expect(state.configLoadMissing)
  #expect(!(state.configLoadError ?? "").contains("Run install first"))

  try scratch.write(sampleEditorConfigJSON, to: scratch.configPath)

  state.prepareSettingsEditor()
  #expect(state.configLoadError == nil)
  #expect(state.configDraft.pollMinutes == 5)

  // Validation error blocks command dispatch
  state.configDraft.targets[0].prompt = "oneword"
  state.saveConfigDraft()
  #expect(!state.configValidationErrors.isEmpty)
  #expect(runner.commands.isEmpty)

  // Valid draft changing poll_minutes dispatches set-config then apply-schedule.
  state.configDraft.targets[0].prompt = "Reply with ok"
  state.configDraft.pollMinutes = 10
  state.saveConfigDraft()
  #expect(state.configSaveInFlight)
  #expect(runner.commands.count == 1)
  #expect(runner.commands[0].arguments.contains("set-config"))
  runner.answer(ScriptedRunner.success())
  #expect(state.configSaveInFlight)
  #expect(runner.commands.last == Commands.applySchedule(settings))
  runner.answer(ScriptedRunner.success())
  #expect(!state.configSaveInFlight)
  #expect(state.configSaveMessage == "Saved settings and updated scheduler.")
  #expect(state.configSaveError == nil)
  #expect(runner.commands.last == LaunchdOverrides.command(uid: testUID))
  runner.answer(ScriptedRunner.success())
}

@MainActor
@Test func enablePrimerAgentSurfacesFailureAndRefreshesStaleState() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  let runner = harness.runner
  var finishedCount = 0

  // Runs even when cached primerOn is still true, and propagates switch failures.
  #expect(state.primerOn)
  state.enablePrimerAgent { finishedCount += 1 }
  #expect(runner.commands == [Commands.switchPrimer(settings, on: true)])
  runner.answer(.exited(code: 1, output: Data("launchd refused\n".utf8), errorTail: ""))
  #expect(state.doctorActionError == "launchd refused")
  #expect(finishedCount == 1)
  runner.answer(ScriptedRunner.success())

  let brokenHarness = makeState(
    scratch, settings: .failure(SettingsProblem(text: "settings file missing")))
  brokenHarness.state.enablePrimerAgent()
  #expect((brokenHarness.state.doctorActionError ?? "").contains("unavailable"))
}

@MainActor
@Test func prepareSettingsEditorResetsStaleDraftOnLoadError() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  try scratch.write(
    """
    {
      "format": 2, "poll_minutes": 30, "start": "2026-09-14T06:00:00+00:00",
      "targets": {"claude": {"enabled": true, "model": "haiku", "prompt": "Reply ok"}}
    }
    """,
    to: scratch.configPath)
  state.prepareSettingsEditor()
  #expect(!state.configDraft.startText.isEmpty)
  #expect(state.configDraft.pollMinutes == 30)

  try scratch.write("{corrupt", to: scratch.configPath)
  state.prepareSettingsEditor()
  #expect(state.configLoadError != nil)
  #expect(state.configDraft.startText.isEmpty)
  #expect(state.configDraft.pollMinutes == 5)
  #expect(state.configDraft.targets.filter(\.enabled).map(\.id) == [PrimerTargets.claude])
}

@Test func discoverExecutableRejectsRelativePathAndControlChars() throws {
  let scratch = try Scratch()
  let relDir = scratch.folder.appendingPathComponent("relbin")
  let absDir = scratch.folder.appendingPathComponent("absbin")
  try FileManager.default.createDirectory(at: relDir, withIntermediateDirectories: true)
  try FileManager.default.createDirectory(at: absDir, withIntermediateDirectories: true)
  let relTool = relDir.appendingPathComponent("mytool").path
  let absTool = absDir.appendingPathComponent("mytool").path
  try scratch.write("#!/bin/sh\n", to: relTool)
  try scratch.write("#!/bin/sh\n", to: absTool)
  chmod(relTool, 0o755)
  chmod(absTool, 0o755)

  #expect(
    LocalRecovery.discoverExecutable(
      "mytool",
      inheritedPath: "relbin:\(absDir.path)\n",
      home: scratch.folder.path) == nil)
  let found = LocalRecovery.discoverExecutable(
    "mytool",
    inheritedPath: "relbin:\(absDir.path)",
    home: scratch.folder.path)
  #expect(found == absTool)
}

@MainActor
@Test func startSyncsNotificationPermissionFileInStateDirAndHandlesAlertURL() async throws {
  let scratch = try Scratch()
  let harness = makeState(scratch, settings: .success(scratch.settings()))
  let state = harness.state
  state.start()
  defer { state.stop() }
  harness.runner.answer(ScriptedRunner.success())

  let permissionPath = NotificationsPermissionFile.path(beside: scratch.statePath)
  let written = await eventually {
    FileManager.default.fileExists(atPath: permissionPath)
  }
  #expect(written)
  let data = try Data(contentsOf: URL(fileURLWithPath: permissionPath))
  #expect(data == NotificationsPermissionFile.encode(allowed: false))

  // Calling handleAlertURL and syncNotificationPermission unbundled is a safe no-op.
  state.handleAlertURL()
  state.syncNotificationPermission()
}
