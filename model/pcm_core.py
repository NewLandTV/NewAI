"""Optional in-process PCM implementation. The portable path is the default."""
import ctypes as C
from functools import lru_cache
import os
from pathlib import Path
import sys


@lru_cache(maxsize=1)
def library():
    directory = Path(__file__).resolve().parents[1] / 'native/build'
    names = {'win32': 'newai_pcm.dll', 'darwin': 'libnewai_pcm.dylib'}
    name = names.get(sys.platform, 'libnewai_pcm.so')
    byte_ptr = C.POINTER(C.c_uint8)
    for folder in (directory / 'Release', directory):
        path = folder / name
        if not path.is_file():
            continue
        try:
            lib = C.CDLL(str(path))
            lib.newai_pcm_version.argtypes = []
            lib.newai_pcm_version.restype = C.c_int
            if lib.newai_pcm_version() != 1:
                continue
            lib.newai_stereo.argtypes = [C.POINTER(C.c_float), C.c_size_t, byte_ptr, C.c_size_t]
            lib.newai_stereo.restype = C.c_int
            lib.newai_levels.argtypes = [C.c_char_p, C.c_size_t, C.c_size_t, C.POINTER(C.c_double), C.c_size_t]
            lib.newai_levels.restype = C.c_int
            return lib
        except (OSError, AttributeError):
            continue
    return None


def waveform_numpy(waveform, np):
    mono = np.empty(len(waveform) * 2, dtype=np.float32)
    mono[::2] = waveform
    mono[1:-1:2] = (waveform[:-1] + waveform[1:]) * .5
    mono[-1] = waveform[-1]
    samples = np.clip(mono * 32767, -32768, 32767).astype('<i2')
    return np.repeat(samples, 2).tobytes()


def waveform_native(waveform, np, lib):
    samples = np.ascontiguousarray(waveform, dtype=np.float32)
    out = (C.c_uint8 * (len(samples) * 8))()
    if lib.newai_stereo(samples.ctypes.data_as(C.POINTER(C.c_float)), len(samples), out, len(out)):
        return bytes(out)
    return None


def waveform_pcm(waveform, np):
    if os.getenv('NEWAI_NATIVE') == '1' and (lib := library()):
        return waveform_native(waveform, np, lib) or waveform_numpy(waveform, np)
    return waveform_numpy(waveform, np)


def levels(pcm, window):
    if window <= 0 or not (lib := library()):
        return None
    count = (len(pcm) // 4 * 2 + window - 1) // window
    out = (C.c_double * count)()
    if lib.newai_levels(pcm, len(pcm), window, out, count):
        return out
    return None
