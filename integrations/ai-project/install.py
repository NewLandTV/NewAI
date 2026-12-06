"""Copy the optional UA integration to a local Ai-project checkout without modifying existing code."""

import argparse
import json
from pathlib import Path


def install(target, *, versioned=False, ticket=None, broadcast_cli=False):
    src = target.resolve() / 'src'
    if not ((src / 'chatbot.py').is_file() and (src / 'commands/__init__.py').is_file()):
        raise ValueError('Ai-project 리포지토리의 최상위 폴더를 지정하세요.')
    directory = Path(__file__).resolve().parent
    names = ('newai_ua_bridge.py', 'ua_broadcast.py', 'ua_diagnostics.py', 'ua_speech.py', 'ua_obs.py', 'ua_vts.py',
             'ua_moderation.py', 'ua_director.py')
    if broadcast_cli:
        if versioned or ticket is not None:
            raise ValueError('한 번에 한 가지 선택 모듈만 추가해 주세요.')
        module = src / 'commands/newai_broadcast'
        copies = [('newai_broadcast_command.py', module / '__init__.py'), ('ua_live_notes.py', module / 'ua_live_notes.py')]
    elif ticket is not None:
        module = src / 'commands/newai_workbench'
        copies = [('workbench_command.py', module / '__init__.py'), ('workbench_client.py', module / 'workbench_client.py')]
    elif versioned:
        module = src / 'commands/newai_ua_dev_v13'
        copies = [(name, module / name) for name in names] + [('command.py', module / '__init__.py')]
    else:
        copies = [(name, src / name) for name in names] + [('command.py', src / 'commands/newai_ua/__init__.py')]
    files = [(destination, (directory / name).read_bytes()) for name, destination in copies]
    if ticket is not None:
        files.append((module / 'newai_link.json', json.dumps({'ticket': str(ticket)}).encode('utf-8')))
    elif versioned:
        # Package-local imports let this version coexist with all earlier installs.
        rewritten = tuple(f'from {name[:-3]} import '.encode() for name in names)
        for index, (file, data) in enumerate(files):
            for prefix in rewritten:
                data = data.replace(b'\n' + prefix, b'\nfrom .' + prefix[5:])
            files[index] = file, data
        link = json.dumps({'newai_root': str(directory.parents[1])}, ensure_ascii=False)
        files.append((module / 'newai_link.json', link.encode('utf-8')))
    for path, data in files:
        if not path.resolve().is_relative_to(target.resolve()) or path.is_symlink():
            raise ValueError(f'연결된 경로에는 설치하지 않았어요: {path}')
        if path.exists() and path.read_bytes() != data:
            raise FileExistsError(f'내용이 다른 기존 파일을 덮어쓰지 않았어요: {path}')
    for path, data in files:
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as file:
            file.write(data)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ai_project', type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--dev', action='store_true', help='Install alongside an older UA module.')
    modes.add_argument('--broadcast-cli', action='store_true', help='Install only the opt-in shared broadcast console command.')
    args = parser.parse_args()
    try:
        install(args.ai_project, versioned=args.dev, broadcast_cli=args.broadcast_cli)
    except (OSError, ValueError) as error:
        parser.exit(1, f'{error}\n')
    print('Ai-project에 /run newai_broadcast 명령을 추가했어요. 기존 파일은 그대로예요.' if args.broadcast_cli else
          'Ai-project에 유아 리허설 명령과 방송 릴레이를 추가했어요. 기존 파일은 그대로예요.')
