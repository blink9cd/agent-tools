import Foundation

/// Decoded per-target configuration inside `config.json`.
public struct TargetConfigSnapshot: Equatable, Sendable {
  /// Whether the primer sends pings to this target (`enabled` in the file).
  public let enabled: Bool
  /// Whether this target's usage is read and shown. It never sends a ping.
  public let showUsage: Bool
  /// Resolved path to the target's CLI executable, if either switch has been on.
  public let binaryPath: String?
  /// Model identifier used for priming pings.
  public let model: String
  /// Prompt text sent during priming pings.
  public let prompt: String
  /// Weekly quota floor in `[0.0, 1.0)` below which priming pauses.
  public let weeklyFloor: Double

  /// Construct a target config snapshot directly. With no `showUsage`, usage follows `enabled`,
  /// as in a file written before the two were set apart.
  public init(
    enabled: Bool,
    binaryPath: String?,
    model: String,
    prompt: String,
    weeklyFloor: Double = 0.0,
    showUsage: Bool? = nil
  ) {
    self.enabled = enabled
    self.showUsage = showUsage ?? enabled
    self.binaryPath = binaryPath
    self.model = model
    self.prompt = prompt
    self.weeklyFloor = weeklyFloor
  }
}

/// Decoded contents of `config.json` (schema v2, with v1 flat fallback into `"claude"`).
public struct PrimerConfigSnapshot: Equatable, Sendable {
  /// Maximum bytes read from `config.json` (256 KiB).
  public static let sizeLimit = 256 * 1024
  /// Current schema format version.
  public static let schemaVersion = 2

  /// Normalized schema format version (always `2`).
  public let format: Int
  /// Optional earliest start timestamp before which the primer waits.
  public let start: Date?
  /// Polling interval in minutes.
  public let pollMinutes: Int
  /// Per-target configuration keyed by target ID.
  public let targets: [String: TargetConfigSnapshot]

  /// Construct a config snapshot directly.
  public init(
    start: Date?,
    pollMinutes: Int,
    targets: [String: TargetConfigSnapshot],
    format: Int = schemaVersion
  ) {
    self.format = format
    self.start = start
    self.pollMinutes = pollMinutes
    self.targets = targets
  }

  /// Whether the primer sends pings to `targetID`.
  public func isEnabled(_ targetID: String) -> Bool {
    targets[targetID]?.enabled ?? false
  }

  /// Whether `targetID`'s usage is read and shown.
  public func showsUsage(_ targetID: String) -> Bool {
    targets[targetID]?.showUsage ?? false
  }

  /// IDs of the targets sent pings, in canonical display order.
  public var enabledTargetIDs: [String] {
    PrimerTargets.all.map(\.id).filter { isEnabled($0) }
  }

  /// Decode `read` into a `StateLoad<PrimerConfigSnapshot>`.
  public static func read(_ read: FileRead) -> StateLoad<PrimerConfigSnapshot> {
    switch read {
    case .missing:
      .missing
    case .tooLarge:
      .unreadable("config file too large")
    case .failed(let reason):
      .unreadable("config unreadable: \(reason)")
    case .data(let data):
      decode(data)
    }
  }

  private static func decode(_ data: Data) -> StateLoad<PrimerConfigSnapshot> {
    guard ConfigRules.isPlainText(data), !ConfigRules.hasTrailingComma(data),
      ConfigRules.hasWholeInterval(data),
      let probe = try? JSONDecoder().decode(FormatProbe.self, from: data)
    else {
      return .unreadable("config file malformed")
    }
    if probe.format == nil || probe.format == 1 {
      return decodeV1(data)
    }
    guard probe.format == schemaVersion else {
      return .unreadable("config file malformed")
    }
    return decodeV2(data)
  }

  private static func decodeV1(_ data: Data) -> StateLoad<PrimerConfigSnapshot> {
    guard let raw = try? JSONDecoder().decode(RawPrimerConfigV1.self, from: data),
      ConfigRules.areSafe(raw.model, raw.prompt, raw.claudePath),
      let start = ConfigRules.start(raw.start)
    else {
      return .unreadable("config file malformed")
    }
    var targets: [String: TargetConfigSnapshot] = [:]
    for descriptor in PrimerTargets.all {
      if descriptor.id == PrimerTargets.claude {
        targets[descriptor.id] = TargetConfigSnapshot(
          enabled: true,
          binaryPath: raw.claudePath,
          model: raw.model,
          prompt: raw.prompt,
          weeklyFloor: 0.0)
      } else {
        targets[descriptor.id] = disabledTargetConfig(descriptor, prompt: raw.prompt)
      }
    }
    return .loaded(
      PrimerConfigSnapshot(start: start, pollMinutes: raw.pollMinutes, targets: targets))
  }

  private static func decodeV2(_ data: Data) -> StateLoad<PrimerConfigSnapshot> {
    guard let raw = try? JSONDecoder().decode(RawPrimerConfigV2.self, from: data),
      let start = ConfigRules.start(raw.start)
    else {
      return .unreadable("config file malformed")
    }
    var targets: [String: TargetConfigSnapshot] = [:]
    for (targetID, rawTarget) in raw.targets {
      let floor = rawTarget.weeklyFloor ?? 0.0
      guard PrimerTargets.knownIDs.contains(targetID), floor >= 0.0, floor < 1.0,
        ConfigRules.areSafe(rawTarget.model, rawTarget.prompt, rawTarget.binaryPath)
      else {
        return .unreadable("config file malformed")
      }
      targets[targetID] = TargetConfigSnapshot(
        enabled: rawTarget.enabled,
        binaryPath: rawTarget.binaryPath,
        model: rawTarget.model,
        prompt: rawTarget.prompt,
        weeklyFloor: floor,
        showUsage: rawTarget.showUsage)
    }
    for descriptor in PrimerTargets.all where targets[descriptor.id] == nil {
      targets[descriptor.id] = disabledTargetConfig(
        descriptor, prompt: PrimerTargets.defaultPrompt)
    }
    return .loaded(
      PrimerConfigSnapshot(start: start, pollMinutes: raw.pollMinutes, targets: targets))
  }

  private static func disabledTargetConfig(_ descriptor: TargetDescriptor, prompt: String)
    -> TargetConfigSnapshot
  {
    TargetConfigSnapshot(
      enabled: false,
      binaryPath: nil,
      model: descriptor.defaultModel,
      prompt: prompt,
      weeklyFloor: 0.0)
  }
}

extension StateLoad<PrimerConfigSnapshot> {
  /// Whether `targetID` is sent pings. With no config yet, only Claude is, as the primer's
  /// own defaults have it.
  func sendsPings(_ targetID: String) -> Bool {
    if case .loaded(let config) = self { return config.isEnabled(targetID) }
    return targetID == PrimerTargets.claude
  }

  /// Whether `targetID`'s usage is shown. With no config yet it follows `sendsPings`.
  func showsUsage(_ targetID: String) -> Bool {
    if case .loaded(let config) = self { return config.showsUsage(targetID) }
    return sendsPings(targetID)
  }
}

private struct RawPrimerConfigV1: Decodable {
  let start: String?
  let model: String
  let prompt: String
  let pollMinutes: Int
  let claudePath: String

  private enum CodingKeys: String, CodingKey {
    case start, model, prompt
    case pollMinutes = "poll_minutes"
    case claudePath = "claude_path"
  }
}

private struct RawPrimerConfigV2: Decodable {
  let start: String?
  let pollMinutes: Int
  let targets: [String: RawTargetConfig]

  private enum CodingKeys: String, CodingKey {
    case start, targets
    case pollMinutes = "poll_minutes"
  }
}

private struct RawTargetConfig: Decodable {
  let enabled: Bool
  let binaryPath: String?
  let model: String
  let prompt: String
  let weeklyFloor: Double?
  let showUsage: Bool?

  private enum CodingKeys: String, CodingKey {
    case enabled, model, prompt
    case binaryPath = "binary_path"
    case weeklyFloor = "weekly_floor"
    case showUsage = "show_usage"
  }

  init(from decoder: any Decoder) throws {
    let fields = try decoder.container(keyedBy: CodingKeys.self)
    enabled = try fields.decode(Bool.self, forKey: .enabled)
    binaryPath = try fields.decodeIfPresent(String.self, forKey: .binaryPath)
    model = try fields.decode(String.self, forKey: .model)
    prompt = try fields.decode(String.self, forKey: .prompt)
    weeklyFloor = try fields.decodeIfPresent(Double.self, forKey: .weeklyFloor)
    // Only a file from before the two settings were set apart may leave it out: the primer
    // refuses a null.
    showUsage =
      fields.contains(.showUsage) ? try fields.decode(Bool.self, forKey: .showUsage) : nil
  }
}
