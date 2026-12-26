import Foundation
import MenubarKitCore

/// Why a doctor check run or parse failed.
public struct DoctorProblem: Error, Equatable, Sendable {
  /// Human-readable error description.
  public let text: String

  /// Create a doctor problem with `text`.
  public init(text: String) {
    self.text = text
  }
}

/// Severity level of one preflight doctor check.
public enum DoctorCheckStatus: String, Decodable, Equatable, Sendable {
  /// Check passed.
  case passed = "ok"
  /// Non-fatal issue that warrants attention.
  case warn
  /// Blocking problem preventing normal operation.
  case fail

  /// Traffic-light color matching this check status.
  public var light: Light {
    switch self {
    case .passed: .good
    case .warn: .attention
    case .fail: .failed
    }
  }
}

/// Canonical remediation action identifiers shared with `doctor.py`.
public enum DoctorActionID {
  /// Open confirmation and reset `config.json` to all-off defaults.
  public static let resetConfig = "reset_config"
  /// Move an unreadable `state.json` aside under a dated name.
  public static let moveStateAside = "move_state_aside"
  /// Switch the primer launchd agent back on.
  public static let enableAgent = "enable_agent"
  /// Open the in-app Settings editor window.
  public static let openSettingsEditor = "open_settings_editor"
  /// Re-apply the OS scheduler from `config.json` without resetting targets.
  public static let applySchedule = "apply_schedule"
  /// Repair or recreate the tray's own `settings.json`.
  public static let repairSettings = "repair_settings"
  /// Reveal the state directory in Finder.
  public static let openStateDir = "open_state_dir"
  /// Trigger an immediate `Ping Now` tick.
  public static let pingNow = "ping_now"

  /// User-facing button label for a known `actionID`, or nil if unknown.
  public static func buttonTitle(for actionID: String) -> String? {
    switch actionID {
    case resetConfig: Commands.resetTitle
    case moveStateAside: "Move Aside"
    case enableAgent: "Turn On Primer Agent"
    case openSettingsEditor: "Open Settings…"
    case applySchedule: "Apply Schedule"
    case repairSettings: "Repair Tray Settings"
    case openStateDir: "Show State Folder"
    case pingNow: "Ping Now"
    default: nil
    }
  }
}

/// One preflight check entry returned by `usage_window_primer.py --mode doctor --format json`.
public struct DoctorCheck: Decodable, Equatable, Sendable, Identifiable {
  /// Stable check identifier (`"python"`, `"state_dir"`, `"config"`, `"scheduler"`, etc.).
  public let id: String
  /// Human-readable check name.
  public let label: String
  /// Outcome status.
  public let status: DoctorCheckStatus
  /// Concise finding detail.
  public let detail: String
  /// Optional remediation hint when `status` is not `.passed`.
  public let fix: String?
  /// Optional structured remediation action identifier mapped to an in-app button.
  public let actionId: String?

  /// Traffic-light color for this check.
  public var light: Light { status.light }

  /// Construct a check directly.
  public init(
    id: String,
    label: String,
    status: DoctorCheckStatus,
    detail: String,
    fix: String? = nil,
    actionId: String? = nil
  ) {
    self.id = id
    self.label = label
    self.status = status
    self.detail = detail
    self.fix = fix
    self.actionId = actionId
  }

  private enum CodingKeys: String, CodingKey {
    case id, label, status, detail, fix
    case actionId = "action_id"
  }
}

/// Structured preflight report shown in the in-app Doctor view.
public struct DoctorReport: Equatable, Sendable {
  /// Aggregate status across all checks.
  public let overall: DoctorCheckStatus
  /// Whether every check passed.
  public let healthy: Bool
  /// Individual check results in display order.
  public let checks: [DoctorCheck]

  /// Traffic-light color for the report header.
  public var light: Light { overall.light }

  /// Concise one-line summary for the report header.
  public var summary: String {
    let failures = checks.filter { $0.status == .fail }.count
    let warnings = checks.filter { $0.status == .warn }.count
    if failures == 0 && warnings == 0 {
      return "All \(checks.count) checks passed"
    }
    var parts: [String] = []
    if failures > 0 {
      parts.append(failures == 1 ? "1 failure" : "\(failures) failures")
    }
    if warnings > 0 {
      parts.append(warnings == 1 ? "1 warning" : "\(warnings) warnings")
    }
    return parts.joined(separator: ", ")
  }

  /// Construct a report directly.
  public init(overall: DoctorCheckStatus, healthy: Bool, checks: [DoctorCheck]) {
    self.overall = overall
    self.healthy = healthy
    self.checks = checks
  }

  /// Build a single-check report when the tray's own `settings.json` failed to load.
  public static func settingsFailure(_ problem: SettingsProblem) -> DoctorReport {
    let check = DoctorCheck(
      id: "settings",
      label: "Tray settings",
      status: .fail,
      detail: problem.text,
      fix: "Use Repair Tray Settings to recreate settings.json in-app.",
      actionId: DoctorActionID.repairSettings)
    return DoctorReport(overall: .fail, healthy: false, checks: [check])
  }

  /// Parse the outcome of `Commands.doctor(_:)` into a `DoctorReport` or a `DoctorProblem`.
  public static func parse(_ outcome: CommandOutcome) -> Result<DoctorReport, DoctorProblem> {
    switch outcome {
    case .timedOut:
      return .failure(DoctorProblem(text: "Doctor timed out"))
    case .couldNotStart(let reason):
      return .failure(DoctorProblem(text: "Could not run doctor: \(reason)"))
    case .exited(let code, let output, let errorTail):
      if code != 0 && code != 1 {
        let message = errorTail.isEmpty ? "Doctor exited with status \(code)" : errorTail
        return .failure(DoctorProblem(text: message))
      }
      guard let raw = try? JSONDecoder().decode(RawDoctorReport.self, from: output) else {
        return .failure(DoctorProblem(text: "Doctor returned unreadable JSON"))
      }
      return .success(
        DoctorReport(overall: raw.overall, healthy: raw.healthy, checks: raw.checks))
    }
  }
}

private struct RawDoctorReport: Decodable {
  let overall: DoctorCheckStatus
  let healthy: Bool
  let checks: [DoctorCheck]
}
