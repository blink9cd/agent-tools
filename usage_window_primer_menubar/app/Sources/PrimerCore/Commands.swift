import Foundation
import MenubarKitCore

/// Commands the menu-bar app invokes, and failure-line extraction from their outcomes.
public enum Commands {
  /// Maximum wall-clock seconds for `Ping Now`. It outlasts the slowest tick, one whose every
  /// command answers just inside its own limit; a primer test adds those limits up.
  public static let pingTimeoutSeconds: Double = 1200
  /// Maximum wall-clock seconds for rendering `status.html`, and for moving `state.json` aside.
  public static let renderTimeoutSeconds: Double = 30
  /// Maximum wall-clock seconds for a command that writes `config.json`. The agent and login
  /// switches take the kit's `agentSwitchLimitSeconds` instead, since they wait on launchd.
  public static let configTimeoutSeconds: Double = 150
  /// Maximum wall-clock seconds for preflight doctor checks.
  public static let doctorTimeoutSeconds: Double = 30

  /// The exit code of a tick that did nothing because another one is running. The primer names
  /// the same number (`EXIT_SKIPPED`), and one of its tests compares the two.
  public static let skippedExitCode: Int32 = 3
  /// The menu's line for a `Ping Now` that was skipped.
  public static let skippedNote = "A check is already running. Try again when it finishes."

  /// Run one primer tick immediately, bypassing usage throttle after failed/timed-out reads,
  /// and be told when it is skipped:
  /// `python usage_window_primer.py --mode tick --report-skip --retry-usage --state-dir <dir>`.
  public static func pingNow(_ settings: Settings) -> Command {
    Command(
      executable: settings.python,
      arguments: [
        settings.primerScript, "--mode", "tick", "--report-skip", "--retry-usage",
        "--state-dir", settings.stateDir,
      ],
      timeoutSeconds: pingTimeoutSeconds)
  }

  /// Render `status.html`, optionally overriding whether the scheduler agent is shown as on:
  /// `python usage_window_primer.py --mode render-status --state-dir <dir> [--agent-enabled on|off]`.
  public static func renderStatus(_ settings: Settings, agentEnabled: Bool? = nil) -> Command {
    var arguments = [
      settings.primerScript, "--mode", "render-status", "--state-dir", settings.stateDir,
    ]
    if let agentEnabled {
      arguments += ["--agent-enabled", agentEnabled ? "on" : "off"]
    }
    return Command(
      executable: settings.python,
      arguments: arguments,
      timeoutSeconds: renderTimeoutSeconds)
  }

  /// Re-apply the OS scheduler from `config.json` without resetting per-target settings:
  /// `python usage_window_primer.py --mode apply-schedule --state-dir <dir>`.
  public static func applySchedule(_ settings: Settings) -> Command {
    Command(
      executable: settings.python,
      arguments: [
        settings.primerScript, "--mode", "apply-schedule", "--state-dir", settings.stateDir,
      ],
      timeoutSeconds: configTimeoutSeconds)
  }

  /// Install or reinstall the primer scheduler with optional `start` and `lastRun` timestamps:
  /// `python usage_window_primer.py --mode install --state-dir <dir> --poll-minutes <n> ...`.
  public static func installPrimer(
    _ settings: Settings,
    enabled: [String],
    pollMinutes: Int,
    start: String? = nil,
    lastRun: String? = nil
  ) -> Command {
    var arguments = [
      settings.primerScript, "--mode", "install",
      "--state-dir", settings.stateDir,
      "--poll-minutes", String(pollMinutes),
    ]
    for targetID in enabled {
      arguments += ["--enable", targetID]
    }
    if let start, !start.isEmpty {
      arguments += ["--start", start]
    }
    if let lastRun, !lastRun.isEmpty {
      arguments += ["--last-run", lastRun]
    }
    return Command(
      executable: settings.python,
      arguments: arguments,
      timeoutSeconds: configTimeoutSeconds)
  }

  /// Remove the scheduled primer job while keeping state files:
  /// `python usage_window_primer.py --mode uninstall --state-dir <dir>`.
  public static func uninstallPrimer(_ settings: Settings) -> Command {
    Command(
      executable: settings.python,
      arguments: [
        settings.primerScript, "--mode", "uninstall", "--state-dir", settings.stateDir,
      ],
      timeoutSeconds: configTimeoutSeconds)
  }

  /// Confirmation dialog before `installPrimer`.
  public static func installDialog(enabled: [String], pollMinutes: Int) -> ConfirmDialog {
    let targetList = enabled.isEmpty ? "claude" : enabled.joined(separator: ", ")
    return ConfirmDialog(
      title: "Install or reinstall the primer?",
      text: """
        This writes fresh config.json settings enabling \(targetList) every \(pollMinutes) min \
        (resetting per-target model, prompt, and weekly floor overrides) and registers the OS \
        scheduler job.
        """,
      action: "Install",
      destructive: true)
  }

  /// Confirmation dialog before `uninstallPrimer`.
  public static var uninstallDialog: ConfirmDialog {
    ConfirmDialog(
      title: "Uninstall the primer scheduler?",
      text: "This removes the scheduled job. Your config.json, state.json, and log are kept.",
      action: "Uninstall",
      destructive: true)
  }

  /// Move an unreadable `state.json` aside:
  /// `python usage_window_primer.py --mode set-state-aside --state-dir <dir>`.
  public static func setStateAside(_ settings: Settings) -> Command {
    Command(
      executable: settings.python,
      arguments: [
        settings.primerScript, "--mode", "set-state-aside", "--state-dir", settings.stateDir,
      ],
      timeoutSeconds: renderTimeoutSeconds)
  }

  /// Put defaults that ping nothing in place of a missing `config.json`, or of an unreadable
  /// one, which is kept:
  /// `python usage_window_primer.py --mode reset-config --state-dir <dir>`.
  public static func resetConfig(_ settings: Settings) -> Command {
    Command(
      executable: settings.python,
      arguments: [
        settings.primerScript, "--mode", "reset-config", "--state-dir", settings.stateDir,
      ],
      timeoutSeconds: configTimeoutSeconds)
  }

  /// The title of the button that runs `resetConfig`, and of its question's.
  public static let resetTitle = "Reset Settings"

  /// The question before `resetConfig`: what is lost, and that nothing is sent afterward. A
  /// `missing` file is lost already.
  public static func resetDialog(missing: Bool) -> ConfirmDialog {
    let lost = """
      which targets ping and show usage, the start time, the interval, and the models, prompts, \
      and weekly floors you set
      """
    let what =
      missing
      ? "The settings file is missing. The defaults take its place, without \(lost)."
      : """
      The settings file cannot be read. It is kept beside the new one under a dated name, and \
      the defaults take its place, so you lose \(lost).
      """
    return ConfirmDialog(
      title: "Reset the primer's settings?",
      text: "\(what)\n\nNo pings are sent until you switch a target on again.",
      action: resetTitle, destructive: true)
  }

  /// Switch the primer launchd agent on or off: `python menubar.py --mode switch --state on|off`.
  public static func switchPrimer(_ settings: Settings, on turnOn: Bool) -> Command {
    Command(
      executable: settings.python,
      arguments: [settings.menubar, "--mode", "switch", "--state", turnOn ? "on" : "off"],
      timeoutSeconds: agentSwitchLimitSeconds)
  }

  /// Switch Start at login on or off: `python menubar.py --mode enable|disable`.
  public static func switchLogin(_ settings: Settings, on turnOn: Bool) -> Command {
    LoginToggle.command(
      python: settings.python,
      menubar: settings.menubar,
      turnOn: turnOn,
      timeoutSeconds: agentSwitchLimitSeconds)
  }

  /// Turn one target's pings on or off, leaving its usage setting alone:
  /// `python usage_window_primer.py --mode set-target --target <id> --state on|off --state-dir <dir>`.
  public static func setTarget(
    settings: Settings, targetID: String, enabled: Bool
  ) -> Command {
    changeTarget(settings, targetID, option: "--state", on: enabled)
  }

  /// Show or hide one target's usage, leaving its pings alone:
  /// `python usage_window_primer.py --mode set-target --target <id> --show-usage on|off --state-dir <dir>`.
  public static func setShowUsage(
    settings: Settings, targetID: String, shown: Bool
  ) -> Command {
    changeTarget(settings, targetID, option: "--show-usage", on: shown)
  }

  /// Run preflight doctor checks as JSON:
  /// `python usage_window_primer.py --mode doctor --format json --state-dir <dir>`.
  public static func doctor(_ settings: Settings) -> Command {
    Command(
      executable: settings.python,
      arguments: [
        settings.primerScript, "--mode", "doctor", "--format", "json",
        "--state-dir", settings.stateDir,
      ],
      timeoutSeconds: doctorTimeoutSeconds)
  }

  /// Atomically update `config.json` with a validated JSON payload:
  /// `python usage_window_primer.py --mode set-config --state-dir <dir> --config-json <json>`.
  public static func setConfig(_ settings: Settings, jsonPayload: String) -> Command {
    Command(
      executable: settings.python,
      arguments: [
        settings.primerScript, "--mode", "set-config",
        "--state-dir", settings.stateDir, "--config-json", jsonPayload,
      ],
      timeoutSeconds: configTimeoutSeconds)
  }

  /// The line to show after `pingNow`: that it was skipped, or why it failed.
  public static func pingNote(for outcome: CommandOutcome) -> String? {
    if case .exited(code: skippedExitCode, output: _, errorTail: _) = outcome {
      return skippedNote
    }
    return commandFailure(for: outcome)
  }

  /// The line to show after `setStateAside` when the tray still cannot read the file: that a
  /// check was running, why the move failed, or that the primer itself can read it.
  public static func setAsideNote(for outcome: CommandOutcome) -> String {
    pingNote(for: outcome) ?? "The primer can read this file, so it was not moved."
  }

  /// The line to show after `resetConfig` when the tray still cannot read the file.
  public static func resetNote(for outcome: CommandOutcome) -> String {
    pingNote(for: outcome) ?? "The primer can read this file, so it was not reset."
  }

  /// The line to show after `applySchedule` when updating the scheduler did not succeed.
  public static func applyScheduleNote(for outcome: CommandOutcome) -> String? {
    pingNote(for: outcome)
  }

  /// Failure line for `renderStatus` or a target change, preferring stderr's last line over stdout.
  public static func commandFailure(for outcome: CommandOutcome) -> String? {
    failure(for: outcome) { errorTail, output in errorTail ?? output }
  }

  /// Failure line for a switch command, preferring stdout's first line over stderr.
  public static func switchFailure(for outcome: CommandOutcome) -> String? {
    failure(for: outcome) { errorTail, output in output ?? errorTail }
  }

  /// A `set-target` command that changes the one setting `option` names.
  private static func changeTarget(
    _ settings: Settings, _ targetID: String, option: String, on turnOn: Bool
  ) -> Command {
    Command(
      executable: settings.python,
      arguments: [
        settings.primerScript, "--mode", "set-target",
        "--target", targetID, option, turnOn ? "on" : "off",
        "--state-dir", settings.stateDir,
      ],
      timeoutSeconds: configTimeoutSeconds)
  }

  private static func failure(
    for outcome: CommandOutcome, pick: (String?, String?) -> String?
  ) -> String? {
    switch outcome {
    case .exited(let code, let output, let errorTail):
      guard code != 0 else { return nil }
      let text = String(bytes: output, encoding: .utf8) ?? ""
      let first = text.split(whereSeparator: \.isNewline).first.map(String.init)
      return pick(errorTail.isEmpty ? nil : errorTail, first) ?? "exit \(code)"
    case .timedOut:
      return "timed out"
    case .couldNotStart(let reason):
      return "could not start: \(reason)"
    }
  }
}
