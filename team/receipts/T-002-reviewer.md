# T-002 · reviewer 回执

## 2026-12-10 15:15:21 · PASS

VERDICT: PASS。独立复跑 python scripts/team.py check T-002 退出码 0、6/6 绿（tests Ran 171 OK，下限 158；cases 3/3；scope 2 个改动文件全部在 allow；frozen 未动；adversary 3 条均非零退出），证据 out/team/T-002/gate-20261210-150923.json。diff 仅 scripts/team.py、tests/test_team.py 两文件，均在 allow 内，无格式化或无关修改，冻结区未动。D-1：probe rename 现在解析出 scripts/moved_team.py 与 scripts/team.py 两侧，无 ipts/ 幻影，rename-inside 合法改名放行；D-2：HEAD、短 SHA、不存在的 40 位 SHA、非祖先全部 fail-closed，临时契约副本把 base 改成 deadbeef×5 后端到端 check 的 scope 报「在仓库里不存在（fail-closed）」、退出 1；D-3：tests/test_team.py 全部用临时 git 仓库，干净工作树 171 全绿，不再依赖脏树。三条红队 probe 在 HEAD 上复跑仍成立：delete-frozen 与 untracked-frozen 的 check_frozen=False、exit 1；min-cases 在 min_cases=5 时 check_cases=False「应 ≥ 5」、exit 1，E-1/E-2/E-3 的 claim、日志、退出码对得上。min_cases 从契约读的反向验证：契约 5 → FAIL、3 → PASS、缺省 → 默认 3；new 把 --base 解析成 40 位 SHA，worktree 从该 SHA 出，min_cases 一并写进契约。备注（不阻塞、本轮未展开）：git diff --name-only 对已提交的重命名只报新路径，frozen 对「提交后把冻结文件改名到 allow 路径」仍有边界，旧代码同样如此，建议后续单独切任务（team.py 用 --no-renames 或 --name-status -z，并加一条 committed-rename 用例）。

证据：
- `out/team/T-002/gate-20261210-150923.json`

