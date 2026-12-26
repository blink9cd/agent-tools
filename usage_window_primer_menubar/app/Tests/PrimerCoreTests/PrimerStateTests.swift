import Foundation
import Testing

@testable import PrimerCore

@Test func isoInstantParsesFractionalAndWholeSeconds() {
  let whole = ISOInstant.instant("2026-06-15T12:00:00+00:00")
  let fractional = ISOInstant.instant("2026-06-15T12:00:00.250000+00:00")
  #expect(whole != nil)
  #expect(fractional != nil)
  if let whole, let fractional {
    #expect(abs(fractional.timeIntervalSince(whole) - 0.25) < 0.001)
  }
  #expect(ISOInstant.instant("not-a-timestamp") == nil)
  #expect(ISOInstant.instant("2026-06-15T12:00:00") == nil)

  let timeZone = TimeZone(secondsFromGMT: -5 * 3600) ?? .gmt
  let local = ISOInstant.userInstant("2026-06-15T07:00:00", timeZone: timeZone)
  #expect(local == whole)
  #expect(ISOInstant.userInstant("2026-06-15 07:00", timeZone: timeZone) == whole)
  let halfSecond = ISOInstant.userInstant("2026-06-15T07:00:00.5", timeZone: timeZone)
  let microSecond = ISOInstant.userInstant("2026-06-15T07:00:00.123456", timeZone: timeZone)
  #expect(halfSecond != nil && whole != nil)
  if let whole, let halfSecond {
    #expect(abs(halfSecond.timeIntervalSince(whole) - 0.5) < 0.001)
  }
  #expect(microSecond != nil)
  #expect(ISOInstant.userInstant("2026-06-15 07:00:00.25", timeZone: timeZone) != nil)
  #expect(ISOInstant.userInstant("2026-06-15T07:00:00.1234567", timeZone: timeZone) == nil)
  #expect(ISOInstant.userInstant("2026-06-15", timeZone: timeZone) != nil)
  #expect(ISOInstant.userInstant("2026-02-30T12:00:00", timeZone: timeZone) == nil)
  #expect(ISOInstant.userInstant("0001-01-01T00:00:00Z", timeZone: timeZone) == nil)
}

@Test func stateSnapshotDecodesV2MultiTargetDocument() {
  let v2Doc = Data(
    """
    {
      "format": 2,
      "targets": {
        "claude": {
          "window_ends_at": "2026-06-15T17:00:00+00:00",
          "window_end_source": "server",
          "last_ping_at": "2026-06-15T12:00:00.500000+00:00",
          "last_attempt_at": "2026-06-15T12:00:00.500000+00:00",
          "last_outcome": "ok",
          "consecutive_failures": 0,
          "signed_out_since": null,
          "five_hour_remaining": null,
          "weekly_remaining": null,
          "weekly_resets_at": null
        },
        "agy_gemini": {
          "window_ends_at": "2026-06-15T16:12:00+00:00",
          "window_end_source": "quota",
          "last_ping_at": "2026-06-15T11:12:00+00:00",
          "last_attempt_at": "2026-06-15T11:55:00+00:00",
          "last_outcome": "ok",
          "consecutive_failures": 0,
          "signed_out_since": null,
          "five_hour_remaining": 0.96,
          "weekly_remaining": 0.88,
          "weekly_resets_at": "2026-06-20T00:00:00+00:00"
        }
      }
    }
    """.utf8)
  guard case .loaded(let snapshot) = PrimerStateSnapshot.read(.data(v2Doc)) else {
    Issue.record("expected loaded v2 state snapshot")
    return
  }
  #expect(snapshot.format == 2)
  let claude = snapshot.targets[PrimerTargets.claude]
  #expect(claude?.windowEndsAt != nil)
  #expect(claude?.windowEndSource == "server")
  #expect(claude?.lastOutcome == "ok")
  #expect(claude?.consecutiveFailures == 0)

  let gemini = snapshot.targets[PrimerTargets.agyGemini]
  #expect(gemini?.fiveHourRemaining == 0.96)
  #expect(gemini?.weeklyRemaining == 0.88)
  #expect(gemini?.weeklyResetsAt != nil)

  let thirdParty = snapshot.targets[PrimerTargets.agy3P]
  #expect(thirdParty == .empty)
}

@Test func stateSnapshotDecodesLegacyV1IntoClaudeTarget() {
  let full = Data(
    """
    {
      "window_ends_at": "2026-06-15T17:00:00+00:00",
      "window_end_source": "server",
      "last_ping_at": "2026-06-15T12:00:00.500000+00:00",
      "last_outcome": "ok",
      "consecutive_failures": 0,
      "last_attempt_at": "2026-06-15T12:00:00.500000+00:00",
      "signed_out_since": "2026-06-15T11:00:00+00:00",
      "slow_since": "2026-06-15T11:10:00+00:00"
    }
    """.utf8)
  guard case .loaded(let snapshot) = PrimerStateSnapshot.read(.data(full)) else {
    Issue.record("expected loaded v1 state snapshot")
    return
  }
  #expect(snapshot.format == 2)
  let claude = snapshot.targets[PrimerTargets.claude]
  #expect(claude?.windowEndsAt != nil)
  #expect(claude?.windowEndSource == "server")
  #expect(claude?.lastPingAt != nil)
  #expect(claude?.lastOutcome == "ok")
  #expect(claude?.consecutiveFailures == 0)
  #expect(claude?.lastAttemptAt != nil)
  #expect(claude?.signedOutSince != nil)
  #expect(claude?.slowSince == ISOInstant.instant("2026-06-15T11:10:00+00:00"))
  #expect(snapshot.targets[PrimerTargets.agyGemini] == .empty)
  #expect(snapshot.targets[PrimerTargets.agy3P] == .empty)

  let minimal = Data(
    """
    {
      "format": 1,
      "window_ends_at": null,
      "window_end_source": null,
      "last_ping_at": null,
      "last_outcome": null,
      "consecutive_failures": 2
    }
    """.utf8)
  guard case .loaded(let empty) = PrimerStateSnapshot.read(.data(minimal)) else {
    Issue.record("expected loaded minimal v1 state snapshot")
    return
  }
  #expect(empty.targets[PrimerTargets.claude]?.consecutiveFailures == 2)
  #expect(empty.targets[PrimerTargets.claude]?.lastAttemptAt == nil)
}

@Test func stateSnapshotHandlesMissingReadErrorsAndInvalidDocuments() {
  #expect(PrimerStateSnapshot.sizeLimit == 262_144)
  #expect(PrimerStateSnapshot.read(.missing) == .missing)
  #expect(PrimerStateSnapshot.read(.tooLarge) == .unreadable("state file too large"))
  #expect(
    PrimerStateSnapshot.read(.failed("I/O error")) == .unreadable("state unreadable: I/O error"))
  #expect(
    PrimerStateSnapshot.read(.data(Data("not json".utf8))) == .unreadable("state file malformed"))

  let badFormat = Data(#"{"format": 99, "targets": {}}"#.utf8)
  #expect(PrimerStateSnapshot.read(.data(badFormat)) == .unreadable("state file malformed"))

  let unknownTarget = Data(
    """
    {
      "format": 2,
      "targets": {
        "bogus": { "consecutive_failures": 0 }
      }
    }
    """.utf8)
  #expect(PrimerStateSnapshot.read(.data(unknownTarget)) == .unreadable("state file malformed"))

  let badV2Shape = Data(#"{"format": 2, "targets": "nope"}"#.utf8)
  #expect(PrimerStateSnapshot.read(.data(badV2Shape)) == .unreadable("state file malformed"))

  let badV2Entry = Data(
    """
    {
      "format": 2,
      "targets": {
        "claude": { "consecutive_failures": -1 }
      }
    }
    """.utf8)
  #expect(PrimerStateSnapshot.read(.data(badV2Entry)) == .unreadable("state file malformed"))

  let trailingComma = Data(#"{"consecutive_failures": 0,}"#.utf8)
  #expect(PrimerStateSnapshot.read(.data(trailingComma)) == .unreadable("state file malformed"))
  let bom = Data([0xEF, 0xBB, 0xBF]) + Data(#"{"consecutive_failures": 0}"#.utf8)
  #expect(PrimerStateSnapshot.read(.data(bom)) == .unreadable("state file malformed"))
}

@Test func stateSnapshotRejectsNegativeFailuresAndInvalidTimestamps() {
  let samples = [
    #"{"consecutive_failures": -1}"#,
    #"{"consecutive_failures": 0.0}"#,
    #"{"consecutive_failures": false}"#,
    #"{"format": 2.0, "targets": {}}"#,
    #"{"format": true, "targets": {}}"#,
    #"{"format": 2, "targets": {"claude": {"consecutive_failures": 0.0}}}"#,
    #"{"consecutive_failures": 0, "window_ends_at": "0001-01-01T00:00:00+00:00"}"#,
    #"{"consecutive_failures": 0, "window_ends_at": "bogus"}"#,
    #"{"consecutive_failures": 0, "last_ping_at": "bogus"}"#,
    #"{"consecutive_failures": 0, "last_attempt_at": "bogus"}"#,
    #"{"consecutive_failures": 0, "signed_out_since": "bogus"}"#,
    #"{"consecutive_failures": 0, "slow_since": "bogus"}"#,
    #"{"consecutive_failures": 0, "weekly_resets_at": "bogus"}"#,
  ]
  for text in samples {
    #expect(
      PrimerStateSnapshot.read(.data(Data(text.utf8))) == .unreadable("state file malformed"))
  }
}

@Test func stateSnapshotRejectsOutOfRangeAndNonFiniteQuotaFractions() {
  let outOfRange = [
    #"{"consecutive_failures": 0, "five_hour_remaining": 1.5}"#,
    #"{"consecutive_failures": 0, "five_hour_remaining": -0.1}"#,
    #"{"consecutive_failures": 0, "five_hour_remaining": 1e30}"#,
    #"{"consecutive_failures": 0, "weekly_remaining": 1.5}"#,
    #"{"consecutive_failures": 0, "weekly_remaining": -0.1}"#,
    #"{"consecutive_failures": 0, "weekly_remaining": 1e30}"#,
  ]
  for text in outOfRange {
    #expect(
      PrimerStateSnapshot.read(.data(Data(text.utf8))) == .unreadable("state file malformed"))
  }
  #expect(isValidQuotaFraction(nil))
  #expect(isValidQuotaFraction(0.0))
  #expect(isValidQuotaFraction(1.0))
  #expect(!isValidQuotaFraction(.nan))
  #expect(!isValidQuotaFraction(.infinity))
  #expect(!isValidQuotaFraction(-.infinity))
}

@Test func configSnapshotDecodesV2() {
  let v2Doc = Data(
    """
    {
      "format": 2,
      "poll_minutes": 5,
      "start": "2026-06-15T10:00:00+00:00",
      "targets": {
        "claude": {
          "enabled": true,
          "binary_path": "/usr/local/bin/claude",
          "model": "haiku",
          "prompt": "Reply with ok",
          "weekly_floor": 0.0
        },
        "agy_gemini": {
          "enabled": true,
          "binary_path": "/usr/local/bin/agy",
          "model": "gemini-4-hydrogen-low",
          "prompt": "Reply with ok",
          "weekly_floor": 0.1
        }
      }
    }
    """.utf8)
  guard case .loaded(let config) = PrimerConfigSnapshot.read(.data(v2Doc)) else {
    Issue.record("expected loaded v2 config")
    return
  }
  #expect(config.format == 2)
  #expect(config.start != nil)
  #expect(config.pollMinutes == 5)
  #expect(config.isEnabled(PrimerTargets.claude))
  #expect(config.isEnabled(PrimerTargets.agyGemini))
  #expect(!config.isEnabled(PrimerTargets.agy3P))
  #expect(!config.isEnabled("unknown"))
  #expect(config.enabledTargetIDs == [PrimerTargets.claude, PrimerTargets.agyGemini])
  #expect(config.targets[PrimerTargets.agyGemini]?.weeklyFloor == 0.1)
}

@Test func configSnapshotDecodesLegacyV1() {
  let v1Doc = Data(
    """
    {
      "start": null,
      "model": "haiku",
      "prompt": "Reply with ok",
      "poll_minutes": 10,
      "claude_path": "/usr/local/bin/claude"
    }
    """.utf8)
  guard case .loaded(let legacy) = PrimerConfigSnapshot.read(.data(v1Doc)) else {
    Issue.record("expected loaded v1 config")
    return
  }
  #expect(legacy.format == 2)
  #expect(legacy.start == nil)
  #expect(legacy.pollMinutes == 10)
  #expect(legacy.enabledTargetIDs == [PrimerTargets.claude])
  #expect(legacy.targets[PrimerTargets.claude]?.binaryPath == "/usr/local/bin/claude")
  #expect(legacy.targets[PrimerTargets.agyGemini]?.enabled == false)
}

@Test func configSnapshotHandlesMissingErrorsAndCorruption() {
  #expect(PrimerConfigSnapshot.sizeLimit == 262_144)
  #expect(PrimerConfigSnapshot.read(.missing) == .missing)
  #expect(PrimerConfigSnapshot.read(.tooLarge) == .unreadable("config file too large"))
  #expect(
    PrimerConfigSnapshot.read(.failed("denied")) == .unreadable("config unreadable: denied"))
  #expect(
    PrimerConfigSnapshot.read(.data(Data("{".utf8))) == .unreadable("config file malformed"))

  let invalidDocs = [
    #"{"format": 3, "poll_minutes": 5, "start": null, "targets": {}}"#,
    #"{"start": null, "model": "haiku", "prompt": "ok", "poll_minutes": 0, "claude_path": "/bin/c"}"#,
    #"{"start": "bad", "model": "haiku", "prompt": "ok", "poll_minutes": 5, "claude_path": "/bin/c"}"#,
    #"{"format": 2, "poll_minutes": 0, "start": null, "targets": {}}"#,
    #"{"format": 2, "poll_minutes": 5, "start": "bad", "targets": {}}"#,
    """
    {"format": 2, "poll_minutes": 5, "start": null,
     "targets": {"bogus": {"enabled": true, "model": "m", "prompt": "p"}}}
    """,
    """
    {"format": 2, "poll_minutes": 5, "start": null,
     "targets": {"claude": {"enabled": true, "model": "m", "prompt": "p", "weekly_floor": 1.0}}}
    """,
    """
    {"format": 2, "poll_minutes": 5, "start": null,
     "targets": {"claude": {"enabled": true, "model": "m", "prompt": "p", "weekly_floor": -0.1}}}
    """,
  ]
  for doc in invalidDocs {
    #expect(
      PrimerConfigSnapshot.read(.data(Data(doc.utf8))) == .unreadable("config file malformed"))
  }

  // Naive local timestamp outside ISOInstant.supportedRange is rejected.
  let utc = TimeZone(secondsFromGMT: 0)!
  #expect(ISOInstant.userInstant("0001-01-01T00:00:00", timeZone: utc) == nil)
  #expect(ISOInstant.userInstant("9999-12-31T23:59:59", timeZone: utc) == nil)

  // V2 state target missing consecutive_failures is rejected by whole-integer precheck.
  let missingFailures = Data(#"{"format": 2, "targets": {"claude": {}}}"#.utf8)
  #expect(PrimerStateSnapshot.read(.data(missingFailures)) == .unreadable("state file malformed"))
}
