"""Main window: ties the guided pages to scan sessions and background tasks."""
from __future__ import annotations

import os
import shutil
import sys
from typing import List, Optional

from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices, QGuiApplication, QIcon, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QMainWindow, QMessageBox,
                             QProgressDialog, QStackedWidget, QWidget)

from . import theme
from .dialogs import AboutDialog, HelpDialog, ImageDialog, PartitionsDialog, SettingsDialog, settings
from .pages import DrivePage, RecoverPage, ScanningPage, SetupPage, StartPage
from .results import ResultsPage
from .tasks import Task
from .widgets import StepRail, asset
from ..core import devices
from ..core.disk import DiskError, create_image, is_device_path
from ..core.models import RecoverableItem, human_size
from ..core.recovery import read_head, recover, same_drive
from ..core.session import ScanSession

SESSION_FILTER = "数据恢复扫描 (*.lifeline)"
IMAGE_FILTER = "Disk images (*.img *.dd *.raw *.bin *.iso *.001 *.ima *.vhd);;All files (*)"


def _folder_regions(items, folder: str):
    """从快速扫描结果里算出某个文件夹占用的字节范围（用于缩小深度扫描范围）。"""
    lo, hi = None, None
    f = (folder or "").lower().strip("/")
    if not f:
        return None
    for it in items:
        if f not in (it.folder or "").lower():
            continue
        for off, length in it.extents:
            if off is None or not length:
                continue
            lo = off if lo is None else min(lo, off)
            hi = off + length if hi is None else max(hi, off + length)
    if lo is None:
        return None
    m = 1024 * 1024
    return [((lo // m) * m, ((hi + m - 1) // m) * m)]


class MainWindow(QMainWindow):
    START, DRIVES, SETUP, SCANNING, RESULTS, RECOVER = range(6)
    RAIL = {START: 0, DRIVES: 1, SETUP: 2, SCANNING: 2, RESULTS: 3, RECOVER: 4}

    def __init__(self):
        super().__init__()
        self.setWindowTitle("数据恢复助手")
        self.resize(1440, 880)
        self.setMinimumSize(1060, 660)
        self.setAcceptDrops(True)
        self.session: Optional[ScanSession] = None
        self.volume: Optional[devices.VolumeInfo] = None
        self.scenario = "deleted"
        self.task: Optional[Task] = None
        self.side_tasks: List[Task] = []
        self.last_mode = "smart"
        self.last_dest = ""

        root = QWidget()
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.rail = StepRail()
        h.addWidget(self.rail)
        self.stack = QStackedWidget()
        h.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        self.rail.add_tool("打开已保存的扫描…", self.open_session_file)
        self.rail.add_tool("设置", self.show_settings)
        self.rail.add_tool("帮助（F1）", self.show_help)
        self.rail.add_tool("关于 / 致谢", self.show_about, "作者的话、免责说明、开源致谢")

        self.start = StartPage()
        self.drives = DrivePage()
        self.setup = SetupPage()
        self.scanning = ScanningPage()
        self.results = ResultsPage()
        self.recover_page = RecoverPage()
        for w in (self.start, self.drives, self.setup, self.scanning, self.results, self.recover_page):
            self.stack.addWidget(w)

        self.start.chosen.connect(self.choose_scenario)
        self.start.openImage.connect(self.open_image)
        self.start.openSession.connect(self.open_session_file)
        self.drives.chosen.connect(self.choose_volume)
        self.drives.openImage.connect(self.open_image)
        self.drives.makeImage.connect(self.make_image)
        self.drives.restartAdmin.connect(self.restart_admin)
        self.drives.back.connect(lambda: self.go(self.START))
        self.setup.start.connect(self.start_scan)
        self.setup.back.connect(self._setup_back)
        self.setup.partitionChanged.connect(self._switch_partition)
        self.scanning.stop.connect(self.stop_scan)
        self.scanning.pauseToggled.connect(self._pause)
        self.results.recoverRequested.connect(self.recover_files)
        self.results.verifyRequested.connect(self.verify_files)
        self.results.newScanRequested.connect(self.go_home)
        self.results.deepScanRequested.connect(self._deep_from_results)
        self.results.saveRequested.connect(self.save_session)
        self.recover_page.openFolder.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.last_dest)))
        self.recover_page.backToResults.connect(lambda: self.go(self.RESULTS))
        self.recover_page.startOver.connect(self.go_home)
        self.recover_page.cancel.connect(self._cancel_recover)

        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)
        QShortcut(QKeySequence("Ctrl+O"), self, activated=self.open_image)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.save_session)
        QShortcut(QKeySequence("Ctrl+R"), self, activated=lambda: self.results.recover_btn.isEnabled()
                  and self.stack.currentIndex() == self.RESULTS and self.results.recover_btn.click())
        QShortcut(QKeySequence("F1"), self, activated=self.show_help)
        try:
            QGuiApplication.styleHints().colorSchemeChanged.connect(self._system_theme_changed)
        except AttributeError:
            pass
        self.go(self.START)

    # ------------------------------------------------------------ navigation
    def go(self, idx: int):
        self.stack.setCurrentIndex(idx)
        self.rail.set_step(self.RAIL[idx])

    def go_home(self):
        if self.task and self.task.isRunning():
            return
        self._close_session()
        self.go(self.START)

    def _setup_back(self):
        if self.volume is None:
            self.go(self.START)
        else:
            self.drives.refresh()
            self.go(self.DRIVES)

    def _close_session(self):
        if self.session:
            self.session.close()
            self.session = None

    def _focus_search(self):
        if self.stack.currentIndex() == self.RESULTS:
            self.results.search.setFocus()
            self.results.search.selectAll()

    def restart_admin(self):
        if devices.relaunch_as_admin():
            QApplication.quit()
        else:
            QMessageBox.warning(self, "重启失败",
                                "系统不允许重启。\n\n" + devices.elevation_hint())

    def _workers(self) -> Optional[int]:
        n = int(settings().value("workers", 0))
        return n or None

    # ------------------------------------------------------------ sources
    def choose_scenario(self, key: str):
        self.scenario = key
        if key == "trash":
            self.scan_trash()
            return
        self.drives.set_scenario(key)
        self.go(self.DRIVES)

    def choose_volume(self, vol: devices.VolumeInfo):
        self.volume = vol
        name = vol.title + (f" ({vol.letter}:)" if vol.letter else f" ({vol.name})")
        self._open(vol.path, name, vol.media)

    def open_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open disk image", "", IMAGE_FILTER)
        if path:
            self.volume = None
            self._open(path, os.path.basename(path))

    def _open(self, path: str, name: str, media: str = "Unknown") -> bool:
        if self.task and self.task.isRunning():
            return False
        self._close_session()
        try:
            self.session = ScanSession(path, name, media=media)
        except DiskError as e:
            box = QMessageBox(QMessageBox.Icon.Warning, "打不开这块盘", str(e), parent=self)
            if not devices.is_admin() and is_device_path(path):
                restart = box.addButton("以管理员身份重新启动", QMessageBox.ButtonRole.AcceptRole)
                box.addButton(QMessageBox.StandardButton.Cancel)
                box.exec()
                if box.clickedButton() is restart:
                    self.restart_admin()
            else:
                box.exec()
            return False
        self.setup.prepare(self.session, self.volume, self.scenario)
        self.go(self.SETUP)
        return True

    def _switch_partition(self, p):
        if not self.session:
            return
        self.session.use_partition(p)
        self.setup.prepare(self.session, self.volume, self.scenario)

    def make_image(self):
        dlg = ImageDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        vol = dlg.src.currentData()
        if vol is None:
            return
        dest = dlg.dest_path
        prog = QProgressDialog("正在复制磁盘…", "停止", 0, 1000, self)
        prog.setWindowTitle("Making an image")
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(0)
        prog.setMinimumWidth(480)
        task = Task(lambda p, c, f, b: create_image(vol.path, dest, p, c), self)
        task.progress.connect(lambda fr, m: (prog.setValue(int(fr * 1000)), prog.setLabelText(m)))
        prog.canceled.connect(task.cancel)

        def finished(res):
            prog.close()
            if not res["complete"]:
                QMessageBox.information(self, "镜像已暂停", f"Copied {human_size(res['bytes'])} so far. Choose the "
                                        "稍后再选同一个文件就能接着做。")
                return
            msg = f"镜像已保存到 {dest}。"
            if res["unreadable_blocks"]:
                msg += f"\n{res['unreadable_blocks']:,} unreadable 4 KB blocks were filled with zeros."
            if QMessageBox.question(self, "镜像完成", msg + "\n\nScan the image now?") == \
                    QMessageBox.StandardButton.Yes:
                self.volume = None
                self._open(dest, os.path.basename(dest))

        task.done.connect(finished)
        task.failed.connect(lambda m: (prog.close(), QMessageBox.critical(self, "备份已停止", m)))
        self._keep(task)
        task.start()

    # ------------------------------------------------------------ scans
    def scan_trash(self):
        self._close_session()
        self.volume = None
        self.session = ScanSession(None, "the Recycle Bin")
        s = self.session
        self.last_mode = "trash"
        self._run_scan("正在检查回收站", lambda p, c, f, b: s.scan_trash(p, c), track_map=False,
                       show_map=False, total=0)

    def start_scan(self, opts: dict):
        s = self.session
        if not s:
            return
        cfg = settings()
        if not getattr(self, "_no_backup_prompt", False) and cfg.value("ask_backup", True, type=bool):
            box = QMessageBox(self)
            box.setWindowTitle("先做镜像备份吗？")
            box.setText("要先把这块盘完整备份成镜像吗？\n\n"
                        "备份后所有操作都在镜像上做，原盘只读一次。\n"
                        "坏盘、卡快坏、或者数据很重要时强烈推荐。")
            save_btn = box.addButton("保存镜像", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("跳过", QMessageBox.ButtonRole.RejectRole)
            never = QCheckBox("以后不再询问")
            box.setCheckBox(never)
            box.exec()
            if never.isChecked():
                cfg.setValue("ask_backup", False)
            if box.clickedButton() == save_btn:
                self._backup_then_scan(opts)
                return
        self._no_backup_prompt = False
        if opts.get("brute"):
            if not self._confirm_brute():
                return
            if not self._choose_brute_dir():
                return
            self._brute_timer = QTimer(self)
            self._brute_timer.timeout.connect(self._brute_export)
            self._brute_timer.start(1500)
        mode = opts["mode"]
        self.last_mode = mode
        self.q_folder = opts.get("folder", "")
        self.q_name = opts.get("name", "")
        workers = opts.get("workers") or self._workers()
        if mode == "partitions":
            self._run_scan(f"在 {s.display_name} 上搜索丢失的分区",
                           lambda p, c, f, b: s.search_partitions(p, c), track_map=True, total=s.disk.length,
                           on_done=self._partitions_found)
            return
        if mode == "quick":
            fn = lambda p, c, f, b: s.quick_scan(p, c, f, include_existing=opts["include_existing"],  # noqa: E731
                                                 workers=workers)
            title = f"快速扫描 {s.display_name}"
        elif mode == "deep":
            folder = self.q_folder
            def fn(p, c, f, b):
                regions = None
                if folder and s.fs:
                    try:
                        pre = s.quick_scan(lambda fr, m: p(fr * 0.15, "先定位文件夹…"), c, None,
                                           include_existing=True, workers=workers)
                        regions = _folder_regions(pre, folder)
                    except Exception:
                        regions = None
                lo = 0.15 if regions else 0.0
                return s.deep_scan(opts["keys"], opts["free_only"],
                                   lambda fr, m: p(lo + fr * (1 - lo), m), c, f, b, workers,
                                   regions=regions, lenient=bool(opts.get("lenient")))
            title = f"深度扫描 {s.display_name}"
        else:
            def fn(p, c, f, b):
                out = []
                if s.fs:
                    out += s.quick_scan(lambda fr, m: p(fr * 0.25, "第 1 步 / 共 2 步：" + m), c, f,
                                        include_existing=opts["include_existing"], workers=workers)
                if c():
                    return out
                lo = 0.25 if s.fs else 0.0
                out += s.deep_scan(opts["keys"], opts["free_only"] and s.fs is not None,
                                   lambda fr, m: p(lo + fr * (1 - lo), ("第 2 步 / 共 2 步：" if s.fs else "") + m),
                                   c, f, b, workers, lenient=bool(opts.get("lenient")))
                return out
            title = f"智能扫描 {s.display_name}"
        self._run_scan(title, fn, track_map=mode == "quick", total=s.size)

    def _confirm_brute(self) -> bool:
        r = QMessageBox.question(
            self, "暴力保全模式",
            "这个模式会：\n"
            "• 扫到一个文件就立刻导出到目标文件夹\n"
            "• 不分类、不建目录、不预览\n"
            "• 可能有半截文件（但能抢在卡坏掉前捞出来）\n\n"
            "适合卡快坏、时间紧的紧急情况。确定开启吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        return r == QMessageBox.StandardButton.Yes

    def _choose_brute_dir(self) -> bool:
        d = QFileDialog.getExistingDirectory(self, "选择导出文件夹（必须在另一块盘）")
        if not d:
            return False
        s = self.session
        if s and s.source_path and same_drive(s.source_path, d):
            QMessageBox.warning(self, "不能导出到源盘",
                                "这个文件夹在你要恢复的那块盘上，会覆盖还没恢复的数据。\n"
                                "请选择另一块盘或 U 盘上的文件夹。")
            return False
        self._brute_dir = d
        self._brute_seen = 0
        self._brute_count = 0
        self.recovered_ids = set()
        return True

    def _brute_export(self):
        s = self.session
        if not s or not s.reader:
            return
        new = s.items[getattr(self, "_brute_seen", 0):]
        if not new:
            return
        self._brute_seen = len(s.items)
        from ..core.recovery import iter_item_data, safe_name
        for it in new:
            try:
                name = f"{getattr(self, '_brute_count', 0):06d}_{safe_name(it.name)}"
                self._brute_count = getattr(self, "_brute_count", 0) + 1
                with open(os.path.join(self._brute_dir, name), "wb") as out:
                    for chunk in iter_item_data(s.reader, it):
                        out.write(chunk)
                self.recovered_ids.add(it.id)
            except Exception:
                pass

    def _backup_then_scan(self, opts: dict):
        s = self.session
        if not s:
            return
        dest, _ = QFileDialog.getSaveFileName(
            self, "把镜像保存在哪里（必须在另一块盘）",
            os.path.join(os.path.expanduser("~"), f"{s.display_name.replace(':', '')}.img"),
            IMAGE_FILTER)
        if not dest:
            return
        if same_drive(s.source_path, dest):
            QMessageBox.warning(self, "不能存在源盘",
                                "镜像必须存到另一块盘或 U 盘上，否则会覆盖还没恢复的数据。")
            return
        src = s.source_path

        def fn(p, c, f, b):
            return create_image(src, dest, p, c)

        def done(_res):
            self.scanning.map.complete()
            try:
                self.session.close()
            except Exception:
                pass
            try:
                self.session = ScanSession(dest)
            except Exception as e:
                QMessageBox.warning(self, "打不开镜像", str(e))
                self.go(self.SETUP)
                return
            opts2 = dict(opts)
            self._no_backup_prompt = True
            QTimer.singleShot(300, lambda: self.start_scan(opts2))

        self._run_scan(f"正在备份 {s.display_name} 到镜像", fn, track_map=False, total=s.size, on_done=done)

    def _run_scan(self, title: str, fn, track_map: bool, total: int, show_map: bool = True, on_done=None):
        self.scanning.begin(title, total, show_map=show_map, can_pause=True)
        self.task = Task(fn, self)
        self.task.progress.connect(lambda fr, m: self.scanning.on_progress(fr, m, track_map))
        self.task.found.connect(self.scanning.on_found)
        self.task.block.connect(lambda fr, hit: self.scanning.map.mark(fr, hit))
        self.task.done.connect(on_done or self._scan_done)
        self.task.failed.connect(self._scan_failed)
        self.go(self.SCANNING)
        self.task.start()

    def _pause(self, on: bool):
        if self.task:
            self.task.pause() if on else self.task.resume()

    def stop_scan(self):
        if self.task:
            self.scanning.stopping()
            self.task.cancel()

    def _scan_done(self, _found):
        t = getattr(self, "task", None)
        if t is not None and t.isRunning():
            t.wait(5000)
        if getattr(self, "_brute_timer", None):
            self._brute_timer.stop()
            self._brute_export()
        self.scanning.map.complete()
        QTimer.singleShot(300, self._show_results)

    def _show_results(self):
        s = self.session
        if not s:
            return
        reader = s.reader
        can_deep = reader is not None and self.last_mode in ("quick", "loaded")
        self.results.set_items(s.items, s.display_name, can_deep=can_deep,
                               read_fn=lambda it, n: read_head(reader, it, n))
        self.results.set_recovered(getattr(self, "recovered_ids", set()))
        self.results.set_brute_dir(getattr(self, "_brute_dir", ""))
        q = " ".join(x for x in [f"in:{getattr(self, 'q_folder', '')}" if getattr(self, 'q_folder', '') else "",
                                 getattr(self, 'q_name', '')] if x)
        if q:
            self.results.search.setText(q)
        self.go(self.RESULTS)

    def _scan_failed(self, msg: str):
        QMessageBox.warning(self, "扫描已停止", msg)
        self.go(self.SETUP if self.session and self.session.reader else self.START)

    def _partitions_found(self, found):
        s = self.session
        self.scanning.map.complete()
        parts = s.partitions or found
        if not parts:
            QMessageBox.information(self, "没有找到分区",
                                    "No partitions turned up. A deep scan of the whole disk can still find files "
                                    "by their contents.")
            s.use_whole_disk()
            self.setup.prepare(s, self.volume, "formatted")
            self.setup.select("deep")
            self.go(self.SETUP)
            return
        dlg = PartitionsDialog(self, parts, sum(1 for p in found if p.origin == "已找到"))
        if dlg.exec() != QDialog.DialogCode.Accepted:
            self.setup.prepare(s, self.volume, self.scenario)
            self.go(self.SETUP)
            return
        if dlg.whole_disk:
            s.use_whole_disk()
            self.setup.prepare(s, self.volume, "formatted")
            self.setup.select("deep")
        else:
            p = dlg.selected()
            s.use_partition(p)
            self.setup.prepare(s, self.volume, "deleted")
        self.go(self.SETUP)

    def _deep_from_results(self):
        if self.session and self.session.reader:
            self.setup.prepare(self.session, self.volume, self.scenario)
            self.setup.select("deep")
            self.go(self.SETUP)

    # ------------------------------------------------------------ verify
    def verify_files(self, items: List[RecoverableItem]):
        s = self.session
        if not s or not items:
            return
        prog = QProgressDialog("Checking files…", "停止", 0, 1000, self)
        prog.setWindowTitle("Checking files")
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(300)
        prog.setMinimumWidth(420)
        task = Task(lambda p, c, f, b: s.verify(items, p, c), self)
        task.progress.connect(lambda fr, m: (prog.setValue(int(fr * 1000)), prog.setLabelText(m)))
        prog.canceled.connect(task.cancel)

        def done(counts):
            prog.close()
            for it in items:
                self.results.refresh_item(it)
            if len(items) == 1:
                it = items[0]
                text = {"ok": "This file looks intact.",
                        "damaged": f"This file looks damaged. {it.note}",
                        "unknown": "This type of file can't be checked automatically. Recover it and open it."}[
                    it.verified or "unknown"]
                QMessageBox.information(self, it.name, text)
            else:
                QMessageBox.information(self, "检查完成",
                                        f"{counts.get('ok', 0):,} look intact, {counts.get('damaged', 0):,} look "
                                        f"damaged, {counts.get('unknown', 0):,} can't be checked automatically.\n\n"
                                        "Damaged files are marked Poor; you can still recover them.")
        task.done.connect(done)
        task.failed.connect(lambda m: (prog.close(), QMessageBox.warning(self, "检查已停止", m)))
        self._keep(task)
        task.start()

    # ------------------------------------------------------------ recovery
    def recover_files(self, items: List[RecoverableItem], keep_structure: bool):
        s = self.session
        if not s or not items:
            return
        start_dir = settings().value("last_dest", "") or os.path.expanduser("~")
        title = "Recover to… (choose a folder on a different drive)"
        dest = QFileDialog.getExistingDirectory(self, title, start_dir)
        if not dest:
            return
        if s.source_path and same_drive(s.source_path, dest):
            QMessageBox.warning(self, "请换一块盘",
                                f"{dest} 是你要恢复的那块盘。存到那里会覆盖还没恢复的数据。\n\n"
                                "请选择另一块盘或 U 盘上的文件夹。")
            return
        # 预检：目标可写性。写不了就立刻说清楚，不要等 83 个文件全失败。
        try:
            probe = os.path.join(dest, "_write_test_%d.tmp" % os.getpid())
            with open(probe, "wb") as f:
                f.write(b"x")
            os.remove(probe)
        except Exception as e:
            QMessageBox.warning(
                self, "这个文件夹写不了",
                "目标文件夹无法写入：\n%s\n\n"
                "错误信息：%s\n\n"
                "常见原因：\n"
                "· 权限不足：右键 exe →「以管理员身份运行」\n"
                "· 杀毒/反作弊软件拦截写盘\n"
                "· 文件夹被占用或只读\n\n"
                "建议换一个文件夹（比如桌面或 D 盘）再试。" % (dest, e))
            return
        total = sum(i.size for i in items)
        try:
            free = shutil.disk_usage(dest).free
            if free < total:
                QMessageBox.warning(self, "空间不够",
                                    f"这些文件需要 {human_size(total)}，但 {dest} 只剩 {human_size(free)}。")
                return
        except OSError:
            pass
        settings().setValue("last_dest", dest)
        self.last_dest = dest
        cfg = settings()
        workers = int(cfg.value("recover_workers", 4))
        if s.media == "HDD":
            workers = min(workers, 2)
        verify = cfg.value("verify", True, type=bool)
        self.recover_page.begin(len(items), total, dest)
        self.go(self.RECOVER)
        task = Task(lambda p, c, f, b: recover(s.reader, s.source_path, items, dest, keep_structure, p, c,
                                               workers=workers, verify=verify), self)
        task.progress.connect(self.recover_page.on_progress)
        task.done.connect(self._recovered)
        task.failed.connect(lambda m: (QMessageBox.critical(self, "恢复已停止", m), self.go(self.RESULTS)))
        self.recover_task = task
        self._keep(task)
        task.start()

    def _cancel_recover(self):
        t = getattr(self, "recover_task", None)
        if t:
            t.cancel()
            self.recover_page.cancel_btn.setEnabled(False)

    def _recovered(self, res):
        t = getattr(self, "recover_task", None)
        if t is not None and t.isRunning():
            t.wait(5000)      # 等线程真正退出，避免 QThread 析构时 abort
        self.recover_page.finish(res)
        self.results.model.refresh_rows()

    # ------------------------------------------------------------ sessions
    def _wait_tasks(self, ms: int = 3000):
        for t in [getattr(self, "task", None), getattr(self, "recover_task", None),
                  *getattr(self, "side_tasks", [])]:
            try:
                if t is not None and t.isRunning():
                    t.wait(ms)
            except Exception:
                pass

    def save_session(self):
        s = self.session
        if not s or not s.items:
            return
        self._wait_tasks(3000)
        default = os.path.join(settings().value("last_dest", "") or os.path.expanduser("~"),
                               f"{s.display_name}.lifeline".replace(":", "").replace("/", "_"))
        path, _ = QFileDialog.getSaveFileName(self, "保存扫描结果", default, SESSION_FILTER)
        if not path:
            return
        if not path.endswith(".lifeline"):
            path += ".lifeline"
        if s.source_path and same_drive(s.source_path, path):
            QMessageBox.warning(self, "请换一块盘", "扫描结果要存到另一块盘，不能存在你要恢复的盘上。")
            return
        try:
            s.save(path)
        except Exception as e:
            QMessageBox.warning(self, "保存失败", str(e))
            return
        self.statusBar().showMessage(f"扫描结果已保存到 {path}", 6000)

    def open_session_file(self, path: Optional[str] = None):
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "打开已保存的扫描", "", SESSION_FILTER)
        if not path:
            return
        self._close_session()
        try:
            self.session = ScanSession.load(path)
        except DiskError as e:
            if "isn't available" in str(e):
                QMessageBox.information(self, "找不到那块盘或镜像", f"{e}\n\nChoose the image file, or connect "
                                        "the drive and try again.")
                alt, _ = QFileDialog.getOpenFileName(self, "Where is the image now?", "", IMAGE_FILTER)
                if not alt:
                    return
                try:
                    self.session = ScanSession.load(path, source_override=alt)
                except DiskError as e2:
                    QMessageBox.warning(self, "打不开扫描结果", str(e2))
                    return
            else:
                QMessageBox.warning(self, "打不开扫描结果", str(e))
                return
        self.volume = None
        self.last_mode = "loaded"
        self._show_results()

    # ------------------------------------------------------------ settings / help / theme
    def show_settings(self):
        if SettingsDialog(self).exec() == QDialog.DialogCode.Accepted:
            self.apply_theme()

    def show_help(self):
        HelpDialog(self).exec()

    def show_about(self):
        AboutDialog(self).exec()

    def apply_theme(self):
        theme.apply(QApplication.instance(), settings().value("theme", "system"))
        self.scanning.restyle()
        self.results.restyle()
        for w in self.findChildren(QWidget):
            w.update()

    def _system_theme_changed(self, *_):
        if settings().value("theme", "system") == "system":
            self.apply_theme()

    # ------------------------------------------------------------ drag & drop
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if not urls:
            return
        path = urls[0]
        if path.endswith(".lifeline"):
            self.open_session_file(path)
        elif os.path.isfile(path):
            self.volume = None
            self._open(path, os.path.basename(path))

    # ------------------------------------------------------------ housekeeping
    def _keep(self, task: Task):
        self.side_tasks = [t for t in self.side_tasks if t.isRunning()]
        self.side_tasks.append(task)

    def closeEvent(self, e):
        running = [t for t in [self.task, *self.side_tasks] if t and t.isRunning()]
        if running:
            if QMessageBox.question(self, "停止并退出？", "还有扫描或恢复在跑，要停止并退出吗？") \
                    != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
        for t in running:
            t.cancel()
            t.wait(5000)
        self._close_session()
        super().closeEvent(e)


def run():
    if sys.platform == "win32":  # show our icon in the taskbar instead of Python's
        import ctypes
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Lifeline.FileRecovery")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName("数据恢复助手")
    app.setOrganizationName("Lifeline")
    app.setWindowIcon(QIcon(asset("icon.svg")))
    theme.apply(app, settings().value("theme", "system"))
    w = MainWindow()
    w.show()
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if args and os.path.exists(args[-1]):
        if args[-1].endswith(".lifeline"):
            w.open_session_file(args[-1])
        else:
            w._open(args[-1], os.path.basename(args[-1]))
    sys.exit(app.exec())
