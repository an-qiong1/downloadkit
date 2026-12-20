# -*- coding: utf-8 -*-
"""打磨路线第 3 步：功能一致性回归钉（静态契约 + 关键实现检查）。

这一轮把 JS 里语义性内联样式全部收回 class / hidden，只允许真实动态数值
（进度宽度、输入框自适应高度、右键菜单坐标）。同时统一弹窗键盘行为、
破坏性确认、打开目录、刷新失败反馈、滚动位置与快捷键等待遇。
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"
JS = STATIC / "js"
CSS = (STATIC / "css" / "main.css").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")


def _read(name):
    return (JS / name).read_text(encoding="utf-8")


def test_js_inline_styles_only_dynamic_numeric_values_remain():
    """只允许动态数值：进度宽度（含更新/ffmpeg 进度条）、输入框高度、右键菜单坐标。"""
    pat = re.compile(r'style\s*=\s*[\x22\x27]|\.style\.[A-Za-z]+|setProperty\(|style\.cssText')
    found = {}
    for p in sorted(JS.glob("*.js")):
        hits = []
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if pat.search(line):
                hits.append((i, line.strip()))
        if hits:
            found[p.name] = hits
    assert {k: len(v) for k, v in found.items()} == {
        "music.js": 1, "queue.js": 2, "resource.js": 2, "utils.js": 2,
        "update.js": 1, "ffmpeg-tools.js": 1,
    }, found
    flat = "\n".join(line for hits in found.values() for _, line in hits)
    assert "style.width" in flat or ".style.width" in flat
    assert ".style.height" in flat
    assert ".style.left" in flat and ".style.top" in flat
    # 语义色/显隐/布局装饰不得回流
    for p in JS.glob("*.js"):
        text = p.read_text(encoding="utf-8")
        assert ".style.color" not in text and ".style.cssText" not in text, p.name
        assert ".style.display" not in text, f"{p.name} 又写内联显隐"
        assert ".style.opacity" not in text and ".style.position" not in text, p.name
        assert 'style="display:none"' not in text and "style='display:none'" not in text, p.name
    assert "style=" not in HTML, "HTML 又出现内联样式"


def test_ui_confirm_enter_respects_focused_danger_cancel():
    js = _read("utils.js")
    body = js.split("function uiConfirm(message, options)")[1].split("// ========== 通用右键菜单")[0]
    assert "close(document.activeElement === okBtn);" in body, "Enter 无条件确认，危险弹窗误按会执行"
    assert "(options.danger ? cancelBtn : okBtn).focus();" in body
    assert "var previousFocus = document.activeElement;" in body
    assert "document.contains(previousFocus)" in body, "关闭后没有把焦点还给来源"


def test_collections_modals_use_hidden_roles_focus_trap_and_esc():
    js = _read("collections.js")
    assert 'id="coll-add-modal" hidden' in js
    assert 'id="coll-detail-modal" hidden' in js
    assert 'role="dialog" aria-modal="true" aria-labelledby="coll-add-title"' in js
    assert 'aria-labelledby="coll-detail-title"' in js
    assert ".style.display" not in js
    for needle in ("function openModal(modal, focusEl)", "function closeModal(modal)",
                   "function visibleModal()", "function trapModalFocus(modal, e)",
                   "_modalReturnFocus = document.activeElement", "_modalReturnFocus.focus()"):
        assert needle in js, needle
    # 全局 Esc 不再越权改 display 或留下隐藏的灯箱/远程路径节点
    utils = _read("utils.js")
    esc_body = utils.split("// Esc 关闭临时浮层")[1]
    assert ".modal-overlay, .preview-lightbox" not in esc_body
    assert "el.remove();" in esc_body


def test_settings_open_dir_reuses_shared_open_file_dir_behaviour():
    js = _read("settings.js")
    assert "if (typeof openFileDir === 'function') openFileDir(info.absolute);" in js
    assert "已打开：" not in js
    # 设置页只读路径信息，真正打开统一交给文件模块（含 headless 远程路径弹窗）
    open_tail = js.split("var openDirBtn = $('#setting-open-dir');")[1].split("// ========== 保存设置")[0]
    assert "/api/open-dir" not in open_tail


def test_login_and_settings_feedback_use_text_tone_classes_not_inline_colors():
    for name in ("bilibili-login.js", "douyin-login.js", "settings.js"):
        js = _read(name)
        assert "style.color" not in js and ".style.color" not in js
    for name in ("bilibili-login.js", "douyin-login.js"):
        js = _read(name)
        assert "b.classList.add(color === 'var(--success)' ? 'text-success'" in js
        assert "'text-muted'" in js
    s = _read("settings.js")
    assert "function setTextTone(el, tone)" in s
    assert "setTextTone(out, r.ok ? 'success' : 'error');" in s
    assert "setTextTone(hint, st.available ? 'muted' : 'warning');" in s
    for rule in (".text-warning { color: var(--md-warning); }",
                 ".text-muted { color: var(--text-secondary); }"):
        assert rule in CSS


def test_subscriptions_no_inline_styles_and_feedback_never_renders_tags():
    js = _read("subscriptions.js")
    assert ".style." not in js
    assert "style=" not in js
    assert "escHtml" not in "\n".join(l for l in js.splitlines() if "showMsg(" in l)
    assert '"<b>"' not in js and "<br>" not in js.split("function showMsg")[1].split("function setBusy")[0]
    # 只有 renderPoller 的 box.innerHTML 等 HTML 路径还能有 <br>；showMsg 一律纯文本换行
    msg_lines = [l.strip() for l in js.splitlines() if "showMsg(" in l]
    assert not any("<b>" in l or "<br>" in l or "</b>" in l for l in msg_lines), msg_lines
    # 2026-12-20 已发现作品改为卡片内预览面板，不再用 showMsg 弹 ID 列表
    assert "showMsg('已发现 ' + works.length" not in js
    assert "function toggleWorks(" in js and "function renderWorks(" in js
    assert "data-act=\"open-folder\"" in js.replace("'", '"') or 'data-act="open-folder"' in js
    assert "#sub-msg { white-space: pre-line; }" in CSS
    # 头像 tone 用类，不再写 CSS 变量 style
    assert "sub-avatar tone-' + tone" in js
    assert "--av-bg:'" not in js
    for i in range(5):
        assert f".sub-avatar.tone-{i} {{ --av-bg:" in CSS
    # hidden 显隐
    for needle in ("(scope === 'backfill_n' ? '' : ' hidden')", "if (empty) empty.hidden = !(cards.length && !visible);",
                   "var wasHidden = !!sel.hidden;", "if (t) t.hidden = !show;"):
        assert needle in js, needle


def test_queue_semantic_visibility_and_refresh_error_surface():
    js = _read("queue.js")
    assert '<div class="queue-item-error" hidden></div>' in js
    assert "row.progressWrap.hidden = !showBar;" in js
    assert "row.speedWrap.hidden = !showSpeed;" in js
    assert "row.err.hidden = !errText;" in js
    assert "emptyEl.hidden = false;" in js and "emptyEl.hidden = true;" in js
    assert "row.sig.barClass" in js and "row.sig.barWidth" in js
    assert ".queue-item-progress-bar.pulseBar {" in CSS
    assert "获取队列状态失败：" in js and "稍后会自动重试" in js
    assert "已打开目录" in js and "已打开文件所在位置" not in js
    assert "btn.setAttribute('aria-busy', 'true');" in js
    # 破坏性操作统一危险选项（标题/动作词/默认取消焦点）
    for title in ("title: '取消下载'", "title: '删除失败记录'", "title: '取消全部活性任务'"):
        assert title in js, title


def test_files_refresh_feedback_and_keyboard_guards():
    js = _read("files.js")
    assert "emptyEl.hidden = false;" in js and "emptyEl.hidden = true;" in js
    assert 'meta += \' · <span class="file-category-tag file-category-live">实况照片</span>\';' in js
    assert "ta.className = 'clipboard-proxy';" in js
    assert ".clipboard-proxy {" in CSS and ".file-category-tag.file-category-live {" in CSS
    assert "st.textContent = '加载文件列表失败：' + ((err && err.message) || err);" in js
    assert "return api('/api/files').then(function(data) {" in js
    assert "btn.setAttribute('aria-busy', 'true');" in js
    assert 'id="files-refresh"' in HTML
    assert "function deleteOneFile(filepath, btn)" in js
    assert "var trigger = btn && btn.tagName === 'BUTTON' ? btn" in js
    assert "title: '删除文件', okText: '删除', danger: true" in js
    assert "title: '删除所选文件', okText: '删除', danger: true" in js
    assert "if (trigger && trigger.isConnected) trigger.disabled = false;" in js
    # Enter 不抢按钮激活；有任意弹层时不操作背后列表
    assert "if (t && t.closest && t.closest('button, a, [role=\"button\"], input, textarea, select')) return;" in js
    assert ".remote-path-overlay, .preview-lightbox, .modal-overlay:not([hidden])" in js


def test_resource_batch_and_line_styles_removed_using_tokens():
    js = _read("resource.js")
    assert "platformColors" not in js
    assert 'class="btn btn-primary btn-sm inline-batch-dl-all"' in js
    assert 'class="batch-results-list batch-results-inline"' in js
    assert 'class="batch-item-cover plat-' in js
    assert 'class="platform-tag plat-' in js
    assert 'class="batch-item-save"' in js
    assert 'class="preview-unavailable-cover"' in js and 'class="preview-footer-type"' in js
    for rule in (".batch-item-cover.plat-douyin { background: var(--plat-soda-container);",
                 ".batch-results-list.batch-results-inline { margin-top: var(--md-space-0); }",
                 ".batch-item-meta .platform-tag { margin-top: 0; }",
                 ".preview-unavailable-cover {", ".preview-footer-type {",
                 ".live-badge [data-lucide] { width: 11px; height: 11px; }"):
        assert rule in CSS, rule
    # 视频错误用 hidden 而非改 display；嗅探盒同样 hidden
    assert "video.hidden = true;" in js and "video.hidden = false;" in js
    assert "box.hidden = false;" in js and 'class="sniff-result" hidden' in js


def test_scroll_position_uses_real_content_host_and_per_tab_memory():
    app = _read("app.js")
    assert "function scrollHost() { return document.querySelector('.content'); }" in app
    assert "if (host && prevTab !== tab) tabScrollPos[prevTab] = host.scrollTop;" in app
    assert "if (host) host.scrollTop = tabScrollPos[tab] || 0;" in app
    assert "document.querySelector('.settings-content')" not in app
    assert "$('.settings-content')" not in app
    col = _read("collections.js")
    assert "document.querySelector('.content')" in col
    assert "panel.scrollTop = 0" not in col and "$('#panel-collections')" not in col.split("function showAcctView")[1].split("function closeAcctDetail")[0]
    assert "var keepScroll = host ? host.scrollTop : 0;" in col
    assert "if (host) host.scrollTop = detail ? 0 : _acctListScroll;" in col


def test_delete_and_destructive_confirm_options_are_written_consistently():
    for name in ("files.js", "queue.js", "collections.js", "subscriptions.js",
                 "settings.js", "bilibili-login.js", "douyin-login.js"):
        js = _read(name)
        assert "danger: true" in js, f"{name} 破坏性确认没有默认安全焦点/危险样式"
    col = _read("collections.js")
    assert "function deleteCollection(id, trigger)" in col
    assert "title: '删除收藏歌单', okText: '删除', danger: true" in col
    assert "if (trigger) trigger.disabled = true;" in col
    # 收藏右键菜单与行内按钮能力对齐（含刷新）
    assert "{ label: '刷新', icon: 'refresh-cw', onClick: function() {" in col
    assert "{ label: '删除收藏', icon: 'trash-2', danger: true" in col
    s = _read("subscriptions.js")
    assert "title: '取消订阅', okText: '取消订阅', cancelText: '保留订阅', danger: true" in s
    st = _read("settings.js")
    assert "title: '恢复默认设置', okText: '恢复默认', danger: true" in st
    assert "title: '导入并覆盖设置', okText: '覆盖导入', danger: true" in st


def test_lightbox_supports_keyboard_and_restores_focus():
    js = _read("resource.js")
    assert "overlay.tabIndex = -1;" in js
    assert "overlay.setAttribute('role', 'dialog');" in js
    assert "function closeLightbox()" in js
    assert "_lightboxReturnFocus.focus();" in js
    assert "e.key === 'ArrowLeft'" in js and "e.key === 'ArrowRight'" in js
    assert "if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeLightbox(); }" in js
    assert "overlay.focus();" in js


def test_ime_composition_enter_never_submits_inputs():
    for name, fn in (("music.js", "function(e) { "), ("resource.js", "function(e) {"),
                     ("collections.js", "function(e) {"), ("subscriptions.js", "function (e) {")):
        js = _read(name)
        assert "e.isComposing || e.keyCode === 229" in js, f"{name} 缺输入法组合态保护"
    assert js.count("if (e.isComposing || e.keyCode === 229) return;") == 1
    assert _read("music.js").count("e.isComposing || e.keyCode === 229") == 1


def test_music_cards_selection_shortcuts_match_files_list():
    js = _read("music.js")
    body = js.split("card.addEventListener('keydown', function(e)")[1].split("card.addEventListener('click'")[0]
    assert "(e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a'" in body
    assert "state.selectedSongs[c.dataset.id] = true;" in body
    assert "if (Object.keys(state.selectedSongs).length) hideBulkBar();" in body
    assert "cards.forEach(function(c) { c.classList.remove('selected'); });" in body


def test_subscription_md3_menu_is_keyboard_operable():
    js = _read("subscriptions.js")
    body = js.split("function buildMenu(sel)")[1].split("function enhanceOne")[0]
    assert "li.tabIndex = -1;" in body
    assert "function choose(li)" in body
    assert "if (target) target.focus();" in body
    for key in ("'ArrowDown'", "'ArrowUp'", "'Home'", "'End'", "'Enter'", "' '", "'Escape'", "'Tab'"):
        assert key in body.split("list.addEventListener('keydown'")[1], key
    assert "trigger.focus();" in body
    # 不重新引入每张卡片重复绑 document 的泄漏
    assert "document.addEventListener" not in body
    assert ".menu-option:focus-visible" in CSS
