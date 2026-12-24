"""OpenFGA SDK wrapper — iter a1 重构 (v4 model);#148 subject 切本地 UUID。

subject 约定(#148 / ADR-0007 起):
- user:<users.id UUID>            — 本地用户(不再用飞书 open_id)
- group:<本地 groups.id UUID>#member — 本地用户组(groups 表,#148 新建)
- organization:<tenant_key>        — 组织(不变)

#154:department 轴写入已下线(ADR-0007),只保留读路径
(存量 department tuples 原样保留;USER_DIRECT_RELATIONS 里 ("department","member")
用于 revoke_user_completely 兜底清理)。

低层接口接 raw subject string("user:<uuid>"),允许 user / group#member 等任意主体。
高层 helpers:bootstrap_* + add/remove_project_subject + grant_folder_explicit_subject +
invite_sensitive_folder + grant_explicit_download(asset 级临时下载)。

参 v4 model:material-storage/poc/openfga/store.fga.yaml
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Literal

from openfga_sdk import OpenFgaClient
from openfga_sdk.client.configuration import ClientConfiguration
from openfga_sdk.client.models import (
    ClientCheckRequest,
    ClientListObjectsRequest,
    ClientTuple,
    ClientWriteRequest,
)
from openfga_sdk.client.models.list_users_request import ClientListUsersRequest
from openfga_sdk.models import FgaObject, RelationshipCondition
from openfga_sdk.models.user_type_filter import UserTypeFilter

from app.settings import Settings

log = logging.getLogger(__name__)

# user 可作直接 subject 的 (type, relation) 全集(model v4 + #150 group)。
# revoke_user_completely 靠它枚举删干净;conditional tuple 无 context 时
# list_objects 不返回(自动过期),符合"撤权限"语义。
USER_DIRECT_RELATIONS: tuple[tuple[str, str], ...] = (
    ("organization", "admin"),
    ("organization", "member"),
    # ("organization", "project_creator"):防御性补项(方案 §2.5)—— UI 只写
    # 组主体,user 直授留口未启用;该 (type, relation) 未部署时
    # revoke_user_completely 的 list_objects 会异常并被 continue 容错,不炸
    ("organization", "project_creator"),
    # ("organization", "folder_template_manager"):同款防御性补项(目录模板方案
    # §3.3,照 project_creator 先例)—— UI 只写组主体,user 直授留口未启用;
    # 未部署时同样被 continue 容错,不炸
    ("organization", "folder_template_manager"),
    # ("organization", "artist_account_creator"):同款防御性补项(艺人账号内嵌方案
    # §3.3,照 project_creator 先例)—— UI 只写组主体,user 直授留口未启用;
    # 未部署时同样被 continue 容错,不炸
    ("organization", "artist_account_creator"),
    # ("organization", "project_deleter"):防御性补项补齐既有缺口(艺人账号内嵌方案
    # §3.3 顺带)—— project_deleter 自 2026-10-10 上线以来一直无防御项(folder-templates
    # 方案当时明确「不扩大范围处理」遗留至今),本次触达同一常量,一行补齐恢复
    # 「每个组级 flag 都有防御项」不变量;未部署时同样被 continue 容错,不炸
    ("organization", "project_deleter"),
    # ("organization", "file_deleter"):组级「删除文件/文件夹」开关防御项(2026-10-16
    # 组删除授权,照 project_deleter 先例维持「每个组级 flag 都有防御项」不变量);
    # 未部署时同样被 continue 容错,不炸
    ("organization", "file_deleter"),
    # ("organization", "stats_viewer"):组级「统计面板」父开关防御项(2026-11-06
    # 统计面板方案 §3.2,照 file_deleter 先例维持「每个组级 flag 都有防御项」
    # 不变量);未部署时同样被 continue 容错,不炸
    ("organization", "stats_viewer"),
    # ("organization", "usage_stats_viewer"):组级「使用统计」子开关防御项(同上)
    ("organization", "usage_stats_viewer"),
    # ("organization", "upload_stats_viewer"):组级「文件上传数量统计」子开关防御项(同上)
    ("organization", "upload_stats_viewer"),
    # ("organization", "duplicate_cleaner"):组级「重复文件检测与清理」开关防御项
    # (2026-12-24 项目重复文件清理方案 §5.3,照 file_deleter 先例维持「每个组级
    # flag 都有防御项」不变量);未部署时同样被 continue 容错,不炸
    ("organization", "duplicate_cleaner"),
    ("department", "member"),
    ("group", "member"),
    ("project", "admin"),
    ("project", "viewer"),
    ("project", "downloader"),
    ("project", "uploader"),
    ("project", "explicit_downloader"),
    ("folder", "explicit_viewer"),
    ("folder", "explicit_downloader"),
    ("folder", "explicit_uploader"),
    ("sensitive_folder", "invited_viewer"),
    ("sensitive_folder", "invited_downloader"),
    ("sensitive_folder", "explicit_invited_viewer"),
    ("sensitive_folder", "explicit_invited_downloader"),
    ("asset", "explicit_downloader"),
)


# project 三轴 + admin
ProjectRole = Literal["admin", "viewer", "downloader", "uploader"]
# folder 子级 explicit grant 三种(business 层 enforce 仅 level-1 folder)
FolderExplicit = Literal["explicit_viewer", "explicit_downloader", "explicit_uploader"]
# sensitive folder 邀请两级
SensitiveInviteLevel = Literal["viewer", "downloader"]


def fmt_subject(kind: Literal["user", "group"], id_: str) -> str:
    """通用 subject 字符串(group 自动加 #member 后缀,user 不加;#154:department 下线)。"""
    if kind == "group":
        return f"{kind}:{id_}#member"
    return f"{kind}:{id_}"


def is_already_exists_error(e: BaseException) -> bool:
    """判定 OpenFGA 写异常是否为「重复 tuple」。

    不匹配完整报错文案:openfga 镜像未固定版本,400 文案同时含 "already exists"
    与 "already existed" 且随版本可能漂移(PR #176 review P1-1)。
    改为 SDK 异常类型(400 ValidationException)+ 两者稳定公共子串 "already exist";
    非 400 类(网络 / 5xx)不视作重复,继续上抛。
    """
    from openfga_sdk.exceptions import ValidationException

    return isinstance(e, ValidationException) and "already exist" in str(e).lower()


def is_not_exists_error(e: BaseException) -> bool:
    """判定 OpenFGA 写异常是否为「被删 tuple 不存在」(stale 重复撤销)。

    与 is_already_exists_error 对称:SDK 400 ValidationException + 稳定公共子串
    "does not exist";非 400 类(网络 / 5xx)不视作不存在,继续上抛。
    """
    from openfga_sdk.exceptions import ValidationException

    return isinstance(e, ValidationException) and "does not exist" in str(e).lower()


class PermissionsService:
    def __init__(self, settings: Settings):
        self._settings = settings
        config = ClientConfiguration(
            api_url=settings.openfga_api_url,
            store_id=settings.openfga_store_id,
            authorization_model_id=settings.openfga_model_id,
        )
        self._client = OpenFgaClient(config)

    async def close(self) -> None:
        await self._client.close()

    # ───────────────────────── 低层 check / list ──────────────────────────────
    async def check(
        self,
        *,
        user_subject: str,                       # e.g. "user:<users.id UUID>" 或 "group:<gid>#member"
        relation: str,
        object_type: str,
        object_id: str,
        current_time: datetime | None = None,
    ) -> bool:
        ctx = {"current_time": (current_time or datetime.now(timezone.utc)).isoformat()}
        resp = await self._client.check(
            ClientCheckRequest(
                user=user_subject,
                relation=relation,
                object=f"{object_type}:{object_id}",
                context=ctx,
            )
        )
        return resp.allowed

    async def list_objects(
        self,
        *,
        user_subject: str,
        relation: str,
        object_type: str,
        current_time: datetime | None = None,
    ) -> list[str]:
        """user 可达的 type=object_type 的 ID 列表(stripped prefix)。"""
        ctx = {"current_time": (current_time or datetime.now(timezone.utc)).isoformat()}
        resp = await self._client.list_objects(
            ClientListObjectsRequest(
                user=user_subject,
                relation=relation,
                type=object_type,
                context=ctx,
            )
        )
        prefix = f"{object_type}:"
        return [obj.removeprefix(prefix) for obj in resp.objects if obj.startswith(prefix)]

    async def list_users_with_relation(
        self,
        *,
        object_type: str,
        object_id: str,
        relation: str,
        current_time: datetime | None = None,
    ) -> list[str]:
        """对某 object 拥有指定 relation 的 type=user 的 ID 列表(users.id UUID 字符串)。"""
        ctx = {"current_time": (current_time or datetime.now(timezone.utc)).isoformat()}
        resp = await self._client.list_users(
            ClientListUsersRequest(
                object=FgaObject(type=object_type, id=object_id),
                relation=relation,
                user_filters=[UserTypeFilter(type="user")],
                context=ctx,
            )
        )
        out: list[str] = []
        for u in resp.users:
            obj = getattr(u, "object", None)
            uid = getattr(obj, "id", None) if obj else None
            if uid:
                out.append(uid)
        return out

    async def read_all_tuples(
        self,
        *,
        object_type: str,
        object_id: str,
        relation: str | None = None,
    ) -> list[tuple[str, str, str]]:
        """读某 object 上全部 tuple,跟随 continuation_token 翻页聚合(方案 §3.1)。

        OpenFGA read 单页有上限(全库现无翻页先例,此处封装首例):project 在
        initial_grants 直通写后最多 50 条 * 4 角色 + 既有授权,可超一页,
        不翻页会静默漏尾页。relation 传 None = 不过滤(项目现有 tuples 差集用);
        定向读(组列表的 project_creator flag 回显)传 relation 后量小单页即回,
        但同样走本工具免两套写法。

        返回 (user, relation, object) 三元组列表。
        """
        from openfga_sdk.models import ReadRequestTupleKey
        out: list[tuple[str, str, str]] = []
        continuation_token: str | None = None
        while True:
            key = ReadRequestTupleKey(  # type: ignore[no-untyped-call]
                object=f"{object_type}:{object_id}",
                **({"relation": relation} if relation is not None else {}),
            )
            # SDK options 值类型是宽联合,dict 不变式下收窄成 dict[str, str] 会撞 mypy arg-type
            opts: dict[str, int | str] = (
                {"continuation_token": continuation_token} if continuation_token else {}
            )
            resp = await self._client.read(key, options=opts or None)
            for t in resp.tuples:
                out.append((t.key.user, t.key.relation, t.key.object))
            token: str | None = resp.continuation_token or None
            if token is None:
                break
            continuation_token = token
        return out

    # ───────────────────────── bootstrap ──────────────────────────────────────
    async def bootstrap_project(
        self, *, project_id: str, organization_tenant_key: str, creator_user_id: str
    ) -> None:
        """create_project 后调用:写 project→org 关系 + 创建者 admin。"""
        await self._client.write(
            ClientWriteRequest(
                writes=[
                    ClientTuple(
                        user=f"organization:{organization_tenant_key}",
                        relation="org",
                        object=f"project:{project_id}",
                    ),
                    ClientTuple(
                        user=f"user:{creator_user_id}",
                        relation="admin",
                        object=f"project:{project_id}",
                    ),
                ]
            )
        )

    async def bootstrap_folder(
        self, *, folder_id: str, parent_type: Literal["project", "folder"], parent_id: str
    ) -> None:
        await self._client.write(
            ClientWriteRequest(
                writes=[
                    ClientTuple(
                        user=f"{parent_type}:{parent_id}",
                        relation="parent",
                        object=f"folder:{folder_id}",
                    )
                ]
            )
        )

    async def swap_folder_parent_tuple(
        self,
        *,
        folder_id: str,
        project_id: str,
        old_parent_folder_id: str | None,
        new_parent_folder_id: str | None,
    ) -> str:
        """原子交换 folder 的 parent tuple(W4/W5 reparent;方案 §5.2)。

        单次 ClientWriteRequest(writes=[新 parent], deletes=[旧 parent]) —— OpenFGA
        Write API 单请求事务生效。删/写分两次调用在 move 场景不适用:写新失败 =
        子树按旧图授权或失 parent 不可见,删旧失败 = 双父残留,均是静默权限漂移。

        旧 tuple 形态 read-then-delete 精确匹配(先例 assets purge 的 tuple 清理):
        嵌套子夹建夹时 parent_type 恒写 "folder"(folders.py bootstrap 分支),即便
        旧父是 sensitive 也按 `folder:<旧父>` 拼 —— 按旧父 is_sensitive 改拼
        `sensitive_folder:` 会删空,配合吞错惯例即静默残留第二父授权。读到的
        parent tuple 集合为空(历史孤儿断链,无 tuple 可删)则只写新不删旧 ——
        OpenFGA Write 整包原子,删不存在的 tuple 报 is_not_exists 且连写一起不落;
        读失败时按移动方向构造兜底(一级 = `project:<pid>`),兜底 tuple 实际
        不存在(is_not_exists)自动降级为只写新。

        返回 "ok" 或 "failed: <err>":调用方已 DB commit,FGA 失败不得 500 误导重试,
        内部重试 3 次后把结果交调用方记入 folder_moved 审计 details。
        """
        new_user = (
            f"project:{project_id}" if new_parent_folder_id is None
            else f"folder:{new_parent_folder_id}"
        )
        new_tup = ClientTuple(
            user=new_user, relation="parent", object=f"folder:{folder_id}",
        )
        old_tups: list[ClientTuple] | None = None
        try:
            rows = await self.read_all_tuples(
                object_type="folder", object_id=folder_id, relation="parent",
            )
            old_tups = [ClientTuple(user=u, relation=r, object=o) for u, r, o in rows]
        except Exception as e:
            log.warning("read old parent tuples fail folder=%s err=%s", folder_id, e)
        if old_tups is None:
            # 读失败兜底:按移动方向构造(嵌套旧父即便 sensitive 也按 folder: 拼,
            # 写入口径恒 folder:);实际不存在则下方 is_not_exists 降级只写新
            old_user = (
                f"project:{project_id}" if old_parent_folder_id is None
                else f"folder:{old_parent_folder_id}"
            )
            old_tups = [ClientTuple(
                user=old_user, relation="parent", object=f"folder:{folder_id}",
            )]
        last_err: Exception | None = None
        for _ in range(3):
            try:
                await self._client.write(ClientWriteRequest(
                    writes=[new_tup], deletes=old_tups or None,
                ))
                return "ok"
            except Exception as e:
                last_err = e
                log.warning("swap folder parent tuple fail folder=%s err=%s", folder_id, e)
                if old_tups and is_not_exists_error(e):
                    old_tups = []  # 旧 tuple 不存在(孤儿断链)→ 降级只写新 parent
        return f"failed: {last_err}"

    async def bootstrap_sensitive_folder(
        self, *, folder_id: str, project_id: str
    ) -> None:
        """sensitive folder 限挂 project(model v4 已 enforce)。"""
        await self._client.write(
            ClientWriteRequest(
                writes=[
                    ClientTuple(
                        user=f"project:{project_id}",
                        relation="parent",
                        object=f"sensitive_folder:{folder_id}",
                    )
                ]
            )
        )

    async def bootstrap_asset(
        self,
        *,
        asset_id: str,
        parent_type: Literal["folder", "sensitive_folder"],
        parent_id: str,
    ) -> None:
        await self._client.write(
            ClientWriteRequest(
                writes=[
                    ClientTuple(
                        user=f"{parent_type}:{parent_id}",
                        relation="parent",
                        object=f"asset:{asset_id}",
                    )
                ]
            )
        )

    # ───────────────────────── project subject 管理 ───────────────────────────
    async def add_project_subject(
        self, *, project_id: str, subject: str, role: ProjectRole
    ) -> None:
        """加 project 级 subject(viewer/downloader/uploader/admin)。

        subject 通常通过 fmt_subject() 构造,例如:
          add_project_subject(pid, fmt_subject('group', grp_id), 'downloader')
          add_project_subject(pid, fmt_subject('user', user_id), 'admin')
        """
        await self._client.write(
            ClientWriteRequest(
                writes=[
                    ClientTuple(user=subject, relation=role, object=f"project:{project_id}")
                ]
            )
        )

    async def remove_project_subject(
        self, *, project_id: str, subject: str, role: ProjectRole
    ) -> None:
        await self._client.write(
            ClientWriteRequest(
                deletes=[
                    ClientTuple(user=subject, relation=role, object=f"project:{project_id}")
                ]
            )
        )

    async def add_project_subjects_bulk(
        self, *, project_id: str, tuples: list[tuple[str, str]]
    ) -> None:
        """批量写 project tuples(方案 §3.1 默认模板直通用)。

        tuples 为 (subject, role) 对;调用方保证单次 ≤100(OpenFGA write 上限内分块,
        常量在 default_grants.py)。批量 write 是原子的:块内任一 tuple 已存在则
        整块失败 —— 调用方捕获 is_already_exists_error 后将该块降级为逐条写,
        直接整块跳过会丢块内其余合法 tuple。
        """
        await self._client.write(
            ClientWriteRequest(
                writes=[
                    ClientTuple(user=subject, relation=role, object=f"project:{project_id}")
                    for subject, role in tuples
                ]
            )
        )

    # ───────────────────────── folder explicit grant(仅一级)─────────────────
    # #129:folder.explicit_* 加 non_expired_grant condition;
    # duration_seconds=None → 100 年 grant_duration("视为永久"),保持 FolderGrantsPanel 语义
    _PERMANENT_GRANT_SECONDS = 100 * 365 * 24 * 3600  # 100 年

    async def grant_folder_explicit_subject(
        self, *, folder_id: str, subject: str, kind: FolderExplicit,
        duration_seconds: int | None = None,
    ) -> None:
        seconds = duration_seconds if duration_seconds is not None else self._PERMANENT_GRANT_SECONDS
        grant_time = datetime.now(timezone.utc).isoformat()
        tup = ClientTuple(
            user=subject, relation=kind, object=f"folder:{folder_id}",
            condition=RelationshipCondition(
                name="non_expired_grant",
                context={"grant_time": grant_time, "grant_duration": f"{seconds}s"},
            ),
        )
        try:
            await self._client.write(ClientWriteRequest(writes=[tup]))
        except Exception as e:
            # 'tuple already existed' → 先删后写(刷新 condition.grant_time)
            if is_already_exists_error(e):
                try:
                    await self._client.write(ClientWriteRequest(deletes=[
                        ClientTuple(user=subject, relation=kind, object=f"folder:{folder_id}")
                    ]))
                except Exception:  # noqa: BLE001
                    pass
                await self._client.write(ClientWriteRequest(writes=[tup]))
            else:
                raise

    async def revoke_folder_explicit_subject(
        self, *, folder_id: str, subject: str, kind: FolderExplicit
    ) -> None:
        await self._client.write(
            ClientWriteRequest(
                deletes=[
                    ClientTuple(user=subject, relation=kind, object=f"folder:{folder_id}")
                ]
            )
        )

    # ───────────────────────── sensitive folder 邀请 ──────────────────────────
    async def invite_to_sensitive_folder(
        self,
        *,
        sensitive_folder_id: str,
        subject: str,                            # user / group#member
        level: SensitiveInviteLevel,             # viewer / downloader
        duration_seconds: int | None = None,    # None = 永久;int = 时间限定
    ) -> None:
        permanent = duration_seconds is None
        relation = (
            ("invited_" if permanent else "explicit_invited_") + level
        )
        if permanent:
            tup = ClientTuple(
                user=subject, relation=relation,
                object=f"sensitive_folder:{sensitive_folder_id}",
            )
        else:
            grant_time = datetime.now(timezone.utc).isoformat()
            tup = ClientTuple(
                user=subject, relation=relation,
                object=f"sensitive_folder:{sensitive_folder_id}",
                condition=RelationshipCondition(
                    name="non_expired_grant",
                    context={
                        "grant_time": grant_time,
                        "grant_duration": f"{duration_seconds}s",
                    },
                ),
            )
        await self._client.write(ClientWriteRequest(writes=[tup]))
        log.info("invite sensitive_folder=%s subject=%s level=%s ttl=%s",
                 sensitive_folder_id, subject, level,
                 f"{duration_seconds}s" if duration_seconds else "permanent")

    async def revoke_sensitive_folder_invite(
        self,
        *,
        sensitive_folder_id: str,
        subject: str,
        level: SensitiveInviteLevel,
        permanent: bool,
    ) -> None:
        relation = ("invited_" if permanent else "explicit_invited_") + level
        await self._client.write(
            ClientWriteRequest(
                deletes=[
                    ClientTuple(
                        user=subject, relation=relation,
                        object=f"sensitive_folder:{sensitive_folder_id}",
                    )
                ]
            )
        )

    # ───────────────────────── 离职闭环 ────────────────────────────────────────
    async def revoke_user_completely(self, user_id: str) -> int:
        """删某 user 所有 tuple(离职 / 禁用触发)。

        OpenFGA read 不支持纯 user 过滤(必须带 object),故按
        USER_DIRECT_RELATIONS 逐 (type, relation) list_objects 找候选对象,
        再全键 read 验证后批量删除 —— 避免把 group#member 派生来的对象也误删。
        """
        from openfga_sdk.models import ReadRequestTupleKey
        deletes: list[ClientTuple] = []
        for obj_type, relation in USER_DIRECT_RELATIONS:
            try:
                objs = await self.list_objects(
                    user_subject=f"user:{user_id}",
                    relation=relation,
                    object_type=obj_type,
                )
            except Exception:
                continue  # 该 type/relation 不在已部署 model 里 → 跳过
            for oid in objs:
                try:
                    resp = await self._client.read(ReadRequestTupleKey(  # type: ignore[no-untyped-call]
                        user=f"user:{user_id}", relation=relation,
                        object=f"{obj_type}:{oid}",
                    ))
                except Exception:
                    continue
                for t in resp.tuples:
                    deletes.append(ClientTuple(
                        user=t.key.user, relation=t.key.relation, object=t.key.object,
                    ))
        if not deletes:
            return 0
        BATCH = 50
        total = 0
        for i in range(0, len(deletes), BATCH):
            await self._client.write(ClientWriteRequest(deletes=deletes[i : i + BATCH]))
            total += len(deletes[i : i + BATCH])
        log.info("revoke_user_completely user=%s deleted=%d", user_id, total)
        return total

    # ───────────────────────── organization 同步 ──────────────────────────────
    async def add_user_to_organization(
        self, *, organization_tenant_key: str, user_id: str
    ) -> None:
        """user 登录时加入 org member。"""
        await self._client.write(
            ClientWriteRequest(
                writes=[
                    ClientTuple(
                        user=f"user:{user_id}",
                        relation="member",
                        object=f"organization:{organization_tenant_key}",
                    )
                ]
            )
        )

    async def add_org_relation(
        self, *, organization_tenant_key: str, subject: str, relation: str
    ) -> None:
        """写 organization:<tenant_key> 上的 (subject, relation) tuple。

        组级开关(organization#project_creator,方案 §2.2)用;subject 经
        fmt_subject() 构造(如 group:<gid>#member)。重复写由调用方按
        is_already_exists_error 幂等处理。
        """
        await self._client.write(
            ClientWriteRequest(
                writes=[
                    ClientTuple(
                        user=subject,
                        relation=relation,
                        object=f"organization:{organization_tenant_key}",
                    )
                ]
            )
        )

    async def remove_org_relation(
        self, *, organization_tenant_key: str, subject: str, relation: str
    ) -> None:
        """删 organization:<tenant_key> 上的 (subject, relation) tuple(方案 §2.2)。

        被删 tuple 不存在(stale 重复撤销 / 组本就未置位)→ 幂等 no-op 吞
        is_not_exists_error(同 remove_project_member 口径);其他异常上抛。
        """
        try:
            await self._client.write(
                ClientWriteRequest(
                    deletes=[
                        ClientTuple(
                            user=subject,
                            relation=relation,
                            object=f"organization:{organization_tenant_key}",
                        )
                    ]
                )
            )
        except Exception as e:
            if not is_not_exists_error(e):
                raise

    # ───────────────────────── admin 判定 helpers ────────────────────────────
    async def is_org_admin(self, *, user_id: str, organization_tenant_key: str) -> bool:
        """是否企业管理员(organization.admin)。"""
        return await self.check(
            user_subject=f"user:{user_id}",
            relation="admin",
            object_type="organization",
            object_id=organization_tenant_key,
        )

    async def is_org_project_creator(
        self, *, user_id: str, organization_tenant_key: str
    ) -> bool:
        """FGA 半边:organization#project_creator check(组开关经 group#member 展开)。

        这是 check 半边而已 —— 应用层守门 / /me 的完整口径 =
        is_org_admin 或本方法(系统 admin 恒可建,方案 §2.3)。
        """
        return await self.check(
            user_subject=f"user:{user_id}",
            relation="project_creator",
            object_type="organization",
            object_id=organization_tenant_key,
        )

    async def is_org_project_deleter(
        self, *, user_id: str, organization_tenant_key: str
    ) -> bool:
        """FGA 半边:organization#project_deleter check(组开关经 group#member 展开)。

        仿 is_org_project_creator(2026-10-10 F6 项目逻辑删除):应用层守门 /
        /me 的完整口径 = is_org_admin 或本方法(系统 admin 恒可删,需求 D2)。
        """
        return await self.check(
            user_subject=f"user:{user_id}",
            relation="project_deleter",
            object_type="organization",
            object_id=organization_tenant_key,
        )

    async def is_org_file_deleter(
        self, *, user_id: str, organization_tenant_key: str
    ) -> bool:
        """FGA 半边:organization#file_deleter check(组开关经 group#member 展开)。

        仿 is_org_project_deleter(2026-10-16 删除文件/文件夹权限授予用户组):
        本方法只是 check 半边 —— 应用层守门完整口径 = is_system_admin 或 对象级
        can_admin 或 (本方法 且 对象 can_view 且非 sensitive),即「授权且可见」
        (需求决策 #2),组织开关分支一律不穿透 sensitive(决策 #3);/me 回显
        口径 = is_system_admin 或本方法(不含 org admin 直通,F9)。
        """
        return await self.check(
            user_subject=f"user:{user_id}",
            relation="file_deleter",
            object_type="organization",
            object_id=organization_tenant_key,
        )

    async def is_org_duplicate_cleaner(
        self, *, user_id: str, organization_tenant_key: str
    ) -> bool:
        """FGA 半边:organization#duplicate_cleaner check(组开关经 group#member 展开)。

        仿 is_org_file_deleter(2026-12-24 项目重复文件清理方案 §5.3):本方法只是
        check 半边 —— 应用层守门完整口径 = is_system_admin 或 (本方法 且 对象
        can_view 且非 admin 另排除 sensitive 目录);/me 回显口径 =
        is_system_admin 或本方法(不含 org admin 直通,与 file_deleter 同款)。
        """
        return await self.check(
            user_subject=f"user:{user_id}",
            relation="duplicate_cleaner",
            object_type="organization",
            object_id=organization_tenant_key,
        )

    async def is_org_folder_template_manager(
        self, *, user_id: str, organization_tenant_key: str
    ) -> bool:
        """FGA 半边:organization#folder_template_manager check(组开关经 group#member 展开)。

        仿 is_org_project_creator(2026-10-10 目录模板):应用层写守门 / /me 的
        完整口径 = is_org_admin 或本方法(系统 admin 恒可管,方案 §3.3);
        读门 require_folder_templates_reader 另含 is_org_project_creator 支。
        """
        return await self.check(
            user_subject=f"user:{user_id}",
            relation="folder_template_manager",
            object_type="organization",
            object_id=organization_tenant_key,
        )

    async def is_org_artist_account_creator(
        self, *, user_id: str, organization_tenant_key: str
    ) -> bool:
        """FGA 半边:organization#artist_account_creator check(组开关经 group#member 展开)。

        仿 is_org_project_creator(2026-10-13 艺人账号内嵌方案 §3.3):应用层写守门
        / /me 的完整口径 = is_org_admin 或本方法(系统 admin 恒可);POST /projects
        端点内的组合能力校验另含 is_org_project_creator 支(§4.1 阶段 2)。
        """
        return await self.check(
            user_subject=f"user:{user_id}",
            relation="artist_account_creator",
            object_type="organization",
            object_id=organization_tenant_key,
        )

    async def is_org_stats_viewer(
        self, *, user_id: str, organization_tenant_key: str
    ) -> bool:
        """FGA 半边:organization#stats_viewer check(组开关经 group#member 展开)。

        仿 is_org_project_creator(2026-11-06 统计面板方案 §3.2):本方法只是
        check 半边 —— /me 回显的完整口径 = is_org_admin 或本方法(父 flag 仅控
        面板入口,不单独授任何数据);两个子 flag(usage/upload_stats_viewer)
        的应用层守门完整口径另合取本方法(父∧子,防不一致 tuple,合取判定在
        deps.py 层单一 helper,不进 permissions 层)。
        """
        return await self.check(
            user_subject=f"user:{user_id}",
            relation="stats_viewer",
            object_type="organization",
            object_id=organization_tenant_key,
        )

    async def is_org_usage_stats_viewer(
        self, *, user_id: str, organization_tenant_key: str
    ) -> bool:
        """FGA 半边:organization#usage_stats_viewer check(组开关经 group#member 展开)。

        仿 is_org_stats_viewer(2026-11-06 统计面板方案 §3.2):应用层守门 /
        /me 的完整口径 = is_org_admin 或(stats_viewer 且本方法)—— 父∧子合取,
        不一致 tuple(「子开父关」)下接口不可达,安全性单调。
        """
        return await self.check(
            user_subject=f"user:{user_id}",
            relation="usage_stats_viewer",
            object_type="organization",
            object_id=organization_tenant_key,
        )

    async def is_org_upload_stats_viewer(
        self, *, user_id: str, organization_tenant_key: str
    ) -> bool:
        """FGA 半边:organization#upload_stats_viewer check(组开关经 group#member 展开)。

        仿 is_org_stats_viewer(2026-11-06 统计面板方案 §3.2):应用层守门 /
        /me 的完整口径 = is_org_admin 或(stats_viewer 且本方法)—— 父∧子合取,
        与 usage_stats_viewer 侧同构、相互独立。
        """
        return await self.check(
            user_subject=f"user:{user_id}",
            relation="upload_stats_viewer",
            object_type="organization",
            object_id=organization_tenant_key,
        )

    async def has_any_project_admin(self, *, user_id: str) -> bool:
        """user 是否对任意 project 有 can_admin(管理后台 polish 用)。"""
        ids = await self.list_objects(
            user_subject=f"user:{user_id}",
            relation="can_admin",
            object_type="project",
        )
        return len(ids) > 0

    async def add_user_to_group(self, *, group_id: str, user_id: str) -> None:
        await self._client.write(
            ClientWriteRequest(
                writes=[
                    ClientTuple(
                        user=f"user:{user_id}",
                        relation="member",
                        object=f"group:{group_id}",
                    )
                ]
            )
        )

    async def remove_user_from_group(self, *, group_id: str, user_id: str) -> None:
        """从组移除成员:删 group:<id>#member tuple(#150 本地组管理用)。"""
        await self._client.write(
            ClientWriteRequest(
                deletes=[
                    ClientTuple(
                        user=f"user:{user_id}",
                        relation="member",
                        object=f"group:{group_id}",
                    )
                ]
            )
        )

    async def list_group_member_tuples(self, group_id: str) -> list[tuple[str, str, str]]:
        """group 对象上全部 tuple 的 (user, relation, object) — 删组时清理用。

        只列以 group:<id> 为 *object* 的 member tuple(成员关系);
        group#member 作为 *subject* 出现在 project/folder 上的引用按 department 处理
        惯例(ADR-0007:存量 tuple 保留原样)不回收。
        """
        from openfga_sdk.models import ReadRequestTupleKey
        resp = await self._client.read(ReadRequestTupleKey(  # type: ignore[no-untyped-call]
            object=f"group:{group_id}"))
        return [
            (t.key.user, t.key.relation, t.key.object)
            for t in resp.tuples
            if t.key.relation == "member" and t.key.user.startswith("user:")
        ]

    # ───────────────────────── 时间限定下载 grant(approval download)─────────
    async def grant_explicit_download(
        self,
        *,
        user_id: str,
        object_type: Literal["project", "asset", "folder"],
        object_id: str,
        duration_seconds: int,
    ) -> None:
        """审批通过的临时下载 grant — project / folder / asset 三级。
        #129: 加 folder(model 已 condition 化,跟 project/asset 一致)。

        到期自动失效(non_expired_grant condition,无需 cron 清理)。

        重复 grant(同 user+object 已存在)→ 先 delete 再 write 新的(更新 grant_time)。
        """
        grant_time = datetime.now(timezone.utc).isoformat()
        new_tuple = ClientTuple(
            user=f"user:{user_id}",
            relation="explicit_downloader",
            object=f"{object_type}:{object_id}",
            condition=RelationshipCondition(
                name="non_expired_grant",
                context={
                    "grant_time": grant_time,
                    "grant_duration": f"{duration_seconds}s",
                },
            ),
        )
        try:
            await self._client.write(ClientWriteRequest(writes=[new_tuple]))
        except Exception as e:
            # 'tuple already existed' → 先删后写(刷新 condition.grant_time)
            if is_already_exists_error(e):
                try:
                    await self._client.write(ClientWriteRequest(deletes=[
                        ClientTuple(
                            user=f"user:{user_id}",
                            relation="explicit_downloader",
                            object=f"{object_type}:{object_id}",
                        )
                    ]))
                except Exception:  # noqa: BLE001
                    pass
                await self._client.write(ClientWriteRequest(writes=[new_tuple]))
            else:
                raise
        log.info("grant explicit_download user=%s %s=%s ttl=%ds",
                 user_id, object_type, object_id, duration_seconds)

    async def revoke_explicit_download(
        self,
        *,
        user_id: str,
        object_type: Literal["project", "asset"],
        object_id: str,
    ) -> None:
        await self._client.write(
            ClientWriteRequest(
                deletes=[
                    ClientTuple(
                        user=f"user:{user_id}",
                        relation="explicit_downloader",
                        object=f"{object_type}:{object_id}",
                    )
                ]
            )
        )


async def create_permissions_service(settings: Settings) -> PermissionsService:
    svc = PermissionsService(settings)
    try:
        await svc._client.read_authorization_models()
    except Exception as e:
        log.warning("OpenFGA init check failed: %s", e)
    return svc
