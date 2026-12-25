"""The guided pages: what happened, choose a drive, scan options, scanning, recovery done."""
from __future__ import annotations

import os
import time
from typing import Dict

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                             QMessageBox, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from . import theme
from .widgets import (Collapsible, DiskMap, DriveRow, Notice, OptionCard, ScenarioCard, StatTile,
                      clear_layout, help_button, label, scroll_page)
from ..core import devices
from ..core.carver import SIGNATURES
from ..core.models import category_for, human_size

# --------------------------------------------------------------------------- scenarios
SCENARIOS = [
    ("deleted", "🗑", "我不小心删除了文件或文件夹",
     "包括 Shift+Delete、清空回收站，或者被软件删掉的文件。",
     "我们会先按原来的文件名和文件夹找，再按内容搜。"),
    ("formatted", "💾", "磁盘或存储卡被格式化了，或者现在提示需要格式化",
     "适用于显示成 RAW、打开是空的、或者根本读不出来的 U 盘、SD 卡和磁盘。",
     "我们会扫完整块盘，把照片、文档、视频这些都找出来。"),
    ("partition", "🧩", "整个分区或盘符不见了",
     "我们会在磁盘里搜索丢失的分区，找到后可以像普通磁盘一样浏览。", ""),
    ("trash", "♻", "先去回收站看看",
     "很快。回收站里的文件是完整的，还保留原来的位置。", ""),
]


class StartPage(QWidget):
    chosen = pyqtSignal(str)
    openImage = pyqtSignal()
    openSession = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        body, lay = scroll_page()
        outer.addWidget(body)
        lay.addWidget(label("你遇到了什么情况？", "pageTitle"))
        lay.addWidget(label("选最接近的一项，我们会自动帮你挑合适的扫描方式，"
                            "之后也可以随时改。", "pageLead", wrap=True))
        lay.addSpacing(6)
        grid = QGridLayout()
        grid.setSpacing(12)
        self.cards: Dict[str, ScenarioCard] = {}
        for i, (key, glyph, title, text, hint) in enumerate(SCENARIOS):
            card = ScenarioCard(glyph, title, text, hint)
            card.clicked.connect(lambda k=key: self.chosen.emit(k))
            grid.addWidget(card, i // 2, i % 2)
            self.cards[key] = card
        lay.addLayout(grid)
        lay.addSpacing(8)
        more = QHBoxLayout()
        img = QPushButton("打开磁盘镜像…")
        img.setToolTip("扫描 .img/.dd/.raw/.iso 格式的磁盘副本，也支持整盘镜像。")
        img.clicked.connect(self.openImage)
        ses = QPushButton("打开已保存的扫描…")
        ses.setToolTip("接着上次的进度继续，不用重新扫。")
        ses.clicked.connect(self.openSession)
        more.addWidget(img)
        more.addWidget(ses)
        more.addStretch(1)
        lay.addLayout(more)
        lay.addSpacing(8)
        lay.addWidget(Notice(
            "第一步：先别再往这块盘里写东西",
            "新写入的文件可能会盖掉还没恢复的数据。在恢复出来之前，"
            "别往这块盘里下载、安装或保存任何东西。恢复时也请存到另一块盘"
            "或者 U 盘上。", kind="info"))
        lay.addStretch(1)


# --------------------------------------------------------------------------- drives
class DrivePage(QWidget):
    chosen = pyqtSignal(object)        # VolumeInfo
    openImage = pyqtSignal()
    makeImage = pyqtSignal()
    restartAdmin = pyqtSignal()
    back = pyqtSignal()

    TITLES = {
        "deleted": ("文件原来在哪个盘？", "选文件或文件夹原来所在的那个盘。我们只会读取，不会写入。"),
        "formatted": ("哪块盘被格式化了？", "选择那块磁盘或存储卡。我们只会读取，不会写入。"),
        "partition": ("哪块磁盘丢了分区？", "请选择整块磁盘。我们会在里面搜索那些"
                                                      "已经不在列表里的分区。"),
    }

    def __init__(self):
        super().__init__()
        self.setObjectName("page")
        self.scenario = "deleted"
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        body, lay = scroll_page()
        outer.addWidget(body)
        self.title = label("", "pageTitle")
        self.lead = label("", "pageLead", wrap=True)
        lay.addWidget(self.title)
        lay.addWidget(self.lead)
        self.notices = QVBoxLayout()
        lay.addLayout(self.notices)
        self.list = QVBoxLayout()
        self.list.setSpacing(8)
        lay.addLayout(self.list)
        opts = QHBoxLayout()
        self.show_disks = QCheckBox("显示整块磁盘")
        self.show_disks.setToolTip("显示整块物理磁盘，用来找丢失的分区，或者做全盘扫描。")
        self.show_disks.toggled.connect(self.refresh)
        opts.addWidget(self.show_disks)
        opts.addStretch(1)
        lay.addLayout(opts)
        more = QHBoxLayout()
        back = QPushButton("返回")
        back.clicked.connect(self.back)
        img = QPushButton("打开磁盘镜像…")
        img.clicked.connect(self.openImage)
        mk = QPushButton("给磁盘做个镜像…")
        mk.setToolTip("先把快要坏的、或者很重要的盘完整复制成文件，再安全地扫描副本。")
        mk.clicked.connect(self.makeImage)
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self.refresh)
        more.addWidget(back)
        more.addStretch(1)
        more.addWidget(img)
        more.addWidget(mk)
        more.addWidget(refresh)
        lay.addSpacing(4)
        lay.addLayout(more)
        lay.addStretch(1)

    def set_scenario(self, scenario: str):
        self.scenario = scenario
        t, l = self.TITLES.get(scenario, self.TITLES["deleted"])
        self.title.setText(t)
        self.lead.setText(l)
        self.show_disks.blockSignals(True)
        self.show_disks.setChecked(scenario == "partition")
        self.show_disks.blockSignals(False)
        self.refresh()

    def refresh(self):
        clear_layout(self.list)
        clear_layout(self.notices)
        disks_only = self.scenario == "partition"
        vols = devices.list_volumes(include_disks=self.show_disks.isChecked())
        if disks_only and self.show_disks.isChecked():
            vols = [v for v in vols if v.is_disk] + [v for v in vols if not v.is_disk]
        if devices.needs_admin(vols):
            btn = QPushButton("以管理员身份重新启动")
            btn.clicked.connect(self.restartAdmin)
            self.notices.addWidget(Notice(
                "需要管理员权限",
                "直接读取磁盘需要管理员权限。我们依然不会向它写入任何东西。"
                "你也可以在没有管理员权限时打开磁盘镜像。", action=btn))
        if not vols:
            self.list.addWidget(label("没有找到磁盘。你仍然可以打开一个磁盘镜像。", "muted", wrap=True))
        shown_disk_header = False
        for v in vols:
            if v.is_disk and not shown_disk_header:
                self.list.addSpacing(6)
                self.list.addWidget(label("整块磁盘", "sectionTitle"))
                shown_disk_header = True
            recommended = (self.scenario == "formatted" and v.removable and not v.is_disk) or \
                          (disks_only and v.is_disk and not v.is_system)
            row = DriveRow(v, recommended=recommended)
            row.clicked.connect(lambda v=v: self.chosen.emit(v))
            self.list.addWidget(row)


# --------------------------------------------------------------------------- setup
def workers_combo(current: int = 0) -> QComboBox:
    from ..core.parallel import cpu_workers
    cb = QComboBox()
    cb.addItem("自动", 0)
    n = cpu_workers()
    for k in sorted({1, 2, 4, 8, 16, n}):
        if k <= n:
            cb.addItem(f"{k}（全部核心）" if k == n else str(k), k)
    cb.setCurrentIndex(max(0, cb.findData(current)))
    return cb


_SIG_CATEGORY = {"jpg": "图片", "png": "图片", "gif": "图片", "bmp": "图片", "tif": "图片",
                 "psd": "图片", "pdf": "文档", "zip": "文档", "ole": "文档", "7z": "压缩包",
                 "rar": "压缩包", "mp4": "视频", "mkv": "视频", "asf": "视频", "riff": "视频",
                 "mp3": "音频", "ogg": "音频", "flac": "音频", "sqlite": "代码与数据", "exe": "代码与数据"}


def sig_category(sig) -> str:
    return _SIG_CATEGORY.get(sig.key) or getattr(sig, "category", None) or category_for(sig.key)


class SetupPage(QWidget):
    start = pyqtSignal(dict)       # options
    back = pyqtSignal()
    partitionChanged = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.setObjectName("page")
        self.session = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        body, lay = scroll_page()
        outer.addWidget(body)

        self.title = label("", "pageTitle")
        self.lead = label("", "pageLead", wrap=True)
        lay.addWidget(self.title)
        lay.addWidget(self.lead)
        prow = QHBoxLayout()
        self.part_label = label("分区：", "sectionTitle")
        self.part_combo = QComboBox()
        self.part_combo.setMinimumWidth(380)
        self.part_combo.activated.connect(self._part_changed)
        prow.addWidget(self.part_label)
        prow.addWidget(self.part_combo)
        prow.addStretch(1)
        lay.addLayout(prow)
        self.notice_box = QVBoxLayout()
        lay.addLayout(self.notice_box)

        cards = QHBoxLayout()
        cards.setSpacing(12)
        self.cards = {
            "smart": OptionCard("智能扫描", "先快速扫出文件名和目录，再自动用全引擎深挖补漏。",
                                "大多数情况选这个最好。先出结果，再补全。", tag="推荐"),
            "quick": OptionCard("快速扫描", "只读磁盘上还活着的文件记录（目录项），能拿多少算多少。",
                                "秒级完成。适合刚删除、文件系统还完好。"),
            "deep": OptionCard("深度扫描", "全引擎：重建被覆盖的目录项 + 逐个扇区找文件魔数，最全。",
                               "最慢但最彻底。格式化过、目录被覆盖也能挖出 txt/bat/py 这类"
                               "没有文件头的文件。"),
            "partitions": OptionCard("搜索丢失的分区", "在磁盘里搜索被删除、或者"
                                     "已经不在列表里的分区。", "找到之后，可以只扫描你需要的那个。"),
            "brute": OptionCard("暴力保全", "深度扫描 + 扫到一个就立刻导出，不分类、不预览。",
                                "适合卡快坏的紧急情况。可能导出半截文件，但能抢在卡彻底坏掉前"
                                "把数据捞出来。"),
        }
        for key, card in self.cards.items():
            card.clicked.connect(lambda k=key: self.select(k))
            cards.addWidget(card)
        lay.addLayout(cards)

        adv = QWidget()
        al = QVBoxLayout(adv)
        al.setContentsMargins(0, 4, 0, 0)
        al.setSpacing(8)
        trow = QHBoxLayout()
        trow.addWidget(label("要搜索的文件类型（深度扫描）", "sectionTitle"))
        trow.addWidget(help_button("深度扫描靠文件内部结构来识别。勾选得越少，"
                                   "速度会快一点，结果也不会那么杂。"))
        trow.addStretch(1)
        all_btn = QPushButton("All")
        none_btn = QPushButton("无")
        all_btn.clicked.connect(lambda: [c.setChecked(True) for c in self.type_checks.values()])
        none_btn.clicked.connect(lambda: [c.setChecked(False) for c in self.type_checks.values()])
        trow.addWidget(all_btn)
        trow.addWidget(none_btn)
        al.addLayout(trow)
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(4)
        self.type_checks: Dict[str, QCheckBox] = {}
        groups: Dict[str, list] = {}
        for sig in SIGNATURES:
            groups.setdefault(sig_category(sig), []).append(sig)
        col = 0
        for cat in ("图片", "文档", "视频", "音频", "压缩包", "代码与数据", "其他"):
            if cat not in groups:
                continue
            box = QVBoxLayout()
            box.setSpacing(3)
            box.addWidget(label(cat, "muted"))
            for sig in groups[cat]:
                cb = QCheckBox(sig.label.replace("&", "&&"))
                cb.setChecked(True)
                self.type_checks[sig.key] = cb
                box.addWidget(cb)
            box.addStretch(1)
            grid.addLayout(box, col // 3, col % 3)
            col += 1
        al.addLayout(grid)
        al.addSpacing(6)
        self.free_only = QCheckBox("深度扫描只扫剩余空间（更快，跳过还在的文件）")
        self.free_only.setChecked(True)
        self.include_existing = QCheckBox("同时列出还在的文件（对受损或丢失的分区有用）")
        al.addWidget(self.free_only)
        al.addWidget(self.include_existing)
        self.lenient = QCheckBox("宽容模式：结构不完整的文件也列出来（找回更多，但可能有坏文件）")
        self.lenient.setToolTip("深度扫描时，文件头命中但结构解不出来的也会保留，标记为「可能损坏」。")
        al.addWidget(self.lenient)
        al.addSpacing(6)
        frow = QHBoxLayout()
        frow.addWidget(label("只在某个文件夹里找（可选）："))
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText("例如 照片/2024；留空就是全盘")
        self.folder_edit.setToolTip("填了之后，深度扫描只搜这个文件夹占用的磁盘区域，速度快很多。")
        frow.addWidget(self.folder_edit, 1)
        al.addLayout(frow)
        nrow = QHBoxLayout()
        nrow.addWidget(label("文件名包含（可选）："))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("例如 IMG_ 或 报告；留空就是全部")
        self.name_edit.setToolTip("记得名字里的一部分就填这里，结果会只留下名字匹配的文件。")
        nrow.addWidget(self.name_edit, 1)
        al.addLayout(nrow)
        wrow = QHBoxLayout()
        wrow.addWidget(label("并行线程数："))
        self.workers = workers_combo()
        self.workers.setToolTip("用几个 CPU 核心。机械硬盘上自动模式会少用几个，因为"
                                "并行读取反而更慢。")
        wrow.addWidget(self.workers)
        wrow.addStretch(1)
        al.addLayout(wrow)
        self.advanced = Collapsible("高级选项", adv)
        lay.addWidget(self.advanced)

        lay.addStretch(1)
        nav = QHBoxLayout()
        back = QPushButton("返回")
        back.clicked.connect(self.back)
        self.start_btn = QPushButton("开始扫描")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self._start)
        nav.addWidget(back)
        nav.addStretch(1)
        nav.addWidget(self.start_btn)
        lay.addLayout(nav)
        self.mode = "smart"

    def prepare(self, session, vol, scenario: str):
        self.session = session
        clear_layout(self.notice_box)
        self.title.setText(f"扫描 {session.display_name}")
        fs = session.fs_name if session.fs else "文件系统无法读取"
        lead = f"{human_size(session.size)}，{fs}。"
        if session.partition is not None:
            lead += f" 分区从磁盘 {human_size(session.partition.offset)} 处开始。"
        self.lead.setText(lead)
        self.part_combo.clear()
        parts = session.partitions
        for p in parts:
            name = f"{p.fs or '未知'} · {human_size(p.length)}"
            if getattr(p, "label", ""):
                name = f"{p.label} · " + name
            name += f"  （{getattr(p, 'description', '') or p.origin}）"
            self.part_combo.addItem(name, p)
        if session.partition is not None and parts:
            for i, p in enumerate(parts):
                if p.offset == session.partition.offset:
                    self.part_combo.setCurrentIndex(i)
        self.part_label.setVisible(len(parts) > 1)
        self.part_combo.setVisible(len(parts) > 1)

        if vol is not None and vol.media == "SSD" and vol.trim is not False:
            self.notice_box.addWidget(Notice(
                "这是一块固态盘",
                "固态盘通常会在几分钟内清掉已删除的数据（TRIM）。文件可能还能看到名字，"
                "但内容全是零。可以马上扫，恢复前先看看预览再决定。"))
        if vol is not None and vol.is_system:
            self.notice_box.addWidget(Notice(
                "这是你的系统盘",
                "系统一直在往里写东西。想提高成功率，先关掉其他程序，或者"
                "把这块盘做成镜像存到 U 盘，然后扫描镜像。", kind="info"))
        if not session.fs:
            self.notice_box.addWidget(Notice("这块盘上读不到文件名", session.fs_error or "",
                                             kind="info"))
        whole_disk = (vol is not None and vol.is_disk) or bool(parts) or session.partition is not None
        self.cards["partitions"].setVisible(whole_disk or scenario == "partition")
        self.cards["quick"].setEnabled(session.can_quick)
        self.cards["smart"].setEnabled(True)
        self.free_only.setEnabled(session.can_quick)
        self.free_only.setChecked(session.can_quick and scenario != "formatted")
        lost = session.partition is not None and getattr(session.partition, "origin", "") == "已找到"
        self.include_existing.setChecked(lost or scenario == "formatted")
        self.include_existing.setEnabled(session.can_quick)
        if scenario == "partition" and (vol is None or vol.is_disk):
            self.select("partitions")
        else:
            self.select("smart")

    def _part_changed(self, idx: int):
        p = self.part_combo.itemData(idx)
        if p is not None:
            self.partitionChanged.emit(p)

    def select(self, mode: str):
        if not self.cards[mode].isEnabled():
            return
        self.mode = mode
        for k, c in self.cards.items():
            c.set_selected(k == mode)
        self.advanced.setVisible(mode in ("smart", "deep", "quick", "brute"))
        self.start_btn.setText({"smart": "开始智能扫描", "quick": "开始快速扫描",
                                "deep": "开始深度扫描", "partitions": "搜索分区",
                                "brute": "开始暴力保全"}[mode])

    def _start(self):
        keys = [k for k, cb in self.type_checks.items() if cb.isChecked()]
        if self.mode in ("deep", "smart", "brute") and not keys:
            QMessageBox.information(self, "选择文件类型", "至少勾选一种要搜索的文件类型。")
            return
        brute = self.mode == "brute"
        self.start.emit({"mode": "deep" if brute else self.mode, "keys": keys,
                         "free_only": self.free_only.isChecked(),
                         "include_existing": self.include_existing.isChecked(),
                         "workers": self.workers.currentData() or None,
                         "folder": self.folder_edit.text().strip(),
                         "name": self.name_edit.text().strip(),
                         "brute": brute,
                         "lenient": self.lenient.isChecked()})


# --------------------------------------------------------------------------- scanning
def fmt_time(sec: float) -> str:
    if sec < 60:
        return f"{int(sec)} s"
    if sec < 3600:
        return f"{int(sec // 60)} min {int(sec % 60):02d} s"
    return f"{int(sec // 3600)} h {int(sec % 3600 // 60):02d} min"


class ScanningPage(QWidget):
    stop = pyqtSignal()
    pauseToggled = pyqtSignal(bool)

    def __init__(self):
        super().__init__()
        self.setObjectName("page")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 32, 40, 26)
        lay.setSpacing(12)
        self.title = label("正在扫描", "pageTitle")
        self.phase = label("", "pageLead", wrap=True)
        lay.addWidget(self.title)
        lay.addWidget(self.phase)
        lay.addSpacing(6)
        self.map = DiskMap()
        lay.addWidget(self.map)
        legend = QHBoxLayout()
        self._swatches = []
        for key, text in (("map_empty", "还没搜到"), ("map_done", "已搜索"), ("accent", "已找到文件")):
            sw = label("")
            sw.setFixedSize(12, 12)
            self._swatches.append((sw, key))
            legend.addWidget(sw)
            legend.addWidget(label(text, "muted"))
            legend.addSpacing(14)
        legend.addStretch(1)
        lay.addLayout(legend)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        lay.addWidget(self.bar)
        tiles = QHBoxLayout()
        tiles.setSpacing(10)
        self.t_found = StatTile("个文件")
        self.t_elapsed = StatTile("已用时间", "0 s")
        self.t_left = StatTile("预计剩余", "…")
        self.t_speed = StatTile("读取速度", "…")
        for t in (self.t_found, self.t_elapsed, self.t_left, self.t_speed):
            tiles.addWidget(t)
        lay.addLayout(tiles)
        self.tip = Notice("等待的时候", "随时可以停下来，先看看已经找到的东西。"
                          "如果只是临时要用一下这块盘，可以暂停。", kind="info")
        lay.addWidget(self.tip)
        lay.addStretch(1)
        nav = QHBoxLayout()
        nav.addStretch(1)
        self.pause_btn = QPushButton("暂停")
        self.pause_btn.setCheckable(True)
        self.pause_btn.toggled.connect(self._pause)
        self.stop_btn = QPushButton("停止并查看结果")
        self.stop_btn.clicked.connect(self.stop)
        nav.addWidget(self.pause_btn)
        nav.addWidget(self.stop_btn)
        lay.addLayout(nav)
        self._t0 = 0.0
        self._paused_at = 0.0
        self._paused_total = 0.0
        self._bytes = 0
        self.restyle()

    def restyle(self):
        for sw, key in self._swatches:
            sw.setStyleSheet(f"background: {theme.color(key)}; border-radius: 2px;")
        self.map.update()

    def begin(self, title: str, total_bytes: int, show_map: bool = True, can_pause: bool = True):
        self.title.setText(title)
        self.phase.setText("正在启动…")
        self.t_found.set("0")
        self.t_elapsed.set("0 s")
        self.t_left.set("…")
        self.t_speed.set("…")
        self.bar.setValue(0)
        self.map.reset()
        self.map.setVisible(show_map)
        self.stop_btn.setEnabled(True)
        self.pause_btn.blockSignals(True)
        self.pause_btn.setChecked(False)
        self.pause_btn.setText("暂停")
        self.pause_btn.blockSignals(False)
        self.pause_btn.setVisible(can_pause)
        self._t0 = time.monotonic()
        self._paused_total = 0.0
        self._bytes = total_bytes

    def _elapsed(self) -> float:
        now = self._paused_at if self.pause_btn.isChecked() else time.monotonic()
        return now - self._t0 - self._paused_total

    def _pause(self, on: bool):
        if on:
            self._paused_at = time.monotonic()
            self.pause_btn.setText("继续")
            self.phase.setText("已暂停。点「继续」接着扫。")
        else:
            self._paused_total += time.monotonic() - self._paused_at
            self.pause_btn.setText("暂停")
        self.pauseToggled.emit(on)

    def on_progress(self, frac: float, msg: str, track_map: bool):
        if self.pause_btn.isChecked():
            return
        self.bar.setValue(int(frac * 1000))
        self.phase.setText(msg)
        if track_map:
            self.map.fill_to(frac)
        elapsed = self._elapsed()
        self.t_elapsed.set(fmt_time(elapsed))
        if 0.01 < frac < 1.0 and elapsed > 3:
            self.t_left.set(fmt_time(elapsed * (1 - frac) / frac))
        if self._bytes and elapsed > 1:
            self.t_speed.set(f"{self._bytes * frac / elapsed / 2**20:,.0f} MB/s")

    def on_found(self, n: int):
        self.t_found.set(f"{n:,}")

    def stopping(self):
        self.stop_btn.setEnabled(False)
        self.pause_btn.setEnabled(True)
        self.phase.setText("正在停止…")


# --------------------------------------------------------------------------- recovery
class RecoverPage(QWidget):
    openFolder = pyqtSignal()
    backToResults = pyqtSignal()
    startOver = pyqtSignal()
    cancel = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("page")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 32, 40, 26)
        lay.setSpacing(12)
        self.title = label("正在恢复文件", "pageTitle")
        self.lead = label("", "pageLead", wrap=True)
        lay.addWidget(self.title)
        lay.addWidget(self.lead)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        lay.addWidget(self.bar)
        self.status = label("", "muted", wrap=True)
        lay.addWidget(self.status)
        tiles = QHBoxLayout()
        self.t_ok = StatTile("个文件已恢复")
        self.t_size = StatTile("已恢复", "0 B")
        self.t_bad = StatTile("可能已损坏")
        self.t_failed = StatTile("写入失败")
        for t in (self.t_ok, self.t_size, self.t_bad, self.t_failed):
            tiles.addWidget(t)
        self.tiles = QWidget()
        self.tiles.setLayout(tiles)
        lay.addWidget(self.tiles)
        self.problems_title = label("可以看看这些文件", "sectionTitle")
        self.problems = QListWidget()
        lay.addWidget(self.problems_title)
        lay.addWidget(self.problems, 1)
        self.result_notice = QVBoxLayout()
        lay.addLayout(self.result_notice)
        lay.addStretch(0)
        nav = QHBoxLayout()
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self.cancel)
        self.again_btn = QPushButton("重新开始")
        self.again_btn.clicked.connect(self.startOver)
        self.back_btn = QPushButton("返回结果列表")
        self.back_btn.clicked.connect(self.backToResults)
        self.open_btn = QPushButton("打开文件夹")
        self.open_btn.setObjectName("primary")
        self.open_btn.clicked.connect(self.openFolder)
        nav.addWidget(self.cancel_btn)
        nav.addWidget(self.again_btn)
        nav.addStretch(1)
        nav.addWidget(self.back_btn)
        nav.addWidget(self.open_btn)
        lay.addLayout(nav)

    def begin(self, count: int, size: int, dest: str):
        self.title.setText("正在恢复文件")
        self.lead.setText(f"正在复制 {count:,} 个文件（{human_size(size)}）到 {dest}")
        self.bar.setValue(0)
        self.bar.setVisible(True)
        self.status.setText("")
        self.tiles.setVisible(False)
        self.problems.clear()
        self.problems.setVisible(False)
        self.problems_title.setVisible(False)
        clear_layout(self.result_notice)
        self.cancel_btn.setVisible(True)
        self.cancel_btn.setEnabled(True)
        for b in (self.again_btn, self.back_btn, self.open_btn):
            b.setVisible(False)

    def on_progress(self, frac: float, msg: str):
        self.bar.setValue(int(frac * 1000))
        self.status.setText(msg)

    def finish(self, res: dict):
        self.title.setText("恢复已取消" if res.get("cancelled") else "文件已经恢复好了")
        self.lead.setText(f"保存在 {res['dest']}")
        self.bar.setVisible(False)
        self.status.setText(f"每个文件的明细报告也在那里：{os.path.basename(res['report'])}"
                            if res.get("report") else "")
        self.tiles.setVisible(True)
        self.t_ok.set(f"{res['recovered']:,}")
        self.t_size.set(human_size(res["bytes"]))
        self.t_bad.set(f"{len(res.get('damaged', [])):,}")
        self.t_failed.set(f"{len(res['failed']):,}")
        for it in res.get("damaged", []):
            QListWidgetItem(f"可能已损坏：{it.full_path}  —  {it.note or '结构检查没通过'}", self.problems)
        for path, err in res["failed"]:
            QListWidgetItem(f"没写成功：{path}  —  {err}", self.problems)
        has = self.problems.count() > 0
        self.problems.setVisible(has)
        self.problems_title.setVisible(has)
        if res.get("damaged"):
            self.result_notice.addWidget(Notice(
                "有些文件可能打不开",
                "它们的数据被部分覆盖了，或者是碎片存放、深度扫描拼不起来。"
                "不妨还是打开试试：照片和文档常常能打开一部分。", kind="warn"))
        elif res["recovered"] and not res.get("cancelled"):
            self.result_notice.addWidget(Notice("完成", "先打开几个文件确认一下是不是你要的，"
                                                "再动原来的盘。", kind="good"))
        self.cancel_btn.setVisible(False)
        for b in (self.again_btn, self.back_btn, self.open_btn):
            b.setVisible(True)
        # 恢复完成后自动打开目标文件夹
        try:
            from PyQt6.QtCore import QUrl
            from PyQt6.QtGui import QDesktopServices
            dest = res.get("dest")
            if dest and os.path.isdir(dest):
                QDesktopServices.openUrl(QUrl.fromLocalFile(dest))
        except Exception:
            pass
