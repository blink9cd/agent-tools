import Foundation
import MenubarKitCore

/// Commands the menu-bar app invokes, and failure-line extraction from their outcomes.
public enum Commands {
  /// Maximum wall-clock seconds for `Ping Now`.
  public static let pingTimeoutSeconds: Double = 420
  /// Maximum wall-clock seconds for rendering `status.html`.
  public static let renderTimeoutSeconds: Double = 30
  /// Maximum wall-clock seconds for agent and login switches.
  public static let switchTimeoutSeconds: Double = 150

  /// Run one primer tick immediately: `python usage_window_primer.py --mode tick --state-dir <dir>`.
  public static func pingNow(_ settings: Settings) -> Command {
    Command(
      executable: settings.python,
      arguments: [settings.primerScript, "--mode", "tick", "--state-dir", settings.stateDir],
      timeoutSeconds: pingTimeoutSeconds)
  }

  /// Render `status.html`: `python usage_window_primer.py --mode render-status --state-dir <dir>`.
  public static func renderStatus(_ settings: Settings) -> Command {
    Command(
      executable: settings.python,
      arguments: [
        settings.primerScript, "--mode", "render-status", "--state-dir", settings.stateDir,
      ],
      timeoutSeconds: renderTimeoutSeconds)
  }

  /// Switch the primer launchd agent on or off: `python menubar.py --mode switch --state on|off`.
  public static func switchPrimer(_ settings: Settings, on turnOn: Bool) -> Command {
    Command(
      executable: settings.python,
      arguments: [settings.menubar, "--mode", "switch", "--state", turnOn ? "on" : "off"],
      timeoutSeconds: switchTimeoutSeconds)
  }

  /// Switch Start at login on or off: `python menubar.py --mode enable|disable`.
  public static func switchLogin(_ settings: Settings, on turnOn: Bool) -> Command {
    LoginToggle.command(
      python: settings.python,
      menubar: settings.menubar,
      turnOn: turnOn,
      timeoutSeconds: switchTimeoutSeconds)
  }

  /// Enable or disable one priming target:
  /// `python usage_window_primer.py --mode set-target --target <id> --state on|off --state-dir <dir>`.
  public static func setTarget(
    settings: Settings, targetID: String, enabled: Bool
  ) -> Command {
    Command(
      executable: settings.python,
      arguments: [
        settings.primerScript, "--mode", "set-target",
        "--target", targetID, "--state", enabled ? "on" : "off",
        "--state-dir", settings.stateDir,
      ],
      timeoutSeconds: switchTimeoutSeconds)
  }

  /// Failure line for `pingNow` or `renderStatus`, preferring stderr's last line over stdout.
  public static func commandFailure(for outcome: CommandOutcome) -> String? {
    failure(for: outcome) { errorTail, output in errorTail ?? output }
  }

  /// Failure line for a switch command, preferring stdout's first line over stderr.
  public static func switchFailure(for outcome: CommandOutcome) -> String? {
    failure(for: outcome) { errorTail, output in output ?? errorTail }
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
