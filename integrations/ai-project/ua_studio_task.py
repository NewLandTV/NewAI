"""Run a bounded setup check in the selected local runtime. Secrets arrive by environment only."""
import os
import sys

from newai_ua_bridge import NewAIUABridge
from ua_obs import LocalOBS
from ua_setup import discord_check
from ua_vts import VTS


def run(task):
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
            bridge.read_aloud('안녕하세요, 유아예요. 지금은 시험 재생이에요.')
        return '시험 음성 재생을 마쳤어요.'
    if task == 'vts':
        with VTS(os.environ['NEWAI_VTS_PORT']) as vts:
            count = len(vts.controls)
        return f'VTube Studio에 연결했어요. 입력 {count}개가 보이지만 실제 모델 매핑은 아직 확인하지 않았어요.'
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
