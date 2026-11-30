"""Manual or explicitly opted-in filtered broadcast relay; never dispatches Ai-project commands."""

import argparse
from contextlib import ExitStack
import os
import re
import subprocess
from time import monotonic, sleep, time
import unicodedata

from newai_ua_bridge import NewAIUABridge
from ua_diagnostics import diagnostic
from ua_moderation import permits
from ua_obs import LocalOBS
from ua_vts import Motion, STRENGTHS


AUTO_MESSAGES = {
    'auto_ready': '자동 출력 중 · 검사에 통과한 새 !ua 답변만 내보내요.',
    'auto_retry': '첫 답이 검사를 통과하지 못해 다른 답을 한 번만 만들어요.',
    'auto_blocked': '두 답 모두 검사를 통과하지 못했어요. 자막·음성을 내보내지 않았어요.',
    'auto_filter_error': '욕설 검사를 완료하지 못했어요. 자막·음성을 내보내지 않았어요.',
    'auto_generation_error': '답을 만들지 못했어요. 자막·음성을 내보내지 않았어요.',
    'auto_output_error': '출력 연결에 문제가 생겼어요. OBS·음성 상태를 확인해 주세요.',
    'auto_sent': '검사를 통과한 답을 내보냈어요.',
    'auto_ended': '자동 출력이 끝났어요. 다시 시작할 때는 수동 모드가 기본이에요.',
}


def auto_status(code):
    print(f'[자동 출력] {AUTO_MESSAGES[code]}', flush=True)
    diagnostic(code)


def viewer_question(message):
    if not isinstance(message, str) or not message.startswith('!ua '):
        return ''
    text = message[4:].strip()
    return text[:300] if text and not text.startswith(('/', '!')) else ''


def clean_reply(raw):
    # Model output can echo chat. Never let terminal or bidi controls hide the draft or its prompt.
    return ' '.join(''.join(char for char in raw if not unicodedata.category(char).startswith('C')
                            or char in '\n\r\t').split())


def emit(bridge, obs, answer, voice, motion):
    approved_at = monotonic()
    if voice:
        caption = obs.update_caption if obs is not None else None
        bridge.read_aloud(answer, motion=motion() if motion else None, caption=caption, approved_at=approved_at)
    elif obs is not None:
        obs.update_obs_text('Answer Text', answer)


def present(bridge, obs, question, approve, *, voice=False, motion=None):
    answer = clean_reply(''.join(bridge.get_response(question)))
    if not answer or not approve(answer):
        return False
    emit(bridge, obs, answer, voice, motion)
    return True


def present_auto(bridge, obs, question, *, voice=False, motion=None, notice=auto_status):
    for retry in (False, True):
        try:
            answer = clean_reply(''.join(bridge.broadcast_candidate(question, retry=retry)))
        except Exception:
            notice('auto_generation_error')
            return False
        try:
            allowed = permits(answer, voice=voice)
        except Exception:
            notice('auto_filter_error')
            return False
        if allowed is True:
            try:
                emit(bridge, obs, answer, voice, motion)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                notice('auto_output_error')
                return False
            notice('auto_sent')
            return True
        if not retry:
            notice('auto_retry')
    notice('auto_blocked')
    return False


def preview(answer, *, public):
    print(f'유아 답변 초안: {answer}', flush=True)
    return not public or input('이 답만 자막/음성으로 내보내려면 ‘공개’를 입력하세요: ').strip() == '공개'


def handle_turn(bridge, obs, question, *, voice, public, motion=None):
    try:
        present(bridge, obs, question, lambda answer: preview(answer, public=public), voice=voice, motion=motion)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        print('이번 답을 내보내지 못했어요. 모델과 출력 연결을 확인해 주세요.', flush=True)


def follow(chat, bridge, obs, voice, motion=None, *, automatic=False):
    next_turn = 0.
    session_start = int(time() * 1000) if automatic else 0
    last_seen = session_start - 1
    while chat.is_alive():
        question = ''
        newest = last_seen
        for item in chat.get().sync_items():
            candidate = viewer_question(item.message)
            if candidate:
                if automatic:
                    timestamp = getattr(item, 'timestamp', None)  # pytchat: Unix milliseconds.
                    if type(timestamp) is not int or timestamp <= newest:
                        continue
                    newest = timestamp
                question = candidate
        last_seen = newest
        if question and monotonic() >= next_turn:
            if automatic:
                present_auto(bridge, obs, question, voice=voice, motion=motion)
            else:
                handle_turn(bridge, obs, question, voice=voice, public=True, motion=motion)
            next_turn = monotonic() + 8
        sleep(1)


def rehearsal(bridge, obs=None, voice=False, motion=None):
    print('방송 리허설. /exit 종료 · /reset 문맥 지우기 · Ctrl+C 재생 중지 및 종료', flush=True)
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
    parser.add_argument('--video-id', help='YouTube video ID, optional (manual approval by default).')
    parser.add_argument('--obs', action='store_true', help='Update the configured local OBS text source.')
    parser.add_argument('--voice', action='store_true', help='Play local synthetic voice via ffplay.')
    parser.add_argument('--vts', action='store_true', help='Animate the local VTube Studio model.')
    parser.add_argument('--auto', action='store_true', help='This live session only: publish replies passing the filter.')
    args = parser.parse_args()
    if args.video_id and not re.fullmatch(r'[A-Za-z0-9_-]{11}', args.video_id):
        parser.error('YouTube 영상 ID 11글자를 입력하세요.')
    if args.auto and (not args.video_id or not (args.obs or args.voice)):
        parser.error('자동 출력에는 YouTube 영상 ID와 OBS 자막 또는 음성이 필요해요.')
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
                strength = STRENGTHS.get(os.getenv('NEWAI_VTS_IDLE'), STRENGTHS['normal'])
                vts_motion = stack.enter_context(Motion(os.getenv('NEWAI_VTS_PORT', 8001), strength=strength))
                motion = vts_motion.speech
            bridge = stack.enter_context(NewAIUABridge(rehearsal=not args.video_id, voice=args.voice))
            print('유아 언어 모델을 준비하고 있어요.', flush=True)
            bridge.prepare_model()
            if args.voice:
                print('음성 엔진을 미리 준비하고 있어요. 소리는 아직 나가지 않아요.', flush=True)
                bridge.prepare_voice()
            if args.video_id:
                import pytchat

                # Keep Python's Ctrl+C handling so in-flight model/voice output is actually stopped.
                chat = pytchat.create(video_id=args.video_id, interruptable=False)
                if args.auto:
                    auto_status('auto_ready')
                else:
                    print('수동 승인 모드 · 공개할 답에만 ‘공개’를 입력하세요.', flush=True)
                follow(chat, bridge, obs, args.voice, motion, automatic=args.auto)
            else:
                rehearsal(bridge, obs, args.voice, motion)
    except (KeyboardInterrupt, EOFError):
        pass
    except RuntimeError as error:
        parser.exit(1, '연결하지 못했어요. 방송 출력과 모델 설정을 확인하세요.\n' if args.auto else f'{error}\n')
    except (OSError, ValueError, ImportError, subprocess.SubprocessError):
        parser.exit(1, '연결하지 못했어요. 출력 옵션, 모델 설치와 프로그램 실행 상태를 확인하세요.\n')
    except Exception:
        if args.auto:
            parser.exit(1, '자동 출력 연결에 실패했어요. 영상 ID와 방송 상태를 확인하세요.\n')
        raise
    finally:
        if chat is not None:
            try:
                chat.terminate()
            except Exception:
                if not args.auto:
                    raise
            if args.auto:
                auto_status('auto_ended')


if __name__ == '__main__':
    main()
