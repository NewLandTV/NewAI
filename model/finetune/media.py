"""Read local MP4 subtitle tracks and sample user-drawn regions. No raw files are written."""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from threading import Event, Thread
from time import monotonic

from .dataset import key


TEXT_CODECS = {'mov_text', 'subrip', 'ass', 'ssa', 'webvtt', 'text'}
REGIONS = ('caption', 'chat')
MAX_FRAMES = 120
MAX_CANDIDATES = 600
MAX_SRT = 4 * 1024**2
TIMING = re.compile(r'([0-9]+):([0-5][0-9]):([0-5][0-9])[,.]([0-9]{3})')


class MediaError(ValueError):
    pass


class ToolFailed(MediaError):
    def __init__(self, message, code, stderr):
        super().__init__(message)
        self.code = code
        # Diagnose common errors in memory; don't display or save raw stderr (it can contain paths).
        self.detail = stderr[-8192:].decode('utf-8', errors='replace').casefold()


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Track:
    index: int
    codec: str
    language: str


@dataclass(frozen=True)
class Video:
    path: Path
    origin: str
    video_index: int
    duration_ms: int
    tracks: tuple[Track, ...]
    signature: tuple[int, int, int, int]


@dataclass(frozen=True)
class Candidate:
    kind: str
    start_ms: int
    end_ms: int
    text: str


class Job:
    def __init__(self, notify=lambda _text: None):
        self.stopped = Event()
        self.notify = notify
        self.mp4_modes = {}

    def check(self):
        if self.stopped.is_set():
            raise Cancelled

    def run(self, program, args, *, timeout, error, data=None, source=None):
        self.check()
        binary = shutil.which(program)
        if not binary:
            raise MediaError(f'{program}을 찾을 수 없어요. 설치하고 실행 경로에 추가한 뒤 다시 시도해 주세요.')
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if hasattr(subprocess, 'CREATE_NO_WINDOW') else {}
        env = dict(os.environ)
        env.pop('FFREPORT', None)  # Don't let FFmpeg create a report containing the input path.
        if program == 'tesseract':
            env['OMP_THREAD_LIMIT'] = '1'  # Avoid nested workers for each small selected region.
        stdin = source if source is not None else (subprocess.PIPE if data is not None else subprocess.DEVNULL)
        try:
            process = subprocess.Popen([binary, *map(str, args)], stdin=stdin, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, env=env, **options)
        except OSError as issue:
            raise MediaError(f'{program}을 실행하지 못했어요. 이 운영체제에 맞는 설치본인지 확인해 주세요.') from issue
        with process:
            limit = monotonic() + timeout
            done = Event()
            output = []

            def exchange():
                try:
                    output.append(process.communicate(input=data))
                except OSError:
                    pass
                finally:
                    done.set()

            # One continuous pipe exchange. Retrying communicate() with input=None can leave a partially written PNG on stdin.
            io = Thread(target=exchange, name=f'newai-{program.rsplit(os.sep, 1)[-1]}-io')
            io.start()
            try:
                while not done.wait(0.12):
                    self.check()
                    if monotonic() >= limit:
                        hint = ('영상이 내 컴퓨터에 모두 내려받아졌는지 확인해 주세요.' if program == 'ffprobe'
                                else '짧은 구간이나 다른 시각에서 다시 시도해 주세요.')
                        raise MediaError(f'{program}이 제시간에 응답하지 않았어요. {hint}')
            finally:
                if process.poll() is None:
                    process.kill()
                io.join()
            self.check()
            if not output:
                raise MediaError(error)
            stdout, stderr = output[0]
            if process.returncode:
                raise ToolFailed(error, process.returncode, stderr)
            return stdout


def signature(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def input_args(path, descriptor=False):
    if descriptor:
        # FFmpeg 6+: a seekable, already-open stdin file. No filename is parsed by FFmpeg,
        # and only fd: is permitted for input (not paths from the media or network URLs).
        return ['-protocol_whitelist', 'fd', '-f', 'mov', '-i', 'fd:']
    return ['-protocol_whitelist', 'file', '-f', 'mov', '-enable_drefs', '0', '-use_absolute_path', '0',
            '-i', 'file:' + os.fspath(path)]


def input_issue(error):
    detail = error.detail
    if any(word in detail for word in ('option not found', 'unrecognized option', 'protocol not found',
                                        'not on whitelist', 'unknown input format')):
        return 'options'
    if 'moov atom not found' in detail:
        return 'header'
    if 'invalid data found' in detail:
        return 'format'
    if any(word in detail for word in ('permission denied', 'access is denied', 'share violation')):
        return 'access'
    if 'no such file or directory' in detail or 'error opening input' in detail:
        return 'path'
    return None


def explain_input(program, error):
    hints = {
        'options': f'{program}이 MP4 읽기에 필요한 옵션을 지원하지 않아요. ffmpeg와 ffprobe를 같은 최신 배포본으로 맞춰 주세요.',
        'header': '영상에 MP4 재생 정보가 없어요. 내려받기를 끝내거나 원본을 다시 MP4로 내보내 주세요.',
        'format': '파일 내용이 읽을 수 있는 MP4 형식이 아니에요. 이름만 바꾸지 말고 원본을 MP4로 내보내 주세요.',
        'access': '영상에 접근할 수 없어요. 다른 프로그램에서 파일을 닫고 내 컴퓨터의 폴더에 복사해 주세요.',
        'path': '영상 위치를 읽지 못했어요. 파일을 내 컴퓨터에 모두 내려받아 짧은 경로의 폴더에서 다시 열어 주세요.',
    }
    return MediaError(hints.get(input_issue(error), f'{error} ({program} 종료 코드 {error.code})'))


def run_mp4(job, program, path, before, after=(), *, timeout, error):
    def run(descriptor):
        command = [*before, *input_args(path, descriptor), *after]
        if not descriptor:
            return job.run(program, command, timeout=timeout, error=error)
        try:
            source = path.open('rb')
        except OSError as issue:
            raise MediaError('내 컴퓨터에서 영상 파일을 읽을 수 없어요. 파일 위치와 접근 권한을 확인해 주세요.') from issue
        with source:
            return job.run(program, command, timeout=timeout, error=error, source=source)

    descriptor = job.mp4_modes.get(program, False)
    try:
        return run(descriptor)
    except ToolFailed as first:
        if input_issue(first) not in (None, 'options', 'path', 'access'):
            raise explain_input(program, first) from first
        try:
            raw = run(not descriptor)
        except ToolFailed as second:
            # On an older build the fallback may itself be unsupported. Keep the useful input error.
            failure = first if input_issue(second) == 'options' else second
            raise explain_input(program, failure) from failure
        job.mp4_modes[program] = not descriptor
        return raw


def open_video(job, path):
    try:
        path = path.resolve(strict=True)
        stamp = signature(path)
    except PermissionError as error:
        raise MediaError('영상에 접근할 수 없어요. 파일 위치와 읽기 권한을 확인해 주세요.') from error
    except (OSError, RuntimeError) as error:
        raise MediaError('선택한 영상을 찾을 수 없어요. 파일을 내 컴퓨터에 내려받아 다시 선택해 주세요.') from error
    if path.suffix.lower() != '.mp4' or not path.is_file():
        raise MediaError('이 컴퓨터의 MP4 파일을 선택해 주세요.')
    raw = run_mp4(job, 'ffprobe', path, ['-v', 'error', '-show_entries', 'format=duration:stream=index,codec_name,codec_type,duration:'
                                        'stream_tags=language:stream_disposition=attached_pic', '-of', 'json'],
                  timeout=25, error='영상의 재생 정보를 읽지 못했어요. 파일과 FFmpeg 설치본을 확인해 주세요.')
    try:
        info = json.loads(raw)
        streams = info.get('streams', [])
        video = next(item for item in streams if item.get('codec_type') == 'video' and
                     not item.get('disposition', {}).get('attached_pic'))
        length = video.get('duration')
        if not length or length == 'N/A' or float(length) <= 0:
            length = info['format']['duration']
        duration = round(float(length) * 1000)
        if not 1 <= duration <= 100 * 3600_000:
            raise ValueError
        tracks = tuple(Track(item['index'], item.get('codec_name', ''),
                             re.sub(r'[^a-zA-Z0-9-]', '', item.get('tags', {}).get('language', ''))[:12])
                       for item in streams if item.get('codec_type') == 'subtitle')
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, StopIteration) as error:
        raise MediaError('재생 시간이나 영상 트랙을 읽을 수 없어요. 일반 MP4로 다시 저장해 주세요.') from error
    job.notify('같은 영상이 다른 분할에 들어가지 않도록 원본을 구분하는 중이에요.')
    digest = sha256()
    try:
        with path.open('rb') as file:
            while block := file.read(1024**2):
                job.check()
                digest.update(block)
        current = signature(path)
    except OSError as error:
        raise MediaError('영상 파일을 계속 읽을 수 없어요. 내 컴퓨터에 모두 내려받은 MP4를 다시 선택해 주세요.') from error
    if current != stamp:
        raise MediaError('읽는 동안 영상이 바뀌었어요. 파일을 다시 열어 주세요.')
    return Video(path, 'v:' + digest.hexdigest(), video['index'], duration, tracks, stamp)


def verify(video):
    try:
        current = signature(video.path)
    except OSError as error:
        raise MediaError('영상 파일을 다시 읽을 수 없어요. MP4를 다시 선택해 주세요.') from error
    if current != video.signature:
        raise MediaError('처음 열었을 때와 영상이 달라요. MP4를 다시 열어 주세요.')


def timestamp(t_ms):
    hours, remainder = divmod(t_ms, 3600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f'{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}'


def seconds(ms):
    return f'{ms // 1000}.{ms % 1000:03d}'


def time_ms(match):
    h, m, s, ms = map(int, match.groups())
    return ((60 * h + m) * 60 + s) * 1000 + ms


def parse_srt(raw, start, end):
    text = raw.decode('utf-8-sig', errors='replace').replace('\r\n', '\n').replace('\r', '\n')
    result = []
    for block in re.split(r'\n[ \t]*\n', text.strip()):
        lines = block.splitlines()
        if not lines:
            continue
        index = int(lines[0].strip().isdigit())
        if index >= len(lines) or '-->' not in lines[index]:
            continue
        marks = list(TIMING.finditer(lines[index]))
        if len(marks) != 2:
            continue
        first, last = (time_ms(mark) for mark in marks)
        if first < end and start < last and first < last:
            content = re.sub(r'</?(?:b|i|u|s|font)(?:\s[^>]*)?>|\{\\[^}]*\}', '', '\n'.join(lines[index + 1:]),
                             flags=re.IGNORECASE).strip()
            append(result, 'track', first, last, content)
    return result


def append(rows, kind, first, last, text):
    if key(text):
        if len(rows) >= MAX_CANDIDATES:
            raise MediaError('후보가 너무 많아요. 구간을 나눠 한 번에 600개 이하로 추출해 주세요.')
        rows.append(Candidate(kind, first, last, text[:4000]))


def check_range(video, start, end):
    verify(video)
    if not 0 <= start < end <= video.duration_ms:
        raise MediaError('영상 안에서 시작보다 늦은 끝 시각을 선택해 주세요.')


def subtitles(job, video, track, start, end):
    check_range(video, start, end)
    if track not in video.tracks or track.codec not in TEXT_CODECS:
        raise MediaError('읽을 수 있는 글자 자막 트랙을 선택해 주세요.')
    raw = run_mp4(job, 'ffmpeg', video.path, ['-nostdin', '-v', 'error'],
                  ['-map', f'0:{track.index}', '-t', seconds(end), '-c:s', 'srt', '-fs', MAX_SRT, '-f', 'srt', 'pipe:1'],
                  timeout=75, error='이 트랙을 글자로 읽을 수 없어요. 화면에 보이는 자막은 영역을 골라 읽어 보세요.')
    verify(video)
    if len(raw) >= MAX_SRT:
        raise MediaError('자막 트랙이 너무 커요. 원본을 짧은 MP4 조각으로 나눈 뒤 같은 출처 묶음으로 검수해 주세요.')
    return parse_srt(raw, start, end)


def frame(job, video, at, *, for_ocr=False):
    if not 0 <= at < video.duration_ms:
        raise MediaError('영상 안의 미리보기 시각을 선택해 주세요.')
    max_w, max_h = (1920, 1080) if for_ocr else (960, 540)
    filters = (f"scale='min({max_w},iw)':'min({max_h},ih)':force_original_aspect_ratio=decrease:"
               'force_divisible_by=2,setsar=1')
    return run_mp4(job, 'ffmpeg', video.path, ['-nostdin', '-v', 'error', '-ss', seconds(at), '-threads', '2'],
                   ['-map', f'0:{video.video_index}', '-frames:v', '1', '-filter_threads', '1', '-vf', filters,
                    '-an', '-sn', '-dn', '-threads', '1', '-c:v', 'png', '-f', 'image2pipe', 'pipe:1'], timeout=18,
                   error='이 시각의 화면을 읽지 못했어요. 조금 앞의 시각으로 다시 시도해 주세요.')


def preview(job, video, at):
    verify(video)
    raw = frame(job, video, at)
    verify(video)
    if not raw:
        raise MediaError('이 시각에는 영상 화면이 없어요. 조금 앞의 시각을 선택해 주세요.')
    return raw


def crop_box(region, width, height):
    x1, y1, x2, y2 = region
    if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
        raise MediaError('화면 안에서만 자막과 채팅 영역을 지정해 주세요.')
    box = tuple(round(value * dim) for value, dim in zip(region, (width, height, width, height)))
    if box[2] - box[0] < 16 or box[3] - box[1] < 12:
        raise MediaError('선택 영역이 너무 작아요. 글자와 주변 여백을 조금 더 넓게 잡아 주세요.')
    return box


def recognize(job, image, region, languages):
    from PIL import Image, ImageOps

    crop = image.crop(crop_box(region, *image.size)).convert('L')
    factor = max(1, min(3, 1800 / crop.width, 1200 / crop.height))
    if factor > 1:
        crop = crop.resize((round(crop.width * factor), round(crop.height * factor)), Image.Resampling.LANCZOS)
    crop = ImageOps.autocontrast(crop)
    border = crop.getpixel((0, 0))
    crop = ImageOps.expand(crop, border=12, fill=border)
    images = BytesIO()
    crop.save(images, format='PNG')
    raw = job.run('tesseract', ['stdin', 'stdout', '-l', languages, '--psm', '6'], timeout=20,
                  error='화면 글자를 읽지 못했어요. Tesseract의 언어 파일과 선택 영역을 확인해 주세요.',
                  data=images.getvalue())
    return [' '.join(line.split()) for line in raw.decode('utf-8', errors='replace').splitlines() if key(line)]


def sample_count(start, end, step):
    if not 500 <= step <= 10_000:
        raise MediaError('화면을 읽는 간격을 0.5~10초로 설정해 주세요.')
    count = len(range(start, end, step))
    if not 1 <= count <= MAX_FRAMES:
        raise MediaError(f'한 번에 화면 {MAX_FRAMES}장까지만 읽어요. 구간을 줄이거나 간격을 늘려 주세요.')
    return count


def ocr(job, video, regions, start, end, step, languages='kor+eng'):
    from PIL import Image

    check_range(video, start, end)
    if not regions or any(k not in REGIONS for k in regions):
        raise MediaError('미리보기에서 읽을 글자 영역을 먼저 지정해 주세요.')
    if languages not in ('kor+eng', 'eng'):
        raise MediaError('읽을 언어를 다시 선택해 주세요.')
    count = sample_count(start, end, step)
    installed = job.run('tesseract', ['--list-langs'], timeout=10,
                        error='Tesseract에서 설치된 언어를 확인하지 못했어요.').decode('utf-8', errors='replace')
    if set(languages.split('+')) - set(installed.splitlines()):
        need = 'kor와 eng' if languages == 'kor+eng' else 'eng'
        raise MediaError(f'선택한 언어를 읽으려면 Tesseract의 {need} 언어 파일이 필요해요. 설치한 언어를 확인해 주세요.')
    candidates, previous_caption, previous_chat = [], '', {}
    caption_index = None
    for index, at in enumerate(range(start, end, step), 1):
        job.notify(f'화면 글자를 읽는 중이에요. {index}/{count}장')
        raw = frame(job, video, at, for_ocr=True)
        if not raw:
            continue
        with Image.open(BytesIO(raw)) as image:
            for kind in REGIONS:
                if kind not in regions:
                    continue
                lines = recognize(job, image, regions[kind], languages)
                if kind == 'caption':
                    text = '\n'.join(lines)
                    fingerprint = key(text)
                    if fingerprint and fingerprint == previous_caption:
                        row = candidates[caption_index]
                        candidates[caption_index] = Candidate(kind, row.start_ms, at, row.text)
                    elif fingerprint:
                        caption_index = len(candidates)
                        append(candidates, kind, at, at, text)
                    previous_caption = fingerprint
                else:
                    visible = {}
                    for line in lines:
                        fingerprint = key(line)
                        if fingerprint in visible:
                            continue
                        if fingerprint in previous_chat:
                            row_index = previous_chat[fingerprint]
                            row = candidates[row_index]
                            candidates[row_index] = Candidate(kind, row.start_ms, at, row.text)
                        else:
                            row_index = len(candidates)
                            append(candidates, kind, at, at, line)
                        visible[fingerprint] = row_index
                    previous_chat = visible
    verify(video)
    return candidates
