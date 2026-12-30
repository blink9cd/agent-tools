// Executable and script discovery helpers for `LocalRecovery`.
//
// Excluded from coverage as a real-host seam: runs binary probes and inspects the host filesystem.
import Foundation
import MenubarKitCore
import PrimerCore
import os

extension LocalRecovery {
  private static let versionProbeTimeoutSeconds: TimeInterval = 2.0

  /// Search `PATH` and standard macOS locations for an executable named `name`.
  static func discoverExecutable(_ name: String) -> String? {
    discoverExecutable(
      name,
      inheritedPath: ProcessInfo.processInfo.environment["PATH"],
      home: FileManager.default.homeDirectoryForCurrentUser.path)
  }

  /// Run `path --version` with a short timeout and parse the `major.minor` version.
  static func probePythonVersion(
    _ path: String, timeoutSeconds: TimeInterval = versionProbeTimeoutSeconds
  ) -> PythonVersion? {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: path)
    process.arguments = ["--version"]
    let pipe = Pipe()
    process.standardOutput = pipe
    process.standardError = pipe
    let output = OSAllocatedUnfairLock(initialState: Data())
    let eof = DispatchSemaphore(value: 0)
    let readHandle = pipe.fileHandleForReading
    readHandle.readabilityHandler = { handle in
      let chunk = handle.availableData
      if chunk.isEmpty {
        handle.readabilityHandler = nil
        eof.signal()
        return
      }
      output.withLock { buffer in
        if buffer.count < 1024 {
          buffer.append(chunk.prefix(1024 - buffer.count))
        }
      }
    }
    defer { readHandle.readabilityHandler = nil }
    let done = DispatchSemaphore(value: 0)
    process.terminationHandler = { _ in done.signal() }
    do {
      try process.run()
    } catch {
      return nil
    }
    if done.wait(timeout: .now() + timeoutSeconds) == .timedOut {
      process.terminate()
      _ = done.wait(timeout: .now() + 0.5)
      return nil
    }
    guard process.terminationStatus == 0 else { return nil }
    _ = eof.wait(timeout: .now() + 0.2)
    readHandle.readabilityHandler = nil
    let data = output.withLock { $0 }
    guard let text = String(data: data, encoding: .utf8) else { return nil }
    return PythonDiscovery.parseVersion(text)
  }

  /// Search explicit `inheritedPath` (absolute, control-free entries only) and standard locations.
  /// For `python3`, includes python.org frameworks (newest first) and enforces the 3.12+ floor.
  static func discoverExecutable(
    _ name: String, inheritedPath: String?, home: String
  ) -> String? {
    let frameworkNames =
      name == "python3"
      ? (try? FileManager.default.contentsOfDirectory(
        atPath: PythonDiscovery.frameworkVersionsRoot)) ?? []
      : []
    let dirs = PythonDiscovery.candidateSearchDirs(
      name: name,
      inheritedPath: inheritedPath,
      home: home,
      frameworkVersionNames: frameworkNames)
    if name == "python3" {
      return PythonDiscovery.selectPython(
        in: dirs,
        isExecutable: { isRegularExecutable($0) },
        probeVersion: { probePythonVersion($0) })
    }
    for dir in dirs {
      let candidate = (dir as NSString).appendingPathComponent(name)
      if isRegularExecutable(candidate) {
        return candidate
      }
    }
    return nil
  }

  /// Attempt to locate sibling `menubar.py` and `usage_window_primer.py` from bundle metadata.
  static func discoverPrimerScripts(bundle: Bundle = .main)
    -> (menubar: String, primerScript: String)?
  {
    if let bundledURL = bundle.url(
      forResource: HomebrewRuntimeSpec.resourceName, withExtension: nil),
      case .data(let data) = LocalFileReader.read(
        bundledURL.path, limit: HomebrewRuntimeSpec.maxBytes),
      case .success(let runtimeSpec) = HomebrewRuntimeSpec.decode(data)
    {
      let probes = HomebrewProbes(
        isDirectory: { path in
          var isDir: ObjCBool = false
          return FileManager.default.fileExists(atPath: path, isDirectory: &isDir)
            && isDir.boolValue
        },
        fileExists: { isRegularFile($0) },
        isExecutable: { isRegularExecutable($0) })
      if case .success(let resolved) = HomebrewRuntime.resolve(
        runtimeSpec,
        roots: HomebrewRuntime.defaultRoots,
        inheritedPath: ProcessInfo.processInfo.environment["PATH"],
        probes: probes),
        let primerScript = resolved.scripts["primer"]
      {
        return (menubar: resolved.script, primerScript: primerScript)
      }
    }
    return nil
  }

  /// Given a user-picked `usage_window_primer.py`, locate the sibling `menubar.py` path.
  static func menubarSibling(forPrimerScript primerScript: String) -> String? {
    let primerDir = (primerScript as NSString).deletingLastPathComponent
    let parentDir = (primerDir as NSString).deletingLastPathComponent
    let candidate = (parentDir as NSString).appendingPathComponent(
      "usage_window_primer_menubar/menubar.py")
    return isRegularFile(candidate) ? candidate : nil
  }
}
