import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch
from urllib.error import URLError
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'integrations/ai-project'))
from ua_desktop_runtime import activate
from ua_updates import check, describe


def bundle(path, **extra):
    with ZipFile(path, 'w') as content:
        for name, data in {'package.json': '{"version":"1.7.0-dev"}', 'NewAI.ico': 'icon',
                           'model/workbench-service.mjs': '// fixture', 'integrations/ai-project/ua_live.py': '# fixture',
                           **extra}.items():
            content.writestr(name, data)


class DesktopTests(TestCase):
    def test_package_activates_in_own_version_folder_and_does_not_replace_previous_versions(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / 'app.zip'
            parent = root / '사용자 공간'
            bundle(archive)
            version_a = activate(archive, parent)
            self.assertEqual(activate(archive, parent), version_a)
            (version_a / 'previous-marker').touch()
            bundle(archive, **{'model/providers.mjs': '// updated'})
            version_b = activate(archive, parent)
            self.assertNotEqual(version_a, version_b)
            self.assertTrue((version_a / 'previous-marker').exists())
            self.assertEqual(json.loads((version_b / 'package.json').read_text())['version'], '1.7.0-dev')

    def test_package_does_not_extract_outside_its_root(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / 'app.zip'
            for name in ('../outside', '/absolute', 'C:/elsewhere', '..\\outside'):
                bundle(archive, **{name: 'not allowed'})
                with self.assertRaisesRegex(RuntimeError, '압축 내용'):
                    activate(archive, root / 'runtime')
            self.assertEqual(list((root / 'runtime').iterdir()), [])

    def test_explicit_version_check_never_updates_or_treats_a_prerelease_as_stable(self):
        self.assertIn('현재 버전이 더 앞서', describe('1.7.0-dev', 'v1.6.0'))
        self.assertIn('새 버전을', describe('1.7.0-dev', 'v1.7.0'))
        self.assertIn('같아요', describe('1.7.0', 'v1.7.0'))
        opener = MagicMock()
        with patch('ua_updates.build_opener', return_value=opener):
            response = opener.open.return_value.__enter__.return_value
            response.read.return_value = b'{"tag_name":"v1.8.0","draft":false,"prerelease":false}'
            self.assertIn('v1.8.0', check('1.7.0-dev'))
            response.read.return_value = b'{"tag_name":"v1.8.0-dev","draft":false,"prerelease":true}'
            with self.assertRaisesRegex(RuntimeError, '최신 버전을 확인하지 못했어요'):
                check('1.7.0-dev')
            opener.open.side_effect = URLError('offline')
            with self.assertRaisesRegex(RuntimeError, '현재 v1.7.0-dev'):
                check('1.7.0-dev')
