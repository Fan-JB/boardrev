# T-001 · builder 回执

## 2026-12-10 14:55:41 · PASS

1) reproduce.py 新增 --json：单行 JSON，字段 ok/verdict/exit_ok/strict/official_tool/total/passed/failed/skipped/cases/elapsed_s；文本模式输出逐字未改，旧闸门仍能文本判定。2) 按红队 E-1 的建议把 ok 从「退出码为 0」改成「verdict==passed」，退出码另立 exit_ok，避免非严格模式下 1/3 通过被判成全绿。3) team.py 的 check_cases 改为解析 JSON，并钉死 verdict==passed、passed==total、total>=min_cases(默认3)，堵住红队指出的「静默少跑一个案例仍 PASS」。4) 新增 tests/test_reproduce.py 8 条用例，其中 3 条不跑子进程、直接钉判定语义。

证据：
- `out/team/T-001/gate-20261210-145535.json`

