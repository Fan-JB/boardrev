"""Windows desktop entry point; workers reuse the existing BoardRev checks."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from multiprocessing import freeze_support
from pathlib import Path
from uuid import uuid4

from .desktop_worker import write_json


class Job:
    def __init__(self) -> None:
        self.process: subprocess.Popen | None = None
        self.output: Path | None = None
        self.log = None

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self, request: dict, root: Path) -> None:
        if self.running:
            raise RuntimeError('已有任务正在运行')
        self.output = root / f'{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:8]}'
        self.output.mkdir(parents=True)
        request_path = self.output / 'request.json'
        write_json(request_path, request)
        args = [sys.executable, '--worker', str(request_path)] if getattr(sys, 'frozen', False) else [
            sys.executable, '-m', 'boardrev.desktop_worker', str(request_path)]
        self.log = (self.output / 'run.log').open('w', encoding='utf-8', newline='\n')
        env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUNBUFFERED': '1'}
        try:
            self.process = subprocess.Popen(args, stdout=self.log, stderr=self.log, env=env,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        except OSError:
            self.log.close()
            raise

    def stop(self) -> None:
        if self.running:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/PID', str(self.process.pid), '/T', '/F'],
                               capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                self.process.terminate()
            self.process.wait(timeout=10)
            write_json(self.output / 'result.json', {'status': 'cancelled', 'error': '用户取消任务'})
        if self.log is not None:
            self.log.close()


def resource_root() -> Path:
    if getattr(sys, 'frozen', False):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[2]


def main() -> None:
    freeze_support()
    if len(sys.argv) > 1 and sys.argv[1] == '--worker':
        from .desktop_worker import main as worker_main
        raise SystemExit(worker_main(sys.argv[2]))
    from nicegui import app, ui

    browser = '--browser' in sys.argv
    job = Job()
    app.on_shutdown(job.stop)
    app.native.window_args['confirm_close'] = True
    app.native.window_args['min_size'] = (800, 600)
    base = resource_root()
    results_root = Path(os.environ['LOCALAPPDATA']) / 'BoardRev' / 'runs'
    eda_path = shutil.which('lceda-pro')

    @ui.page('/')
    def index():
        ui.add_css('''
        body { background: #f6f8fb; color: #182338; font-family: "Segoe UI", "Microsoft YaHei", sans-serif; }
        .q-header { background: white; color: #182338; border-bottom: 1px solid #dde3ec; }
        .workspace { width: 100%; max-width: 1140px; margin: auto; padding: 28px; }
        .surface { background: white; border: 1px solid #dde3ec; border-radius: 12px; padding: 24px; }
        .q-btn { min-height: 44px; transition: transform 140ms, opacity 140ms; }
        .q-btn:active { transform: scale(.97); }
        .q-field input, .q-field textarea { font-size: 16px; }
        .q-tab-panel { padding: 0; animation: appear 180ms ease-out; }
        .q-tab { min-height: 48px; }
        .q-expansion-item { border-bottom: 1px solid #e5e9f0; }
        @keyframes appear { from { opacity: 0; transform: translateY(3px); } to { opacity: 1; transform: none; } }
        @media (max-width: 700px) { .workspace { padding: 12px; } .surface { padding: 16px; } }
        @media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation: none !important; transition: none !important; } }
        ''')
        with ui.header().classes('items-center px-7 py-3'):
            ui.icon('memory', size='28px').classes('text-blue-700')
            ui.label('BoardRev').classes('text-xl font-semibold')
            ui.label('工程检查工作台').classes('text-sm text-slate-500 ml-3')
        with ui.column().classes('workspace gap-6'):
            with ui.tabs().classes('w-full justify-start') as tabs:
                input_tab = ui.tab('工程检查', icon='folder_open')
                result_tab = ui.tab('检查结果', icon='fact_check')
                settings_tab = ui.tab('环境设置', icon='settings')
            with ui.tab_panels(tabs, value=input_tab).classes('w-full bg-transparent'):
                with ui.tab_panel(input_tab):
                    with ui.column().classes('surface w-full gap-5'):
                        ui.label('检查已有工程').classes('text-2xl font-semibold')
                        ui.label('读取工程连接与器件参数，查看每条电气规则的判定依据。').classes('text-slate-600')

                        async def pick(field, filters):
                            if browser:
                                ui.notify('请在输入框填写本地文件的完整路径')
                                return
                            import webview
                            selected = await app.native.main_window.create_file_dialog(
                                webview.FileDialog.OPEN, allow_multiple=False, file_types=filters)
                            if selected:
                                field.value = selected[0]

                        def file_field(label, filters):
                            with ui.row().classes('w-full items-center gap-3'):
                                field = ui.input(label).props('outlined clearable').classes('grow')
                                ui.button('选择文件', icon='folder_open', on_click=lambda: pick(field, filters)).props('outline')
                            return field

                        project = file_field('工程文件 .eprj3', ('EDA 工程 (*.eprj3)',))
                        bom = file_field('BOM 文件（可选，默认查找工程 exports 目录）', ('BOM (*.csv)',))
                        rails = file_field('电压范围 JSON（可选）', ('电压范围 (*.json)',))
                        ui.label('电压文件格式示例  {"VBAT": [3.0, 4.2]}。缺失参数将列入检查提示。').classes('text-sm text-slate-500')
                        with ui.row().classes('gap-3'):
                            inspect_button = ui.button('开始检查', icon='play_arrow')
                            cancel_button = ui.button('取消任务', icon='stop', on_click=job.stop).props('outline')
                            cancel_button.disable()
                        status = ui.label('请选择要检查的工程').classes('text-slate-600')
                        log = ui.log(max_lines=150).classes('w-full h-40 bg-slate-50')
                with ui.tab_panel(result_tab):
                    results = ui.column().classes('surface w-full gap-4')
                    with results:
                        ui.label('完成一次工程检查后，在这里查看结果。').classes('text-slate-600')
                with ui.tab_panel(settings_tab):
                    with ui.column().classes('surface w-full gap-5'):
                        ui.label('运行环境').classes('text-2xl font-semibold')
                        eda = ui.input('嘉立创 EDA 程序路径', value=eda_path if eda_path else '').props('outlined').classes('w-full')
                        tool = ui.input('官方工程工具目录', value=str(base / 'vendor/easyeda-eprj3-skill')).props('outlined').classes('w-full')
                        ui.label(f'检查记录保存在 {results_root}').classes('text-sm text-slate-500 break-all')
                        environment_button = ui.button('检测环境', icon='search')
                        environment_results = ui.column().classes('w-full gap-3')

        async def start(action):
            if job.running:
                ui.notify('已有任务正在运行')
                return
            if action == 'inspect' and not project.value:
                ui.notify('请选择 .eprj3 工程文件', type='warning')
                return
            request = {'action': action, 'project': project.value or '', 'bom': bom.value or '',
                       'rails': rails.value or '', 'tool': tool.value, 'eda': eda.value}
            try:
                job.start(request, results_root)
                inspect_button.disable()
                environment_button.disable()
                cancel_button.enable()
                status.text = '正在检查工程' if action == 'inspect' else '正在检测环境'
                log.clear()
                line_count = 0
                while job.running:
                    lines = (job.output / 'run.log').read_text(encoding='utf-8').splitlines()
                    for line in lines[line_count:]:
                        log.push(line)
                    line_count = len(lines)
                    await asyncio.sleep(.2)
                job.log.close()
                result_path = job.output / 'result.json'
                if not result_path.is_file():
                    raise RuntimeError(f'任务异常退出，请查看 {job.output / "run.log"}')
                data = json.loads(result_path.read_text(encoding='utf-8'))
                if data['status'] != 'completed':
                    raise RuntimeError(data['error'])
                status.text = '检查完成，记录已保存'
                if action == 'environment':
                    environment_results.clear()
                    with environment_results:
                        for row in data['environment']:
                            ui.label(row['name']).classes('font-semibold')
                            ui.label(row['detail']).classes('break-all text-sm')
                            ui.label('检测完成' if row['ok'] else '需要处理').classes('text-blue-700' if row['ok'] else 'text-red-700')
                    return
                results.clear()
                completed_output = job.output
                with results:
                    ui.label('工程检查结果').classes('text-2xl font-semibold')
                    ui.label(data['summary']).classes('whitespace-pre-wrap')
                    for warning in data['warnings']:
                        ui.label(warning).classes('text-red-700')
                    with ui.row():
                        ui.button('打开结果文件夹', icon='folder_open', on_click=lambda: os.startfile(completed_output)).props('outline')
                        ui.button('导出 Markdown', on_click=lambda: ui.download(completed_output / 'report.md')).props('outline')
                        ui.button('导出网表 JSON', on_click=lambda: ui.download(completed_output / 'board.json')).props('outline')
                    for outcome, title in [('fail', '不通过'), ('unverifiable', '无法判定'), ('pass', '通过')]:
                        findings = [f for f in data['findings'] if f['outcome'] == outcome]
                        ui.label(f'{title}  {len(findings)}').classes('text-lg font-semibold mt-4')
                        for finding in findings:
                            with ui.expansion(finding['title'], value=outcome != 'pass').classes('w-full'):
                                ui.label(finding['message'])
                                ui.label(f"规则 {finding['rule_id']} / 级别 {finding['severity']}").classes('text-sm text-slate-500')
                                for evidence in finding['evidence']:
                                    ui.label(evidence).classes('text-sm')
                                ui.label(finding['source']).classes('text-sm text-slate-600')
                tabs.value = result_tab
            except Exception as error:
                status.text = str(error)
                ui.notify(str(error), type='negative', timeout=10000)
            finally:
                inspect_button.enable()
                environment_button.enable()
                cancel_button.disable()

        inspect_button.on_click(lambda: start('inspect'))
        environment_button.on_click(lambda: start('environment'))

    ui.run(title='BoardRev 工程检查', native=not browser, host='127.0.0.1',
           port=8768 if browser else None, show=False, reload=False,
           window_size=(1180, 820) if not browser else None, language='zh-CN')


if __name__ == '__main__':
    main()
