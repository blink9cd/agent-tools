import Foundation

/// Validation or encoding error for `ConfigDraft`.
public struct ConfigDraftProblem: Error, Equatable, Sendable {
  /// Human-readable error message.
  public let text: String

  /// Create a config draft problem with `text`.
  public init(text: String) {
    self.text = text
  }
}

/// Editable form state for one priming target in the in-app Settings editor.
public struct TargetDraft: Equatable, Sendable, Identifiable {
  /// Stable target identifier (`"claude"`, `"agy_gemini"`, `"agy_3p"`).
  public let id: String
  /// Display label shown in the editor section header.
  public let label: String
  /// Whether the primer sends pings to this target.
  public var enabled: Bool
  /// Whether this target's usage is read and shown.
  public var showUsage: Bool
  /// Model identifier passed to the target CLI.
  public var model: String
  /// Prompt text sent on priming pings.
  public var prompt: String
  /// Weekly quota floor entered as a percentage in `[0, 100)`.
  public var weeklyFloorPercentText: String
  /// Optional explicit CLI binary path (empty means auto-detect or unset).
  public var binaryPath: String

  /// Construct a target draft directly.
  public init(
    id: String,
    label: String,
    enabled: Bool,
    showUsage: Bool,
    model: String,
    prompt: String,
    weeklyFloorPercentText: String,
    binaryPath: String = ""
  ) {
    self.id = id
    self.label = label
    self.enabled = enabled
    self.showUsage = showUsage
    self.model = model
    self.prompt = prompt
    self.weeklyFloorPercentText = weeklyFloorPercentText
    self.binaryPath = binaryPath
  }
}

/// Editable form state for `config.json` in the in-app Settings editor.
public struct ConfigDraft: Equatable, Sendable {
  /// Valid polling intervals in minutes (every positive divisor of 60).
  public static let pollMinuteChoices: [Int] = [1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30, 60]
  /// Minimum number of whitespace-separated words required in a ping prompt.
  private static let minPromptWords = 2
  /// Percentage scale converting a `[0.0, 1.0)` fraction to `[0, 100)`.
  private static let percentScale: Double = 100

  /// Polling interval in minutes.
  public var pollMinutes: Int
  /// Optional ISO 8601 earliest-start timestamp (empty clears `start`).
  public var startText: String
  /// Per-target editable fields in canonical display order.
  public var targets: [TargetDraft]

  /// Construct a config draft directly.
  public init(pollMinutes: Int, startText: String, targets: [TargetDraft]) {
    self.pollMinutes = pollMinutes
    self.startText = startText
    self.targets = targets
  }

  /// Clean default draft used when `config.json` is missing or unreadable.
  public static func defaults(names: [String: String] = [:]) -> ConfigDraft {
    let targets = PrimerTargets.all.map { descriptor in
      TargetDraft(
        id: descriptor.id,
        label: names[descriptor.id] ?? descriptor.displayName,
        enabled: descriptor.id == PrimerTargets.claude,
        showUsage: descriptor.id == PrimerTargets.claude,
        model: descriptor.defaultModel,
        prompt: PrimerTargets.defaultPrompt,
        weeklyFloorPercentText: "0",
        binaryPath: "")
    }
    return ConfigDraft(pollMinutes: 5, startText: "", targets: targets)
  }

  /// Initialize a draft from a loaded `PrimerConfigSnapshot`, labeling each target by its
  /// entry in `names`, else by its built-in name.
  public static func from(
    _ snapshot: PrimerConfigSnapshot, names: [String: String] = [:]
  ) -> ConfigDraft {
    let startText: String
    if let start = snapshot.start {
      startText = start.formatted(.iso8601)
    } else {
      startText = ""
    }
    let targets = PrimerTargets.all.map { descriptor -> TargetDraft in
      let cfg = snapshot.targets[descriptor.id]
      let floorFraction = cfg?.weeklyFloor ?? 0.0
      return TargetDraft(
        id: descriptor.id,
        label: names[descriptor.id] ?? descriptor.displayName,
        enabled: cfg?.enabled ?? false,
        showUsage: cfg?.showUsage ?? false,
        model: cfg?.model ?? descriptor.defaultModel,
        prompt: cfg?.prompt ?? PrimerTargets.defaultPrompt,
        weeklyFloorPercentText: formatPercentText(floorFraction),
        binaryPath: cfg?.binaryPath ?? "")
    }
    return ConfigDraft(pollMinutes: snapshot.pollMinutes, startText: startText, targets: targets)
  }

  /// Validate every field in the draft, returning human-readable error strings (empty when valid).
  public func validate() -> [String] {
    var errors: [String] = []
    if !Self.pollMinuteChoices.contains(pollMinutes) {
      errors.append("Poll interval must divide 60 (got \(pollMinutes)).")
    }
    if !trimmedStart.isEmpty && ISOInstant.userInstant(trimmedStart) == nil {
      errors.append(
        "Earliest start must be an ISO 8601 timestamp (local or with timezone), or empty.")
    }
    for target in targets {
      validateTarget(target, into: &errors)
    }
    return errors
  }

  /// Validate the draft and serialize what differs from `baseline`, the draft as it was loaded,
  /// into the JSON payload accepted by `--mode set-config --config-json`; nil when nothing does.
  ///
  /// `set-config` leaves alone every field the payload omits. A field sent unchanged would
  /// overwrite a newer value written since the load, such as a switch flipped in the menu.
  public func encodeChanges(since baseline: ConfigDraft) throws
    -> Result<String?, ConfigDraftProblem>
  {
    if let error = validate().first {
      return .failure(ConfigDraftProblem(text: error))
    }
    let changes = changes(since: baseline)
    guard !changes.isEmpty else { return .success(nil) }
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    return .success(Self.utf8String(try encoder.encode(changes)))
  }

  private var trimmedStart: String {
    startText.trimmingCharacters(in: .whitespacesAndNewlines)
  }

  private func changes(since baseline: ConfigDraft) -> ConfigChanges {
    var changedTargets: [String: TargetChanges] = [:]
    for target in targets {
      let changes = TargetChanges(
        from: baseline.targets.first { $0.id == target.id }, to: target)
      if !changes.isEmpty { changedTargets[target.id] = changes }
    }
    return ConfigChanges(
      pollMinutes: changedValue(from: baseline.pollMinutes, to: pollMinutes),
      start: changedValue(from: baseline.trimmedStart, to: trimmedStart),
      targets: changedTargets.isEmpty ? nil : changedTargets)
  }

  private func validateTarget(_ target: TargetDraft, into errors: inout [String]) {
    let modelTrimmed = target.model.trimmingCharacters(in: .whitespacesAndNewlines)
    if modelTrimmed.isEmpty {
      errors.append("\(target.label): model must not be empty.")
    } else if target.model.hasPrefix("-") {
      errors.append("\(target.label): model must not start with '-'.")
    } else if Self.hasControlChar(target.model) {
      errors.append("\(target.label): model contains an invalid control character.")
    }

    let promptTrimmed = target.prompt.trimmingCharacters(in: .whitespacesAndNewlines)
    if promptTrimmed.isEmpty {
      errors.append("\(target.label): prompt must not be empty.")
    } else if target.prompt.hasPrefix("-") {
      errors.append("\(target.label): prompt must not start with '-'.")
    } else if Self.hasControlChar(target.prompt) {
      errors.append("\(target.label): prompt contains an invalid control character.")
    } else if promptTrimmed.split(whereSeparator: \.isWhitespace).count < Self.minPromptWords {
      errors.append("\(target.label): prompt must contain at least two words.")
    }

    if Self.floorFraction(target.weeklyFloorPercentText) == nil {
      errors.append("\(target.label): weekly floor must be a number in [0, 100).")
    }

    validateBinaryPath(target, into: &errors)
  }

  private func validateBinaryPath(_ target: TargetDraft, into errors: inout [String]) {
    let binaryTrimmed = target.binaryPath.trimmingCharacters(in: .whitespacesAndNewlines)
    if Self.hasControlChar(target.binaryPath) {
      errors.append("\(target.label): CLI path contains an invalid control character.")
    } else if !binaryTrimmed.isEmpty {
      if binaryTrimmed.hasPrefix("-") {
        errors.append("\(target.label): CLI path must not start with '-'.")
      } else if !binaryTrimmed.hasPrefix("/") {
        errors.append("\(target.label): CLI path must be an absolute path.")
      }
    }
  }

  /// The `[0.0, 1.0)` fraction that percentage `text` names, or nil when it names none.
  fileprivate static func floorFraction(_ text: String) -> Double? {
    guard let percent = Double(text.trimmingCharacters(in: .whitespaces)),
      (0..<percentScale).contains(percent)
    else {
      return nil
    }
    return percent / percentScale
  }

  static func utf8String(_ data: Data) -> String {
    String(bytes: data, encoding: .utf8) ?? ""
  }

  /// Reject C0, DEL, and C1 control characters to match `Settings.swift` and `store_fields.py`.
  private static func hasControlChar(_ value: String) -> Bool {
    value.unicodeScalars.contains { $0.properties.generalCategory == .control }
  }

  private static func formatPercentText(_ fraction: Double) -> String {
    let pct = min(99.9, (fraction * percentScale * 10).rounded() / 10)
    if pct.rounded() == pct {
      return String(Int(pct))
    }
    return String(pct)
  }
}

/// `new` when it differs from `old`, else nil, which the encoder leaves out of the payload.
private func changedValue<Value: Equatable>(from old: Value?, to new: Value) -> Value? {
  new == old ? nil : new
}

/// The `--config-json` payload: only the fields that changed.
private struct ConfigChanges: Encodable {
  let pollMinutes: Int?
  /// The new earliest start; empty clears it, which `set-config` treats as it does null.
  let start: String?
  let targets: [String: TargetChanges]?

  /// Whether nothing changed. `set-config` refuses such a payload.
  var isEmpty: Bool { pollMinutes == nil && start == nil && targets == nil }

  private enum CodingKeys: String, CodingKey {
    case start, targets
    case pollMinutes = "poll_minutes"
  }
}

/// One target's changed fields.
private struct TargetChanges: Encodable {
  let enabled: Bool?
  let showUsage: Bool?
  let model: String?
  let prompt: String?
  let weeklyFloor: Double?
  /// `nil` leaves `binary_path` omitted; `.some(nil)` sends JSON `null`; `.some(.some(p))` sets it.
  let binaryPath: String??

  /// What an edit from `old` to `new` changed; everything when there is no `old`.
  init(from old: TargetDraft?, to new: TargetDraft) {
    enabled = changedValue(from: old?.enabled, to: new.enabled)
    showUsage = changedValue(from: old?.showUsage, to: new.showUsage)
    model = changedValue(from: old?.model, to: new.model)
    prompt = changedValue(from: old?.prompt, to: new.prompt)
    // Compared as numbers, so retyping 15 as 15.0 is no change.
    let newFloor = ConfigDraft.floorFraction(new.weeklyFloorPercentText)
    let oldFloor = old.flatMap { ConfigDraft.floorFraction($0.weeklyFloorPercentText) }
    weeklyFloor = newFloor == oldFloor ? nil : newFloor
    let newBin = new.binaryPath.trimmingCharacters(in: .whitespacesAndNewlines)
    let oldBin = old?.binaryPath.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    if old != nil, newBin == oldBin {
      binaryPath = nil
    } else if newBin.isEmpty {
      binaryPath = old == nil ? nil : .some(nil)
    } else {
      binaryPath = .some(.some(newBin))
    }
  }

  var isEmpty: Bool {
    enabled == nil && showUsage == nil && model == nil && prompt == nil && weeklyFloor == nil
      && binaryPath == nil
  }

  private enum CodingKeys: String, CodingKey {
    case enabled, model, prompt
    case showUsage = "show_usage"
    case weeklyFloor = "weekly_floor"
    case binaryPath = "binary_path"
  }

  func encode(to encoder: any Encoder) throws {
    var container = encoder.container(keyedBy: CodingKeys.self)
    try container.encodeIfPresent(enabled, forKey: .enabled)
    try container.encodeIfPresent(showUsage, forKey: .showUsage)
    try container.encodeIfPresent(model, forKey: .model)
    try container.encodeIfPresent(prompt, forKey: .prompt)
    try container.encodeIfPresent(weeklyFloor, forKey: .weeklyFloor)
    if let binaryPath {
      switch binaryPath {
      case .some(let path):
        try container.encode(path, forKey: .binaryPath)
      case .none:
        try container.encodeNil(forKey: .binaryPath)
      }
    }
  }
}
