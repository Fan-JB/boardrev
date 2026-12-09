"""Build a versioned Windows directory distribution with verified resources."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from boardrev.desktop_worker import REVISION, hashes, verify_tool


def main() -> None:
    tool = ROOT / 'vendor/easyeda-eprj3-skill'
    verify_tool(tool)
    stage = ROOT / 'build/desktop-resources'
    if stage.exists():
        raise RuntimeError(f'Build staging already exists: {stage}. Use a fresh checkout for a new build.')
    target = stage / 'vendor/easyeda-eprj3-skill'
    shutil.copytree(tool, target, ignore=shutil.ignore_patterns('.git', '__pycache__'))
    (target / 'boardrev-manifest.json').write_text(json.dumps(
        {'revision': REVISION, 'files': hashes(target)}, indent=2), encoding='utf-8', newline='\n')
    import nicegui
    subprocess.run([
        sys.executable, '-m', 'PyInstaller', '--onedir', '--windowed',
        '--name', 'BoardRev', '--paths', str(ROOT / 'src'),
        '--collect-all', 'nicegui', '--collect-all', 'webview',
        '--add-data', f'{target};vendor/easyeda-eprj3-skill',
        '--hidden-import', 'boardrev.desktop_worker',
        '--distpath', str(ROOT / 'dist'), '--workpath', str(ROOT / 'build/pyinstaller'),
        '--specpath', str(ROOT / 'build'), str(ROOT / 'scripts/desktop_entry.py'),
    ], check=True)
    destination = ROOT / 'dist/BoardRev'
    shutil.copy2(ROOT / 'LICENSE', destination / 'LICENSE.txt')
    shutil.copy2(ROOT / 'docs/桌面版使用说明.md', destination / '使用说明.md')
    shutil.copytree(ROOT / 'tests/cases/case-01-doc-gen/input/555_breathing_led', destination / 'examples/555_breathing_led')
    shutil.copy2(ROOT / 'examples/555_rails.json', destination / 'examples/555_rails.json')
    shutil.make_archive(str(ROOT / 'dist/BoardRev-Windows-x64'), 'zip', ROOT / 'dist', 'BoardRev')


if __name__ == '__main__':
    main()
