import Foundation
import MenubarKitCore
import PrimerCore
import Testing

@testable import PrimerLive

/// Claude pinged with its usage hidden, and Gemini shown but not pinged.
private let mixedConfig = """
  {
    "format": 2, "poll_minutes": 5, "start": null,
    "targets": {
      "claude": {"enabled": true, "show_usage": false, "model": "haiku", "prompt": "Reply ok"},
      "agy_gemini": {"enabled": false, "show_usage": true, "model": "model", "prompt": "Reply ok"}
    }
  }
  """

/// `mixedConfig` once Gemini's Send pings switch has been written.
private let mixedConfigGeminiPinged = mixedConfig.replacingOccurrences(
  of: "\"enabled\": false", with: "\"enabled\": true")

private let gemini = PrimerTargets.agyGemini

/// The Edit Settings save that changes the poll interval and nothing else.
private func saveOfPollMinutes(_ minutes: Int, _ settings: Settings) -> Command {
  Commands.setConfig(settings, jsonPayload: "{\"poll_minutes\":\(minutes)}")
}

@MainActor
@Test func pingAndUsageSwitchesRunApartAndSurfaceTheirOwnFailures() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  try scratch.write(mixedConfig, to: scratch.configPath)
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  let runner = harness.runner
  let pingKey = AppState.pingSwitchID(gemini)
  let usageKey = AppState.usageSwitchID(gemini)
  #expect(pingKey != usageKey)

  state.togglePings(gemini)
  #expect(state.pending == [pingKey])
  #expect(
    runner.commands == [Commands.setTarget(settings: settings, targetID: gemini, enabled: true)])
  // A second click on a switch still running is ignored.
  state.togglePings(gemini)
  #expect(runner.commands.count == 1)
  runner.answer(.exited(code: 2, output: Data(), errorTail: "ERROR: agy not found"))
  #expect(state.pending.isEmpty)
  #expect(state.failures == [pingKey: "ERROR: agy not found"])

  state.toggleUsage(gemini)
  #expect(state.pending == [usageKey])
  #expect(
    runner.commands.last
      == Commands.setShowUsage(settings: settings, targetID: gemini, shown: false))
  runner.answer(ScriptedRunner.success())
  #expect(state.pending.isEmpty)
  #expect(state.failures == [pingKey: "ERROR: agy not found"])

  state.togglePings(gemini)
  #expect(state.failures.isEmpty)
  runner.answer(ScriptedRunner.success())
}

@MainActor
@Test func configWritesRunOneAtATimeSoNoSwitchIsLost() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  try scratch.write(mixedConfig, to: scratch.configPath)
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  let runner = harness.runner
  let pings = Commands.setTarget(settings: settings, targetID: gemini, enabled: true)
  let usage = Commands.setShowUsage(settings: settings, targetID: gemini, shown: false)

  state.togglePings(gemini)
  state.toggleUsage(gemini)
  state.prepareSettingsEditor()
  #expect(state.configDraft.targets.map(\.label) == state.menu.pingToggles.map(\.label))
  state.configDraft.pollMinutes = 10
  state.saveConfigDraft()
  #expect(state.pending == [AppState.pingSwitchID(gemini), AppState.usageSwitchID(gemini)])
  #expect(runner.commands == [pings])

  // A failure does not hold up the writes behind it.
  runner.answer(.timedOut)
  #expect(runner.commands == [pings, usage])
  runner.answer(ScriptedRunner.success())
  // The window loaded before either switch was written, so its save must carry neither.
  #expect(runner.commands == [pings, usage, saveOfPollMinutes(10, settings)])
  runner.answer(ScriptedRunner.success())
  #expect(runner.commands.last == Commands.applySchedule(settings))
  runner.answer(ScriptedRunner.success())
  #expect(runner.commands.last == LaunchdOverrides.command(uid: testUID))
  runner.answer(ScriptedRunner.success())
  #expect(state.pending.isEmpty)
  #expect(!state.configSaveInFlight)
}

@MainActor
@Test func aSwitchFlippedWhileTheEditorIsOpenSurvivesItsSave() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  try scratch.write(mixedConfig, to: scratch.configPath)
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  let runner = harness.runner

  state.prepareSettingsEditor()
  state.togglePings(gemini)
  try scratch.write(mixedConfigGeminiPinged, to: scratch.configPath)
  runner.answer(ScriptedRunner.success())
  state.configDraft.pollMinutes = 10
  state.saveConfigDraft()
  #expect(runner.commands.last == saveOfPollMinutes(10, settings))
}

@MainActor
@Test func anEditorOpenedBeforeASwitchIsWrittenDoesNotRevertIt() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  try scratch.write(mixedConfig, to: scratch.configPath)
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  let runner = harness.runner

  state.togglePings(gemini)
  state.prepareSettingsEditor()
  state.configDraft.pollMinutes = 10
  state.saveConfigDraft()
  try scratch.write(mixedConfigGeminiPinged, to: scratch.configPath)
  runner.answer(ScriptedRunner.success())
  #expect(runner.commands.last == saveOfPollMinutes(10, settings))
  runner.answer(ScriptedRunner.success())
  #expect(runner.commands.last == Commands.applySchedule(settings))
  runner.answer(ScriptedRunner.success())
  #expect(runner.commands.last == LaunchdOverrides.command(uid: testUID))
  runner.answer(ScriptedRunner.success())

  // The next save starts from the saved values, and still leaves the switch alone.
  state.configDraft.pollMinutes = 15
  state.saveConfigDraft()
  #expect(runner.commands.last == saveOfPollMinutes(15, settings))
}

@MainActor
@Test func aSaveWithNoChangesRunsNothingAndSaysSo() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  try scratch.write(mixedConfig, to: scratch.configPath)
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  let runner = harness.runner

  state.prepareSettingsEditor()
  state.saveConfigDraft()
  #expect(runner.commands.isEmpty)
  #expect(!state.configSaveInFlight)
  #expect(state.configSaveMessage == "Nothing changed, so nothing was saved.")

  // A failed save says why and keeps its changes unsaved, so trying again sends them again.
  state.configDraft.pollMinutes = 10
  state.saveConfigDraft()
  runner.answer(.exited(code: 2, output: Data(), errorTail: "ERROR: invalid config"))
  #expect(state.configSaveError == "ERROR: invalid config")
  #expect(state.configSaveMessage == nil)
  state.saveConfigDraft()
  let save = saveOfPollMinutes(10, settings)
  #expect(runner.commands == [save, save])
  runner.answer(ScriptedRunner.success())
  #expect(runner.commands.last == Commands.applySchedule(settings))
  runner.answer(ScriptedRunner.success())
  #expect(runner.commands.last == LaunchdOverrides.command(uid: testUID))
  runner.answer(ScriptedRunner.success())

  // A successful one leaves nothing to save.
  state.saveConfigDraft()
  #expect(runner.commands.count == 4)
  #expect(state.configSaveMessage == "Nothing changed, so nothing was saved.")
}

@MainActor
@Test func editsAndReopeningDuringASaveNeverUndoIt() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  try scratch.write(mixedConfig, to: scratch.configPath)
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  let runner = harness.runner

  state.prepareSettingsEditor()
  state.configDraft.pollMinutes = 10
  state.saveConfigDraft()
  // Reopening the window now would load the values this save is about to replace.
  state.prepareSettingsEditor()
  #expect(state.configDraft.pollMinutes == 10)
  state.configDraft.targets[0].model = "sonnet"
  runner.answer(ScriptedRunner.success())
  #expect(runner.commands.last == Commands.applySchedule(settings))
  runner.answer(ScriptedRunner.success())
  #expect(runner.commands.last == LaunchdOverrides.command(uid: testUID))
  runner.answer(ScriptedRunner.success())

  state.saveConfigDraft()
  #expect(
    runner.commands.last
      == Commands.setConfig(
        settings, jsonPayload: "{\"targets\":{\"claude\":{\"model\":\"sonnet\"}}}"))
}
