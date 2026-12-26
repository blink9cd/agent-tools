import Foundation
import MenubarKitCore

/// One target's ping state, judged: its light, its badge, and the row it earns when unhealthy.
/// It reads the ping fields only, so a usage read can never change it.
struct PingHealth: Equatable {
  /// Consecutive-failure threshold that escalates from attention (orange) to failed (red).
  static let failedThreshold = 12
  /// Outcome value indicating CLI authentication has expired.
  static let signedOutOutcome = "signed_out"
  /// Outcome value indicating the target paused for the weekly quota floor.
  static let weeklyGuardedOutcome = "weekly_guarded"
  /// Outcome value indicating the last ping was too slow to answer.
  static let timedOutOutcome = "timed_out"
  /// The outcomes a slow run may stay quiet over: nothing was wrong when it began. The primer
  /// keeps any other one over a timeout, so a failure or a sign-out goes on showing.
  private static let quietOutcomes: Set<String> = [
    "ok", "limited", weeklyGuardedOutcome, timedOutOutcome,
  ]
  /// The unhealthy row's label.
  static let rowLabel = "Pings"

  /// The target's health light.
  let light: Light
  /// The short status text.
  let badge: String
  /// The row a group shows for this state, or nil when pings are healthy.
  let row: UsageRow?
  /// Time left in the open window, when one is open.
  let openRemaining: TimeInterval?
  /// Whether pings are paused at the weekly quota floor.
  let weeklyGuarded: Bool
  /// What the trouble is and when it began, never how often or how long; empty without one.
  let cause: String
  /// Whether pings are slow, though not for long enough to need a look.
  private var slowSoFar = false
  /// Exposes `slowSoFar` so `UsageGroup` can keep slow ping diagnostics visible.
  var isSlowSoFar: Bool { slowSoFar }

  private init(
    light: Light, badge: String, row: UsageRow? = nil, openRemaining: TimeInterval? = nil,
    weeklyGuarded: Bool = false, cause: String = ""
  ) {
    self.light = light
    self.badge = badge
    self.row = row
    self.openRemaining = openRemaining
    self.weeklyGuarded = weeklyGuarded
    self.cause = cause
  }

  /// This state of the target named `id`, as an acknowledgment is held against it. Pings that
  /// are only slow so far say neither that the target fails nor that it is well.
  func problem(of id: String) -> Problem {
    Problem(id: id, cause: cause, light: slowSoFar ? .waiting : light)
  }

  /// Judge `state` at `now`. A pause outranks the failures counted before it, and slow pings
  /// over a good or paused answer change nothing until `SlowRule` finds them overdue.
  static func judge(_ state: TargetStateSnapshot, now: Date) -> PingHealth {
    if state.lastOutcome == signedOutOutcome {
      return problem(
        .attention, "Paused (signed out)", cause: since("signed out", state.signedOutSince))
    }
    let guarded = state.lastOutcome == weeklyGuardedOutcome
    if guarded && state.slowSince == nil {
      return weeklyPaused(state)
    }
    if state.consecutiveFailures >= failedThreshold {
      return problem(
        .failed, "Failing (\(state.consecutiveFailures))",
        cause: isSlow(state) ? since("slow", state.slowSince) : failureCause(state))
    }
    if isSlow(state) {
      if SlowRule.isOverdue(
        since: state.slowSince, countedFrom: state.slowCountedFrom, now: now)
      {
        return problem(
          .attention, guarded ? "Weekly paused, slow to answer" : "Slow to answer",
          cause: since("slow", state.slowSince))
      }
      var quiet = guarded ? weeklyPaused(state) : healthy(state, now: now)
      quiet.slowSoFar = true
      return quiet
    }
    if state.consecutiveFailures >= 1 {
      let noun = state.consecutiveFailures == 1 ? "failure" : "failures"
      return problem(
        .attention, "\(state.consecutiveFailures) \(noun)", cause: failureCause(state))
    }
    return healthy(state, now: now)
  }

  /// `kind` and when it began.
  private static func since(_ kind: String, _ start: Date?) -> String {
    "\(kind) since \(start.map { $0.ISO8601Format() } ?? "an unknown time")"
  }

  /// The run of failures, by its start. An older `state.json` records none, so a run is known
  /// there by the last ping that got through before it.
  private static func failureCause(_ state: TargetStateSnapshot) -> String {
    guard state.failingSince == nil else { return since("failed", state.failingSince) }
    return since("failed, last through", state.lastPingAt)
  }

  /// Whether the last ping timed out, with nothing wrong in the answer before it.
  private static func isSlow(_ state: TargetStateSnapshot) -> Bool {
    let slow = state.slowSince != nil || state.lastOutcome == timedOutOutcome
    return slow && state.lastOutcome.map(quietOutcomes.contains) ?? true
  }

  /// The green state: the open window's time left, or waiting for the next one.
  private static func healthy(_ state: TargetStateSnapshot, now: Date) -> PingHealth {
    if let end = state.windowEndsAt, now < end {
      let remaining = end.timeIntervalSince(now)
      return PingHealth(light: .good, badge: openBadge(remaining), openRemaining: remaining)
    }
    return PingHealth(light: .good, badge: "Waiting")
  }

  /// The badge for a window with `remaining` seconds left.
  static func openBadge(_ remaining: TimeInterval) -> String {
    "Open · \(MenuModel.formatRemaining(remaining))"
  }

  private static func problem(_ light: Light, _ text: String, cause: String) -> PingHealth {
    PingHealth(
      light: light, badge: text, row: UsageRow(label: rowLabel, value: text, warn: true),
      cause: cause)
  }

  /// The weekly pause is the owner's own floor at work, so it keeps the light green.
  private static func weeklyPaused(_ state: TargetStateSnapshot) -> PingHealth {
    let badge = "Weekly paused"
    let left = state.weeklyRemaining.map { " · wk \(UsageRow.percent($0))%" } ?? ""
    return PingHealth(
      light: .good, badge: badge, row: UsageRow(label: rowLabel, value: badge + left),
      weeklyGuarded: true)
  }
}
