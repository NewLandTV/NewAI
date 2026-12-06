"""Local workbench checks. The optional media and CPU fixtures use only synthetic data."""
from dataclasses import replace
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch

from model.finetune import dataset as data, media, training


def record(split, prompt, answer, name=None):
    name = name or split
    return data.reviewed(data.source_key('m', name), data.source_key('s', name), split, [(prompt, answer)])


def choices():
    return (record('train', '가상 공방 지붕에 어떤 재료를 쓰나요?', '참나무 계단을 추천합니다.'),
            record('dev', '가상 정원의 입구는 어디인가요?', '동쪽에 있습니다.'),
            record('holdout', '가나 다라 마바 사아 자차 카타 파하 ' * 66, '평가용 문답입니다.'))


def sample_mp4(folder):
    if not all(shutil.which(x) for x in ('ffmpeg', 'ffprobe', 'tesseract')) or not find_spec('PIL'):
        raise unittest.SkipTest('FFmpeg, Tesseract and Pillow are required for the optional MP4 fixture')
    subtitle = folder / 'example.srt'
    subtitle.write_text('1\n00:00:00,100 --> 00:00:01,500\n[Host] Choose the workshop roof.\n', encoding='utf-8')
    video = folder / '가상 공방.mp4'
    result = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=black:s=960x540:d=2:r=6',
        '-i', str(subtitle), '-vf', "drawtext=text='Workshop roof':fontcolor=white:fontsize=42:x=110:y=446,"
        "drawtext=text='Viewer chat':fontcolor=white:fontsize=34:x=690:y=112", '-c:v', 'libx264', '-threads', '2',
        '-pix_fmt', 'yuv420p', '-c:s', 'mov_text', '-metadata:s:s:0', 'language=eng', str(video)],
        capture_output=True, timeout=20)
    if result.returncode:
        raise unittest.SkipTest('FFmpeg fixture needs a build with drawtext, a font, and libx264')
    return video


class DatasetTests(unittest.TestCase):
    def test_review_rejects_identifiers_role_tokens_empty_and_cross_split_questions(self):
        for sample in ('???', 'x@example.invalid', 'https://example.invalid', '@placeholder',
                       '<|im_start|> 질문', '<think>숨길 글</think>', '<tool_call>표지'):
            with self.subTest(sample=sample), self.assertRaises(data.DatasetError):
                record('train', sample, '가상 답입니다.')
        first = record('train', '공방 지붕 재료?', '예시 답이에요.')
        other = record('dev', '공방 지붕 재료！', '또 다른 가상 답이에요.')
        with self.assertRaisesRegex(data.DatasetError, '같은 질문'):
            data.checked([first, other])
        with self.assertRaisesRegex(data.DatasetError, '같은 원본'):
            data.checked([first, replace(other, origin=first.origin)])
        with self.assertRaisesRegex(data.DatasetError, '같은 출처 묶음'):
            data.checked([first, replace(other, group=first.group)])

    def test_project_roundtrip_and_frozen_export(self):
        single, dev, holdout = choices()
        second = record('train', '두 차례 문답이에요.', '첫 답이에요.')
        multi = replace(second, pairs=second.pairs + (('이어지는 가상 질문입니다.', '두 번째 답이에요.'),))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / '가상.newai-finetune.json'
            rows = (single, multi, dev, holdout)
            data.save_project(project, rows)
            self.assertEqual(data.load_project(project), rows)
            target = root / '검수본'
            data.export_bundle(target, rows, n1=True)
            groups, digest = data.load_bundle(target)
            self.assertEqual(groups, {'train': (single, multi), 'dev': (dev,), 'holdout': (holdout,)})
            self.assertEqual(len(digest), 64)
            self.assertEqual(json.loads((target/'n1_train.jsonl').read_text(encoding='utf-8')),
                             dict(zip(('user', 'assistant'), single.pairs[0])))
            with self.assertRaises(FileExistsError):
                data.export_bundle(target, rows)
            raw = target / 'train.jsonl'
            raw.write_bytes(raw.read_bytes() + b'\n')
            with self.assertRaisesRegex(data.DatasetError, '바뀌었어요'):
                data.load_bundle(target)

    def test_srt_and_invalid_crop(self):
        raw = '1\r\n00:00:00,100 --> 00:00:01,200\r\n<i>가상</i>\r\n자막\r\n'.encode('utf-8-sig')
        self.assertEqual(media.parse_srt(raw, 500, 1000), [media.Candidate('track', 100, 1200, '가상\n자막')])
        self.assertFalse(media.parse_srt(raw, 1200, 2000))
        with self.assertRaises(media.MediaError):
            media.crop_box((.1, .1, .101, .101), 960, 540)
        with self.assertRaises(media.MediaError):
            media.sample_count(0, 124_000, 1000)
        task = media.Job()
        task.stopped.set()
        with self.assertRaises(media.Cancelled):
            task.run('ffmpeg', ['-version'], timeout=5, error='cancelled')


class TemplateTokenizer:
    eos_token_id = 1
    all_special_ids = [1]

    def apply_chat_template(self, messages, *, tokenize, add_generation_prompt, enable_thinking):
        assert not tokenize and not enable_thinking
        rendered = ''
        for i, message in enumerate(messages):
            role = message['role']
            think = training.THINK_PAD if role == 'assistant' and i == len(messages)-1 else ''
            rendered += f'<|im_start|>{role}\n' + think + message['content'] + training.END + '\n'
        return rendered + (training.ASSISTANT_START + training.THINK_PAD if add_generation_prompt else '')

    def encode(self, text, *, add_special_tokens):
        assert not add_special_tokens
        ids = [ord(c)+10 for c in text.removesuffix(training.END)]
        return ids + [1] if text.endswith(training.END) else ids


class TrainingBoundaryTests(unittest.TestCase):
    def test_two_turn_mask_learns_only_one_reply_at_a_time(self):
        row = replace(choices()[0], pairs=(('가상 질문', '첫 대답'), ('가상 정정', '다음 답변')))
        tok = TemplateTokenizer()
        first, second = training.encode_split(tok, (row,), 'train', 512, '가상 캐릭터')
        for item, (_, answer) in zip((first, second), row.pairs):
            expected = tok.encode(answer + training.END, add_special_tokens=False)
            self.assertEqual(item['labels'][-len(expected):], expected)
            self.assertTrue(all(value == -100 for value in item['labels'][:-len(expected)]))
        prior = ''.join(chr(i-10) for i in second['input_ids'][:-1])
        self.assertIn('첫 대답', prior)
        self.assertIn(training.THINK_PAD, prior)
        with self.assertRaisesRegex(data.DatasetError, '문맥 한도'):
            training.encode_split(tok, (row,), 'dev', 10, '가상 캐릭터')

    def test_nonconforming_template_and_gguf_do_not_train(self):
        tok = TemplateTokenizer()
        row = choices()[0]
        with patch.object(tok, 'apply_chat_template', return_value='incompatible template'):
            with self.assertRaisesRegex(data.DatasetError, '채팅 서식'):
                training.encode_split(tok, (row,), 'train', 512, '가상 캐릭터')
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'config.json').write_bytes(data.json_bytes({'model_type': 'qwen3'}))
            (root/'fixture.gguf').touch()
            with self.assertRaisesRegex(data.DatasetError, 'GGUF'):
                training.inspect_base(root)


class MediaTests(unittest.TestCase):
    def test_delayed_ocr_pipe_receives_all_input(self):
        source = 'import sys,time; time.sleep(.35); print(len(sys.stdin.buffer.read()))'
        raw = b'X' * 512_000
        result = media.Job().run(sys.executable, ['-c', source], data=raw, timeout=5, error='pipe test')
        self.assertEqual(int(result.strip()), len(raw))

    def test_exact_file_identity_and_changed_source(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = sample_mp4(root)
            original = media.open_video(media.Job(), path)
            copy = shutil.copyfile(path, root/'이름만 바꾼 영상.mp4')
            self.assertEqual(media.open_video(media.Job(), copy).origin, original.origin)
            rows = media.subtitles(media.Job(), original, original.tracks[0], 550, 1600)
            self.assertEqual([c.text for c in rows], ['[Host] Choose the workshop roof.'])
            self.assertEqual(rows[0].start_ms, 100)
            with path.open('ab') as handle:
                handle.write(b'fixture changed')
            with self.assertRaisesRegex(media.MediaError, '영상이 달라요'):
                media.preview(media.Job(), original, 0)


def tiny_qwen(folder):
    import torch
    from tokenizers import Tokenizer, decoders, models, pre_tokenizers, trainers
    from transformers import PreTrainedTokenizerFast, Qwen3Config, Qwen3ForCausalLM

    engine = Tokenizer(models.BPE())
    engine.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    engine.decoder = decoders.ByteLevel()
    special = ['<|endoftext|>', '<|im_start|>', training.END]
    engine.train_from_iterator(['system\nuser\nassistant\n', '가상 문답 연습.'], trainers.BpeTrainer(
        vocab_size=300, special_tokens=special, initial_alphabet=pre_tokenizers.ByteLevel.alphabet()))
    template = ("{%- for m in messages %}{{- '<|im_start|>' + m.role + '\\n' }}"
                "{%- if loop.last and m.role == 'assistant' %}{{- '<think>\\n\\n</think>\\n\\n' }}{%- endif %}"
                "{{- m.content + '<|im_end|>\\n' }}{%- endfor %}"
                "{%- if add_generation_prompt %}{{- '<|im_start|>assistant\\n' }}"
                "{%- if not enable_thinking %}{{- '<think>\\n\\n</think>\\n\\n' }}{%- endif %}{%- endif %}")
    tok = PreTrainedTokenizerFast(tokenizer_object=engine, eos_token=training.END, pad_token=special[0],
                                   additional_special_tokens=[special[1]], chat_template=template)
    tok.save_pretrained(folder)
    torch.manual_seed(19)
    model = Qwen3ForCausalLM(Qwen3Config(vocab_size=len(tok), hidden_size=24, intermediate_size=48, num_hidden_layers=1,
        num_attention_heads=3, num_key_value_heads=1, head_dim=8, max_position_embeddings=1024,
        tie_word_embeddings=True, pad_token_id=tok.pad_token_id, eos_token_id=tok.eos_token_id))
    model.save_pretrained(folder, safe_serialization=True)


@unittest.skipUnless(find_spec('PySide6'), 'PySide6 is required for local window checks')
class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from model.finetune.studio import Studio
        self.window = Studio()
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def wait(self, test, timeout=15):
        from PySide6.QtTest import QTest
        until = monotonic() + timeout
        while not test() and monotonic() < until:
            QTest.qWait(25)
        self.assertTrue(test(), f'{self.window.video.status.text()} / {self.window.training.status.text()}')

    def test_direct_entry_requires_review_and_keeps_no_draft(self):
        from PySide6.QtWidgets import QFileDialog
        win = self.window
        win.tabs.setCurrentIndex(1)
        form = win.review
        form.group.setText('가상 수업 1회')
        pair = form.pairs.currentWidget()
        pair.question.setPlainText('가상 공방은 누가 세웠나요?')
        pair.reply.setPlainText('이 이야기에서는 설계자가 세웠어요.')
        form.approve.setChecked(True)
        pair.reply.insertPlainText(' 가상 예시입니다.')
        form.commit.click()
        self.assertFalse(form.rows)
        form.approve.setChecked(True)
        form.commit.click()
        self.assertEqual(len(form.rows), 1)
        form.pairs.currentWidget().question.setPlainText('저장되면 안 되는 미검수 글')
        with TemporaryDirectory() as directory:
            path = Path(directory)/'가상 작업.newai-finetune.json'
            with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(path), '')):
                win.save_btn.click()
            self.assertEqual(data.load_project(path), form.rows)
            self.assertNotIn('미검수', path.read_text(encoding='utf-8'))

    def test_video_drag_extract_review_reopen_and_export(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QFileDialog, QMessageBox, QPushButton, QRadioButton

        win = self.window
        win.resize(940, 680)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            video = sample_mp4(root)
            mp4 = next(btn for btn in win.video.findChildren(QPushButton) if btn.text() == 'MP4 열기…')
            with (patch.object(QFileDialog, 'getOpenFileName', return_value=(str(video), '')),
                  patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Cancel)):
                mp4.click()
            self.assertIsNone(win.video.video)
            with (patch.object(QFileDialog, 'getOpenFileName', return_value=(str(video), '')),
                  patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes)):
                mp4.click()
            self.wait(lambda: not win.video.busy)
            self.assertFalse(win.video.frame.image.isNull())
            win.video.read_track.click()
            self.wait(lambda: not win.video.busy)
            left = Qt.MouseButton.LeftButton
            frame = win.video.frame

            def drag(x1, y1, x2, y2):
                rect = frame.bounds()
                points = [QPoint(round(rect.x() + rect.width()*x), round(rect.y() + rect.height()*y))
                          for x, y in [(x1, y1), (x2, y2)]]
                QTest.mousePress(frame, left, pos=points[0])
                QTest.mouseMove(frame, points[1])
                QTest.mouseRelease(frame, left, pos=points[1])

            drag(.075, .78, .60, .97)
            next(rb for rb in win.video.findChildren(QRadioButton) if rb.text() == '채팅창').click()
            drag(.68, .14, .99, .33)
            win.video.languages.setCurrentIndex(win.video.languages.findData('eng'))
            win.video.read_ocr.click()
            self.wait(lambda: not win.video.busy)
            found = win.video.candidates
            self.assertEqual({(c.kind, c.text) for c in found}, {('track', '[Host] Choose the workshop roof.'),
                             ('caption', 'Workshop roof'), ('chat', 'Viewer chat')})
            self.assertEqual(len(found), 3)
            win.video.list.selectRow(next(i for i, row in enumerate(found) if row.kind == 'chat'))
            win.video.take.click()
            self.assertEqual(win.tabs.currentIndex(), 1)
            form = win.review
            pair = form.pairs.currentWidget()
            self.assertEqual(pair.question.toPlainText(), 'Viewer chat')
            pair.question.setPlainText('가상 채팅 질문을 교정했어요. 첫 지붕 재료는 무엇인가요?')
            pair.reply.setPlainText('참나무 계단을 추천합니다.')
            form.approve.setChecked(True)
            form.commit.click()
            self.assertEqual(form.rows[0].origin, win.video.video.origin)
            before = form.rows
            path = root/'공방.newai-finetune.json'
            with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(path), '')):
                win.save_btn.click()
            with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(path), '')):
                win.open_btn.click()
            self.assertEqual(form.rows, before)
            self.assertFalse(win.video.candidates)
            raw = path.read_text(encoding='utf-8')
            self.assertNotIn('Workshop roof', raw)
            self.assertNotIn('Viewer chat', raw)
            self.assertNotIn(str(video), raw)
            out = root/'검수본'
            form.compat.setChecked(True)
            with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(out), '')):
                form.export_button.click()
            self.assertEqual(data.load_bundle(out)[0]['train'], before)
            self.assertEqual(win.training.paths['bundle'], out)

    @unittest.skipUnless(all(find_spec(name) for name in ('torch', 'transformers', 'peft', 'accelerate')),
                         'Optional local training dependencies are required')
    def test_confirm_cancel_and_finish_cpu_lora_without_scoring_holdout(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QFileDialog, QMessageBox, QPushButton

        win = self.window
        win.tabs.setCurrentIndex(2)
        ui = win.training
        with TemporaryDirectory() as directory:
            root = Path(directory)
            base, bundle, out = root/'가상 Qwen3', root/'검수본', root/'학습 완료'
            tiny_qwen(base)
            data.export_bundle(bundle, choices())
            for name, path in [('검수 데이터셋 선택', bundle), ('기반 모델 선택', base), ('결과 폴더 선택', out)]:
                target = next(btn for btn in ui.findChildren(QPushButton) if btn.accessibleName() == name)
                with (patch.object(QFileDialog, 'getExistingDirectory', return_value=str(path)),
                      patch.object(QFileDialog, 'getSaveFileName', return_value=(str(path), ''))):
                    target.click()

            def confirm(text):
                def press():
                    dialog = self.app.activeModalWidget()
                    if isinstance(dialog, QMessageBox):
                        for button in dialog.buttons():
                            if button.text() == text:
                                button.click()
                                return
                        dialog.reject()
                QTimer.singleShot(30, press)
                ui.start.click()

            confirm('취소')
            self.assertFalse(ui.busy)
            self.assertFalse(out.exists())
            confirm('이 PC에서 시작')
            self.assertTrue(ui.busy)
            ui.stop.click()
            self.wait(lambda: not ui.busy)
            self.assertFalse((out/'completed.json').exists())
            if out.exists():
                ui.paths['out'] = out = root/'새 학습 완료'
            confirm('이 PC에서 시작')
            self.wait(lambda: not ui.busy, timeout=65)
            self.assertEqual(ui.completed, out, ui.status.text())
            result = data.decoded((out/'completed.json').read_bytes())
            self.assertFalse(result['holdout_evaluated'])
            spec = data.decoded((out/'run-spec.json').read_bytes())
            self.assertEqual(spec['examples'], {'train': 1, 'dev': 1})
            self.assertTrue((out/'best'/'adapter_model.safetensors').stat().st_size)


if __name__ == '__main__':
    unittest.main()
