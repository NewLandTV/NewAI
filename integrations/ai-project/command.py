"""Install as src/commands/newai_ua/__init__.py in Ai-project."""

import json
import os
from pathlib import Path

from newai_ua_bridge import NewAIUABridge
from ua_broadcast import rehearsal


def create_provider():
    """Ai Studio model factory: use as a context manager with get_response(message)."""
    link = Path(__file__).with_name('newai_link.json')
    if not link.is_file():
        return NewAIUABridge(rehearsal=True)
    root = json.loads(link.read_text(encoding='utf-8'))['newai_root']
    pref = (Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'NewAI' if os.name == 'nt' else
            Path.home() / '.config' / 'newai') / 'studio-dev.json'
    try:
        preset = json.loads(pref.read_text(encoding='utf-8')).get('preset')
    except (ValueError, OSError, AttributeError):
        preset = None
    preset = os.getenv('NEWAI_UA_PRESET') or preset
    return NewAIUABridge(rehearsal=True, root=root,
                         preset=preset if preset in ('fast', 'balanced', 'quality') else None)


def run():
    try:
        with create_provider() as bridge:
            rehearsal(bridge)
    except (KeyboardInterrupt, EOFError):
        pass
    except (OSError, ValueError, RuntimeError) as error:
        print(f'유아 리허설을 실행하지 못했어요: {error}')
