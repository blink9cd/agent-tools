import Foundation
import MenubarKitCore
import PrimerCore
import Testing

@testable import PrimerLive

/// Hold the primer's tick lock in `scratch`, as a running tick does; close the result to end it.
private func holdTickLock(_ scratch: borrowing Scratch) throws -> Int32 {
  let path = scratch.folder.appendingPathComponent("tick.lock").path
  let descriptor = open(path, O_RDWR | O_CREAT | O_CLOEXEC, 0o600)
  try #require(descriptor >= 0)
  try #require(flock(descriptor, LOCK_EX | LOCK_NB) == 0)
  return descriptor
}

/// Press Ping Now while another check runs.
@MainActor
private func pressAndSkip(_ harness: StateHarness) {
  harness.state.pingNow()
  harness.runner.answer(
    .exited(code: Commands.skippedExitCode, output: Data(), errorTail: ""))
}

@MainActor
@Test func theSkippedNoteStaysWhileTheOtherCheckRuns() throws {
  let scratch = try Scratch()
  let harness = makeState(scratch, settings: .success(scratch.settings()))
  let tick = try holdTickLock(scratch)
  pressAndSkip(harness)
  harness.state.menuOpened()
  #expect(harness.state.pingFailure == Commands.skippedNote)

  close(tick)
  harness.state.menuOpened()
  #expect(harness.state.pingFailure == nil)
}

@MainActor
@Test func theSkippedNoteClearsWhenTheOtherCheckRecordsItsResultAndEnds() async throws {
  let scratch = try Scratch()
  let harness = makeState(scratch, settings: .success(scratch.settings()))
  harness.state.start()
  defer { harness.state.stop() }
  let tick = try holdTickLock(scratch)
  harness.state.pingNow()
  harness.runner.answer(ScriptedRunner.success())
  harness.runner.answer(
    .exited(code: Commands.skippedExitCode, output: Data(), errorTail: ""))
  #expect(harness.state.pingFailure == Commands.skippedNote)
  close(tick)
  try scratch.write(#"{"format": 2, "targets": {}}"#, to: scratch.statePath)
  #expect(await eventually { harness.state.pingFailure == nil })
}

@MainActor
@Test func aSkippedPressIsAnsweredEvenWhenTheOtherCheckHasJustEnded() throws {
  let scratch = try Scratch()
  let harness = makeState(scratch, settings: .success(scratch.settings()))
  pressAndSkip(harness)
  #expect(harness.state.pingFailure == Commands.skippedNote)
}

@Test func theMacSaysWhenItWokeOrStarted() throws {
  let since = try #require(AwakeSince.now())
  #expect(since < Date())
}

@Test func localRecoveryHoldsExclusiveLockAndRefusesUnsafeTargets() throws {
  let scratch = try Scratch()
  try scratch.write("{bad", to: scratch.statePath)
  try scratch.write("{bad", to: scratch.configPath)

  // Local recovery skips cleanly while another process holds tick.lock.
  let tick = try holdTickLock(scratch)
  #expect(
    LocalRecovery.moveStateAsideLocally(stateDir: scratch.folder.path, now: fixedNow)
      == .failure(LocalRecoveryError(Commands.skippedNote)))
  #expect(
    LocalRecovery.resetConfigLocally(stateDir: scratch.folder.path, now: fixedNow)
      == .failure(LocalRecoveryError(Commands.skippedNote)))
  close(tick)

  // Group/other-writable state directory fails closed.
  chmod(scratch.folder.path, 0o777)
  defer { chmod(scratch.folder.path, 0o700) }
  #expect(LocalRecovery.stateDirProblem(scratch.folder.path) != nil)
  chmod(scratch.folder.path, 0o700)
  #expect(LocalRecovery.stateDirProblem(scratch.folder.path) == nil)

  // Symlink at config.json is refused by resetConfigLocally.
  let realTarget = scratch.folder.appendingPathComponent("target.json").path
  try scratch.write("{}", to: realTarget)
  unlink(scratch.configPath)
  symlink(realTarget, scratch.configPath)
  guard
    case .failure(let reason) = LocalRecovery.resetConfigLocally(
      stateDir: scratch.folder.path, now: fixedNow)
  else {
    Issue.record("expected symlink config.json to be refused")
    return
  }
  #expect(reason.message.contains("symlink"))
}
