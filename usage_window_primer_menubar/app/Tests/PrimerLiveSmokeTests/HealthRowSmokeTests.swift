import Foundation
import MenubarKitCore
import PrimerCore
import Testing

@testable import PrimerLive

private let failing = """
  {"format": 2, "targets": {"claude": {"last_outcome": "failed", "consecutive_failures": 2,
  "failing_since": "2026-06-15T09:00:00+00:00"}}}
  """

@MainActor
@Test func anAcknowledgmentOutlivesARestartAndCanBeUndone() throws {
  let scratch = try Scratch()
  let kept = MemoryAcknowledgments()
  try scratch.write(failing, to: scratch.statePath)
  let first = makeState(scratch, settings: .success(scratch.settings()), acknowledgments: kept)
  first.state.acknowledge(try #require(first.state.menu.healthRows.first))
  #expect(first.state.menu.healthRows.isEmpty)
  #expect(first.state.bar == BarState(count: nil, dot: nil))

  let next = makeState(scratch, settings: .success(scratch.settings()), acknowledgments: kept)
  next.state.undoAcknowledge(try #require(next.state.menu.acknowledgedRows.first))
  #expect(next.state.menu.healthRows.count == 1)
  #expect(kept.load().isEmpty)
  next.state.acknowledgeAll()
  #expect(next.state.menu.acknowledgedRows.count == 1)
}

@MainActor
@Test func anUnreadableStateIsMovedAsideAndAFailureSaysWhy() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  try scratch.write(claudeConfig, to: scratch.configPath)
  try scratch.write("{", to: scratch.statePath)
  state.reload()

  state.setStateAside()
  state.setStateAside()
  #expect(state.setAsideInFlight)
  #expect(harness.runner.commands == [Commands.setStateAside(settings)])
  harness.runner.answer(.exited(code: 1, output: Data(), errorTail: "ERROR: denied"))
  #expect(!state.setAsideInFlight)
  #expect(state.setAsideNote?.text == "ERROR: denied")

  state.setStateAside()
  #expect(state.setAsideNote == nil)
  harness.runner.answer(
    .exited(code: Commands.skippedExitCode, output: Data(), errorTail: ""))
  #expect(state.setAsideNote?.text == Commands.skippedNote)

  state.setStateAside()
  try FileManager.default.removeItem(atPath: scratch.statePath)
  harness.runner.answer(ScriptedRunner.success())
  #expect(state.setAsideNote == nil)
  #expect(state.menu.badge == "No state yet")
}

/// A state whose `state.json` could not be read and could not be moved, so a note says why.
@MainActor
private func noted(_ scratch: borrowing Scratch) throws -> StateHarness {
  let harness = makeState(scratch, settings: .success(scratch.settings()))
  try scratch.write(claudeConfig, to: scratch.configPath)
  try scratch.write("{", to: scratch.statePath)
  harness.state.reload()
  harness.state.setStateAside()
  harness.runner.answer(.exited(code: 1, output: Data(), errorTail: "ERROR: denied"))
  #expect(harness.state.setAsideNote?.text == "ERROR: denied")
  return harness
}

@MainActor
@Test func theNoteGoesWithTheRowItExplains() throws {
  // The file is good again by other means.
  let healed = try Scratch()
  let harness = try noted(healed)
  harness.state.reload()
  #expect(harness.state.setAsideNote?.text == "ERROR: denied")
  try healed.write(failing, to: healed.statePath)
  harness.state.reload()
  #expect(harness.state.setAsideNote == nil)

  // The file is bad in another way, which the note says nothing about.
  let changed = try Scratch()
  let other = try noted(changed)
  let large = String(repeating: " ", count: PrimerStateSnapshot.sizeLimit + 1)
  try changed.write(large, to: changed.statePath)
  other.state.reload()
  #expect(other.state.menu.healthRows.map(\.offersSetAside) == [true])
  #expect(other.state.setAsideNote == nil)
}

@MainActor
@Test func theNoteGoesWhenAnotherRowIsActedOn() throws {
  let scratch = try Scratch()
  let harness = try noted(scratch)
  try scratch.write("{", to: scratch.configPath)
  harness.state.reload()
  harness.state.resetConfig { _ in true }
  #expect(harness.state.setAsideNote == nil)
}

@MainActor
@Test func aResetAsksFirstAndWaitsItsTurnAmongTheConfigWrites() throws {
  let scratch = try Scratch()
  let settings = scratch.settings()
  let harness = makeState(scratch, settings: .success(settings))
  let state = harness.state
  try scratch.write("{", to: scratch.configPath)
  state.reload()

  var asked: [ConfirmDialog] = []
  state.resetConfig {
    asked.append($0)
    return false
  }
  #expect(asked == [Commands.resetDialog(missing: false)])
  #expect(harness.runner.commands.isEmpty)
  #expect(!state.resetInFlight)

  state.toggleUsage("claude")
  state.resetConfig { _ in true }
  state.resetConfig { _ in true }
  #expect(state.resetInFlight)
  #expect(harness.runner.commands.count == 1)
  harness.runner.answer(.exited(code: 2, output: Data(), errorTail: "ERROR: unreadable"))
  #expect(harness.runner.commands.last == Commands.resetConfig(settings))
  #expect(harness.runner.commands.count == 2)
  harness.runner.answer(.exited(code: 1, output: Data(), errorTail: "ERROR: disk full"))
  #expect(!state.resetInFlight)
  #expect(state.resetNote?.text == "ERROR: disk full")

  state.resetConfig { _ in true }
  #expect(state.resetNote == nil)
  try scratch.write(claudeConfig, to: scratch.configPath)
  harness.runner.answer(ScriptedRunner.success())
  #expect(state.resetNote == nil)
  #expect(state.menu.healthRows.map(\.offersReset).allSatisfy { !$0 })
}

@MainActor
@Test func aMissingConfigIsResetFromItsRow() throws {
  let scratch = try Scratch()
  let harness = makeState(scratch, settings: .success(scratch.settings()))
  try scratch.write(failing, to: scratch.statePath)
  harness.state.reload()
  var asked: [ConfirmDialog] = []
  harness.state.resetConfig {
    asked.append($0)
    return true
  }
  #expect(asked == [Commands.resetDialog(missing: true)])
  try scratch.write(claudeConfig, to: scratch.configPath)
  harness.runner.answer(ScriptedRunner.success())
  #expect(harness.state.menu.healthRows.map(\.offersReset).allSatisfy { !$0 })
}

@MainActor
@Test func brokenTraySettingsStillAllowLocalMoveAsideAndResetAndDismiss() throws {
  let scratch = try Scratch()
  let harness = makeState(
    scratch, settings: .failure(SettingsProblem(text: "settings file malformed")))
  try scratch.write("{", to: scratch.configPath)
  try scratch.write("{", to: scratch.statePath)
  harness.state.reload()
  #expect(!harness.state.canSwitch)
  #expect(harness.state.menu.healthRows.map(\.offersSetAside) == [true, false])
  #expect(harness.state.menu.healthRows.map(\.offersReset) == [false, true])

  harness.state.setStateAside()
  #expect(harness.runner.commands.isEmpty)
  #expect(!FileManager.default.fileExists(atPath: scratch.statePath))

  harness.state.resetConfig { _ in true }
  #expect(harness.runner.commands.isEmpty)
  #expect(harness.state.menu.healthRows.map(\.offersReset).allSatisfy { !$0 })

  harness.state.dismissSettingsBanner()
  #expect(harness.state.settingsBannerDismissed)
  harness.state.doctorError = "boom"
  harness.state.dismissDoctorError()
  #expect(harness.state.doctorError == nil)
  harness.state.doctorActionError = "denied"
  harness.state.dismissDoctorActionError()
  #expect(harness.state.doctorActionError == nil)
}
