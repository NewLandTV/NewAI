"""Opt-in metadata only. Never send arbitrary strings or payloads to stderr."""
import json
import os
import sys


EVENTS = {'tts_warm', 'answer', 'voice_ready', 'voice_done', 'voice_cancel', 'vts_unavailable'}
METRICS = {'ms', 'first_ms', 'chars', 'chunks'}


def diagnostic(event, **metrics):
    if os.getenv('NEWAI_LOG') != 'debug' or event not in EVENTS:
        return
    values = {key: value for key, value in metrics.items() if key in METRICS and
              type(value) is int and 0 <= value <= 3_600_000}
    print(json.dumps({'newai': event, **values}), file=sys.stderr, flush=True)
