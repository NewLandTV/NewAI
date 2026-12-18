"""Overlapping syntheses share one runtime process, and every reply reaches the thread that asked for it."""

import base64
from pathlib import Path
import sys
from threading import Thread
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'integrations/ai-project'))
from newai_ua_bridge import Worker

DOUBLE = ROOT / 'test/fixtures/speech_double.py'


class OverlappingSpeechTest(unittest.TestCase):
    def worker(self, workers=2):
        worker = Worker([sys.executable, '-u', str(DOUBLE), '--workers', str(workers)], ROOT)
        self.addCleanup(worker.close)
        return worker

    @staticmethod
    def ask(worker, text, results):
        def run():
            try:
                reply = worker.exchange_overlapping({'operation': 'tts', 'text': text}, 'speech', 20)
                results[text] = base64.b64decode(reply['text'])
            except RuntimeError as error:
                results[text] = error
        thread = Thread(target=run)
        thread.start()
        return thread

    def test_replies_return_to_their_askers_when_they_finish_out_of_order(self):
        worker = self.worker()
        results = {}
        slow = self.ask(worker, 'slow', results)
        time.sleep(.3)
        fast = self.ask(worker, 'fast', results)
        for thread in (slow, fast):
            thread.join(30)
        self.assertEqual(results, {'slow': b'slow', 'fast': b'fast'})

    def test_two_syntheses_are_inside_the_model_at_the_same_time(self):
        worker = self.worker()
        results = {}
        threads = [self.ask(worker, f'pair{index}', results) for index in range(2)]
        for thread in threads:
            thread.join(30)
        self.assertEqual(results, {'pair0': b'pair0', 'pair1': b'pair1'})

    def test_one_request_at_a_time_still_works_beside_the_numbered_ones(self):
        worker = self.worker()
        self.assertEqual(worker.exchange_data({'operation': 'warm'}, 'warmed', 20)['type'], 'warmed')
        results = {}
        self.ask(worker, 'single', results).join(30)
        self.assertEqual(results, {'single': b'single'})
        self.assertEqual(worker.exchange_data({'operation': 'warm', 'listen': True}, 'warmed', 20)['type'], 'warmed')
        stt = worker.exchange_data({'operation': 'stt', 'pcm': ''}, 'speech', 20)
        self.assertEqual(stt['text'], 'loads=1')

    def test_a_worker_that_ends_releases_askers_and_refuses_new_ones(self):
        worker = self.worker()
        results = {}
        waiting = self.ask(worker, 'slow', results)
        time.sleep(.3)
        started = time.monotonic()
        worker.close()
        waiting.join(10)
        self.assertFalse(waiting.is_alive())
        self.assertLess(time.monotonic() - started, 10)
        self.assertIsInstance(results['slow'], RuntimeError)
        with self.assertRaises(RuntimeError):
            worker.exchange_overlapping({'operation': 'tts', 'text': 'late'}, 'speech', 5)


if __name__ == '__main__':
    unittest.main()
