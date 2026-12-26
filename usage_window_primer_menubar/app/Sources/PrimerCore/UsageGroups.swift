import Foundation

/// One row of a usage group, in three columns.
public struct UsageRow: Equatable, Sendable {
  /// The first column: what the row is about.
  public let label: String
  /// The second column. With no `reset` it may use that column's width too.
  public let value: String
  /// The third column: when the quota resets, if known and still ahead.
  public let reset: String?
  /// Whether to draw `value` in warning orange.
  public let warn: Bool

  /// A row of `label`, `value`, and an optional `reset`.
  public init(label: String, value: String, reset: String? = nil, warn: Bool = false) {
    self.label = label
    self.value = value
    self.reset = reset
    self.warn = warn
  }
}

extension UsageRow {
  /// Multiplier turning a `0.0...1.0` fraction into a percentage.
  private static let percentScale: Double = 100

  /// `fraction` as a whole percentage.
  static func percent(_ fraction: Double) -> Int {
    Int((fraction * percentScale).rounded())
  }
}

/// One target's group in the menu's STATUS section.
public struct UsageGroup: Equatable, Sendable {
  /// Stable target identifier.
  public let id: String
  /// The group's heading, in its natural case.
  public let name: String
  /// The group's rows, never empty.
  public let rows: [UsageRow]
}

extension UsageGroup {
  /// The group for every target with something to show, in canonical order: its usage when that
  /// is shown, plus ping diagnostics whenever pings are on and either unhealthy, quietly slow,
  /// or shown as the target's only STATUS row because `show_usage` is off.
  /// The `Pings` row of a target in `quiet`, which is acknowledged, carries no warning color.
  static func build(
    config: StateLoad<PrimerConfigSnapshot>, state: StateLoad<PrimerStateSnapshot>, now: Date,
    calendar: Calendar, quiet: Set<String> = []
  ) -> [UsageGroup] {
    PrimerTargets.all.compactMap { descriptor in
      let target = state.target(descriptor.id)
      let showsUsage = config.showsUsage(descriptor.id)
      var rows: [UsageRow] = []
      if showsUsage {
        rows += usageRows(target.usage, now: now, calendar: calendar)
      }
      if config.sendsPings(descriptor.id) {
        let judged = PingHealth.judge(target, now: now)
        if let row = judged.row {
          let warn = row.warn && !quiet.contains(descriptor.id)
          rows.append(UsageRow(label: row.label, value: row.value, reset: row.reset, warn: warn))
        } else if judged.isSlowSoFar {
          let value =
            showsUsage
            ? "Slow (\(target.consecutiveFailures))"
            : "\(judged.badge) · slow (\(target.consecutiveFailures))"
          rows.append(UsageRow(label: PingHealth.rowLabel, value: value, warn: false))
        } else if !showsUsage {
          rows.append(UsageRow(label: PingHealth.rowLabel, value: judged.badge, warn: false))
        }
      }
      guard !rows.isEmpty else { return nil }
      return UsageGroup(id: descriptor.id, name: descriptor.name(in: state), rows: rows)
    }
  }

  /// The row saying why there are no limits to show. Its label tells it from a `Pings` row.
  private static func noLimitsRow(_ reason: String, warn: Bool = false) -> UsageRow {
    UsageRow(label: "Usage", value: reason, warn: warn)
  }

  /// The rows for one target's last usage read, or for none yet.
  private static func usageRows(
    _ usage: UsageSnapshot?, now: Date, calendar: Calendar
  ) -> [UsageRow] {
    guard let usage else { return [noLimitsRow("Waiting for first reading")] }
    switch usage.status {
    case .signedOut:
      return [noLimitsRow("Signed out", warn: true)]
    case .good:
      guard !usage.limits.isEmpty else { return [noLimitsRow("No limits reported")] }
      return limitRows(usage.limits, now: now, calendar: calendar)
    case .failed:
      return earlierRows(usage, now: now, calendar: calendar)
        ?? [noLimitsRow("Couldn't read", warn: true)]
    case .timedOut:
      let overdue = SlowRule.isOverdue(
        since: usage.readAt ?? usage.slowSince, countedFrom: usage.slowCountedFrom, now: now)
      return earlierRows(usage, warn: overdue, now: now, calendar: calendar)
        ?? [noLimitsRow("Slow to answer", warn: overdue)]
    }
  }

  /// The limits an earlier read left and that read's age, or nil when there are none. Limits
  /// with no read time have no age to show, so they cannot pass for earlier ones.
  private static func earlierRows(
    _ usage: UsageSnapshot, warn: Bool = true, now: Date, calendar: Calendar
  ) -> [UsageRow]? {
    guard let readAt = usage.readAt, !usage.limits.isEmpty else { return nil }
    let age = UsageTime.age(of: readAt, now: now)
    return limitRows(usage.limits, now: now, calendar: calendar)
      + [UsageRow(label: "Last read", value: age, warn: warn)]
  }

  /// One row per limit, led by a `not reported` one when there is no 5-hour limit: its absence
  /// says nothing about the window, so it must not read as closed or empty.
  private static func limitRows(
    _ limits: [UsageLimit], now: Date, calendar: Calendar
  ) -> [UsageRow] {
    let rows = limits.map { limit in
      UsageRow(
        label: limit.label, value: "\(UsageRow.percent(limit.remaining))% left",
        reset: UsageTime.resetText(limit.resetsAt, now: now, calendar: calendar))
    }
    if limits.contains(where: { $0.kind == .fiveHour }) { return rows }
    return [UsageRow(label: UsageLimitKind.fiveHour.defaultLabel, value: "not reported")] + rows
  }
}
