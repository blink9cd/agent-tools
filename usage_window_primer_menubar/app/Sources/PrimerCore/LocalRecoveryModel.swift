import Foundation

/// Pure payload and filename helpers for in-app recovery when Python or `settings.json`
/// is unavailable.
public enum LocalRecoveryModel {
  /// Format a dated backup filename matching `state_aside.py`
  /// (`<stem>.unreadable-YYYYMMDDTHHMMSSZ[-N].json`).
  public static func asideFilename(stem: String, now: Date, attempt: Int = 1) -> String {
    let formatter = DateFormatter()
    formatter.calendar = Calendar(identifier: .gregorian)
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.timeZone = TimeZone(secondsFromGMT: 0)
    formatter.dateFormat = "yyyyMMdd'T'HHmmss'Z'"
    let stamp = formatter.string(from: now)
    let suffix = attempt > 1 ? "-\(attempt)" : ""
    return "\(stem).unreadable-\(stamp)\(suffix).json"
  }

  /// Build schema v2 default `config.json` bytes with every target's pings and usage disabled,
  /// matching `state_aside.py._defaults()`.
  public static func defaultConfigData() throws -> Data {
    var targets: [String: DefaultTargetPayload] = [:]
    for descriptor in PrimerTargets.all {
      targets[descriptor.id] = DefaultTargetPayload(
        enabled: false,
        binaryPath: nil,
        model: descriptor.defaultModel,
        prompt: PrimerTargets.defaultPrompt,
        weeklyFloor: 0.0,
        showUsage: false)
    }
    let payload = DefaultConfigPayload(
      format: PrimerConfigSnapshot.schemaVersion,
      pollMinutes: 5,
      start: nil,
      targets: targets)
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
    var data = try encoder.encode(payload)
    data.append(0x0A)
    return data
  }
}

private struct DefaultConfigPayload: Encodable {
  let format: Int
  let pollMinutes: Int
  let start: String?
  let targets: [String: DefaultTargetPayload]

  private enum CodingKeys: String, CodingKey {
    case format, start, targets
    case pollMinutes = "poll_minutes"
  }
}

private struct DefaultTargetPayload: Encodable {
  let enabled: Bool
  let binaryPath: String?
  let model: String
  let prompt: String
  let weeklyFloor: Double
  let showUsage: Bool

  private enum CodingKeys: String, CodingKey {
    case enabled, model, prompt
    case binaryPath = "binary_path"
    case weeklyFloor = "weekly_floor"
    case showUsage = "show_usage"
  }

  func encode(to encoder: any Encoder) throws {
    var container = encoder.container(keyedBy: CodingKeys.self)
    try container.encode(enabled, forKey: .enabled)
    try container.encodeNil(forKey: .binaryPath)
    try container.encode(model, forKey: .model)
    try container.encode(prompt, forKey: .prompt)
    try container.encode(weeklyFloor, forKey: .weeklyFloor)
    try container.encode(showUsage, forKey: .showUsage)
  }
}
