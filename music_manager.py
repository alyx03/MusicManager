# -*- coding: utf-8 -*-
"""MusicManager v1.4 — Win11 本地音乐库审计与安全清理工具
用法:
  GUI      : python music_manager.py
  P0 审计  : python music_manager.py --audit D:\\Music
"""

import os
import sys
import re
import csv
import json
import uuid
import shutil
import sqlite3
import unicodedata
import difflib
import subprocess
from collections import Counter
from datetime import datetime

import mutagen
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import (
    QFont,
    QColor,
    QPainter,
    QPainterPath,
    QPen,
    QBrush,
    QPixmap,
    QIcon,
    QLinearGradient,
    QKeySequence,
    QShortcut,
)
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
    QTableWidget,
    QTableWidgetItem,
    QAbstractItemView,
    QMessageBox,
    QProgressBar,
    QStatusBar,
    QComboBox,
    QMenu,
    QFrame,
    QSizePolicy,
)

# ───────────────────────── 路径与全局常量 ─────────────────────────
if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))

if os.path.exists(os.path.join(APP_DIR, "portable.flag")):
    DATA_DIR = APP_DIR
else:
    local_app = os.environ.get("LOCALAPPDATA", APP_DIR)
    DATA_DIR = os.path.join(local_app, "MusicManager")

os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "music_manager.db")
TRASH_ROOT = os.path.join(DATA_DIR, "Trash")
ICON_ICO_PATH = os.path.join(DATA_DIR, "ui_assets", "MusicManager.ico")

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

# (规则名称, 正则表达式, 默认是否启用: 1=默认启用, 0=可选预设)
PRESET_RULES: list[tuple[str, str, int]] = [
    # 默认启用的 5 条核心规则
    ("现场版", r"live|演唱会|现场", 1),
    ("DJ/Remix", r"\bdj\b|remix|混音|extended mix|加快|慢速", 1),
    ("纯音乐/伴奏", r"instrumental|伴奏|karaoke|off ?vocal", 1),
    ("翻唱", r"cover|翻唱|翻自", 1),
    ("Demo/片段", r"demo|试听|片段|preview", 1),
    # 市面常见场景可选规则（默认关闭，按需在「规则管理」勾选启用）
    ("铃声/彩铃", r"铃声|ringtone|彩铃|闹钟|提示音", 0),
    ("影视/游戏原声", r"\bost\b|主题曲|片尾曲|插曲|\bbgm\b|游戏原声|宣传曲", 0),
    ("纯人声/清唱", r"acappella|a capella|清唱|干声|人声", 0),
    ("串烧/合集", r"串烧|medley|合集|精选|全集|mixtape", 0),
    ("低码率/压缩标注", r"\b128k\b|\b64k\b|128kbps|64kbps|样片|剪辑版", 0),
    ("纯假名/日文曲名", r"[ぁ-ゔァ-ヴー]{2,}", 0),
    ("纯韩文曲名", r"[가-힣]{2,}", 0),
]

PRI = {"manual_review": 1, "rule_suspect": 2, "residue": 3, "auto_delete": 4}
CAT_NAME = {
    "auto": "自动安全",
    "rule": "规则推荐",
    "residue": "下载残留",
    "manual": "待人工审查",
}

ROLE_PATH = Qt.ItemDataRole.UserRole
ROLE_SIZE = Qt.ItemDataRole.UserRole + 1
ROLE_IS_GROUP = Qt.ItemDataRole.UserRole + 2


# ───────────────────────── 应用图标与复选框资源生成 ─────────────────────────
def render_app_pixmap(size: int) -> QPixmap:
    """绘制高辨识度 MusicManager 应用徽章（渐变圆角底 + 音符 + 扫描弧）"""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    s = float(size)
    pad = s * 0.06
    radius = s * 0.22

    grad = QLinearGradient(0, 0, s, s)
    grad.setColorAt(0.0, QColor("#2575FC"))
    grad.setColorAt(1.0, QColor("#13547A"))

    bg_path = QPainterPath()
    bg_path.addRoundedRect(pad, pad, s - 2 * pad, s - 2 * pad, radius, radius)
    p.fillPath(bg_path, QBrush(grad))

    # 外圈细边框
    p.setPen(QPen(QColor(255, 255, 255, 65), max(1.0, s * 0.02)))
    p.drawPath(bg_path)

    # 左侧/中心音符主体
    pen_w = max(1.8, s * 0.065)
    note_pen = QPen(QColor("#FFFFFF"), pen_w)
    note_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    note_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(note_pen)
    p.setBrush(QBrush(QColor("#FFFFFF")))

    stem_x = s * 0.56
    top_y = s * 0.24
    bot_y = s * 0.64
    p.drawLine(stem_x, top_y, stem_x, bot_y)

    # 音符横梁
    beam_path = QPainterPath()
    beam_path.moveTo(stem_x, top_y)
    beam_path.lineTo(s * 0.74, top_y + s * 0.06)
    beam_path.lineTo(s * 0.74, top_y + s * 0.16)
    beam_path.lineTo(stem_x, top_y + s * 0.10)
    beam_path.closeSubpath()
    p.fillPath(beam_path, QBrush(QColor("#FFFFFF")))

    # 音符符头（椭圆）
    rx = s * 0.125
    ry = s * 0.09
    p.drawEllipse(stem_x - rx * 1.45, bot_y - ry * 0.6, rx * 2, ry * 2)

    # 右下角翡翠绿审计对勾徽标
    badge_r = s * 0.19
    badge_cx = s * 0.74
    badge_cy = s * 0.74
    p.setPen(QPen(QColor("#FFFFFF"), max(1.5, s * 0.03)))
    p.setBrush(QBrush(QColor("#1E8E3E")))
    p.drawEllipse(badge_cx - badge_r, badge_cy - badge_r, badge_r * 2, badge_r * 2)

    chk_pen = QPen(QColor("#FFFFFF"), max(1.6, s * 0.055))
    chk_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    chk_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(chk_pen)
    p.drawLine(
        badge_cx - badge_r * 0.45,
        badge_cy,
        badge_cx - badge_r * 0.08,
        badge_cy + badge_r * 0.38,
    )
    p.drawLine(
        badge_cx - badge_r * 0.08,
        badge_cy + badge_r * 0.38,
        badge_cx + badge_r * 0.48,
        badge_cy - badge_r * 0.35,
    )

    p.end()
    return pm


def ensure_app_icon() -> QIcon:
    """生成多尺寸 .ico 文件并返回应用级 QIcon"""
    os.makedirs(os.path.dirname(ICON_ICO_PATH), exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    icon = QIcon()
    for sz in sizes:
        icon.addPixmap(render_app_pixmap(sz))

    # 优先用 Pillow 写入标准多分辨率 ICO（若已安装）；否则退回 Qt 保存
    try:
        from PIL import Image

        pil_imgs = []
        for sz in sizes:
            tmp_png = os.path.join(os.path.dirname(ICON_ICO_PATH), f"_tmp_{sz}.png")
            render_app_pixmap(sz).save(tmp_png, "PNG")
            pil_imgs.append(Image.open(tmp_png).convert("RGBA"))
        pil_imgs[-1].save(
            ICON_ICO_PATH,
            format="ICO",
            sizes=[(im.width, im.height) for im in pil_imgs],
        )
        for im in pil_imgs:
            im.close()
        for sz in sizes:
            tmp_png = os.path.join(os.path.dirname(ICON_ICO_PATH), f"_tmp_{sz}.png")
            if os.path.exists(tmp_png):
                os.remove(tmp_png)
    except Exception:
        render_app_pixmap(256).save(ICON_ICO_PATH, "ICO")

    return icon


def make_checkbox_icons(out_dir: str) -> dict[str, str]:
    icon_dir = os.path.join(out_dir, "ui_assets")
    os.makedirs(icon_dir, exist_ok=True)
    paths = {}

    def render(name: str, state: str):
        pm = QPixmap(18, 18)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = pm.rect().adjusted(2, 2, -2, -2).toRectF()
        if state == "unchecked":
            p.setPen(QPen(QColor("#80868B"), 1.6))
            p.setBrush(QBrush(QColor("#FFFFFF")))
            p.drawRect(rect)
        elif state == "checked":
            p.setPen(QPen(QColor("#1A73E8"), 1.6))
            p.setBrush(QBrush(QColor("#1A73E8")))
            p.drawRect(rect)
            pen = QPen(QColor("#FFFFFF"), 2.2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawLine(4, 9, 8, 13)
            p.drawLine(8, 13, 14, 5)
        elif state == "indeterminate":
            p.setPen(QPen(QColor("#1A73E8"), 1.6))
            p.setBrush(QBrush(QColor("#1A73E8")))
            p.drawRect(rect)
            pen = QPen(QColor("#FFFFFF"), 2.2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(5, 9, 13, 9)
        p.end()
        fp = os.path.join(icon_dir, f"{name}.png")
        pm.save(fp, "PNG")
        paths[name] = fp.replace("\\", "/")

    render("cb_unchecked", "unchecked")
    render("cb_checked", "checked")
    render("cb_indeterminate", "indeterminate")
    return paths


# ───────────────────────── 数据库层 ─────────────────────────
def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def sync_preset_rules(conn: sqlite3.Connection, overwrite_existing: bool = False):
    """同步预设规则库：首次初始化写入全部预设；恢复默认时按需重置"""
    if overwrite_existing:
        conn.execute("DELETE FROM rules")
        conn.executemany(
            "INSERT INTO rules(name,pattern,enabled) VALUES(?,?,?)",
            [(n, p, en) for n, p, en in PRESET_RULES],
        )
        return

    existing_names = {r[0] for r in conn.execute("SELECT name FROM rules").fetchall()}
    missing = [(n, p, en) for n, p, en in PRESET_RULES if n not in existing_names]
    if missing:
        conn.executemany(
            "INSERT INTO rules(name,pattern,enabled) VALUES(?,?,?)", missing
        )


def init_db():
    conn = db()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS files(
      id INTEGER PRIMARY KEY, path TEXT UNIQUE, dir TEXT, basename TEXT,
      stem TEXT, ext TEXT, title TEXT, artist TEXT, album TEXT,
      duration REAL, bitrate INTEGER, size INTEGER, mtime REAL,
      fingerprint TEXT, status TEXT DEFAULT 'keep', match_reason TEXT DEFAULT '');
    CREATE INDEX IF NOT EXISTS idx_files_status ON files(status);
    CREATE INDEX IF NOT EXISTS idx_files_dir_stem ON files(dir, stem);
    CREATE TABLE IF NOT EXISTS operations(
      id INTEGER PRIMARY KEY, batch_id TEXT, file_path TEXT,
      size INTEGER, action TEXT, ts DATETIME DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS rules(
      id INTEGER PRIMARY KEY, name TEXT, pattern TEXT, enabled INTEGER DEFAULT 1);
    """)
    sync_preset_rules(conn, overwrite_existing=False)
    conn.commit()
    conn.close()


def parse_filename(name: str) -> tuple[str, str]:
    stem = os.path.splitext(name)[0]
    m = re.match(r"^(.+?)\s*[-–—]\s*(.+)$", stem)
    return (m.group(1).strip(), m.group(2).strip()) if m else ("", stem)


def norm(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s).lower()
    prev = None
    while prev != s:
        prev = s
        s = re.sub(r"[\(\[\{（【][^\(\[\{（【\)\]\}）】]*[\)\]\}）】]", " ", s)
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", s)


def read_meta(path: str) -> dict:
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
def fp_of(conn: sqlite3.Connection, f: dict) -> str | None:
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


def rank(f: dict) -> tuple[int, int, int]:
    return (EXT_RANK.get(f["ext"], 0), f["bitrate"] or 0, f["size"] or 0)


def analyze(conn: sqlite3.Connection, deep_fp: bool = False) -> dict:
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

    def mark(f: dict, status: str, reason: str):
        cur = marked.get(f["id"])
        if cur is None or PRI[status] > PRI[cur[0]]:
            marked[f["id"]] = (status, reason)

    for f in files:
        rs = []
        if f["size"] == 0:
            rs.append("0 字节空文件")
        if 0 < (f["duration"] or 0) < 30:
            rs.append("时长<30秒(疑似试听片段)")
        if RESIDUE_PAT.search(f["basename"]) or RESIDUE_PAT.search(f["title"] or ""):
            rs.append("文件名含重复下载标记")
        if rs:
            mark(f, "residue", "下载残留：" + "；".join(rs))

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

    groupsA = {}
    for f in files:
        groupsA.setdefault((f["dir"], f["stem"]), []).append(f)
    for grp in groupsA.values():
        has_valid_flac = any(
            g["ext"] == ".flac"
            and (g["size"] or 0) > 100 * 1024
            and (g["duration"] or 0) >= 30
            for g in grp
        )
        if has_valid_flac:
            for g in grp:
                if g["ext"] in LOSSY_EXTS:
                    mark(g, "auto_delete", "策略A：同目录存在同名有效 FLAC 无损版本")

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
                            f"策略C：与《{other['basename']}》声学指纹相似度 {sim:.0%}",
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


def fmt_bytes(n: int) -> str:
    if n >= 1024**3:
        return f"{n / 1024**3:.2f} GB"
    return f"{n / 1024**2:.1f} MB"


def report_text(s: dict) -> str:
    fmt = " | ".join(
        f"{k[1:].upper()} {v}" for k, v in sorted(s["fmt"].items(), key=lambda x: -x[1])
    )
    return f"""全库健康审计报告 {"─" * 32}
总文件数     {s["total"]:,} 个
总占用空间   {fmt_bytes(s["total_size"])}
格式分布     {fmt or "无"}
{"─" * 48}
[自动安全]   {s["auto"]} 个  → 可一键自动清理，预计释放 {fmt_bytes(s["auto_save"])}
[规则推荐]   {s["rule"]} 个  → 命中已启用规则特征
[下载残留]   {s["residue"]} 个  → 命中 (1)(2) / 副本 / 0字节 / <30秒片段
[待人工审查] {s["manual"]} 个  → 跨目录同曲低音质 / 指纹相似候选
{"─" * 48}
提示：删除文件默认移入程序回收站，可随时点击「撤销删除」恢复。{s["fp_note"]}"""


# ───────────────────────── 删除 / 撤销事务层 ─────────────────────────
def do_delete(items: list[tuple[str, int]], mode: str) -> tuple[str, int, list[str]]:
    batch = uuid.uuid4().hex[:10]
    bdir = os.path.join(TRASH_ROOT, batch)
    conn = db()
    if mode == "bin":
        os.makedirs(bdir, exist_ok=True)
    manifest = []
    errors = []
    success_count = 0

    for seq, (p, size) in enumerate(items):
        try:
            if not os.path.exists(p):
                errors.append(f"文件已不存在：{p}")
                continue
            if mode == "send2trash":
                from send2trash import send2trash

                send2trash(p)
            else:
                tgt = os.path.join(bdir, f"{seq:04d}__{os.path.basename(p)}")
                shutil.move(p, tgt)
                manifest.append({"orig": p, "trash": tgt})
            conn.execute("UPDATE files SET status='trashed' WHERE path=?", (p,))
            conn.execute(
                "INSERT INTO operations(batch_id,file_path,size,action) VALUES(?,?,?,'trash')",
                (batch, p, size),
            )
            success_count += 1
        except Exception as e:
            errors.append(f"{p} → {e}")

    if mode == "bin":
        if manifest:
            with open(os.path.join(bdir, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump(manifest, f, ensure_ascii=False, indent=2)
        else:
            shutil.rmtree(bdir, ignore_errors=True)

    conn.commit()
    conn.close()
    return batch, success_count, errors


def undo_last() -> tuple[bool, str]:
    conn = db()
    row = conn.execute(
        "SELECT batch_id FROM operations WHERE action='trash' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not row:
        conn.close()
        return False, "当前没有可撤销的删除批次。"
    batch = row[0]
    mpath = os.path.join(TRASH_ROOT, batch, "manifest.json")
    if os.path.exists(mpath):
        n = 0
        with open(mpath, encoding="utf-8") as f:
            entries = json.load(f)
        for it in entries:
            if not os.path.exists(it["trash"]):
                continue
            if os.path.exists(it["orig"]):
                b, e = os.path.splitext(it["orig"])
                os.rename(it["orig"], f"{b}.冲突{datetime.now():%H%M%S}{e}")
            os.makedirs(os.path.dirname(it["orig"]), exist_ok=True)
            shutil.move(it["trash"], it["orig"])
            n += 1
        shutil.rmtree(os.path.join(TRASH_ROOT, batch), ignore_errors=True)
        msg = f"已撤销批次 #{batch}，成功恢复 {n} 个文件至原路径。"
    else:
        msg = f"批次 #{batch} 已记录回滚，但文件位于 Windows 回收站中，请在桌面回收站还原后点击「重新扫描」。"

    conn.execute(
        "UPDATE files SET status='keep' WHERE path IN "
        "(SELECT file_path FROM operations WHERE batch_id=?)",
        (batch,),
    )
    conn.execute("UPDATE operations SET action='restore' WHERE batch_id=?", (batch,))
    conn.commit()
    conn.close()
    return True, msg


# ───────────────────────── 后台扫描线程 ─────────────────────────
class ScanWorker(QThread):
    progress = Signal(int, int, str)
    done = Signal(dict)

    def __init__(self, roots: list[str], deep_fp: bool = False, scan: bool = True):
        super().__init__()
        self.roots, self.deep_fp, self.scan = roots, deep_fp, scan

    def run(self):
        conn = db()
        if self.scan and self.roots:
            allf = []
            for root in self.roots:
                for dp, _, fns in os.walk(root):
                    for fn in fns:
                        if os.path.splitext(fn)[1].lower() in AUDIO_EXTS:
                            allf.append(os.path.join(dp, fn))
            n = len(allf)
            existing_paths = set()
            for i, path in enumerate(allf):
                existing_paths.add(path)
                try:
                    st = os.stat(path)
                    old = conn.execute(
                        "SELECT mtime,size FROM files WHERE path=?", (path,)
                    ).fetchone()
                    if old and abs(old[0] - st.st_mtime) < 2 and old[1] == st.st_size:
                        if i % 50 == 0 or i == n - 1:
                            self.progress.emit(i + 1, n, os.path.basename(path))
                        continue
                    base = os.path.basename(path)
                    stem = os.path.splitext(base)[0]
                    m = read_meta(path)
                    upsert(conn, path, st, m, base, stem)
                except OSError:
                    pass
                if i % 20 == 0 or i == n - 1:
                    self.progress.emit(i + 1, n, os.path.basename(path))

            for root in self.roots:
                prefix = os.path.abspath(root) + os.sep
                db_paths = [
                    r[0]
                    for r in conn.execute(
                        "SELECT path FROM files WHERE status!='trashed' AND path LIKE ?",
                        (prefix + "%",),
                    ).fetchall()
                ]
                for dp_file in db_paths:
                    if dp_file not in existing_paths and not os.path.exists(dp_file):
                        conn.execute("DELETE FROM files WHERE path=?", (dp_file,))
            conn.commit()
        stats = analyze(conn, self.deep_fp)
        conn.close()
        self.done.emit(stats)


# ───────────────────────── 对话框组件 ─────────────────────────
class ReportDialog(QDialog):
    def __init__(self, stats: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("全库健康审计报告")
        self.setMinimumSize(580, 420)
        v = QVBoxLayout(self)
        v.setSpacing(10)
        tb = QTextBrowser()
        tb.setFont(QFont("Consolas", 10))
        tb.setPlainText(report_text(stats))
        v.addWidget(tb)

        h = QHBoxLayout()
        b_csv = QPushButton("导出 CSV 完整清单")
        b_csv.setObjectName("secondaryBtn")
        b_csv.clicked.connect(self.export_csv)
        b_ok = QPushButton("开始审查")
        b_ok.clicked.connect(self.accept)
        h.addWidget(b_csv)
        h.addStretch()
        h.addWidget(b_ok)
        v.addLayout(h)

    def export_csv(self):
        fn, _ = QFileDialog.getSaveFileName(
            self, "导出健康报告 CSV", "music_audit_report.csv", "CSV (*.csv)"
        )
        if not fn:
            return
        conn = db()
        with open(fn, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(
                ["文件路径", "状态", "判定依据", "大小(字节)", "时长(秒)", "码率(bps)"]
            )
            for r in conn.execute(
                "SELECT path,status,match_reason,size,duration,bitrate "
                "FROM files WHERE status!='trashed' ORDER BY status,path"
            ):
                w.writerow(r)
        conn.close()
        QMessageBox.information(self, "导出成功", f"审计清单已导出至：\n{fn}")


class RulesDialog(QDialog):
    """规则管理对话框：支持预设场景按需勾选启用、自定义增删改、恢复默认与正则校验"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("规则引擎管理（默认保留核心 5 条，可选内置多场景预设）")
        self.resize(740, 470)
        self._all_rows: list[tuple[str, str, int]] = []

        v = QVBoxLayout(self)
        v.setSpacing(10)

        top_bar = QHBoxLayout()
        tip = QLabel(
            "勾选「启用」参与本次扫描/分析；未勾选的可选规则平时不生效，按需开启："
        )
        tip.setStyleSheet("color:#5F6368;")
        top_bar.addWidget(tip, 1)

        top_bar.addWidget(QLabel("视图筛选："))
        self.filter_cmb = QComboBox()
        self.filter_cmb.addItems(["全部规则", "仅已启用", "仅可选未启用"])
        self.filter_cmb.setMinimumWidth(135)
        self.filter_cmb.currentIndexChanged.connect(self._on_filter_changed)
        top_bar.addWidget(self.filter_cmb)
        v.addLayout(top_bar)

        self.tw = QTableWidget(0, 3)
        self.tw.setHorizontalHeaderLabels(["规则名称", "正则表达式 (Regex)", "启用"])
        self.tw.setColumnWidth(0, 165)
        self.tw.setColumnWidth(1, 455)
        self.tw.setColumnWidth(2, 65)
        self.tw.horizontalHeader().setStretchLastSection(True)
        v.addWidget(self.tw)

        h = QHBoxLayout()
        b_add = QPushButton("+ 新增规则")
        b_add.setObjectName("secondaryBtn")
        b_add.clicked.connect(lambda: self._append_table_row("", "", 1))

        b_del = QPushButton("删除选中行")
        b_del.setObjectName("secondaryBtn")
        b_del.clicked.connect(self.del_row)

        b_preset = QPushButton("补充缺失预设")
        b_preset.setObjectName("secondaryBtn")
        b_preset.setToolTip("补充尚未添加到列表的内置场景规则（不覆盖已有规则）")
        b_preset.clicked.connect(self.add_missing_presets)

        b_reset = QPushButton("恢复默认规则库")
        b_reset.setObjectName("secondaryBtn")
        b_reset.setToolTip("重置为内置预设：默认启用前 5 条，其余可选规则恢复未启用")
        b_reset.clicked.connect(self.reset_defaults)

        b_save = QPushButton("保存并重新分析")
        b_save.clicked.connect(self.save)

        h.addWidget(b_add)
        h.addWidget(b_del)
        h.addWidget(b_preset)
        h.addWidget(b_reset)
        h.addStretch()
        h.addWidget(b_save)
        v.addLayout(h)

        self.load()

    def _collect_table_rows(self) -> list[tuple[str, str, int]]:
        out = []
        for r in range(self.tw.rowCount()):
            name = (self.tw.item(r, 0).text() if self.tw.item(r, 0) else "").strip()
            pat = (self.tw.item(r, 1).text() if self.tw.item(r, 1) else "").strip()
            en = (
                1
                if self.tw.item(r, 2)
                and self.tw.item(r, 2).checkState() == Qt.CheckState.Checked
                else 0
            )
            out.append((name, pat, en))
        return out

    def _render_rows(self, rows: list[tuple[str, str, int]]):
        mode = self.filter_cmb.currentIndex()  # 0: 全部, 1: 仅启用, 2: 仅未启用
        self.tw.setRowCount(0)
        for name, pat, en in rows:
            if mode == 1 and not en:
                continue
            if mode == 2 and en:
                continue
            self._append_table_row(name, pat, en)

    def _append_table_row(self, name: str = "", pat: str = "", en: int = 1):
        r = self.tw.rowCount()
        self.tw.insertRow(r)
        self.tw.setItem(r, 0, QTableWidgetItem(name))
        self.tw.setItem(r, 1, QTableWidgetItem(pat))
        it = QTableWidgetItem()
        it.setCheckState(Qt.CheckState.Checked if en else Qt.CheckState.Unchecked)
        self.tw.setItem(r, 2, it)

    def _on_filter_changed(self):
        # 切换筛选前先暂存当前可见行的编辑，再重绘
        current_visible = self._collect_table_rows()
        mode = self.filter_cmb.currentIndex()
        merged = []
        vis_iter = iter(current_visible)
        for name, pat, en in self._all_rows:
            matched = (mode == 0) or (mode == 1 and en) or (mode == 2 and not en)
            if matched:
                try:
                    merged.append(next(vis_iter))
                except StopIteration:
                    merged.append((name, pat, en))
            else:
                merged.append((name, pat, en))
        # 追加用户在筛选视图下新加的行
        for extra in vis_iter:
            merged.append(extra)
        self._all_rows = merged
        self._render_rows(self._all_rows)

    def load(self):
        conn = db()
        rows = conn.execute(
            "SELECT name,pattern,enabled FROM rules ORDER BY id"
        ).fetchall()
        conn.close()
        self._all_rows = [(n, p, en) for n, p, en in rows]
        self._render_rows(self._all_rows)

    def del_row(self):
        for r in sorted({i.row() for i in self.tw.selectedIndexes()}, reverse=True):
            self.tw.removeRow(r)

    def add_missing_presets(self):
        cur_rows = self._collect_table_rows()
        existing = {n for n, _, _ in cur_rows if n}
        added = 0
        for n, p, en in PRESET_RULES:
            if n not in existing:
                cur_rows.append((n, p, en))
                added += 1
        if added == 0:
            QMessageBox.information(self, "已是最新", "所有内置场景规则均已在列表中。")
            return
        self._all_rows = cur_rows
        self.filter_cmb.setCurrentIndex(0)
        self._render_rows(self._all_rows)
        QMessageBox.information(
            self,
            "已补充预设",
            f"已补充 {added} 条内置场景规则（默认未启用，勾选即可使用）。",
        )

    def reset_defaults(self):
        ans = QMessageBox.question(
            self,
            "确认恢复默认规则库",
            "将重置规则列表为内置预设（前 5 条默认启用，其余可选规则默认未启用）。是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._all_rows = [(n, p, en) for n, p, en in PRESET_RULES]
        self.filter_cmb.setCurrentIndex(0)
        self._render_rows(self._all_rows)

    def save(self):
        self._on_filter_changed()
        validated = []
        for idx, (name, pat, en) in enumerate(self._all_rows):
            if not name and not pat:
                continue
            if not name or not pat:
                QMessageBox.warning(
                    self, "校验失败", f"第 {idx + 1} 行规则名称或正则表达式不能为空。"
                )
                return
            try:
                re.compile(pat)
            except re.error as e:
                QMessageBox.warning(
                    self,
                    "正则表达式语法错误",
                    f"第 {idx + 1} 行 [{name}] 正则无效：\n{e}",
                )
                return
            validated.append((name, pat, en))

        conn = db()
        conn.execute("DELETE FROM rules")
        conn.executemany(
            "INSERT INTO rules(name,pattern,enabled) VALUES(?,?,?)", validated
        )
        conn.commit()
        conn.close()
        self.accept()


# ───────────────────────── 现代桌面 UI 样式表 ─────────────────────────
def build_qss(cb_icons: dict[str, str]) -> str:
    return f"""
* {{
    font-family: 'Segoe UI', 'Microsoft YaHei UI', 'Microsoft YaHei';
    font-size: 13px;
    color: #202124;
}}
QMainWindow, QDialog {{
    background-color: #F8F9FA;
}}

/* 双行自适应操作面板 */
QFrame#actionBar {{
    background-color: #FFFFFF;
    border: 1px solid #DADCE0;
}}

/* 主按钮（品牌蓝） */
QPushButton {{
    background-color: #1A73E8;
    color: #FFFFFF;
    border: 1px solid #1A73E8;
    padding: 6px 14px;
    font-weight: 600;
}}
QPushButton:hover {{
    background-color: #1765CC;
    border-color: #1765CC;
}}
QPushButton:pressed {{
    background-color: #1557B0;
}}
QPushButton:disabled {{
    background-color: #E8EAED;
    border-color: #DADCE0;
    color: #9AA0A6;
}}

/* 次要按钮（白底描边） */
QPushButton#secondaryBtn {{
    background-color: #FFFFFF;
    color: #3C4043;
    border: 1px solid #DADCE0;
    font-weight: 500;
}}
QPushButton#secondaryBtn:hover {{
    background-color: #F1F3F4;
    border-color: #BDC1C6;
}}

/* 自动清理按钮（翡翠绿） */
QPushButton#autoCleanBtn {{
    background-color: #188038;
    color: #FFFFFF;
    border: 1px solid #188038;
    font-weight: 600;
}}
QPushButton#autoCleanBtn:hover {{
    background-color: #137333;
    border-color: #137333;
}}
QPushButton#autoCleanBtn:disabled {{
    background-color: #E8EAED;
    border-color: #DADCE0;
    color: #9AA0A6;
}}

/* 高危按钮（警戒红） */
QPushButton#dangerBtn {{
    background-color: #D93025;
    color: #FFFFFF;
    border: 1px solid #D93025;
    font-weight: 600;
}}
QPushButton#dangerBtn:hover {{
    background-color: #B31412;
    border-color: #B31412;
}}
QPushButton#dangerBtn:disabled {{
    background-color: #F1F3F4;
    border-color: #DADCE0;
    color: #9AA0A6;
}}

/* 模式选择器 */
QComboBox {{
    background-color: #FFFFFF;
    border: 1px solid #DADCE0;
    padding: 5px 10px;
    min-width: 195px;
    font-weight: 600;
}}
QComboBox#safeMode {{
    background-color: #E6F4EA;
    border: 1px solid #81C995;
    color: #137333;
}}
QComboBox#dangerMode {{
    background-color: #FCE8E6;
    border: 1px solid #F6AEA9;
    color: #C5221F;
}}

/* 输入框与过滤栏 */
QLineEdit {{
    background-color: #FFFFFF;
    border: 1px solid #DADCE0;
    padding: 6px 10px;
}}
QLineEdit:focus {{
    border: 1px solid #1A73E8;
}}

/* 树形与表格控件 */
QTreeWidget, QTableWidget, QTextBrowser {{
    background-color: #FFFFFF;
    border: 1px solid #DADCE0;
    outline: none;
}}
QTreeWidget::item {{
    padding: 5px 4px;
    border-bottom: 1px solid #F1F3F4;
}}
QTreeWidget::item:hover {{
    background-color: #F8F9FA;
}}
QTreeWidget::item:selected {{
    background-color: #E8F0FE;
    color: #1967D2;
}}
QHeaderView::section {{
    background-color: #F1F3F4;
    border: none;
    border-right: 1px solid #DADCE0;
    border-bottom: 1px solid #DADCE0;
    padding: 6px 8px;
    font-weight: 600;
    color: #3C4043;
}}

/* 自绘高对比复选框 */
QTreeWidget::indicator {{
    width: 18px;
    height: 18px;
}}
QTreeWidget::indicator:unchecked {{
    image: url({cb_icons["cb_unchecked"]});
}}
QTreeWidget::indicator:checked {{
    image: url({cb_icons["cb_checked"]});
}}
QTreeWidget::indicator:indeterminate {{
    image: url({cb_icons["cb_indeterminate"]});
}}

/* 进度条与状态栏 */
QProgressBar {{
    border: 1px solid #DADCE0;
    background-color: #FFFFFF;
    text-align: center;
    height: 18px;
    font-size: 12px;
}}
QProgressBar::chunk {{
    background-color: #1A73E8;
}}
QStatusBar {{
    background-color: #FFFFFF;
    border-top: 1px solid #DADCE0;
    color: #5F6368;
    padding: 2px 8px;
}}
QSplitter::handle {{
    background-color: #DADCE0;
    width: 1px;
}}
"""


# ───────────────────────── 主窗口 ─────────────────────────
class MainWindow(QMainWindow):
    def __init__(self, app_icon: QIcon):
        super().__init__()
        self.setWindowIcon(app_icon)
        self.setWindowTitle("MusicManager v1.4 — 本地音乐库审计与安全清理")
        self.resize(1220, 760)
        self.setMinimumSize(920, 580)
        self.roots: list[str] = []
        self.worker: ScanWorker | None = None
        self.cur_path: str | None = None

        self._build_body()
        self._build_statusbar()
        self._bind_shortcuts()
        self.refresh_cats()
        self.on_mode_changed(0)

    def _make_btn(
        self, text: str, fn, obj_name: str = "", tip: str = ""
    ) -> QPushButton:
        btn = QPushButton(text)
        if obj_name:
            btn.setObjectName(obj_name)
        if tip:
            btn.setToolTip(tip)
        btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        btn.clicked.connect(fn)
        return btn

    def _build_body(self):
        central = QWidget()
        self.setCentralWidget(central)
        v = QVBoxLayout(central)
        v.setContentsMargins(10, 10, 10, 8)
        v.setSpacing(8)

        panel = QFrame()
        panel.setObjectName("actionBar")
        pv = QVBoxLayout(panel)
        pv.setContentsMargins(10, 8, 10, 8)
        pv.setSpacing(8)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(
            self._make_btn(
                "📁 选择并扫描",
                self.pick_and_scan,
                tip="选择音乐文件夹并开始扫描",
            )
        )
        row1.addWidget(
            self._make_btn(
                "🔄 重新扫描",
                self.rescan,
                "secondaryBtn",
                "对当前已选目录进行增量扫描",
            )
        )
        row1.addWidget(
            self._make_btn(
                "⚙️ 重新分析",
                self.reanalyze,
                "secondaryBtn",
                "按最新规则重算分类，不重新读磁盘元数据",
            )
        )
        row1.addWidget(
            self._make_btn(
                "📋 规则管理",
                self.edit_rules,
                "secondaryBtn",
                "启用/停用可选场景规则或自定义正则",
            )
        )
        row1.addWidget(
            self._make_btn(
                "📊 健康报告",
                self.show_report,
                "secondaryBtn",
                "查看统计报告或导出 CSV",
            )
        )

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("🔍 搜索文件名 / 歌手 / 原因 (Ctrl+F)")
        self.search_box.setMinimumWidth(180)
        self.search_box.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.search_box.setClearButtonEnabled(True)
        self.search_box.textChanged.connect(self.rebuild_view)
        row1.addWidget(self.search_box, 1)
        pv.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(QLabel("清理目标："))

        self.mode = QComboBox()
        self.mode.addItems(
            [
                "🗑️ 程序回收站（可一键撤销）",
                "⚠️ Windows 系统回收站",
                "🛡️ 仅预览（只读不删）",
            ]
        )
        self.mode.currentIndexChanged.connect(self.on_mode_changed)
        row2.addWidget(self.mode)

        row2.addStretch(1)

        self.btn_auto_clean = self._make_btn(
            "⚡ 自动清理安全项 (0)",
            self.auto_clean_safe,
            "autoCleanBtn",
            "一键清理所有「自动安全」项，支持随时撤销",
        )
        row2.addWidget(self.btn_auto_clean)

        self.btn_exec_delete = self._make_btn(
            "🗑️ 删除勾选 (0)",
            self.delete_checked,
            "dangerBtn",
            "直接将当前勾选的文件移入所选回收站",
        )
        row2.addWidget(self.btn_exec_delete)

        self.btn_undo = self._make_btn(
            "↩️ 撤销删除",
            self.undo,
            "secondaryBtn",
            "恢复最近一次移入程序回收站的文件批次",
        )
        row2.addWidget(self.btn_undo)

        pv.addLayout(row2)
        v.addWidget(panel)

        self.mode_banner = QLabel()
        self.mode_banner.setWordWrap(True)
        v.addWidget(self.mode_banner)

        sp = QSplitter(Qt.Orientation.Horizontal)

        self.cats = QTreeWidget()
        self.cats.setHeaderLabel("审计分类导航")
        self.cats.setMinimumWidth(175)
        self.cats.setMaximumWidth(230)
        self.cats.currentItemChanged.connect(lambda *_: self.rebuild_view())

        self.table = QTreeWidget()
        self.table.setHeaderLabels(
            ["文件 / 分组", "格式", "大小", "码率", "时长", "匹配原因"]
        )
        for i, w_ in enumerate([300, 56, 80, 76, 66, 300]):
            self.table.setColumnWidth(i, w_)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.show_context_menu)
        self.table.itemChanged.connect(self.on_check)
        self.table.currentItemChanged.connect(self.on_detail)
        self.table.itemDoubleClicked.connect(self.on_double_click)

        right_panel = QFrame()
        right_panel.setStyleSheet(
            "QFrame { background:#FFFFFF; border:1px solid #DADCE0; }"
        )
        right_panel.setMinimumWidth(260)
        dv = QVBoxLayout(right_panel)
        dv.setContentsMargins(10, 10, 10, 10)
        dv.setSpacing(8)

        lbl_det = QLabel("文件详情与判定依据")
        lbl_det.setStyleSheet(
            "font-weight:700; font-size:14px; border:none; color:#202124;"
        )
        dv.addWidget(lbl_det)

        self.detail = QTextBrowser()
        self.detail.setStyleSheet("border:none; background:#F8F9FA; padding:8px;")
        self.detail.setHtml(
            "<span style='color:#5F6368;'>点击左侧列表中的任意音频查看完整元数据与判定理由。</span>"
        )
        dv.addWidget(self.detail, 1)

        btns = QHBoxLayout()
        self.b_play = self._make_btn("▶ 试听播放", self.play)
        self.b_loc = self._make_btn("📂 打开位置", self.locate, "secondaryBtn")
        btns.addWidget(self.b_play)
        btns.addWidget(self.b_loc)
        dv.addLayout(btns)

        sp.addWidget(self.cats)
        sp.addWidget(self.table)
        sp.addWidget(right_panel)
        sp.setSizes([190, 710, 320])
        v.addWidget(sp, 1)

        self.bar = QProgressBar()
        self.bar.hide()
        v.addWidget(self.bar)

    def _build_statusbar(self):
        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.lbl_checked_stat = QLabel("已勾选 0 个文件 (0.0 MB)")
        self.lbl_checked_stat.setStyleSheet(
            "font-weight:700; color:#1A73E8; padding:0 10px;"
        )
        self.status.addPermanentWidget(self.lbl_checked_stat)
        self.status.showMessage(f"就绪 | 数据目录：{DATA_DIR}")

    def _bind_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.search_box.setFocus)

    def on_mode_changed(self, idx: int):
        if idx == 2:
            self.mode.setObjectName("safeMode")
            self.mode_banner.setText(
                "🛡️ 当前为【仅预览模式】：只读查看不移动文件。如需清理请切换为程序回收站或 Windows 回收站。"
            )
            self.mode_banner.setStyleSheet(
                "background:#E6F4EA; border:1px solid #CEEAD6; color:#137333; padding:6px 10px; font-weight:500;"
            )
            self.btn_exec_delete.setEnabled(False)
            self.btn_auto_clean.setEnabled(False)
        else:
            self.mode.setObjectName("dangerMode")
            target = (
                "程序内置回收站（支持一键撤销）" if idx == 0 else "Windows 系统回收站"
            )
            self.mode_banner.setText(
                f"⚡ 当前为【直接清理模式】→ 目标：{target}。点击「自动清理安全项」或「删除勾选」立即执行。"
            )
            self.mode_banner.setStyleSheet(
                "background:#FCE8E6; border:1px solid #F6AEA9; color:#C5221F; padding:6px 10px; font-weight:600;"
            )
            self.btn_exec_delete.setEnabled(True)
            self.btn_auto_clean.setEnabled(True)
        self.mode.style().unpolish(self.mode)
        self.mode.style().polish(self.mode)

    def pick_and_scan(self):
        d = QFileDialog.getExistingDirectory(self, "选择本地音乐目录")
        if not d:
            return
        self.roots = [d]
        self._start(scan=True)

    def rescan(self):
        if not self.roots:
            return self.pick_and_scan()
        self._start(scan=True)

    def reanalyze(self):
        self._start(scan=False)

    def _start(self, scan: bool):
        self.bar.show()
        self.bar.setRange(0, 0)
        self.worker = ScanWorker(self.roots, deep_fp=False, scan=scan)
        if scan:
            self.worker.progress.connect(
                lambda i, n, name: self.status.showMessage(
                    f"正在扫描 ({i}/{n})：{name}"
                )
            )
        self.worker.done.connect(self.on_scan_done)
        self.worker.start()

    def on_scan_done(self, stats: dict):
        self.bar.hide()
        self.refresh_cats()
        self.rebuild_view()
        self.status.showMessage(
            f"审计完成：共 {stats['total']} 个文件，自动安全项 {stats['auto']} 个。"
        )
        ReportDialog(stats, self).exec()

    def quick_stats(self) -> dict:
        conn = db()
        s = analyze(conn)
        conn.close()
        return s

    def refresh_cats(self):
        conn = db()
        counts = dict(
            conn.execute(
                "SELECT status, COUNT(*) FROM files WHERE status!='trashed' GROUP BY status"
            ).fetchall()
        )
        conn.close()
        self.cats.blockSignals(True)
        self.cats.clear()
        m = {
            "auto": "auto_delete",
            "rule": "rule_suspect",
            "residue": "residue",
            "manual": "manual_review",
        }
        total = sum(counts.values())
        pending = total - counts.get("keep", 0)
        auto_cnt = counts.get("auto_delete", 0)
        self.btn_auto_clean.setText(f"⚡ 自动清理安全项 ({auto_cnt})")

        top = QTreeWidgetItem([f"全部待处理 ({pending})"])
        top.setData(0, ROLE_PATH, "all")
        self.cats.addTopLevelItem(top)
        for key, st in m.items():
            it = QTreeWidgetItem([f"{CAT_NAME[key]} ({counts.get(st, 0)})"])
            it.setData(0, ROLE_PATH, key)
            self.cats.addTopLevelItem(it)
        kp = QTreeWidgetItem([f"已保留 ({counts.get('keep', 0)})"])
        kp.setData(0, ROLE_PATH, "keep")
        self.cats.addTopLevelItem(kp)
        self.cats.setCurrentItem(top)
        self.cats.blockSignals(False)

    def _style_leaf_row(self, item: QTreeWidgetItem):
        checked = item.checkState(0) == Qt.CheckState.Checked
        bg = (
            QBrush(QColor("#E8F0FE")) if checked else QBrush(Qt.GlobalColor.transparent)
        )
        font = QFont("Segoe UI", 10)
        font.setBold(checked)
        for col in range(6):
            item.setBackground(col, bg)
            item.setFont(col, font)

    def _sync_group_state(self, group: QTreeWidgetItem):
        total = group.childCount()
        if total == 0:
            return
        checked_cnt = sum(
            1
            for i in range(total)
            if group.child(i).checkState(0) == Qt.CheckState.Checked
        )
        if checked_cnt == 0:
            group.setCheckState(0, Qt.CheckState.Unchecked)
        elif checked_cnt == total:
            group.setCheckState(0, Qt.CheckState.Checked)
        else:
            group.setCheckState(0, Qt.CheckState.PartiallyChecked)

    def rebuild_view(self):
        self.table.blockSignals(True)
        self.table.clear()
        cat = "all"
        cur = self.cats.currentItem()
        if cur:
            cat = cur.data(0, ROLE_PATH)
        kw = self.search_box.text().strip().lower()

        conn = db()
        cols = "path,dir,stem,basename,ext,artist,title,duration,bitrate,size,status,match_reason".split(
            ","
        )
        where_clause = (
            "status='keep'" if cat == "keep" else "status!='trashed' AND status!='keep'"
        )
        rows = [
            dict(zip(cols, r))
            for r in conn.execute(
                f"SELECT {','.join(cols)} FROM files WHERE {where_clause}"
            ).fetchall()
        ]

        def match_kw(f: dict) -> bool:
            if not kw:
                return True
            hay = f"{f['basename']} {f['artist']} {f['title']} {f['match_reason']}".lower()
            return kw in hay

        def leaf(f: dict, checked: bool) -> QTreeWidgetItem:
            it = QTreeWidgetItem(
                [
                    f["basename"],
                    f["ext"][1:].upper(),
                    fmt_bytes(f["size"]) if f["size"] else "-",
                    f"{f['bitrate'] // 1000} kbps" if f["bitrate"] else "-",
                    f"{int(f['duration'] // 60)}:{int(f['duration'] % 60):02d}"
                    if f["duration"]
                    else "-",
                    f["match_reason"] or "正常保留文件",
                ]
            )
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(
                0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            it.setData(0, ROLE_PATH, f["path"])
            it.setData(0, ROLE_SIZE, f["size"] or 0)
            it.setData(0, ROLE_IS_GROUP, False)
            it.setForeground(
                5, QColor("#C5221F") if f["status"] != "keep" else QColor("#137333")
            )
            self._style_leaf_row(it)
            return it

        def add_group(parent_name: str, files: list[dict], checked_flags: list[bool]):
            filtered = [(f, ck) for f, ck in zip(files, checked_flags) if match_kw(f)]
            if not filtered:
                return
            g = QTreeWidgetItem([parent_name])
            g.setFlags(
                g.flags()
                | Qt.ItemFlag.ItemIsUserCheckable
                | Qt.ItemFlag.ItemIsAutoTristate
            )
            g.setData(0, ROLE_IS_GROUP, True)
            g_font = QFont("Segoe UI", 10)
            g_font.setBold(True)
            g.setFont(0, g_font)
            g.setForeground(0, QColor("#1A73E8"))
            for f, ck in filtered:
                g.addChild(leaf(f, ck))
            self._sync_group_state(g)
            self.table.addTopLevelItem(g)

        if cat == "keep":
            keep_list = [f for f in rows if match_kw(f)]
            if keep_list:
                add_group(
                    f"已保留曲目 ({len(keep_list)})",
                    keep_list,
                    [False] * len(keep_list),
                )

        if cat in ("all", "auto"):
            gs = {}
            for f in rows:
                if f["status"] == "auto_delete":
                    gs.setdefault((f["dir"], f["stem"]), []).append(f)
            if gs:
                all_sibs = {}
                for r in conn.execute(
                    f"SELECT {','.join(cols)} FROM files WHERE status!='trashed'"
                ).fetchall():
                    d_row = dict(zip(cols, r))
                    key = (d_row["dir"], d_row["stem"])
                    if key in gs:
                        all_sibs.setdefault(key, []).append(d_row)
                for (d, stem), sib in all_sibs.items():
                    sib.sort(key=rank, reverse=True)
                    add_group(
                        f"{stem}  —  策略A：保留无损，预选有损",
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
                    by_rule.setdefault(m.group(1) if m else "其他", []).append(f)
            for name, fs in by_rule.items():
                add_group(f"规则[{name}] ({len(fs)})", fs, [False] * len(fs))

        if cat in ("all", "manual"):
            by_r = {}
            for f in rows:
                if f["status"] == "manual_review":
                    by_r.setdefault(f["match_reason"], []).append(f)
            for reason, fs in by_r.items():
                add_group(reason, fs, [False] * len(fs))

        conn.close()
        self.table.expandAll()
        self.table.blockSignals(False)
        self.update_checked_summary()

    def on_check(self, item: QTreeWidgetItem, col: int):
        if col != 0:
            return
        self.table.blockSignals(True)
        is_group = bool(item.data(0, ROLE_IS_GROUP))
        if is_group:
            st = item.checkState(0)
            if st != Qt.CheckState.PartiallyChecked:
                for i in range(item.childCount()):
                    child = item.child(i)
                    child.setCheckState(0, st)
                    self._style_leaf_row(child)
        else:
            self._style_leaf_row(item)
            parent = item.parent()
            if parent:
                self._sync_group_state(parent)
        self.table.blockSignals(False)
        self.update_checked_summary()

    def update_checked_summary(self):
        items = self.collect_checked()
        total_size = sum(sz for _, sz in items)
        self.lbl_checked_stat.setText(
            f"已勾选 {len(items)} 个文件 ({fmt_bytes(total_size)})"
        )
        self.btn_exec_delete.setText(f"🗑️ 删除勾选 ({len(items)})")

    def on_detail(self, cur: QTreeWidgetItem | None, _):
        if cur is None or cur.data(0, ROLE_IS_GROUP):
            self.cur_path = None
            self.detail.setHtml(
                "<span style='color:#5F6368;'>当前选中为分组标题，请展开并选择具体音频文件查看详情。</span>"
            )
            return
        p = cur.data(0, ROLE_PATH)
        conn = db()
        r = conn.execute(
            "SELECT path,title,artist,album,duration,bitrate,size,match_reason "
            "FROM files WHERE path=?",
            (p,),
        ).fetchone()
        conn.close()
        if r:
            path, title, artist, album, dur, bitrate, size, reason = r
            self.cur_path = path
            dur_str = f"{int(dur // 60)}:{int(dur % 60):02d}" if dur else "未知"
            br_str = f"{bitrate // 1000} kbps" if bitrate else "未知"
            reason_html = (
                f"<div style='background:#FCE8E6;border-left:3px solid #D93025;padding:6px 8px;color:#B31412;margin-top:8px;'><b>判定依据：</b>{reason}</div>"
                if reason
                else "<div style='background:#E6F4EA;border-left:3px solid #188038;padding:6px 8px;color:#137333;margin-top:8px;'><b>状态：</b>正常保留曲目</div>"
            )
            self.detail.setHtml(
                f"<div style='font-size:15px;font-weight:700;color:#202124;'>{title}</div>"
                f"<div style='color:#5F6368;margin-top:2px;'>{artist or '未知歌手'} · {album or '未知专辑'}</div>"
                f"<hr style='border:none;border-top:1px solid #DADCE0;margin:8px 0;'>"
                f"<div style='line-height:1.7;'>"
                f"<b>音频时长：</b>{dur_str}<br>"
                f"<b>音频码率：</b>{br_str}<br>"
                f"<b>文件体积：</b>{fmt_bytes(size or 0)}<br>"
                f"<b>完整路径：</b><span style='color:#5F6368;word-break:break-all;'>{path}</span>"
                f"</div>"
                f"{reason_html}"
            )

    def on_double_click(self, item: QTreeWidgetItem, _col: int):
        if not item.data(0, ROLE_IS_GROUP):
            self.cur_path = item.data(0, ROLE_PATH)
            self.play()

    def show_context_menu(self, pos):
        item = self.table.itemAt(pos)
        if not item:
            return
        menu = QMenu(self)
        if item.data(0, ROLE_IS_GROUP):
            a_all = menu.addAction("✅ 勾选本组全部")
            a_none = menu.addAction("⬜ 取消勾选本组")
            act = menu.exec(self.table.viewport().mapToGlobal(pos))
            if act == a_all:
                item.setCheckState(0, Qt.CheckState.Checked)
            elif act == a_none:
                item.setCheckState(0, Qt.CheckState.Unchecked)
        else:
            self.cur_path = item.data(0, ROLE_PATH)
            a_play = menu.addAction("▶ 调用默认播放器试听")
            a_loc = menu.addAction("📂 在资源管理器中定位")
            menu.addSeparator()
            a_toggle = menu.addAction("切换勾选状态")
            act = menu.exec(self.table.viewport().mapToGlobal(pos))
            if act == a_play:
                self.play()
            elif act == a_loc:
                self.locate()
            elif act == a_toggle:
                new_st = (
                    Qt.CheckState.Unchecked
                    if item.checkState(0) == Qt.CheckState.Checked
                    else Qt.CheckState.Checked
                )
                item.setCheckState(0, new_st)

    def play(self):
        if self.cur_path and os.path.exists(self.cur_path):
            os.startfile(self.cur_path)

    def locate(self):
        if self.cur_path and os.path.exists(self.cur_path):
            subprocess.run(["explorer", "/select,", self.cur_path])

    def collect_checked(self) -> list[tuple[str, int]]:
        items = []
        for i in range(self.table.topLevelItemCount()):
            g = self.table.topLevelItem(i)
            for j in range(g.childCount()):
                c = g.child(j)
                if c.checkState(0) == Qt.CheckState.Checked:
                    items.append((c.data(0, ROLE_PATH), c.data(0, ROLE_SIZE) or 0))
        return items

    def _current_delete_mode(self) -> str | None:
        idx = self.mode.currentIndex()
        if idx == 2:
            QMessageBox.information(
                self,
                "当前为只读预览模式",
                "请先将「清理目标」切换为程序回收站或 Windows 回收站。",
            )
            return None
        return "bin" if idx == 0 else "send2trash"

    def _run_delete_batch(
        self, items: list[tuple[str, int]], mode_key: str, action_label: str
    ):
        batch, ok_cnt, errs = do_delete(items, mode_key)
        target_name = "程序回收站" if mode_key == "bin" else "Windows 系统回收站"
        self.status.showMessage(
            f"{action_label}完成（批次 #{batch}）：已移入{target_name} {ok_cnt} 个文件，可随时点「撤销删除」。"
        )
        if errs:
            QMessageBox.warning(
                self,
                "部分文件跳过",
                f"成功处理 {ok_cnt} 个，以下 {len(errs)} 个文件未能移动：\n\n"
                + "\n".join(errs[:10]),
            )
        self.refresh_cats()
        self.rebuild_view()

    def delete_checked(self):
        mode_key = self._current_delete_mode()
        if not mode_key:
            return
        items = self.collect_checked()
        if not items:
            QMessageBox.information(self, "未勾选文件", "请先勾选需要清理的曲目。")
            return
        self._run_delete_batch(items, mode_key, "勾选清理")

    def auto_clean_safe(self):
        mode_key = self._current_delete_mode()
        if not mode_key:
            return
        conn = db()
        safe_items = [
            (r[0], r[1] or 0)
            for r in conn.execute(
                "SELECT path, size FROM files WHERE status='auto_delete'"
            ).fetchall()
        ]
        conn.close()
        if not safe_items:
            QMessageBox.information(
                self, "无自动安全项", "当前没有可自动清理的安全项。"
            )
            return
        self._run_delete_batch(safe_items, mode_key, "自动清理")

    def undo(self):
        ok, msg = undo_last()
        self.status.showMessage(msg)
        if ok:
            self.refresh_cats()
            self.rebuild_view()
        QMessageBox.information(self, "撤销操作反馈", msg)

    def edit_rules(self):
        if RulesDialog(self).exec():
            self.reanalyze()

    def show_report(self):
        ReportDialog(self.quick_stats(), self).exec()


# ───────────────────────── CLI 与程序入口 ─────────────────────────
def upsert(
    conn: sqlite3.Connection,
    path: str,
    st: os.stat_result,
    m: dict,
    base: str,
    stem: str,
):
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


def audit_cli(root: str):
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
                    print(f"  已增量索引 {n} 个变更文件…")
            except OSError:
                pass
    conn.commit()
    s = analyze(conn)
    conn.close()
    print(report_text(s))


def main():
    init_db()
    if len(sys.argv) >= 3 and sys.argv[1] == "--audit":
        audit_cli(sys.argv[2])
        return
    app = QApplication(sys.argv)
    app_icon = ensure_app_icon()
    app.setWindowIcon(app_icon)
    cb_icons = make_checkbox_icons(DATA_DIR)
    app.setStyleSheet(build_qss(cb_icons))
    win = MainWindow(app_icon)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
