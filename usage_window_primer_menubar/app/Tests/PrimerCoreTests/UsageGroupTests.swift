import Foundation
import MenubarKitCore
import Testing

@testable import PrimerCore

private let utcCalendar: Calendar = {
  var calendar = Calendar(identifier: .gregorian)
  calendar.timeZone = TimeZone(secondsFromGMT: 0) ?? .gmt
  return calendar
}()

private let baseNow = Date(timeIntervalSince1970: 1_781_524_800)  // 2026-06-15T12:00:00Z

private let fiveHour = UsageLimit(
  kind: .fiveHour, label: "5-hour", remaining: 0.5, resetsAt: baseNow.addingTimeInterval(3600))
private let weekly = UsageLimit(
  kind: .weekly, label: "Weekly", remaining: 0.254, resetsAt: baseNow.addingTimeInterval(86_400))
private let scoped = UsageLimit(
  kind: .weeklyScoped, label: "Weekly Sample", remaining: 1.0,
  resetsAt: baseNow.addingTimeInterval(-60))

private func usage(
  _ status: UsageStatus, readAt: Date? = baseNow.addingTimeInterval(-12 * 60),
  name: String? = nil, limits: [UsageLimit] = [fiveHour, weekly]
) -> UsageSnapshot {
  UsageSnapshot(
    status: status, checkedAt: baseNow, readAt: readAt, displayName: name, limits: limits)
}

/// The menu for the targets in `pings` and `shown`, with `states` as the loaded state.
private func menu(
  pings: Set<String> = [], shown: Set<String> = [], states: [String: TargetStateSnapshot] = [:],
  state: StateLoad<PrimerStateSnapshot>? = nil, primerOn: Bool = true
) -> Menu {
  var targets: [String: TargetConfigSnapshot] = [:]
  for target in PrimerTargets.all {
    targets[target.id] = TargetConfigSnapshot(
      enabled: pings.contains(target.id), binaryPath: nil, model: "model", prompt: "ok",
      showUsage: shown.contains(target.id))
  }
  return MenuModel.build(
    MenuInput(
      primerOn: primerOn,
      state: state ?? .loaded(PrimerStateSnapshot(targets: states)),
      config: .loaded(PrimerConfigSnapshot(start: nil, pollMinutes: 5, targets: targets)),
      now: baseNow, calendar: utcCalendar, version: "1.0.0", pingInFlight: false,
      canRunCommands: true))
}

/// The one group's rows when only Claude's usage is shown and reads `usage`.
private func claudeRows(_ usage: UsageSnapshot?) -> [UsageRow] {
  menu(
    shown: [PrimerTargets.claude],
    states: [PrimerTargets.claude: TargetStateSnapshot(usage: usage)]
  ).usageGroups.flatMap(\.rows)
}

private let fiveHourRow = UsageRow(label: "5-hour", value: "50% left", reset: "resets 1:00 PM")
private let weeklyRow = UsageRow(
  label: "Weekly", value: "25% left", reset: "resets Tue 12:00 PM")
private let failing = TargetStateSnapshot(lastOutcome: "failed", consecutiveFailures: 3)

@Test func aGoodReadListsEachLimitWithItsReset() {
  #expect(
    claudeRows(usage(.good, limits: [fiveHour, weekly, scoped])) == [
      fiveHourRow, weeklyRow,
      UsageRow(label: "Weekly Sample", value: "100% left", reset: nil),
    ])
}

@Test func aMissingFiveHourLimitIsNotReported() {
  let missing = UsageRow(label: "5-hour", value: "not reported")
  #expect(claudeRows(usage(.good, limits: [weekly])) == [missing, weeklyRow])
  #expect(
    claudeRows(usage(.good, limits: [])) == [UsageRow(label: "Usage", value: "No limits reported")])
}

@Test func signedOutHidesTheOldNumbers() {
  #expect(
    claudeRows(usage(.signedOut)) == [UsageRow(label: "Usage", value: "Signed out", warn: true)])
}

@Test func aFailedReadKeepsEarlierLimitsAndTheirAge() {
  let lastRead = UsageRow(label: "Last read", value: "12m ago", warn: true)
  #expect(claudeRows(usage(.failed)) == [fiveHourRow, weeklyRow, lastRead])

  let failed = UsageRow(label: "Usage", value: "Couldn't read", warn: true)
  #expect(claudeRows(usage(.failed, limits: [])) == [failed])
  #expect(claudeRows(usage(.failed, readAt: nil)) == [failed])
}

@Test func noReadingYetWaits() {
  let waiting = UsageRow(label: "Usage", value: "Waiting for first reading")
  #expect(claudeRows(nil) == [waiting])
  let noFile = menu(shown: [PrimerTargets.claude], state: .missing)
  #expect(noFile.usageGroups.map(\.rows) == [[waiting]])
  #expect(noFile.light == .good)
}

@Test func groupsFollowCanonicalOrderAndUseTheReadName() {
  let groups = menu(
    shown: PrimerTargets.knownIDs,
    states: [
      PrimerTargets.agy3P: TargetStateSnapshot(usage: usage(.good, name: "Antigravity Claude"))
    ]
  ).usageGroups
  #expect(groups.map(\.id) == ["claude", "agy_gemini", "agy_3p"])
  #expect(groups.map(\.name) == ["Claude", "Gemini", "Antigravity Claude"])
}

@Test(arguments: [
  (false, false, [String](), Light.off, "Off"),
  (false, true, ["Waiting for first reading"], .good, "Usage only"),
  (true, false, ["3 failures"], .attention, "3 failures"),
  (true, true, ["Waiting for first reading", "3 failures"], .attention, "3 failures"),
])
func pingsAndUsageCombineFreely(
  pings: Bool, shown: Bool, values: [String], light: Light, badge: String
) {
  let claude: Set<String> = [PrimerTargets.claude]
  let built = menu(
    pings: pings ? claude : [], shown: shown ? claude : [],
    states: [PrimerTargets.claude: failing])
  #expect(built.usageGroups.flatMap(\.rows).map(\.value) == values)
  #expect(built.light == light)
  #expect(built.bar.dot == (light == .attention ? .attention : nil))
  #expect(built.badge == badge)
  #expect(built.healthRows.isEmpty == (light == .good))
  #expect(built.usageToggles.map(\.enabled) == [shown, false, false])
  #expect(built.pingToggles.map(\.enabled) == [pings, false, false])
}

@Test func pingDiagnosticsStayVisibleWhenShowUsageIsOff() {
  func pingRows(_ state: TargetStateSnapshot) -> [UsageRow] {
    menu(pings: [PrimerTargets.claude], states: [PrimerTargets.claude: state])
      .usageGroups.flatMap(\.rows)
  }
  #expect(pingRows(.empty) == [UsageRow(label: "Pings", value: "Waiting")])
  #expect(
    pingRows(TargetStateSnapshot(windowEndsAt: baseNow.addingTimeInterval(3600)))
      == [UsageRow(label: "Pings", value: "Open · 1h")])
  #expect(
    pingRows(
      TargetStateSnapshot(
        lastOutcome: "timed_out", consecutiveFailures: 2,
        slowSince: baseNow.addingTimeInterval(-600)))
      == [UsageRow(label: "Pings", value: "Waiting · slow (2)")])
  #expect(
    pingRows(TargetStateSnapshot(lastOutcome: "signed_out"))
      == [UsageRow(label: "Pings", value: "Paused (signed out)", warn: true)])
  #expect(
    pingRows(TargetStateSnapshot(lastOutcome: "weekly_guarded", weeklyRemaining: 0.15))
      == [UsageRow(label: "Pings", value: "Weekly paused · wk 15%")])
  #expect(
    pingRows(TargetStateSnapshot(lastOutcome: "weekly_guarded"))
      == [UsageRow(label: "Pings", value: "Weekly paused")])
  #expect(
    pingRows(TargetStateSnapshot(consecutiveFailures: 12))
      == [UsageRow(label: "Pings", value: "Failing (12)", warn: true)])
}

@Test(arguments: [UsageStatus.signedOut, .failed])
func aUsageProblemNeverLightsTheTray(status: UsageStatus) {
  let states = [PrimerTargets.claude: TargetStateSnapshot(usage: usage(status))]
  let claude: Set<String> = [PrimerTargets.claude]
  for pings in [Set<String>(), claude] {
    let built = menu(pings: pings, shown: claude, states: states)
    #expect(built.light == .good)
    #expect(built.bar == BarState(count: nil, dot: nil))
    #expect(built.healthRows.isEmpty)
  }
}

@Test func usageOnlyTargetsKeepTheirOldPingFailuresQuiet() {
  let built = menu(
    pings: [PrimerTargets.claude], shown: [PrimerTargets.agyGemini],
    states: [PrimerTargets.agyGemini: failing])
  #expect(built.light == .good)
  #expect(built.badge == "Waiting")
  #expect(built.usageGroups.map(\.id) == [PrimerTargets.claude, PrimerTargets.agyGemini])
  #expect(built.usageGroups[0].rows == [UsageRow(label: "Pings", value: "Waiting")])
  #expect(
    built.usageGroups[1].rows == [UsageRow(label: "Usage", value: "Waiting for first reading")])
}

@Test func switchedOffOrUnreadableHidesTheGroups() {
  let shown = PrimerTargets.knownIDs
  let off = menu(pings: shown, shown: shown, primerOn: false)
  #expect(off.usageGroups.isEmpty)
  #expect(off.badge == "Off")
  #expect(menu(shown: shown, state: .unreadable("malformed")).usageGroups.isEmpty)
}

@Test func bothSwitchSetsUseTheDisplayNames() {
  let built = menu(states: [
    PrimerTargets.agy3P: TargetStateSnapshot(usage: usage(.good, name: "Antigravity Claude"))
  ])
  let names = ["Claude", "Gemini", "Antigravity Claude"]
  #expect(built.usageToggles.map(\.label) == names)
  #expect(built.pingToggles.map(\.label) == names)
}
