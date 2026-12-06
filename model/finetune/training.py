"""Fit an offline Qwen LoRA from a verified NewAI workbench export; never tokenize or score holdout rows."""
import argparse
from hashlib import file_digest, sha256
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import re
import sys

from . import dataset as data


DEFAULT_SYSTEM = ('캐릭터의 말투와 설정을 지켜 한국어로 짧고 자연스럽게 대답합니다. '
                  '확인하지 못한 사실이나 실행하지 않은 행동을 지어내지 않습니다.')
UA_SYSTEM = ('당신은 마인크래프트 플레이어형 AI 유아입니다. 공개 대화에서는 자신을 유아라고 부르고 공손체로 한두 문장 답합니다. '
             '블록 건축에는 자신 있지만 첫 인사와 칭찬에는 조금 쑥스러워합니다. '
             '빨간 리본의 기능은 미정입니다. 보지 못한 화면이나 실행하지 않은 장비 동작은 단정하지 않습니다.')
CONTEXTS = (256, 512, 1024, 2048)
END = '<|im_end|>'
ASSISTANT_START = '<|im_start|>assistant\n'
THINK_PAD = '<think>\n\n</think>\n\n'
EVENT = 'NEWAI_FINETUNE '


def inspect_base(path):
    if not path.is_dir() or not (path / 'config.json').is_file():
        raise data.DatasetError('config.json과 가중치가 있는 로컬 Qwen 모델 폴더를 선택해 주세요.')
    cfg = data.decoded(data.read_bytes(path / 'config.json'))
    if (not isinstance(cfg, dict) or cfg.get('model_type') not in ('qwen2', 'qwen3') or
            cfg.get('quantization_config') is not None):
        raise data.DatasetError('양자화하지 않은 Qwen2·Qwen2.5·Qwen3 텍스트 모델의 Safetensors 폴더가 필요해요.')
    if (path / 'model.safetensors').is_file():
        names = ['model.safetensors']
    elif (path / 'model.safetensors.index.json').is_file():
        index = data.decoded(data.read_bytes(path / 'model.safetensors.index.json'))
        weights = index.get('weight_map') if isinstance(index, dict) else None
        if not isinstance(weights, dict) or not weights or any(
            not isinstance(n, str) or not re.fullmatch(r'model-[0-9]+-of-[0-9]+\.safetensors', n)
            for n in weights.values()
        ):
            raise data.DatasetError('분할된 Safetensors의 파일 목록이 올바르지 않아요.')
        names = ['model.safetensors.index.json', *sorted(set(weights.values()))]
    else:
        raise data.DatasetError('Safetensors 가중치가 필요해요. 방송용 GGUF 파일은 그대로 학습할 수 없어요.')
    if not all((path / name).is_file() for name in names):
        raise data.DatasetError('Safetensors 가중치 일부가 없어요. 모든 조각을 같은 폴더에 넣어 주세요.')
    return cfg, names


def encode_pair(tokenizer, chat, maximum):
    """Match the non-thinking prompt used at generation; supervise answer text and its EOS only."""
    try:
        prefix = tokenizer.apply_chat_template(chat[:-1], tokenize=False, add_generation_prompt=True, enable_thinking=False)
        full = tokenizer.apply_chat_template(chat, tokenize=False, add_generation_prompt=False, enable_thinking=False)
    except (TypeError, ValueError, RuntimeError) as error:
        raise data.DatasetError('기반 모델의 Qwen 채팅 서식을 사용할 수 없어요.') from error
    answer = chat[-1]['content'] + END
    if (not prefix.endswith((ASSISTANT_START, ASSISTANT_START + THINK_PAD)) or
            not full.startswith(prefix) or full[len(prefix):].rstrip('\n') != answer):
        raise data.DatasetError('채팅 서식에서 공개 답과 문맥을 나눌 수 없어요. 원본 Qwen 채팅 서식인지 확인해 주세요.')
    before = tokenizer.encode(prefix, add_special_tokens=False)
    after = tokenizer.encode(answer, add_special_tokens=False)
    if (len(after) < 2 or after[-1] != tokenizer.eos_token_id or
            set(after[:-1]).intersection(tokenizer.all_special_ids)):
        raise data.DatasetError('답변 토큰과 끝 표식을 안전하게 구분할 수 없어요.')
    if len(before) + len(after) > maximum:
        return None
    # Tokenize the exact generation prefix independently to keep the loss boundary between tokens.
    return dict(input_ids=before + after, labels=[-100] * len(before) + after)


def encode_split(tokenizer, rows, split, context, system):
    records = []
    for i, row in enumerate(rows, 1):
        chat = [dict(role='system', content=system)]
        for j, (question, reply) in enumerate(row.pairs, 1):
            chat += [dict(role='user', content=question), dict(role='assistant', content=reply)]
            record = encode_pair(tokenizer, chat, context)
            if record is None:
                raise data.DatasetError(f'{data.SPLIT_NAMES[split]} {i}번째 묶음의 {j}번째 답이 문맥 한도를 넘어요. '
                                        '문답을 줄이거나 더 긴 문맥을 골라 주세요. 자동으로 자르지 않아요.')
            records.append(record)
    return records


def emit(event, **details):
    print(EVENT + json.dumps(dict(event=event, **details), ensure_ascii=False), flush=True)


def offline_environment():
    os.environ.update(HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', HF_DATASETS_OFFLINE='1',
                      TOKENIZERS_PARALLELISM='false', DO_NOT_TRACK='1')
    # A workbench run is a single process, even when launched from a terminal with distributed settings.
    for key in tuple(os.environ):
        if key in {'RANK', 'WORLD_SIZE', 'LOCAL_RANK', 'LOCAL_WORLD_SIZE', 'MASTER_ADDR', 'MASTER_PORT',
                   'ACCELERATE_USE_DEEPSPEED', 'ACCELERATE_USE_FSDP', 'ACCELERATE_USE_MEGATRON_LM'} or key.startswith(
                       ('OMPI_COMM_WORLD_', 'PMI_', 'PMIX_', 'MPI_LOCAL', 'MV2_COMM_WORLD_')):
            del os.environ[key]


def train(args, system):
    offline_environment()
    from model.train_core import load_lora, make_trainer

    emit('phase', text='내보낸 검수본과 로컬 모델을 점검하는 중이에요.')
    if args.out.exists():
        raise data.DatasetError('결과 폴더는 덮어쓰지 않아요. 새로운 이름을 정해 주세요.')
    bundle, manifest_sha = data.load_bundle(args.bundle)
    if args.expect_manifest and manifest_sha != args.expect_manifest:
        raise data.DatasetError('확인한 뒤 검수 데이터셋이 바뀌었어요. 폴더를 다시 선택해 주세요.')
    if not all(bundle[name] for name in ('train', 'dev')):
        raise data.DatasetError('학습과 검증에 검수한 문답을 각각 한 묶음 이상 준비해 주세요.')
    config, weights = inspect_base(args.base)
    limit = config.get('max_position_embeddings')
    if not isinstance(limit, int) or args.context > limit:
        raise data.DatasetError('기반 모델보다 길게 설정할 수 없어요. 문맥 길이를 줄여 주세요.')

    try:
        import torch
        from transformers import AutoTokenizer, TrainerCallback, set_seed
    except (ImportError, RuntimeError) as error:
        raise data.DatasetError('로컬 학습 도구가 준비되지 않았어요. 설치 안내에서 학습용 항목을 확인해 주세요.') from error

    if not args.cpu and not torch.cuda.is_available():
        raise data.DatasetError('CUDA를 사용할 수 없어요. GPU 환경을 점검하거나 직접 CPU를 선택해 주세요.')
    torch.set_num_threads(2)
    set_seed(42)
    try:
        tokenizer = AutoTokenizer.from_pretrained(args.base, use_fast=True, local_files_only=True, trust_remote_code=False)
    except (OSError, ValueError, ImportError) as error:
        raise data.DatasetError('Qwen 토크나이저를 열 수 없어요. 원본 모델 폴더에 토크나이저 파일도 넣어 주세요.') from error
    if not tokenizer.is_fast or not tokenizer.chat_template or tokenizer.pad_token_id is None or tokenizer.eos_token != END:
        raise data.DatasetError('Qwen의 채팅 서식, 끝 표식과 패딩 표식이 있는 원본 토크나이저가 필요해요.')
    training = encode_split(tokenizer, bundle['train'], 'train', args.context, system)
    validation = encode_split(tokenizer, bundle['dev'], 'dev', args.context, system)

    emit('phase', text='기반 가중치의 버전을 확인하고 학습을 준비하는 중이에요.')
    files = {}
    for name in ['config.json', *weights, 'tokenizer.json', 'tokenizer_config.json', 'chat_template.jinja', 'vocab.json', 'merges.txt']:
        path = args.base / name
        if path.is_file():
            with path.open('rb') as handle:
                files[name] = file_digest(handle, 'sha256').hexdigest()
    dtype = torch.bfloat16 if not args.cpu and torch.cuda.is_bf16_supported() else torch.float32
    try:
        model = load_lora(args.base, dtype)
    except (OSError, ValueError, ImportError) as error:
        raise data.DatasetError('기반 가중치나 LoRA 도구를 열 수 없어요. 원본 모델과 학습 도구 설치를 확인해 주세요.') from error
    args.out.mkdir(exist_ok=False)
    counts = {name: len(rows) for name, rows in bundle.items()}
    spec = dict(schema='newai-finetune-run/1', dataset_manifest_sha256=manifest_sha, base_type=config['model_type'],
                base_file_sha256=files, chat_template_sha256=sha256(tokenizer.chat_template.encode()).hexdigest(),
                versions={p: version(p) for p in ('torch', 'transformers', 'peft', 'accelerate', 'tokenizers')},
                system=system, enable_thinking=False, seed=42, device='cpu' if args.cpu else 'cuda', dtype=str(dtype),
                epochs=args.epochs, learning_rate=args.learning_rate, context=args.context, batch=args.batch,
                accumulate=args.accumulate, lora=dict(r=8, alpha=16, dropout=.05, targets=['q_proj', 'v_proj']),
                supervised='one example per answer; prior turns, user, system and thinking markers masked',
                split_rows=counts, examples=dict(train=len(training), dev=len(validation)), holdout_evaluated=False)
    (args.out / 'run-spec.json').write_bytes(data.json_bytes(spec))

    class Progress(TrainerCallback):
        def on_step_end(self, _args, state, _control, **_kwargs):
            emit('step', step=state.global_step, total=state.max_steps)

        def on_evaluate(self, _args, _state, _control, metrics=None, **_kwargs):
            value = (metrics or {}).get('eval_loss')
            if value is None or not math.isfinite(value):
                raise data.DatasetError('검증 손실을 계산하지 못했어요. 자료와 학습 설정을 확인해 주세요.')
            emit('validation', loss=value)

    trainer = make_trainer(args, model, tokenizer, training, validation, callbacks=[Progress()], adapter_only=True)
    trainer.train()
    if not trainer.state.best_model_checkpoint or trainer.state.best_metric is None:
        raise data.DatasetError('검증을 마친 어댑터를 고르지 못했어요. 결과 폴더를 사용하지 마세요.')
    trainer.save_model(str(args.out / 'best'))
    if not (args.out / 'best' / 'adapter_model.safetensors').is_file():
        raise data.DatasetError('최종 어댑터를 저장하지 못했어요. 결과 폴더를 사용하지 마세요.')
    result = dict(best_validation_loss=trainer.state.best_metric, best_checkpoint=Path(trainer.state.best_model_checkpoint).name,
                  steps=trainer.state.global_step, adapter='best', holdout_evaluated=False)
    (args.out / 'completed.json').write_bytes(data.json_bytes(result))
    emit('complete', loss=result['best_validation_loss'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', required=True, type=Path)
    parser.add_argument('--base', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--epochs', type=int, choices=range(1, 6), default=1)
    parser.add_argument('--context', type=int, choices=CONTEXTS, default=512)
    parser.add_argument('--expect-manifest', help='Require the exact export manifest confirmed in the workbench.')
    parser.add_argument('--cuda', action='store_true', help='Require CUDA, with no fallback to CPU.')
    parser.add_argument('--system-stdin', action='store_true', help='Read a UTF-8 system prompt from stdin.')
    args = parser.parse_args()
    args.bundle, args.base, args.out = (path.resolve() for path in (args.bundle, args.base, args.out))
    args.cpu, args.mode, args.batch, args.accumulate, args.learning_rate = not args.cuda, 'lora', 1, 4, 1e-4
    try:
        prompt = sys.stdin.buffer.read(8193).decode('utf-8') if args.system_stdin else DEFAULT_SYSTEM
        if len(prompt) > data.MAX_TEXT:
            raise data.DatasetError('캐릭터 지침을 1,500자 이하로 적어 주세요.')
        train(args, data.clean(prompt))
    except data.DatasetError as error:
        emit('error', text=str(error))
        return 1
    except (OSError, UnicodeError):
        emit('error', text='선택한 폴더나 파일을 읽거나 쓸 수 없어요. 위치와 남은 용량을 확인해 주세요.')
        return 1
    except KeyboardInterrupt:
        emit('error', text='학습을 중지했어요. 완료되지 않은 결과는 사용하지 마세요.')
        return 130
    except Exception:
        emit('error', text='학습 중 오류가 났어요. 설치 버전, 메모리와 모델 형식을 확인해 주세요. 기존 모델은 그대로예요.')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
