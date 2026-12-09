"""Isolated desktop jobs. The UI owns and terminates the process tree."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import traceback
from dataclasses import asdict
from pathlib import Path

from .checks import format_report, run_all
from .reader import read_project, load_bom

REVISION = "acb1ed3a8c25cd4365cff95198885e46902b054d"


def write_json(path: Path, data: object) -> None:
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
    temporary.replace(path)


def hashes(folder: Path) -> dict[str, str]:
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob('*')) if p.is_file()}


def command(args: list[str], timeout: int = 15) -> str:
    result = subprocess.run(args, capture_output=True, text=True, encoding='utf-8',
                            errors='replace', timeout=timeout,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or f'退出码 {result.returncode}')
    return result.stdout.strip()


def verify_tool(tool: Path) -> str:
    for script in ('build.js', 'netlist.js'):
        if not (tool / 'scripts' / script).is_file():
            raise ValueError(f'官方工具缺少 scripts/{script}')
    manifest = tool / 'boardrev-manifest.json'
    if manifest.is_file():
        data = json.loads(manifest.read_text(encoding='utf-8'))
        if data['revision'] != REVISION:
            raise ValueError('官方工具版本不符')
        actual = hashes(tool)
        actual.pop('boardrev-manifest.json')
        if data['files'] != actual:
            raise ValueError('随包官方工具校验失败，请重新解压完整软件包')
    else:
        revision = command(['git', '-C', str(tool), 'rev-parse', 'HEAD'])
        if revision != REVISION:
            raise ValueError(f'官方工具版本不符，应为 {REVISION}，实际 {revision}')
        if command(['git', '-C', str(tool), 'status', '--porcelain']):
            raise ValueError('官方工具存在本地修改，请核对后重试')
    return REVISION


def environment(request: dict) -> dict:
    rows = []
    for name, action in (
        ('Node.js', lambda: command(['node', '--version'])),
        ('官方工程工具', lambda: verify_tool(Path(request['tool']))),
        ('嘉立创 EDA 连接', lambda: command([request['eda'], 'doctor'], timeout=20)),
    ):
        try:
            detail = action()
            rows.append({'name': name, 'ok': True, 'detail': detail})
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
            rows.append({'name': name, 'ok': False, 'detail': str(error)})
    return {'environment': rows, 'python': sys.version}


def inspect_project(request: dict, output: Path) -> dict:
    project = Path(request['project']).resolve()
    if not project.is_file() or project.suffix.lower() != '.eprj3':
        raise ValueError('请选择存在的 .eprj3 工程文件')
    if output.is_relative_to(project.parent):
        raise ValueError('结果目录必须位于工程目录之外')
    tool = Path(request['tool']).resolve()
    revision = verify_tool(tool)
    node = command(['node', '--version'])
    source_hashes = hashes(project.parent)
    write_json(output / 'inputs.json', {'project': str(project), 'files': source_hashes})
    print('正在复制工程快照', flush=True)
    snapshot = output / 'input' / 'project'
    shutil.copytree(project.parent, snapshot)
    bom = None
    if request['bom'].strip():
        original = Path(request['bom']).resolve()
        load_bom(original)
        bom = output / 'input' / 'selected-BOM.csv'
        shutil.copyfile(original, bom)
    rails = None
    if request['rails'].strip():
        original = Path(request['rails']).resolve()
        rails = output / 'input' / 'rails.json'
        shutil.copyfile(original, rails)
    write_json(output / 'snapshot.json', hashes(output / 'input'))
    print('正在读取网表与器件参数', flush=True)
    report = read_project(snapshot, bom=bom, rails=rails, tool=tool)
    print('正在运行电气规则', flush=True)
    results = run_all(report.board)
    write_json(output / 'board.json', report.board.to_dict())
    (output / 'report.md').write_text(format_report(results), encoding='utf-8', newline='\n')
    if hashes(project.parent) != source_hashes:
        raise RuntimeError('运行期间源工程发生变化，请基于最新工程重新检查')
    return {
        'summary': report.summary(), 'components': report.components, 'nets': report.nets,
        'connected_pins': report.connected_pins, 'unconnected': report.unconnected,
        'warnings': report.warnings, 'findings': [asdict(result) for result in results],
        'versions': {'python': sys.version, 'node': node, 'official': revision},
        'source_unchanged': True,
    }


def main(request_path: str) -> int:
    request_file = Path(request_path)
    output = request_file.parent
    try:
        request = json.loads(request_file.read_text(encoding='utf-8'))
        result = environment(request) if request['action'] == 'environment' else inspect_project(request, output)
        write_json(output / 'result.json', {'status': 'completed', **result})
        print('任务完成', flush=True)
        return 0
    except Exception as error:
        traceback.print_exc()
        write_json(output / 'result.json', {'status': 'failed', 'error': str(error)})
        return 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1]))
