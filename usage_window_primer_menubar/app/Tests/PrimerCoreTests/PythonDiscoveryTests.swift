import Foundation
import Testing
@testable import PrimerCore

@Test func parseVersionExtractsMajorAndMinor() {
  #expect(
    PythonDiscovery.parseVersion("Python 3.12.4\n")
      == PythonVersion(major: 3, minor: 12))
  #expect(
    PythonDiscovery.parseVersion("Python 3.13.0a1")
      == PythonVersion(major: 3, minor: 13))
  #expect(
    PythonDiscovery.parseVersion("3.9.6")
      == PythonVersion(major: 3, minor: 9))
  #expect(PythonDiscovery.parseVersion("Python") == nil)
  #expect(PythonDiscovery.parseVersion("") == nil)
  #expect(PythonDiscovery.parseVersion("Python -1.12") == nil)
}

@Test func isSupportedEnforcesPython312Floor() {
  #expect(!PythonDiscovery.isSupported(PythonVersion(major: 2, minor: 7)))
  #expect(!PythonDiscovery.isSupported(PythonVersion(major: 3, minor: 11)))
  #expect(PythonDiscovery.isSupported(PythonVersion(major: 3, minor: 12)))
  #expect(PythonDiscovery.isSupported(PythonVersion(major: 3, minor: 13)))
  #expect(PythonDiscovery.isSupported(PythonVersion(major: 4, minor: 0)))
  #expect(PythonVersion(major: 3, minor: 11) < PythonVersion(major: 3, minor: 12))
  #expect(PythonVersion(major: 3, minor: 12) < PythonVersion(major: 4, minor: 0))
}

@Test func frameworkBinDirsSortsNewestFirstAndSkipsNonVersionEntries() {
  let dirs = PythonDiscovery.frameworkBinDirs(
    versionNames: ["3.9", "Current", "3.13", "3.12", "bad.dir", "3.12.1", "-1.2"],
    root: "/Frameworks")
  #expect(
    dirs == [
      "/Frameworks/3.13/bin",
      "/Frameworks/3.12/bin",
      "/Frameworks/3.9/bin",
    ])
}

@Test func frameworkBinDirsBreaksTiesDeterministically() {
  let dirs = PythonDiscovery.frameworkBinDirs(
    versionNames: ["3.12", "03.12"],
    root: "/Frameworks")
  #expect(dirs == ["/Frameworks/3.12/bin", "/Frameworks/03.12/bin"])
}

@Test func candidateSearchDirsIncludesFrameworksForPython3AndDeduplicates() {
  let dirs = PythonDiscovery.candidateSearchDirs(
    name: "python3",
    inheritedPath: "/opt/homebrew/bin:relative/dir:/bad\npath:/custom/bin",
    home: "/opt/fake/home",
    frameworkVersionNames: ["3.11", "3.13"])
  #expect(
    dirs == [
      "/opt/homebrew/bin",
      "/usr/local/bin",
      "/Library/Frameworks/Python.framework/Versions/3.13/bin",
      "/Library/Frameworks/Python.framework/Versions/3.11/bin",
      "/custom/bin",
      "/usr/bin",
      "/opt/fake/home/.local/bin",
      "/opt/fake/home/.npm-global/bin",
    ])
}

@Test func candidateSearchDirsForNonPythonKeepsPathFirst() {
  let dirs = PythonDiscovery.candidateSearchDirs(
    name: "claude",
    inheritedPath: "/custom/bin",
    home: "/opt/fake/home",
    frameworkVersionNames: ["3.13"])
  #expect(
    dirs == [
      "/custom/bin",
      "/opt/homebrew/bin",
      "/usr/local/bin",
      "/usr/bin",
      "/opt/fake/home/.local/bin",
      "/opt/fake/home/.npm-global/bin",
    ])
}

@Test func candidateSearchDirsHandlesNilInheritedPath() {
  let dirs = PythonDiscovery.candidateSearchDirs(
    name: "claude",
    inheritedPath: nil,
    home: "/opt/fake/home")
  #expect(
    dirs == [
      "/opt/homebrew/bin",
      "/usr/local/bin",
      "/usr/bin",
      "/opt/fake/home/.local/bin",
      "/opt/fake/home/.npm-global/bin",
    ])
}

@Test func selectPythonSkipsOlderAndUnexecutableCandidates() {
  let dirs = ["/usr/bin", "/opt/homebrew/bin", "/Frameworks/3.13/bin"]
  let picked = PythonDiscovery.selectPython(
    in: dirs,
    isExecutable: { $0 != "/opt/homebrew/bin/python3" },
    probeVersion: { path in
      switch path {
      case "/usr/bin/python3": return PythonVersion(major: 3, minor: 9)
      case "/Frameworks/3.13/bin/python3": return PythonVersion(major: 3, minor: 13)
      default: return nil
      }
    })
  #expect(picked == "/Frameworks/3.13/bin/python3")
}

@Test func selectPythonReturnsNilWhenNoCandidateMeetsFloor() {
  let picked = PythonDiscovery.selectPython(
    in: ["/usr/bin"],
    isExecutable: { _ in true },
    probeVersion: { _ in PythonVersion(major: 3, minor: 9) })
  #expect(picked == nil)
}
