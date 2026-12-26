import Foundation
import MenubarKitCore
import Testing

@testable import PrimerCore

private let baseNow = Date(timeIntervalSince1970: 1_781_524_800)  // 2026-06-15T12:00:00Z
private let hour: TimeInterval = 3600
private let gemini = "agy_gemini"

/// `state.json` holding `targets`, in the primer's own form.
private func stateFile(_ targets: [String: String]) -> StateLoad<PrimerStateSnapshot> {
  let parts = targets.map { "\"\($0.key)\": {\($0.value)}" }.joined(separator: ",")
  return PrimerStateSnapshot.read(
    .data(Data("{\"format\": 2, \"targets\": {\(parts)}}".utf8)))
}

/// A failing target as a tick records it.
private func failing(_ count: Int, since: String? = "2026-06-15T09:00:00+00:00") -> String {
  let start = since.map { ", \"failing_since\": \"\($0)\"" } ?? ""
  return "\"last_outcome\": \"failed\", \"consecutive_failures\": \(count)\(start)"
}

private let healthy = "\"last_outcome\": \"ok\", \"consecutive_failures\": 0"
private let signedOut = """
  "last_outcome": "signed_out", "consecutive_failures": 0,
  "signed_out_since": "2026-06-15T08:00:00+00:00"
  """
private let slow = """
  "last_outcome": "timed_out", "consecutive_failures": 3,
  "slow_since": "2026-06-15T09:00:00+00:00"
  """

private func config(_ enabled: Set<String>) -> StateLoad<PrimerConfigSnapshot> {
  let targets = Dictionary(
    uniqueKeysWithValues: PrimerTargets.all.map { target in
      let settings = TargetConfigSnapshot(
        enabled: enabled.contains(target.id), binaryPath: "/usr/local/bin/tool", model: "model",
        prompt: "ok", weeklyFloor: 0)
      return (target.id, settings)
    })
  return .loaded(PrimerConfigSnapshot(start: nil, pollMinutes: 5, targets: targets))
}

private func input(
  _ state: StateLoad<PrimerStateSnapshot>,
  config settings: StateLoad<PrimerConfigSnapshot> = config([PrimerTargets.claude, gemini]),
  primerOn: Bool = true, at now: Date = baseNow, awakeSince: Date? = nil
) -> MenuInput {
  MenuInput(
    primerOn: primerOn, state: state, config: settings, now: now, calendar: .current, version: "1",
    pingInFlight: false, canRunCommands: true, awakeSince: awakeSince)
}

/// The menu for `read` once `acknowledgments` has been brought up to date with it.
private func menu(_ read: MenuInput, _ acknowledgments: inout Acknowledgments) -> Menu {
  acknowledgments.reconcile(with: read)
  var read = read
  read.acknowledgments = acknowledgments
  return MenuModel.build(read)
}

/// The badge for `read` with nothing acknowledged.
private func menuBadge(_ read: MenuInput) -> String {
  var none = Acknowledgments()
  return menu(read, &none).badge
}

/// Everything `read` shows, acknowledged.
private func acknowledged(_ read: MenuInput) -> Acknowledgments {
  var acknowledgments = Acknowledgments()
  acknowledgments.acknowledge(menu(read, &acknowledgments).acknowledgeable)
  return acknowledgments
}

@Test func everyFailingTargetHasItsOwnRow() {
  var none = Acknowledgments()
  let both = menu(
    input(stateFile([PrimerTargets.claude: signedOut, gemini: failing(12)])), &none)
  #expect(both.healthRows.map(\.name) == ["Claude", "Gemini"])
  #expect(both.healthRows.map(\.detail) == ["Paused (signed out)", "Failing (12)"])
  #expect(both.healthRows.map(\.offersAcknowledge) == [true, true])
  #expect(both.bar == BarState(count: "2", dot: .failed))
  #expect(both.badge == "Gemini: Failing (12)")
  #expect(both.offersAcknowledgeAll)
}

@Test func acknowledgingOneTargetLeavesTheOther() {
  let read = input(stateFile([PrimerTargets.claude: signedOut, gemini: failing(3)]))
  var acknowledgments = Acknowledgments()
  let first = menu(read, &acknowledgments)
  acknowledgments.acknowledge(first.healthRows[0].problem)
  let one = menu(read, &acknowledgments)
  #expect(one.healthRows.map(\.name) == ["Gemini"])
  #expect(one.acknowledgedRows.map(\.name) == ["Claude"])
  #expect(one.bar == BarState(count: "1", dot: .attention))
  #expect(!one.offersAcknowledgeAll)
  // The STATUS row still says it, without the warning color.
  let pings = one.usageGroups.compactMap { group in group.rows.first { $0.label == "Pings" } }
  #expect(pings.map(\.warn) == [false, true])

  acknowledgments.acknowledge(one.acknowledgeable)
  let quiet = menu(read, &acknowledgments)
  #expect(quiet.healthRows.isEmpty)
  #expect(quiet.bar == BarState(count: nil, dot: nil))
  #expect(quiet.badge == "Acknowledged (2)")
}

@Test(arguments: [
  (failing(3), failing(11)),
  (failing(12), failing(40)),
  // A timeout over a failure keeps the failure and its start.
  (failing(3), failing(4) + ", \"slow_since\": \"2026-06-15T11:58:00+00:00\""),
  (signedOut, signedOut.replacingOccurrences(of: ": 0,", with: ": 5,")),
  (slow, slow.replacingOccurrences(of: ": 3,", with: ": 9,")),
  (failing(3, since: nil), failing(9, since: nil)),
])
func theSameTroubleStaysQuiet(before: String, after: String) {
  var acknowledgments = acknowledged(input(stateFile([PrimerTargets.claude: before])))
  // Kept as a restart keeps it.
  acknowledgments = Acknowledgments(stored: acknowledgments.stored)
  let later = input(stateFile([PrimerTargets.claude: after]), at: baseNow + 2 * hour)
  let shown = menu(later, &acknowledgments)
  #expect(shown.healthRows.isEmpty)
  #expect(shown.acknowledgedRows.count == 1)
}

@Test(arguments: [
  // Another run of failures, the good answer between them never seen.
  (failing(3), failing(3, since: "2026-06-15T11:00:00+00:00")),
  // Worse: orange turned red.
  (failing(3), failing(12)),
  (slow, slow.replacingOccurrences(of: ": 3,", with: ": 12,")),
  // Another kind of trouble.
  (failing(3), signedOut),
  (slow, failing(4)),
  (signedOut, signedOut.replacingOccurrences(of: "T08", with: "T11")),
  (slow, slow.replacingOccurrences(of: "T09", with: "T10")),
])
func newTroubleIsNeverHidden(before: String, after: String) {
  var acknowledgments = acknowledged(input(stateFile([PrimerTargets.claude: before])))
  let shown = menu(input(stateFile([PrimerTargets.claude: after])), &acknowledgments)
  #expect(shown.healthRows.count == 1)
  #expect(shown.acknowledgedRows.isEmpty)
}

@Test func aRecoveryEndsAnAcknowledgmentEvenInAnOlderFile() {
  let failed = input(stateFile([PrimerTargets.claude: failing(3, since: nil)]))
  var acknowledgments = acknowledged(failed)
  #expect(menu(input(stateFile([PrimerTargets.claude: healthy])), &acknowledgments).bar.dot == nil)
  #expect(acknowledgments.isEmpty)
  #expect(menu(failed, &acknowledgments).healthRows.count == 1)
}

@Test func aNightAsleepDoesNotBringASlowTargetBack() {
  // Awake for a minute: the hour is counted anew, so the slow target is not yet a problem.
  let counted = slow + ", \"slow_counted_from\": \"2026-06-15T19:55:00+00:00\""
  var acknowledgments = acknowledged(input(stateFile([PrimerTargets.claude: slow])))
  let state = stateFile([PrimerTargets.claude: counted])
  let woken = menu(input(state, at: baseNow + 8 * hour), &acknowledgments)
  #expect(woken.healthRows.isEmpty && woken.acknowledgedRows.isEmpty)
  let later = menu(input(state, at: baseNow + 10 * hour), &acknowledgments)
  #expect(later.healthRows.isEmpty)
  #expect(later.acknowledgedRows.count == 1)
}

@Test func whatCannotBeReadChangesNoAcknowledgment() {
  let failed = stateFile([PrimerTargets.claude: failing(3)])
  let kept = acknowledged(input(failed))
  let silent = [
    input(.unreadable("state file malformed")),
    input(.missing),
    input(failed, config: .unreadable("config file malformed")),
    input(failed, config: .missing),
    input(failed, primerOn: false),
    input(stateFile([PrimerTargets.claude: healthy]), config: config([gemini])),
  ]
  for read in silent {
    var acknowledgments = kept
    _ = menu(read, &acknowledgments)
    #expect(acknowledgments == kept)
  }
}

@Test func anUnreadableFileHasAWayOut() {
  var none = Acknowledgments()
  let bad = menu(
    input(.unreadable("state file malformed"), config: .unreadable("config too large")), &none)
  #expect(bad.healthRows.map(\.name) == ["State file", "Settings file"])
  #expect(bad.healthRows.map(\.detail) == ["state file malformed", "config too large"])
  #expect(bad.healthRows.map(\.offersAcknowledge) == [false, true])
  #expect(bad.healthRows.map(\.offersSetAside) == [true, false])
  #expect(bad.healthRows.map(\.offersReset) == [false, true])
  #expect(bad.bar == BarState(count: "2", dot: .failed))
  #expect(bad.acknowledgeable.map(\.id) == ["settings-file"])
  #expect(!bad.offersAcknowledgeAll)
}

@Test func anAcknowledgedSettingsFileStaysQuietUntilItIsReadAgain() {
  let failed = stateFile([PrimerTargets.claude: failing(3)])
  let bad = input(failed, config: .unreadable("config file malformed"))
  #expect(menuBadge(bad) == "Settings file unreadable")
  var acknowledgments = acknowledged(bad)
  acknowledgments = Acknowledgments(stored: acknowledgments.stored)
  let quiet = menu(bad, &acknowledgments)
  #expect(quiet.healthRows.isEmpty)
  #expect(quiet.acknowledgedRows.map(\.offersReset) == [true])
  #expect(quiet.bar == BarState(count: nil, dot: nil))
  #expect(quiet.badge == "Acknowledged (1)")
  // The other file's trouble and a primer that is off say nothing about this one.
  _ = menu(input(.unreadable("state file malformed"), config: bad.config), &acknowledgments)
  _ = menu(input(failed, config: bad.config, primerOn: false), &acknowledgments)
  #expect(menu(bad, &acknowledgments).healthRows.isEmpty)
  // Another fault is new.
  let large = input(failed, config: .unreadable("config file too large"))
  #expect(menu(large, &acknowledgments).healthRows.count == 1)
  // Read once, it broke anew, even if the state could not be read then.
  acknowledgments = acknowledged(bad)
  _ = menu(input(.unreadable("state file malformed")), &acknowledgments)
  #expect(menu(bad, &acknowledgments).healthRows.count == 1)
}

@Test func aMissingSettingsFileHasAWayOutToo() {
  let failed = stateFile([PrimerTargets.claude: failing(3)])
  let gone = input(failed, config: .missing)
  var acknowledgments = Acknowledgments()
  let shown = menu(gone, &acknowledgments)
  #expect(shown.healthRows.map(\.name) == ["Settings file"])
  #expect(shown.healthRows.map(\.detail) == ["config file missing"])
  #expect(shown.healthRows.map(\.offersReset) == [true])
  #expect(shown.healthRows.map(\.isMissing) == [true])
  #expect(shown.badge == "Settings file missing")
  #expect(shown.bar == BarState(count: "1", dot: .failed))
  #expect(menu(input(failed, config: .missing, primerOn: false), &acknowledgments).badge == "Off")
  // Corrupt config/state rows remain visible even when primerOn is false.
  let corruptOff = menu(
    input(
      .unreadable("state file malformed"), config: .unreadable("config malformed"),
      primerOn: false),
    &acknowledgments)
  #expect(corruptOff.healthRows.map(\.name) == ["State file", "Settings file"])
  #expect(corruptOff.healthRows.map(\.offersSetAside) == [true, false])
  #expect(corruptOff.healthRows.map(\.offersReset) == [false, true])
  // It stays quiet while it is missing, and is new once a file was there.
  acknowledgments.acknowledge(shown.acknowledgeable)
  #expect(menu(gone, &acknowledgments).healthRows.isEmpty)
  _ = menu(input(failed), &acknowledgments)
  #expect(menu(gone, &acknowledgments).healthRows.count == 1)
  // A bad file and none are each other's end.
  let bad = input(failed, config: .unreadable("config file malformed"))
  acknowledgments = acknowledged(bad)
  #expect(menu(gone, &acknowledgments).healthRows.count == 1)
  #expect(menu(bad, &acknowledgments).healthRows.count == 1)
}

@Test func noStateYetCanBeAcknowledgedUntilThereIsOne() {
  var acknowledgments = acknowledged(input(.missing))
  let shown = menu(input(.missing), &acknowledgments)
  #expect(shown.acknowledgedRows.map(\.detail) == ["No state yet"])
  _ = menu(input(stateFile([PrimerTargets.claude: healthy])), &acknowledgments)
  #expect(menu(input(.missing), &acknowledgments).healthRows.count == 1)
}
