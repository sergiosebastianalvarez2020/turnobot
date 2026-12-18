"""Coordinación multiplataforma de escrituras y snapshots del directorio media."""

from __future__ import annotations

import ctypes
import errno
import math
import os
import stat
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO


class MediaLockError(RuntimeError):
    """El bloqueo de media no se pudo adquirir de forma segura."""


class MediaLockTimeoutError(MediaLockError):
    """Expiró el tiempo de espera al intentar adquirir el lock de media."""


class _LockState:
    def __init__(self) -> None:
        self.condition = threading.Condition()
        self.readers = 0
        self.reader_owners: dict[int, int] = {}
        self.waiting_writers = 0
        self.writer_active = False
        self.writer_owner: int | None = None
        self.writer_depth = 0
        self.shared_acquiring = False
        self.handle: BinaryIO | None = None
        self.gate_handle: BinaryIO | None = None


_states: dict[str, _LockState] = {}
_states_guard = threading.Lock()
_windows_lock_regions: dict[int, ctypes.Structure] = {}
_windows_lock_regions_guard = threading.Lock()
_LOCK_POLL_INTERVAL_SECONDS = 0.05
_INTERACTIVE_TIMEOUT_ENV = "TURNOBOT_MEDIA_LOCK_INTERACTIVE_TIMEOUT_SECONDS"
_LONG_OPERATION_TIMEOUT_ENV = "TURNOBOT_MEDIA_LOCK_LONG_TIMEOUT_SECONDS"
_DEFAULT_INTERACTIVE_TIMEOUT_SECONDS = 30.0
_DEFAULT_LONG_OPERATION_TIMEOUT_SECONDS = 300.0


class _WindowsOverlapped(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", ctypes.c_uint32),
        ("OffsetHigh", ctypes.c_uint32),
        ("hEvent", ctypes.c_void_p),
    ]


def _resolve_configured_path(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if path.drive and not path.is_absolute():
        raise MediaLockError(f"La ruta relativa no puede incluir una unidad incompleta: {path}")
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[1] / path
    try:
        path_stat = path.lstat()
    except FileNotFoundError:
        pass
    except NotADirectoryError as exc:
        raise MediaLockError(
            f"La ruta configurada contiene un componente que no es directorio: {path}"
        ) from exc
    else:
        if _is_symlink_or_reparse_point(path_stat):
            raise MediaLockError(f"La ruta configurada no puede ser un symlink: {path}")
    return path.resolve()


def _is_symlink_or_reparse_point(path_stat: os.stat_result) -> bool:
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    attributes = getattr(path_stat, "st_file_attributes", 0)
    return stat.S_ISLNK(path_stat.st_mode) or bool(attributes & reparse_flag)


def _resolve_timeout(
    explicit_timeout: float | None, env_name: str, default: float
) -> tuple[float, float]:
    raw_timeout: float | str
    if explicit_timeout is not None:
        raw_timeout = explicit_timeout
    else:
        raw_timeout = os.getenv(env_name, str(default))
    try:
        timeout = float(raw_timeout)
    except (TypeError, ValueError) as exc:
        raise MediaLockError(f"Timeout de lock inválido en {env_name}: {raw_timeout!r}") from exc
    if not math.isfinite(timeout) or timeout <= 0:
        raise MediaLockError(
            f"Timeout de lock en {env_name} debe ser un número finito mayor que cero"
        )
    return timeout, time.monotonic() + timeout


def _timeout_error(path: Path, timeout_seconds: float) -> MediaLockTimeoutError:
    return MediaLockTimeoutError(
        f"Timeout de {timeout_seconds:g}s al adquirir el lock de media: {path}"
    )


def _wait_for_lock_retry(path: Path, deadline: float, timeout_seconds: float) -> None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _timeout_error(path, timeout_seconds)
    time.sleep(min(_LOCK_POLL_INTERVAL_SECONDS, remaining))


def _wait_for_condition(
    condition: threading.Condition, path: Path, deadline: float, timeout_seconds: float
) -> None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _timeout_error(path, timeout_seconds)
    condition.wait(remaining)


def resolve_media_dir(media_dir: str | Path | None = None) -> Path:
    """Resolve the single configured media root and reject per-process overrides."""
    raw_media = os.getenv("TURNOBOT_MEDIA_DIR")
    if raw_media is not None and not raw_media.strip():
        raise MediaLockError("TURNOBOT_MEDIA_DIR está definida pero vacía")
    configured_media = raw_media.strip() if raw_media is not None else ""
    if configured_media:
        media_root = _resolve_configured_path(configured_media)
        if media_dir is not None and _resolve_configured_path(media_dir) != media_root:
            raise MediaLockError(
                "La ruta solicitada no coincide con TURNOBOT_MEDIA_DIR: "
                f"{_resolve_configured_path(media_dir)} != {media_root}"
            )
    elif media_dir is not None:
        media_root = _resolve_configured_path(media_dir)
    else:
        media_root = (Path.home() / ".turnobot" / "media").resolve()

    project_root = Path(__file__).resolve().parents[1]
    if media_root == project_root or project_root in media_root.parents:
        raise MediaLockError("TURNOBOT_MEDIA_DIR no puede estar dentro del repositorio")
    return media_root


def media_lock_path(media_dir: str | Path | None = None) -> Path:
    """Resolve the one lock file for the configured media root.

    An omitted lock variable has a deterministic location next to the media root;
    it never falls back to a second, process-specific directory.
    """
    media_root = resolve_media_dir(media_dir)
    expected = media_root.parent / ".media.lock"
    raw_lock = os.getenv("TURNOBOT_MEDIA_LOCK_PATH")
    if raw_lock is not None and not raw_lock.strip():
        raise MediaLockError("TURNOBOT_MEDIA_LOCK_PATH está definida pero vacía")
    configured_lock = raw_lock.strip() if raw_lock is not None else ""
    if configured_lock:
        configured_path = _resolve_configured_path(configured_lock)
        if configured_path != expected:
            raise MediaLockError(
                "TURNOBOT_MEDIA_LOCK_PATH no coincide con la ruta canónica "
                f"{expected}: {configured_path}"
            )
    path = expected
    project_root = Path(__file__).resolve().parents[1]
    if path == project_root or project_root in path.parents:
        raise MediaLockError("La ruta canónica del lock no puede estar dentro del repositorio")
    if path == media_root or media_root in path.parents:
        raise MediaLockError("El archivo de lock debe estar fuera del directorio de media")
    return path


def restore_journal_path(media_dir: str | Path) -> Path:
    root = Path(media_dir).expanduser().resolve()
    return root.parent / f".{root.name}.restore-journal.json"


def _state_for(path: Path) -> _LockState:
    key = os.path.normcase(str(path.resolve()))
    with _states_guard:
        return _states.setdefault(key, _LockState())


def _open_lock_file(path: Path) -> BinaryIO:
    if path.parent.is_symlink() or path.is_symlink():
        raise MediaLockError(f"La ruta del lock no puede ser un symlink: {path}")
    try:
        path.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(path, flags, 0o600)
        try:
            file_stat = os.fstat(descriptor)
            if not stat.S_ISREG(file_stat.st_mode):
                raise MediaLockError(f"El archivo de lock no es regular: {path}")
            if os.name != "nt" and stat.S_IMODE(file_stat.st_mode) & 0o077:
                raise MediaLockError(
                    f"Permisos inseguros en el archivo de lock {path}; se requiere modo 0600"
                )
            if file_stat.st_size == 0:
                os.lseek(descriptor, 0, os.SEEK_SET)
                os.write(descriptor, b"\0")
            return os.fdopen(descriptor, "r+b", buffering=0)
        except BaseException:
            os.close(descriptor)
            raise
    except MediaLockError:
        raise
    except OSError as exc:
        raise MediaLockError(f"No se pudo crear o abrir el archivo de lock {path}: {exc}") from exc


def _lock_file_windows(
    handle: BinaryIO, *, exclusive: bool, deadline: float, timeout_seconds: float, lock_path: Path
) -> None:
    import msvcrt

    kernel32 = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)
    lock_file_ex = kernel32.LockFileEx
    lock_file_ex.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.POINTER(_WindowsOverlapped),
    ]
    lock_file_ex.restype = ctypes.c_int
    flags = 0x00000001 | (0x00000002 if exclusive else 0)
    while True:
        if time.monotonic() >= deadline:
            raise _timeout_error(lock_path, timeout_seconds)
        overlapped = _WindowsOverlapped()
        if lock_file_ex(
            getattr(msvcrt, "get_osfhandle")(handle.fileno()),
            flags,
            0,
            1,
            0,
            ctypes.byref(overlapped),
        ):
            with _windows_lock_regions_guard:
                _windows_lock_regions[handle.fileno()] = overlapped
            return
        error = getattr(ctypes, "get_last_error")()
        if error != 33:  # ERROR_LOCK_VIOLATION: another process owns this range.
            message = getattr(ctypes, "FormatError")(error)
            raise MediaLockError(
                f"No se pudo adquirir el lock {lock_path} con LockFileEx: {message}"
            )
        _wait_for_lock_retry(lock_path, deadline, timeout_seconds)


def _lock_file_posix(
    handle: BinaryIO, *, exclusive: bool, deadline: float, timeout_seconds: float, lock_path: Path
) -> None:
    try:
        fcntl = __import__("fcntl")
    except ImportError as exc:
        raise MediaLockError(f"Locks compartidos no soportados en {sys.platform}") from exc

    operation = (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB
    while True:
        if time.monotonic() >= deadline:
            raise _timeout_error(lock_path, timeout_seconds)
        try:
            fcntl.flock(handle.fileno(), operation)
            return
        except InterruptedError:
            continue
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                raise MediaLockError(
                    f"No se pudo adquirir el lock {lock_path} con flock: {exc}"
                ) from exc
            _wait_for_lock_retry(lock_path, deadline, timeout_seconds)


def _lock_file(
    handle: BinaryIO, *, exclusive: bool, deadline: float, timeout_seconds: float, lock_path: Path
) -> None:
    if os.name == "nt":
        _lock_file_windows(
            handle,
            exclusive=exclusive,
            deadline=deadline,
            timeout_seconds=timeout_seconds,
            lock_path=lock_path,
        )
        return
    _lock_file_posix(
        handle,
        exclusive=exclusive,
        deadline=deadline,
        timeout_seconds=timeout_seconds,
        lock_path=lock_path,
    )


def _unlock_file(handle: BinaryIO) -> None:
    try:
        if os.name == "nt":
            fd = handle.fileno()
            with _windows_lock_regions_guard:
                overlapped = _windows_lock_regions.pop(fd, None)
            if overlapped is not None:
                import msvcrt

                kernel32 = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)
                unlock_file_ex = kernel32.UnlockFileEx
                unlock_file_ex.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_uint32,
                    ctypes.c_uint32,
                    ctypes.c_uint32,
                    ctypes.POINTER(_WindowsOverlapped),
                ]
                unlock_file_ex.restype = ctypes.c_int
                if not unlock_file_ex(
                    getattr(msvcrt, "get_osfhandle")(fd), 0, 1, 0, ctypes.byref(overlapped)
                ):
                    error = getattr(ctypes, "get_last_error")()
                    raise OSError(
                        error, f"UnlockFileEx failed: {getattr(ctypes, 'FormatError')(error)}"
                    )
        else:
            fcntl = __import__("fcntl")

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _acquire_shared(state: _LockState, path: Path, deadline: float, timeout_seconds: float) -> None:
    thread_id = threading.get_ident()
    with state.condition:
        if state.reader_owners.get(thread_id, 0):
            state.readers += 1
            state.reader_owners[thread_id] += 1
            return
        while state.writer_active or state.waiting_writers or state.shared_acquiring:
            _wait_for_condition(state.condition, path, deadline, timeout_seconds)
        if state.readers:
            state.readers += 1
            state.reader_owners[thread_id] = 1
            return
        state.shared_acquiring = True

    gate: BinaryIO | None = None
    handle: BinaryIO | None = None
    try:
        gate_path = path.with_name(f"{path.name}.gate")
        gate = _open_lock_file(gate_path)
        try:
            # Serialize admission so a waiting backup can close the gate to new writers.
            _lock_file(
                gate,
                exclusive=True,
                deadline=deadline,
                timeout_seconds=timeout_seconds,
                lock_path=gate_path,
            )
        except BaseException:
            gate.close()
            raise
        try:
            handle = _open_lock_file(path)
            try:
                _lock_file(
                    handle,
                    exclusive=False,
                    deadline=deadline,
                    timeout_seconds=timeout_seconds,
                    lock_path=path,
                )
            except BaseException:
                handle.close()
                raise
        finally:
            _unlock_file(gate)
    except BaseException:
        if handle is not None and not handle.closed:
            _unlock_file(handle)
        with state.condition:
            state.shared_acquiring = False
            state.condition.notify_all()
        raise

    assert handle is not None
    with state.condition:
        state.handle = handle
        state.readers = 1
        state.reader_owners[thread_id] = 1
        state.shared_acquiring = False
        state.condition.notify_all()


def _release_shared(state: _LockState) -> None:
    thread_id = threading.get_ident()
    with state.condition:
        owner_depth = state.reader_owners.get(thread_id, 0)
        if state.readers <= 0 or owner_depth <= 0:
            raise MediaLockError("Se intentó liberar un lock compartido no adquirido")
        state.readers -= 1
        if owner_depth == 1:
            del state.reader_owners[thread_id]
        else:
            state.reader_owners[thread_id] = owner_depth - 1
        if state.readers:
            return
        handle = state.handle
        state.handle = None
        try:
            if handle is not None:
                _unlock_file(handle)
        finally:
            state.condition.notify_all()


def _acquire_exclusive(
    state: _LockState, path: Path, deadline: float, timeout_seconds: float
) -> tuple[BinaryIO, bool]:
    thread_id = threading.get_ident()
    with state.condition:
        if state.reader_owners.get(thread_id, 0):
            raise MediaLockError("No se permite convertir un lock compartido en exclusivo")
        if state.writer_owner == thread_id:
            if state.handle is None:
                raise MediaLockError("Estado interno inválido del lock exclusivo")
            state.writer_depth += 1
            return state.handle, True
        state.waiting_writers += 1
        try:
            while state.writer_active or state.readers or state.shared_acquiring:
                _wait_for_condition(state.condition, path, deadline, timeout_seconds)
            state.writer_active = True
            state.writer_owner = thread_id
            state.writer_depth = 1
        finally:
            state.waiting_writers -= 1
            state.condition.notify_all()

    gate: BinaryIO | None = None
    try:
        gate_path = path.with_name(f"{path.name}.gate")
        gate = _open_lock_file(gate_path)
        try:
            _lock_file(
                gate,
                exclusive=True,
                deadline=deadline,
                timeout_seconds=timeout_seconds,
                lock_path=gate_path,
            )
        except BaseException:
            gate.close()
            raise
        handle = _open_lock_file(path)
        try:
            _lock_file(
                handle,
                exclusive=True,
                deadline=deadline,
                timeout_seconds=timeout_seconds,
                lock_path=path,
            )
        except BaseException:
            handle.close()
            raise
        state.handle = handle
        state.gate_handle = gate
        return handle, False
    except BaseException:
        if gate is not None and not gate.closed:
            _unlock_file(gate)
        with state.condition:
            state.writer_active = False
            state.writer_owner = None
            state.writer_depth = 0
            state.condition.notify_all()
        raise


def _release_exclusive(state: _LockState, handle: BinaryIO, reentrant: bool) -> None:
    if reentrant:
        with state.condition:
            if state.writer_owner != threading.get_ident() or state.writer_depth < 2:
                raise MediaLockError("Se intentó liberar un lock exclusivo no adquirido")
            state.writer_depth -= 1
        return
    try:
        _unlock_file(handle)
    finally:
        with state.condition:
            gate = state.gate_handle
            state.handle = None
            state.gate_handle = None
        try:
            if gate is not None:
                _unlock_file(gate)
        finally:
            with state.condition:
                state.writer_active = False
                state.writer_owner = None
                state.writer_depth = 0
                state.condition.notify_all()


def _reset_after_fork() -> None:
    global _states, _states_guard
    for state in _states.values():
        for handle in (state.handle, state.gate_handle):
            if handle is not None:
                try:
                    handle.close()
                except OSError:
                    pass
    _states = {}
    _states_guard = threading.Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_after_fork)


@contextmanager
def shared_media_write_lock(
    media_dir: str | Path | None = None, *, timeout_seconds: float | None = None
) -> Iterator[None]:
    """Lock compartido para una operación de escritura de la aplicación.

    Varios escritores pueden operar simultáneamente. Un lock exclusivo espera
    a que terminen y, una vez en espera, impide que se cuelen nuevos escritores.
    """
    timeout, deadline = _resolve_timeout(
        timeout_seconds, _INTERACTIVE_TIMEOUT_ENV, _DEFAULT_INTERACTIVE_TIMEOUT_SECONDS
    )
    path = media_lock_path(media_dir)
    state = _state_for(path)
    _acquire_shared(state, path, deadline, timeout)
    try:
        journal = restore_journal_path(resolve_media_dir(media_dir))
        if journal.exists():
            raise MediaLockError(
                f"Hay una restauración de media pendiente; requiere recuperación: {journal}"
            )
        yield
    finally:
        _release_shared(state)


@contextmanager
def exclusive_media_lock(
    media_dir: str | Path | None = None,
    *,
    allow_pending_restore: bool = False,
    timeout_seconds: float | None = None,
) -> Iterator[None]:
    """Lock exclusivo para backup/restauración del árbol completo de media."""
    timeout, deadline = _resolve_timeout(
        timeout_seconds, _LONG_OPERATION_TIMEOUT_ENV, _DEFAULT_LONG_OPERATION_TIMEOUT_SECONDS
    )
    path = media_lock_path(media_dir)
    state = _state_for(path)
    handle, reentrant = _acquire_exclusive(state, path, deadline, timeout)
    try:
        if not allow_pending_restore:
            journal = restore_journal_path(resolve_media_dir(media_dir))
            if journal.exists():
                raise MediaLockError(
                    f"Hay una restauración de media pendiente; requiere recuperación: {journal}"
                )
        yield
    finally:
        _release_exclusive(state, handle, reentrant)
