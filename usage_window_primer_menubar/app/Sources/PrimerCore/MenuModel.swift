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

/// One enabled target's compact status row in the menu's STATUS section.
public struct TargetRow: Equatable, Sendable {
  /// Stable target identifier (`"claude"`, `"agy_gemini"`, `"agy_3p"`).
  public let id: String
  /// Short label on the leading edge (`"Claude"`, `"Gemini 5h"`, `"3P 5h"`).
  public let label: String
  /// Compact status summary on the trailing edge.
  public let value: String
  /// Whether to highlight the value in warning orange.
  public let warn: Bool
  /// Per-target health light.
  public let light: Light

  /// Create a target status row.
  public init(id: String, label: String, value: String, warn: Bool = false, light: Light = .good) {
    self.id = id
    self.label = label
    self.value = value
    self.warn = warn
    self.light = light
  }
}

/// One per-target toggle entry shown in the Settings disclosure.
public struct TargetToggle: Equatable, Sendable {
  /// Stable target identifier (`"claude"`, `"agy_gemini"`, `"agy_3p"`).
  public let id: String
  /// Display label shown in Settings.
  public let label: String
  /// Whether the target is currently enabled in `config.json`.
  public let enabled: Bool

  /// Create a target toggle entry.
  public init(id: String, label: String, enabled: Bool) {
    self.id = id
    self.label = label
    self.enabled = enabled
  }
}

/// Conditional health summary shown when the primer is off, needs attention, or failing.
public struct HealthSummary: Equatable, Sendable {
  /// Health light for the row.
  public let light: Light
  /// Row name.
  public let name: String
  /// Concise status detail (the badge).
  public let detail: String

  /// Create a health summary row.
  public init(light: Light, name: String, detail: String) {
    self.light = light
    self.name = name
    self.detail = detail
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
  /// Compact per-target rows for currently enabled targets.
  public let targetRows: [TargetRow]
  /// Global status rows (Schedule).
  public let statusRows: [StatusLine]
  /// Per-target toggles in canonical display order for Settings.
  public let targetToggles: [TargetToggle]
  /// Conditional health row, nil when healthy (`.good`).
  public let healthRow: HealthSummary?
  /// Whether Ping Now is currently enabled.
  public let pingNowEnabled: Bool
}

/// Inputs needed to derive a `Menu` at a point in time.
public struct MenuInput: Equatable, Sendable {
  /// Whether the primer launchd agent is enabled.
  public let primerOn: Bool
  /// Loaded, missing, or unreadable `state.json`.
  public let state: StateLoad<PrimerStateSnapshot>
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

  /// Create a `MenuInput`.
  public init(
    primerOn: Bool,
    state: StateLoad<PrimerStateSnapshot>,
    config: StateLoad<PrimerConfigSnapshot>,
    now: Date,
    calendar: Calendar,
    version: String,
    pingInFlight: Bool,
    canRunCommands: Bool
  ) {
    self.primerOn = primerOn
    self.state = state
    self.config = config
    self.now = now
    self.calendar = calendar
    self.version = version
    self.pingInFlight = pingInFlight
    self.canRunCommands = canRunCommands
  }
}

/// Pure derivation of `Menu` from primer state, config, launchd switch state, and clock.
public enum MenuModel {
  /// Consecutive-failure threshold that escalates from attention (orange) to failed (red).
  public static let failedThreshold = 12
  /// Outcome value indicating CLI authentication has expired.
  public static let signedOutOutcome = "signed_out"
  /// Outcome value indicating the target paused for the weekly quota floor.
  public static let weeklyGuardedOutcome = "weekly_guarded"
  /// Seconds in one minute.
  private static let secondsPerMinute = 60
  /// Minutes in one hour.
  private static let minutesPerHour = 60
  /// Multiplier turning a `[0.0, 1.0]` fraction into an integer percentage.
  private static let percentScale: Double = 100

  /// Build the menu model for `input`.
  public static func build(_ input: MenuInput) -> Menu {
    let evaluation = evaluate(
      primerOn: input.primerOn, state: input.state, config: input.config, now: input.now)
    let badge = input.pingInFlight ? "Pinging…" : evaluation.badge
    let bar = BarState(count: nil, dot: evaluation.dot)
    let healthRow: HealthSummary? =
      evaluation.light == .good
      ? nil
      : HealthSummary(light: evaluation.light, name: "Primer", detail: badge)
    let statusRows = [scheduleLine(config: input.config, now: input.now, calendar: input.calendar)]
    return Menu(
      title: Settings.displayName,
      version: input.version,
      light: evaluation.light,
      bar: bar,
      barSpoken: "\(Settings.displayName): \(badge)",
      badge: badge,
      targetRows: evaluation.targetRows,
      statusRows: statusRows,
      targetToggles: buildTargetToggles(config: input.config),
      healthRow: healthRow,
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

  private struct Evaluation {
    let light: Light
    let dot: BarDot?
    let badge: String
    let targetRows: [TargetRow]
  }

  private struct TargetEvaluation {
    let descriptor: TargetDescriptor
    let light: Light
    let badge: String
    let rowValue: String
    let warn: Bool
    let openRemaining: TimeInterval?
    let weeklyGuarded: Bool
  }

  private static func evaluate(
    primerOn: Bool,
    state: StateLoad<PrimerStateSnapshot>,
    config: StateLoad<PrimerConfigSnapshot>,
    now: Date
  ) -> Evaluation {
    guard primerOn else {
      return Evaluation(light: .off, dot: nil, badge: "Off", targetRows: [])
    }
    if case .unreadable = state {
      return Evaluation(light: .failed, dot: .failed, badge: "State unreadable", targetRows: [])
    }
    if case .unreadable = config {
      return Evaluation(light: .failed, dot: .failed, badge: "State unreadable", targetRows: [])
    }
    let enabled = enabledDescriptors(config: config)
    guard !enabled.isEmpty else {
      return Evaluation(light: .off, dot: nil, badge: "Off", targetRows: [])
    }
    guard case .loaded(let snapshot) = state else {
      return Evaluation(light: .attention, dot: .attention, badge: "No state yet", targetRows: [])
    }
    return aggregate(enabled: enabled, snapshot: snapshot, now: now)
  }

  private static func enabledDescriptors(
    config: StateLoad<PrimerConfigSnapshot>
  ) -> [TargetDescriptor] {
    if case .loaded(let cfg) = config {
      return PrimerTargets.all.filter { cfg.isEnabled($0.id) }
    }
    return PrimerTargets.all.filter { $0.id == PrimerTargets.claude }
  }

  private static func aggregate(
    enabled: [TargetDescriptor],
    snapshot: PrimerStateSnapshot,
    now: Date
  ) -> Evaluation {
    let evaluations = enabled.map { descriptor in
      let targetState = snapshot.targets[descriptor.id] ?? .empty
      return evaluateTarget(descriptor, state: targetState, now: now)
    }
    let rows = evaluations.map { eval in
      TargetRow(
        id: eval.descriptor.id,
        label: eval.descriptor.statusLabel,
        value: eval.rowValue,
        warn: eval.warn,
        light: eval.light)
    }
    if let failed = evaluations.first(where: { $0.light == .failed }) {
      let badge =
        evaluations.count == 1
        ? failed.badge
        : "\(failed.descriptor.statusLabel): \(failed.badge)"
      return Evaluation(light: .failed, dot: .failed, badge: badge, targetRows: rows)
    }
    if let attention = evaluations.first(where: { $0.light == .attention }) {
      let badge =
        evaluations.count == 1
        ? attention.badge
        : "\(attention.descriptor.statusLabel): \(attention.badge)"
      return Evaluation(light: .attention, dot: .attention, badge: badge, targetRows: rows)
    }
    let badge = aggregateGoodBadge(evaluations)
    return Evaluation(light: .good, dot: nil, badge: badge, targetRows: rows)
  }

  private static func aggregateGoodBadge(_ evaluations: [TargetEvaluation]) -> String {
    if evaluations.count == 1 {
      return evaluations[0].badge
    }
    if let soonest = evaluations.compactMap(\.openRemaining).min() {
      return "Open · \(formatRemaining(soonest))"
    }
    if evaluations.contains(where: \.weeklyGuarded) {
      return "Weekly paused"
    }
    return "Waiting"
  }

  private static func evaluateTarget(
    _ descriptor: TargetDescriptor,
    state: TargetStateSnapshot,
    now: Date
  ) -> TargetEvaluation {
    if state.lastOutcome == signedOutOutcome {
      return TargetEvaluation(
        descriptor: descriptor, light: .attention, badge: "Paused (signed out)",
        rowValue: "Paused (signed out)", warn: true, openRemaining: nil, weeklyGuarded: false)
    }
    if state.lastOutcome == weeklyGuardedOutcome {
      let rowValue: String
      if let weekly = state.weeklyRemaining {
        rowValue = "Weekly paused · wk \(formatPercent(weekly))%"
      } else {
        rowValue = "Weekly paused"
      }
      return TargetEvaluation(
        descriptor: descriptor, light: .good, badge: "Weekly paused",
        rowValue: rowValue, warn: false, openRemaining: nil, weeklyGuarded: true)
    }
    if state.consecutiveFailures >= failedThreshold {
      let text = "Failing (\(state.consecutiveFailures))"
      return TargetEvaluation(
        descriptor: descriptor, light: .failed, badge: text,
        rowValue: text, warn: true, openRemaining: nil, weeklyGuarded: false)
    }
    if state.consecutiveFailures >= 1 {
      let noun = state.consecutiveFailures == 1 ? "failure" : "failures"
      let text = "\(state.consecutiveFailures) \(noun)"
      return TargetEvaluation(
        descriptor: descriptor, light: .attention, badge: text,
        rowValue: text, warn: true, openRemaining: nil, weeklyGuarded: false)
    }
    if let end = state.windowEndsAt, now < end {
      let remaining = end.timeIntervalSince(now)
      let base = "Open · \(formatRemaining(remaining))"
      let suffix = quotaSuffix(
        fiveHour: state.fiveHourRemaining, weekly: state.weeklyRemaining)
      return TargetEvaluation(
        descriptor: descriptor, light: .good, badge: base,
        rowValue: base + suffix, warn: false, openRemaining: remaining, weeklyGuarded: false)
    }
    return TargetEvaluation(
      descriptor: descriptor, light: .good, badge: "Waiting",
      rowValue: "Waiting", warn: false, openRemaining: nil, weeklyGuarded: false)
  }

  private static func quotaSuffix(fiveHour: Double?, weekly: Double?) -> String {
    switch (fiveHour, weekly) {
    case (let five?, let weeklyVal?):
      return " · \(formatPercent(five))% (wk \(formatPercent(weeklyVal))%)"
    case (let five?, nil):
      return " · \(formatPercent(five))%"
    case (nil, let weeklyVal?):
      return " · wk \(formatPercent(weeklyVal))%"
    case (nil, nil):
      return ""
    }
  }

  private static func formatPercent(_ fraction: Double) -> Int {
    Int((fraction * percentScale).rounded())
  }

  private static func buildTargetToggles(
    config: StateLoad<PrimerConfigSnapshot>
  ) -> [TargetToggle] {
    PrimerTargets.all.map { descriptor in
      let enabled: Bool
      if case .loaded(let cfg) = config {
        enabled = cfg.isEnabled(descriptor.id)
      } else {
        enabled = false
      }
      return TargetToggle(id: descriptor.id, label: descriptor.settingsLabel, enabled: enabled)
    }
  }

  private static func scheduleLine(
    config: StateLoad<PrimerConfigSnapshot>, now: Date, calendar: Calendar
  ) -> StatusLine {
    switch config {
    case .unreadable:
      return StatusLine(label: "Schedule", value: "Unreadable", warn: true)
    case .missing:
      return StatusLine(label: "Schedule", value: "Not configured")
    case .loaded(let cfg):
      if let start = cfg.start, now < start {
        let clock = StatusTime.text(start, now: now, calendar: calendar)
        return StatusLine(label: "Schedule", value: "Starts \(clock) · every \(cfg.pollMinutes)m")
      }
      return StatusLine(label: "Schedule", value: "Every \(cfg.pollMinutes)m")
    }
  }
}
