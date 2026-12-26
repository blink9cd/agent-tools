import Foundation
import MenubarKitCore

/// One key-value line in the menu's STATUS section.
public struct StatusLine: Equatable, Sendable {
  /// Row label on the leading edge.
  public let label: String
  /// Formatted value on the trailing edge.
  public let value: String
  /// Whether to highlight the value in warning orange.
  public let warn: Bool

  /// Create a status line.
  public init(label: String, value: String, warn: Bool = false) {
    self.label = label
    self.value = value
    self.warn = warn
  }
}

/// One per-target toggle entry shown in the Settings disclosure.
public struct TargetToggle: Equatable, Sendable {
  /// Stable target identifier (`"claude"`, `"agy_gemini"`, `"agy_3p"`).
  public let id: String
  /// Display label shown in Settings.
  public let label: String
  /// Whether this switch's setting is on in `config.json`.
  public let enabled: Bool

  /// Create a target toggle entry.
  public init(id: String, label: String, enabled: Bool) {
    self.id = id
    self.label = label
    self.enabled = enabled
  }
}

/// Everything the menu and menu-bar label draw for a point in time.
public struct Menu: Equatable, Sendable {
  /// Title row heading.
  public let title: String
  /// Title row version string.
  public let version: String
  /// Overall health light.
  public let light: Light
  /// Quiet menu-bar indicator state (no dot when `.good` or `.off`).
  public let bar: BarState
  /// VoiceOver description for the menu-bar item.
  public let barSpoken: String
  /// Short status badge text.
  public let badge: String
  /// The STATUS section's groups: each target whose usage is shown or whose pings need a look.
  public let usageGroups: [UsageGroup]
  /// Global status rows (Checks).
  public let statusRows: [StatusLine]
  /// The SHOW USAGE switches, in canonical display order.
  public let usageToggles: [TargetToggle]
  /// The SEND PINGS switches, in canonical display order.
  public let pingToggles: [TargetToggle]
  /// The rows that need a look, one per failing target or unreadable file, or the row of a
  /// primer that is off; empty when all is well.
  public let healthRows: [HealthSummary]
  /// The rows the user has acknowledged.
  public let acknowledgedRows: [HealthSummary]
  /// Whether Ping Now is currently enabled.
  public let pingNowEnabled: Bool

  /// The problems Acknowledge all acknowledges.
  public var acknowledgeable: [Problem] {
    healthRows.filter(\.offersAcknowledge).map(\.problem)
  }

  /// Whether to offer Acknowledge all: only where it saves a click.
  public var offersAcknowledgeAll: Bool { acknowledgeable.count > 1 }
}

/// Inputs needed to derive a `Menu` at a point in time.
public struct MenuInput: Equatable, Sendable {
  /// Whether the primer launchd agent is enabled.
  public let primerOn: Bool
  /// Loaded, missing, or unreadable `state.json`.
  public internal(set) var state: StateLoad<PrimerStateSnapshot>
  /// Loaded, missing, or unreadable `config.json`.
  public let config: StateLoad<PrimerConfigSnapshot>
  /// Current wall-clock instant.
  public let now: Date
  /// Calendar used for formatting local clock strings.
  public let calendar: Calendar
  /// App version string shown in the title row.
  public let version: String
  /// Whether a manual `Ping Now` command is currently running.
  public let pingInFlight: Bool
  /// Whether settings loaded cleanly so commands can run.
  public let canRunCommands: Bool
  /// When the Mac last woke or started, or nil when that is not known.
  public let awakeSince: Date?
  /// What the user has acknowledged, brought up to date with this reading.
  public var acknowledgments = Acknowledgments()

  /// Create a `MenuInput`.
  public init(
    primerOn: Bool,
    state: StateLoad<PrimerStateSnapshot>,
    config: StateLoad<PrimerConfigSnapshot>,
    now: Date,
    calendar: Calendar,
    version: String,
    pingInFlight: Bool,
    canRunCommands: Bool,
    awakeSince: Date? = nil
  ) {
    self.primerOn = primerOn
    self.state = state
    self.config = config
    self.now = now
    self.calendar = calendar
    self.version = version
    self.pingInFlight = pingInFlight
    self.canRunCommands = canRunCommands
    self.awakeSince = awakeSince
  }
}

/// Pure derivation of `Menu` from primer state, config, launchd switch state, and clock.
public enum MenuModel {
  /// Seconds in one minute.
  private static let secondsPerMinute = 60
  /// Badge while a manual ping runs.
  private static let pingingBadge = "Pinging…"
  /// Minutes in one hour.
  private static let minutesPerHour = 60

  /// Build the menu model for `recorded`, its state read as it stands since the Mac last woke.
  public static func build(_ recorded: MenuInput) -> Menu {
    let input = recorded.countedAfterGap()
    let report = HealthReport.of(input)
    let split = ProblemSplit(report.rows, acknowledgments: input.acknowledgments) { $0.problem }
    let badge = input.pingInFlight ? pingingBadge : report.badge(split)
    let statusRows = [checksLine(config: input.config, now: input.now, calendar: input.calendar)]
    return Menu(
      title: Settings.displayName,
      version: input.version,
      light: split.worst ?? report.calmLight,
      bar: split.bar,
      barSpoken: "\(Settings.displayName): \(badge)",
      badge: badge,
      usageGroups: usageGroups(input, quiet: Set(split.acknowledged.map(\.problem.id))),
      statusRows: statusRows,
      usageToggles: toggles(input) { $0.showsUsage($1) },
      pingToggles: toggles(input) { $0.isEnabled($1) },
      healthRows: split.active + [report.offRow].compactMap { $0 },
      acknowledgedRows: split.acknowledged,
      pingNowEnabled: input.canRunCommands && !input.pingInFlight)
  }

  /// Format a positive remaining interval as `<1m`, `<M>m`, `<H>h`, or `<H>h <M>m`.
  public static func formatRemaining(_ seconds: TimeInterval) -> String {
    let totalSeconds = Int(seconds)
    if totalSeconds < secondsPerMinute {
      return "<1m"
    }
    let totalMinutes = totalSeconds / secondsPerMinute
    let hours = totalMinutes / minutesPerHour
    let minutes = totalMinutes % minutesPerHour
    if hours > 0 && minutes > 0 {
      return "\(hours)h \(minutes)m"
    }
    if hours > 0 {
      return "\(hours)h"
    }
    return "\(minutes)m"
  }

  private static func isUnreadable(_ input: MenuInput) -> Bool {
    if case .unreadable = input.state { return true }
    if case .unreadable = input.config { return true }
    return false
  }

  /// The STATUS groups: none while the primer is off or a file cannot be read, since the
  /// numbers would be stale or absent.
  private static func usageGroups(_ input: MenuInput, quiet: Set<String>) -> [UsageGroup] {
    guard input.primerOn, !isUnreadable(input) else { return [] }
    return UsageGroup.build(
      config: input.config, state: input.state, now: input.now, calendar: input.calendar,
      quiet: quiet)
  }

  /// One switch per target, on when `isOn` says so of a loaded config.
  private static func toggles(
    _ input: MenuInput, isOn: (PrimerConfigSnapshot, String) -> Bool
  ) -> [TargetToggle] {
    PrimerTargets.all.map { descriptor in
      var enabled = false
      if case .loaded(let config) = input.config {
        enabled = isOn(config, descriptor.id)
      }
      return TargetToggle(
        id: descriptor.id, label: descriptor.name(in: input.state), enabled: enabled)
    }
  }

  private static func checksLine(
    config: StateLoad<PrimerConfigSnapshot>, now: Date, calendar: Calendar
  ) -> StatusLine {
    switch config {
    case .unreadable:
      return StatusLine(label: "Checks", value: "Unreadable", warn: true)
    case .missing:
      return StatusLine(label: "Checks", value: "Not configured")
    case .loaded(let cfg):
      if let start = cfg.start, now < start {
        let clock = StatusTime.text(start, now: now, calendar: calendar)
        return StatusLine(label: "Checks", value: "Starts \(clock) · every \(cfg.pollMinutes)m")
      }
      return StatusLine(label: "Checks", value: "Every \(cfg.pollMinutes)m")
    }
  }
}
