// In-app recovery helpers used when tray `settings.json` is missing or unreadable so users
// are never locked out of `Move Aside`, `Reset Settings`, or repairing `settings.json`.
//
// Excluded from coverage as a real-host seam: performs POSIX file writes and directory checks.
import Darwin
import Foundation
import PrimerCore

/// Plain-text failure from local recovery or lock acquisition.
struct LocalRecoveryError: Error, Equatable, Sendable, ExpressibleByStringLiteral,
  ExpressibleByStringInterpolation, CustomStringConvertible
{
  let message: String

  init(_ message: String) {
    self.message = message
  }

  init(stringLiteral value: String) {
    self.message = value
  }

  var description: String { message }
}

/// Safe local file recovery helpers for `PrimerLive`.
enum LocalRecovery {
  private static let maxAsideAttempts = 1000

  /// Return a failure reason when `stateDir` is unsafe to modify, or nil when valid.
  static func stateDirProblem(_ stateDir: String, allowMissing: Bool = false) -> String? {
    var info = stat()
    if lstat(stateDir, &info) != 0 {
      let code = errno
      if allowMissing, code == ENOENT { return nil }
      return "state directory cannot be inspected: \(posixReason(code))"
    }
    let kind = info.st_mode & S_IFMT
    if kind == S_IFLNK {
      return "state directory is a symlink; refusing to modify it"
    }
    if kind != S_IFDIR {
      return "state directory is not a directory"
    }
    if info.st_uid != getuid() {
      return "state directory is not owned by the current user"
    }
    let mode = info.st_mode & 0o777
    if (mode & 0o022) != 0 {
      return "state directory is writable by other users (mode \(String(mode, radix: 8)))"
    }
    return nil
  }

  /// Return whether `path` resolves to a regular file (accepts launcher symlinks to files).
  static func isRegularFile(_ path: String) -> Bool {
    var info = stat()
    return stat(path, &info) == 0 && (info.st_mode & S_IFMT) == S_IFREG
  }

  /// Return whether `path` resolves to an executable regular file.
  static func isRegularExecutable(_ path: String) -> Bool {
    isRegularFile(path) && access(path, X_OK) == 0
  }

  /// Move an unreadable `state.json` aside under a dated name without deleting it.
  static func moveStateAsideLocally(
    stateDir: String, now: Date
  ) -> Result<String, LocalRecoveryError> {
    if let problem = stateDirProblem(stateDir) {
      return .failure(LocalRecoveryError(problem))
    }
    return TickLock.withExclusiveLock(inStateDir: stateDir) {
      let source = (stateDir as NSString).appendingPathComponent("state.json")
      return moveAsideExclusively(from: source, in: stateDir, stem: "state", now: now)
    }
  }

  /// Keep any unreadable `config.json` aside under a dated name and write all-off defaults.
  static func resetConfigLocally(
    stateDir: String, now: Date
  ) -> Result<String, LocalRecoveryError> {
    if let problem = stateDirProblem(stateDir, allowMissing: true) {
      return .failure(LocalRecoveryError(problem))
    }
    return TickLock.withExclusiveLock(inStateDir: stateDir) {
      let defaults: Data
      do {
        defaults = try LocalRecoveryModel.defaultConfigData()
      } catch {
        return .failure("could not encode defaults: \(error.localizedDescription)")
      }
      let source = (stateDir as NSString).appendingPathComponent("config.json")
      return backupAndWrite(defaults, to: source, dir: stateDir, stem: "config", now: now)
    }
  }

  /// Keep any existing unreadable `settings.json` aside and write validated `settings`.
  static func repairSettingsFile(
    path: String, settings: Settings, now: Date
  ) -> Result<Void, LocalRecoveryError> {
    let dir = (path as NSString).deletingLastPathComponent
    if let problem = stateDirProblem(dir, allowMissing: true) {
      return .failure(LocalRecoveryError(problem))
    }
    let encoded: Data
    do {
      encoded = try settings.encodedJSON()
    } catch {
      return .failure("could not encode settings.json: \(error.localizedDescription)")
    }
    return backupAndWrite(encoded, to: path, dir: dir, stem: "settings", now: now).map { _ in () }
  }

  /// Move `source` to the first unused dated backup name using `renamex_np(RENAME_EXCL)`
  /// (falling back to `linkat` + `unlink` if the filesystem rejects `RENAME_EXCL`).
  private static func moveAsideExclusively(
    from source: String, in dir: String, stem: String, now: Date
  ) -> Result<String, LocalRecoveryError> {
    let fileName = (source as NSString).lastPathComponent
    for attempt in 1...maxAsideAttempts {
      let name = LocalRecoveryModel.asideFilename(stem: stem, now: now, attempt: attempt)
      let candidate = (dir as NSString).appendingPathComponent(name)
      if renamex_np(source, candidate, UInt32(RENAME_EXCL)) == 0 {
        if case .failure(let reason) = fsyncDirectory(dir) {
          return .failure("moved \(fileName) aside, but directory sync failed: \(reason)")
        }
        return .success(name)
      }
      let renameCode = errno
      if renameCode == EEXIST { continue }
      if renameCode == ENOTSUP || renameCode == EINVAL {
        if linkat(AT_FDCWD, source, AT_FDCWD, candidate, 0) == 0 {
          guard unlink(source) == 0 else {
            let unlinkCode = errno
            _ = unlink(candidate)
            return .failure("cannot move \(fileName) aside: \(posixReason(unlinkCode))")
          }
          if case .failure(let reason) = fsyncDirectory(dir) {
            return .failure("moved \(fileName) aside, but directory sync failed: \(reason)")
          }
          return .success(name)
        }
        let linkCode = errno
        if linkCode == EEXIST { continue }
        return .failure("cannot move \(fileName) aside: \(posixReason(linkCode))")
      }
      return .failure("cannot move \(fileName) aside: \(posixReason(renameCode))")
    }
    return .failure("could not allocate backup name for \(fileName)")
  }

  /// Back up any non-symlink file at `path` via `linkat` (or `renamex_np(RENAME_EXCL)` fallback)
  /// retrying atomically on `EEXIST`, then write `data`.
  private static func backupAndWrite(
    _ data: Data, to path: String, dir: String, stem: String, now: Date
  ) -> Result<String, LocalRecoveryError> {
    let fileName = (path as NSString).lastPathComponent
    var info = stat()
    let hasFile = lstat(path, &info) == 0
    if !hasFile {
      let code = errno
      guard code == ENOENT else {
        return .failure("cannot inspect \(fileName): \(posixReason(code))")
      }
      return writePrivateAtomic(data, to: path).map { fileName }
    }
    if (info.st_mode & S_IFMT) == S_IFLNK {
      return .failure("refusing to replace a symlink at \(fileName)")
    }
    for attempt in 1...maxAsideAttempts {
      let name = LocalRecoveryModel.asideFilename(stem: stem, now: now, attempt: attempt)
      let candidate = (dir as NSString).appendingPathComponent(name)
      if linkat(AT_FDCWD, path, AT_FDCWD, candidate, 0) == 0 {
        return writeWithBackup(data, to: path, aside: candidate, dir: dir, restoreOnFailure: false)
      }
      let linkCode = errno
      if linkCode == EEXIST { continue }
      guard linkCode == ENOTSUP || linkCode == EINVAL || linkCode == EPERM else {
        return .failure("cannot move \(fileName) aside: \(posixReason(linkCode))")
      }
      if let result = renameBackupAndWrite(
        data, to: path, candidate: candidate, dir: dir, fileName: fileName)
      {
        return result
      }
    }
    return .failure("could not allocate backup name for \(fileName)")
  }

  /// Fallback backup path when hard links are unsupported: re-check for symlinks and rename
  /// `path` to `candidate` exclusively before writing replacement `data`. Returns `nil` when
  /// `candidate` already exists so the caller can try the next slot.
  private static func renameBackupAndWrite(
    _ data: Data, to path: String, candidate: String, dir: String, fileName: String
  ) -> Result<String, LocalRecoveryError>? {
    var recheck = stat()
    guard lstat(path, &recheck) == 0 else {
      let statCode = errno
      return .failure("cannot inspect \(fileName): \(posixReason(statCode))")
    }
    guard (recheck.st_mode & S_IFMT) != S_IFLNK else {
      return .failure("refusing to replace a symlink at \(fileName)")
    }
    if renamex_np(path, candidate, UInt32(RENAME_EXCL)) == 0 {
      _ = fsyncDirectory(dir)
      return writeWithBackup(data, to: path, aside: candidate, dir: dir, restoreOnFailure: true)
    }
    let renameCode = errno
    if renameCode == EEXIST { return nil }
    return .failure("cannot move \(fileName) aside: \(posixReason(renameCode))")
  }

  private static func writeWithBackup(
    _ data: Data, to path: String, aside: String, dir: String, restoreOnFailure: Bool
  ) -> Result<String, LocalRecoveryError> {
    switch writePrivateAtomicDetailed(data, to: path) {
    case .success:
      return .success((aside as NSString).lastPathComponent)
    case .failure(.beforeRename(let reason)):
      if restoreOnFailure {
        if renamex_np(aside, path, UInt32(RENAME_EXCL)) == 0 {
          _ = fsyncDirectory(dir)
        } else {
          let restoreCode = errno
          let asideName = (aside as NSString).lastPathComponent
          return .failure(
            LocalRecoveryError(
              "\(reason); could not restore \(asideName): \(posixReason(restoreCode))"))
        }
      } else {
        unlink(aside)
      }
      return .failure(LocalRecoveryError(reason))
    case .failure(.afterRename(let reason)):
      return .failure(LocalRecoveryError(reason))
    }
  }
}

extension LocalRecovery {
  /// Whether a write failed before or after replacing the destination path.
  fileprivate enum WriteError: Error {
    case beforeRename(String)
    case afterRename(String)

    var message: String {
      switch self {
      case .beforeRename(let reason), .afterRename(let reason):
        return reason
      }
    }
  }

  /// Write `data` atomically to `path` with mode `0600`, refusing symlinks at the target.
  static func writePrivateAtomic(
    _ data: Data, to path: String
  ) -> Result<Void, LocalRecoveryError> {
    writePrivateAtomicDetailed(data, to: path).mapError { LocalRecoveryError($0.message) }
  }

  fileprivate static func writePrivateAtomicDetailed(
    _ data: Data, to path: String
  ) -> Result<Void, WriteError> {
    let url = URL(fileURLWithPath: path)
    let dirURL = url.deletingLastPathComponent()
    do {
      try FileManager.default.createDirectory(
        at: dirURL, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
    } catch {
      return .failure(.beforeRename("cannot create directory: \(error.localizedDescription)"))
    }
    var existing = stat()
    if lstat(path, &existing) == 0, (existing.st_mode & S_IFMT) == S_IFLNK {
      return .failure(.beforeRename("refusing to replace a symlink"))
    }
    let tempPath =
      dirURL
      .appendingPathComponent(".\(url.lastPathComponent).\(UUID().uuidString)")
      .path
    let descriptor = open(
      tempPath, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0o600)
    guard descriptor >= 0 else {
      return .failure(.beforeRename(posixReason(errno)))
    }
    let writeResult = writeAll(descriptor, data: data)
    let chmodErrno: Int32 = fchmod(descriptor, 0o600) == 0 ? 0 : errno
    let syncErrno: Int32 = fsync(descriptor) == 0 ? 0 : errno
    let closeErrno: Int32 = close(descriptor) == 0 ? 0 : errno
    guard case .success = writeResult else {
      let reason: String
      if case .failure(let error) = writeResult {
        reason = error.message
      } else {
        reason = "write error"
      }
      unlink(tempPath)
      return .failure(.beforeRename(reason))
    }
    if let failedErrno = [chmodErrno, syncErrno, closeErrno].first(where: { $0 != 0 }) {
      unlink(tempPath)
      return .failure(.beforeRename(posixReason(failedErrno)))
    }
    guard rename(tempPath, path) == 0 else {
      let reason = posixReason(errno)
      unlink(tempPath)
      return .failure(.beforeRename(reason))
    }
    if case .failure(let reason) = fsyncDirectory(dirURL.path) {
      return .failure(.afterRename("file written, but directory sync failed: \(reason)"))
    }
    return .success(())
  }

  private static func fsyncDirectory(_ dirPath: String) -> Result<Void, LocalRecoveryError> {
    let descriptor = open(dirPath, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW)
    guard descriptor >= 0 else { return .failure(LocalRecoveryError(posixReason(errno))) }
    defer { close(descriptor) }
    guard fsync(descriptor) == 0 else { return .failure(LocalRecoveryError(posixReason(errno))) }
    return .success(())
  }

  private static func writeAll(
    _ descriptor: Int32, data: Data
  ) -> Result<Void, LocalRecoveryError> {
    data.withUnsafeBytes { rawBuffer in
      guard let base = rawBuffer.baseAddress else { return .success(()) }
      var written = 0
      while written < rawBuffer.count {
        let count = Darwin.write(
          descriptor, base.advanced(by: written), rawBuffer.count - written)
        if count < 0, errno == EINTR { continue }
        guard count > 0 else { return .failure(LocalRecoveryError(posixReason(errno))) }
        written += count
      }
      return .success(())
    }
  }

  private static func posixReason(_ code: Int32) -> String {
    String(cString: strerror(code))
  }
}
