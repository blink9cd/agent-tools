import Foundation
import Testing
@testable import PrimerCore

// The configs the tray reads and refuses, from the primer's own table: the primer's
// `test_config_cases.py` reads it too. A config the tray reads and the primer refuses is a
// tray that looks healthy over a primer that sends nothing.

private struct ConfigCase: Decodable {
  let name: String
  let reads: Bool
  let text: String?
  let base64: String?

  /// The file's bytes.
  var data: Data { base64.flatMap { Data(base64Encoded: $0) } ?? Data((text ?? "").utf8) }
}

@Test func eachConfigIsReadOrRefusedAsThePrimersTableSays() throws {
  // <tools>/usage_window_primer_menubar/app/Tests/PrimerCoreTests/<this file>
  let tools = (1...5).reduce(URL(fileURLWithPath: #filePath)) { path, _ in
    path.deletingLastPathComponent()
  }
  let table = tools.appendingPathComponent("usage_window_primer/tests/config_cases.json")
  let cases = try JSONDecoder().decode([ConfigCase].self, from: Data(contentsOf: table))
  #expect(cases.count > 80)
  for item in cases {
    let reads: Bool
    if case .loaded = PrimerConfigSnapshot.read(.data(item.data)) {
      reads = true
    } else {
      reads = false
    }
    #expect(reads == item.reads, "\(item.name)")
  }
}

@Test func booleanPollMinutesIsRefused() {
  for literal in ["true", "false"] {
    let payload = Data(
      """
      {
        "format": 2,
        "poll_minutes": \(literal),
        "start": null,
        "targets": {
          "claude": {
            "enabled": false,
            "binary_path": null,
            "model": null,
            "prompt": "ping",
            "weekly_floor": 0.0,
            "show_usage": false
          },
          "agy_gemini": {
            "enabled": false,
            "binary_path": null,
            "model": null,
            "prompt": "ping",
            "weekly_floor": 0.0,
            "show_usage": false
          },
          "agy_3p": {
            "enabled": false,
            "binary_path": null,
            "model": null,
            "prompt": "ping",
            "weekly_floor": 0.0,
            "show_usage": false
          }
        }
      }
      """.utf8)
    #expect(!ConfigRules.hasWholeInterval(payload), "boolean \(literal) must be refused")
    if case .loaded = PrimerConfigSnapshot.read(.data(payload)) {
      Issue.record("boolean poll_minutes \(literal) must be refused")
    }
  }
}
