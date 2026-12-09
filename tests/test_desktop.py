"""Desktop boundary regressions and strict reproduction exit behavior."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from boardrev.cli import _write_text
from boardrev.desktop import Job
from boardrev.desktop_worker import inspect_project, hashes, main, verify_tool

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('reproduce', ROOT / 'scripts/reproduce.py')
reproduce = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reproduce)


class StrictTest(unittest.TestCase):
    def test_skip_fails_strict_but_preserves_default(self):
        with patch.object(reproduce, 'has_official_tool', return_value=False), patch.object(reproduce, 'case3', return_value=('通过', 'ok')):
            self.assertEqual(reproduce.main(['--strict']), 1)
            self.assertEqual(reproduce.main([]), 0)

    def test_failure_is_nonzero(self):
        with patch.object(reproduce, 'has_official_tool', return_value=False), patch.object(reproduce, 'case3', return_value=('失败', 'bad')):
            self.assertEqual(reproduce.main([]), 1)

    def test_cli_writes_lf_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / '报告.md'
            _write_text(str(target), '第一行\n第二行\n')
            self.assertEqual(target.read_bytes(), '第一行\n第二行\n'.encode())


class DesktopTest(unittest.TestCase):
    def test_invalid_project_records_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            request = Path(tmp) / 'request.json'
            request.write_text(json.dumps({'action': 'inspect', 'project': 'missing.eprj3'}))
            self.assertEqual(main(str(request)), 1)
            self.assertEqual(json.loads((Path(tmp) / 'result.json').read_text(encoding='utf-8'))['status'], 'failed')

    def test_missing_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, '缺少'):
                verify_tool(Path(tmp))

    def test_duplicate_job_rejected(self):
        job = Job()
        with patch('boardrev.desktop.subprocess.Popen') as process:
            process.return_value.poll.return_value = None
            job.process = process.return_value
            with self.assertRaisesRegex(RuntimeError, '已有任务'):
                job.start({}, Path('unused'))

    def test_real_project_and_source_preservation(self):
        project = ROOT / 'tests/cases/case-01-doc-gen/input/555_breathing_led'
        before = hashes(project)
        with tempfile.TemporaryDirectory(prefix='中文 空格 ') as tmp:
            result = inspect_project({
                'project': str(project / '555_breathing_led.eprj3'), 'bom': '',
                'rails': str(ROOT / 'examples/555_rails.json'),
                'tool': str(ROOT / 'vendor/easyeda-eprj3-skill'),
            }, Path(tmp))
            self.assertEqual((result['components'], result['nets'], result['connected_pins']), (24, 21, 78))
            self.assertEqual(hashes(project), before)
            generated = json.loads((Path(tmp) / 'board.json').read_text(encoding='utf-8'))
            expected = json.loads((ROOT / 'tests/cases/case-01-doc-gen/expected/board.json').read_text(encoding='utf-8'))
            self.assertEqual(generated, expected)


if __name__ == '__main__':
    unittest.main()
