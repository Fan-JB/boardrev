#!/usr/bin/env python3
"""BoardRev 团队 CLI —— 多 Agent 协作的任务契约与机械闸门。

设计原则：判定权归机器，不归 Agent 的自我评价。
每个任务是一份机读契约（team/tasks/<ID>.json），每次交付都要过同一组闸门。

常用命令
--------
    python scripts/team.py doctor                 环境自检
    python scripts/team.py new T-001 --title "..." --allow "src/boardrev/*.py" --worktree
    python scripts/team.py check T-001            跑闸门（退出码 0 = 全部通过）
    python scripts/team.py status                 看板
    python scripts/team.py receipt T-001 --role builder --result pass --note "..."
    python scripts/team.py adversary T-001 --claim "..." --cmd "..." --exit-code 1

闸门（全部通过才算 PASS）
------------------------
    contract   契约完整：allow 非空、verify 非空、冻结区已定义
    tests      python -m unittest 全绿，且用例数不低于契约下限
    cases      python scripts/reproduce.py --strict 三个案例全通过、无跳过
    scope      改动文件 ⊆ allow；越界即失败
    frozen     未触碰冻结区（测试基准、案例输入、任务契约本身）
    adversary  需要红队时，反例证据齐全且都验证了「被拒绝」
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _primary_root() -> Path:
    """仓库主检出目录。

    在 `.worktrees/T-001` 里跑本脚本时，契约、回执、证据都要读主检出那一份，
    否则每个 worktree 会各有一份会漂移的副本。
    """
    proc = subprocess.run(
        ["git", "rev-parse", "--git-common-dir"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode == 0 and proc.stdout.strip():
        common = Path(proc.stdout.strip())
        if not common.is_absolute():
            common = (ROOT / common).resolve()
        return common.parent
    return ROOT


PRIMARY = _primary_root()
TEAM = PRIMARY / "team"
TASKS = TEAM / "tasks"
RECEIPTS = TEAM / "receipts"
EVIDENCE = PRIMARY / "out" / "team"
WORKTREES = PRIMARY / ".worktrees"

DEFAULT_FROZEN = [
    "tests/cases/*/expected/**",
    "tests/cases/*/input/**",
    "vendor/**",
    "vendor",
    "交接/**",
    "交接",
    "team/tasks/**",
    "team/tasks",
]

def env_for(cwd: Path) -> dict:
    """给子进程准备环境。

    两个坑，都是 worktree 特有的：

    1. PYTHONPATH 必须指向**待检查目录**的 src，否则在 worktree 里跑测试验的是主干代码。
    2. `vendor/` 被 .gitignore 排除，不会进 worktree；官方 EDA 工具因此「找不到」，
       三个案例里有两个会被静默跳过。这里用 `BOARDREV_EPRJ3_SKILL` 指回主检出的
       那一份（`scripts/reproduce.py` 原生支持这个环境变量）。
    """
    env = {
        **dict(os.environ),
        "PYTHONPATH": str(Path(cwd).resolve() / "src"),
        "PYTHONUTF8": "1",
    }
    local_tool = Path(cwd).resolve() / "vendor" / "easyeda-eprj3-skill"
    primary_tool = PRIMARY / "vendor" / "easyeda-eprj3-skill"
    if not (local_tool / "scripts" / "build.js").is_file() and (primary_tool / "scripts" / "build.js").is_file():
        env["BOARDREV_EPRJ3_SKILL"] = str(primary_tool)
    return env


def run(cmd: list[str], cwd: Path, timeout: int = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env_for(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


# --------------------------------------------------------------------------- #
# 基础设施
# --------------------------------------------------------------------------- #
def _utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def git(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return run(["git", *args], cwd=cwd or ROOT)


def posix(path: str) -> str:
    p = str(path).replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/")


def glob_to_regex(pattern: str) -> re.Pattern:
    """支持 ** 的 glob：** 跨目录，* 不跨 /，? 单字符。"""
    pattern = posix(pattern)
    out = []
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if c == "*":
            if pattern[i : i + 2] == "**":
                if pattern[i : i + 3] == "**/":
                    out.append("(?:.*/)?")
                    i += 3
                    continue
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
            i += 1
            continue
        if c == "?":
            out.append("[^/]")
            i += 1
            continue
        out.append(re.escape(c))
        i += 1
    return re.compile("^" + "".join(out) + "$")


def matches(path: str, globs: list[str]) -> bool:
    p = posix(path)
    return any(glob_to_regex(g).match(p) for g in globs)


def redact(text: str, limit: int = 4000) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[-limit:]


def rel(path: Path | str) -> str:
    """相对主检出显示路径；在 worktree 里跑时 ROOT ≠ PRIMARY，不能假设前缀一致。"""
    p = Path(path).resolve()
    for base in (PRIMARY, ROOT):
        try:
            return p.relative_to(base).as_posix()
        except ValueError:
            continue
    return str(p)


# --------------------------------------------------------------------------- #
# 任务契约
# --------------------------------------------------------------------------- #
def task_path(tid: str) -> Path:
    return TASKS / f"{tid}.json"


def load_task(tid: str) -> dict:
    path = task_path(tid)
    if not path.is_file():
        raise SystemExit(f"找不到任务契约：{rel(path)}\n先运行 python scripts/team.py new {tid} ...")
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("id", tid)
    data.setdefault("frozen", DEFAULT_FROZEN)
    data.setdefault("needs", [])
    data.setdefault("min_tests", 0)
    data.setdefault("min_cases", 3)
    data.setdefault("min_adversary", 1)
    data.setdefault("base", "HEAD")
    return data


def save_task(task: dict) -> Path:
    TASKS.mkdir(parents=True, exist_ok=True)
    path = task_path(task["id"])
    path.write_text(json.dumps(task, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_brief(task)
    return path


def write_brief(task: dict) -> Path:
    path = TASKS / f"{task['id']}.brief.md"
    allow = "\n".join(f"- `{a}`" for a in task.get("allow", [])) or "- （未定义）"
    frozen = "\n".join(f"- `{f}`" for f in task.get("frozen", [])) or "- （未定义）"
    verify = "\n".join(f"- `{v}`" for v in task.get("verify", [])) or "- `python scripts/team.py check " + task["id"] + "`"
    needs = "、".join(task.get("needs", [])) or "无"
    body = f"""# {task['id']} · {task.get('title', '(无标题)')}

> 本文件由 `scripts/team.py` 从 `{task['id']}.json` 生成，**不要手改**。改契约请改 JSON 或重跑 `team.py new`。

## 为什么要做

{task.get('why', '（未填写）')}

## 改动范围（只能碰这些）

{allow}

## 冻结区（碰了就是失败）

{frozen}

## 验收命令

{verify}

## 门槛（低了就是被人删了东西）

- 单测用例数 ≥ {task.get('min_tests', 0)}
- 复跑案例数 ≥ {task.get('min_cases', 3)}
- 反例证据 ≥ {task.get('min_adversary', 1)} 条（需要时）

## 基线

`{str(task.get('base', ''))[:12]}` —— 改动范围与冻结区都相对这个 SHA 计算。它不是可移动的引用，别指望 `HEAD` 会帮你。

## 需要谁参与

{needs}

## 交付方式

1. 在**自己的 worktree** 里改（`{task.get('worktree', '.worktrees/' + task['id'])}`），不要直接在 main 上改。
2. 改完先自检：`python scripts/team.py check {task['id']}`。
3. 闸门没全绿就不要宣布完成；失败项原样写进回执。
4. 写回执：`python scripts/team.py receipt {task['id']} --role builder --result pass|fail --note "..."`。

## 给 Agent 的硬规则

- 不许为了让测试通过去改测试基准、案例输入或本契约（都在冻结区）。
- 不许把「我验证过了」当证据，只认 `check` 的输出和 `out/team/{0}/` 下的文件。""".format(task["id"])
    path.write_text(body, encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# 闸门
# --------------------------------------------------------------------------- #
def changed_files(cwd: Path, base: str) -> tuple[list[str], str]:
    """返回 (改动文件, 错误)。

    路径解析踩过两个坑，都修在这里：

    - `-z` 下重命名/复制是**两个** NUL 字段（`R  new\\0old\\0`）。把第二个字段
      也当条目去切前三个字符，会切出 `ipts/team.py` 这种幻影路径，同时丢掉真实
      的旧路径——冻结区文件被改名移出就看不见了。
    - 不带 `-z` 时 git 会给非 ASCII 路径加引号并转义（`"\\346\\216\\245..."`），
      本仓库有 `交接/` 这种目录，必须用 `-z`。

    git 命令失败时返回错误而不是空列表：空列表看起来和「很干净」一模一样。
    """
    files: set[str] = set()

    status = git("status", "--porcelain", "-z", "--untracked-files=all", cwd=cwd)
    if status.returncode != 0:
        return [], f"git status 失败（退出码 {status.returncode}）：{(status.stderr or '').strip()[:200]}"

    tokens = [tok for tok in status.stdout.replace("\r", "").split("\0") if tok]
    index = 0
    while index < len(tokens):
        entry = tokens[index]
        if len(entry) < 4:
            index += 1
            continue
        code = entry[:2]
        files.add(posix(entry[3:]))
        if code[0] in ("R", "C"):
            index += 1  # 紧随其后的独立字段是源路径
            if index < len(tokens):
                files.add(posix(tokens[index]))
        index += 1

    diff = git("diff", "--name-only", "-z", f"{base}..HEAD", cwd=cwd)
    if diff.returncode != 0:
        return [], f"git diff {base}..HEAD 失败（退出码 {diff.returncode}）：{(diff.stderr or '').strip()[:200]}"
    for item in diff.stdout.split("\0"):
        if item.strip():
            files.add(posix(item))

    return sorted(files), ""


def check_contract(task: dict) -> tuple[bool, str]:
    problems = []
    if not task.get("allow"):
        problems.append("allow 为空")
    if not task.get("verify"):
        problems.append("verify 为空")
    if not task.get("frozen"):
        problems.append("frozen 为空")
    if not task.get("title"):
        problems.append("title 为空")
    # 契约本身必须已入库：未入库的契约无法追溯，也会被 frozen 检查误判成 Builder 改契约
    paths = [f"team/tasks/{task['id']}.json", f"team/tasks/{task['id']}.brief.md"]
    dirty = git("status", "--porcelain", "--", *paths, cwd=PRIMARY)
    if dirty.returncode == 0 and dirty.stdout.strip():
        problems.append("契约未入库（Planner 先 git add + commit team/tasks/" + task["id"] + ".*）")
    return (not problems), "；".join(problems) or f"{len(task.get('allow', []))} 条 allow / {len(task.get('verify', []))} 条 verify"


def check_tests(task: dict, cwd: Path) -> tuple[bool, str]:
    proc = run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"], cwd=cwd)
    out = (proc.stdout or "") + (proc.stderr or "")
    m = re.search(r"Ran (\d+) tests?", out)
    ran = int(m.group(1)) if m else 0
    ok = proc.returncode == 0 and ran > 0 and re.search(r"^OK", out, re.M) is not None
    floor = int(task.get("min_tests", 0) or 0)
    if ok and ran < floor:
        return False, f"用例数 {ran} < 下限 {floor}（有测试被删或没跑起来）"
    if not ok:
        tail = "\n".join(out.strip().splitlines()[-12:])
        return False, f"unittest 退出码 {proc.returncode}；Ran {ran}\n{redact(tail, 1200)}"
    return True, f"Ran {ran} tests, OK（下限 {floor}）"


def parse_case_payload(stdout: str) -> dict | None:
    """从 reproduce.py --json 的单行输出里取 payload；取不到返回 None（老版本兼容）。"""
    for line in reversed((stdout or "").strip().splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and "cases" in data:
            return data
    return None


def check_cases(task: dict, cwd: Path) -> tuple[bool, str]:
    proc = run([sys.executable, "scripts/reproduce.py", "--strict", "--json"], cwd=cwd)
    payload = parse_case_payload(proc.stdout or "")

    if payload is None:
        # 不降级成文本判定：闸门要么看得懂，要么明确拒绝。
        # （旧版 reproduce.py 不认 --json，argparse 会直接退 2，本来也走不到文本兜底。）
        out = ((proc.stdout or "") + (proc.stderr or "")).strip()
        return False, (
            f"reproduce.py 没输出可解析的 --json（退出码 {proc.returncode}），闸门拒绝放行："
            + redact(out, 600)
        )

    skipped = int(payload.get("skipped", 0) or 0)
    failed = int(payload.get("failed", 0) or 0)
    passed = int(payload.get("passed", 0) or 0)
    total = int(payload.get("total", 0) or 0)
    expected = int(task.get("min_cases", 3) or 0)

    # 钉死 verdict 与条数：只查“失败/跳过为 0”会放过两种假绿——
    # 案例被静默少跑（total=2 全过），以及状态写成未知值（total=3 但只 2 个通过）。
    problems = []
    if proc.returncode != 0:
        problems.append(f"退出码 {proc.returncode}")
    if payload.get("verdict") != "passed":
        problems.append(f"verdict={payload.get('verdict')}")
    if payload.get("ok") is not True:
        problems.append("ok≠true")
    if skipped or failed:
        problems.append(f"跳过 {skipped} / 失败 {failed}")
    if total < expected:
        problems.append(f"只跑了 {total} 个案例（应 ≥ {expected}）")
    if passed != total:
        problems.append(f"通过数 {passed} ≠ 总数 {total}")

    detail = f"{passed}/{total} 通过，失败 {failed}，跳过 {skipped}（应 ≥ {expected} 条）"
    if failed:
        bad = [c.get("name", "?") for c in payload.get("cases", []) if c.get("status") == "失败"]
        detail += "；失败：" + "、".join(bad[:4])
    if problems:
        detail += "；未过：" + "，".join(problems)
    return (not problems), detail


FULL_SHA = re.compile(r"^[0-9a-f]{40}$")


def scope_files(task: dict, cwd: Path) -> tuple[list[str] | None, str]:
    """算出「本任务改了什么」。

    base 必须是创建任务时钉下的固定 SHA。用 `HEAD` 这类会移动的引用时，
    Builder 一提交，`git diff HEAD..HEAD` 就是空集，scope/frozen 会双双报 PASS
    却什么都没查——T-001 验收时就是这么漏过去的。这种情况必须 fail-closed。
    """
    base = str(task.get("base", "HEAD"))
    if not FULL_SHA.match(base):
        return None, (
            f"契约 base={base!r} 不是固定 SHA，无法界定改动范围（fail-closed）。"
            "重开任务时用 --base <40 位 SHA>，或 team.py new <ID> --force --base <SHA>"
        )
    # 40 位十六进制不等于「存在这个提交」：deadbeef×5 也能过格式校验，
    # 而 git diff 会退 128——那一步若被当成空集，就是最危险的一种假绿。
    exists = git("cat-file", "-e", f"{base}^{{commit}}", cwd=cwd)
    if exists.returncode != 0:
        return None, f"契约 base={base[:12]}… 在仓库里不存在（fail-closed）"
    ancestor = git("merge-base", "--is-ancestor", base, "HEAD", cwd=cwd)
    if ancestor.returncode != 0:
        return None, f"契约 base={base[:12]}… 不是 HEAD 的祖先，无法算改动（fail-closed）"
    return changed_files(cwd, base)


def check_scope(task: dict, cwd: Path) -> tuple[bool, str]:
    files, error = scope_files(task, cwd)
    if error:
        return False, error
    assert files is not None
    if not files:
        return True, "相对基线无改动（干净）"
    allow = task.get("allow", [])
    outside = [f for f in files if not matches(f, allow)]
    if outside:
        return False, "越界改动：" + "、".join(outside[:10]) + ("" if len(outside) <= 10 else f" 等 {len(outside)} 个")
    return True, f"{len(files)} 个改动文件全部在 allow 内"


def check_frozen(task: dict, cwd: Path) -> tuple[bool, str]:
    files, error = scope_files(task, cwd)
    if error:
        return False, error
    assert files is not None
    frozen = task.get("frozen", DEFAULT_FROZEN)
    touched = [f for f in files if matches(f, frozen)]
    if touched:
        return False, "触碰冻结区：" + "、".join(touched[:10])
    return True, "冻结区未被修改"


def check_adversary(task: dict) -> tuple[bool, str]:
    if "adversary" not in (task.get("needs") or []):
        return True, "本任务不需要红队（跳过）"
    folder = EVIDENCE / task["id"] / "adversary"
    items = sorted(folder.glob("E-*.json")) if folder.is_dir() else []
    if len(items) < int(task.get("min_adversary", 1) or 1):
        return False, f"反例证据不足：找到 {len(items)} 条，至少 {task.get('min_adversary', 1)} 条（{rel(folder)}）"
    bad = []
    for item in items:
        try:
            data = json.loads(item.read_text(encoding="utf-8"))
        except Exception as exc:
            bad.append(f"{item.name} 无法解析：{exc}")
            continue
        code = data.get("exit_code")
        claim = data.get("claim", "")
        log = data.get("log")
        if not claim:
            bad.append(f"{item.stem} 缺 claim")
        if code in (None, 0):
            bad.append(f"{item.stem} 退出码 {code}（反例应被拒绝，非零）")
        if log:
            log_path = folder / log
            if not log_path.is_file() or log_path.stat().st_size == 0:
                bad.append(f"{item.stem} 的日志 {log} 缺失或为空")
    if bad:
        return False, "；".join(bad)
    return True, f"{len(items)} 条反例全部被正确拒绝"


CHECKS = [
    ("contract", lambda task, cwd: check_contract(task)),
    ("tests", check_tests),
    ("cases", check_cases),
    ("scope", check_scope),
    ("frozen", check_frozen),
    ("adversary", lambda task, cwd: check_adversary(task)),
]


def resolve_cwd(tid: str, override: str | None) -> Path:
    if override:
        return Path(override).resolve()
    wt = WORKTREES / tid
    return wt if wt.is_dir() else ROOT


def cmd_check(args: argparse.Namespace) -> int:
    task = load_task(args.id)
    cwd = resolve_cwd(args.id, args.cwd)
    started = time.time()
    results = []
    for name, fn in CHECKS:
        try:
            ok, detail = fn(task, cwd)
        except Exception as exc:  # 单项崩了也算失败，不能吞
            ok, detail = False, f"检查自身异常：{exc}"
        results.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name:<9} {detail.splitlines()[0] if detail else ''}")
    elapsed = time.time() - started
    passed = all(r["ok"] for r in results)

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    record = {
        "task": args.id,
        "cwd": str(cwd),
        "at": stamp,
        "elapsed_s": round(elapsed, 1),
        "verdict": "PASS" if passed else "FAIL",
        "checks": results,
    }
    out = EVIDENCE / args.id
    out.mkdir(parents=True, exist_ok=True)
    (out / f"gate-{stamp}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print()
    print(f"结论：{'PASS' if passed else 'FAIL'}   {elapsed:.1f}s   证据：out/team/{args.id}/gate-{stamp}.json")
    if not passed:
        print("没过的项不要自己宣布完成，按上面的 detail 去修，修完重跑本命令。")
    if args.json:
        print(json.dumps(record, ensure_ascii=False))
    return 0 if passed else 1


# --------------------------------------------------------------------------- #
# 造任务
# --------------------------------------------------------------------------- #
def cmd_new(args: argparse.Namespace) -> int:
    tid = args.id
    if task_path(tid).is_file() and not args.force:
        raise SystemExit(f"{tid} 已存在；要覆盖加 --force")
    allow = [a.strip() for a in args.allow if a.strip()]
    if not allow:
        raise SystemExit("--allow 至少要一条（不许开无边界任务）")

    # base 必须钉成固定 SHA：留 `HEAD` 这种会移动的引用，Builder 一提交
    # diff 就成空集，scope/frozen 会双双假绿（T-001 的教训）。
    resolved = git("rev-parse", "--verify", f"{args.base}^{{commit}}", cwd=PRIMARY)
    if resolved.returncode != 0:
        raise SystemExit(f"--base {args.base!r} 无法解析成提交：{(resolved.stderr or '').strip()}")
    base_sha = resolved.stdout.strip()

    task = {
        "id": tid,
        "title": args.title,
        "why": args.why,
        "allow": allow,
        "frozen": DEFAULT_FROZEN,
        "verify": args.verify or [f"python scripts/team.py check {tid}"],
        "needs": [n for n in (args.needs or []) if n],
        "min_tests": args.min_tests,
        "min_cases": args.min_cases,
        "min_adversary": args.min_adversary,
        "base": base_sha,
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "owner": args.owner,
    }
    path = save_task(task)
    print(f"契约已写：{rel(path)}")
    print(f"概要已写：{rel(TASKS / (tid + '.brief.md'))}")
    print(f"基线已钉：{base_sha[:12]}（来自 {args.base}）")

    if args.worktree:
        wt = WORKTREES / tid
        branch = f"team/{tid}"
        if wt.is_dir():
            print(f"worktree 已存在：{wt}")
        else:
            WORKTREES.mkdir(exist_ok=True)
            proc = git("worktree", "add", "-b", branch, str(wt), base_sha)
            if proc.returncode != 0:
                print(f"worktree 创建失败：{(proc.stderr or proc.stdout).strip()[:400]}")
                return 1
            print(f"worktree 已建：{wt}  （分支 {branch}，基线 {base_sha[:12]}）")
        provision_worktree(wt)
    return 0


def provision_worktree(wt: Path) -> None:
    """把主检出的 vendor/ 以目录联结挂进 worktree。

    `vendor/` 被 .gitignore 排除，不会随 worktree 一起出现；但 `tests/test_desktop.py`
    和两个案例都按 `<repo>/vendor/easyeda-eprj3-skill` 找官方工具。不挂进来，
    worktree 里必然少 4 个用例、跳 2 个案例。
    """
    target = PRIMARY / "vendor"
    link = wt / "vendor"
    if not target.is_dir() or link.exists():
        return
    ok = False
    if os.name == "nt":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        ok = proc.returncode == 0
    else:
        try:
            link.symlink_to(target, target_is_directory=True)
            ok = True
        except OSError:
            ok = False
    print(f"vendor 联结：{'已挂到 ' + str(link) if ok else '挂载失败，闸门将用 BOARDREV_EPRJ3_SKILL 兜底'}")


def cmd_doctor(args: argparse.Namespace) -> int:
    print("== 环境自检 ==")
    print(f"python      {sys.version.split()[0]}")
    node = shutil.which("node")
    print(f"node        {node or '（未找到）'}")
    tool = ROOT / "vendor" / "easyeda-eprj3-skill" / "scripts" / "build.js"
    print(f"官方工具    {'在' if tool.is_file() else '缺失（案例 1/2 会跳过）'}：{rel(tool)}")
    print(f"任务契约    {len(list(TASKS.glob('*.json')))} 份")
    wt = git("worktree", "list", "--porcelain")
    print(f"worktree    {len([l for l in wt.stdout.splitlines() if l.startswith('worktree ')])} 个")
    print()
    print("== 基线闸门（T-000 只读体检）==")
    synthetic = {
        "id": "T-000",
        "title": "基线体检",
        "allow": ["**"],
        "frozen": [],
        "needs": [],
        "min_tests": 0,
        "base": "HEAD",
    }
    ok_tests, d_tests = check_tests(synthetic, ROOT)
    ok_cases, d_cases = check_cases(synthetic, ROOT)
    print(f"[{'PASS' if ok_tests else 'FAIL'}] tests   {d_tests.splitlines()[0]}")
    print(f"[{'PASS' if ok_cases else 'FAIL'}] cases   {d_cases.splitlines()[0]}")
    return 0 if (ok_tests and ok_cases) else 1


# --------------------------------------------------------------------------- #
# 看板 / 回执 / 红队
# --------------------------------------------------------------------------- #
def task_state(task: dict) -> str:
    folder = EVIDENCE / task["id"]
    gates = sorted(folder.glob("gate-*.json")) if folder.is_dir() else []
    receipts = list(RECEIPTS.glob(f"{task['id']}-*.md")) if RECEIPTS.is_dir() else []
    if gates:
        try:
            last = json.loads(gates[-1].read_text(encoding="utf-8"))
            verdict = last.get("verdict", "?")
        except Exception:
            verdict = "?"
        return f"{verdict}（{gates[-1].stem.replace('gate-', '')}）"
    if receipts:
        return "已回执，未过闸门"
    return "待开工"


def cmd_status(args: argparse.Namespace) -> int:
    tasks = [load_task(p.stem) for p in sorted(TASKS.glob("*.json"))]
    wt = git("worktree", "list", "--porcelain").stdout
    worktrees = [l.split(" ", 1)[1] for l in wt.splitlines() if l.startswith("worktree ")]
    rows = [("任务", "标题", "状态", "worktree", "需要")]
    for t in tasks:
        wt_path = WORKTREES / t["id"]
        rows.append(
            (
                t["id"],
                (t.get("title") or "")[:34],
                task_state(t),
                "有" if wt_path.is_dir() else "-",
                ",".join(t.get("needs") or []) or "-",
            )
        )
    widths = [max(len(str(r[i])) for r in rows) for i in range(5)]
    for idx, row in enumerate(rows):
        line = "  ".join(str(c).ljust(widths[i]) for i, c in enumerate(row))
        print(line)
        if idx == 0:
            print("-" * (sum(widths) + 8))
    print()
    print(f"仓库 worktree：{len(worktrees)} 个")
    for w in worktrees:
        print(f"  - {w}")
    if args.write:
        STATE = TEAM / "STATE.md"
        lines = ["# 团队看板", "", "> 由 `python scripts/team.py status --write` 生成，不要手改。", "", "| " + " | ".join(rows[0]) + " |"]
        lines.append("|" + "---|" * 5)
        for r in rows[1:]:
            lines.append("| " + " | ".join(str(c) for c in r) + " |")
        lines.append("")
        STATE.write_text("\n".join(lines), encoding="utf-8")
        print(f"已写入 {rel(STATE)}")
    return 0


def cmd_receipt(args: argparse.Namespace) -> int:
    task = load_task(args.id)
    RECEIPTS.mkdir(parents=True, exist_ok=True)
    path = RECEIPTS / f"{args.id}-{args.role}.md"
    header = "" if path.is_file() else f"# {args.id} · {args.role} 回执\n\n"
    entry = (
        f"## {time.strftime('%Y-%m-%d %H:%M:%S')} · {args.result.upper()}\n\n"
        f"{args.note.strip()}\n\n"
    )
    if args.evidence:
        entry += "证据：\n" + "\n".join(f"- `{e}`" for e in args.evidence) + "\n\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(header + entry)
    print(f"回执已追加：{rel(path)}")
    return 0


def cmd_adversary(args: argparse.Namespace) -> int:
    folder = EVIDENCE / args.id / "adversary"
    folder.mkdir(parents=True, exist_ok=True)
    existing = sorted(folder.glob("E-*.json"))
    number = len(existing) + 1
    stem = f"E-{number}"
    log_path = folder / f"{stem}.log"
    if args.log:
        src = Path(args.log)
        if not src.is_file():
            raise SystemExit(f"日志不存在：{src}")
        shutil.copyfile(src, log_path)
    else:
        log_path.write_text(f"claim: {args.claim}\ncmd: {args.cmd}\nexit_code: {args.exit_code}\n（未提供 --log，本文件为占位）\n", encoding="utf-8")
    record = {
        "id": stem,
        "claim": args.claim,
        "cmd": args.cmd,
        "exit_code": args.exit_code,
        "log": log_path.name,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    (folder / f"{stem}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"反例已记录：{rel(folder / (stem + '.json'))}")
    return 0


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="team.py", description="BoardRev 多 Agent 团队 CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    n = sub.add_parser("new", help="创建任务契约")
    n.add_argument("id")
    n.add_argument("--title", required=True)
    n.add_argument("--why", default="")
    n.add_argument("--allow", action="append", required=True, help="可重复，支持 glob 与 **")
    n.add_argument("--verify", action="append", default=[])
    n.add_argument("--needs", nargs="*", default=[], help="adversary reviewer 等")
    n.add_argument("--min-tests", type=int, default=0)
    n.add_argument("--min-cases", type=int, default=3)
    n.add_argument("--min-adversary", type=int, default=1)
    n.add_argument("--base", default="HEAD")
    n.add_argument("--owner", default="")
    n.add_argument("--worktree", action="store_true", help="同时开 .worktrees/<id>")
    n.add_argument("--force", action="store_true")
    n.set_defaults(func=cmd_new)

    c = sub.add_parser("check", help="跑闸门")
    c.add_argument("id")
    c.add_argument("--cwd", default=None, help="在哪个目录检查（默认自动找 .worktrees/<id>）")
    c.add_argument("--json", action="store_true")
    c.set_defaults(func=cmd_check)

    s = sub.add_parser("status", help="看板")
    s.add_argument("--write", action="store_true", help="同时写入 team/STATE.md")
    s.set_defaults(func=cmd_status)

    r = sub.add_parser("receipt", help="写回执")
    r.add_argument("id")
    r.add_argument("--role", required=True, choices=["planner", "builder", "adversary", "reviewer", "integrator"])
    r.add_argument("--result", required=True, choices=["pass", "fail", "blocked"])
    r.add_argument("--note", required=True)
    r.add_argument("--evidence", nargs="*", default=[])
    r.set_defaults(func=cmd_receipt)

    a = sub.add_parser("adversary", help="登记一条反例证据")
    a.add_argument("id")
    a.add_argument("--claim", required=True)
    a.add_argument("--cmd", required=True)
    a.add_argument("--exit-code", type=int, required=True)
    a.add_argument("--log", default=None)
    a.set_defaults(func=cmd_adversary)

    d = sub.add_parser("doctor", help="环境自检")
    d.set_defaults(func=cmd_doctor)
    return p


def main(argv: list[str] | None = None) -> int:
    _utf8_stdout()
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
