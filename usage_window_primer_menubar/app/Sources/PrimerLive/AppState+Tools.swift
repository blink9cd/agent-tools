// Extension of `AppState` for the in-app Doctor and Settings Editor windows.
//
// Excluded from coverage as a real-host seam: drives child commands and local config reads;
// exercised by `PrimerLiveSmokeTests`.
import Foundation
import MenubarKitCore
import PrimerCore

extension AppState {
  /// Run preflight checks for the in-app Doctor window.
  func runDoctor() {
    guard !doctorInFlight else { return }
    doctorError = nil
    doctorReport = nil
    switch settings {
    case .failure(let problem):
      doctorReport = DoctorReport.settingsFailure(problem)
      return
    case .success(let loaded):
      doctorInFlight = true
      seams.runner.run(Commands.doctor(loaded)) { [weak self] outcome in
        guard let self else { return }
        doctorInFlight = false
        switch DoctorReport.parse(outcome) {
        case .success(let report):
          doctorReport = report
          doctorError = nil
        case .failure(let problem):
          doctorReport = nil
          doctorError = problem.text
        }
      }
    }
  }

  /// Load the current `config.json` into `configDraft` for the in-app Settings editor.
  /// Does nothing during a save: the file still holds the values that save is replacing.
  func prepareSettingsEditor() {
    guard !configSaveInFlight else { return }
    configValidationErrors = []
    configSaveMessage = nil
    configSaveError = nil
    let configPath = (stateDir as NSString).appendingPathComponent("config.json")
    let loadedConfig = PrimerConfigSnapshot.read(
      LocalFileReader.read(configPath, limit: PrimerConfigSnapshot.sizeLimit))
    let names = Dictionary(uniqueKeysWithValues: menu.pingToggles.map { ($0.id, $0.label) })
    switch loadedConfig {
    case .loaded(let snapshot):
      configDraft = ConfigDraft.from(snapshot, names: names)
      configBaseline = configDraft
      configLoadError = nil
      configLoadMissing = false
    case .missing:
      configDraft = ConfigDraft.defaults(names: names)
      configBaseline = configDraft
      configLoadMissing = true
      configLoadError =
        "No config.json found in \(stateDir). Use Reset Settings to create defaults, "
        + "or use Install below."
    case .unreadable(let reason):
      configDraft = ConfigDraft.defaults(names: names)
      configBaseline = configDraft
      configLoadMissing = false
      configLoadError = reason
    }
  }

  /// Validate `configDraft` and atomically save what changed in it since it was loaded, via
  /// `usage_window_primer.py --mode set-config`. When `poll_minutes` changes, also reapply the
  /// OS scheduler via `--mode apply-schedule` without resetting per-target settings.
  func saveConfigDraft() {
    guard let loaded = try? settings.get(), !configSaveInFlight else { return }
    configSaveMessage = nil
    configSaveError = nil
    let errors = configDraft.validate()
    configValidationErrors = errors
    guard errors.isEmpty else { return }
    let payload: String
    do {
      switch try configDraft.encodeChanges(since: configBaseline) {
      case .success(let json?):
        payload = json
      case .success(nil):
        configSaveMessage = "Nothing changed, so nothing was saved."
        return
      case .failure(let problem):
        configSaveError = problem.text
        return
      }
    } catch {
      configSaveError = "Could not encode settings: \(error.localizedDescription)"
      return
    }
    let saved = configDraft
    let pollChanged = saved.pollMinutes != configBaseline.pollMinutes
    configSaveInFlight = true
    writeConfig(Commands.setConfig(loaded, jsonPayload: payload)) { [weak self] outcome in
      guard let self else { return }
      if let failure = Commands.commandFailure(for: outcome) {
        configSaveInFlight = false
        configSaveError = failure
        return
      }
      // Not the draft as it is now: an edit made during the save is still unsaved.
      configBaseline = saved
      if pollChanged && primerOn {
        applyScheduleQueued(
          loaded,
          successMessage: "Saved settings and updated scheduler.")
      } else {
        configSaveInFlight = false
        if pollChanged {
          scheduleNeedsApply = true
          configSaveMessage =
            "Saved settings atomically. Click Apply Schedule to update the scheduler."
        } else {
          configSaveMessage = "Saved settings atomically."
        }
        reload()
      }
    }
  }

  /// Reveal the state directory in Finder.
  func openStateFolder() {
    seams.revealPath(stateDir)
  }

  /// Open the primer log file via `MenuActions.open` (`PageOpenRoute.external`).
  func openLog() {
    seams.openPath(logFilePath)
  }
}
