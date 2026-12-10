# T-002 · builder 回执

## 2026-12-10 15:03:02 · PASS

1) new 现在把 --base 解析成 40 位 SHA 写进契约，worktree 也从该 SHA 拉。2) 新增 scope_files()：base 不是固定 SHA 就直接 False（fail-closed），scope 与 frozen 共用它，不再出现「提交后 diff 成空集→假绿」。3) check_cases 删掉不可达的文本兜底，改成解析失败即拒绝放行。4) min_cases 进契约默认值与 new --min-cases，brief 里显示门槛与基线 SHA。5) 新增 tests/test_team.py 8 条：glob 跨目录语义、moving ref 被拒、短 SHA 被拒、pinned SHA 能看见未跟踪文件、JSON 行解析。

证据：
- `out/team/T-002/gate-20261210-150255.json`

## 2026-12-10 15:07:54 · PASS

第二轮：按红队 D-1/D-2/D-3 返修。D-1 changed_files 改为按 NUL 字段流解析，R/C 条目的下一个字段是源路径原样收下（旧代码切出幻影路径 ipts/team.py 并丢掉旧路径）；diff 改用 -z 避免非 ASCII 路径被引号转义。D-2 scope_files 在格式校验后追加 git cat-file -e 存在性与 merge-base --is-ancestor 祖先校验；changed_files 不再吞 git 失败，改为返回错误串。D-3 tests/test_team.py 重写为临时 git 仓库（rename/delete/untracked/committed 四例 + fail-closed 四例），不再依赖工作树脏状态。单测 166→171。

证据：
- `out/team/T-002/gate-20261210-150749.json`

