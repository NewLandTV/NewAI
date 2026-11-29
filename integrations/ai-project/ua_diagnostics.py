"""Opt-in metadata only. Never send arbitrary strings or payloads to stderr."""
import json
import os
import sys


EVENTS = {'tts_warm', 'tts_sequential', 'answer', 'voice_ready', 'voice_done', 'voice_cancel',
          'caption_failed', 'playback_clock_missing',
          'vts_permission_wait', 'vts_connected', 'vts_motion', 'vts_inputs_restored', 'vts_mouth_restored',
          'vts_no_dependency', 'vts_port',
          'vts_offline', 'vts_api_off', 'vts_auth', 'vts_auth_pending', 'vts_auth_timeout',
          'vts_no_model', 'vts_missing_input', 'vts_conflict', 'vts_timeout', 'vts_disconnected',
          'vts_protocol', 'vts_rejected', 'vts_internal',
          'auto_ready', 'auto_retry', 'auto_blocked', 'auto_filter_error', 'auto_generation_error',
          'auto_output_error', 'auto_sent', 'auto_ended'}
METRICS = {'ms', 'first_ms', 'chars', 'chunks', 'error_id'}


def diagnostic(event, **metrics):
    if os.getenv('NEWAI_LOG') != 'debug' or event not in EVENTS:
        return
    values = {key: value for key, value in metrics.items() if key in METRICS and
              type(value) is int and 0 <= value <= 3_600_000}
    print(json.dumps({'newai': event, **values}), file=sys.stderr, flush=True)
