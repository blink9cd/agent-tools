// The Settings switches, and the queue of commands that rewrite `config.json`.
//
// Excluded from coverage as a real-host seam: it only runs commands and reads launchd back;
// exercised by `PrimerLiveSmokeTests`.
import MenubarKitCore
import MenubarKitViews
import PrimerCore

/// A command that rewrites `config.json`, and what to do with its outcome.
struct ConfigWrite {
  let command: Command
  let done: @MainActor (CommandOutcome) -> Void
}

extension AppState {
  /// Toggle the primer launchd agent on or off.
  func togglePrimer() {
    guard let loaded, !pending.contains(primerLabel) else { return }
    let target = !primerOn
    perform(primerLabel, Commands.switchPrimer(loaded, on: target)) {}
  }

  /// Switch the primer launchd agent on from Doctor remediation, then invoke `finished`.
  func enablePrimerAgent(then finished: (@MainActor () -> Void)? = nil) {
    guard let loaded else {
      doctorActionError = "Tray settings are unavailable; repair settings first."
      return
    }
    guard !pending.contains(primerLabel) else {
      doctorActionError = "Primer agent switch is already running."
      return
    }
    doctorActionError = nil
    perform(
      primerLabel,
      Commands.switchPrimer(loaded, on: true),
      succeeded: {
        finished?()
      },
      failed: { [weak self] failure in
        self?.doctorActionError = failure
        finished?()
      })
  }

  /// Turn one target's pings on or off via `Commands.setTarget`.
  func togglePings(_ targetID: String) {
    let turnOn = !Self.isOn(targetID, in: menu.pingToggles)
    setTarget(Self.pingSwitchID(targetID)) {
      Commands.setTarget(settings: $0, targetID: targetID, enabled: turnOn)
    }
  }

  /// Show or hide one target's usage via `Commands.setShowUsage`.
  func toggleUsage(_ targetID: String) {
    let turnOn = !Self.isOn(targetID, in: menu.usageToggles)
    setTarget(Self.usageSwitchID(targetID)) {
      Commands.setShowUsage(settings: $0, targetID: targetID, shown: turnOn)
    }
  }

  private static func isOn(_ targetID: String, in toggles: [TargetToggle]) -> Bool {
    toggles.first { $0.id == targetID }?.enabled ?? false
  }

  /// Run the command `make` builds for the switch `key`, unless that switch is still running.
  private func setTarget(_ key: String, _ make: (Settings) -> Command) {
    guard let loaded, !pending.contains(key) else { return }
    pending.insert(key)
    failures[key] = nil
    writeConfig(make(loaded)) { [weak self] outcome in
      guard let self else { return }
      failures[key] = Commands.commandFailure(for: outcome)
      pending.remove(key)
      reload()
    }
  }

  /// Run `command`, which rewrites `config.json`, once every such command before it is done.
  /// Each one reads the file, changes it, and writes it back, so two at once could lose a
  /// change: flipping two switches quickly must keep both.
  func writeConfig(_ command: Command, done: @escaping @MainActor (CommandOutcome) -> Void) {
    configWrites.append(ConfigWrite(command: command, done: done))
    if configWrites.count == 1 { runNextConfigWrite() }
  }

  /// Run the first queued write; it stays queued while it runs, so it holds back the rest.
  private func runNextConfigWrite() {
    guard let next = configWrites.first else { return }
    seams.runner.run(next.command) { [weak self] outcome in
      next.done(outcome)
      self?.configWrites.removeFirst()
      self?.runNextConfigWrite()
    }
  }

  /// Toggle Start at login on or off, quitting after a successful disable.
  func toggleLogin() {
    guard let loaded, !pending.contains(Self.loginID) else { return }
    let target = !loginOn
    perform(Self.loginID, Commands.switchLogin(loaded, on: target)) { [weak self] in
      if LoginToggle.quitsAfter(turningOn: target) { self?.seams.quit() }
    }
  }

  private func perform(
    _ id: String,
    _ command: Command,
    succeeded: @escaping @MainActor () -> Void,
    failed: (@MainActor (String) -> Void)? = nil
  ) {
    pending.insert(id)
    failures[id] = nil
    seams.runner.run(command) { [weak self] outcome in
      guard let self else { return }
      if let failure = Commands.switchFailure(for: outcome) {
        failures[id] = failure
        failed?(failure)
      } else {
        succeeded()
      }
      refreshSwitches { [weak self] in self?.pending.remove(id) }
    }
  }
}
