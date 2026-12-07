# -*- coding: utf-8 -*-
"""从 PyInstaller onefile exe 抽出内嵌 static，与磁盘当前版逐字节比对，
证明本轮 6 笔 UI 改动确实打进了新 exe。"""
import io, os, sys, hashlib
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".venv", "Lib", "site-packages"))
from PyInstaller.archive.readers import CArchiveReader

EXE = r"dist\downloadkit.exe"
TARGETS = [
    "downloadkit/static/index.html",
    "downloadkit/static/css/main.css",
    "downloadkit/static/js/utils.js",
    "downloadkit/static/js/files.js",
    "downloadkit/static/js/music.js",
    "downloadkit/static/js/collections.js",
    "downloadkit/static/js/queue.js",
    "downloadkit/static/js/resource.js",
    # 2026-12-07 三级菜单/侧栏/chip 增强那批的主力文件
    "downloadkit/static/js/app.js",
    "downloadkit/static/js/settings.js",
    "downloadkit/static/js/subscriptions.js",
]

arc = CArchiveReader(EXE)
# 归档内 key 用反斜杠：downloadkit\static\css\main.css
names = arc.toc if hasattr(arc, "toc") else {}
print("归档条目总数:", len(names))

def to_arc_key(t):
    return t.replace("/", "\\")

def sha(b):
    return hashlib.sha256(b).hexdigest()

allmatch = True
for t in TARGETS:
    disk = os.path.join("downloadkit", "static", *t.split("/")[2:])
    arc_key = to_arc_key(t)
    try:
        blob = arc.extract(arc_key)
    except Exception as e:
        blob = None
    if blob is None:
        cand = [n for n in names if n.split("\\")[-1] == t.split("/")[-1]]
        print("MISS %s (试了 %r) -> 候选: %s" % (t, arc_key, cand[:5]))
        allmatch = False
        continue
    disk_bytes = io.open(disk, "rb").read()
    # exe 内静态资源可能是 LF，git 工作树是 CRLF；先比 sha 再比归一
    e_sha, d_sha = sha(blob), sha(disk_bytes)
    norm = blob.replace(b"\r\n", b"\n")
    dnorm = disk_bytes.replace(b"\r\n", b"\n")
    status = "逐字节一致" if e_sha == d_sha else ("归一LF后一致(行尾差)" if sha(norm) == sha(dnorm) else "不一致!")
    ok = e_sha == d_sha or sha(norm) == sha(dnorm)
    allmatch = allmatch and ok
    print("%-40s %s  exe=%dB disk=%dB" % (t, status, len(blob), len(disk_bytes)))
    if not ok:
        print("   exe_sha=%s disk_sha=%s" % (e_sha[:16], d_sha[:16]))

print("\n结论:", "✅ 新 exe 内嵌的就是改后 static，全部改动落地" if allmatch else "❌ 有不匹配，需排查")

# 追加：性能/动效特征串必须出现在 exe 内嵌字节里（直观证明本轮改动进去了）
MARKERS = {
    "downloadkit/static/css/main.css": [
        b"content-visibility", b"contain-intrinsic-size", b"prefers-reduced-motion",
        b"nth-child(n+25)", b"adv-sub-panel",
    ],
    "downloadkit/static/js/utils.js": [b"TOAST_MS", b"'leaving'", b".remote-path-overlay"],
    "downloadkit/static/js/music.js": [b"findDlBtn", b"createIcons({ root: container })"],
    "downloadkit/static/js/files.js": [b"_filesRenderKey", b"createIcons({ root: listEl })"],
    "downloadkit/static/js/collections.js": [b"createIcons({ root: container })", b"findDlBtn"],
    "downloadkit/static/js/queue.js": [b"createIcons({ root: row.actions })"],
    # 2026-12-07 起 resource.js 的书签/探测死代码已整块删除，
    # 特征串换成仍存活的深度嗅探 / 灯箱 / 批量解析
    "downloadkit/static/js/resource.js": [
        b"runDeepSniff", b"sniff-stream-row", b"preview-lightbox",
        b"inline-batch-summary",
    ],
    "downloadkit/static/index.html": [b'aria-live="polite"'],
    # 2026-12-07 改动标记：三级菜单 / 侧栏吸底 / chip 增强 / Esc 兜底
    "downloadkit/static/js/app.js": [b"dataset.settingsSection", b"aria-current"],
    "downloadkit/static/js/settings.js": [b"enhance-host is-chips"],
    "downloadkit/static/js/subscriptions.js": [b"seg-chip", b"var(--md-error-container)",
                                               b"enhance-host is-menu", b"ensureMenuDoc"],
}
print("\n=== 特征串断言（exe 内嵌字节里是否含本轮改动标记）===")
mk_ok = True
for t, marks in MARKERS.items():
    try:
        blob2 = arc.extract(t.replace("/", "\\"))
    except Exception:
        print("MISS", t); mk_ok = False; continue
    for m in marks:
        hit = m in blob2
        mk_ok = mk_ok and hit
        print("  %-22s %-34s %s" % (t.split("/")[-1], m.decode("utf-8", "replace"), "✓" if hit else "✗ 缺失"))
print("\n特征串结论:", "✅ 全部命中" if mk_ok else "❌ 有缺失")
sys.exit(0 if (allmatch and mk_ok) else 2)
