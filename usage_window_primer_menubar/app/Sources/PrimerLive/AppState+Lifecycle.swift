// Lifecycle actions for `AppState`: scheduler reapply, install/reinstall, uninstall,
// target binary detection/picker, and in-app `settings.json` repair.
//
// Excluded from coverage as a real-host seam: coordinates child commands and local file panels.
import Foundation
import MenubarKitCore
import PrimerCore

extension AppState {
  /// Queue `apply-schedule` immediately after `set-config` inside the serialized write queue.
  func applyScheduleQueued(
    _ loaded: Settings,
    successMessage: String,
    then finished: (@MainActor () -> Void)? = nil
  ) {
    writeConfig(Commands.applySchedule(loaded)) { [weak self] outcome in
      guard let self else { return }
      configSaveInFlight = false
      if let note = Commands.applyScheduleNote(for: outcome) {
        scheduleNeedsApply = true
        configSaveError = "Settings saved, but scheduler update failed: \(note)"
        doctorActionError = note
      } else {
        scheduleNeedsApply = false
        configSaveMessage = successMessage
      }
      refreshSwitches { [weak self] in
        self?.reload()
        finished?()
      }
    }
  }

  /// Re-apply the OS scheduler from `config.json` without resetting per-target settings.
  func applyScheduleNow(then finished: (@MainActor () -> Void)? = nil) {
    guard let loaded, !configSaveInFlight else { return }
    configSaveError = nil
    configSaveMessage = nil
    doctorActionError = nil
    configSaveInFlight = true
    applyScheduleQueued(loaded, successMessage: "Updated OS scheduler.", then: finished)
  }

  /// Install or reinstall the primer scheduler with optional `start` and `lastRun` values.
  func installPrimer(
    confirm: (ConfirmDialog) -> Bool,
    then finished: (@MainActor () -> Void)? = nil
  ) {
    guard let loaded, !configSaveInFlight else { return }
    configSaveError = nil
    configSaveMessage = nil
    let startTrimmed =
      configLoadError != nil
      ? ""
      : configDraft.startText.trimmingCharacters(in: .whitespacesAndNewlines)
    if !startTrimmed.isEmpty && ISOInstant.userInstant(startTrimmed) == nil {
      configSaveError =
        "Earliest start must be an ISO 8601 timestamp (local or with timezone), or empty."
      return
    }
    let lastTrimmed = lastRunText.trimmingCharacters(in: .whitespacesAndNewlines)
    if !lastTrimmed.isEmpty && ISOInstant.userInstant(lastTrimmed) == nil {
      configSaveError =
        "Last run must be an ISO 8601 timestamp (local or with timezone), or empty."
      return
    }
    let enabled = configDraft.targets.filter(\.enabled).map(\.id)
    let poll =
      ConfigDraft.pollMinuteChoices.contains(configDraft.pollMinutes)
      ? configDraft.pollMinutes : 5
    guard confirm(Commands.installDialog(enabled: enabled, pollMinutes: poll)) else { return }
    let command = Commands.installPrimer(
      loaded,
      enabled: enabled.isEmpty ? [PrimerTargets.claude] : enabled,
      pollMinutes: poll,
      start: startTrimmed.isEmpty ? nil : startTrimmed,
      lastRun: lastTrimmed.isEmpty ? nil : lastTrimmed)
    configSaveInFlight = true
    writeConfig(command) { [weak self] outcome in
      guard let self else { return }
      configSaveInFlight = false
      if let failure = Commands.commandFailure(for: outcome) {
        configSaveError = failure
      } else {
        scheduleNeedsApply = false
        lastRunText = ""
        prepareSettingsEditor()
        configSaveMessage = "Installed primer scheduler."
        refreshSwitches()
      }
      finished?()
    }
  }

  /// Uninstall the OS scheduler job while preserving config, state, and log files.
  func uninstallPrimer(
    confirm: (ConfirmDialog) -> Bool,
    then finished: (@MainActor () -> Void)? = nil
  ) {
    guard let loaded, !configSaveInFlight, confirm(Commands.uninstallDialog) else { return }
    configSaveError = nil
    configSaveMessage = nil
    configSaveInFlight = true
    writeConfig(Commands.uninstallPrimer(loaded)) { [weak self] outcome in
      guard let self else { return }
      configSaveInFlight = false
      if let failure = Commands.commandFailure(for: outcome) {
        configSaveError = failure
      } else {
        configSaveMessage = "Uninstalled scheduler job; state files were kept."
        refreshSwitches()
      }
      finished?()
    }
  }

  /// Auto-detect the CLI executable for `targetID` and fill `configDraft`.
  func detectBinary(for targetID: String) {
    let exe = targetID == PrimerTargets.claude ? "claude" : "agy"
    guard let found = seams.findExecutable(exe) else {
      configSaveError = "Could not find '\(exe)' on PATH or standard install folders."
      return
    }
    setDraftBinaryPath(found, for: targetID)
  }

  /// Open a file picker to select the CLI executable for `targetID`.
  func chooseBinary(for targetID: String) {
    let exe = targetID == PrimerTargets.claude ? "claude" : "agy"
    guard let chosen = seams.pickFile("Choose the \(exe) executable") else { return }
    setDraftBinaryPath(chosen, for: targetID)
  }

  private func setDraftBinaryPath(_ path: String, for targetID: String) {
    guard let idx = configDraft.targets.firstIndex(where: { $0.id == targetID }) else { return }
    configDraft.targets[idx].binaryPath = path
    configSaveError = nil
  }

  /// Repair or recreate the tray's own `settings.json` in-app, auto-discovering scripts and
  /// Python first and falling back to file pickers if needed.
  func repairTraySettings(then finished: (@MainActor () -> Void)? = nil) {
    let home = FileManager.default.homeDirectoryForCurrentUser
    let discoveredScripts = LocalRecovery.discoverPrimerScripts()
    let primerScript: String
    let menubarScript: String
    if let discoveredScripts {
      primerScript = discoveredScripts.primerScript
      menubarScript = discoveredScripts.menubar
    } else if let pickedPrimer = seams.pickFile("Locate usage_window_primer.py") {
      guard LocalRecovery.isRegularFile(pickedPrimer) else {
        doctorActionError = "Selected usage_window_primer.py is not a regular file."
        return
      }
      primerScript = pickedPrimer
      if let sibling = LocalRecovery.menubarSibling(forPrimerScript: pickedPrimer) {
        menubarScript = sibling
      } else if let pickedMenubar = seams.pickFile("Locate menubar.py") {
        guard LocalRecovery.isRegularFile(pickedMenubar) else {
          doctorActionError = "Selected menubar.py is not a regular file."
          return
        }
        menubarScript = pickedMenubar
      } else {
        doctorActionError = "Tray settings repair canceled: menubar.py was not selected."
        return
      }
    } else {
      doctorActionError =
        "Tray settings repair canceled: usage_window_primer.py was not selected."
      return
    }
    let python: String
    if let discoveredPython = seams.findExecutable("python3") {
      python = discoveredPython
    } else if let pickedPython = seams.pickFile("Locate the python3 executable") {
      guard LocalRecovery.isRegularExecutable(pickedPython) else {
        doctorActionError = "Selected python3 is not an executable regular file."
        return
      }
      python = pickedPython
    } else {
      doctorActionError = "Tray settings repair canceled: python3 was not found."
      return
    }
    switch Settings.repaired(
      python: python, menubar: menubarScript, primerScript: primerScript, home: home.path)
    {
    case .failure(let problem):
      doctorActionError = problem.text
    case .success(let repaired):
      switch LocalRecovery.repairSettingsFile(
        path: seams.settingsPath, settings: repaired, now: seams.today())
      {
      case .failure(let error):
        doctorActionError = "Could not write settings.json: \(error.message)"
      case .success:
        doctorActionError = nil
        replaceSettings(repaired)
        prepareSettingsEditor()
        refreshSwitches()
        finished?()
      }
    }
  }
}
