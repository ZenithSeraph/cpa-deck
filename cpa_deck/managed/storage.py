"""Installation-only checks. Measure current mounts without allocating probe files."""

import errno
import os
from pathlib import Path
import sqlite3


class StorageError(RuntimeError):
    """Only a fixed reason and destination label may leave the installer."""

    def __init__(self, reason, area=""):
        super().__init__(reason)
        self.reason = reason
        self.area = area


REASONS = {
    "space": "可用空间不足",
    "files": "文件系统可用 inode 不足",
    "quota": "磁盘配额已用尽",
    "access": "安装目录只读或无权访问",
    "unknown": "无法确认可用空间",
}


def reason(exc):
    if isinstance(exc, StorageError):
        return exc.reason
    if isinstance(exc, OSError):
        if exc.errno == errno.ENOSPC:
            return "space"
        if exc.errno == getattr(errno, "EDQUOT", -1):
            return "quota"
        if exc.errno == errno.EROFS or (exc.filename and exc.errno in (errno.EACCES, errno.EPERM)):
            return "access"
    if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
        return "space"
    return ""


def command_failure(stderr):
    """Classify only known local storage diagnostics. Never echo subprocess output."""
    for phrase, code in (
        (b"Disk quota exceeded", "quota"),
        (b"No space left on device", "space"),
        (b"Read-only file system", "access"),
    ):
        if phrase in (stderr or b""):
            raise StorageError(code)


def _measure(path):
    path = Path(path)
    while True:
        try:
            info = path.stat()
            break
        except FileNotFoundError:
            if path == path.parent:
                raise
            path = path.parent
    if not hasattr(os, "statvfs"):
        import shutil

        return info.st_dev, shutil.disk_usage(path).free, None
    volume = os.statvfs(path)
    if volume.f_flag & os.ST_RDONLY:
        raise StorageError("access")
    block = volume.f_frsize or volume.f_bsize
    if block <= 0 or volume.f_bavail < 0:
        raise StorageError("unknown")
    files = volume.f_favail if volume.f_files and volume.f_favail >= 0 else None
    return info.st_dev, volume.f_bavail * block, files


def check(needs):
    """Add simultaneous writes on the same device. Estimates do not reserve space."""
    devices = {}
    for area, path, size, entries in needs:
        try:
            device, available, files = _measure(path)
        except (OSError, StorageError) as exc:
            code = "access" if isinstance(exc, PermissionError) else reason(exc) or "unknown"
            raise StorageError(code, area) from None
        used, count, free, remaining, label = devices.get(device, (0, 0, available, files, area))
        free = min(free, available)
        if files is not None:
            remaining = files if remaining is None else min(remaining, files)
        if label != area:
            label = "shared"
        if size + used > free:
            raise StorageError("space", area if size > available else label)
        if remaining is not None and count + entries > remaining:
            raise StorageError("files", area if files is not None and entries > files else label)
        devices[device] = used + size, count + entries, free, remaining, label


def pool_needs(data, web, keeper, config, system, plugin_bytes, page_bytes, temporary):
    # The plugin file and a working copy can coexist. Count that copy only
    # once even if /tmp and the pool are on the same filesystem.
    return [
        ("data", data, plugin_bytes, 7),
        ("web", web, page_bytes, 2),
        ("data", keeper, 1, 5),
        ("data", config, 1, 2),
        ("data", system, 1, 2),
        ("temp", temporary, plugin_bytes, 1),
    ]
