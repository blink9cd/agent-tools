// The health rows' buttons: Acknowledge, Undo, Acknowledge all, Move Aside, and Reset Settings.
//
// Excluded from coverage as a real-host seam: it keeps what the user clicked and runs
// commands. What an acknowledgment covers is PrimerCore's and the kit's, tested there; the
// clicks are exercised by `PrimerLiveSmokeTests`.
import MenubarKitCore
import PrimerCore

/// Why a file was not cleared, and the problem it was said of.
struct FileNote: Equatable {
  let text: String
  let problem: Problem
}

extension AppState {
  /// Acknowledge the problem of `row`.
  func acknowledge(_ row: HealthSummary) {
    change { $0.acknowledge(row.problem) }
  }

  /// Show the acknowledged `row` again.
  func undoAcknowledge(_ row: HealthSummary) {
    change { $0.undo(row.problem.id) }
  }

  /// Acknowledge every row that offers it.
  func acknowledgeAll() {
    change { $0.acknowledge(menu.acknowledgeable) }
  }

  private func change(_ body: (inout Acknowledgments) -> Void) {
    seams.acknowledgments.update(&acknowledgments, body)
    redraw()
  }

  /// Have the primer move an unreadable `state.json` aside; falls back to direct local
  /// recovery when tray `settings.json` is unavailable so users are never locked out.
  func setStateAside(then finished: (@MainActor () -> Void)? = nil) {
    guard !setAsideInFlight else { return }
    clearFileNotes()
    doctorActionError = nil
    guard let loaded else {
      let result = LocalRecovery.moveStateAsideLocally(stateDir: stateDir, now: seams.today())
      redraw()
      if case .failure(let error) = result {
        setAsideNote = note(error.message, where: \.offersSetAside)
        doctorActionError = error.message
      }
      finished?()
      return
    }
    setAsideInFlight = true
    seams.runner.run(Commands.setStateAside(loaded)) { [weak self] outcome in
      guard let self else { return }
      setAsideInFlight = false
      redraw()
      let message = Commands.setAsideNote(for: outcome)
      let fileNote = note(message, where: \.offersSetAside)
      setAsideNote = fileNote
      if fileNote != nil { doctorActionError = message }
      finished?()
    }
  }

  /// Once `confirm` says so, put all-off defaults in place of a missing or unreadable
  /// `config.json`. Falls back to direct local recovery when `settings.json` is unavailable.
  func resetConfig(
    confirm: (ConfirmDialog) -> Bool,
    then finished: (@MainActor () -> Void)? = nil
  ) {
    let missing =
      (menu.healthRows + menu.acknowledgedRows).contains(where: \.isMissing)
      || configLoadMissing
    guard !resetInFlight, confirm(Commands.resetDialog(missing: missing)) else {
      return
    }
    clearFileNotes()
    doctorActionError = nil
    guard let loaded else {
      let result = LocalRecovery.resetConfigLocally(stateDir: stateDir, now: seams.today())
      redraw()
      switch result {
      case .success:
        if configLoadError != nil { prepareSettingsEditor() }
      case .failure(let error):
        resetNote = note(error.message, where: \.offersReset)
        doctorActionError = error.message
      }
      finished?()
      return
    }
    resetInFlight = true
    // In the queue of every write of `config.json`, so it never crosses another.
    writeConfig(Commands.resetConfig(loaded)) { [weak self] outcome in
      guard let self else { return }
      resetInFlight = false
      redraw()
      let message = Commands.resetNote(for: outcome)
      let fileNote = note(message, where: \.offersReset)
      resetNote = fileNote
      if let fileNote {
        doctorActionError = fileNote.text
      } else if configLoadError != nil {
        prepareSettingsEditor()
      }
      finished?()
    }
  }

  /// `text` as a note on the unreadable file's row that `isMine` picks, nil once it is gone.
  private func note(_ text: String, where isMine: (HealthSummary) -> Bool) -> FileNote? {
    (menu.healthRows + menu.acknowledgedRows).first(where: isMine).map {
      FileNote(text: text, problem: $0.problem)
    }
  }

  private func clearFileNotes() {
    setAsideNote = nil
    resetNote = nil
  }

  /// Drop a note whose row is gone, or is now about another fault.
  func dropOldFileNotes() {
    let problems = (menu.healthRows + menu.acknowledgedRows).map(\.problem)
    if let note = setAsideNote, !problems.contains(note.problem) { setAsideNote = nil }
    if let note = resetNote, !problems.contains(note.problem) { resetNote = nil }
  }
}
