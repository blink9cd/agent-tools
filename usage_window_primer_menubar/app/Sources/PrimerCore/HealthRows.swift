import Foundation
import MenubarKitCore

/// One row of the menu's health list: a target whose pings need a look, a file that cannot be
/// read, or why there is nothing to say.
public struct HealthSummary: Equatable, Sendable {
  /// Row name: the target or the file at fault, else `Primer`.
  public let name: String
  /// Concise status detail.
  public let detail: String
  /// The trouble as an acknowledgment remembers it; its light is the row's.
  public let problem: Problem
  /// Whether the row can be acknowledged.
  public let offersAcknowledge: Bool
  /// Whether the row offers to move `state.json` aside.
  public let offersSetAside: Bool
  /// Whether the row offers to reset `config.json`.
  public let offersReset: Bool

  /// Whether the row is about a file that is not there.
  public var isMissing: Bool { problem == HealthReport.missingConfig }

  /// The row's light.
  public var light: Light { problem.light }

  /// A row for `problem`.
  init(
    _ problem: Problem, name: String, detail: String, offersAcknowledge: Bool = true,
    offersSetAside: Bool = false, offersReset: Bool = false
  ) {
    self.problem = problem
    self.name = name
    self.detail = detail
    self.offersAcknowledge = offersAcknowledge
    self.offersSetAside = offersSetAside
    self.offersReset = offersReset
  }
}

/// The health list for one reading of the files, before anything is split off as acknowledged.
struct HealthReport {
  /// The name of a row that describes no single target.
  private static let primerName = "Primer"
  /// The id of the row saying that no tick has recorded anything yet.
  static let noStateID = "no-state"
  /// The id of the row saying that `config.json` cannot be read.
  static let settingsFileID = "settings-file"

  /// The problem of a primer that is on with no `config.json`: every check fails.
  static let missingConfig = Problem(
    id: settingsFileID, cause: "config file missing", light: .failed)

  /// Every row, in canonical order, acknowledged ones included.
  let rows: [HealthSummary]
  /// The badge while no row needs a look.
  let calmBadge: String
  /// The light while no row needs a look.
  let calmLight: Light
  /// Whether a target's badge needs its name beside it.
  let namesTargets: Bool

  /// The report for `input`. Corrupt `state.json` or `config.json` rows stay visible even when
  /// the primer agent is switched off so recovery buttons remain reachable.
  static func of(_ input: MenuInput) -> HealthReport {
    let unreadable = unreadableRows(input)
    if !input.primerOn {
      let corrupt = unreadable.filter { !$0.isMissing }
      return corrupt.isEmpty ? calm("Off", .off) : troubled(corrupt, badge: "")
    }
    guard unreadable.isEmpty else { return troubled(unreadable, badge: "") }
    let pinged = input.pingedTargets
    guard !pinged.isEmpty else {
      let shown = PrimerTargets.all.contains { input.config.showsUsage($0.id) }
      return shown ? calm("Usage only", .good) : calm("Off", .off)
    }
    guard case .loaded = input.state else {
      let problem = Problem(id: noStateID, cause: noStateID, light: .attention)
      return troubled([HealthSummary(problem, name: primerName, detail: "No state yet")], badge: "")
    }
    let judged = pinged.map { descriptor in
      let target = input.state.target(descriptor.id)
      return (descriptor: descriptor, health: PingHealth.judge(target, now: input.now))
    }
    let rows = judged.filter(\.health.light.isProblem).map { target in
      HealthSummary(
        target.health.problem(of: target.descriptor.id),
        name: target.descriptor.name(in: input.state), detail: target.health.badge)
    }
    let badge = goodBadge(judged.map(\.health).filter { !$0.light.isProblem })
    return troubled(rows, badge: badge, namesTargets: pinged.count > 1)
  }

  /// A file that cannot be read, or a `config.json` that is not there, is said by its own row,
  /// with a button that clears it. Moving `state.json` aside loses nothing the user set, so its
  /// row needs no Acknowledge; resetting
  /// `config.json` does, so that one can also be left for later.
  private static func unreadableRows(_ input: MenuInput) -> [HealthSummary] {
    var rows: [HealthSummary] = []
    if case .unreadable(let reason) = input.state {
      let problem = Problem(id: "state-file", cause: reason, light: .failed)
      rows.append(
        HealthSummary(
          problem, name: "State file", detail: reason, offersAcknowledge: false,
          offersSetAside: true))
    }
    if let problem = configProblem(input) {
      rows.append(
        HealthSummary(problem, name: "Settings file", detail: problem.cause, offersReset: true))
    }
    return rows
  }

  /// What is wrong with `config.json` itself.
  private static func configProblem(_ input: MenuInput) -> Problem? {
    switch input.config {
    case .loaded: nil
    case .missing: missingConfig
    case .unreadable(let reason): Problem(id: settingsFileID, cause: reason, light: .failed)
    }
  }

  private static func calm(_ badge: String, _ light: Light) -> HealthReport {
    HealthReport(rows: [], calmBadge: badge, calmLight: light, namesTargets: false)
  }

  private static func troubled(
    _ rows: [HealthSummary], badge: String, namesTargets: Bool = false
  ) -> HealthReport {
    HealthReport(rows: rows, calmBadge: badge, calmLight: .good, namesTargets: namesTargets)
  }

  /// The badge of the targets that are well; empty when there is none.
  private static func goodBadge(_ healths: [PingHealth]) -> String {
    if healths.count <= 1 { return healths.first?.badge ?? "" }
    if let soonest = healths.compactMap(\.openRemaining).min() {
      return PingHealth.openBadge(soonest)
    }
    return healths.contains(where: \.weeklyGuarded) ? "Weekly paused" : "Waiting"
  }

  /// The badge over `split`: the worst row that needs a look, else the targets that are well,
  /// else how many are acknowledged.
  func badge(_ split: ProblemSplit<HealthSummary>) -> String {
    if let worst = split.active.first(where: { $0.light == split.worst }) {
      if worst.offersSetAside || worst.offersReset {
        return "\(worst.name) \(worst.isMissing ? "missing" : "unreadable")"
      }
      return namesTargets ? "\(worst.name): \(worst.detail)" : worst.detail
    }
    return calmBadge.isEmpty ? MenuWords.acknowledged(split.acknowledged.count) : calmBadge
  }

  /// The row for a primer that is off, nil otherwise.
  var offRow: HealthSummary? {
    guard calmLight == .off else { return nil }
    let problem = Problem(id: "off", cause: calmBadge, light: .off)
    return HealthSummary(
      problem, name: Self.primerName, detail: calmBadge, offersAcknowledge: false)
  }
}

extension MenuInput {
  /// The targets with pings on, in canonical order.
  var pingedTargets: [TargetDescriptor] {
    PrimerTargets.all.filter { config.sendsPings($0.id) }
  }
}

extension Acknowledgments {
  /// Drop what `recorded` shows to be over.
  ///
  /// A `config.json` that can be read now says so by itself, whatever else could be read, and
  /// one that is missing is no longer the bad one it was.
  /// Of the targets, only one with pings on, read from good files while the primer is on, says
  /// anything.
  /// Slow pings not yet overdue say nothing either: they may be the run acknowledged before a
  /// night asleep, whose hour is only being counted anew.
  public mutating func reconcile(with recorded: MenuInput) {
    let input = recorded.countedAfterGap()
    switch input.config {
    case .unreadable: break
    case .missing:
      reconcile(shown: [HealthReport.missingConfig], readable: true, absent: .unknown)
    case .loaded:
      reconcile(
        shown: [], healthy: [HealthReport.settingsFileID], readable: true, absent: .unknown)
    }
    guard input.primerOn, case .loaded = input.config, case .loaded = input.state else { return }
    let shown = input.pingedTargets.map { descriptor in
      PingHealth.judge(input.state.target(descriptor.id), now: input.now).problem(of: descriptor.id)
    }
    reconcile(shown: shown, healthy: [HealthReport.noStateID], readable: true, absent: .unknown)
  }
}
