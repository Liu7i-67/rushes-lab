"""整夹/混合多选打包 ZIP — 归档共用件 + 归档 worker + service 纯逻辑离线单测(pc-project-explorer 方案 §5.3 第 7/8/9 条)。

设施沿用仓库单元测试惯例(test_batch_download_link.py 直调 worker + boto3/
get_sessionmaker/get_settings 模块属性打桩;test_livp.py 纯离线;不连真 DB /
OpenFGA / MinIO / Redis / arq)。OpenFGA 校验用内存 check 替身注入 permissions
形参(service 从 router 传入实例,模块顶层不建 client —— 同一惯例)。

覆盖映射(指令「测试功能点」):
  sanitize_zip_segment 全规则(非法字符/保留名/点空格/../超长/空串回落)
                                    → test_sanitize_zip_segment_*
  compute_archive_key 确定性与区分度(顺序无关 / empty_dirs、readiness 变化换 key /
      与扁平批量包 key 空间隔离 / 16hex 形态)
                                    → test_compute_archive_key_*
  _dedupe_entry_path(同级撞名 (1) 递增 / rel_dir 空/非空 / 不同目录同名不互相挤占)
                                    → test_dedupe_entry_path_*
  casefold 撞名判定(同级 IMG/img 折叠 / 大小写文件名 (1) 递增 / 同大小写回归锚)
  + 目录名整体 stem 形态(备份.tar.gz (1))(P2-1/P2-3)
                                    → test_first_free_name_casefold_*
                                    → test_first_free_name_dir_whole_stem_form
                                    → test_dedupe_entry_path_sibling_case_dirs_files_both_intact
                                    → test_dedupe_entry_path_casefold_and_file_form_anchor
  _write_zip_dir_entry(目录条目可被 zipfile 读回为目录 / external_attr / 幂等)
                                    → test_write_zip_dir_entry_*
  manifest 缺失 → worker 失败路径(失败标记 + 清锁 + 不出包)
                                    → test_worker_manifest_missing_fails_with_marker
  _append_asset rel_dir 路径正确性(普通文件 / livp 解包成员落同 rel_dir /
      未就绪回落 / rel_dir 缺省扁平形态不变)
                                    → test_append_asset_rel_dir_*
  worker 全链(manifest 驱动 / 空目录条目 / multipart ExtraArgs kind 守卫 /
      成功清锁 / 全删不出空包 / 锁易主不误标)
                                    → test_worker_archive_*
  注册面(generate_archive_download_zip timeout=1800 / max_tries=1)
                                    → test_archive_job_registration
  service 纯逻辑(canonical / 文件名 / Schema 约束 / manifest 与记录载荷 /
      响应回放 / 嵌套根剔除 / BFS rel_dir / 空目录保留 / 分层 FGA / denied 审计)
                                    → test_service_*
"""
from __future__ import annotations

import io
import json
import re
import time
import uuid
import zipfile
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

import app.workers.batch_download as bd
from app.services.archive_download import (
    ArchiveDownloadLinkIn,
    ArchiveDownloadLinkOut,
    _assign_rel_dirs,
    _descendant_closure,
    _first_free_name,
    _layered_can_download,
    _prune_nested_roots,
    _subtree_packed_ids,
    archive_audited_key,
    archive_filename,
    archive_manifest_payload,
    archive_out_from_record,
    archive_record_payload,
    audit_archive_denied,
    canonical_archive_selection,
    select_archive_empty_dirs,
)
from app.workers.batch_download import (
    _append_asset,
    _dedupe_entry_path,
    _write_zip_dir_entry,
    batch_manifest_key,
    compute_archive_key,
    compute_batch_key,
    generate_archive_download_zip,
    sanitize_zip_segment,
)
from app.workers.main import WorkerSettings, _livp_download_base_name, _pick_livp_entries

# ─── 常量与替身(沿用 test_batch_download_link.py 惯例)─────────────────────────
KEYGATE_TTL = 2400


def mk_settings(**overrides: object) -> Any:
    from app.settings import Settings

    base: dict[str, object] = {
        "env": "test",
        "db_url": "postgresql+asyncpg://u:p@localhost/db",
        "redis_url": "redis://localhost:6379/0",
        "minio_endpoint_internal": "http://minio:9000",
        "minio_endpoint_public": "http://localhost:9000",
        "minio_access_key": "k",
        "minio_secret_key": "s",
        "openfga_api_url": "http://openfga:8080",
        "openfga_store_id": "01TEST",
        "web_app_base_url": "http://localhost/ms-static/web/",
        "session_jwt_secret": "test-secret",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def mk_asset(
    filename: str,
    *,
    size: int = 1024,
    bucket: str = "ms-proj",
    tags: dict[str, Any] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        deleted_at=None,
        filename=filename,
        folder_id=uuid.uuid4(),
        minio_bucket=bucket,
        minio_key=f"folder-a/{filename}",
        size_bytes=size,
        content_type="application/octet-stream",
        tags=tags if tags is not None else {},
    )


def mk_folder(
    name: str,
    *,
    fid: uuid.UUID | None = None,
    parent: uuid.UUID | None = None,
    is_sensitive: bool = False,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=fid if fid is not None else uuid.uuid4(),
        parent_folder_id=parent,
        name=name,
        is_sensitive=is_sensitive,
        project_id=uuid.uuid4(),
    )


def by_children(rows: list[SimpleNamespace]) -> dict[str, list[SimpleNamespace]]:
    out: dict[str, list[SimpleNamespace]] = {}
    for r in rows:
        key = str(r.parent_folder_id) if r.parent_folder_id is not None else ""
        out.setdefault(key, []).append(r)
    for lst in out.values():
        lst.sort(key=lambda r: (r.name or "", str(r.id)))
    return out


class FakeRedis:
    """worker 路径专用 redis 替身:两键续期(token 匹配 + TTL 重置)/ 值匹配 DEL /
    livp 回写(存在才改 + 合并)按契约语义模拟。"""

    def __init__(self) -> None:
        self.store: dict[str, tuple[str, float]] = {}
        self.eval_calls: list[tuple] = []
        self.set_calls: list[tuple] = []

    def seed(self, name: str, value: str, ttl: int = 600) -> None:
        self.store[name] = (str(value), time.time() + ttl)

    def alive(self, name: str) -> bool:
        item = self.store.get(name)
        return item is not None and item[1] > time.time()

    async def get(self, name: str) -> str | None:
        item = self.store.get(name)
        if item is None:
            return None
        if item[1] <= time.time():
            self.store.pop(name, None)
            return None
        return item[0]

    async def set(
        self, name: str, value: Any, *, ex: int | None = None, nx: bool = False, **kw: Any
    ) -> bool | None:
        self.set_calls.append((name, bool(nx)))
        if nx and self.alive(name):
            return None
        self.store[name] = (str(value), time.time() + (ex or 0))
        return True

    async def eval(self, script: Any, numkeys: int = 0, *keys_and_args: Any, **kw: Any) -> int:
        self.eval_calls.append(tuple(keys_and_args))
        strs = [a for a in keys_and_args if isinstance(a, str)]
        names = [a for a in strs if a.startswith("batchzip:")]
        rest = [a for a in strs if not a.startswith("batchzip:")]
        nums = [int(a) for a in keys_and_args if isinstance(a, int) and not isinstance(a, bool)]
        token = rest[-1] if rest else ""
        ttl = nums[0] if nums else None
        # livp 回写 Lua:单 job 记录键 + int 计数(无 token)
        if len(names) == 1 and ":job:" in names[0] and nums and not rest:
            cur = self.store.get(names[0])
            if cur is None:
                return 0
            obj = json.loads(cur[0])
            obj["livp_raw_count_actual"] = nums[0]
            self.store[names[0]] = (json.dumps(obj), cur[1])
            return 1
        if len(names) == 2:
            if ttl:  # 续期:两键值都含 token 才生效,以执行时刻重置 TTL
                g, a = self.store.get(names[0]), self.store.get(names[1])
                if g is None or a is None or token not in g[0] or token not in a[0]:
                    return 0
                stamp = time.time() + ttl
                self.store[names[0]] = (g[0], stamp)
                self.store[names[1]] = (a[0], stamp)
                return 1
            deleted = 0  # 释放:值匹配才删
            for n in names:
                cur = self.store.get(n)
                if cur is not None and token in cur[0]:
                    self.store.pop(n, None)
                    deleted += 1
            return deleted
        return 0


class FakeS3:
    """worker 用 boto3 s3 替身(沿用 test_batch_download_link.py 同款形态):
    get_object/download_fileobj 按预置对象供流;upload_file 记录入参。"""

    def __init__(self, objects: dict[str, bytes] | None = None) -> None:
        self.objects = {k: v for k, v in (objects or {}).items()}
        self.get_calls: list[str] = []
        self.upload_calls: list[dict[str, Any]] = []

    def _missing(self, key: str) -> Exception:
        from botocore.exceptions import ClientError

        return ClientError(
            {"Error": {"Code": "NoSuchKey", "Message": "The specified key does not exist."}},
            "GetObject",
        )

    def get_object(self, Bucket: str | None = None, Key: str | None = None, **kw: Any) -> dict:
        assert Key is not None
        self.get_calls.append(Key)
        if Key not in self.objects:
            raise self._missing(Key)
        data = self.objects[Key]
        return {"Body": io.BytesIO(data), "ContentLength": len(data)}

    def download_fileobj(self, Bucket: str, Key: str, Fileobj: Any) -> None:
        self.get_calls.append(Key)
        if Key not in self.objects:
            raise self._missing(Key)
        Fileobj.write(self.objects[Key])

    def upload_file(
        self,
        Filename: str,
        Bucket: str,
        Key: str,
        ExtraArgs: dict | None = None,
        Config: Any = None,
    ) -> None:
        self.upload_calls.append({
            "path": Filename, "bucket": Bucket, "key": Key,
            "ExtraArgs": ExtraArgs, "Config": Config,
        })


class FakeAsyncSession:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = {r.id: r for r in rows}

    async def get(self, model: Any, pk: Any) -> Any | None:
        from app.db.tables import Asset

        if model is Asset:
            return self._rows.get(pk)
        return None


class _SessCtx:
    def __init__(self, sess: FakeAsyncSession) -> None:
        self._s = sess

    async def __aenter__(self) -> FakeAsyncSession:
        return self._s

    async def __aexit__(self, *exc: Any) -> bool:
        return False


class FakeSessionmaker:
    def __init__(self, rows: list[Any]) -> None:
        self._sess = FakeAsyncSession(rows)

    def __call__(self) -> _SessCtx:
        return _SessCtx(self._sess)


def patch_archive_worker(
    monkeypatch: pytest.MonkeyPatch, *, rows: list[Any], s3: FakeS3,
) -> None:
    """按仓库惯例(workers 模块属性 import boto3 / get_sessionmaker / get_settings)
    对 batch_download 模块打桩。"""
    monkeypatch.setattr(bd, "boto3", SimpleNamespace(client=lambda *a, **k: s3), raising=False)
    monkeypatch.setattr(bd, "get_sessionmaker", lambda: FakeSessionmaker(rows), raising=False)
    monkeypatch.setattr(bd, "get_settings", lambda: mk_settings(), raising=False)


def seed_manifest(redis: FakeRedis, key: str, entries: list[tuple[str, str]],
                  empty_dirs: list[str]) -> None:
    redis.seed(
        batch_manifest_key(key),
        json.dumps(archive_manifest_payload(entries, empty_dirs)),
        3600,
    )


def seed_locks(redis: FakeRedis, user_id: str, key: str, token: str) -> None:
    redis.seed(f"batchzip:active:{user_id}", f"{key}:{token}", KEYGATE_TTL)
    redis.seed(f"batchzip:keygate:{key}", f"{key}:{token}", KEYGATE_TTL)


def _tiny_jpeg() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (4, 4), (180, 60, 60)).save(buf, format="JPEG")
    return buf.getvalue()


def _derivative_zip_bytes(still: bytes, video: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("IMG_0001.JPG.jpeg", still)
        zf.writestr("IMG_0001.JPG.mov", video)
    return buf.getvalue()


# ─── sanitize_zip_segment 全规则 ──────────────────────────────────────────────
def test_sanitize_zip_segment_illegal_chars_and_control() -> None:
    assert sanitize_zip_segment('a<b>c:d"e/f\\g|h?i*j', "fb") == "a_b_c_d_e_f_g_h_i_j"
    assert sanitize_zip_segment("名\x01字\x1f", "fb") == "名_字_"


def test_sanitize_zip_segment_trailing_dots_spaces() -> None:
    assert sanitize_zip_segment("名字. ", "fb") == "名字"
    assert sanitize_zip_segment("report...", "fb") == "report"


def test_sanitize_zip_segment_dot_dot_and_empty_fallback() -> None:
    assert sanitize_zip_segment(".", "fb") == "fb"
    assert sanitize_zip_segment("..", "fb") == "fb"
    assert sanitize_zip_segment("...", "fb") == "fb"
    assert sanitize_zip_segment("", "fb") == "fb"
    assert sanitize_zip_segment("  ", "fb") == "fb"


def test_sanitize_zip_segment_windows_reserved_names() -> None:
    assert sanitize_zip_segment("CON", "fb") == "CON_"
    assert sanitize_zip_segment("com1", "fb") == "com1_"
    assert sanitize_zip_segment("LPT9.txt", "fb") == "LPT9_.txt"
    assert sanitize_zip_segment("CONTRACT", "fb") == "CONTRACT"  # 非保留名前缀不误伤


def test_sanitize_zip_segment_length_cap_and_chinese_kept() -> None:
    long_name = "长" * 200
    out = sanitize_zip_segment(long_name, "fb")
    assert len(out) <= 120
    assert out == "长" * 120
    assert sanitize_zip_segment("精修", "fb") == "精修"  # 中文保留
    # 截断再生尾部点/空格 → 二次去除
    tail_dot = "a" * 119 + ". "
    assert sanitize_zip_segment(tail_dot, "fb") == "a" * 119


# ─── compute_archive_key 确定性与区分度 ───────────────────────────────────────
def test_compute_archive_key_shape_matches_cleanup_guard() -> None:
    key = compute_archive_key([("a", "d")], [], {})
    assert re.fullmatch(r"[0-9a-f]{16}", key), "必须命中 cleanup_batch_zips 形态守卫"


def test_compute_archive_key_order_insensitive_and_deterministic() -> None:
    e1 = [("b", "d2"), ("a", "d1")]
    e2 = [("a", "d1"), ("b", "d2")]
    assert compute_archive_key(e1, ["x", "y"], {"b": True}) == compute_archive_key(
        e2, ["y", "x"], {"b": True},
    ), "输入顺序无关(内容寻址)"


def test_compute_archive_key_changes_with_content() -> None:
    base = compute_archive_key([("a", "d1")], [], {})
    assert compute_archive_key([("a", "d2")], [], {}) != base, "rel_dir 变化换 key"
    assert compute_archive_key([("a", "d1")], ["e1"], {}) != base, "空目录变化换 key"
    assert compute_archive_key([("a", "d1")], [], {"a": True}) != base, "就绪位变化换 key"
    assert compute_archive_key([("b", "d1")], [], {}) != base, "资产集变化换 key"
    assert compute_archive_key([("a", "d1")], ["e1", "e1"], {}) == compute_archive_key(
        [("a", "d1")], ["e1"], {},
    ), "empty_dirs 去重不换 key"


def test_compute_archive_key_isolated_from_flat_batch_key_space() -> None:
    aid = str(uuid.uuid4())
    archive_key = compute_archive_key([(aid, "")], [], {aid: True})
    flat_key = compute_batch_key({aid: True}, [aid])
    assert archive_key != flat_key, '"archive-v1|" 前缀隔离两种包的 key 空间'
    assert compute_archive_key([], [], {}) == compute_archive_key([], [], {}), "空输入确定性"


# ─── _dedupe_entry_path ───────────────────────────────────────────────────────
def test_dedupe_entry_path_root_falls_back_to_flat_semantics() -> None:
    used: set[str] = set()
    assert _dedupe_entry_path("", "a.jpg", used) == "a.jpg"
    assert _dedupe_entry_path("", "a.jpg", used) == "a (1).jpg"
    assert _dedupe_entry_path("", "a.jpg", used) == "a (2).jpg"
    assert used == {"a.jpg", "a (1).jpg", "a (2).jpg"}


def test_dedupe_entry_path_scopes_per_directory() -> None:
    used: set[str] = set()
    assert _dedupe_entry_path("d1", "a.jpg", used) == "d1/a.jpg"
    assert _dedupe_entry_path("d1", "a.jpg", used) == "d1/a (1).jpg"
    assert _dedupe_entry_path("d2", "a.jpg", used) == "d2/a.jpg", "不同目录同名互不挤占"
    assert _dedupe_entry_path("d1/sub", "a.jpg", used) == "d1/sub/a.jpg"


def test_dedupe_entry_path_sanitize_friendly_example() -> None:
    # 目录名同级去重复用同一规则(§5.3:`图:` 与 `图?` 清洗后撞名 → `图_`、`图_ (1)`)
    used: set[str] = set()
    n1 = _first_free_name(sanitize_zip_segment("图:", "fb"), used)
    used.add(n1)
    n2 = _first_free_name(sanitize_zip_segment("图?", "fb"), used)
    assert (n1, n2) == ("图_", "图_ (1)")


# ─── P2-1/P2-3:casefold 撞名判定 + 目录名整体 stem 形态 ───────────────────────
def test_first_free_name_casefold_sibling_and_exact_case_anchor() -> None:
    """P2-1:同级 IMG/img(PG 允许共存)casefold 判定撞名 → 第二个 `img (1)`;
    完全同名(同大小写)撞名输出与旧语义一致(回归锚)。落包名保持原始大小写。"""
    used: set[str] = set()
    assert _first_free_name("IMG", used, is_dir=True) == "IMG"
    assert _first_free_name("IMG", used, is_dir=True) == "IMG (1)", "同大小写撞名回归锚"
    assert _first_free_name("img", used, is_dir=True) == "img (2)", "casefold 撞名,序号共用顺延"


def test_first_free_name_dir_whole_stem_form() -> None:
    """P2-3:目录段不保扩展名 —— `备份.tar.gz` 撞名 → `备份.tar.gz (1)`
    (资源管理器目录复制语义),不是 `备份.tar (1).gz`。"""
    used: set[str] = set()
    assert _first_free_name("备份.tar.gz", used, is_dir=True) == "备份.tar.gz"
    assert _first_free_name("备份.tar.gz", used, is_dir=True) == "备份.tar.gz (1)"
    # 无扩展名目录名 is_dir=True/False 输出一致(旧语义不变)
    used2: set[str] = set()
    assert _first_free_name("图", used2, is_dir=True) == "图"
    assert _first_free_name("图", used2, is_dir=True) == "图 (1)"


def test_dedupe_entry_path_sibling_case_dirs_files_both_intact() -> None:
    """P2-1 端到端(树层 + 条目层):同级 IMG/img 两个文件夹各含同名文件 →
    第二夹 rel_dir 折叠为 `img (1)`,ZIP 内两文件 `root/IMG/a.jpg` 与
    `root/img (1)/a.jpg` 都完整存在,资源管理器解压不再合并/覆盖。"""
    root = mk_folder("root")
    up = mk_folder("IMG", parent=root.id)
    low = mk_folder("img", parent=root.id)
    rels = _assign([root, up, low], [str(root.id)], set())
    assert rels[str(up.id)] == "root/IMG"
    assert rels[str(low.id)] == "root/img (1)", "casefold 去重生效"
    used: set[str] = set()
    p1 = _dedupe_entry_path(rels[str(up.id)], "a.jpg", used)
    p2 = _dedupe_entry_path(rels[str(low.id)], "a.jpg", used)
    assert (p1, p2) == ("root/IMG/a.jpg", "root/img (1)/a.jpg"), "两文件都完整存在"


def test_dedupe_entry_path_casefold_and_file_form_anchor() -> None:
    """P2-1(worker 层):同 rel_dir 内大小写撞名 `a.tar.gz`/`A.tar.gz` → (1) 递增;
    文件侧 splitext 形态不变(④ 回归锚);ZIP 根退化分支同语义;manifest 异态
    携带 IMG/img 双 rel_dir 时完整路径 casefold 兜底。"""
    used: set[str] = set()
    assert _dedupe_entry_path("d", "a.tar.gz", used) == "d/a.tar.gz"
    # 文件侧保持 splitext(最后一段点)行为不变 = Windows 文件复制语义(现状正确;
    # 指令 ④ 示例 `a (1).tar.gz` 与其自身「保持 splitext 不变」矛盾,以规范表述为准)
    assert _dedupe_entry_path("d", "a.tar.gz", used) == "d/a.tar (1).gz", "文件侧形态回归锚"
    assert _dedupe_entry_path("d2", "a.jpg", used) == "d2/a.jpg"
    assert _dedupe_entry_path("d2", "a.jpg", used) == "d2/a (1).jpg", "单点扩展名 file (1).ext"
    assert _dedupe_entry_path("d", "A.tar.gz", used) == "d/A.tar (2).gz", "casefold 撞名顺延"
    assert _dedupe_entry_path("", "a.jpg", used) == "a.jpg"
    assert _dedupe_entry_path("", "A.jpg", used) == "A (1).jpg", "ZIP 根退化分支同语义"
    used2: set[str] = set()
    assert _dedupe_entry_path("IMG", "a.jpg", used2) == "IMG/a.jpg"
    assert _dedupe_entry_path("img", "a.jpg", used2) == "img/a (1).jpg", (
        "跨 rel_dir 大小写撞名兜底,两文件都完整存在"
    )


# ─── _write_zip_dir_entry ─────────────────────────────────────────────────────
def test_write_zip_dir_entry_readable_as_directory() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        _write_zip_dir_entry(zf, "根夹/空夹/", set())
    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
        infos = zf.infolist()
    assert [i.filename for i in infos] == ["根夹/空夹/"]
    info = infos[0]
    assert info.is_dir(), "zipfile 读回为目录条目"
    assert (info.external_attr >> 16) & 0o777 == 0o755, "drwxr-xr-x"
    assert info.external_attr & 0x10, "DOS 目录位"


def test_write_zip_dir_entry_idempotent_and_skips_empty() -> None:
    buf = io.BytesIO()
    used_dirs: set[str] = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        _write_zip_dir_entry(zf, "d", used_dirs)
        _write_zip_dir_entry(zf, "d/", used_dirs)  # 尾斜杠归一后幂等
        _write_zip_dir_entry(zf, "", used_dirs)    # 空串忽略
    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
        assert zf.namelist() == ["d/"]


# ─── _append_asset rel_dir 路径正确性 ─────────────────────────────────────────
async def test_append_asset_rel_dir_normal_file(tmp_path: Any) -> None:
    a = mk_asset("photo.jpg")
    s3 = FakeS3(objects={a.minio_key: b"\xff\xd8jpeg"})
    zip_path = tmp_path / "t.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        n, raw = await _append_asset(
            zf, s3, a, tmp_path, set(),
            _livp_download_base_name, _pick_livp_entries, rel_dir="根夹/子夹",
        )
    assert (n, raw) == (1, 0)
    with zipfile.ZipFile(zip_path) as zf:
        assert zf.namelist() == ["根夹/子夹/photo.jpg"]


async def test_append_asset_rel_dir_livp_members_same_dir(tmp_path: Any) -> None:
    a = mk_asset("IMG_0001.livp", tags={})
    a.tags["download_zip_key"] = f"derivatives/{a.id}/livp.zip"
    s3 = FakeS3(objects={
        a.minio_key: b"PK\x03\x04forbidden-source",
        f"derivatives/{a.id}/livp.zip": _derivative_zip_bytes(
            _tiny_jpeg(), b"\x00\x00\x00\x18ftypmp42",
        ),
    })
    zip_path = tmp_path / "t.zip"
    used: set[str] = set()
    with zipfile.ZipFile(zip_path, "w") as zf:
        n, raw = await _append_asset(
            zf, s3, a, tmp_path, used,
            _livp_download_base_name, _pick_livp_entries, rel_dir="根夹",
        )
    assert (n, raw) == (2, 0), "livp 解包成员 jpg+mp4 计 2 条"
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
    assert "根夹/IMG_0001.jpg" in names and "根夹/IMG_0001.mp4" in names, (
        f"成员落同 rel_dir: {names!r}"
    )
    assert not any(n.lower().endswith(".zip") for n in names), "不得嵌套 zip"


async def test_append_asset_rel_dir_livp_not_ready_falls_back_raw(tmp_path: Any) -> None:
    a = mk_asset("IMG_0001.livp", tags={"download_zip_failed": "boom"})
    s3 = FakeS3(objects={a.minio_key: b"PK\x03\x04rawlivp"})
    zip_path = tmp_path / "t.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        n, raw = await _append_asset(
            zf, s3, a, tmp_path, set(),
            _livp_download_base_name, _pick_livp_entries, rel_dir="d",
        )
    assert (n, raw) == (1, 1), "未就绪回落原始 .livp,兜底位计 1"
    with zipfile.ZipFile(zip_path) as zf:
        # 基名沿用 _livp_download_base_name(剥 .livp 尾缀)—— 与扁平批量包回落形态一致
        assert zf.namelist() == ["d/IMG_0001"]


async def test_append_asset_default_rel_dir_flat_unchanged(tmp_path: Any) -> None:
    a = mk_asset("photo.jpg")
    s3 = FakeS3(objects={a.minio_key: b"\xff\xd8jpeg"})
    zip_path = tmp_path / "t.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        await _append_asset(zf, s3, a, tmp_path, set(),
                            _livp_download_base_name, _pick_livp_entries)
    with zipfile.ZipFile(zip_path) as zf:
        assert zf.namelist() == ["photo.jpg"], "缺省 rel_dir = 扁平批量包原形态"


# ─── worker:generate_archive_download_zip ─────────────────────────────────────
async def test_worker_manifest_missing_fails_with_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    a = mk_asset("a.jpg")
    key = "0123456789abcdef"
    token = "tok-manifest"
    user_id = str(uuid.uuid4())
    redis = FakeRedis()
    seed_locks(redis, user_id, key, token)
    s3 = FakeS3(objects={a.minio_key: b"x"})
    patch_archive_worker(monkeypatch, rows=[a], s3=s3)

    out = await generate_archive_download_zip({"redis": redis}, user_id, token, "ms-proj", key)

    assert out["status"] == "failed" and out["error"] == "manifest_missing"
    assert s3.upload_calls == [], "不出包"
    assert redis.alive(f"batchzip:fail:{key}"), "失败标记衔接端点 failed/retry 通道"
    assert not redis.alive(f"batchzip:active:{user_id}"), "清 per-user 锁"
    assert not redis.alive(f"batchzip:keygate:{key}"), "清 per-key 闸"


async def test_worker_success_rel_dirs_empty_dirs_and_unlock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    normal = mk_asset("photo.jpg")
    livp = mk_asset("IMG_0001.livp", tags={})
    livp.tags["download_zip_key"] = f"derivatives/{livp.id}/livp.zip"
    key = "fedcba9876543210"
    token = "tok-arch"
    user_id = str(uuid.uuid4())
    redis = FakeRedis()
    seed_locks(redis, user_id, key, token)
    seed_manifest(redis, key, [
        (str(normal.id), "根夹/子夹"),
        (str(livp.id), "根夹/子夹"),
    ], ["根夹/空夹", "根夹/空夹"])  # 重复空目录条目应幂等
    s3 = FakeS3(objects={
        normal.minio_key: b"\xff\xd8jpeg",
        livp.minio_key: b"PK\x03\x04forbidden-source",
        f"derivatives/{livp.id}/livp.zip": _derivative_zip_bytes(
            _tiny_jpeg(), b"\x00\x00\x00\x18ftypmp42",
        ),
    })
    patch_archive_worker(monkeypatch, rows=[normal, livp], s3=s3)

    out = await generate_archive_download_zip(
        {"redis": redis}, user_id, token, "ms-proj", key,
    )

    assert out["status"] == "ok" and out["object_key"].endswith(f"{key}.zip")
    assert out["object_key"].startswith("derivatives/batch/")
    up = s3.upload_calls[0]
    assert up["bucket"] == "ms-proj" and up["key"] == f"derivatives/batch/{key}.zip"
    extra = up["ExtraArgs"] or {}
    assert extra.get("ContentType") == "application/zip"
    meta = extra.get("Metadata") or {}
    assert meta.get("kind") == "batch_download_zip", "kind 同时是清理 cron 的删除守卫"
    assert "contained-sha256" in meta
    with zipfile.ZipFile(up["path"]) as zf:
        names = zf.namelist()
        dir_infos = [i for i in zf.infolist() if i.is_dir()]
    assert "根夹/子夹/photo.jpg" in names
    assert "根夹/子夹/IMG_0001.jpg" in names and "根夹/子夹/IMG_0001.mp4" in names
    assert names.count("根夹/空夹/") == 1, "空目录条目保留且幂等"
    assert dir_infos and dir_infos[0].external_attr & 0x10
    assert not redis.alive(f"batchzip:active:{user_id}"), "成功清 per-user 锁"
    assert not redis.alive(f"batchzip:keygate:{key}"), "成功清 per-key 闸"
    assert not redis.alive(f"batchzip:fail:{key}"), "成功不得写失败标记"


async def test_worker_all_rows_deleted_no_empty_zip(monkeypatch: pytest.MonkeyPatch) -> None:
    a = mk_asset("a.jpg")
    key = "aaaaaaaaaaaaaaaa"
    token = "tok-gone"
    user_id = str(uuid.uuid4())
    redis = FakeRedis()
    seed_locks(redis, user_id, key, token)
    seed_manifest(redis, key, [(str(a.id), "d")], ["d/empty"])
    s3 = FakeS3(objects={})
    patch_archive_worker(monkeypatch, rows=[], s3=s3)  # 打包途中行全删

    out = await generate_archive_download_zip({"redis": redis}, user_id, token, "ms-proj", key)

    assert out["status"] == "failed" and out["entries"] == 0
    assert s3.upload_calls == [], "written==0 不产空包"
    assert redis.alive(f"batchzip:fail:{key}")
    assert not redis.alive(f"batchzip:active:{user_id}")


async def test_worker_lock_lost_no_fail_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    a = mk_asset("a.jpg")
    key = "bbbbbbbbbbbbbbbb"
    token = "tok-old"
    user_id = str(uuid.uuid4())
    redis = FakeRedis()
    seed_locks(redis, user_id, key, "tok-successor")  # 后继 job 已落新闸
    seed_manifest(redis, key, [(str(a.id), "d")], [])
    s3 = FakeS3(objects={a.minio_key: b"x"})
    patch_archive_worker(monkeypatch, rows=[a], s3=s3)

    out = await generate_archive_download_zip({"redis": redis}, user_id, token, "ms-proj", key)

    assert out["status"] == "lock_lost"
    assert s3.get_calls == [], "锁失主不取流"
    assert not redis.alive(f"batchzip:fail:{key}"), "失败语义归 token 持有者,不误标"
    cur = redis.store.get(f"batchzip:keygate:{key}")
    assert cur is not None and "tok-successor" in cur[0], "后继锁不被误删"


def test_archive_job_registration() -> None:
    """注册面:generate_archive_download_zip 与扁平批量打包同规格
    (timeout=1800 / max_tries=1;共享 _PACK_SEMAPHORE 不重设)。"""
    fns = {getattr(f, "name", None): f for f in WorkerSettings.functions}
    f = fns.get("generate_archive_download_zip")
    assert f is not None, "WorkerSettings.functions 缺 generate_archive_download_zip"
    assert getattr(f, "max_tries", None) == 1
    assert getattr(f, "timeout_s", None) == 1800


# ─── service 纯逻辑 ───────────────────────────────────────────────────────────
def test_service_canonical_archive_selection() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    sig = canonical_archive_selection([b, a, a], [])
    assert sig["f"] == sorted({str(a), str(b)}) and sig["a"] == []
    assert sig == canonical_archive_selection([a, b], [])
    assert archive_audited_key("u1", sig) == archive_audited_key("u1", sig), "同选集同键"
    assert archive_audited_key("u1", sig) != archive_audited_key("u1", {"f": [], "a": sig["f"]})
    assert archive_audited_key("u1", sig).startswith("batchzip:audited:u1:sel:")


def test_service_archive_filename_rules() -> None:
    name = archive_filename(1, 0, "精修:夹")
    assert name.startswith("精修_夹_") and name.endswith(".zip"), "单夹用清洗后根夹名"
    assert "打包下载_2个文件夹_3个文件_" in archive_filename(2, 3, None)
    assert "打包下载_2个文件夹_" in archive_filename(2, 0, None), "散选为 0 省略文件段"
    assert "打包下载_5个文件_" in archive_filename(0, 5, None), "夹为 0 省略夹段"


def test_service_schema_bounds() -> None:
    body = {"folder_ids": [uuid.uuid4() for _ in range(200)]}
    assert ArchiveDownloadLinkIn(**body).folder_ids
    with pytest.raises(ValidationError):
        ArchiveDownloadLinkIn(folder_ids=[], asset_ids=[])
    with pytest.raises(ValidationError):
        ArchiveDownloadLinkIn(folder_ids=[uuid.uuid4() for _ in range(201)], asset_ids=[])
    assert len(ArchiveDownloadLinkIn(
        folder_ids=[], asset_ids=[uuid.uuid4() for _ in range(1000)],
    ).asset_ids) == 1000
    with pytest.raises(ValidationError):
        ArchiveDownloadLinkIn(folder_ids=[], asset_ids=[uuid.uuid4() for _ in range(1001)])
    out = ArchiveDownloadLinkOut(status="packing", key="k", filename="f.zip")
    assert out.total_files == 0 and out.skipped_no_permission == []


def test_service_manifest_and_record_payloads() -> None:
    manifest = archive_manifest_payload([("a", "d"), ("b", "")], ["d/empty"])
    assert manifest["entries"] == [
        {"asset_id": "a", "rel_dir": "d"}, {"asset_id": "b", "rel_dir": ""},
    ]
    assert manifest["empty_dirs"] == ["d/empty"]
    aid = str(uuid.uuid4())
    denied = str(uuid.uuid4())
    record = archive_record_payload(
        selection_sig={"f": ["f1"], "a": [aid]},
        bucket="ms-proj", key="k", filename="f.zip",
        entries=[(aid, "d")], empty_dirs=["d/empty"],
        skipped_no_permission=[denied], skipped_missing_count=1,
        livp_raw_count=2, total_files=1,
    )
    assert record["entries"] == [[aid, "d"]]
    assert record["selection_sig"] == {"f": ["f1"], "a": [aid]}
    out = archive_out_from_record("packing", "k", record, retry_after=7)
    assert out.status == "packing" and out.retry_after_seconds == 7
    assert out.total_files == 1 and out.skipped_no_permission_count == 1
    assert out.skipped_no_permission == [uuid.UUID(denied)]


def test_service_out_from_record_caps_ids_and_prefers_actual() -> None:
    skipped = [str(uuid.uuid4()) for _ in range(60)]
    record = archive_record_payload(
        selection_sig={"f": [], "a": ["a"]}, bucket="b", key="k", filename="f",
        entries=[("a", "")], empty_dirs=[], skipped_no_permission=skipped,
        skipped_missing_count=0, livp_raw_count=3, total_files=1,
    )
    out = archive_out_from_record("ready", "k", record)
    assert out.skipped_no_permission_count == 60, "计数回全量"
    assert len(out.skipped_no_permission) == 50, "id 回显最多前 50(防侧信道放大)"
    record["livp_raw_count_actual"] = 9
    out2 = archive_out_from_record("ready", "k", record)
    assert out2.livp_raw_count == 9, "job 回写实际计数优先"


def test_service_prune_nested_roots() -> None:
    f1 = mk_folder("F1")
    f2 = mk_folder("F2", parent=f1.id)
    f3 = mk_folder("F3")
    by_id = {str(r.id): r for r in (f1, f2, f3)}
    kept = _prune_nested_roots(by_id, [str(f2.id), str(f1.id), str(f3.id)])
    assert kept == [str(f1.id), str(f3.id)], "嵌套根 F2 被剔除,顺序保持传入序"
    # 环防御:互为父子的脏数据不崩 —— 互指祖先按嵌套语义双剔除(防御性收敛为
    # 空选集,后续由「没有可下载文件」400 兜底)
    f4 = mk_folder("F4")
    f5 = mk_folder("F5", parent=f4.id)
    f4.parent_folder_id = f5.id
    by2 = {str(r.id): r for r in (f4, f5)}
    assert _prune_nested_roots(by2, [str(f4.id), str(f5.id)]) == []


def _assign(rows: list[SimpleNamespace], roots: list[str],
            viewable: set[str], *, admin: bool = False) -> dict[str, str]:
    by_id = {str(r.id): r for r in rows}
    return _assign_rel_dirs(roots, by_id, by_children(rows), viewable, is_system_admin=admin)


def test_service_assign_rel_dirs_sanitize_and_sibling_dedupe() -> None:
    root = mk_folder("项目:根")
    c1 = mk_folder("图:", parent=root.id)
    c2 = mk_folder("图?", parent=root.id)
    c3 = mk_folder("CON", parent=root.id)
    rels = _assign([root, c1, c2, c3], [str(root.id)], set())
    assert rels[str(root.id)] == "项目_根", "根夹非法字符清洗"
    assert rels[str(c1.id)] == "项目_根/图_"
    assert rels[str(c2.id)] == "项目_根/图_ (1)", "同级清洗后撞名 (1) 递增"
    assert rels[str(c3.id)] == "项目_根/CON_", "Windows 保留名加 _"


def test_service_assign_rel_dirs_truncates_unviewable_sensitive_branch() -> None:
    root = mk_folder("root")
    sens = mk_folder("秘密夹", parent=root.id, is_sensitive=True)
    orphan = mk_folder("孤儿", parent=sens.id)
    ok_sens = mk_folder("可见敏感夹", parent=root.id, is_sensitive=True)
    under_ok = mk_folder("正常子夹", parent=ok_sens.id)
    rels = _assign(
        [root, sens, orphan, ok_sens, under_ok], [str(root.id)],
        {str(ok_sens.id)},  # 只有「可见敏感夹」有 can_view
    )
    assert str(sens.id) not in rels, "无 can_view 敏感夹整支截断"
    assert str(orphan.id) not in rels, "其后代(历史孤儿)不展开 —— 零结构泄露"
    assert rels[str(ok_sens.id)] == "root/可见敏感夹"
    assert rels[str(under_ok.id)] == "root/可见敏感夹/正常子夹"
    admin_rels = _assign([root, sens, orphan], [str(root.id)], set(), admin=True)
    assert str(orphan.id) in admin_rels, "系统 admin 直通"
    closure = _descendant_closure([str(root.id)], by_children(
        [root, sens, orphan, ok_sens, under_ok],
    ))
    assert str(orphan.id) in closure, "闭包含敏感后代(预查用)"


def test_service_select_archive_empty_dirs() -> None:
    root = mk_folder("root")
    files = mk_folder("files", parent=root.id)          # 子树有已入包文件
    empty = mk_folder("empty", parent=root.id)
    deep_empty = mk_folder("deep-empty", parent=empty.id)
    nopass = mk_folder("nopass", parent=root.id)
    rows = (root, files, empty, deep_empty, nopass)
    rels = {
        str(root.id): "root",
        str(files.id): "root/files",
        str(empty.id): "root/empty",
        str(deep_empty.id): "root/empty/deep-empty",
        str(nopass.id): "root/nopass",
    }
    folder_ok = {
        str(files.id): True, str(empty.id): True,
        str(deep_empty.id): True, str(nopass.id): False,
    }
    parent_of = {str(f.id): (str(f.parent_folder_id) if f.parent_folder_id is not None else None)
                 for f in rows}
    empties = select_archive_empty_dirs(
        rels, folder_ok, {str(files.id)}, parent_of, is_system_admin=False,
    )
    assert empties == ["root/empty", "root/empty/deep-empty"], (
        "子树无文件 + can_download True 才保留"
    )
    assert "root" not in empties, "后代有已入包文件的祖先目录不重复保留"
    assert "root/files" not in empties and "root/nopass" not in empties, (
        "有文件目录与无下载权限目录均不进空目录条目"
    )


def test_service_select_archive_empty_dirs_cap_500() -> None:
    rows = {f"i{n}": f"d{n}" for n in range(600)}
    folder_ok = dict.fromkeys(rows, True)
    empties = select_archive_empty_dirs(
        rows, folder_ok, set(), {}, is_system_admin=False,
    )
    assert len(empties) == 500, "最多保留 500 条空目录"
    assert empties == sorted(empties), "sorted 确定性"


def test_service_subtree_packed_marks_ancestors() -> None:
    marked = _subtree_packed_ids({"c"}, {"a": None, "b": "a", "c": "b"})
    assert marked == {"a", "b", "c"}, "从有文件的目录向上累祖"


class FakePermissions:
    """PermissionsService 替身:预置允许集 (object_type:object_id);记录 check 调用。"""

    def __init__(self, ok: set[str]) -> None:
        self.ok = ok
        self.calls: list[tuple[str, str, str]] = []

    async def check(
        self, *, user_subject: str, relation: str, object_type: str, object_id: str,
        current_time: Any = None,
    ) -> bool:
        self.calls.append((relation, object_type, object_id))
        return f"{object_type}:{object_id}" in self.ok


def _folder_rows(fids: list[str], *, sensitive: bool = False) -> dict[str, Any]:
    return {f: SimpleNamespace(id=uuid.UUID(f), is_sensitive=sensitive) for f in fids}


async def test_service_layered_folder_hit_passes_all_without_asset_checks() -> None:
    f1 = str(uuid.uuid4())
    perms = FakePermissions({f"folder:{f1}"})
    folder_ok, denied = await _layered_can_download(
        perms, "user:u", is_system_admin=False,
        folder_rows=_folder_rows([f1]),
        assets_by_folder={f1: ["a1", "a2"]},
        max_files=1000,
    )
    assert folder_ok[f1] is True and denied == []
    relations = {(c[0], c[1], c[2]) for c in perms.calls}
    assert relations == {("can_download", "folder", f1)}, "只查 folder,零资产级 check 放大"


async def test_service_layered_folder_miss_degrades_to_per_asset() -> None:
    f1 = str(uuid.uuid4())
    perms = FakePermissions({"asset:a1"})  # explicit_downloader 命中 a1
    folder_ok, denied = await _layered_can_download(
        perms, "user:u", is_system_admin=False,
        folder_rows=_folder_rows([f1]),
        assets_by_folder={f1: ["a1", "a2"]},
        max_files=1000,
    )
    assert folder_ok[f1] is False
    assert denied == ["a2"], "残留降级单资产 check,未过者归 denied"
    assert ("can_download", "asset", "a1") in {
        (c[0], c[1], c[2]) for c in perms.calls
    }, "单文件 explicit_downloader 依然生效"


async def test_service_layered_sensitive_folder_uses_sensitive_object_type() -> None:
    f1 = str(uuid.uuid4())
    perms = FakePermissions({f"sensitive_folder:{f1}"})
    folder_ok, _ = await _layered_can_download(
        perms, "user:u", is_system_admin=False,
        folder_rows=_folder_rows([f1], sensitive=True),
        assets_by_folder={f1: ["a1"]},
        max_files=1000,
    )
    assert folder_ok[f1] is True
    assert ("can_download", "sensitive_folder", f1) in {
        (c[0], c[1], c[2]) for c in perms.calls
    }


async def test_service_layered_fast_breaker_over_max_files() -> None:
    f1, f2 = str(uuid.uuid4()), str(uuid.uuid4())
    perms = FakePermissions({f"folder:{f1}", f"folder:{f2}"})
    with pytest.raises(HTTPException) as ei:
        await _layered_can_download(
            perms, "user:u", is_system_admin=False,
            folder_rows=_folder_rows([f1, f2]),
            assets_by_folder={f1: [f"a{i}" for i in range(6)],
                              f2: [f"b{i}" for i in range(6)]},
            max_files=10,
        )
    assert ei.value.status_code == 400, "folder 级放行数超限快速熔断(12 > 10)"


async def test_service_layered_residual_guardrail_skips_asset_checks() -> None:
    f1 = str(uuid.uuid4())
    perms = FakePermissions(set())  # folder 不命中
    residual = [f"a{i}" for i in range(31)]
    _folder_ok, denied = await _layered_can_download(
        perms, "user:u", is_system_admin=False,
        folder_rows=_folder_rows([f1]),
        assets_by_folder={f1: residual},
        max_files=10,
    )
    assert denied == residual, "残留 > max_files*3 直接限制(防滥用护栏)"
    assert not any(c[1] == "asset" for c in perms.calls), "不做逐资产 OpenFGA 放大"


async def test_service_layered_admin_shortcut() -> None:
    f1 = str(uuid.uuid4())
    perms = FakePermissions(set())
    folder_ok, denied = await _layered_can_download(
        perms, "user:u", is_system_admin=True,
        folder_rows=_folder_rows([f1]),
        assets_by_folder={f1: ["a1"]},
        max_files=1000,
    )
    assert folder_ok == {f1: True} and denied == []
    assert perms.calls == [], "系统 admin 直通零调用"


async def test_service_audit_archive_denied_setnx_dedup() -> None:
    redis = FakeRedis()
    writes: list[dict[str, Any]] = []

    class FakeAudit:
        async def write(self, **kw: Any) -> None:
            writes.append(kw)

    user = SimpleNamespace(id=uuid.uuid4())
    sig = {"f": ["f1"], "a": []}
    denied = [str(uuid.uuid4()), str(uuid.uuid4())]
    await audit_archive_denied(redis, FakeAudit(), user, sig, denied, {"request_ip": "1.2.3.4"})
    assert len(writes) == 2
    assert writes[0]["event_type"] == "download_denied"
    assert writes[0]["details"]["kind"] == "archive_zip"
    await audit_archive_denied(redis, FakeAudit(), user, sig, denied, None)
    assert len(writes) == 2, "同选集轮询复评被 SETNX 去重"
    await audit_archive_denied(redis, FakeAudit(), user, {"f": ["f2"], "a": []}, denied, None)
    assert len(writes) == 4, "不同选集各自首评"
