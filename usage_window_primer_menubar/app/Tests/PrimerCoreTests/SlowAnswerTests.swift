import Foundation
import MenubarKitCore
import Testing

@testable import PrimerCore

private let baseNow = Date(timeIntervalSince1970: 1_781_524_800)  // 2026-06-15T12:00:00Z
private let recent = baseNow.addingTimeInterval(-59 * 60)
private let hourAgo = baseNow.addingTimeInterval(-3600)
private let limit = UsageLimit(
  kind: .fiveHour, label: "5-hour", remaining: 0.5, resetsAt: nil)
private let limitRow = UsageRow(label: "5-hour", value: "50% left")

/// Claude's menu for `state`, with its pings and its usage on or off.
private func menu(_ state: TargetStateSnapshot, pings: Bool, shown: Bool) -> Menu {
  let claude = TargetConfigSnapshot(
    enabled: pings, binaryPath: nil, model: "model", prompt: "ok", showUsage: shown)
  return MenuModel.build(
    MenuInput(
      primerOn: true,
      state: .loaded(PrimerStateSnapshot(targets: [PrimerTargets.claude: state])),
      config: .loaded(
        PrimerConfigSnapshot(
          start: nil, pollMinutes: 5, targets: [PrimerTargets.claude: claude])),
      now: baseNow, calendar: Calendar(identifier: .gregorian), version: "1.0.0",
      pingInFlight: false, canRunCommands: true))
}

/// The menu after `failures` timed-out pings in a row, the first at `since`.
private func slowPings(
  _ failures: Int, since: Date?, windowEndsAt: Date? = nil
) -> Menu {
  menu(
    TargetStateSnapshot(
      windowEndsAt: windowEndsAt, lastOutcome: "timed_out", consecutiveFailures: failures,
      slowSince: since),
    pings: true, shown: false)
}

/// The rows of a usage read that timed out.
private func slowUsageRows(
  readAt: Date?, since: Date? = nil, limits: [UsageLimit] = [limit]
) -> [UsageRow] {
  let usage = UsageSnapshot(
    status: .timedOut, checkedAt: baseNow, readAt: readAt, displayName: nil, limits: limits,
    slowSince: since)
  let built = menu(TargetStateSnapshot(usage: usage), pings: false, shown: true)
  #expect(built.light == .good)
  #expect(built.bar == BarState(count: nil, dot: nil))
  return built.usageGroups.flatMap(\.rows)
}

@Test func slowPingsStayQuietForAnHour() {
  let waiting = slowPings(3, since: recent)
  let open = slowPings(3, since: recent, windowEndsAt: baseNow.addingTimeInterval(3600))
  for (built, expected) in [
    (waiting, "Waiting · slow (3)"),
    (open, "Open · 1h · slow (3)"),
  ] {
    #expect(built.usageGroups.flatMap(\.rows) == [UsageRow(label: "Pings", value: expected)])
    #expect(built.light == .good)
    #expect(built.bar == BarState(count: nil, dot: nil))
    #expect(built.healthRows.isEmpty)
  }
  #expect(waiting.badge == "Waiting")
  #expect(open.badge.hasPrefix("Open"))
}

@Test(arguments: [hourAgo, nil])
func slowPingsNeedALookAfterAnHourOrWithNoKnownStart(since: Date?) {
  let built = slowPings(3, since: since)
  #expect(
    built.usageGroups.flatMap(\.rows)
      == [UsageRow(label: "Pings", value: "Slow to answer", warn: true)])
  #expect(built.light == .attention)
  #expect(built.bar.dot == .attention)
}

@Test func twelveSlowPingsAreFailingHoweverRecent() {
  let built = slowPings(12, since: recent)
  #expect(
    built.usageGroups.flatMap(\.rows)
      == [UsageRow(label: "Pings", value: "Failing (12)", warn: true)])
  #expect(built.light == .failed)
}

@Test func aSlowReadDatesTheLastOneAndWarnsOnlyWhenItIsAnHourOld() {
  #expect(
    slowUsageRows(readAt: recent) == [limitRow, UsageRow(label: "Last read", value: "59m ago")])
  #expect(
    slowUsageRows(readAt: hourAgo, since: recent)
      == [limitRow, UsageRow(label: "Last read", value: "1h ago", warn: true)])
}

@Test func aSlowReadWithNoneBeforeItSaysSo() {
  let plain = UsageRow(label: "Usage", value: "Slow to answer")
  let overdue = UsageRow(label: "Usage", value: "Slow to answer", warn: true)
  #expect(slowUsageRows(readAt: nil, since: recent, limits: []) == [plain])
  #expect(slowUsageRows(readAt: nil, since: hourAgo, limits: []) == [overdue])
  #expect(slowUsageRows(readAt: nil, limits: []) == [overdue])
}

/// The menu after a timeout over an earlier `outcome`, `failures` tries into the run.
private func slowAfter(_ outcome: String?, _ failures: Int = 1, since: Date? = recent) -> Menu {
  menu(
    TargetStateSnapshot(
      lastOutcome: outcome, consecutiveFailures: failures, weeklyRemaining: 0.15,
      slowSince: since),
    pings: true, shown: false)
}

@Test func failuresAlternatingWithTimeoutsStayOrange() {
  // The primer keeps `failed` over a timeout; only `slow_since` comes and goes.
  for (failures, since) in [(1, nil), (2, recent), (3, nil), (4, recent)] {
    let built = slowAfter("failed", failures, since: since)
    #expect(built.light == .attention)
    #expect(built.badge == (failures == 1 ? "1 failure" : "\(failures) failures"))
  }
}

@Test func aSignOutStaysPausedHoweverSlow() {
  #expect(slowAfter("signed_out", 12, since: hourAgo).badge == "Paused (signed out)")
}

@Test(arguments: [nil, "ok", "limited"])
func aTimeoutOverAGoodAnswerIsQuietForAnHour(outcome: String?) {
  let quiet = slowAfter(outcome)
  #expect(quiet.light == .good)
  #expect(
    quiet.usageGroups.flatMap(\.rows) == [UsageRow(label: "Pings", value: "Waiting · slow (1)")])
  let overdue = slowAfter(outcome, since: hourAgo)
  #expect(overdue.light == .attention)
  #expect(overdue.badge == "Slow to answer")
}

@Test func aSlowWeeklyPauseStaysAPauseAndTurnsOrangeAfterAnHour() {
  let quiet = slowAfter("weekly_guarded")
  #expect(quiet.light == .good)
  #expect(quiet.usageGroups.flatMap(\.rows).map(\.value) == ["Weekly paused · wk 15%"])
  let overdue = slowAfter("weekly_guarded", since: hourAgo)
  #expect(overdue.light == .attention)
  #expect(
    overdue.usageGroups.flatMap(\.rows)
      == [UsageRow(label: "Pings", value: "Weekly paused, slow to answer", warn: true)])
  #expect(slowAfter("weekly_guarded", 12).light == .failed)
}

@Test func anUnknownOutcomeIsNotQuietlySlow() {
  #expect(slowAfter("from_a_later_build").light == .attention)
}

@Test func aTimeWellAheadOfTheClockIsOverdue() {
  let drift = baseNow.addingTimeInterval(300)
  let ahead = baseNow.addingTimeInterval(301)
  #expect(slowPings(3, since: drift).light == .good)
  #expect(slowPings(3, since: ahead).light == .attention)
  #expect(slowUsageRows(readAt: drift).last?.warn == false)
  #expect(slowUsageRows(readAt: ahead).last?.warn == true)
}
