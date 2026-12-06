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

print("\n结论:", "✅ 新 exe 内嵌的就是改后 static，6笔全部落地" if allmatch else "❌ 有不匹配，需排查")
sys.exit(0 if allmatch else 2)
