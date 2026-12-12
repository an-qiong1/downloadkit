# 探针登记（P2-5）

scripts/probe/ 下共 83 个一次性探针，因 CHANGELOG 大量引用其路径，保持原位置不动，仅登记白名单。

## 长期保留白名单（12 个）

contract_verify_probe.py, pause_resume_probe.py, concurrency_fix_probe.py, vip_e2e_probe.py,
home_playing_recognize_probe.py, flicker_probe.py, ui_merged_probe.py, queue_batch_probe.py,
from_page_upgrade_probe.py, round2_fix_probe.py, recognition_signals_probe.py, switch_no_regress_probe.py

其余为历史一次性取证脚本，保留在 scripts/probe/ 但不再作为回归入口。
