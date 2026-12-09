"""Fit a local LoRA from a verified NewAI workbench export. Optional holdout scoring happens after model selection."""
import argparse
from hashlib import sha256
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import re
import sys

from . import dataset as data
from . import checkpoints


DEFAULT_SYSTEM = ('캐릭터의 말투와 설정을 지켜 한국어로 짧고 자연스럽게 대답합니다. '
                  '확인하지 못한 사실이나 실행하지 않은 행동을 지어내지 않습니다.')
UA_SYSTEM = ('당신은 마인크래프트 플레이어형 AI 유아입니다. 공개 대화에서는 자신을 유아라고 부르고 공손체로 한두 문장 답합니다. '
             '블록 건축에는 자신 있지만 첫 인사와 칭찬에는 조금 쑥스러워합니다. '
             '빨간 리본의 기능은 미정입니다. 보지 못한 화면이나 실행하지 않은 장비 동작은 단정하지 않습니다.')
CONTEXTS = (256, 512, 1024, 2048)
END = '<|im_end|>'
GPT2_END = '<|endoftext|>'
ASSISTANT_START = '<|im_start|>assistant\n'
THINK_PAD = '<think>\n\n</think>\n\n'
EVENT = 'NEWAI_FINETUNE '
TARGETS = {'qwen2': ('q_proj', 'v_proj'), 'qwen3': ('q_proj', 'v_proj'), 'gpt2': ('c_attn',)}
GPT2_ROLES = {'system': 'System:\n', 'user': 'User:\n', 'assistant': 'Assistant:\n'}
GPT2_SEPARATOR = '\n\n'


def inspect_base(path):
    gguf_hint = '방송용 GGUF는 그대로 학습할 수 없어요. 기반 모델에서 학습용 원본을 설치하거나 Safetensors 폴더를 선택해 주세요.'

    def has_gguf():
        return path.suffix.casefold() == '.gguf' or (
            path.is_dir() and any(p.suffix.casefold() == '.gguf' for p in path.iterdir()))

    if not path.is_dir() or not (path / 'config.json').is_file():
        if has_gguf():
            raise data.DatasetError(gguf_hint)
        raise data.DatasetError('설정과 가중치 파일이 있는 원본 모델 폴더를 선택하거나, 목록에서 설치해 주세요.')
    cfg = data.decoded(data.read_bytes(path / 'config.json'))
    family = cfg.get('model_type') if isinstance(cfg, dict) else None
    if family == 'exaone':
        raise data.DatasetError('이 EXAONE 버전은 별도 모델 코드가 필요해요. 이 작업대에서는 Qwen 또는 GPT-2 원본을 사용해 주세요.')
    if (not isinstance(family, str) or family not in TARGETS or
            cfg.get('quantization_config') is not None):
        raise data.DatasetError('양자화하지 않은 Qwen2·Qwen2.5·Qwen3 또는 GPT-2의 Safetensors 폴더가 필요해요.')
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
        if has_gguf():
            raise data.DatasetError(gguf_hint)
        raise data.DatasetError('학습용 Safetensors 가중치를 찾지 못했어요. 원본 설치를 다시 쓰거나 가중치 파일을 확인해 주세요.')
    if not all((path / name).is_file() for name in names):
        raise data.DatasetError('Safetensors 가중치 일부가 없어요. 모든 조각을 같은 폴더에 넣어 주세요.')
    return cfg, names


def encode_pair(tokenizer, chat, maximum, family='qwen3'):
    """Keep role and history tokens masked; supervise only the current answer and EOS."""
    if family == 'gpt2':
        prefix = ''.join(GPT2_ROLES[m['role']] + m['content'] + GPT2_SEPARATOR for m in chat[:-1]) + GPT2_ROLES['assistant']
        answer = chat[-1]['content'] + GPT2_END
    else:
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


def encode_split(tokenizer, rows, split, context, system, family='qwen3'):
    records = []
    for i, row in enumerate(rows, 1):
        chat = [dict(role='system', content=system)]
        for j, (question, reply) in enumerate(row.pairs, 1):
            chat += [dict(role='user', content=question), dict(role='assistant', content=reply)]
            record = encode_pair(tokenizer, chat, context, family)
            if record is None:
                raise data.DatasetError(f'{data.SPLIT_NAMES[split]} {i}번째 묶음의 {j}번째 답이 문맥 한도를 넘어요. '
                                        '문답을 줄이거나 더 긴 문맥을 골라 주세요. 자동으로 자르지 않아요.')
            records.append(record)
    return records


def emit(event, **details):
    print(EVENT + json.dumps(dict(event=event, **details), ensure_ascii=False), flush=True)


def offline_environment():
    os.environ.pop('TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD', None)
    os.environ.update(HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', HF_DATASETS_OFFLINE='1',
                      TOKENIZERS_PARALLELISM='false', DO_NOT_TRACK='1', ACCELERATE_MIXED_PRECISION='no',
                      TORCH_FORCE_WEIGHTS_ONLY_LOAD='1')
    # A workbench run is a single process, even when launched from a terminal with distributed settings.
    for key in tuple(os.environ):
        if key in {'RANK', 'WORLD_SIZE', 'LOCAL_RANK', 'LOCAL_WORLD_SIZE', 'MASTER_ADDR', 'MASTER_PORT',
                   'ACCELERATE_USE_CPU', 'ACCELERATE_USE_DEEPSPEED', 'ACCELERATE_USE_FSDP', 'ACCELERATE_USE_MEGATRON_LM'} or key.startswith(
                       ('OMPI_COMM_WORLD_', 'PMI_', 'PMIX_', 'MPI_LOCAL', 'MV2_COMM_WORLD_')):
            del os.environ[key]


def compatible_run(saved, current):
    # Portability across local/Colab filesystems and CPU/CUDA is intentional, not numerical identity.
    def versions(spec):
        values = spec['versions'].copy()
        values['torch'] = values['torch'].split('+', 1)[0]
        return values

    keys = current.keys() - {'versions', 'device', 'dtype'}
    try:
        return versions(saved) == versions(current) and all(saved[key] == current[key] for key in keys)
    except (AttributeError, KeyError, TypeError):
        return False


def save_evaluation(trainer, tokenizer, rows, args, system, family, result):
    report = dict(schema='newai-finetune-evaluation/1', steps=result['steps'], base_type=family,
                  best_validation_loss=result['best_validation_loss'], validation=[
                      {'epoch': log['epoch'], 'step': log['step'], 'loss': log['eval_loss']}
                      for log in trainer.state.log_history if 'eval_loss' in log],
                  holdout=dict(rows=len(rows), status='empty'))
    if rows:
        emit('phase', text='모델을 고른 뒤 보류 문답으로 결과를 한 번 확인하고 있어요.')
        try:
            held = encode_split(tokenizer, rows, 'holdout', args.context, system, family)
        except data.DatasetError:
            report['holdout']['status'] = 'context_or_template'
        else:
            try:
                loss = trainer.evaluate(eval_dataset=held, metric_key_prefix='holdout').get('holdout_loss')
            except (RuntimeError, ValueError):
                loss = None
            if loss is not None and math.isfinite(loss):
                report['holdout'].update(status='scored', examples=len(held), loss=loss)
                result['holdout_evaluated'] = True
                emit('holdout', loss=loss)
            else:
                report['holdout']['status'] = 'unavailable'
        if not result['holdout_evaluated']:
            emit('holdout', text='보류 손실은 계산하지 못했어요. 검증 결과와 어댑터는 그대로 저장해요.')
    checkpoints.write_json(args.out / 'evaluation-summary.json', report)
    result['evaluation_summary'] = 'evaluation-summary.json'


def train(args, system, *, resume=None):
    offline_environment()
    from model.train_core import load_lora, make_trainer

    emit('phase', text='내보낸 검수본과 로컬 모델을 점검하는 중이에요.')
    if args.out.exists() and resume is None:
        raise data.DatasetError('결과 폴더는 덮어쓰지 않아요. 새로운 이름을 정해 주세요.')
    bundle, manifest_sha = data.load_bundle(args.bundle)
    if args.expect_manifest and manifest_sha != args.expect_manifest:
        raise data.DatasetError('확인한 뒤 검수 데이터셋이 바뀌었어요. 폴더를 다시 선택해 주세요.')
    if not all(bundle[name] for name in ('train', 'dev')):
        raise data.DatasetError('학습과 검증에 검수한 문답을 각각 한 묶음 이상 준비해 주세요.')
    config, weights = inspect_base(args.base)
    family = config['model_type']
    limit = config.get('max_position_embeddings', config.get('n_positions'))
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
        raise data.DatasetError('토크나이저를 열 수 없어요. 원본 모델을 다시 설치하거나 필요한 파일을 모두 같은 폴더에 넣어 주세요.') from error
    if family == 'gpt2':
        if not tokenizer.is_fast or tokenizer.eos_token != GPT2_END:
            raise data.DatasetError('GPT-2 원본 토크나이저와 종료 표식이 필요해요.')
        tokenizer.pad_token = tokenizer.eos_token
        template = json.dumps([GPT2_ROLES, GPT2_SEPARATOR, GPT2_END])
    else:
        if not tokenizer.is_fast or not tokenizer.chat_template or tokenizer.pad_token_id is None or tokenizer.eos_token != END:
            raise data.DatasetError('Qwen의 채팅 서식, 끝 표식과 패딩 표식이 있는 원본 토크나이저가 필요해요.')
        template = tokenizer.chat_template
    training = encode_split(tokenizer, bundle['train'], 'train', args.context, system, family)
    validation = encode_split(tokenizer, bundle['dev'], 'dev', args.context, system, family)

    emit('phase', text='기반 가중치의 버전을 확인하고 학습을 준비하는 중이에요.')
    files = {}
    for name in ['config.json', *weights, 'generation_config.json', 'tokenizer.json', 'tokenizer_config.json',
                 'special_tokens_map.json', 'added_tokens.json', 'chat_template.jinja', 'vocab.json', 'merges.txt']:
        path = args.base / name
        if path.is_file():
            files[name] = checkpoints.digest(path)
    dtype = torch.bfloat16 if not args.cpu and torch.cuda.is_bf16_supported() else torch.float32
    counts = {name: len(rows) for name, rows in bundle.items()}
    spec = dict(schema='newai-finetune-run/2', dataset_manifest_sha256=manifest_sha, base_type=family,
                 base_file_sha256=files, chat_template_sha256=sha256(template.encode()).hexdigest(),
                 versions={p: version(p) for p in ('torch', 'transformers', 'peft', 'accelerate', 'tokenizers', 'numpy')},
                 system=system, enable_thinking=False, seed=42, device='cpu' if args.cpu else 'cuda', dtype=str(dtype),
                 epochs=args.epochs, learning_rate=args.learning_rate, context=args.context, batch=args.batch,
                 accumulate=args.accumulate, lora=dict(r=8, alpha=16, dropout=.05, targets=list(TARGETS[family])),
                 supervised='one example per answer; prior turns, user, system and thinking markers masked',
                 split_rows=counts, examples=dict(train=len(training), dev=len(validation)),
                 resume_checkpoints=args.save_checkpoints, checkpoint_interval=checkpoints.INTERVAL,
                 evaluation_summary=args.save_report)
    checkpoint = None
    if resume:
        previous, recipe_hash = resume
        if not compatible_run(previous, spec):
            raise data.DatasetError('이전 학습의 모델, 검수본 또는 학습 도구 버전과 달라요. 처음 학습과 같은 파일과 버전을 사용해 주세요.')
        checkpoint, saved = checkpoints.latest(args.out, recipe_hash)
        emit('phase', text=f'저장된 {saved["global_step"]:,}단계부터 이어서 학습해요.')
    try:
        model = load_lora(args.base, dtype, targets=TARGETS[family])
    except (OSError, ValueError, ImportError) as error:
        raise data.DatasetError('기반 가중치나 LoRA 도구를 열 수 없어요. 원본 모델과 학습 도구 설치를 확인해 주세요.') from error
    if resume is None:
        args.out.mkdir(exist_ok=False)
        checkpoints.write_json(args.out / checkpoints.RECIPE, spec)
        recipe_hash = checkpoints.digest(args.out / checkpoints.RECIPE)

    class Progress(TrainerCallback):
        def on_train_begin(self, _args, state, _control, **_kwargs):
            if checkpoint is not None:
                state.best_model_checkpoint = (str(args.out / f'checkpoint-{state.best_global_step}')
                                               if state.best_global_step else None)

        def on_step_end(self, _args, state, control, **_kwargs):
            emit('step', step=state.global_step, total=state.max_steps)
            if args.save_checkpoints and state.global_step % checkpoints.INTERVAL == 0 and not float(state.epoch).is_integer():
                control.should_save = True

        def on_save(self, _args, state, _control, **_kwargs):
            if args.save_checkpoints:
                checkpoints.seal(args.out / f'checkpoint-{state.global_step}', state.global_step, recipe_hash)
                emit('checkpoint', step=state.global_step)
                checkpoints.trim(args.out, state.global_step, state.best_global_step, recipe_hash)

        def on_evaluate(self, _args, _state, _control, metrics=None, **_kwargs):
            if metrics and any(key.startswith('holdout_') for key in metrics):
                return
            value = (metrics or {}).get('eval_loss')
            if value is None or not math.isfinite(value):
                raise data.DatasetError('검증 손실을 계산하지 못했어요. 자료와 학습 설정을 확인해 주세요.')
            emit('validation', loss=value)

    trainer = make_trainer(args, model, tokenizer, training, validation, callbacks=[Progress()],
                           adapter_only=not args.save_checkpoints, keep=None if args.save_checkpoints else 2)
    trainer.train(resume_from_checkpoint=str(checkpoint) if checkpoint else None)
    if not trainer.state.best_model_checkpoint or trainer.state.best_metric is None:
        raise data.DatasetError('검증을 마친 어댑터를 고르지 못했어요. 결과 폴더를 사용하지 마세요.')
    trainer.save_model(str(args.out / 'best'))
    if not (args.out / 'best' / 'adapter_model.safetensors').is_file():
        raise data.DatasetError('최종 어댑터를 저장하지 못했어요. 결과 폴더를 사용하지 마세요.')
    result = dict(best_validation_loss=trainer.state.best_metric, best_checkpoint=Path(trainer.state.best_model_checkpoint).name,
                   steps=trainer.state.global_step, adapter='best', holdout_evaluated=False)
    if args.save_report:
        save_evaluation(trainer, tokenizer, bundle['holdout'], args, system, family, result)
    checkpoints.write_json(args.out / 'completed.json', result)
    emit('complete', loss=result['best_validation_loss'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', required=True, type=Path)
    parser.add_argument('--base', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--epochs', type=int, choices=range(1, 6))
    parser.add_argument('--context', type=int, choices=CONTEXTS)
    parser.add_argument('--expect-manifest', help='Require the exact export manifest confirmed in the workbench.')
    parser.add_argument('--cuda', action='store_true', help='Require CUDA, with no fallback to CPU.')
    parser.add_argument('--system-stdin', action='store_true', help='Read a UTF-8 system prompt from stdin.')
    parser.add_argument('--save-checkpoints', action='store_true', help='Keep resumable state every 25 steps and after each epoch.')
    parser.add_argument('--save-report', action='store_true', help='Save an aggregate report; score holdout only after selecting the model.')
    parser.add_argument('--resume', action='store_true', help='Resume only a run and checkpoints you created and trust, using its saved settings.')
    args = parser.parse_args()
    args.bundle, args.base, args.out = (path.resolve() for path in (args.bundle, args.base, args.out))
    args.cpu, args.mode, args.batch, args.accumulate, args.learning_rate = not args.cuda, 'lora', 1, 4, 1e-4
    try:
        resume = None
        if args.resume:
            if args.system_stdin or args.epochs or args.context or args.save_checkpoints or args.save_report:
                raise data.DatasetError('이어 할 때는 기존 학습 설정을 써요. 반복, 문맥, 지침과 저장 옵션은 따로 지정하지 마세요.')
            resume = checkpoints.recipe(args.out)
            saved, _ = resume
            args.epochs, args.context = saved.get('epochs'), saved.get('context')
            if args.epochs not in range(1, 6) or args.context not in CONTEXTS or not isinstance(saved.get('system'), str):
                raise data.DatasetError('이전 학습 설정을 읽지 못했어요. 작업대에서 만든 결과 폴더 전체를 선택해 주세요.')
            args.save_checkpoints, args.save_report = True, saved.get('evaluation_summary') is True
            prompt = saved['system']
        else:
            args.epochs, args.context = args.epochs or 1, args.context or 512
            prompt = sys.stdin.buffer.read(8193).decode('utf-8') if args.system_stdin else DEFAULT_SYSTEM
        if len(prompt) > data.MAX_TEXT:
            raise data.DatasetError('캐릭터 지침을 1,500자 이하로 적어 주세요.')
        train(args, data.clean(prompt), resume=resume)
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
