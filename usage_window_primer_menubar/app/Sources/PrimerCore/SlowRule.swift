import Foundation

/// When a slow answer needs a look. A command stopped at its time limit says the machine was
/// busy, not that anything broke, so it stays quiet for an hour. The primer applies the same
/// rule to the same recorded times in `--mode status` and `status.html`.
enum SlowRule {
  /// How long an answer may be missing before its absence is worth a warning.
  static let overdueAfter: TimeInterval = 3600
  /// How far ahead of the clock a recorded time may be. Past any drift, the clock was moved
  /// back, and waiting for it to catch up could hide trouble for days.
  static let futureSlack: TimeInterval = 300

  /// Whether an answer missing since `since` is overdue. The hour runs from `countedFrom` when
  /// that is later: nothing asked before it, as while the Mac slept (`CheckGap`). An answer with
  /// no known start is overdue, and so is one more than `futureSlack` ahead of `now`.
  static func isOverdue(since: Date?, countedFrom: Date?, now: Date) -> Bool {
    guard let since else { return true }
    let age = now.timeIntervalSince(max(since, countedFrom ?? since))
    return age >= overdueAfter || age < -futureSlack
  }
}
