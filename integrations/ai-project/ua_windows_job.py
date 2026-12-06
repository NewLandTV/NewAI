"""Keep children in a Windows Job so stopping a check also stops its model/audio worker."""
import ctypes
from ctypes import wintypes as W
import os
import subprocess
import sys
from threading import Thread


class Basic(ctypes.Structure):
    _fields_ = [('per_process_time', ctypes.c_int64), ('per_job_time', ctypes.c_int64), ('flags', W.DWORD),
                ('min_memory', ctypes.c_size_t), ('max_memory', ctypes.c_size_t), ('limit', W.DWORD),
                ('affinity', ctypes.c_size_t), ('process_priority', W.DWORD), ('scheduling', W.DWORD)]


class Extended(ctypes.Structure):
    _fields_ = [('basic', Basic), ('io', ctypes.c_uint64 * 6), ('process_memory', ctypes.c_size_t),
                ('job_memory', ctypes.c_size_t), ('peak_process', ctypes.c_size_t), ('peak_job', ctypes.c_size_t)]


def run(command, forward_input=False, stream=False):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    for method, args, result in (
        ('CreateJobObjectW', [ctypes.c_void_p, W.LPCWSTR], W.HANDLE),
        ('SetInformationJobObject', [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD], W.BOOL),
        ('AssignProcessToJobObject', [W.HANDLE, W.HANDLE], W.BOOL), ('CloseHandle', [W.HANDLE], W.BOOL),
    ):
        function = getattr(kernel, method)
        function.argtypes, function.restype = args, result
    handle = kernel.CreateJobObjectW(None, None)
    limit = Extended()
    limit.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not kernel.SetInformationJobObject(handle, 9, ctypes.byref(limit), ctypes.sizeof(limit)):
            raise ctypes.WinError(ctypes.get_last_error())
        mode = '--launch-stream' if stream else '--launch-input' if forward_input else '--launch'
        with subprocess.Popen([sys.executable, __file__, mode, *command],
                              stdin=subprocess.PIPE, bufsize=0 if stream else -1) as gate:
            # The gate cannot spawn the task until it belongs to the job. If we die before this,
            # closing our pipe makes the gate exit without running anything.
            if not kernel.AssignProcessToJobObject(handle, int(gate._handle)):
                gate.stdin.close()
                raise ctypes.WinError(ctypes.get_last_error())
            gate.stdin.write(b'1')
            if stream:
                import msvcrt
                fd = sys.stdin.fileno()
                msvcrt.setmode(fd, os.O_BINARY)

                def relay():
                    try:
                        while block := os.read(fd, 4096):
                            while block:
                                block = block[gate.stdin.write(block):]
                    except (OSError, ValueError):
                        pass
                    finally:
                        try:
                            gate.stdin.close()
                        except (OSError, ValueError):
                            pass

                Thread(target=relay, daemon=True).start()
                return gate.wait()
            if forward_input:
                gate.stdin.write(sys.stdin.buffer.read(4096))
            gate.stdin.close()
            return gate.wait()
    finally:
        kernel.CloseHandle(handle)


if __name__ == '__main__':
    if sys.argv[1] in ('--launch', '--launch-input', '--launch-stream'):
        if sys.argv[1] == '--launch-stream':
            import msvcrt
            msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        if os.read(sys.stdin.fileno(), 1) != b'1':
            sys.exit(1)
        if sys.argv[1] == '--launch-stream':
            sys.exit(subprocess.call(sys.argv[2:]))
        if sys.argv[1] == '--launch-input':
            sys.exit(subprocess.run(sys.argv[2:], input=sys.stdin.buffer.read(4096)).returncode)
        sys.exit(subprocess.call(sys.argv[2:], stdin=subprocess.DEVNULL))
    if sys.argv[1] == '--input':
        sys.exit(run(sys.argv[2:], forward_input=True))
    if sys.argv[1] == '--stream':
        sys.exit(run(sys.argv[2:], stream=True))
    sys.exit(run(sys.argv[1:]))
