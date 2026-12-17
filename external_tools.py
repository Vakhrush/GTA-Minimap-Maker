"""Bounded execution of the Windows command line tools used during export."""

import locale
import os
import subprocess
import tempfile
import time
from contextlib import ExitStack


def _windows_command(command, timeout, streams):
    # Assign the suspended launcher to a private job before it can spawn Java.
    # Only processes in this job are stopped when a stage times out.
    import _winapi as win
    import ctypes as ct
    from ctypes import wintypes as wt
    import msvcrt

    kernel = ct.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateJobObjectW
    create.argtypes = (ct.c_void_p, wt.LPCWSTR)
    create.restype = wt.HANDLE
    assign = kernel.AssignProcessToJobObject
    assign.argtypes = (wt.HANDLE, wt.HANDLE)
    resume = kernel.ResumeThread
    resume.argtypes = (wt.HANDLE,)
    resume.restype = wt.DWORD
    terminate = kernel.TerminateJobObject
    terminate.argtypes = (wt.HANDLE, wt.UINT)
    query = kernel.QueryInformationJobObject
    query.argtypes = (wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD, ct.c_void_p)

    class Accounting(ct.Structure):
        _fields_ = [('times', ct.c_int64 * 4), ('faults', wt.DWORD), ('total', wt.DWORD),
                    ('active', wt.DWORD), ('terminated', wt.DWORD)]

    with ExitStack() as cleanup:
        job = create(None, None)
        if not job:
            raise ct.WinError(ct.get_last_error())
        cleanup.callback(win.CloseHandle, job)
        startup = subprocess.STARTUPINFO()
        startup.dwFlags = win.STARTF_USESTDHANDLES
        current = win.GetCurrentProcess()
        with ExitStack() as duplicates:
            handles = []
            for stream in streams:
                handle = win.DuplicateHandle(current, msvcrt.get_osfhandle(stream.fileno()),
                                             current, 0, True, win.DUPLICATE_SAME_ACCESS)
                duplicates.callback(win.CloseHandle, handle)
                handles.append(handle)
            startup.hStdInput, startup.hStdOutput, startup.hStdError = handles
            startup.lpAttributeList = {'handle_list': handles}
            suspended = 0x00000004  # CREATE_SUSPENDED
            process, thread, _, _ = win.CreateProcess(
                command[0], subprocess.list2cmdline(command), None, None, True,
                suspended | subprocess.CREATE_NO_WINDOW, None, None, startup)
        cleanup.callback(win.CloseHandle, process)
        cleanup.callback(win.CloseHandle, thread)
        if not assign(job, process):
            error = ct.WinError(ct.get_last_error())
            win.TerminateProcess(process, 1)
            raise error
        try:
            if resume(thread) == 0xffffffff:
                raise ct.WinError(ct.get_last_error())
            deadline = time.monotonic() + timeout
            # Some launchers return before the JVM has finished writing output.
            info = Accounting()
            while True:
                if not query(job, 1, ct.byref(info), ct.sizeof(info), None):
                    raise ct.WinError(ct.get_last_error())
                if not info.active:
                    break
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(command, timeout)
                yield None  # Let Blender handle Esc and Cancel while the tool runs.
            return win.GetExitCodeProcess(process)
        except BaseException:
            if not terminate(job, 1):
                raise ct.WinError(ct.get_last_error())
            win.WaitForSingleObject(process, 2000)
            raise


def complete(steps):
    """System scripts and background tests use the same pipeline without a UI timer."""
    try:
        while True:
            if next(steps) is None:
                time.sleep(0.02)
    except StopIteration as done:
        return done.value
    finally:
        steps.close()


def run_external(command, *, timeout, label):
    return complete(external_steps(command, timeout=timeout, label=label))


def external_steps(command, *, timeout, label):
    """Keep output off pipes so a child cannot stall cleanup by holding a pipe open."""
    try:
        if os.name != 'nt':
            return subprocess.run(command, capture_output=True, timeout=timeout)
        with (open(os.devnull, 'rb') as stdin, tempfile.TemporaryFile() as out,
              tempfile.TemporaryFile() as err):
            code = yield from _windows_command(command, timeout, (stdin, out, err))
            out.seek(0)
            err.seek(0)
            return subprocess.CompletedProcess(command, code, out.read(), err.read())
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f'{label} timed out after {timeout:g} seconds.') from exc
    except OSError as exc:
        raise RuntimeError(f'Could not run {label}: {exc}') from exc


def decode_output(output):
    try:
        return output.decode("utf-8")
    except UnicodeDecodeError:
        return output.decode(locale.getencoding(), errors="replace")
