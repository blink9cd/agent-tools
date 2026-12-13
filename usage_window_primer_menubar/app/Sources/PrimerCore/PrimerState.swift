import Foundation

/// Canonical target identifiers and display labels in display order.
public struct TargetDescriptor: Equatable, Sendable {
  /// Stable target identifier used in `config.json`, `state.json`, and CLI `--target`.
  public let id: String
  /// Short label shown in the compact menu status rows.
  public let statusLabel: String
  /// Full label shown in the Settings toggle list.
  public let settingsLabel: String
  /// Default model name when synthesizing a disabled target config.
  public let defaultModel: String

  /// Create a target descriptor.
  public init(id: String, statusLabel: String, settingsLabel: String, defaultModel: String) {
    self.id = id
    self.statusLabel = statusLabel
    self.settingsLabel = settingsLabel
    self.defaultModel = defaultModel
  }
}

/// Ordered catalog of supported priming targets.
public enum PrimerTargets {
  /// Target ID for Claude CLI.
  public static let claude = "claude"
  /// Target ID for Antigravity Gemini (5h).
  public static let agyGemini = "agy_gemini"
  /// Target ID for Antigravity 3P (5h).
  public static let agy3P = "agy_3p"

  /// All supported targets in canonical display order.
  public static let all: [TargetDescriptor] = [
    TargetDescriptor(
      id: claude, statusLabel: "Claude", settingsLabel: "Claude CLI", defaultModel: "haiku"),
    TargetDescriptor(
      id: agyGemini, statusLabel: "Gemini 5h", settingsLabel: "Antigravity Gemini (5h)",
      defaultModel: "gemini-4-hydrogen-low"),
    TargetDescriptor(
      id: agy3P, statusLabel: "3P 5h", settingsLabel: "Antigravity 3P (5h)",
      defaultModel: "claude-sonnet-5-5-low"),
  ]

  /// Set of known target identifiers.
  public static let knownIDs: Set<String> = Set(all.map(\.id))

  /// Default prompt used when synthesizing a disabled target config.
  static let defaultPrompt = "Reply with the single word: ok"
}

/// Outcome of reading an optional JSON state or config file from disk.
public enum StateLoad<Value: Equatable & Sendable>: Equatable, Sendable {
  /// The file existed and decoded cleanly.
  case loaded(Value)
  /// The file does not exist yet.
  case missing
  /// The file exists but is oversized, unreadable, or malformed.
  case unreadable(String)
}

/// Parser for ISO 8601 UTC timestamps written by Python's `datetime.isoformat()`.
public enum ISOInstant {
  /// ISO 8601 style accepting fractional seconds.
  private static let fractional = Date.ISO8601FormatStyle(includingFractionalSeconds: true)

  /// Parse `text` as an ISO 8601 timestamp with timezone offset, with or without fractional
  /// seconds, returning nil if invalid.
  public static func instant(_ text: String) -> Date? {
    (try? Date(text, strategy: fractional)) ?? (try? Date(text, strategy: .iso8601))
  }
}

/// Decoded per-target state inside `state.json`.
public struct TargetStateSnapshot: Equatable, Sendable {
  /// Empty state before any tick has run for this target.
  public static let empty = TargetStateSnapshot()

  /// When the current usage window ends, if known.
  public let windowEndsAt: Date?
  /// How `windowEndsAt` was determined (for example `"server"`, `"estimated"`, or `"manual"`).
  public let windowEndSource: String?
  /// Timestamp of the last successful ping, if any.
  public let lastPingAt: Date?
  /// Timestamp of the most recent ping or quota attempt regardless of outcome, if recorded.
  public let lastAttemptAt: Date?
  /// Outcome string of the last attempt (for example `"ok"`, `"signed_out"`, `"weekly_guarded"`).
  public let lastOutcome: String?
  /// Number of consecutive failed attempts.
  public let consecutiveFailures: Int
  /// When the current signed-out pause began, if signed out.
  public let signedOutSince: Date?
  /// Fraction of 5-hour quota remaining (`0.0...1.0`), if reported by the target.
  public let fiveHourRemaining: Double?
  /// Fraction of weekly quota remaining (`0.0...1.0`), if reported by the target.
  public let weeklyRemaining: Double?
  /// When the weekly quota resets, if reported by the target.
  public let weeklyResetsAt: Date?

  /// Construct a target state snapshot directly.
  public init(
    windowEndsAt: Date? = nil,
    windowEndSource: String? = nil,
    lastPingAt: Date? = nil,
    lastAttemptAt: Date? = nil,
    lastOutcome: String? = nil,
    consecutiveFailures: Int = 0,
    signedOutSince: Date? = nil,
    fiveHourRemaining: Double? = nil,
    weeklyRemaining: Double? = nil,
    weeklyResetsAt: Date? = nil
  ) {
    self.windowEndsAt = windowEndsAt
    self.windowEndSource = windowEndSource
    self.lastPingAt = lastPingAt
    self.lastAttemptAt = lastAttemptAt
    self.lastOutcome = lastOutcome
    self.consecutiveFailures = consecutiveFailures
    self.signedOutSince = signedOutSince
    self.fiveHourRemaining = fiveHourRemaining
    self.weeklyRemaining = weeklyRemaining
    self.weeklyResetsAt = weeklyResetsAt
  }
}

/// Decoded contents of `state.json` (schema v2, with v1 flat fallback into `"claude"`).
public struct PrimerStateSnapshot: Equatable, Sendable {
  /// Maximum bytes read from `state.json` (256 KiB).
  public static let sizeLimit = 256 * 1024
  /// Current schema format version.
  public static let schemaVersion = 2

  /// Normalized schema format version (always `2`).
  public let format: Int
  /// Per-target state keyed by target ID.
  public let targets: [String: TargetStateSnapshot]

  /// Construct a state snapshot directly.
  public init(targets: [String: TargetStateSnapshot], format: Int = schemaVersion) {
    self.format = format
    self.targets = targets
  }

  /// Decode `read` into a `StateLoad<PrimerStateSnapshot>`.
  public static func read(_ read: FileRead) -> StateLoad<PrimerStateSnapshot> {
    switch read {
    case .missing:
      .missing
    case .tooLarge:
      .unreadable("state file too large")
    case .failed(let reason):
      .unreadable("state unreadable: \(reason)")
    case .data(let data):
      decode(data)
    }
  }

  private static func decode(_ data: Data) -> StateLoad<PrimerStateSnapshot> {
    guard let probe = try? JSONDecoder().decode(FormatProbe.self, from: data) else {
      return .unreadable("state file malformed")
    }
    if probe.format == nil || probe.format == 1 {
      return decodeV1(data)
    }
    guard probe.format == schemaVersion else {
      return .unreadable("state file malformed")
    }
    return decodeV2(data)
  }

  private static func decodeV1(_ data: Data) -> StateLoad<PrimerStateSnapshot> {
    guard let raw = try? JSONDecoder().decode(RawTargetState.self, from: data),
      let claudeState = parseTargetState(raw)
    else {
      return .unreadable("state file malformed")
    }
    var targets: [String: TargetStateSnapshot] = [:]
    for descriptor in PrimerTargets.all {
      targets[descriptor.id] = descriptor.id == PrimerTargets.claude ? claudeState : .empty
    }
    return .loaded(PrimerStateSnapshot(targets: targets))
  }

  private static func decodeV2(_ data: Data) -> StateLoad<PrimerStateSnapshot> {
    guard let raw = try? JSONDecoder().decode(RawPrimerStateV2.self, from: data) else {
      return .unreadable("state file malformed")
    }
    var targets: [String: TargetStateSnapshot] = [:]
    for (targetID, rawTarget) in raw.targets {
      guard PrimerTargets.knownIDs.contains(targetID),
        let parsed = parseTargetState(rawTarget)
      else {
        return .unreadable("state file malformed")
      }
      targets[targetID] = parsed
    }
    for descriptor in PrimerTargets.all where targets[descriptor.id] == nil {
      targets[descriptor.id] = .empty
    }
    return .loaded(PrimerStateSnapshot(targets: targets))
  }

  private static func parseTargetState(_ raw: RawTargetState) -> TargetStateSnapshot? {
    guard raw.consecutiveFailures >= 0,
      isValidQuotaFraction(raw.fiveHourRemaining),
      isValidQuotaFraction(raw.weeklyRemaining),
      let windowEndsAt = parseOptionalDate(raw.windowEndsAt),
      let lastPingAt = parseOptionalDate(raw.lastPingAt),
      let lastAttemptAt = parseOptionalDate(raw.lastAttemptAt),
      let signedOutSince = parseOptionalDate(raw.signedOutSince),
      let weeklyResetsAt = parseOptionalDate(raw.weeklyResetsAt)
    else {
      return nil
    }
    return TargetStateSnapshot(
      windowEndsAt: windowEndsAt,
      windowEndSource: raw.windowEndSource,
      lastPingAt: lastPingAt,
      lastAttemptAt: lastAttemptAt,
      lastOutcome: raw.lastOutcome,
      consecutiveFailures: raw.consecutiveFailures,
      signedOutSince: signedOutSince,
      fiveHourRemaining: raw.fiveHourRemaining,
      weeklyRemaining: raw.weeklyRemaining,
      weeklyResetsAt: weeklyResetsAt)
  }
}

struct FormatProbe: Decodable {
  let format: Int?
}

private struct RawPrimerStateV2: Decodable {
  let targets: [String: RawTargetState]
}

private struct RawTargetState: Decodable {
  let windowEndsAt: String?
  let windowEndSource: String?
  let lastPingAt: String?
  let lastAttemptAt: String?
  let lastOutcome: String?
  let consecutiveFailures: Int
  let signedOutSince: String?
  let fiveHourRemaining: Double?
  let weeklyRemaining: Double?
  let weeklyResetsAt: String?

  private enum CodingKeys: String, CodingKey {
    case windowEndsAt = "window_ends_at"
    case windowEndSource = "window_end_source"
    case lastPingAt = "last_ping_at"
    case lastAttemptAt = "last_attempt_at"
    case lastOutcome = "last_outcome"
    case consecutiveFailures = "consecutive_failures"
    case signedOutSince = "signed_out_since"
    case fiveHourRemaining = "five_hour_remaining"
    case weeklyRemaining = "weekly_remaining"
    case weeklyResetsAt = "weekly_resets_at"
  }
}

/// Parse an optional ISO 8601 string: `.some(nil)` when absent, `.some(date)` when valid,
/// `nil` when a non-nil string fails to parse.
func parseOptionalDate(_ text: String?) -> Date?? {
  guard let text else { return .some(nil) }
  guard let date = ISOInstant.instant(text) else { return nil }
  return .some(date)
}

/// Return whether an optional quota fraction is nil or a finite value in `0.0...1.0`.
func isValidQuotaFraction(_ value: Double?) -> Bool {
  guard let value else { return true }
  return value.isFinite && value >= 0.0 && value <= 1.0
}
