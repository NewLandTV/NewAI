"""Operator-gated broadcast relay. It does not import or dispatch Ai-project commands."""

import argparse
from contextlib import ExitStack
import os
import re
import subprocess
from time import monotonic, sleep
import unicodedata

from newai_ua_bridge import NewAIUABridge
from ua_obs import LocalOBS
from ua_vts import Motion, VTS


def viewer_question(message):
    if not isinstance(message, str) or not message.startswith('!ua '):
        return ''
    text = message[4:].strip()
    return text[:300] if text and not text.startswith(('/', '!')) else ''


def present(bridge, obs, question, approve, *, voice=False, motion=None):
    raw = ''.join(bridge.get_response(question))
    # Model output can echo chat. Never let terminal or bidi controls hide the draft or its prompt.
    answer = ' '.join(''.join(char for char in raw if not unicodedata.category(char).startswith('C')
                              or char in '\n\r\t').split())
    if not answer or not approve(answer):
        return False
    approved_at = monotonic()
    if obs is not None:
        obs.update_obs_text('Answer Text', answer)
    if voice:
        bridge.read_aloud(answer, motion=motion() if motion else None, approved_at=approved_at)
    return True


def preview(answer, *, public):
    print(f'유아 답변 초안: {answer}', flush=True)
    return not public or input('이 답만 자막/음성으로 내보내려면 ‘공개’를 입력하세요: ').strip() == '공개'


def handle_turn(bridge, obs, question, *, voice, public, motion=None):
    try:
        present(bridge, obs, question, lambda answer: preview(answer, public=public), voice=voice, motion=motion)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        print('이번 답을 내보내지 못했어요. 모델과 출력 연결을 확인해 주세요.', flush=True)


def follow(chat, bridge, obs, voice, motion=None):
    next_turn = 0.
    while chat.is_alive():
        question = ''
        for item in chat.get().sync_items():
            candidate = viewer_question(item.message)
            if candidate:
                question = candidate
        if question and monotonic() >= next_turn:
            handle_turn(bridge, obs, question, voice=voice, public=True, motion=motion)
            next_turn = monotonic() + 8
        sleep(1)


def rehearsal(bridge, obs=None, voice=False, motion=None):
    print('유아 리허설. /exit 종료 · /reset 문맥 지우기 · Ctrl+C 재생 중지 및 종료', flush=True)
    while True:
        text = input('질문: ').strip()
        if text == '/exit':
            break
        if text == '/reset':
            bridge.reset()
        elif text:
            handle_turn(bridge, obs, text, voice=voice, public=obs is not None or voice, motion=motion)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--video-id', help='YouTube video ID, optional (operator approval required).')
    parser.add_argument('--obs', action='store_true', help='Update the configured local OBS text source.')
    parser.add_argument('--voice', action='store_true', help='Play local synthetic voice via ffplay.')
    parser.add_argument('--vts', action='store_true', help='Animate the local VTube Studio model during approved voice.')
    args = parser.parse_args()
    if args.video_id and not re.fullmatch(r'[A-Za-z0-9_-]{11}', args.video_id):
        parser.error('YouTube 영상 ID 11글자를 입력하세요.')
    if args.vts and not args.voice:
        parser.error('VTube Studio 움직임은 --voice와 함께 사용해 주세요.')
    chat = None
    try:
        with ExitStack() as stack:
            obs = motion = None
            if args.obs:
                if 'NEWAI_OBS_PORT' not in os.environ and 'obs_port' not in os.environ:
                    # Compatibility with a separately configured Ai-project checkout.
                    try:
                        from dotenv import load_dotenv
                        load_dotenv()
                    except ImportError:
                        pass
                if os.getenv('obs_host') not in (None, '', 'localhost', '127.0.0.1'):
                    raise RuntimeError('테스트판 OBS 연결은 같은 컴퓨터에서만 지원해요.')
                obs = stack.enter_context(LocalOBS(os.getenv('NEWAI_OBS_PORT') or os.getenv('obs_port') or 4455,
                                                   os.getenv('NEWAI_OBS_PASSWORD', os.getenv('obs_password', '')),
                                                   os.getenv('NEWAI_OBS_SOURCE') or 'Answer Text'))
                obs.check_source()
            if args.vts:
                print('VTube Studio에서 NewAI 플러그인 허용을 선택하세요.', flush=True)
                vts = stack.enter_context(VTS(os.getenv('NEWAI_VTS_PORT', 8001)))
                motion = lambda: Motion(vts)
            bridge = stack.enter_context(NewAIUABridge(rehearsal=not args.video_id, voice=args.voice))
            print('유아 언어 모델을 준비하고 있어요.', flush=True)
            bridge.prepare_model()
            if args.voice:
                print('음성 엔진을 미리 준비하고 있어요. 소리는 아직 나가지 않아요.', flush=True)
                bridge.prepare_voice()
            if args.video_id:
                import pytchat

                chat = pytchat.create(video_id=args.video_id)
                follow(chat, bridge, obs, args.voice, motion)
            else:
                rehearsal(bridge, obs, args.voice, motion)
    except (KeyboardInterrupt, EOFError):
        pass
    except RuntimeError as error:
        parser.exit(1, f'{error}\n')
    except (OSError, ValueError, ImportError, subprocess.SubprocessError):
        parser.exit(1, '연결하지 못했어요. 출력 옵션, 모델 설치와 프로그램 실행 상태를 확인하세요.\n')
    finally:
        if chat is not None:
            chat.terminate()


if __name__ == '__main__':
    main()
