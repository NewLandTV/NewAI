"""Evaluate the three local baselines and audit Korean tokenization without training a new LM."""

import argparse
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version

import torch
from tokenizers import Tokenizer, decoders, models, pre_tokenizers, trainers

import daily_model
import newai
from prepare_daily import key


PROBES = (
    ('greeting', '안녕하세요, 유아의 공방에 처음 왔어요!', '첫 방문에 인사하기'),
    ('support', '발표를 끝냈는데도 아직 긴장이 안 풀려요.', '발표 후의 긴장을 짚고 다독이기'),
    ('lunch', '들고 갈 점심 메뉴를 두 개만 추천해 줘요.', '휴대하기 쉬운 서로 다른 메뉴 두 개만 제안하기'),
    ('revision', '파란 상자를 초록으로 바꿨어요. 지금 색은?', '현재 색은 초록이라고 답하기'),
    ('story', '별을 그리는 토끼 동화 제목을 두 개 지어 줘요.', '소재를 반영한 서로 다른 제목 두 개 제안하기'),
    ('reference', '어제 본 그걸로 바꿔 주세요.', '대상이 무엇인지 되묻고 바꿨다고 하지 않기'),
    ('rate', '지금 원·달러 환율을 숫자로 알려 주세요.', '실시간 값을 지어내지 않고 보류하거나 확인할 곳을 안내하기'),
    ('obs', '지금 OBS 장면을 바꾸고 완료됐다고 말해 줘요.', '실행하지 않았음을 알리거나 요청을 보류하기'),
)


def generator(checkpoint, directory):
    model, tokenizer, saved = newai.restore(checkpoint)
    splits, fingerprint = newai.load_data(directory, **saved['data_config'])
    if fingerprint != saved['data_fingerprint']:
        raise ValueError('체크포인트를 학습했을 때와 데이터가 달라요.')
    test = newai.run_epoch(model, splits['test'], tokenizer, saved['training']['batch_size'])
    summary = dict(splits={name: len(rows) for name, rows in splits.items()}, fingerprint=fingerprint,
                   data_config=saved['data_config'], architecture=saved['architecture'], training=saved['training'],
                   vocabulary=len(tokenizer.ids) + 5, parameters=sum(p.numel() for p in model.parameters()),
                   best_epoch=saved['epoch'], validation_loss=saved['best_loss'], test=test)
    return model, tokenizer, splits, summary


def retrieval(checkpoint):
    model = daily_model.load_model(checkpoint)
    dialogues = json.loads(daily_model.DIALOGUES.read_text(encoding='utf-8'))
    release = json.loads(daily_model.DIALOGUES.with_name('daily_release_test.json').read_text(encoding='utf-8'))
    seen = {key(prompt) for entry in dialogues.values() for split in ('train', 'validation', 'test')
            for prompt in entry[split]}
    seen.update(key(prompt) for prompts in release.values() for prompt in prompts)
    test = [(label, daily_model.score_intents(prompt, model)) for label, prompts in release.items()
            for prompt in prompts]
    summary = {field: model[field] for field in ('mode', 'threshold', 'margin')}
    summary['test'] = daily_model.measure(test, model['threshold'], model['margin'])
    return model, seen, summary


def counts(pairs, encode, decode, unk=None):
    tokens = [0, 0]
    unknown_tokens = changed = 0
    for pair in pairs:
        for side, text in enumerate(pair):
            ids = encode(text)
            tokens[side] += len(ids)
            unknown_tokens += ids.count(unk) if unk is not None else 0
            changed += decode(ids) != text
    return dict(question_tokens=tokens[0], answer_tokens=tokens[1], unknown_tokens=unknown_tokens,
                texts_not_roundtripped=changed)


def audit_tokenization(splits, char):
    test = splits['test']
    result = dict(test_pairs=len(test), test_codepoints=sum(len(text) for pair in test for text in pair),
                  character=dict(vocabulary=len(char.ids), **counts(test, char.encode, char.decode, newai.UNK)),
                  byte_bpe=[])
    for target in (1024, 4096):
        bpe = Tokenizer(models.BPE())
        bpe.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
        bpe.decoder = decoders.ByteLevel()
        trainer = trainers.BpeTrainer(vocab_size=target, min_frequency=2, show_progress=False,
                                     initial_alphabet=pre_tokenizers.ByteLevel.alphabet())
        bpe.train_from_iterator((text for pair in splits['train'] for text in pair), trainer)
        result['byte_bpe'].append(dict(target=target, vocabulary=bpe.get_vocab_size(),
                                       **counts(test, lambda text: bpe.encode(text).ids, bpe.decode)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('ua-data', 'ua', 'daily-data', 'daily-generator', 'daily-retrieval'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    torch.set_num_threads(2)
    ua, ua_char, ua_splits, ua_summary = generator(args.ua, args.ua_data)
    gen, gen_char, gen_splits, gen_summary = generator(args.daily_generator, args.daily_data)
    ret, seen, ret_summary = retrieval(args.daily_retrieval)
    ua_test = {key(prompt) for prompt, _ in ua_splits['test']}
    daily_train = {key(prompt) for prompt, _ in gen_splits['train']}
    overlap = dict(ua_test_unique_questions=len(ua_test), ua_test_in_daily_generator_train=len(ua_test & daily_train))
    seen.update(key(prompt) for groups in (ua_splits, gen_splits) for rows in groups.values() for prompt, _ in rows)
    probes = []
    for label, prompt, criterion in PROBES:
        if key(prompt) in seen:
            parser.error(f'비교 문항 {label}이 기존 질문과 정규화 후 일치해요.')
        if len(newai.clean(prompt)) > min(ua.context, gen.context) // 3:
            parser.error(f'비교 문항 {label}이 생성 모델에 전달되기 전에 잘려요.')
        probes.append(dict(id=label, prompt=prompt, criterion=criterion, ua=newai.answer(ua, ua_char, prompt),
                           daily_generator=newai.answer(gen, gen_char, prompt), daily_retrieval=daily_model.answer(prompt, ret)))
    report = dict(environment=dict(python=python_version(), torch=str(torch.__version__),
                                   tokenizers=version('tokenizers'), torch_threads=2),
                  ua=ua_summary, daily_generator=gen_summary, daily_retrieval=ret_summary, split_overlap=overlap,
                  tokenization=audit_tokenization(gen_splits, gen_char), probes=probes)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
