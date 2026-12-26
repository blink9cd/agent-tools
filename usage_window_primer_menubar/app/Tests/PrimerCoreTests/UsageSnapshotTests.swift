import Foundation
import MenubarKitCore
import Testing

@testable import PrimerCore

/// Decode a version 2 state file whose `claude` target has `usage` as its usage value.
private func readUsage(_ usage: String) -> StateLoad<PrimerStateSnapshot> {
  PrimerStateSnapshot.read(
    .data(
      Data(
        """
        {"format": 2, "targets": {"claude": {"consecutive_failures": 0, "usage": \(usage)}}}
        """.utf8)))
}

/// The `claude` usage in a state file that must load.
private func loadedUsage(_ usage: String) throws -> UsageSnapshot? {
  guard case .loaded(let snapshot) = readUsage(usage) else {
    Issue.record("expected a loaded state for usage \(usage)")
    return nil
  }
  return try #require(snapshot.targets[PrimerTargets.claude]).usage
}

@Test func usageDecodesEveryField() throws {
  let usage = try loadedUsage(
    """
    {
      "status": "ok",
      "checked_at": "2026-06-15T11:50:00+00:00",
      "read_at": "2026-06-15T11:45:00+00:00",
      "display_name": "Antigravity Claude",
      "limits": [
        {"kind": "five_hour", "label": "5-hour", "remaining": 0.5,
         "resets_at": "2026-06-15T14:00:00+00:00"},
        {"kind": "weekly", "label": "Weekly", "remaining": 0.25, "resets_at": null},
        {"kind": "weekly_scoped", "label": "Weekly Sample", "remaining": 1.0}
      ]
    }
    """)
  #expect(
    usage
      == UsageSnapshot(
        status: .good,
        checkedAt: ISOInstant.instant("2026-06-15T11:50:00+00:00"),
        readAt: ISOInstant.instant("2026-06-15T11:45:00+00:00"),
        displayName: "Antigravity Claude",
        limits: [
          UsageLimit(
            kind: .fiveHour, label: "5-hour", remaining: 0.5,
            resetsAt: ISOInstant.instant("2026-06-15T14:00:00+00:00")),
          UsageLimit(kind: .weekly, label: "Weekly", remaining: 0.25, resetsAt: nil),
          UsageLimit(kind: .weeklyScoped, label: "Weekly Sample", remaining: 1.0, resetsAt: nil),
        ]))
}

@Test func usageReadsSignedOutFailedAndUnknownStatuses() throws {
  let base = #""checked_at": "2026-06-15T11:50:00+00:00", "limits": []"#
  #expect(try loadedUsage(#"{"status": "signed_out", \#(base)}"#)?.status == .signedOut)
  #expect(try loadedUsage(#"{"status": "failed", \#(base)}"#)?.status == .failed)
  #expect(try loadedUsage(#"{"status": "timed_out", \#(base)}"#)?.status == .timedOut)
  // A status this build does not know is not a reading it can trust.
  #expect(try loadedUsage(#"{"status": "a_later_status", \#(base)}"#)?.status == .failed)
}

@Test func usageDecodesWhenItsReadsTurnedSlow() throws {
  let base = #""checked_at": "2026-06-15T11:50:00+00:00", "limits": []"#
  let slow = try loadedUsage(
    #"{"status": "timed_out", \#(base), "slow_since": "2026-06-15T11:30:00+00:00"}"#)
  #expect(slow?.slowSince == ISOInstant.instant("2026-06-15T11:30:00+00:00"))
  #expect(try loadedUsage(#"{"status": "timed_out", \#(base)}"#)?.slowSince == nil)
}

@Test func usageToleratesNullAbsenceOnly() throws {
  #expect(try loadedUsage("null") == nil)
  let checked = "2026-06-15T11:50:00+00:00"
  let bare = try loadedUsage(
    #"{"status": "ok", "checked_at": "\#(checked)", "limits": []}"#)
  #expect(
    bare
      == UsageSnapshot(
        status: .good,
        checkedAt: ISOInstant.instant(checked),
        readAt: nil,
        displayName: nil,
        limits: []))

  let old = Data(#"{"format": 2, "targets": {"claude": {"consecutive_failures": 0}}}"#.utf8)
  guard case .loaded(let snapshot) = PrimerStateSnapshot.read(.data(old)) else {
    Issue.record("expected an old state file to load")
    return
  }
  #expect(snapshot.targets[PrimerTargets.claude]?.usage == nil)
}

@Test func usageRejectsStrictPythonContractViolations() {
  let checked = #""checked_at": "2026-06-15T11:50:00+00:00""#
  let one = #"{"kind": "weekly_scoped", "label": "Weekly Sample", "remaining": 0.5}"#
  let tooMany = Array(repeating: one, count: UsageSnapshot.maxLimits + 1).joined(separator: ",")
  let overlong = String(repeating: "a", count: 41)
  // 21 composed grapheme clusters = 42 Unicode scalars, exceeding Python's 40-scalar cap.
  let overlongScalars = String(repeating: "e\u{0301}", count: 21)
  let malformed = [
    #"{}"#,
    #""nope""#,
    #"{"status": 1}"#,
    #"{"status": "ok", "limits": []}"#,
    #"{"status": "ok", \#(checked)}"#,
    #"{"status": "ok", "checked_at": "bogus", "limits": []}"#,
    #"{"status": "ok", "checked_at": "0001-01-01T00:00:00+00:00", "limits": []}"#,
    #"{"status": "ok", "checked_at": "9999-12-31T23:59:59+00:00", "limits": []}"#,
    #"{"status": "ok", \#(checked), "read_at": "bogus", "limits": []}"#,
    #"{"status": "ok", \#(checked), "slow_since": "bogus", "limits": []}"#,
    #"{"status": "ok", \#(checked), "display_name": 3, "limits": []}"#,
    #"{"status": "ok", \#(checked), "display_name": "  ", "limits": []}"#,
    #"{"status": "ok", \#(checked), "display_name": "\#(overlong)", "limits": []}"#,
    #"{"status": "ok", \#(checked), "display_name": "\#(overlongScalars)", "limits": []}"#,
    #"{"status": "ok", \#(checked), "display_name": "bad\u0007label", "limits": []}"#,
    #"{"status": "ok", \#(checked), "limits": {}}"#,
    #"{"status": "ok", \#(checked), "limits": [\#(tooMany)]}"#,
    #"{"status": "ok", \#(checked), "limits": [{"kind": "monthly", "label": "Monthly", "remaining": 0.5}]}"#,
    #"{"status": "ok", \#(checked), "limits": [{"kind": 5, "label": "X", "remaining": 0.5}]}"#,
    #"{"status": "ok", \#(checked), "limits": [{"label": "No kind", "remaining": 0.5}]}"#,
    #"{"status": "ok", \#(checked), "limits": [{"kind": "weekly", "label": "No remaining"}]}"#,
    #"{"status": "ok", \#(checked), "limits": [{"kind": "weekly", "label": " ", "remaining": 0.5}]}"#,
    #"{"status": "ok", \#(checked), "limits": [{"kind": "weekly", "remaining": 0.5}]}"#,
    #"{"status": "ok", \#(checked), "limits": [{"kind": "weekly", "label": "W", "remaining": "half"}]}"#,
    #"{"status": "ok", \#(checked), "limits": [{"kind": "weekly", "label": "W", "remaining": 1.5}]}"#,
    #"{"status": "ok", \#(checked), "limits": [{"kind": "weekly", "label": "W", "#
      + #""remaining": 0.5, "resets_at": "bogus"}]}"#,
  ]
  for usage in malformed {
    #expect(readUsage(usage) == .unreadable("state file malformed"), "\(usage)")
  }
}

@Test func displayNamesPreferTheReadNameThenTheBuiltInOne() {
  let named = UsageSnapshot(
    status: .failed, checkedAt: nil, readAt: nil, displayName: "Antigravity Claude", limits: [])
  let state = StateLoad.loaded(
    PrimerStateSnapshot(targets: [
      PrimerTargets.agy3P: TargetStateSnapshot(usage: named)
    ]))
  #expect(
    PrimerTargets.all.map { $0.name(in: state) } == ["Claude", "Gemini", "Antigravity Claude"])
  #expect(
    PrimerTargets.all.map { $0.name(in: .missing) }
      == ["Claude", "Gemini", "Antigravity other models"])
  #expect(UsageLimitKind.fiveHour.defaultLabel == "5-hour")
  #expect(UsageLimitKind.weekly.defaultLabel == "Weekly")
  #expect(UsageLimitKind.weeklyScoped.defaultLabel == "Weekly (other)")
}

/// Decode a version 2 config whose `claude` target has `fields` beside its model and prompt.
private func readClaudeConfig(_ fields: String) -> StateLoad<PrimerConfigSnapshot> {
  PrimerConfigSnapshot.read(
    .data(
      Data(
        """
        {"format": 2, "poll_minutes": 5, "targets":
          {"claude": {\(fields), "model": "haiku", "prompt": "Reply with ok"}}}
        """.utf8)))
}

@Test(arguments: [
  (#""enabled": true"#, true, true),
  (#""enabled": false"#, false, false),
  (#""enabled": true, "show_usage": true"#, true, true),
  (#""enabled": true, "show_usage": false"#, true, false),
  (#""enabled": false, "show_usage": true"#, false, true),
  (#""enabled": false, "show_usage": false"#, false, false),
])
func configReadsPingsAndUsageApart(fields: String, pings: Bool, usage: Bool) {
  guard case .loaded(let config) = readClaudeConfig(fields) else {
    Issue.record("expected a loaded config")
    return
  }
  #expect(config.isEnabled(PrimerTargets.claude) == pings)
  #expect(config.showsUsage(PrimerTargets.claude) == usage)
  #expect(!config.showsUsage(PrimerTargets.agyGemini))
  #expect(!config.showsUsage("unknown"))
}

@Test func configRejectsAShowUsageOfTheWrongTypeAndOldFilesFollowPings() {
  for wrong in [#""yes""#, "null"] {
    #expect(
      readClaudeConfig(#""enabled": true, "show_usage": "# + wrong)
        == .unreadable("config file malformed"))
  }
  let old = Data(
    """
    {"start": null, "model": "haiku", "prompt": "Reply with ok", "poll_minutes": 10,
     "claude_path": "/usr/local/bin/claude"}
    """.utf8)
  guard case .loaded(let config) = PrimerConfigSnapshot.read(.data(old)) else {
    Issue.record("expected a loaded version 1 config")
    return
  }
  #expect(PrimerTargets.all.map { config.showsUsage($0.id) } == [true, false, false])
}

@Test func theShippedSamplesLoadAndDrawEveryKindOfGroup() throws {
  let samples = URL(fileURLWithPath: #filePath)
    .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    .deletingLastPathComponent().appendingPathComponent("samples")
  let state = PrimerStateSnapshot.read(
    .data(try Data(contentsOf: samples.appendingPathComponent("state.json"))))
  let config = PrimerConfigSnapshot.read(
    .data(try Data(contentsOf: samples.appendingPathComponent("config.json"))))
  let groups = UsageGroup.build(
    config: config, state: state, now: try #require(ISOInstant.instant("2026-01-15T14:30:00Z")),
    calendar: Calendar(identifier: .gregorian))
  #expect(groups.map(\.name) == ["Claude", "Gemini", "Antigravity Claude"])
  #expect(groups.map(\.rows.count) == [1, 2, 3])
}
