# 探针归档（2026-12-23 验收整改 P3-2）

`scripts/probe/` 仅保留红线 4 白名单里的 **12 个长期回归探针**（见 `scripts/probe/README.md`）；
其余一次性探针脚本、取证 JSON / PNG / TXT 已统一归档到本目录（共 146 个文件），
保留历史证据，不再作为回归入口运行。

> 说明：归档脚本里的相对路径（如 `Path(__file__).parents[2]`）是按原 `scripts/probe/`
> 位置写的，挪到 `archive/probe/` 后不再保证可直接运行；需要复现时把脚本临时放回
> `scripts/probe/` 即可。`CHANGELOG.md` / `archive/` 里引用的 `scripts/probe/<名>`
> 是当时的历史路径，对应文件现在位于本目录同名文件。

## 分组登记

| 组 | 代表文件 | 用途 / 结论 |
|---|---|---|
| 音乐源 / MDA | `probe_mda_*.py`、`probe_netease_*.py`、`probe_quality_tier.py`、`login_and_save_netease.py`、`save_netease_credential.py` | 2026-10-24 音乐源与音质调研；无 VIP 时「版本一致」与「真 320k」互斥 |
| 抖音 R0-2 签名实验 | `r02_*.py`、`R0-2-*.json`、`R0-2-实验报告.md` | 2026-12-03 七轮真机实验：route 拦截页面自身请求，不能主动驱动分页 |
| 抖音 R3/R4 采集与下载 | `r3_*.py`、`r4_*.py`、`R3-*.json`、`r4_*.json` / `.txt` | 采集器分桶、去重、批量下载与回填取证 |
| 插件识别 / 悬停 / 队列 | `dwell_*.py`、`hover_repro.py`、`home_*_diag.py`、`queue_*_probe.py`、`plugin_*_probe.py`、`verify_*.py`、`ext_*_verify.py` | 页面识别、悬停入列、批量升级与插件端到端取证 |
| 页面/弹层 UI 取证 | `*_dom_diag.py`、`modal_*`、`*_verify.py`、`midwidth_probe.py`、`player_*`、`page_coverage_diag.py` | 首页/全屏/弹层 DOM 结构与中窄宽度走查 |
| 其它一次性排查 | `server_fix_probe.py`、`xss_fix_probe.py`、`perf_edge_fix_probe.py`、`probe_diff_parity.py`、`probe_*login*.py` 等 | 各轮修复的静态断言或临时诊断 |

## 归档文件清单

- `_cov_summary.txt`
- `_e2e.txt`
- `_modal_summary.txt`
- `_note_summary.txt`
- `check_types.py`
- `contract_verify_probe.json`
- `cover_load_check.json`
- `cover_url_stability.json`
- `cover_url_stability.py`
- `dom_diag.json`
- `dom_diag.py`
- `dwell_probe.json`
- `dwell_probe.py`
- `dwell_stability_probe.json`
- `dwell_stability_probe.py`
- `dwell_timing_probe.json`
- `dwell_timing_probe.py`
- `ext_content_verify.json`
- `ext_content_verify.py`
- `ext_verify.py`
- `fix_verify.json`
- `fix_verify.py`
- `flicker_probe.json`
- `from_page_upgrade_probe.json`
- `fullscreen_dom_diag.json`
- `fullscreen_dom_diag.py`
- `home_dom_diag.json`
- `home_dom_diag.py`
- `home_hover_repro.json`
- `home_hover_repro.py`
- `home_main_chain_diag.json`
- `home_main_chain_diag.py`
- `home_main_player_diag.json`
- `home_main_player_diag.py`
- `home_playing_diag.json`
- `home_playing_diag.py`
- `home_playing_recognize_probe.json`
- `home_real_play_diag.json`
- `home_real_play_diag.py`
- `hover_repro.json`
- `hover_repro.py`
- `login_and_save_netease.py`
- `midwidth_probe.json`
- `midwidth_probe.py`
- `modal_chip_verify.json`
- `modal_chip_verify.py`
- `modal_dark_verify.json`
- `modal_dark_verify.py`
- `modal_dom_diag.json`
- `modal_dom_diag.py`
- `modal_download_probe.json`
- `modal_download_probe.py`
- `modal_kind_probe.json`
- `modal_kind_probe.py`
- `modal_kind_probe2.json`
- `modal_kind_probe2.py`
- `no_autoqueue_probe.json`
- `no_autoqueue_probe.py`
- `note_modal_probe.json`
- `note_modal_probe.py`
- `page_coverage_diag.json`
- `page_coverage_diag.py`
- `pause_resume_probe.json`
- `perf_edge_fix_probe.py`
- `player_cover_diag.json`
- `player_cover_diag.py`
- `player_cover_popup.png`
- `player_cover_probe.json`
- `player_cover_probe.py`
- `player_coverage_probe.json`
- `player_coverage_probe.py`
- `player_noqueue_probe.py`
- `plugin_douyin_e2e_probe.json`
- `plugin_douyin_e2e_probe.py`
- `plugin_e2e_loop_probe.json`
- `plugin_e2e_loop_probe.py`
- `plugin_fix_probe.json`
- `plugin_fix_probe.py`
- `probe_diff_parity.py`
- `probe_kugou_login.py`
- `probe_kugou_register.py`
- `probe_mda_anonymous.py`
- `probe_mda_subprocess.py`
- `probe_netease_authed.py`
- `probe_netease_cookie.py`
- `probe_netease_cookie2.py`
- `probe_netease_cookie3.py`
- `probe_qq_lib.py`
- `probe_quality_tier.py`
- `probe_why_no_login.py`
- `probe-fallback.py`
- `probe-native.py`
- `queue_auto_probe.json`
- `queue_auto_probe.py`
- `queue_batch_behavior.js`
- `queue_batch_probe.json`
- `queue_flow_probe.json`
- `queue_flow_probe.py`
- `queue_hide_toggle_probe.json`
- `queue_hide_toggle_probe.py`
- `queue_status_probe.json`
- `queue_status_probe.py`
- `R0-2-实验报告.md`
- `R0-2-fields.json`
- `R0-2-kinds.json`
- `R0-2-result-v2.json`
- `R0-2-result-v3.json`
- `R0-2-result-v4.json`
- `R0-2-result-v5.json`
- `R0-2-result-v6.json`
- `R0-2-result-v7.json`
- `R0-2-result.json`
- `r02_boundary_probe_v7.py`
- `r02_fields_probe.py`
- `r02_kinds_probe.py`
- `r02_page_fetch_probe_v2.py`
- `r02_page_fetch_probe.py`
- `r02_paginate_probe_v4.py`
- `r02_replay_probe_v6.py`
- `r02_sign_probe_v3.py`
- `r02_sign_usage_probe_v5.py`
- `r3_accuracy_verify.py`
- `r3_capacity_verify.py`
- `r3_collector_verify.py`
- `r3_dedup_verify.py`
- `r3_e2e_verify.py`
- `r3_image_structure_probe.py`
- `r3_legacy_verify.py`
- `R3-collector-result.json`
- `R3-image-structure.json`
- `r4_browser_img_verify.py`
- `r4_browser_img_verify.txt`
- `r4_download_one_verify.py`
- `r4_download_one_verify.txt`
- `r4_single_fallback_verify.py`
- `r4_single_verify.json`
- `round2_fix_probe.json`
- `save_netease_credential.py`
- `server_fix_probe.py`
- `ui_merged_probe.json`
- `verify_coverage.json`
- `verify_coverage.py`
- `verify_modal_prod.py`
- `verify_v2.json`
- `verify_v2.py`
- `xss_fix_probe.py`