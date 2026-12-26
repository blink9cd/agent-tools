import Foundation
import MenubarKitCore
import Testing

@testable import PrimerCore

@Test func doctorReportParsesHealthyJSONOutcome() throws {
  let healthyJSON = """
    {
      "overall": "ok",
      "healthy": true,
      "checks": [
        {"id": "python", "label": "Python runtime", "status": "ok", "detail": "Python 3.12", "fix": null},
        {"id": "config", "label": "Configuration", "status": "ok", "detail": "poll every 5m", "fix": null}
      ]
    }
    """
  let okOutcome = CommandOutcome.exited(code: 0, output: Data(healthyJSON.utf8), errorTail: "")
  let parsedOK = try DoctorReport.parse(okOutcome).get()
  #expect(parsedOK.overall == .passed)
  #expect(parsedOK.healthy)
  #expect(parsedOK.light == .good)
  #expect(parsedOK.summary == "All 2 checks passed")
  #expect(parsedOK.checks.count == 2)
  #expect(parsedOK.checks[0].light == .good)
}

@Test func doctorReportParsesWarnAndFailJSONOutcomes() throws {
  let warnJSON = """
    {
      "overall": "warn",
      "healthy": false,
      "checks": [
        {"id": "scheduler", "label": "Scheduler", "status": "warn", "detail": "not loaded", "fix": "Run install"}
      ]
    }
    """
  let warnOutcome = CommandOutcome.exited(code: 1, output: Data(warnJSON.utf8), errorTail: "")
  let parsedWarn = try DoctorReport.parse(warnOutcome).get()
  #expect(parsedWarn.overall == .warn)
  #expect(!parsedWarn.healthy)
  #expect(parsedWarn.light == .attention)
  #expect(parsedWarn.checks[0].light == .attention)
  #expect(parsedWarn.checks[0].fix == "Run install")
  #expect(parsedWarn.summary == "1 warning")

  let failJSON = """
    {
      "overall": "fail",
      "healthy": false,
      "checks": [
        {"id": "config", "label": "Configuration", "status": "fail", "detail": "missing", "fix": "Run install"},
        {"id": "scheduler", "label": "Scheduler", "status": "warn", "detail": "not loaded", "fix": null}
      ]
    }
    """
  let failOutcome = CommandOutcome.exited(code: 1, output: Data(failJSON.utf8), errorTail: "")
  let parsedFail = try DoctorReport.parse(failOutcome).get()
  #expect(parsedFail.overall == .fail)
  #expect(parsedFail.light == .failed)
  #expect(parsedFail.checks[0].light == .failed)
  #expect(parsedFail.summary == "1 failure, 1 warning")
}

@Test func doctorReportHandlesOutcomeErrorsAndMalformedPayloads() {
  #expect(DoctorReport.parse(.timedOut) == .failure(DoctorProblem(text: "Doctor timed out")))
  #expect(
    DoctorReport.parse(.couldNotStart("no python"))
      == .failure(DoctorProblem(text: "Could not run doctor: no python")))
  #expect(
    DoctorReport.parse(.exited(code: 2, output: Data(), errorTail: "bad args"))
      == .failure(DoctorProblem(text: "bad args")))
  #expect(
    DoctorReport.parse(.exited(code: 2, output: Data(), errorTail: ""))
      == .failure(DoctorProblem(text: "Doctor exited with status 2")))
  #expect(
    DoctorReport.parse(.exited(code: 0, output: Data("not json".utf8), errorTail: ""))
      == .failure(DoctorProblem(text: "Doctor returned unreadable JSON")))
  let unknownStatus = """
    {"overall": "mystery", "healthy": false, "checks": []}
    """
  #expect(
    DoctorReport.parse(.exited(code: 0, output: Data(unknownStatus.utf8), errorTail: ""))
      == .failure(DoctorProblem(text: "Doctor returned unreadable JSON")))
}

@Test func doctorReportSynthesizesSettingsFailureAndPluralSummary() {
  let report = DoctorReport.settingsFailure(SettingsProblem(text: "settings file missing"))
  #expect(report.overall == .fail)
  #expect(!report.healthy)
  #expect(report.checks.count == 1)
  #expect(report.checks[0].id == "settings")
  #expect(report.checks[0].status == .fail)
  #expect(report.checks[0].detail == "settings file missing")
  #expect(report.checks[0].fix != nil)
  #expect(report.checks[0].actionId == DoctorActionID.repairSettings)
  #expect(!(report.checks[0].fix ?? "").contains("Claude can"))
  #expect(report.summary == "1 failure")

  #expect(DoctorActionID.buttonTitle(for: DoctorActionID.resetConfig) == Commands.resetTitle)
  #expect(DoctorActionID.buttonTitle(for: DoctorActionID.moveStateAside) == "Move Aside")
  #expect(DoctorActionID.buttonTitle(for: DoctorActionID.enableAgent) == "Turn On Primer Agent")
  #expect(DoctorActionID.buttonTitle(for: DoctorActionID.openSettingsEditor) == "Open Settings…")
  #expect(DoctorActionID.buttonTitle(for: DoctorActionID.applySchedule) == "Apply Schedule")
  #expect(DoctorActionID.buttonTitle(for: DoctorActionID.repairSettings) == "Repair Tray Settings")
  #expect(DoctorActionID.buttonTitle(for: DoctorActionID.openStateDir) == "Show State Folder")
  #expect(DoctorActionID.buttonTitle(for: DoctorActionID.pingNow) == "Ping Now")
  #expect(DoctorActionID.buttonTitle(for: "unknown_action") == nil)

  let withActionJSON = """
    {
      "overall": "fail",
      "healthy": false,
      "checks": [
        {
          "id": "state", "label": "State file", "status": "fail",
          "detail": "corrupt", "fix": "Move aside", "action_id": "move_state_aside"
        }
      ]
    }
    """
  let parsed = try? DoctorReport.parse(
    .exited(code: 1, output: Data(withActionJSON.utf8), errorTail: "")
  ).get()
  #expect(parsed?.checks.first?.actionId == DoctorActionID.moveStateAside)

  let plural = DoctorReport(
    overall: .fail,
    healthy: false,
    checks: [
      DoctorCheck(id: "a", label: "A", status: .fail, detail: "bad"),
      DoctorCheck(id: "b", label: "B", status: .fail, detail: "bad"),
      DoctorCheck(id: "c", label: "C", status: .warn, detail: "warn"),
      DoctorCheck(id: "d", label: "D", status: .warn, detail: "warn"),
    ])
  #expect(plural.summary == "2 failures, 2 warnings")
}
