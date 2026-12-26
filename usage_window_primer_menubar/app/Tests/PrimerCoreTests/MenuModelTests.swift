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

private func makeConfig(
  start: Date? = nil,
  pollMinutes: Int = 5,
  enabled: Set<String> = [PrimerTargets.claude]
) -> PrimerConfigSnapshot {
  var targets: [String: TargetConfigSnapshot] = [:]
  for target in PrimerTargets.all {
    targets[target.id] = TargetConfigSnapshot(
      enabled: enabled.contains(target.id),
      binaryPath: enabled.contains(target.id) ? "/usr/local/bin/tool" : nil,
      model: "model",
      prompt: "ok",
      weeklyFloor: 0.0)
  }
  return PrimerConfigSnapshot(start: start, pollMinutes: pollMinutes, targets: targets)
}

private func makeState(_ overrides: [String: TargetStateSnapshot]) -> PrimerStateSnapshot {
  var targets: [String: TargetStateSnapshot] = [:]
  for target in PrimerTargets.all {
    targets[target.id] = overrides[target.id] ?? .empty
  }
  return PrimerStateSnapshot(targets: targets)
}

private func buildMenu(
  primerOn: Bool = true,
  state: StateLoad<PrimerStateSnapshot>,
  config: StateLoad<PrimerConfigSnapshot> = .loaded(makeConfig()),
  pingInFlight: Bool = false,
  canRunCommands: Bool = true
) -> Menu {
  MenuModel.build(
    MenuInput(
      primerOn: primerOn,
      state: state,
      config: config,
      now: baseNow,
      calendar: utcCalendar,
      version: "1.0.0",
      pingInFlight: pingInFlight,
      canRunCommands: canRunCommands))
}

@Test func switchedOffOrZeroEnabledTargetsShowsOffLightNoDotAndOffBadge() {
  let offMenu = buildMenu(primerOn: false, state: .missing, config: .missing)
  #expect(offMenu.light == .off)
  #expect(offMenu.bar == BarState(count: nil, dot: nil))
  #expect(offMenu.badge == "Off")
  #expect(offMenu.healthRows.map(\.light) == [.off])
  #expect(offMenu.healthRows.map(\.detail) == ["Off"])
  #expect(offMenu.pingNowEnabled)

  let noTargets = buildMenu(
    primerOn: true,
    state: .loaded(makeState([:])),
    config: .loaded(makeConfig(enabled: [])))
  #expect(noTargets.light == .off)
  #expect(noTargets.bar == BarState(count: nil, dot: nil))
  #expect(noTargets.badge == "Off")
  #expect(noTargets.usageGroups.isEmpty)
}

private let sampleSignedOut = TargetStateSnapshot(
  windowEndsAt: baseNow.addingTimeInterval(3600),
  windowEndSource: "server",
  lastPingAt: baseNow.addingTimeInterval(-300),
  lastAttemptAt: baseNow.addingTimeInterval(-60),
  lastOutcome: "signed_out",
  consecutiveFailures: 2)

private let sampleFailing = TargetStateSnapshot(
  lastAttemptAt: baseNow.addingTimeInterval(-60),
  lastOutcome: "failed",
  consecutiveFailures: 12)

private let sampleHealthy = TargetStateSnapshot(
  windowEndsAt: baseNow.addingTimeInterval(2 * 3600 + 15 * 60),
  windowEndSource: "server",
  lastPingAt: baseNow.addingTimeInterval(-600),
  lastAttemptAt: baseNow.addingTimeInterval(-600),
  lastOutcome: "ok",
  consecutiveFailures: 0)

@Test func disabledTargetsAreIgnoredAndSingleTargetEscalates() {
  let ignored = buildMenu(
    state: .loaded(
      makeState([
        PrimerTargets.claude: sampleHealthy,
        PrimerTargets.agyGemini: sampleSignedOut,
        PrimerTargets.agy3P: sampleFailing,
      ])),
    config: .loaded(makeConfig(enabled: [PrimerTargets.claude])))
  #expect(ignored.light == .good)
  #expect(ignored.bar == BarState(count: nil, dot: nil))
  #expect(ignored.badge == "Open · 2h 15m")
  #expect(ignored.healthRows.isEmpty)
  #expect(ignored.usageGroups.map(\.id) == [PrimerTargets.claude])

  let failedSingle = buildMenu(state: .loaded(makeState([PrimerTargets.claude: sampleFailing])))
  #expect(failedSingle.light == .failed)
  #expect(failedSingle.badge == "Failing (12)")
  #expect(failedSingle.healthRows.map(\.light) == [.failed])
  #expect(failedSingle.healthRows.map(\.name) == ["Claude"])
  #expect(failedSingle.healthRows.map(\.detail) == ["Failing (12)"])

  let signedOutOnly = buildMenu(state: .loaded(makeState([PrimerTargets.claude: sampleSignedOut])))
  #expect(signedOutOnly.light == .attention)
  #expect(signedOutOnly.bar == BarState(count: "1", dot: .attention))
  #expect(signedOutOnly.badge == "Paused (signed out)")

  let oneFailure = buildMenu(
    state: .loaded(
      makeState([
        PrimerTargets.claude: TargetStateSnapshot(lastOutcome: "failed", consecutiveFailures: 1)
      ])))
  #expect(oneFailure.light == .attention)
  #expect(oneFailure.badge == "1 failure")

  let elevenFailures = buildMenu(
    state: .loaded(
      makeState([
        PrimerTargets.claude: TargetStateSnapshot(lastOutcome: "failed", consecutiveFailures: 11)
      ])))
  #expect(elevenFailures.light == .attention)
  #expect(elevenFailures.badge == "11 failures")
}

@Test func multiTargetAggregatesByWorstSeverityAndHandlesSparseState() {
  let failedAgg = buildMenu(
    state: .loaded(
      makeState([
        PrimerTargets.claude: sampleHealthy,
        PrimerTargets.agyGemini: sampleSignedOut,
        PrimerTargets.agy3P: sampleFailing,
      ])),
    config: .loaded(
      makeConfig(enabled: [PrimerTargets.claude, PrimerTargets.agyGemini, PrimerTargets.agy3P])))
  #expect(failedAgg.light == .failed)
  #expect(failedAgg.bar == BarState(count: "\(failedAgg.healthRows.count)", dot: .failed))
  #expect(failedAgg.badge == "Antigravity other models: Failing (12)")
  #expect(failedAgg.healthRows.last?.name == "Antigravity other models")
  #expect(failedAgg.healthRows.last?.detail == "Failing (12)")
  #expect(failedAgg.barSpoken.hasSuffix(": Antigravity other models: Failing (12)"))

  let attentionMulti = buildMenu(
    state: .loaded(
      makeState([
        PrimerTargets.claude: sampleHealthy,
        PrimerTargets.agyGemini: sampleSignedOut,
      ])),
    config: .loaded(makeConfig(enabled: [PrimerTargets.claude, PrimerTargets.agyGemini])))
  #expect(attentionMulti.light == .attention)
  #expect(attentionMulti.badge == "Gemini: Paused (signed out)")
  #expect(attentionMulti.healthRows.first?.name == "Gemini")
  #expect(attentionMulti.healthRows.first?.detail == "Paused (signed out)")

  let sparseState = buildMenu(state: .loaded(PrimerStateSnapshot(targets: [:])))
  #expect(sparseState.light == .good)
  #expect(sparseState.badge == "Waiting")
}

@Test func weeklyGuardedKeepsQuietBarAndShowsWeeklyPausedRow() {
  let guardedWithPct = TargetStateSnapshot(
    lastOutcome: "weekly_guarded",
    consecutiveFailures: 0,
    fiveHourRemaining: 1.0,
    weeklyRemaining: 0.0)
  let guardedNoPct = TargetStateSnapshot(
    lastOutcome: "weekly_guarded",
    consecutiveFailures: 0)

  let menu = buildMenu(
    state: .loaded(
      makeState([
        PrimerTargets.agyGemini: guardedWithPct,
        PrimerTargets.agy3P: guardedNoPct,
      ])),
    config: .loaded(makeConfig(enabled: [PrimerTargets.agyGemini, PrimerTargets.agy3P])))
  #expect(menu.light == .good)
  #expect(menu.bar == BarState(count: nil, dot: nil))
  #expect(menu.healthRows.isEmpty)
  #expect(menu.badge == "Weekly paused")
  #expect(menu.usageGroups.map(\.name) == ["Gemini", "Antigravity other models"])
  #expect(
    menu.usageGroups.compactMap(\.rows.last) == [
      UsageRow(label: "Pings", value: "Weekly paused · wk 0%"),
      UsageRow(label: "Pings", value: "Weekly paused"),
    ])
}

@Test func weeklyGuardedTakesPrecedenceOverPriorConsecutiveFailures() {
  let guardedAfterFour = TargetStateSnapshot(
    lastOutcome: "weekly_guarded",
    consecutiveFailures: 4,
    weeklyRemaining: 0.15)
  let guardedAfterTwelve = TargetStateSnapshot(
    lastOutcome: "weekly_guarded",
    consecutiveFailures: 12)

  let menu = buildMenu(
    state: .loaded(
      makeState([
        PrimerTargets.agyGemini: guardedAfterFour,
        PrimerTargets.agy3P: guardedAfterTwelve,
      ])),
    config: .loaded(makeConfig(enabled: [PrimerTargets.agyGemini, PrimerTargets.agy3P])))
  #expect(menu.light == .good)
  #expect(menu.bar == BarState(count: nil, dot: nil))
  #expect(menu.healthRows.isEmpty)
  #expect(menu.badge == "Weekly paused")
  #expect(
    menu.usageGroups.compactMap(\.rows.last) == [
      UsageRow(label: "Pings", value: "Weekly paused · wk 15%"),
      UsageRow(label: "Pings", value: "Weekly paused"),
    ])
}

@Test func severalOpenWindowsShowTheSoonestEnd() {
  let gemini = TargetStateSnapshot(
    windowEndsAt: baseNow.addingTimeInterval(4 * 3600 + 12 * 60),
    windowEndSource: "quota",
    lastOutcome: "ok",
    fiveHourRemaining: 0.96,
    weeklyRemaining: 0.88)
  let thirdPartyFiveOnly = TargetStateSnapshot(
    windowEndsAt: baseNow.addingTimeInterval(3 * 3600),
    windowEndSource: "quota",
    lastOutcome: "ok",
    fiveHourRemaining: 0.50)
  let claudeWeeklyOnly = TargetStateSnapshot(
    windowEndsAt: baseNow.addingTimeInterval(3 * 3600 + 42 * 60),
    windowEndSource: "server",
    lastOutcome: "ok",
    weeklyRemaining: 0.75)

  let menu = buildMenu(
    state: .loaded(
      makeState([
        PrimerTargets.claude: claudeWeeklyOnly,
        PrimerTargets.agyGemini: gemini,
        PrimerTargets.agy3P: thirdPartyFiveOnly,
      ])),
    config: .loaded(
      makeConfig(enabled: [PrimerTargets.claude, PrimerTargets.agyGemini, PrimerTargets.agy3P])))
  #expect(menu.light == .good)
  #expect(menu.bar == BarState(count: nil, dot: nil))
  #expect(menu.badge == "Open · 3h")
  #expect(menu.pingToggles.map(\.enabled) == [true, true, true])
}

@Test func corruptAndMissingStatesAndChecksLines() {
  let corruptState = buildMenu(state: .unreadable("state file malformed"))
  #expect(corruptState.light == .failed)
  #expect(corruptState.bar == BarState(count: "1", dot: .failed))
  #expect(corruptState.badge == "State file unreadable")

  let corruptConfig = buildMenu(state: .missing, config: .unreadable("config file malformed"))
  #expect(corruptConfig.light == .failed)
  #expect(corruptConfig.badge == "Settings file unreadable")
  #expect(corruptConfig.statusRows[0].label == "Checks")
  #expect(corruptConfig.statusRows[0].value == "Unreadable")

  let missingState = buildMenu(state: .missing)
  #expect(missingState.light == .attention)
  #expect(missingState.bar == BarState(count: "1", dot: .attention))
  #expect(missingState.badge == "No state yet")

  let futureStart = makeConfig(start: baseNow.addingTimeInterval(3600))
  let waiting = buildMenu(
    state: .loaded(makeState([:])),
    config: .loaded(futureStart))
  #expect(waiting.light == .good)
  #expect(waiting.badge == "Waiting")
  #expect(waiting.statusRows[0].label == "Checks")
  #expect(waiting.statusRows[0].value.hasPrefix("Starts "))

  let multiWaiting = buildMenu(
    state: .loaded(makeState([:])),
    config: .loaded(makeConfig(enabled: [PrimerTargets.claude, PrimerTargets.agyGemini])))
  #expect(multiWaiting.statusRows[0].label == "Checks")
  #expect(multiWaiting.light == .good)
  #expect(multiWaiting.badge == "Waiting")
}

@Test func pingInFlightOverridesBadgeAndDisablesPingNow() {
  let open = TargetStateSnapshot(
    windowEndsAt: baseNow.addingTimeInterval(3600),
    windowEndSource: "server",
    lastOutcome: "ok")
  let menu = buildMenu(state: .loaded(makeState([PrimerTargets.claude: open])), pingInFlight: true)
  #expect(menu.badge == "Pinging…")
  #expect(!menu.pingNowEnabled)
  #expect(menu.barSpoken == "Usage Window Primer: Pinging…")

  // The badge says that a run is going, whatever is wrong.
  let failing = buildMenu(
    state: .loaded(makeState([PrimerTargets.agyGemini: sampleFailing])),
    config: .loaded(makeConfig(enabled: [PrimerTargets.claude, PrimerTargets.agyGemini])),
    pingInFlight: true)
  // A check that is running does not take the row, and its button, away.
  #expect(failing.healthRows.map(\.name) == ["Gemini"])

  let disabledBySettings = buildMenu(
    state: .loaded(makeState([PrimerTargets.claude: open])), canRunCommands: false)
  #expect(!disabledBySettings.pingNowEnabled)
}

@Test func remainingTimeFormatsSubMinuteMinutesHoursAndMixed() {
  #expect(MenuModel.formatRemaining(30) == "<1m")
  #expect(MenuModel.formatRemaining(60) == "1m")
  #expect(MenuModel.formatRemaining(45 * 60) == "45m")
  #expect(MenuModel.formatRemaining(2 * 3600) == "2h")
  #expect(MenuModel.formatRemaining(2 * 3600 + 5 * 60) == "2h 5m")
}
