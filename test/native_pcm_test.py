"""Run on the platform's compiled library, not just the Python fallback."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'model'), str(ROOT / 'integrations/ai-project')]
import pcm_core
from ua_vts import pcm_levels, python_pcm_levels


class NativePcmTests(unittest.TestCase):
    def test_compiled_core_matches_prod_paths(self):
        lib = pcm_core.library()
        self.assertIsNotNone(lib, 'compile native/build before running the native check')
        rng = np.random.default_rng(2026)
        for frames in (1, 59, 1201, 48000):
            wave = rng.uniform(-1.25, 1.25, frames).astype(np.float32)
            wave[::3] *= .03
            baseline = pcm_core.waveform_numpy(wave, np)
            self.assertEqual(pcm_core.waveform_native(wave, np, lib), baseline)
            pcm = baseline + b'\x05\x06\x07'
            for step in (.025, .01):
                with patch.dict(os.environ, {'NEWAI_NATIVE': '1'}):
                    np.testing.assert_allclose(list(pcm_levels(pcm, step)), list(python_pcm_levels(pcm, step)), rtol=0, atol=1e-12)

    def test_unavailable_dll_preserves_portable_sound(self):
        wave = np.array([-1, -.1, 0, .1, 1], dtype=np.float32)
        with patch.dict(os.environ, {'NEWAI_NATIVE': '1'}), patch.object(pcm_core, 'library', return_value=None):
            self.assertEqual(pcm_core.waveform_pcm(wave, np), pcm_core.waveform_numpy(wave, np))


if __name__ == '__main__':
    unittest.main()
