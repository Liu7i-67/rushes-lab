"""归档打包纯树/路径逻辑 — 冗余嵌套根剔除 / 子树闭包 / rel_dir 分配 / 空子目录保留。

拆分自 app/services/archive_download.py(pc-project-explorer 方案 §5.3 第 9 条;纯结构
重构,全部符号经主模块 re-export,外部 import 面不变)。全部为离线可测的纯函数,
不触 DB / FGA / Settings(目录段清洗复用 workers.batch_download.sanitize_zip_segment)。
"""
from __future__ import annotations

import os
from collections import deque
from typing import Any

from app.workers.batch_download import sanitize_zip_segment

# 空子目录保留条目上限(§5.3 第 9 条第 5 款)
_MAX_EMPTY_DIRS = 500


# ─── 展开纯函数(离线单测直接覆盖)──────────────────────────────────────────────
def _folder_fallback(row: Any) -> str:
    """清洗后空串的目录段回落名(folder_{id 前 8 位};与 livp 基名回落同风格)。"""
    return f"folder_{str(row.id).replace('-', '')[:8]}"


def _prune_nested_roots(by_id: dict[str, Any], selected_ids: list[str]) -> list[str]:
    """冗余嵌套根剔除(§5.3 第 9 条第 3 款):所选 F2 的祖先链包含另一所选 F1
    → 剔除 F2(避免子树重复入包)。迭代向上回溯 + seen 防环;返回保持传入序。"""
    selected = set(selected_ids)
    kept: list[str] = []
    for fid in selected_ids:
        cur = by_id[fid].parent_folder_id
        seen: set[str] = set()
        nested = False
        while cur is not None:
            key = str(cur)
            if key in seen:
                break  # 环防御:数据异常时按非嵌套处理
            seen.add(key)
            if key in selected:
                nested = True
                break
            parent_row = by_id.get(key)
            cur = parent_row.parent_folder_id if parent_row is not None else None
        if not nested:
            kept.append(fid)
    return kept


def _descendant_closure(root_ids: list[str], children_map: dict[str, list[Any]]) -> set[str]:
    """root_ids 的子树闭包(含自身;迭代 + seen 防环)。"""
    closure: set[str] = set()
    queue: deque[str] = deque(root_ids)
    while queue:
        fid = queue.popleft()
        if fid in closure:
            continue
        closure.add(fid)
        for child in children_map.get(fid, ()):
            queue.append(str(child.id))
    return closure


def _first_free_name(safe: str, used: set[str], *, is_dir: bool = False) -> str:
    """同级 `(1)` 重名去重;把最终名(原始大小写)的 casefold 键写入 used 并返回。

    撞名判定用 casefold(Windows 大小写不敏感语义;P2-1:PG 的 uq_folder_project_prefix
    大小写敏感,同级 `IMG`/`img` 可真实共存,精确比较会让 ZIP 内两条 rel_dir 在
    资源管理器解压合并、同名文件静默覆盖)。落包名保持原始大小写不折叠;完全同名
    (同大小写)撞名的输出与旧语义逐字节一致。

    is_dir=True(目录段):整体 stem 拼接 —— 目录没有扩展名概念,`备份.tar.gz`
    撞名 → `备份.tar.gz (1)`(资源管理器目录复制语义,P2-3);is_dir=False
    (文件侧缺省)保 splitext 形态 `a (1).tar.gz`。used 存 casefold 键,调用方
    勿再自行 add 原始名(会污染 casefold 键集)。"""
    if safe.casefold() not in used:
        used.add(safe.casefold())
        return safe
    stem, ext = (safe, "") if is_dir else os.path.splitext(safe)
    n = 1
    while True:
        candidate = f"{stem} ({n}){ext}"
        if candidate.casefold() not in used:
            used.add(candidate.casefold())
            return candidate
        n += 1


def _assign_rel_dirs(
    root_ids: list[str],
    by_id: dict[str, Any],
    children_map: dict[str, list[Any]],
    viewable_sensitive: set[str],
    *,
    is_system_admin: bool,
) -> dict[str, str]:
    """迭代 BFS 展开(§5.3 第 9 条第 3 款):每夹分配 sanitize + 同级 casefold (1)
    去重后的 rel_dir;顶层根互为同级(共用 ZIP 根作用域),子目录作用域 = 各自父级。遍历中
    遇到 is_sensitive=True 且非系统 admin 且无 sensitive_folder#can_view 的夹 →
    截断该分支(夹本身与其后代都不展开,零结构泄露 —— 历史敏感夹下普通子夹孤儿
    的侧信道封死在展开层)。"""
    rel_dirs: dict[str, str] = {}
    root_used: set[str] = set()
    per_parent_used: dict[str, set[str]] = {}
    queue: deque[tuple[str, str]] = deque()
    for fid in root_ids:
        row = by_id.get(fid)
        if row is None:
            continue
        if row.is_sensitive and not is_system_admin and fid not in viewable_sensitive:
            continue
        safe = sanitize_zip_segment(row.name or "", _folder_fallback(row))
        final = _first_free_name(safe, root_used, is_dir=True)
        rel_dirs[fid] = final
        queue.append((fid, final))
    while queue:
        pid, prel = queue.popleft()
        used = per_parent_used.setdefault(pid, set())
        for child in children_map.get(pid, ()):
            cid = str(child.id)
            if cid in rel_dirs:
                continue  # 环防御
            if child.is_sensitive and not is_system_admin and cid not in viewable_sensitive:
                continue  # 敏感孤儿防御:截断该分支
            safe = sanitize_zip_segment(child.name or "", _folder_fallback(child))
            final = _first_free_name(safe, used, is_dir=True)
            crel = f"{prel}/{final}" if prel else final
            rel_dirs[cid] = crel
            queue.append((cid, crel))
    return rel_dirs


def _subtree_packed_ids(
    packed_folder_ids: set[str], parent_of: dict[str, str | None],
) -> set[str]:
    """「该目录及其后代中有已入包文件」的目录集合:从有文件的目录向上累祖。"""
    marked: set[str] = set()
    for fid in packed_folder_ids:
        cur: str | None = fid
        seen: set[str] = set()
        while cur is not None and cur not in seen:
            seen.add(cur)
            if cur in marked:
                break
            marked.add(cur)
            cur = parent_of.get(cur)
    return marked


def select_archive_empty_dirs(
    rel_dirs: dict[str, str],
    folder_ok: dict[str, bool],
    packed_folder_ids: set[str],
    parent_of: dict[str, str | None],
    *,
    is_system_admin: bool,
    max_empty_dirs: int = _MAX_EMPTY_DIRS,
) -> list[str]:
    """空子目录保留(§5.3 第 9 条第 5 款):仅保留「该目录 can_download == True
    (或系统 admin)且该目录及其后代中无已入包文件」的 rel_dir,最多 500 条
    (sorted 保证确定性)—— 无下载权限子目录的结构不进 ZIP。"""
    has_packed = _subtree_packed_ids(packed_folder_ids, parent_of)
    empties = sorted(
        rel for fid, rel in rel_dirs.items()
        if fid not in has_packed
        and (is_system_admin or folder_ok.get(fid) is True)
    )
    return empties[:max_empty_dirs]
