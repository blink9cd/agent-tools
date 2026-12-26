import Foundation

/// How a target's last usage read went, as `state.json` records it.
public enum UsageStatus: String, Equatable, Sendable {
  /// The read worked, and its limits are current.
  case good = "ok"
  /// The target's CLI is signed out, so it has no usage to report.
  case signedOut = "signed_out"
  /// The read failed. Any limits kept are from an earlier read.
  case failed
  /// The CLI was too slow to answer. Any limits kept are from an earlier read.
  case timedOut = "timed_out"
}

/// Which quota a usage limit measures, as `state.json` names it.
public enum UsageLimitKind: String, Equatable, Sendable {
  /// The rolling 5-hour window.
  case fiveHour = "five_hour"
  /// The weekly quota across all models.
  case weekly
  /// A weekly quota for one model or surface.
  case weeklyScoped = "weekly_scoped"

  /// The row label used when the file gives none.
  var defaultLabel: String {
    switch self {
    case .fiveHour: "5-hour"
    case .weekly: "Weekly"
    case .weeklyScoped: "Weekly (other)"
    }
  }
}

/// One quota's remaining share and when it resets.
public struct UsageLimit: Equatable, Sendable {
  /// Which quota this is.
  public let kind: UsageLimitKind
  /// The quota's row label, for example `Weekly`.
  public let label: String
  /// The fraction of the quota left, `0.0...1.0`.
  public let remaining: Double
  /// When the quota resets, if reported.
  public let resetsAt: Date?

  /// Construct a usage limit directly.
  public init(kind: UsageLimitKind, label: String, remaining: Double, resetsAt: Date?) {
    self.kind = kind
    self.label = label
    self.remaining = remaining
    self.resetsAt = resetsAt
  }
}

/// A target's `usage` object in `state.json`: its last usage read, which sends no ping.
public struct UsageSnapshot: Equatable, Sendable {
  /// The most limits kept, matching what the writer promises, so a bad file cannot fill the menu.
  public static let maxLimits = 8

  /// How the last read went.
  public let status: UsageStatus
  /// When the last read was tried, whatever its result.
  public let checkedAt: Date?
  /// When a read last worked; `limits` come from that read.
  public let readAt: Date?
  /// The name to show for the target, or nil for its built-in one.
  public let displayName: String?
  /// The quotas in display order: 5-hour, weekly, then the scoped weekly ones.
  public let limits: [UsageLimit]
  /// When the current run of slow reads began, or nil when the last one was not slow.
  public let slowSince: Date?
  /// Where the hour a slow read may last is counted from, after a gap in checking.
  public internal(set) var slowCountedFrom: Date?

  /// Construct a usage snapshot directly.
  public init(
    status: UsageStatus, checkedAt: Date?, readAt: Date?, displayName: String?,
    limits: [UsageLimit], slowSince: Date? = nil, slowCountedFrom: Date? = nil
  ) {
    self.status = status
    self.checkedAt = checkedAt
    self.readAt = readAt
    self.displayName = displayName
    self.limits = limits
    self.slowSince = slowSince
    self.slowCountedFrom = slowCountedFrom
  }
}

extension TargetDescriptor {
  /// The target's name for a heading or a switch: the one its last usage read gave, else the
  /// built-in one.
  func name(in state: StateLoad<PrimerStateSnapshot>) -> String {
    state.target(id).usage?.displayName ?? displayName
  }
}

/// The `usage` object as written, before its times and fractions are checked. Every field may
/// be absent; one of the wrong type fails the file, as elsewhere in it.
struct RawUsage: Decodable {
  let status: String?
  let checkedAt: String?
  let readAt: String?
  let displayName: String?
  let limits: [RawUsageLimit]?
  let slowSince: String?
  let slowCountedFrom: String?

  private enum CodingKeys: String, CodingKey {
    case status, limits
    case checkedAt = "checked_at"
    case readAt = "read_at"
    case displayName = "display_name"
    case slowSince = "slow_since"
    case slowCountedFrom = "slow_counted_from"
  }
}

/// One entry of the `limits` list as written.
struct RawUsageLimit: Decodable {
  let kind: String?
  let label: String?
  let remaining: Double?
  let resetsAt: String?

  private enum CodingKeys: String, CodingKey {
    case kind, label, remaining
    case resetsAt = "resets_at"
  }
}

/// Parse an optional `usage` object strictly matching `usage_record.py`:
/// `.some(nil)` when absent (`null`), `nil` when any required field or constraint is invalid.
func parseOptionalUsage(_ raw: RawUsage?) -> UsageSnapshot?? {
  guard let raw else { return .some(nil) }
  guard let status = raw.status,
    let rawCheckedAt = raw.checkedAt,
    let checkedAt = ISOInstant.instant(rawCheckedAt),
    ISOInstant.supportedRange.contains(checkedAt),
    let readAt = parseOptionalDate(raw.readAt),
    let rawLimits = raw.limits,
    let limits = parseUsageLimits(rawLimits),
    let slowSince = parseOptionalDate(raw.slowSince),
    let slowCountedFrom = parseOptionalDate(raw.slowCountedFrom)
  else {
    return nil
  }
  if let name = raw.displayName, !isValidUsageLabel(name) {
    return nil
  }
  return UsageSnapshot(
    // A status from a later writer is no reading this build can vouch for.
    status: UsageStatus(rawValue: status) ?? .failed,
    checkedAt: checkedAt,
    readAt: readAt,
    displayName: raw.displayName,
    limits: limits,
    slowSince: slowSince,
    slowCountedFrom: slowCountedFrom)
}

/// Validate all limits against `usage_record.py`: at most `maxLimits`, known kind, finite
/// fraction in `0.0...1.0`, valid non-empty label, and valid optional `resets_at`.
private func parseUsageLimits(_ raw: [RawUsageLimit]) -> [UsageLimit]? {
  guard raw.count <= UsageSnapshot.maxLimits else { return nil }
  var limits: [UsageLimit] = []
  for entry in raw {
    guard let kind = entry.kind.flatMap(UsageLimitKind.init(rawValue:)),
      let remaining = entry.remaining,
      isValidQuotaFraction(remaining),
      let label = entry.label,
      isValidUsageLabel(label),
      let resetsAt = parseOptionalDate(entry.resetsAt)
    else {
      return nil
    }
    limits.append(
      UsageLimit(kind: kind, label: label, remaining: remaining, resetsAt: resetsAt))
  }
  return limits
}

/// Whether `text` matches `usage_record.py`'s `_require_label` contract: non-empty, at most
/// 40 characters, printable scalars only, trimmed, and single ASCII spaces between words.
private func isValidUsageLabel(_ text: String) -> Bool {
  guard !text.isEmpty, text.unicodeScalars.count <= 40 else { return false }
  let hasUnsafe = text.unicodeScalars.contains { scalar in
    switch scalar.properties.generalCategory {
    case .control, .format, .surrogate, .lineSeparator, .paragraphSeparator, .privateUse,
      .unassigned:
      true
    default:
      false
    }
  }
  guard !hasUnsafe else { return false }
  guard text.first != " ", text.last != " ", !text.contains("  ") else { return false }
  return text.unicodeScalars.allSatisfy { !$0.properties.isWhitespace || $0 == " " }
}

/// Parse an optional ISO 8601 string into absent, valid, or failed (`nil`).
func parseOptionalDate(_ text: String?) -> Date?? {
  guard let text else { return .some(nil) }
  guard let date = ISOInstant.instant(text),
    ISOInstant.supportedRange.contains(date)
  else {
    return nil
  }
  return .some(date)
}

/// Return whether an optional quota fraction is nil or a finite value in `0.0...1.0`.
func isValidQuotaFraction(_ value: Double?) -> Bool {
  guard let value else { return true }
  return value.isFinite && value >= 0.0 && value <= 1.0
}
