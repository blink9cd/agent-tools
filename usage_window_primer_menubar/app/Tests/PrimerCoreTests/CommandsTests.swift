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
      "/opt/primer/usage_window_primer.py", "--mode", "tick", "--report-skip", "--retry-usage",
      "--state-dir", "/var/tmp/primer",
    ])
  #expect(Commands.pingTimeoutSeconds == 1200)
  #expect(command.timeoutSeconds == Commands.pingTimeoutSeconds)
}

@Test func aSkippedPingIsToldApartFromOneThatWorkedAndOneThatFailed() {
  func exited(_ code: Int32) -> CommandOutcome {
    .exited(code: code, output: Data("Another tick is still running\n".utf8), errorTail: "warn")
  }
  #expect(
    Commands.pingNote(for: exited(Commands.skippedExitCode))
      == "A check is already running. Try again when it finishes.")
  #expect(Commands.pingNote(for: exited(0)) == nil)
  #expect(Commands.pingNote(for: exited(1)) == "warn")
  #expect(Commands.pingNote(for: .timedOut) == "timed out")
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

  let offCmd = Commands.renderStatus(sampleSettings, agentEnabled: false)
  #expect(offCmd.arguments.suffix(2) == ["--agent-enabled", "off"])
  let onCmd = Commands.renderStatus(sampleSettings, agentEnabled: true)
  #expect(onCmd.arguments.suffix(2) == ["--agent-enabled", "on"])
}

@Test func applyScheduleInstallAndUninstallBuildExpectedCommands() {
  let apply = Commands.applySchedule(sampleSettings)
  #expect(
    apply.arguments == [
      "/opt/primer/usage_window_primer.py", "--mode", "apply-schedule", "--state-dir",
      "/var/tmp/primer",
    ])
  #expect(apply.timeoutSeconds == Commands.configTimeoutSeconds)
  #expect(Commands.applyScheduleNote(for: .exited(code: 0, output: Data(), errorTail: "")) == nil)
  #expect(
    Commands.applyScheduleNote(
      for: .exited(code: Commands.skippedExitCode, output: Data(), errorTail: ""))
      == Commands.skippedNote)

  let install = Commands.installPrimer(
    sampleSettings,
    enabled: ["claude", "agy_gemini"],
    pollMinutes: 15,
    start: "2026-06-15T12:00:00",
    lastRun: "2026-06-15T08:00:00")
  #expect(
    install.arguments == [
      "/opt/primer/usage_window_primer.py", "--mode", "install",
      "--state-dir", "/var/tmp/primer",
      "--poll-minutes", "15",
      "--enable", "claude",
      "--enable", "agy_gemini",
      "--start", "2026-06-15T12:00:00",
      "--last-run", "2026-06-15T08:00:00",
    ])
  let installDialog = Commands.installDialog(enabled: [], pollMinutes: 5)
  #expect(installDialog.destructive)
  #expect(installDialog.text.contains("claude"))

  let uninstall = Commands.uninstallPrimer(sampleSettings)
  #expect(
    uninstall.arguments == [
      "/opt/primer/usage_window_primer.py", "--mode", "uninstall", "--state-dir",
      "/var/tmp/primer",
    ])
  #expect(Commands.uninstallDialog.destructive)
  #expect(Commands.uninstallDialog.text.contains("kept"))
}

@Test func switchPrimerBuildsOnAndOffCommands() {
  let onCmd = Commands.switchPrimer(sampleSettings, on: true)
  #expect(onCmd.executable == "/usr/bin/python3")
  #expect(onCmd.arguments == ["/opt/primer/menubar.py", "--mode", "switch", "--state", "on"])
  #expect(onCmd.timeoutSeconds == agentSwitchLimitSeconds)

  let offCmd = Commands.switchPrimer(sampleSettings, on: false)
  #expect(offCmd.arguments == ["/opt/primer/menubar.py", "--mode", "switch", "--state", "off"])
}

@Test func switchLoginBuildsEnableAndDisableCommands() {
  let enableCmd = Commands.switchLogin(sampleSettings, on: true)
  #expect(enableCmd.executable == "/usr/bin/python3")
  #expect(enableCmd.arguments == ["/opt/primer/menubar.py", "--mode", "enable"])
  #expect(enableCmd.timeoutSeconds == agentSwitchLimitSeconds)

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
  #expect(onCmd.timeoutSeconds == Commands.configTimeoutSeconds)

  let offCmd = Commands.setTarget(settings: sampleSettings, targetID: "claude", enabled: false)
  #expect(
    offCmd.arguments == [
      "/opt/primer/usage_window_primer.py", "--mode", "set-target",
      "--target", "claude", "--state", "off", "--state-dir", "/var/tmp/primer",
    ])
}

@Test func setShowUsageChangesOnlyTheUsageSetting() {
  let onCmd = Commands.setShowUsage(settings: sampleSettings, targetID: "claude", shown: true)
  #expect(onCmd.executable == "/usr/bin/python3")
  #expect(
    onCmd.arguments == [
      "/opt/primer/usage_window_primer.py", "--mode", "set-target",
      "--target", "claude", "--show-usage", "on", "--state-dir", "/var/tmp/primer",
    ])
  #expect(onCmd.timeoutSeconds == Commands.configTimeoutSeconds)

  let offCmd = Commands.setShowUsage(settings: sampleSettings, targetID: "agy_3p", shown: false)
  #expect(offCmd.arguments[3...6] == ["--target", "agy_3p", "--show-usage", "off"])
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

@Test func doctorAndSetConfigBuildExpectedCommands() {
  let doctorCmd = Commands.doctor(sampleSettings)
  #expect(doctorCmd.executable == "/usr/bin/python3")
  #expect(
    doctorCmd.arguments == [
      "/opt/primer/usage_window_primer.py", "--mode", "doctor", "--format", "json",
      "--state-dir", "/var/tmp/primer",
    ])
  #expect(doctorCmd.timeoutSeconds == Commands.doctorTimeoutSeconds)

  let configCmd = Commands.setConfig(sampleSettings, jsonPayload: "{\"poll_minutes\":10}")
  #expect(configCmd.executable == "/usr/bin/python3")
  #expect(
    configCmd.arguments == [
      "/opt/primer/usage_window_primer.py", "--mode", "set-config",
      "--state-dir", "/var/tmp/primer", "--config-json", "{\"poll_minutes\":10}",
    ])
  #expect(configCmd.timeoutSeconds == Commands.configTimeoutSeconds)
}

@Test func aResetNamesItsModeAndItsQuestionSaysWhatIsLost() {
  let command = Commands.resetConfig(sampleSettings)
  #expect(
    command.arguments == [
      "/opt/primer/usage_window_primer.py", "--mode", "reset-config", "--state-dir",
      "/var/tmp/primer",
    ])
  #expect(command.timeoutSeconds == Commands.configTimeoutSeconds)
  for missing in [false, true] {
    let dialog = Commands.resetDialog(missing: missing)
    #expect(dialog.destructive)
    #expect(dialog.action == "Reset Settings")
    for lost in ["targets", "start time", "interval", "models", "prompts", "weekly floors"] {
      #expect(dialog.text.contains(lost), "\(lost)")
    }
    #expect(dialog.text.contains("No pings are sent until you switch a target on"))
    // Nothing is kept of a file that is not there.
    #expect(dialog.text.contains("kept beside the new one") == !missing)
    #expect(dialog.text.contains("missing") == missing)
  }
  let good = CommandOutcome.exited(code: 0, output: Data(), errorTail: "")
  #expect(
    Commands.resetNote(for: good) == "The primer can read this file, so it was not reset.")
  #expect(Commands.resetNote(for: .timedOut) == "timed out")
}

@Test func settingTheStateAsideNamesItsModeAndSaysWhyItDidNot() {
  let command = Commands.setStateAside(sampleSettings)
  #expect(
    command.arguments == [
      "/opt/primer/usage_window_primer.py", "--mode", "set-state-aside", "--state-dir",
      "/var/tmp/primer",
    ])
  func exited(_ code: Int32) -> CommandOutcome {
    .exited(code: code, output: Data(), errorTail: "ERROR: denied")
  }
  #expect(Commands.setAsideNote(for: exited(1)) == "ERROR: denied")
  #expect(Commands.setAsideNote(for: exited(Commands.skippedExitCode)) == Commands.skippedNote)
  #expect(
    Commands.setAsideNote(for: exited(0))
      == "The primer can read this file, so it was not moved.")
  #expect(Commands.installDialog(enabled: [], pollMinutes: 5).text.contains("enabling claude"))
  #expect(
    Commands.installDialog(enabled: ["claude", "agy_gemini"], pollMinutes: 10).text
      .contains("enabling claude, agy_gemini"))
}
