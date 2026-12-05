# -*- coding: utf-8 -*-
"""MusicManager — Win11 本地音乐库审计与安全清理工具
用法:
  GUI      : python music_manager.py
  P0 审计  : python music_manager.py --audit D:\\Music
"""

import os, sys, re, csv, json, uuid, shutil, sqlite3, unicodedata, difflib, subprocess
from collections import Counter
from datetime import datetime

import mutagen
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QAction, QFont, QColor
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QTextBrowser,
    QPushButton,
    QLabel,
    QLineEdit,
    QFileDialog,
    QDialog,
    QDialogButtonBox,
    QTableWidget,
    QTableWidgetItem,
    QAbstractItemView,
    QMessageBox,
    QProgressBar,
    QStatusBar,
    QToolBar,
    QComboBox,
)

# ───────────────────────── 常量与配置 ─────────────────────────
APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(APP_DIR, "music_manager.db")
TRASH_ROOT = os.path.join(APP_DIR, "Trash")
AUDIO_EXTS = {".mp3", ".flac", ".m4a", ".ogg", ".wav", ".aac", ".wma"}
LOSSY_EXTS = {".mp3", ".m4a", ".aac", ".ogg", ".wma"}
EXT_RANK = {
    ".flac": 100,
    ".wav": 90,
    ".m4a": 60,
    ".aac": 60,
    ".ogg": 50,
    ".mp3": 50,
    ".wma": 40,
}
RESIDUE_PAT = re.compile(r"\(\d+\)|（\d+）|副本|未命名|_高清|新文件夹", re.I)
DEFAULT_RULES = [
    ("现场版", r"live|演唱会|现场"),
    ("DJ/Remix", r"\bdj\b|remix|混音|extended mix|加快|慢速"),
    ("纯音乐/伴奏", r"instrumental|伴奏|karaoke|off ?vocal"),
    ("翻唱", r"cover|翻唱|翻自"),
    ("Demo/片段", r"demo|试听|片段|preview"),
]
PRI = {"manual_review": 1, "rule_suspect": 2, "residue": 3, "auto_delete": 4}
CAT_NAME = {
    "auto": "自动安全",
    "rule": "规则推荐",
    "residue": "下载残留",
    "manual": "待人工审查",
}


# ───────────────────────── 数据库 ─────────────────────────
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    conn = db()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS files(
      id INTEGER PRIMARY KEY, path TEXT UNIQUE, dir TEXT, basename TEXT,
      stem TEXT, ext TEXT, title TEXT, artist TEXT, album TEXT,
      duration REAL, bitrate INTEGER, size INTEGER, mtime REAL,
      fingerprint TEXT, status TEXT DEFAULT 'keep', match_reason TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS operations(
      id INTEGER PRIMARY KEY, batch_id TEXT, file_path TEXT,
      size INTEGER, action TEXT, ts DATETIME DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS rules(
      id INTEGER PRIMARY KEY, name TEXT, pattern TEXT, enabled INTEGER DEFAULT 1);""")
    if not conn.execute("SELECT 1 FROM rules LIMIT 1").fetchone():
        conn.executemany(
            "INSERT INTO rules(name,pattern,enabled) VALUES(?,?,1)", DEFAULT_RULES
        )
    conn.commit()
    conn.close()


def parse_filename(name):
    stem = os.path.splitext(name)[0]
    m = re.match(r"^(.+?)\s*[-–—]\s*(.+)$", stem)
    return (m.group(1).strip(), m.group(2).strip()) if m else ("", stem)


def norm(s):
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s).lower()
    s = re.sub(r"[\(\[\{（【].*?[\)\]\}）】]", " ", s)
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", s)


def read_meta(path):
    size = os.path.getsize(path)
    title = artist = album = ""
    dur = bitrate = sr = 0
    try:
        mf = mutagen.File(path, easy=True)
        if mf:
            if mf.info:
                dur = getattr(mf.info, "length", 0) or 0
                bitrate = getattr(mf.info, "bitrate", 0) or 0
                sr = getattr(mf.info, "sample_rate", 0) or 0
            t = mf.tags or {}
            g = lambda k: (t.get(k) or [""])[0]
            title, artist, album = g("title"), g("artist"), g("album")
    except Exception:
        pass
    fa, ft = parse_filename(os.path.basename(path))
    return dict(
        title=title or ft,
        artist=artist or fa,
        album=album,
        duration=round(dur, 2),
        bitrate=bitrate,
        samplerate=sr,
        size=size,
    )


# ─────────────────── 分析引擎（策略 A/B/C + 规则 + 残留） ───────────────────
def fp_of(conn, f):
    row = conn.execute(
        "SELECT fingerprint FROM files WHERE id=?", (f["id"],)
    ).fetchone()
    if row and row[0]:
        return row[0]
    try:
        out = subprocess.run(
            ["fpcalc", f["path"]], capture_output=True, text=True, timeout=60
        ).stdout
        m = re.search(r"FINGERPRINT=([^\s]+)", out)
        if m:
            conn.execute(
                "UPDATE files SET fingerprint=? WHERE id=?", (m.group(1), f["id"])
            )
            return m.group(1)
    except Exception:
        pass
    return None


def rank(f):
    return (EXT_RANK.get(f["ext"], 0), f["bitrate"] or 0, f["size"] or 0)


def analyze(conn, deep_fp=False):
    """全库重算状态；返回统计 dict"""
    conn.execute(
        "UPDATE files SET status='keep', match_reason='' WHERE status!='trashed'"
    )
    cols = "id,path,dir,basename,stem,ext,title,artist,duration,bitrate,size".split(",")
    files = [
        dict(zip(cols, r))
        for r in conn.execute(
            f"SELECT {','.join(cols)} FROM files WHERE status!='trashed'"
        ).fetchall()
    ]
    marked = {}

    def mark(f, status, reason):
        cur = marked.get(f["id"])
        if cur is None or PRI[status] > PRI[cur[0]]:
            marked[f["id"]] = (status, reason)

    # 下载残留 (N3)
    for f in files:
        rs = []
        if f["size"] == 0:
            rs.append("0 字节文件")
        if 0 < f["duration"] < 30:
            rs.append("时长<30秒(疑似片段)")
        if RESIDUE_PAT.search(f["basename"]) or RESIDUE_PAT.search(f["title"] or ""):
            rs.append("文件名含残留特征")
        if rs:
            mark(f, "residue", "下载残留：" + "；".join(rs))

    # 规则引擎 (R3'/N5)
    rules = conn.execute("SELECT name,pattern FROM rules WHERE enabled=1").fetchall()
    for f in files:
        text = f["basename"] + " \x01 " + (f["title"] or "")
        for name, pat in rules:
            try:
                if re.search(pat, text, re.I):
                    mark(f, "rule_suspect", f"规则[{name}]：命中 /{pat}/")
                    break
            except re.error:
                pass

    # 策略A：同目录同主干有无损 → 删有损 (R1/R2)
    groupsA = {}
    for f in files:
        groupsA.setdefault((f["dir"], f["stem"]), []).append(f)
    for grp in groupsA.values():
        if any(g["ext"] == ".flac" for g in grp):
            for g in grp:
                if g["ext"] in LOSSY_EXTS:
                    mark(g, "auto_delete", "策略A：同目录存在同名 FLAC(无损)")

    # 策略B：标签归一化比对 (N2/N4)
    groupsB = {}
    for f in files:
        k = (norm(f["artist"]), norm(f["title"]))
        if k != ("", ""):
            groupsB.setdefault(k, []).append(f)
    for grp in groupsB.values():
        if len(grp) < 2:
            continue
        grp.sort(key=rank, reverse=True)
        top = grp[0]
        for g in grp[1:]:
            mark(
                g,
                "manual_review",
                f"策略B：与《{top['basename']}》同歌手同曲名，音质较低",
            )

    # 策略C：指纹（可选）
    fp_note = ""
    if deep_fp:
        if not shutil.which("fpcalc"):
            fp_note = "（策略C未启用：未找到 fpcalc.exe）"
        else:
            bydur = {}
            for f in files:
                if (
                    marked.get(f["id"], ("keep",))[0] == "keep"
                    and (f["duration"] or 0) > 0
                ):
                    bydur.setdefault(round(f["duration"]), []).append(f)
            pairs = []
            for grp in bydur.values():
                if 2 <= len(grp) <= 40:
                    for i in range(len(grp)):
                        for j in range(i + 1, len(grp)):
                            a, b = grp[i], grp[j]
                            if (norm(a["artist"]), norm(a["title"])) != (
                                norm(b["artist"]),
                                norm(b["title"]),
                            ):
                                pairs.append((a, b))
            for a, b in pairs[:2000]:
                fa, fb = fp_of(conn, a), fp_of(conn, b)
                if fa and fb:
                    sim = difflib.SequenceMatcher(None, fa, fb).ratio()
                    if sim >= 0.85:
                        worse = a if rank(a) < rank(b) else b
                        other = b if worse is a else a
                        mark(
                            worse,
                            "manual_review",
                            f"策略C：与《{other['basename']}》指纹相似 {sim:.0%}",
                        )

    for fid, (st, reason) in marked.items():
        conn.execute(
            "UPDATE files SET status=?, match_reason=? WHERE id=?", (st, reason, fid)
        )
    conn.commit()

    total_size = sum(f["size"] for f in files)
    return {
        "total": len(files),
        "total_size": total_size,
        "fmt": dict(Counter(f["ext"] for f in files)),
        "auto": sum(1 for v in marked.values() if v[0] == "auto_delete"),
        "auto_save": sum(
            f["size"] for f in files if marked.get(f["id"], ("",))[0] == "auto_delete"
        ),
        "rule": sum(1 for v in marked.values() if v[0] == "rule_suspect"),
        "residue": sum(1 for v in marked.values() if v[0] == "residue"),
        "manual": sum(1 for v in marked.values() if v[0] == "manual_review"),
        "fp_note": fp_note,
    }


def report_text(s):
    gb = lambda n: f"{n / 1024**3:.1f} GB" if n > 1024**3 else f"{n / 1024**2:.1f} MB"
    fmt = " | ".join(
        f"{k[1:]} {v}" for k, v in sorted(s["fmt"].items(), key=lambda x: -x[1])
    )
    return f"""扫描完成{"─" * 36}
总文件数   {s["total"]:,}
总大小     {gb(s["total_size"])}
格式分布   {fmt}
{"─" * 36}
策略A 重复   {s["auto"]} 个 → 可删，节省 {gb(s["auto_save"])}   [自动安全]
策略B 标签重复 → 待审查
规则命中     {s["rule"]} 个 → 疑似 Live/DJ/Remix/翻唱…，待审查
下载残留     {s["residue"]} 个 → (1)(2)/副本/0字节/片段
策略B+C     {s["manual"]} 个 → 待人工审查
{"─" * 36}
建议：先处理【自动安全】{s["auto"]} 项，再审查【规则推荐】{s["rule"]} 项。{s["fp_note"]}"""


# ───────────────────────── 删除 / 撤销 ─────────────────────────
def do_delete(items, mode):
    """items: [(path,size)] ; mode: 'bin'(程序回收站,可撤销) / 'send2trash'"""
    batch = uuid.uuid4().hex[:10]
    bdir = os.path.join(TRASH_ROOT, batch)
    conn = db()
    if mode == "bin":
        os.makedirs(bdir, exist_ok=True)
    manifest = []
    for seq, (p, size) in enumerate(items):
        try:
            if mode == "send2trash":
                from send2trash import send2trash

                send2trash(p)
            else:
                tgt = os.path.join(bdir, f"{seq:04d}__{os.path.basename(p)}")
                shutil.move(p, tgt)
                manifest.append({"orig": p, "trash": tgt})
            conn.execute("UPDATE files SET status='trashed' WHERE path=?", (p,))
            conn.execute(
                "INSERT INTO operations(batch_id,file_path,size,action)"
                " VALUES(?,?,?,'trash')",
                (batch, p, size),
            )
        except OSError as e:
            QMessageBox.warning(None, "跳过", f"{p}\n{e}")
    if mode == "bin":
        with open(os.path.join(bdir, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False)
    conn.commit()
    conn.close()
    return batch, len(manifest)


def undo_last():
    conn = db()
    row = conn.execute(
        "SELECT batch_id FROM operations WHERE action='trash' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not row:
        conn.close()
        return "没有可撤销的删除批次。"
    batch = row[0]
    mpath = os.path.join(TRASH_ROOT, batch, "manifest.json")
    msg = f"已撤销批次 #{batch}。"
    if os.path.exists(mpath):
        n = 0
        for it in json.load(open(mpath, encoding="utf-8")):
            if os.path.exists(it["orig"]):
                b, e = os.path.splitext(it["orig"])
                os.rename(it["orig"], f"{b}.冲突{datetime.now():%H%M%S}{e}")
            os.makedirs(os.path.dirname(it["orig"]), exist_ok=True)
            shutil.move(it["trash"], it["orig"])
            n += 1
        shutil.rmtree(os.path.join(TRASH_ROOT, batch), ignore_errors=True)
        msg = f"已撤销批次 #{batch}，恢复 {n} 个文件。"
    else:
        msg += "文件在 Windows 回收站中，请手动还原后点击“重新扫描”。"
    conn.execute(
        "UPDATE files SET status='keep' WHERE path IN "
        "(SELECT file_path FROM operations WHERE batch_id=?)",
        (batch,),
    )
    conn.execute("UPDATE operations SET action='restore' WHERE batch_id=?", (batch,))
    conn.commit()
    conn.close()
    return msg


# ───────────────────────── 后台线程 ─────────────────────────
class ScanWorker(QThread):
    progress = Signal(int, int, str)
    done = Signal(dict)

    def __init__(self, roots, deep_fp=False, scan=True):
        super().__init__()
        self.roots, self.deep_fp, self.scan = roots, deep_fp, scan

    def run(self):
        conn = db()
        if self.scan:
            allf = []
            for root in self.roots:
                for dp, _, fns in os.walk(root):
                    for fn in fns:
                        if os.path.splitext(fn)[1].lower() in AUDIO_EXTS:
                            allf.append(os.path.join(dp, fn))
            n = len(allf)
            for i, path in enumerate(allf):
                try:
                    st = os.stat(path)
                    old = conn.execute(
                        "SELECT mtime,size FROM files WHERE path=?", (path,)
                    ).fetchone()  # N7 增量
                    if old and abs(old[0] - st.st_mtime) < 2 and old[1] == st.st_size:
                        continue
                    base = os.path.basename(path)
                    stem = os.path.splitext(base)[0]
                    m = read_meta(path)
                    conn.execute(
                        "INSERT INTO files(path,dir,basename,stem,ext,title,"
                        "artist,album,duration,bitrate,size,mtime,fingerprint) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
                        "ON CONFLICT(path) DO UPDATE SET title=?,artist=?,album=?,"
                        "duration=?,bitrate=?,size=?,mtime=?",
                        (
                            path,
                            os.path.dirname(path),
                            base,
                            stem,
                            os.path.splitext(base)[1].lower(),
                            m["title"],
                            m["artist"],
                            m["album"],
                            m["duration"],
                            m["bitrate"],
                            m["size"],
                            st.st_mtime,
                            None,
                            m["title"],
                            m["artist"],
                            m["album"],
                            m["duration"],
                            m["bitrate"],
                            m["size"],
                            st.st_mtime,
                        ),
                    )
                except OSError:
                    pass
                if i % 20 == 0 or i == n - 1:
                    self.progress.emit(i + 1, n, os.path.basename(path))
            conn.commit()
        stats = analyze(conn, self.deep_fp)
        conn.close()
        self.done.emit(stats)


# ───────────────────────── 对话框 ─────────────────────────
class ConfirmDialog(QDialog):
    """删除确认：显示清单，需输入 DELETE"""

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.setWindowTitle("确认移入回收站")
        self.setMinimumWidth(520)
        total = sum(s for _, s in items)
        v = QVBoxLayout(self)
        info = QLabel(
            f"共 <b>{len(items)}</b> 个文件，总计 <b>{total / 1024**2:.1f} MB</b>"
            f"。<br>前 10 个："
        )
        info.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(info)
        lst = QTextBrowser()
        lst.setPlainText(
            "\n".join(p for p, _ in items[:10]) + ("\n…" if len(items) > 10 else "")
        )
        lst.setFixedHeight(140)
        v.addWidget(lst)
        v.addWidget(QLabel("此操作移入程序回收站（可撤销）。请输入 DELETE 以确认："))
        self.edit = QLineEdit()
        v.addWidget(self.edit)
        bb = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        ok = bb.button(QDialogButtonBox.StandardButton.Ok)
        ok.setEnabled(False)
        self.edit.textChanged.connect(
            lambda: ok.setEnabled(self.edit.text().strip() == "DELETE")
        )


class ReportDialog(QDialog):
    def __init__(self, stats, parent=None):
        super().__init__(parent)
        self.setWindowTitle("全库健康报告 (N1)")
        self.setMinimumSize(560, 420)
        v = QVBoxLayout(self)
        tb = QTextBrowser()
        tb.setFont(QFont("Consolas", 10))
        tb.setPlainText(report_text(stats))
        v.addWidget(tb)
        h = QHBoxLayout()
        b1 = QPushButton("导出 CSV 清单")
        b1.clicked.connect(self.export_csv)
        b2 = QPushButton("关闭")
        b2.clicked.connect(self.accept)
        h.addWidget(b1)
        h.addStretch()
        h.addWidget(b2)
        v.addLayout(h)

    def export_csv(self):
        fn, _ = QFileDialog.getSaveFileName(
            self, "导出", "music_report.csv", "CSV (*.csv)"
        )
        if not fn:
            return
        conn = db()
        with open(fn, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["路径", "状态", "原因", "大小字节", "时长秒", "码率"])
            for r in conn.execute(
                "SELECT path,status,match_reason,size,duration,bitrate"
                " FROM files ORDER BY status,path"
            ):
                w.writerow(r)
        conn.close()
        QMessageBox.information(self, "完成", f"已导出：{fn}")


class RulesDialog(QDialog):
    """规则管理 (N5)：增删改默认规则集"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("规则管理（R3'：黑名单的可维护升级版）")
        self.resize(560, 380)
        v = QVBoxLayout(self)
        self.tw = QTableWidget(0, 3)
        self.tw.setHorizontalHeaderLabels(["名称", "正则", "启用"])
        self.tw.horizontalHeader().setStretchLastSection(True)
        v.addWidget(self.tw)
        h = QHBoxLayout()
        for txt, fn in (
            ("添加", self.add),
            ("删除选中", self.del_row),
            ("保存", self.save),
        ):
            b = QPushButton(txt)
            b.clicked.connect(fn)
            h.addWidget(b)
        v.addLayout(h)
        self.load()

    def load(self):
        conn = db()
        rows = conn.execute(
            "SELECT name,pattern,enabled FROM rules ORDER BY id"
        ).fetchall()
        conn.close()
        self.tw.setRowCount(0)
        for name, pat, en in rows:
            self.add(name, pat, en)

    def add(self, name="", pat="", en=1):
        r = self.tw.rowCount()
        self.tw.insertRow(r)
        self.tw.setItem(r, 0, QTableWidgetItem(name))
        self.tw.setItem(r, 1, QTableWidgetItem(pat))
        it = QTableWidgetItem()
        it.setCheckState(Qt.CheckState.Checked if en else Qt.CheckState.Unchecked)
        self.tw.setItem(r, 2, it)

    def del_row(self):
        for r in sorted({i.row() for i in self.tw.selectedIndexes()}, reverse=True):
            self.tw.removeRow(r)

    def save(self):
        conn = db()
        conn.execute("DELETE FROM rules")
        for r in range(self.tw.rowCount()):
            name = self.tw.item(r, 0).text().strip()
            pat = self.tw.item(r, 1).text().strip()
            en = 1 if self.tw.item(r, 2).checkState() == Qt.CheckState.Checked else 0
            if name and pat:
                conn.execute(
                    "INSERT INTO rules(name,pattern,enabled) VALUES(?,?,?)",
                    (name, pat, en),
                )
        conn.commit()
        conn.close()
        self.accept()


# ───────────────────────── 主窗口 ─────────────────────────
QSS = """
* { font-family:'Segoe UI','Microsoft YaHei'; font-size:12px; }
QMainWindow,QDialog { background:#f3f4f6; }
QToolBar { background:#ffffff; border-bottom:1px solid #d5d9de; padding:4px; spacing:4px; }
QTreeWidget,QTableWidget,QTextBrowser,QLineEdit {
  background:#ffffff; border:1px solid #d5d9de;
  selection-background-color:#d2e3fc; selection-color:#174ea6; }
QHeaderView::section { background:#eef1f4; border:none;
  border-right:1px solid #d5d9de; border-bottom:1px solid #d5d9de;
  padding:5px 8px; font-weight:600; color:#3c4043; }
QPushButton { background:#1a73e8; color:#fff; border:1px solid #1a73e8;
  padding:5px 14px; font-weight:600; }
QPushButton:hover { background:#1765cc; }
QPushButton:disabled { background:#c4c7c5; border-color:#c4c7c5; }
QProgressBar { border:1px solid #d5d9de; background:#fff; text-align:center; }
QProgressBar::chunk { background:#1a73e8; }
QStatusBar { background:#eef1f4; color:#5f6368; }
QSplitter::handle { background:#d5d9de; width:1px; }
QLabel#head { font-size:15px; font-weight:600; color:#202124; padding:4px; }
"""


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MusicManager — 本地音乐库审计与清理")
        self.resize(1180, 720)
        self.roots = []
        self.worker = None

        tb = QToolBar()
        self.addToolBar(tb)

        def add_btn(text, fn):
            a = QAction(text, self)
            a.triggered.connect(fn)
            tb.addAction(a)
            return a

        add_btn("选择音乐目录…", self.pick_dir)
        self.act_scan = add_btn("重新扫描", self.rescan)
        add_btn("重新分析", self.reanalyze)
        add_btn("规则管理", self.edit_rules)
        add_btn("健康报告", self.show_report)
        add_btn("导出 CSV", lambda: ReportDialog(self.quick_stats()).export_csv())
        add_btn("撤销上次删除", self.undo)
        w = QWidget()
        tb.addWidget(w)
        self.mode = QComboBox()
        self.mode.addItems(
            [
                "预览模式（只读）",
                "删除模式：程序回收站（可撤销）",
                "删除模式：Windows回收站",
            ]
        )
        tb.addWidget(self.mode)

        central = QWidget()
        self.setCentralWidget(central)
        v = QVBoxLayout(central)
        v.setContentsMargins(8, 8, 8, 8)
        head = QLabel("音乐库审计助手")
        head.setObjectName("head")
        v.addWidget(head)

        sp = QSplitter()
        self.cats = QTreeWidget()
        self.cats.setHeaderLabel("分类 (N6)")
        self.cats.setMaximumWidth(200)
        self.cats.currentItemChanged.connect(lambda *_: self.rebuild_view())
        self.table = QTreeWidget()
        self.table.setHeaderLabels(["文件", "格式", "大小", "码率", "时长", "匹配原因"])
        for i, w_ in enumerate([300, 50, 80, 70, 70, 320]):
            self.table.setColumnWidth(i, w_)
        self.table.itemChanged.connect(self.on_check)
        self.table.currentItemChanged.connect(self.on_detail)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.detail = QTextBrowser()
        btns = QHBoxLayout()
        self.b_play = QPushButton("▶ 播放")
        self.b_play.clicked.connect(self.play)
        self.b_loc = QPushButton("打开位置")
        self.b_loc.clicked.connect(self.locate)
        btns.addWidget(self.b_play)
        btns.addWidget(self.b_loc)
        dv = QVBoxLayout()
        dv.addWidget(self.detail)
        dv.addLayout(btns)
        dw = QWidget()
        dw.setLayout(dv)
        sp.addWidget(self.cats)
        sp.addWidget(self.table)
        sp.addWidget(dw)
        sp.setSizes([200, 640, 340])
        v.addWidget(sp, 1)

        self.bar = QProgressBar()
        self.bar.hide()
        v.addWidget(self.bar)
        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.status.showMessage("请先选择音乐目录。建议操作前备份整个音乐文件夹。")
        self.refresh_cats()

    # ── 目录 / 扫描 ──
    def pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择音乐根目录")
        if d and d not in self.roots:
            self.roots.append(d)
        if self.roots:
            self.rescan()

    def rescan(self):
        if not self.roots:
            return self.pick_dir()
        self._start(scan=True)

    def reanalyze(self):
        if not self.roots:
            return
        self._start(scan=False)

    def _start(self, scan):
        self.bar.show()
        self.bar.setRange(0, 0)
        self.worker = ScanWorker(self.roots, deep_fp=False, scan=scan)
        if scan:
            self.worker.progress.connect(
                lambda i, n, name: self.status.showMessage(f"扫描中 {i}/{n}  {name}")
            )
        self.worker.done.connect(self.on_scan_done)
        self.worker.start()

    def on_scan_done(self, stats):
        self.bar.hide()
        self.bar.setRange(0, 1)
        self.bar.setValue(1)
        self.refresh_cats()
        self.rebuild_view()
        ReportDialog(stats, self).exec()

    def quick_stats(self):
        conn = db()
        s = analyze(conn)
        conn.close()
        return s

    # ── 分类树 / 结果表 ──
    def refresh_cats(self):
        conn = db()
        counts = dict(
            conn.execute(
                "SELECT status, COUNT(*) FROM files WHERE status!='trashed' GROUP BY status"
            )
        )
        conn.close()
        self.cats.clear()
        m = {
            "auto": "auto_delete",
            "rule": "rule_suspect",
            "residue": "residue",
            "manual": "manual_review",
        }
        total = sum(counts.values())
        top = QTreeWidgetItem(["全部待处理 (%d)" % (total - counts.get("keep", 0))])
        top.setData(0, Qt.ItemDataRole.UserRole, "all")
        self.cats.addTopLevelItem(top)
        for key, st in m.items():
            it = QTreeWidgetItem([f"{CAT_NAME[key]} ({counts.get(st, 0)})"])
            it.setData(0, Qt.ItemDataRole.UserRole, key)
            self.cats.addTopLevelItem(it)
        kp = QTreeWidgetItem([f"已保留 ({counts.get('keep', 0)})"])
        kp.setData(0, Qt.ItemDataRole.UserRole, "keep")
        self.cats.addTopLevelItem(kp)
        self.cats.setCurrentItem(top)

    def rebuild_view(self):
        self.table.blockSignals(True)
        self.table.clear()
        cat = "all"
        cur = self.cats.currentItem()
        if cur:
            cat = cur.data(0, Qt.ItemDataRole.UserRole)
        conn = db()
        cols = "path,dir,basename,ext,duration,bitrate,size,status,match_reason".split(
            ","
        )
        rows = [
            dict(zip(cols, r))
            for r in conn.execute(
                "SELECT path,dir,basename,ext,duration,bitrate,size,status,match_reason"
                " FROM files WHERE status!='trashed' AND status!='keep'"
            ).fetchall()
        ]
        conn.close()

        def leaf(f, checked):
            it = QTreeWidgetItem(
                [
                    f["basename"],
                    f["ext"][1:].upper(),
                    f"{f['size'] / 1024**2:.1f}MB" if f["size"] else "-",
                    f"{f['bitrate'] // 1000}kbps" if f["bitrate"] else "-",
                    f"{int(f['duration'] // 60)}:{int(f['duration'] % 60):02d}"
                    if f["duration"]
                    else "-",
                    f["match_reason"],
                ]
            )
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(
                0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            it.setData(0, Qt.ItemDataRole.UserRole, f["path"])
            it.setData(0, Qt.ItemDataRole.UserRole + 1, f["size"])
            it.setForeground(5, QColor("#b3261e") if checked else QColor("#5f6368"))
            return it

        def add_group(parent_name, files, checked_flags):
            g = QTreeWidgetItem([parent_name])
            g.setFlags(g.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            g.setCheckState(
                0,
                Qt.CheckState.Checked
                if all(checked_flags)
                else Qt.CheckState.Unchecked,
            )
            g.setForeground(0, QColor("#1a73e8"))
            for f, ck in zip(files, checked_flags):
                g.addChild(leaf(f, ck))
            self.table.addTopLevelItem(g)

        if cat in ("all", "auto"):
            gs = {}
            for f in rows:
                if f["status"] == "auto_delete":
                    gs.setdefault(
                        (f["dir"], os.path.splitext(f["basename"])[0]), []
                    ).append(f)
            for (d, stem), grp in gs.items():
                conn2 = db()
                sib = [
                    dict(zip(cols, r))
                    for r in conn2.execute(
                        "SELECT path,dir,basename,ext,duration,bitrate,size,status,"
                        "match_reason FROM files WHERE dir=? AND stem=? AND status!='trashed'",
                        (d, stem),
                    ).fetchall()
                ]
                conn2.close()
                add_group(
                    f"{stem}  —  删除有损，保留无损",
                    sib,
                    [f["status"] == "auto_delete" for f in sib],
                )
        if cat in ("all", "residue"):
            res = [f for f in rows if f["status"] == "residue"]
            if res:
                add_group(f"下载残留 ({len(res)})", res, [False] * len(res))
        if cat in ("all", "rule"):
            by_rule = {}
            for f in rows:
                if f["status"] == "rule_suspect":
                    m = re.match(r"规则\[(.+?)\]", f["match_reason"] or "")
                    by_rule.setdefault(m.group(1) if m else "未知", []).append(f)
            for name, fs in by_rule.items():
                add_group(f"规则[{name}] ({len(fs)})", fs, [False] * len(fs))
        if cat in ("all", "manual"):
            by_r = {}
            for f in rows:
                if f["status"] == "manual_review":
                    by_r.setdefault(f["match_reason"], []).append(f)
            for reason, fs in by_r.items():
                add_group(reason, fs, [False] * len(fs))
        self.table.expandAll()
        self.table.blockSignals(False)

    def on_check(self, item, col):
        if col != 0:
            return
        self.table.blockSignals(True)
        st = item.checkState(0)
        for i in range(item.childCount()):
            item.child(i).setCheckState(0, st)
        self.table.blockSignals(False)

    def on_detail(self, cur, _):
        if cur is None or cur.childCount():
            self.detail.clear()
            return
        p = cur.data(0, Qt.ItemDataRole.UserRole)
        conn = db()
        r = conn.execute(
            "SELECT path,title,artist,album,duration,bitrate,size,"
            "match_reason FROM files WHERE path=?",
            (p,),
        ).fetchone()
        conn.close()
        if r:
            self.detail.setHtml(
                f"<b>{r[1]}</b><br>{r[2]} · {r[3] or '未知专辑'}<hr>"
                f"<span style='color:#5f6368'>{r[0]}</span><hr>"
                f"时长 {int(r[3] // 60)}:{int(r[3] % 60):02d} ｜ "
                f"{(r[4] or 0) // 1000} kbps ｜ {r[5] / 1024**2:.1f} MB<br>"
                f"<b style='color:#b3261e'>{r[6]}</b>"
            )
            self.cur_path = r[0]

    def play(self):
        if getattr(self, "cur_path", None) and os.path.exists(self.cur_path):
            os.startfile(self.cur_path)

    def locate(self):
        if getattr(self, "cur_path", None) and os.path.exists(self.cur_path):
            subprocess.run(["explorer", "/select,", self.cur_path])

    # ── 删除 / 撤销 ──
    def collect_checked(self):
        items = []
        for i in range(self.table.topLevelItemCount()):
            g = self.table.topLevelItem(i)
            for j in range(g.childCount()):
                c = g.child(j)
                if c.checkState(0) == Qt.CheckState.Checked:
                    items.append(
                        (
                            c.data(0, Qt.ItemDataRole.UserRole),
                            c.data(0, Qt.ItemDataRole.UserRole + 1) or 0,
                        )
                    )
        return items

    def delete_checked(self):
        if self.mode.currentIndex() == 0:
            return QMessageBox.information(
                self, "只读", "当前为预览模式。请切换为删除模式后再执行。"
            )
        items = self.collect_checked()
        if not items:
            return QMessageBox.information(self, "提示", "未勾选任何文件。")
        if ConfirmDialog(items, self).exec() != QDialog.DialogCode.Accepted:
            return
        mode = "bin" if self.mode.currentIndex() == 1 else "send2trash"
        batch, n = do_delete(items, mode)
        self.status.showMessage(
            f"批次 #{batch}：已移入{n and '程序回收站' or 'Windows回收站'} {n} 个文件"
        )
        self.refresh_cats()
        self.rebuild_view()

    def undo(self):
        msg = undo_last()
        self.status.showMessage(msg)
        self.refresh_cats()
        self.rebuild_view()
        QMessageBox.information(self, "撤销", msg)

    def edit_rules(self):
        if RulesDialog(self).exec():
            self.reanalyze()

    def show_report(self):
        ReportDialog(self.quick_stats(), self).exec()


# ───────────────────────── 入口 ─────────────────────────
def upsert(conn, path, st, m, base, stem):
    conn.execute(
        "INSERT INTO files(path,dir,basename,stem,ext,title,artist,"
        "album,duration,bitrate,size,mtime) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(path) DO UPDATE SET title=?,artist=?,album=?,duration=?,"
        "bitrate=?,size=?,mtime=?",
        (
            path,
            os.path.dirname(path),
            base,
            stem,
            os.path.splitext(base)[1].lower(),
            m["title"],
            m["artist"],
            m["album"],
            m["duration"],
            m["bitrate"],
            m["size"],
            st.st_mtime,
            m["title"],
            m["artist"],
            m["album"],
            m["duration"],
            m["bitrate"],
            m["size"],
            st.st_mtime,
        ),
    )


def audit_cli(root):
    conn = db()
    n = 0
    for dp, _, fns in os.walk(root):
        for fn in fns:
            p = os.path.join(dp, fn)
            if os.path.splitext(fn)[1].lower() not in AUDIO_EXTS:
                continue
            try:
                st = os.stat(p)
                old = conn.execute(
                    "SELECT mtime,size FROM files WHERE path=?", (p,)
                ).fetchone()
                if old and abs(old[0] - st.st_mtime) < 2 and old[1] == st.st_size:
                    continue
                base = os.path.basename(p)
                stem = os.path.splitext(base)[0]
                upsert(conn, p, st, read_meta(p), base, stem)
                n += 1
                if n % 50 == 0:
                    print(f"  已读取 {n} …")
            except OSError:
                pass
    conn.commit()
    s = analyze(conn)
    conn.close()
    print(report_text(s))


def main():
    init_db()
    if len(sys.argv) >= 3 and sys.argv[1] == "--audit":  # P0 CLI 审计
        audit_cli(sys.argv[2])
        return
    app = QApplication(sys.argv)
    app.setStyleSheet(QSS)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
