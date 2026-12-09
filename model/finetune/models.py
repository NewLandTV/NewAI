"""Install only pinned, public model files; never send prompts or run repository code."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPException
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .dataset import DatasetError


@dataclass(frozen=True)
class Preset:
    id: str
    label: str
    repo: str
    revision: str
    license: str
    files: tuple[tuple[str, int, str], ...]

    @property
    def size(self):
        return sum(size for _, size, _ in self.files)

    def folder(self, cache):
        return cache / f'{self.id}-{self.revision[:12]}'

    @property
    def card(self):
        return f'https://huggingface.co/{self.repo}/tree/{self.revision}'


PRESETS = {preset.id: preset for preset in (
    Preset('qwen3-0.6b', 'Qwen3 0.6B · 대화용', 'Qwen/Qwen3-0.6B',
           'c1899de289a04d12100db370d81485cdf75e47ca', 'Apache-2.0', (
        ('config.json', 726, '660db3b73d788119c04535e48cf9be5f55bc3100841a718637ae695b442f27dd'),
        ('generation_config.json', 239, '2325da0f15bb848e018c5ae071b7943332e9f871d6b60e2ed22ca97d4cb993d2'),
        ('tokenizer_config.json', 9732, 'd5d09f07b48c3086c508b30d1c9114bd1189145b74e982a265350c923acd8101'),
        ('tokenizer.json', 11422654, 'aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4'),
        ('vocab.json', 2776833, 'ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910'),
        ('merges.txt', 1671853, '8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5'),
        ('LICENSE', 11343, '832dd9e00a68dd83b3c3fb9f5588dad7dcf337a0db50f7d9483f310cd292e92e'),
        ('model.safetensors', 1503300328, 'f47f71177f32bcd101b7573ec9171e6a57f4f4d31148d38e382306f42996874b'),
    )),
    Preset('gpt2', 'GPT-2 124M · 영어 비교용', 'openai-community/gpt2',
           '607a30d783dfa663caf39e06633721c8d4cfcd7e', 'MIT', (
        ('config.json', 665, '0daed7749b4f02b8f76240d5444551d7b08712dab4d0adb8239c56ba823bb7b4'),
        ('generation_config.json', 124, 'ed0b32ac72c0f5f44a719abb2d7786ea5146c871f83717b7f2018065954de02b'),
        ('tokenizer_config.json', 26, '5e04eb606e3a1583530a42e36c2a6b6615c86f34fe77e44d9ddeb43ff940931f'),
        ('tokenizer.json', 1355256, '8414cab924d8b9b33013f0d221c5862f365ee9be39c5c2bfae8a5a9e970478a6'),
        ('vocab.json', 1042301, '196139668be63f3b5d6574427317ae82f612a97c5d1cdaf36ed2256dbf636783'),
        ('merges.txt', 456318, '1ce1664773c50f3e0cc8842619a93edc4624525b728b188a9e0be33b7726adc5'),
        ('README.md', 8092, '0fcd631078093c2aa1d93438b898320b8a1167784e2a1ab37b8016e9de8b3c2e'),
        ('model.safetensors', 548105171, '248dfc3911869ec493c76e65bf2fcf7f615828b0254c12b473182f0f81d3a707'),
    )),
)}


class InstallCancelled(Exception):
    pass


class HTTPSOnly(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        if not newurl.startswith('https://'):
            raise URLError('The download was redirected away from HTTPS')
        return super().redirect_request(request, fp, code, message, headers, newurl)


def default_cache():
    cache = os.getenv('LOCALAPPDATA') if os.name == 'nt' else os.getenv('XDG_CACHE_HOME')
    return (Path(cache) if cache else Path.home() / '.cache') / 'NewAI' / 'finetune-models'


def open_file(preset, name):
    url = f'https://huggingface.co/{preset.repo}/resolve/{preset.revision}/{name}?download=true'
    return build_opener(HTTPSOnly()).open(Request(url, headers={'User-Agent': 'NewAI-Finetune',
                                                                'Accept-Encoding': 'identity'}), timeout=20)


def install(preset, cache, *, stopped=None, progress=lambda *_: None, fetch=None, reuse_only=False):
    stopped = stopped if stopped is not None else Event()
    fetch = fetch if fetch is not None else open_file

    def check():
        if stopped.is_set():
            raise InstallCancelled

    check()
    cache.mkdir(parents=True, exist_ok=True)
    target = preset.folder(cache)
    if target.exists():
        for name, size, digest in preset.files:
            check()
            file = target / name
            if not file.is_file() or file.stat().st_size != size:
                raise DatasetError('기존 설치본이 불완전해요. 그 폴더를 다른 위치로 옮긴 뒤 다시 설치해 주세요.')
            checksum = sha256()
            with file.open('rb') as source:
                while chunk := source.read(1024**2):
                    check()
                    checksum.update(chunk)
            if checksum.hexdigest() != digest:
                raise DatasetError('기존 설치본의 파일이 달라요. 그 폴더를 다른 위치로 옮긴 뒤 다시 설치해 주세요.')
        check()
        return target

    if reuse_only:
        raise DatasetError('설치본을 찾지 못했어요. 목록에서 원본 설치를 다시 눌러 주세요.')

    total = preset.size
    if shutil.disk_usage(cache).free < total + 16 * 1024**2:
        raise DatasetError('모델을 내려받을 공간이 부족해요. 저장 공간을 확보한 뒤 다시 시도해 주세요.')
    count, updated = 0, 0.
    with TemporaryDirectory(dir=cache, prefix='.newai-') as temporary:
        stage = Path(temporary) / 'verified'
        stage.mkdir()
        for name, size, digest in preset.files:
            check()
            length, checksum = 0, sha256()
            with fetch(preset, name) as source, (stage / name).open('xb') as destination:
                read = getattr(source, 'read1', source.read)
                while chunk := read(1024**2):
                    check()
                    length += len(chunk)
                    if length > size:
                        raise DatasetError('예상과 다른 모델 파일을 받았어요. 설치하지 않고 중지했어요.')
                    destination.write(chunk)
                    checksum.update(chunk)
                    count += len(chunk)
                    if monotonic() - updated >= .2:
                        updated = monotonic()
                        progress(count, total)
                check()
            if length != size or checksum.hexdigest() != digest:
                raise DatasetError('다운로드 파일을 검증하지 못했어요. 인터넷 연결을 확인하고 다시 시도해 주세요.')
        check()
        if target.exists():
            raise DatasetError('다른 설치가 이 위치에 이미 끝났어요. 다시 눌러 설치본을 선택해 주세요.')
        stage.rename(target)
    progress(total, total)
    return target


def install_error(error):
    if isinstance(error, DatasetError):
        return str(error)
    if isinstance(error, (HTTPError, URLError, TimeoutError, ConnectionError, HTTPException)):
        return 'Hugging Face에서 모델을 받지 못했어요. 인터넷 연결을 확인하거나 이미 받은 원본 폴더를 선택해 주세요.'
    return '모델 파일을 설치하지 못했어요. 저장 공간과 쓰기 권한을 확인해 주세요.'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('preset', choices=PRESETS)
    parser.add_argument('--cache', type=Path, default=default_cache())
    args = parser.parse_args()
    try:
        target = install(PRESETS[args.preset], args.cache.resolve())
    except (OSError, DatasetError, HTTPException) as error:
        print(install_error(error), file=sys.stderr)
        return 1
    print(target)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
