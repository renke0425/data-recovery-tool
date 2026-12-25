"""Dialogs: make an image, settings, help, choose a found partition."""
from __future__ import annotations

import os
from typing import List, Optional

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                             QFormLayout, QHeaderView, QPushButton, QSpinBox, QTableWidget,
                             QTableWidgetItem, QTextBrowser, QVBoxLayout)

from .widgets import label
from ..core import devices
from ..core.models import human_size


def settings() -> QSettings:
    return QSettings("Lifeline", "数据恢复助手")


class ImageDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("给磁盘做镜像")
        lay = QVBoxLayout(self)
        lay.addWidget(label("把整块盘（含已删除数据）完整复制成一个文件，存到另一块盘上。之后扫描这个副本"
                            "而不是原盘：你的文件不会再被覆盖，快坏的盘也只需要读一次。"
                            "", wrap=True))
        lay.addWidget(label("损坏的区域会先跳过、最后重试；中途断了，再选同一个文件就能接着做。"
                            "", "muted", wrap=True))
        form = QFormLayout()
        self.src = QComboBox()
        for v in devices.list_volumes(include_disks=True):
            name = v.title + (f" ({v.letter}:)" if v.letter else f" ({v.name})")
            self.src.addItem(f"{name}  ·  {human_size(v.total)}  ·  {v.kind}", v)
        self.dest = QPushButton("选择保存位置…")
        self.dest.clicked.connect(self._pick)
        self.dest_path = ""
        form.addRow("Drive", self.src)
        form.addRow("镜像保存到", self.dest)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.ok = btns.addButton("Make image", QDialogButtonBox.ButtonRole.AcceptRole)
        self.ok.setEnabled(False)
        btns.accepted.connect(self._accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self.resize(600, 240)

    def _pick(self):
        v = self.src.currentData()
        name = f"{(v.letter or v.name) if v else 'drive'} image.img".replace("/", "_")
        path, _ = QFileDialog.getSaveFileName(self, "镜像另存为", os.path.join(os.path.expanduser("~"), name),
                                              "磁盘镜像 (*.img)",
                                              options=QFileDialog.Option.DontConfirmOverwrite)
        if path:
            self.dest_path = path
            self.dest.setText(path)
            self.ok.setEnabled(True)

    def _accept(self):
        v = self.src.currentData()
        if v and devices.same_device(v.path, self.dest_path):
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "请换一块盘",
                                "镜像要存到另一块盘，不能存在正在复制的这块上。")
            return
        self.accept()


class SettingsDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("设置")
        s = settings()
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.theme = QComboBox()
        for t, v in (("跟随系统", "system"), ("浅色", "light"), ("深色", "dark")):
            self.theme.addItem(t, v)
        self.theme.setCurrentIndex(max(0, self.theme.findData(s.value("theme", "system"))))
        from .pages import workers_combo
        self.workers = workers_combo(int(s.value("workers", 0)))
        self.verify = QCheckBox("恢复后检查每个文件")
        self.verify.setChecked(s.value("verify", True, type=bool))
        self.rec_workers = QSpinBox()
        self.rec_workers.setRange(1, 16)
        self.rec_workers.setValue(int(s.value("recover_workers", 4)))
        form.addRow("外观", self.theme)
        form.addRow("扫描线程数", self.workers)
        form.addRow("同时复制文件数", self.rec_workers)
        form.addRow("", self.verify)
        lay.addLayout(form)
        lay.addWidget(label("自动模式在固态盘和镜像文件上会用满所有核心，机械硬盘上会少用几个，"
                            "因为并行读取反而更慢。", "muted", wrap=True))
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._save)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self.resize(460, 220)

    def _save(self):
        s = settings()
        s.setValue("theme", self.theme.currentData())
        s.setValue("workers", self.workers.currentData())
        s.setValue("verify", self.verify.isChecked())
        s.setValue("recover_workers", self.rec_workers.value())
        self.accept()


HELP_HTML = """
<h2>把文件找回来</h2>
<ol>
<li><b>先停止使用</b>文件所在的那块盘。每存一个新文件，都可能盖掉还没恢复的数据。</li>
<li><b>选择遇到的情况</b>和对应的盘，我们会自动帮你挑合适的扫描方式。</li>
<li><b>勾选</b>你要的文件。可以用搜索框、类型列表和缩略图来找。</li>
<li><b>恢复到另一块盘</b>，比如 U 盘或移动硬盘。</li>
</ol>

<h3>成功率是什么意思？</h3>
<p><b style="color:#2E7A4C">很好</b>：它占的空间还没被复用，应该能完整恢复。<br>
<b style="color:#2E7A4C">较好</b>：按内容找到，结构检查也通过。<br>
<b style="color:#B9821B">较差</b>：部分空间已被别的数据占用，可能有损坏。<br>
<b style="color:#B0392C">基本无望</b>：空间已被其他文件占满，默认隐藏，需要时再显示。</p>

<h3>快速、深度和智能扫描</h3>
<p><b>快速扫描</b>读取磁盘的文件记录（NTFS、FAT32、exFAT），文件名、文件夹和日期都能保留。<b>深度扫描</b>逐个扇区搜索已知文件类型，格式化之后、任何文件系统都能用，但文件名会丢失，碎片文件可能恢复损坏。<b>智能扫描</b>两种都做，先快后深。</p>

<h3>文件能列出来但打开是空的、或者全是零</h3>
<p>这通常是开了 TRIM 的固态盘，盘自己把已删除的区块擦掉了。任何软件都救不回来。</p>

<h3>磁盘有异响、特别慢、或者一直报错</h3>
<p>先用<b>给磁盘做个镜像</b>，再扫描镜像。这样磁盘只会被读一遍，坏区会跳过并在最后重试，中途断了还能接着做。</p>

<h3>搜索技巧</h3>
<p><code>*.docx</code>、<code>holiday 2023</code>、<code>ext:jpg,png</code>、<code>type:photos</code>、
<code>size:&gt;5mb</code>、<code>modified:2024</code>、<code>in:Documents</code>、<code>-backup</code>、
<code>"exact phrase"</code>。</p>

<h3>键盘快捷键</h3>
<p><b>Ctrl+F</b> 搜索 · <b>空格</b> 勾选/取消 · <b>Ctrl+R</b> 恢复勾选的文件 ·
<b>Ctrl+S</b> 保存扫描 · <b>Ctrl+O</b> 打开磁盘镜像 · <b>F1</b> 帮助</p>

<h3>管理员权限</h3>
<p>所有操作系统上，直接读磁盘都需要管理员权限。我们依然只读：绝不往被扫描的盘里写东西，也不会把文件恢复到它上面。</p>
"""


ABOUT_HTML = """
<h2>数据恢复工具（纯免费中文版）</h2>
<p style="color:#6B7478">一个不收费、不弹广告、不设会员的数据恢复软件。</p>

<h3>作者的话</h3>
<p>数据无价。我做这个软件，是因为自己也被"恢复数据要收几百块"坑过——
明明文件就在盘上，却因为一个付费墙拿不出来。</p>
<p>所以它<b>完全免费</b>：没有会员、没有试用额度、没有"扫描免费导出收费"。
它基于开源项目 LifeLine，加上我自己的引擎扩展和中文界面，
由 <b>YG</b> 与 <b>DeepSeek AI 编程助手</b> 一起做出来。</p>
<p>如果你用它找回了重要的东西，请记住：<b>以后先备份</b>。
也请把它分享给需要的人。</p>

<h3>免责说明</h3>
<p>数据恢复<b>不保证 100% 找回</b>。文件能否恢复取决于它是否已被覆盖：
<ul>
<li>恢复前请<b>停止往源盘写任何东西</b></li>
<li>恢复目标请选<b>另一块盘</b>，不要存回源盘</li>
<li>坏盘建议先做<b>镜像备份</b>再操作</li>
</ul>
本软件按"现状"提供，不对恢复结果承担任何责任。</p>

<h3>致谢（开源基础）</h3>
<p>
· <b>LifeLine</b>（Ojas Gupta，MIT License）—— 恢复引擎基础<br>
· <b>Python / PyQt6</b> —— 运行环境与界面<br>
· <b>Pillow / ffmpeg</b> —— 图片与视频预览解码<br>
· <b>The Sleuth Kit / TestDisk</b> —— 文件系统解析思路参考
</p>
<p style="color:#6B7478">本软件纯免费，欢迎分享。如果它帮到了你，把它传给下一个需要的人就好。</p>
""" 


class AboutDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("关于 / 免责 / 致谢")
        lay = QVBoxLayout(self)
        tb = QTextBrowser()
        tb.setOpenExternalLinks(True)
        tb.setHtml(ABOUT_HTML)
        lay.addWidget(tb)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btns.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self.resize(660, 680)


class HelpDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("帮助")
        lay = QVBoxLayout(self)
        tb = QTextBrowser()
        tb.setOpenExternalLinks(True)
        tb.setHtml(HELP_HTML)
        lay.addWidget(tb)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btns.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self.resize(640, 640)


class PartitionsDialog(QDialog):
    """Pick one of the partitions found on a disk."""

    def __init__(self, parent, parts: List, found_count: int):
        super().__init__(parent)
        self.setWindowTitle("Partitions on this disk")
        lay = QVBoxLayout(self)
        if found_count:
            what = "a partition that isn't" if found_count == 1 else f"{found_count} partitions that aren't"
            lay.addWidget(label(f"数据恢复工具在分区表里找到了 {what}。"
                                "Pick one to scan. Lost partitions usually still have their files.", wrap=True))
        else:
            lay.addWidget(label("No lost partitions turned up. These are the partitions the disk lists. "
                                "You can also deep scan the whole disk.", wrap=True))
        self.table = QTableWidget(len(parts), 5)
        self.table.setHorizontalHeaderLabels(["名称", "File system", "大小", "Starts at", "Status"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.parts = parts
        for r, p in enumerate(parts):
            vals = [p.label or p.description or "(no name)", p.fs or "Unknown", human_size(p.length),
                    human_size(p.offset), "Lost" if p.origin == "已找到" else f"Listed ({p.origin})"]
            for c, v in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(v))
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        lost = [i for i, p in enumerate(parts) if p.origin == "已找到"]
        self.table.selectRow(lost[0] if lost else 0)
        self.table.doubleClicked.connect(self.accept)
        lay.addWidget(self.table)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.whole = btns.addButton("Deep scan the whole disk", QDialogButtonBox.ButtonRole.ActionRole)
        ok = btns.addButton("Scan this partition", QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setDefault(True)
        self.choice: Optional[object] = None
        self.whole_disk = False
        self.whole.clicked.connect(self._whole)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self.resize(720, 360)

    def _whole(self):
        self.whole_disk = True
        self.accept()

    def selected(self):
        rows = self.table.selectionModel().selectedRows()
        return self.parts[rows[0].row()] if rows else None
