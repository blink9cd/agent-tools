import Foundation
import MenubarKitCore
import Testing

@testable import PrimerCore

private let sampleSettings = Settings(
  format: 1,
  python: "/usr/bin/python3",
  menubar: "/opt/primer/menubar.py",
  primerScript: "/opt/primer/usage_window_primer.py",
  stateDir: "/var/tmp/primer",
  statusHTML: "/var/tmp/primer/status.html",
  logFile: "/var/tmp/primer/usage_window_primer.log",
  primerLabel: "local.usage-window-primer")

@Test func pingNowBuildsTickCommand() {
  let command = Commands.pingNow(sampleSettings)
  #expect(command.executable == "/usr/bin/python3")
  #expect(
    command.arguments == [
      "/opt/primer/usage_window_primer.py", "--mode", "tick", "--state-dir", "/var/tmp/primer",
    ])
  #expect(Commands.pingTimeoutSeconds == 420)
  #expect(command.timeoutSeconds == Commands.pingTimeoutSeconds)
}

@Test func renderStatusBuildsRenderStatusCommand() {
  let command = Commands.renderStatus(sampleSettings)
  #expect(command.executable == "/usr/bin/python3")
  #expect(
    command.arguments == [
      "/opt/primer/usage_window_primer.py", "--mode", "render-status", "--state-dir",
      "/var/tmp/primer",
    ])
  #expect(command.timeoutSeconds == Commands.renderTimeoutSeconds)
}

@Test func switchPrimerBuildsOnAndOffCommands() {
  let onCmd = Commands.switchPrimer(sampleSettings, on: true)
  #expect(onCmd.executable == "/usr/bin/python3")
  #expect(onCmd.arguments == ["/opt/primer/menubar.py", "--mode", "switch", "--state", "on"])
  #expect(onCmd.timeoutSeconds == Commands.switchTimeoutSeconds)

  let offCmd = Commands.switchPrimer(sampleSettings, on: false)
  #expect(offCmd.arguments == ["/opt/primer/menubar.py", "--mode", "switch", "--state", "off"])
}

@Test func switchLoginBuildsEnableAndDisableCommands() {
  let enableCmd = Commands.switchLogin(sampleSettings, on: true)
  #expect(enableCmd.executable == "/usr/bin/python3")
  #expect(enableCmd.arguments == ["/opt/primer/menubar.py", "--mode", "enable"])
  #expect(enableCmd.timeoutSeconds == Commands.switchTimeoutSeconds)

  let disableCmd = Commands.switchLogin(sampleSettings, on: false)
  #expect(disableCmd.arguments == ["/opt/primer/menubar.py", "--mode", "disable"])
}

@Test func setTargetBuildsOnAndOffCommands() {
  let onCmd = Commands.setTarget(settings: sampleSettings, targetID: "agy_gemini", enabled: true)
  #expect(onCmd.executable == "/usr/bin/python3")
  #expect(
    onCmd.arguments == [
      "/opt/primer/usage_window_primer.py", "--mode", "set-target",
      "--target", "agy_gemini", "--state", "on", "--state-dir", "/var/tmp/primer",
    ])
  #expect(onCmd.timeoutSeconds == Commands.switchTimeoutSeconds)

  let offCmd = Commands.setTarget(settings: sampleSettings, targetID: "claude", enabled: false)
  #expect(
    offCmd.arguments == [
      "/opt/primer/usage_window_primer.py", "--mode", "set-target",
      "--target", "claude", "--state", "off", "--state-dir", "/var/tmp/primer",
    ])
}

@Test func failureFormattingCoversExitZeroStderrStdoutExitCodeTimeoutAndStartError() {
  let worked = CommandOutcome.exited(code: 0, output: Data("ok\n".utf8), errorTail: "warn")
  #expect(Commands.commandFailure(for: worked) == nil)
  #expect(Commands.switchFailure(for: worked) == nil)

  let both = CommandOutcome.exited(
    code: 1, output: Data("stdout line\n".utf8), errorTail: "stderr line")
  #expect(Commands.commandFailure(for: both) == "stderr line")
  #expect(Commands.switchFailure(for: both) == "stdout line")

  let stdoutOnly = CommandOutcome.exited(
    code: 1, output: Data("first\nsecond\n".utf8), errorTail: "")
  #expect(Commands.commandFailure(for: stdoutOnly) == "first")

  let stderrOnly = CommandOutcome.exited(code: 1, output: Data(), errorTail: "boom")
  #expect(Commands.switchFailure(for: stderrOnly) == "boom")

  let binaryEmpty = CommandOutcome.exited(code: 4, output: Data([0xFF, 0xFE]), errorTail: "")
  #expect(Commands.commandFailure(for: binaryEmpty) == "exit 4")
  #expect(Commands.switchFailure(for: binaryEmpty) == "exit 4")

  #expect(Commands.commandFailure(for: .timedOut) == "timed out")
  #expect(
    Commands.switchFailure(for: .couldNotStart("missing binary"))
      == "could not start: missing binary")
}
