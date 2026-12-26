import Foundation
import Testing

@testable import PrimerCore

/// A baseline that shares no value with a draft, so every field of the draft counts as changed.
private let blank = ConfigDraft(pollMinutes: 0, startText: "", targets: [])

/// What saving `draft` over `baseline` sends, decoded.
private func changes(_ draft: ConfigDraft, since baseline: ConfigDraft) throws -> NSDictionary {
  let encoded = try #require(try draft.encodeChanges(since: baseline).get())
  return try #require(
    try JSONSerialization.jsonObject(with: Data(encoded.utf8)) as? NSDictionary)
}

@Test func configDraftPopulatesFromSnapshotAndEncodesValidJSON() throws {
  let start = try #require(ISOInstant.instant("2026-09-14T06:00:00+00:00"))
  let snapshot = PrimerConfigSnapshot(
    start: start,
    pollMinutes: 10,
    targets: [
      PrimerTargets.claude: TargetConfigSnapshot(
        enabled: true, binaryPath: "/usr/local/bin/claude", model: "haiku",
        prompt: "Reply with ok", weeklyFloor: 0.15),
      PrimerTargets.agyGemini: TargetConfigSnapshot(
        enabled: false, binaryPath: nil, model: "gemini-4-hydrogen-low",
        prompt: "Reply with ok", weeklyFloor: 0.0),
      PrimerTargets.agy3P: TargetConfigSnapshot(
        enabled: true, binaryPath: "/usr/local/bin/agy", model: "claude-sonnet-5-5-low",
        prompt: "Reply with ok", weeklyFloor: 0.205),
    ])

  let draft = ConfigDraft.from(snapshot)
  #expect(draft.pollMinutes == 10)
  #expect(draft.startText.contains("2026-09-14"))
  #expect(draft.targets.count == 3)
  #expect(draft.targets[0].id == PrimerTargets.claude)
  #expect(draft.targets[0].weeklyFloorPercentText == "15")
  #expect(draft.targets[1].weeklyFloorPercentText == "0")
  #expect(draft.targets[2].weeklyFloorPercentText == "20.5")
  #expect(draft.validate().isEmpty)

  let json = try #require(try changes(draft, since: blank) as? [String: Any])
  #expect(json["poll_minutes"] as? Int == 10)
  #expect(json["start"] is String)
  let targets = try #require(json["targets"] as? [String: [String: Any]])
  let claude = try #require(targets[PrimerTargets.claude])
  #expect(claude["enabled"] as? Bool == true)
  #expect(claude["weekly_floor"] as? Double == 0.15)
}

@Test func configDraftValidatesAllFieldsAndRejectsBadValues() throws {
  let claudeConfig = TargetConfigSnapshot(
    enabled: true, binaryPath: "/bin/claude", model: "haiku",
    prompt: "Reply with ok", weeklyFloor: 0.0)
  var draft = ConfigDraft.from(
    PrimerConfigSnapshot(
      start: nil,
      pollMinutes: 5,
      targets: [PrimerTargets.claude: claudeConfig]))
  #expect(draft.validate().isEmpty)
  #expect(ConfigDraft.pollMinuteChoices.contains(5))
  #expect(!ConfigDraft.pollMinuteChoices.contains(7))

  // Invalid poll interval, bad start date, bad target model/prompt/floor
  draft.pollMinutes = 7
  draft.startText = "not-a-date"
  draft.targets[0].model = "-bad"
  draft.targets[0].prompt = "oneword"
  draft.targets[0].weeklyFloorPercentText = "100"
  let errors = draft.validate()
  #expect(errors.count == 5)
  if case .failure(let problem) = try draft.encodeChanges(since: blank) {
    #expect(!problem.text.isEmpty)
  } else {
    Issue.record("Expected encodeChanges to fail when validation fails")
  }

  // Empty model, leading-dash prompt, control char, non-numeric floor
  draft.pollMinutes = 5
  draft.startText = ""
  draft.targets[0].model = "   "
  draft.targets[0].prompt = "-flag prompt"
  draft.targets[0].weeklyFloorPercentText = "abc"
  let errors2 = draft.validate()
  #expect(errors2.count == 3)

  draft.targets[0].model = "ok\u{0007}model"
  draft.targets[0].prompt = "two\twords"
  draft.targets[0].weeklyFloorPercentText = "-1"
  let errors3 = draft.validate()
  #expect(errors3.count == 3)

  // Blank prompt
  draft.targets[0].model = "haiku"
  draft.targets[0].prompt = "   "
  draft.targets[0].weeklyFloorPercentText = "12.5"
  let errors4 = draft.validate()
  #expect(errors4.count == 1)
}

@Test func configDraftHandlesMissingSnapshotTargetsAndAFloorNearOne() throws {
  let draft = ConfigDraft.from(PrimerConfigSnapshot(start: nil, pollMinutes: 5, targets: [:]))
  #expect(draft.targets.count == PrimerTargets.all.count)
  #expect(draft.validate().isEmpty)
  #expect(ConfigDraft.utf8String(Data([0xFF, 0xFE])).isEmpty)

  // Regression: a valid weekly_floor in [0.9995, 1.0) must not round up to "100".
  let nearOne = TargetConfigSnapshot(
    enabled: true, binaryPath: "/bin/claude", model: "haiku",
    prompt: "Reply with ok", weeklyFloor: 0.9999)
  let nearOneDraft = ConfigDraft.from(
    PrimerConfigSnapshot(start: nil, pollMinutes: 5, targets: [PrimerTargets.claude: nearOne]))
  #expect(nearOneDraft.targets[0].weeklyFloorPercentText == "99.9")
  #expect(nearOneDraft.validate().isEmpty)
}

@Test func configDraftEditsPingsAndUsageApartUnderTheGivenNames() throws {
  let usageOnly = TargetConfigSnapshot(
    enabled: false, binaryPath: nil, model: "haiku", prompt: "Reply with ok", showUsage: true)
  let pingsOnly = TargetConfigSnapshot(
    enabled: true, binaryPath: nil, model: "model", prompt: "Reply with ok", showUsage: false)
  var draft = ConfigDraft.from(
    PrimerConfigSnapshot(
      start: nil, pollMinutes: 5,
      targets: [PrimerTargets.claude: usageOnly, PrimerTargets.agyGemini: pingsOnly]),
    names: [PrimerTargets.agy3P: "Antigravity Claude"])
  #expect(draft.targets.map(\.label) == ["Claude", "Gemini", "Antigravity Claude"])
  #expect(draft.targets.map(\.enabled) == [false, true, false])
  #expect(draft.targets.map(\.showUsage) == [true, false, false])

  let loaded = draft
  draft.targets[2].showUsage = true
  #expect(
    try changes(draft, since: loaded) == ["targets": [PrimerTargets.agy3P: ["show_usage": true]]])
  draft.targets[2].showUsage = false
  draft.targets[1].enabled = false
  #expect(
    try changes(draft, since: loaded) == ["targets": [PrimerTargets.agyGemini: ["enabled": false]]])
}

@Test func configDraftSendsOnlyTheFieldsThatChanged() throws {
  let start = try #require(ISOInstant.instant("2026-09-14T06:00:00+00:00"))
  let claude = TargetConfigSnapshot(
    enabled: true, binaryPath: nil, model: "haiku", prompt: "Reply with ok", weeklyFloor: 0.15)
  let loaded = ConfigDraft.from(
    PrimerConfigSnapshot(
      start: start, pollMinutes: 5, targets: [PrimerTargets.claude: claude]))
  #expect(try loaded.encodeChanges(since: loaded).get() == nil)

  // The same values typed another way are no change.
  var draft = loaded
  draft.startText = "  \(loaded.startText)\n"
  draft.targets[0].weeklyFloorPercentText = " 15.0 "
  #expect(try draft.encodeChanges(since: loaded).get() == nil)

  // An empty start clears it, which set-config is told with an empty string.
  draft.startText = " "
  #expect(try changes(draft, since: loaded) == ["start": ""])

  draft = loaded
  draft.pollMinutes = 10
  #expect(try changes(draft, since: loaded) == ["poll_minutes": 10])
  draft.startText = "2026-10-01T06:00:00Z"
  draft.targets[0].model = "sonnet"
  draft.targets[1].prompt = "Reply ok"
  draft.targets[2].weeklyFloorPercentText = "50"
  #expect(
    try changes(draft, since: loaded) == [
      "poll_minutes": 10, "start": "2026-10-01T06:00:00Z",
      "targets": [
        PrimerTargets.claude: ["model": "sonnet"],
        PrimerTargets.agyGemini: ["prompt": "Reply ok"],
        PrimerTargets.agy3P: ["weekly_floor": 0.5],
      ],
    ])
}

@Test func configDraftAcceptsLocalStartRejectsC1ControlsAndEncodesBinaryPath() throws {
  let claude = TargetConfigSnapshot(
    enabled: true, binaryPath: "/usr/local/bin/claude", model: "haiku",
    prompt: "Reply with ok", weeklyFloor: 0.0)
  var draft = ConfigDraft.from(
    PrimerConfigSnapshot(
      start: nil, pollMinutes: 5, targets: [PrimerTargets.claude: claude]))
  let baseline = draft

  // Naive local ISO 8601 start timestamp is accepted (matching parse_user_datetime).
  draft.startText = "2026-10-01T06:30:00"
  #expect(draft.validate().isEmpty)

  // C1 control characters are rejected across model, prompt, and binaryPath.
  draft.targets[0].model = "haiku\u{0085}"
  draft.targets[0].prompt = "Reply\u{009B} ok"
  draft.targets[0].binaryPath = "/bin/claude\u{0085}"
  let c1Errors = draft.validate()
  #expect(c1Errors.count == 3)

  // Leading-dash and relative CLI paths are rejected.
  draft.targets[0].model = "haiku"
  draft.targets[0].prompt = "Reply with ok"
  draft.targets[0].binaryPath = "-claude"
  #expect(draft.validate().count == 1)
  draft.targets[0].binaryPath = "relative/claude"
  #expect(draft.validate().count == 1)
  // Untrimmed control characters in binaryPath must be rejected before trimming.
  draft.targets[0].binaryPath = "/bin/claude\n"
  #expect(draft.validate().count == 1)
  draft.targets[0].binaryPath = "\t"
  #expect(draft.validate().count == 1)

  // Clean defaults enable only Claude and leave start empty.
  let clean = ConfigDraft.defaults(names: [PrimerTargets.claude: "Claude AI"])
  #expect(clean.pollMinutes == 5)
  #expect(clean.startText.isEmpty)
  #expect(clean.targets.first?.label == "Claude AI")
  #expect(clean.targets.filter(\.enabled).map(\.id) == [PrimerTargets.claude])

  // Setting and clearing binary_path encodes string and explicit JSON null respectively.
  draft.targets[0].binaryPath = "/opt/homebrew/bin/claude"
  #expect(
    try changes(draft, since: baseline) == [
      "start": "2026-10-01T06:30:00",
      "targets": [PrimerTargets.claude: ["binary_path": "/opt/homebrew/bin/claude"]],
    ])
  draft.startText = ""
  draft.targets[0].binaryPath = ""
  #expect(
    try changes(draft, since: baseline) == [
      "targets": [PrimerTargets.claude: ["binary_path": NSNull()]]
    ])
}
