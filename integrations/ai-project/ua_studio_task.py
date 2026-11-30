"""Run a bounded setup check in the selected local runtime. Secrets arrive by environment only."""
import os
import sys
import json

from newai_ua_bridge import NewAIUABridge
from ua_obs import LocalOBS
from ua_setup import discord_check
from ua_vts import VTS


def run(task):
    if task == 'provider':
        from workbench_client import Workbench
        agent = sys.argv[2] if len(sys.argv) > 2 else 'ua'
        client = Workbench(os.environ['NEWAI_SERVICE_TICKET'], 'preview', agent)
        if len(sys.argv) > 3 and sys.argv[3] == '--list':
            result = client.request('catalog')
        else:
            result = client.request('ready')
        return json.dumps(result, ensure_ascii=False, indent=2)
    if task == 'preview':
        from workbench_client import Workbench
        prompt = sys.stdin.buffer.read(4096).decode('utf-8')
        return Workbench(os.environ['NEWAI_SERVICE_TICKET'], 'preview', sys.argv[2]).request('answer', prompt=prompt)
    if task == 'model':
        with NewAIUABridge() as bridge:
            answer = ''.join(bridge.get_response('첫 리허설이에요. 유아답게 짧은 인사를 한 문장만 해 줘요.'))
        if not answer:
            raise RuntimeError('답변이 비어 있어요. 모델 설치를 확인해 주세요.')
        return answer
    if task == 'obs':
        with LocalOBS(os.environ['NEWAI_OBS_PORT'], os.getenv('NEWAI_OBS_PASSWORD', ''),
                      os.environ['NEWAI_OBS_SOURCE']) as obs:
            obs.check_source()
        return 'OBS에서 텍스트 소스를 확인했어요. 자막은 바꾸지 않았어요.'
    if task == 'sound':
        with NewAIUABridge(voice=True) as bridge:
            bridge.prepare_voice()
            bridge.read_aloud('안녕하세요. 지금은 시험 재생이에요.')
        return '시험 음성 재생을 마쳤어요.'
    if task in ('vts', 'vts-mouth', 'vts-gaze', 'vts-head'):
        with VTS(os.environ['NEWAI_VTS_PORT']) as vts:
            if task == 'vts':
                return vts.check_mapping()
            group = task[4:]
            vts.test_motion(group)
        return '신호를 보냈어요. 캐릭터가 움직이지 않았다면 모델 설정에서 해당 입력 매핑을 확인해 주세요.'
    if task == 'discord':
        return discord_check(os.getenv('DISCORD_BOT_TOKEN', ''))
    raise RuntimeError('지원하지 않는 점검이에요.')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        print(run(sys.argv[1]))
    except RuntimeError as error:
        print(str(error))
        sys.exit(1)
    except Exception:
        print('점검하지 못했어요. 연결할 프로그램을 열고 설치 단계를 확인해 주세요.')
        sys.exit(1)
