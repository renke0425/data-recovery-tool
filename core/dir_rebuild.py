"""目录项重建：扫描整个卷的数据区，找回不在当前目录树里的目录项。

为什么需要这个：
  LifeLine 原来的快速扫描只沿"当前活着的目录树"走。一旦目录被删除、或目录簇
  被新数据覆盖，那些 32 字节的目录项结构还散落在数据区里，但没人去捡。
  EaseUS 能找回 txt/bat/py 这类没有魔数的文件，靠的就是把散落的目录项拼回来。

做法：
  逐簇读取整个数据区（跳过系统区），对每个 32 字节对齐的位置尝试解析目录项：
    - 0x0F 长文件名项（LFN）
    - 普通项（含 0xE5 删除项）
  过滤掉明显不像目录项的垃圾，用 fs._make_item() 构造可恢复项。
  已经由目录树扫描找到的条目（同 offset）不重复返回。
"""
from __future__ import annotations

from typing import List, Optional, Set, Tuple

from .fat import ATTR_DIR, ATTR_LFN, ATTR_VOLUME, parse_dir_entries
from .models import Cancelled, OnFound, Progress, RecoverableItem, Source

# 目录项属性里允许出现的位（0x00-0x3F）；高位是保留位，出现就说明不是目录项
_ATTR_MASK = 0x3F


def _looks_like_entry_slot(e: bytes) -> bool:
    """粗筛一个 32 字节槽位，尽量少误报。"""
    if len(e) < 32:
        return False
    first = e[0]
    if first == 0x00:          # 目录结束标记
        return False
    attr = e[11]
    if attr & ~_ATTR_MASK:     # 保留位
        return False
    if attr == ATTR_LFN:       # 长文件名项，只要序号和校验和看着合法
        if e[0] & 0x40 == 0 and not (1 <= (e[0] & 0x1F) <= 20):
            return False
        return True
    if attr & ATTR_VOLUME:     # 卷标项不是文件
        return False
    # 普通/删除项：8.3 名字段要基本可打印（0xE5 开头的删除项除外）
    if first != 0xE5:
        for b in e[:11]:
            if b < 0x20 and b not in (0x05,):
                return False
    return True


def _name_ok(name: str) -> bool:
    """文件名要基本可读，挡掉随机数据拼出来的乱码。"""
    if not name or len(name) > 255:
        return False
    good = sum(1 for ch in name if ch.isprintable() and ch != "\x00")
    return good / len(name) >= 0.8


def scan_orphan_entries(fs, progress: Progress, cancelled: Cancelled,
                        on_found: Optional[OnFound] = None,
                        skip_offsets: Optional[Set[int]] = None) -> List[RecoverableItem]:
    """扫描整个卷的数据区，返回不在当前目录树里的目录项。

    fs 需要提供: reader, cluster_size, cluster_count, cluster_offset(), _make_item()
    skip_offsets: 已经由目录树扫描找到的目录项 offset，避免重复。
    """
    skip = skip_offsets or set()
    items: List[RecoverableItem] = []
    seen: Set[Tuple[str, int, int]] = set()   # (name, cluster, size) 去重
    total = max(fs.cluster_count, 1)
    cs = fs.cluster_size
    reader = fs.reader

    for c in range(fs.cluster_count):
        if cancelled():
            break
        off = fs.cluster_offset(c)
        try:
            data = reader.read_at(off, cs)
        except Exception:
            continue
        if not data:
            continue
        # 整簇交给解析器，LFN 和短项会正确配对
        for e in parse_dir_entries(data, off):
            if e.offset in skip:
                continue
            if e.attr & ATTR_VOLUME:
                continue
            if e.attr & ATTR_DIR:
                continue          # 子目录本身不产出文件项
            if not _name_ok(e.name):
                continue
            if e.size == 0:
                continue          # 空文件或垃圾项，恢复也没意义
            if e.size > fs.cluster_count * fs.cluster_size:
                continue
            key = (e.name, e.cluster, e.size)
            if key in seen:
                continue
            # 格式化后的残留目录项：FAT 链已被重置，必须按连续存储处理，
            # 否则 chain() 读到 EOF 只返回 1 个簇（5.5MB 大图变成 2KB）。
            item = fs._make_item(e, "重建/Lost files", True)
            if item is None:
                continue
            seen.add(key)
            item.source = Source.QUICK
            item.id = len(items)
            items.append(item)
            if on_found and len(items) % 100 == 0:
                on_found(len(items))
        if c % 256 == 0:
            progress(min(c / total, 0.99), f"重建目录项：已扫 {c:,} 簇")

    progress(1.0, f"重建目录项：共找到 {len(items):,} 个")
    if on_found:
        on_found(len(items))
    return items
