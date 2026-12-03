"""Explicit check of the project's published GitHub release; never update the app."""
import json
import re
from urllib.error import URLError
from urllib.request import Request, build_opener

from ua_setup import NoRedirect


RELEASES = 'https://github.com/NewLandTV/NewAI/releases'
LATEST = 'https://api.github.com/repos/NewLandTV/NewAI/releases/latest'


def key(version):
    if not isinstance(version, str) or not (match := re.fullmatch(r'v?(\d{1,5})\.(\d{1,5})\.(\d{1,5})(-dev)?', version)):
        raise ValueError('unknown release format')
    return (*map(int, match.groups()[:3]), int(match[4] is None))


def describe(current, latest):
    relation = key(current), key(latest)
    current, latest = 'v' + current.removeprefix('v'), 'v' + latest.removeprefix('v')
    if relation[0] < relation[1]:
        return f'현재 {current} · 최신 출시 {latest}. 출시 페이지에서 새 버전을 직접 받을 수 있어요.'
    if relation[0] > relation[1]:
        return f'현재 {current} · 최신 정식 출시 {latest}. 현재 버전이 더 앞서 있어요.'
    return f'현재 {current} · 게시된 최신 출시와 같아요.'


def check(current):
    try:
        request = Request(LATEST, headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'NewAI-desktop'})
        with build_opener(NoRedirect()).open(request, timeout=5) as response:
            raw = response.read(131073)
        if len(raw) > 131072:
            raise ValueError()
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get('draft') is not False or data.get('prerelease') is not False:
            raise ValueError()
        return describe(current, data.get('tag_name'))
    except (OSError, URLError, ValueError):
        raise RuntimeError(f'현재 v{current} · 최신 버전을 확인하지 못했어요. 인터넷을 확인하거나 출시 페이지를 여세요.') from None
