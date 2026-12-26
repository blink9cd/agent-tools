import Foundation
import MenubarKitCore
import Testing

@testable import PrimerCore

private let morning = Date(timeIntervalSince1970: 1_781_524_800)  // 2026-06-15T12:00:00Z
private let bedtime = morning.addingTimeInterval(-9 * 3600)
private let slowFrom = bedtime.addingTimeInterval(-1800)

/// Claude, slow for the half hour before bedtime: both its pings and its usage reads.
private func slowNight(countedFrom: Date? = nil, readAt: Date? = slowFrom) -> TargetStateSnapshot {
  let limit = UsageLimit(kind: .fiveHour, label: "5-hour", remaining: 0.5, resetsAt: nil)
  return TargetStateSnapshot(
    lastAttemptAt: bedtime, lastOutcome: "timed_out", consecutiveFailures: 6,
    usage: UsageSnapshot(
      status: .timedOut, checkedAt: bedtime, readAt: readAt, displayName: nil,
      limits: readAt == nil ? [] : [limit], slowSince: slowFrom, slowCountedFrom: countedFrom),
    slowSince: slowFrom, slowCountedFrom: countedFrom)
}

/// The menu at `now` on a Mac that last woke at `awakeSince`, checking every 5 minutes.
private func menu(
  _ target: TargetStateSnapshot, now: Date = morning, awakeSince: Date?,
  id: String = PrimerTargets.claude
) -> Menu {
  let config = TargetConfigSnapshot(
    enabled: true, binaryPath: nil, model: "model", prompt: "ok", showUsage: true)
  return MenuModel.build(
    MenuInput(
      primerOn: true, state: .loaded(PrimerStateSnapshot(targets: [id: target])),
      config: .loaded(PrimerConfigSnapshot(start: nil, pollMinutes: 5, targets: [id: config])),
      now: now, calendar: Calendar(identifier: .gregorian), version: "1.0.0",
      pingInFlight: false, canRunCommands: true, awakeSince: awakeSince))
}

/// Whether anything in `menu` is orange.
private func isOrange(_ menu: Menu) -> Bool {
  let warned = menu.usageGroups.flatMap(\.rows).contains(where: \.warn)
  #expect((menu.bar.dot == .attention) == warned)
  return warned
}

@Test func anEveningSlowSpellIsQuietInTheMorningAndKeepsItsTrueAge() {
  let built = menu(slowNight(), awakeSince: morning)
  #expect(!isOrange(built))
  #expect(built.light == .good)
  let rows = built.usageGroups.flatMap(\.rows)
  #expect(rows.contains(UsageRow(label: "Last read", value: "9h ago")))
  #expect(rows.last == UsageRow(label: "Pings", value: "Slow (6)"))
}

@Test func aReadThatNeverWorkedIsQuietInTheMorningToo() {
  #expect(!isOrange(menu(slowNight(readAt: nil), awakeSince: morning)))
}

@Test func aScheduleThatNeverRunsAgainAfterWakingTurnsOrange() {
  // One check interval before waking, so 55 minutes after it.
  for (minutes, orange) in [(54.0, false), (55.0, true)] {
    let now = morning.addingTimeInterval(minutes * 60)
    let built = menu(slowNight(), now: now, awakeSince: morning, id: PrimerTargets.agyGemini)
    #expect(isOrange(built) == orange)
  }
}

@Test(arguments: [nil, bedtime.addingTimeInterval(-3600), bedtime.addingTimeInterval(35 * 60)])
func aScheduleThatStoppedWhileTheMacWasAwakeStaysOrange(awakeSince: Date?) {
  // Not known, awake since before the last check, and a nap no longer than a slow tick.
  #expect(menu(slowNight(), awakeSince: awakeSince).light == .attention)
}

@Test func theRecordedStartIsUsedOnceACheckHasRun() {
  let start = morning.addingTimeInterval(-300)
  let target = slowNight(countedFrom: start)
  #expect(!isOrange(menu(target, now: start.addingTimeInterval(3599), awakeSince: nil)))
  #expect(isOrange(menu(target, now: start.addingTimeInterval(3600), awakeSince: nil)))
}

@Test func claudeReadsAreExpectedLessOftenThanItsChecks() {
  // 40 minutes after the last check: a missed ping check, but only a late usage read.
  let woke = bedtime.addingTimeInterval(40 * 60)
  let state = PrimerStateSnapshot(targets: [
    PrimerTargets.claude: slowNight(), PrimerTargets.agyGemini: slowNight(),
  ]).countedAfterGap(awakeSince: woke, pollMinutes: 5)
  let claude = state.targets[PrimerTargets.claude]
  let gemini = state.targets[PrimerTargets.agyGemini]
  let start = woke.addingTimeInterval(-300)
  #expect(claude?.slowCountedFrom == start)
  #expect(claude?.usage?.slowCountedFrom == nil)
  #expect(gemini?.usage?.slowCountedFrom == start)
}

@Test func aTargetNeverCheckedHasNoGap() {
  let state = PrimerStateSnapshot(targets: [PrimerTargets.claude: .empty])
  #expect(state.countedAfterGap(awakeSince: morning, pollMinutes: 5) == state)
}

@Test func theCountedStartIsReadFromTheFileAndMayBeAbsent() {
  func read(_ extra: String) -> StateLoad<PrimerStateSnapshot> {
    let usage =
      "{\"status\": \"ok\", \"checked_at\": \"2026-06-15T12:00:00+00:00\", \"limits\": []\(extra)}"
    let target = "{\"consecutive_failures\": 0, \"usage\": \(usage)\(extra)}"
    let text = "{\"format\": 2, \"targets\": {\"claude\": \(target)}}"
    return PrimerStateSnapshot.read(.data(Data(text.utf8)))
  }
  let present = read(", \"slow_counted_from\": \"2026-06-15T12:00:00+00:00\"").target("claude")
  #expect(present.slowCountedFrom == morning)
  #expect(present.usage?.slowCountedFrom == morning)
  let absent = read("").target("claude")
  #expect(absent.slowCountedFrom == nil)
  #expect(absent.usage?.slowCountedFrom == nil)
  #expect(
    read(", \"slow_counted_from\": \"yesterday\"") == .unreadable("state file malformed"))
}
