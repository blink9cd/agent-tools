import Foundation

/// Tells a gap in checking, such as a night asleep, apart from a slow answer. Hours in which
/// nothing asked are not slowness, so after a gap the hour `SlowRule` gives starts one check
/// interval before the first late check. The recorded times are kept, for the true age.
///
/// The primer does this when a check runs late (`check_gap.py`). The tray does it for the time
/// between the Mac waking and that check. A schedule that has stopped while the Mac is awake
/// leaves no gap here, so it still turns orange.
enum CheckGap {
  /// How far past its interval a check may start and still be the next one: longer than the
  /// slowest tick, whose end the next one waits for.
  static let lateSlack: TimeInterval = 1800
  /// The primer reads Claude's usage at most this often, however often it checks.
  static let claudeReadInterval: TimeInterval = 900

  /// Where the hour starts when checking could go on at `resumed`, or nil without a gap.
  static func countStart(
    lastCheck: Date?, resumed: Date, interval: TimeInterval
  ) -> Date? {
    guard let lastCheck, resumed.timeIntervalSince(lastCheck) > interval + lateSlack else {
      return nil
    }
    return resumed.addingTimeInterval(-interval)
  }
}

extension PrimerStateSnapshot {
  /// This state with every target's hour counted from after a gap that ended at `awakeSince`,
  /// when the Mac last woke or started. Nil means unknown, and changes nothing.
  func countedAfterGap(awakeSince: Date?, pollMinutes: Int) -> PrimerStateSnapshot {
    guard let awakeSince else { return self }
    let poll = TimeInterval(pollMinutes) * 60
    let counted = targets.map { id, target in
      let isClaude = id == PrimerTargets.claude
      let readInterval = isClaude ? max(poll, CheckGap.claudeReadInterval) : poll
      return (id, target.countedAfterGap(awakeSince, poll: poll, readInterval: readInterval))
    }
    return PrimerStateSnapshot(
      targets: Dictionary(uniqueKeysWithValues: counted), format: format)
  }
}

extension TargetStateSnapshot {
  /// This target with its slow pings and its slow reads each counted from after their own gap.
  fileprivate func countedAfterGap(
    _ resumed: Date, poll: TimeInterval, readInterval: TimeInterval
  ) -> TargetStateSnapshot {
    var target = self
    if let start = CheckGap.countStart(lastCheck: lastAttemptAt, resumed: resumed, interval: poll) {
      target.slowCountedFrom = start
    }
    if let start = CheckGap.countStart(
      lastCheck: usage?.checkedAt, resumed: resumed, interval: readInterval)
    {
      target.usage?.slowCountedFrom = start
    }
    return target
  }
}

extension MenuInput {
  /// This input with its state read as it stands since the Mac last woke.
  func countedAfterGap() -> MenuInput {
    guard case .loaded(let config) = config, case .loaded(let snapshot) = state else {
      return self
    }
    var input = self
    input.state = .loaded(
      snapshot.countedAfterGap(awakeSince: awakeSince, pollMinutes: config.pollMinutes))
    return input
  }
}
