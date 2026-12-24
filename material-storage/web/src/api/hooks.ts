/** react-query hooks — 包 ms-api endpoints。*/
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback } from 'react';
import { http } from './client';
import type { DownloadVariant } from '../lib/asset-download';
import type {
  AdminBaiduTask,
  AdminBaiduTaskDetail,
  AdminBaiduTaskFilesPage,
  AdminBaiduTasksPage,
  AdminPatToken,
  AdminPatTokenListResponse,
  Approval,
  ApprovalAction,
  ApprovalTargetType,
  ApplyDefaultResult,
  Asset,
  AssetBatchMoveResult,
  AssetBatchPrefixResult,
  AssetList,
  BatchPrefixAction,
  BaiduBackupTask,
  BaiduBinding,
  BaiduNetdiskFoldersOut,
  BaiduReviveOut,
  BaiduTaskFilesPage,
  BaiduTasksPage,
  ClaimableUsersOut,
  CreateProjectBody,
  DirectoryGroup,
  DirectoryGroupMember,
  DirectoryUser,
  DirectoryUserCreateOut,
  DirectoryUserDetail,
  DirectoryUserUpdateIn,
  DirectoryUsersPage,
  DeletedProjectsPage,
  DownloadLink,
  DuplicateCleanIn,
  DuplicateCleanOut,
  DuplicateScanStartOut,
  DuplicateScanStatusOut,
  Folder,
  FolderSearchResult,
  FolderTemplate,
  FolderTemplateEntry,
  FolderUpdateIn,
  GrantEntry,
  GrantTemplate,
  McpChannelConfig,
  McpSettingsOut,
  Me,
  NotificationsList,
  PatTokenCreated,
  PatTokenListResponse,
  Project,
  ProjectCreated,
  RiskIpUnlockOut,
  RiskLocksOut,
  SearchResult,
  ShareCreateOut,
  ShareResolve,
  Subscription,
  SubscriptionChannel,
  TrashAssets,
  UserBrief,
} from './types';

// ─── auth ──────────────────────────────────────────────────────────────────
export const useMe = () =>
  useQuery({
    queryKey: ['me'],
    queryFn: async () => (await http.get<Me>('/api/v1/auth/me')).data,
    retry: false,
  });

// #149: 本地账号密码登录(成功置 cookie;must_change_password=true 时前端强制改密)
export const useLocalLogin = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: { username: string; password: string }) =>
      (await http.post<{
        status: string;
        user_id: string;
        name: string;
        must_change_password: boolean;
      }>('/api/v1/auth/local/login', body)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['me'] }),
  });
};

// #149: 修改密码(旧密码 + 新密码;新密码需过服务端策略)
export const useChangePassword = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: { old_password: string; new_password: string }) =>
      (await http.post<{ status: string }>('/api/v1/auth/change-password', body)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['me'] }),
  });
};

// ─── 手机号绑定 / 短信找回密码(2026-11-20 方案 §5.2 契约)───────────────────
// 契约钉死:send-code 按 HTTP 200 判成功(勿引入 202);429/502 错误体顶层并列
// retry_after(部分携带),页面层读 err.response.data.retry_after 决定倒计时初值。

// 登录态发验证码(绑定/换绑场景):200 {retry_after};400 格式 / 403 PAT /
// 409 已被占用 / 429 冷却·配额(带 retry_after)/ 502 发送失败 / 503 未配置
export const useSendPhoneCode = () =>
  useMutation({
    mutationFn: async (body: { phone: string }) =>
      (await http.post<{ retry_after: number }>('/api/v1/account/phone/send-code', body)).data,
  });

// 登录态绑定/换绑(D1:只凭短信验证码):200 {phone};400 格式/码错/过期 /
// 403 PAT / 429 码作废 / 409 并发占用 / 503 未配置
export const useBindPhone = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: { phone: string; code: string }) =>
      (await http.post<{ phone: string }>('/api/v1/account/phone/bind', body)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['me'] }),
  });
};

// 公开发验证码(找回密码场景):200 {retry_after};400 格式 / 400「无法发送验证码」
// (未绑定/已禁用,不解释原因)/ 429 冷却·配额(带 retry_after)/ 502 / 503 未配置
export const useResetSendCode = () =>
  useMutation({
    mutationFn: async (body: { phone: string }) =>
      (await http.post<{ retry_after: number }>('/api/v1/auth/phone/reset/send-code', body)).data,
  });

// 公开确认重置(D2:系统随机密码一次性展示 + 首登强制再改):
// 200 {username, email, name, new_password}(不落日志);400 码错/过期 /
// 429 已作废 / 503 未配置
export const useResetConfirm = () =>
  useMutation({
    mutationFn: async (body: { phone: string; code: string }) =>
      (await http.post<{
        username: string | null;
        email: string | null;
        name: string;
        new_password: string;
      }>('/api/v1/auth/phone/reset/confirm', body)).data,
  });

// ─── projects ──────────────────────────────────────────────────────────────
export const useProjects = () =>
  useQuery({
    queryKey: ['projects'],
    queryFn: async () => (await http.get<Project[]>('/api/v1/projects')).data,
  });

// 分页拉全通用页大小:GET /projects 默认 limit=100、GET /users 硬上限 100
const ALL_PAGE_LIMIT = 100;

/** 循环 offset 翻页直至取完(末页不足一页即止;依赖后端稳定排序防翻页窗口漂移)。*/
async function fetchAllPages<T>(url: string, params: Record<string, unknown> = {}): Promise<T[]> {
  const out: T[] = [];
  let offset = 0;
  for (;;) {
    const { data } = await http.get<T[]>(url, { params: { ...params, limit: ALL_PAGE_LIMIT, offset } });
    out.push(...data);
    if (data.length < ALL_PAGE_LIMIT) break;
    offset += ALL_PAGE_LIMIT;
  }
  return out;
}

// PR-3: 项目全量拉取(「刷新默认权限」Transfer 数据源)。默认请求 limit=100 会静默
// 截断,这里循环 offset 拉全;系统 admin 分支按 created_at desc 排序,翻页窗口稳定
export const useAllProjects = (enabled = true) =>
  useQuery({
    queryKey: ['projects-all'],
    queryFn: () => fetchAllPages<Project>('/api/v1/projects'),
    enabled,
    staleTime: 30_000,
  });

// PR-2/PR-3: 用户全量拉取(NewProjectModal 权限行 nameById 数据源)。打已放宽的
// GET /api/v1/users(原 directory 端点 require_system_admin 未放宽,组长 403);
// 只回 active 用户,停用主体行显名走短 id 兜底(方案 §3.3,可接受)
export const useAllUsers = (enabled: boolean) =>
  useQuery({
    queryKey: ['users-all'],
    queryFn: () => fetchAllPages<UserBrief>('/api/v1/users'),
    enabled,
    staleTime: 30_000,
  });

export const useProject = (id: string | undefined) =>
  useQuery({
    queryKey: ['project', id],
    queryFn: async () => (await http.get<Project>(`/api/v1/projects/${id}`)).data,
    enabled: !!id,
  });

// ─── 艺人账号内嵌(方案 §4.2/F2)──────────────────────────────────────────────
/** 登录名字符集(与后端 UserCreateIn / username-available Query 同款);输入 rules 共用。*/
export const USERNAME_PATTERN = /^[a-zA-Z0-9._-]+$/;

/** 登录名可用性预检(GET /api/v1/users/username-available)。username 传 null = 不启用;
 * enabled 已前置正则+长度约束(与输入 rules 同款)—— 防停顿在半截非法值时打 422;
 * 停顿 debounce 由调用侧控制。静默口径如实声明:react-query v5 已无 per-query onError,
 * 全局 queryCache.onError(App.tsx)本就跳过 401/403,其余错误(网络/422)全局 toast 兜底
 * —— 预检只是尽力挡,不影响提交期 409 兜底。*/
export const useUsernameAvailable = (username: string | null) =>
  useQuery({
    queryKey: ['username-available', username],
    queryFn: async () =>
      (await http.get<{ available: boolean }>('/api/v1/users/username-available', {
        params: { username },
      })).data,
    enabled: !!username
      && username.length >= 2 && username.length <= 64
      && USERNAME_PATTERN.test(username),
  });

// ─── 项目逻辑删除(§6-§8:深隐藏+可恢复)────────────────────────────────────
// §7:已删除项目分页(q 过 code/name;deleted_at 倒序,带 deleted_by_name)
export const DELETED_PROJECTS_PAGE_SIZE = 20;
export const useDeletedProjects = (
  params: { q?: string; limit?: number; offset?: number } | null,
) =>
  useQuery({
    queryKey: ['projects-deleted', params],
    queryFn: async () =>
      (await http.get<DeletedProjectsPage>('/api/v1/projects/deleted', {
        params: params ?? {},
      })).data,
    enabled: params !== null,
    placeholderData: keepPreviousData,
  });

// §6:DELETE /projects/{id} — 逻辑删除(守门 project_deleter;数据/tuple/桶/分享全不动)。
// 注意:不 invalidate ['project', id] —— 从详情页删除瞬间该 query 的 observer 还挂着,
// 失效会立刻触发一次注定 404 的 GET 并弹全局错误 toast(与 useDeleteFolder 同款取舍);
// 删除后项目从列表消失、详情不可再进入,导航走后缓存自然无人引用
export const useDeleteProject = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (projectId: string) =>
      (await http.delete<{ ok: boolean; project_id: string; deleted_at: string }>(
        `/api/v1/projects/${projectId}`,
      )).data,
    onSuccess: (_d, projectId) => {
      qc.invalidateQueries({ queryKey: ['projects'] });
      qc.invalidateQueries({ queryKey: ['projects-all'] });
      qc.invalidateQueries({ queryKey: ['projects-deleted'] });
      qc.removeQueries({ queryKey: ['project', projectId] });
    },
  });
};

// §8:POST /projects/{id}/restore — 恢复(仅作用于已删除项目,否则 404)
export const useRestoreProject = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (projectId: string) =>
      (await http.post<{ ok: boolean; project_id: string }>(
        `/api/v1/projects/${projectId}/restore`,
      )).data,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['projects'] });
      qc.invalidateQueries({ queryKey: ['projects-all'] });
      qc.invalidateQueries({ queryKey: ['projects-deleted'] });
    },
  });
};

// ─── 项目置顶(方案 §2.3:POST/DELETE /projects/{id}/pin → 204 幂等)───────────
// user 私有偏好(不记审计);端点无响应体,mutationFn 不取 .data。
// 不做乐观更新:成功后失效 ['projects'] / ['projects-all'] 两 key 由后端按
// 「置顶优先 + created_at desc」重取,前端直接渲染返回顺序
export const usePinProject = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (projectId: string) => {
      await http.post(`/api/v1/projects/${projectId}/pin`);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['projects'] });
      qc.invalidateQueries({ queryKey: ['projects-all'] });
    },
  });
};

export const useUnpinProject = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (projectId: string) => {
      await http.delete(`/api/v1/projects/${projectId}/pin`);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['projects'] });
      qc.invalidateQueries({ queryKey: ['projects-all'] });
    },
  });
};

export const useCreateProject = () => {
  const qc = useQueryClient();
  return useMutation({
    // 请求体类型提名导出为 CreateProjectBody(types.ts;艺人账号方案 F1),
    // 响应泛型用 ProjectCreated —— 含一次性 artist_account 回显,GET 列表/详情仍是 Project
    mutationFn: async (body: CreateProjectBody) => {
      const { organization_id, initial_grants, folder_template_id, artist_account, ...rest } = body;
      const payload = {
        ...rest,
        ...(organization_id ? { organization_id } : {}),
        ...(initial_grants && initial_grants.length > 0 ? { initial_grants } : {}),
        ...(folder_template_id ? { folder_template_id } : {}),
        // 艺人账号内嵌(方案 §4.1):不传/undefined 省略字段 = 纯项目创建(现状行为)
        ...(artist_account ? { artist_account } : {}),
      };
      return (await http.post<ProjectCreated>('/api/v1/projects', payload)).data;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['projects'] }),
  });
};

// ─── 项目重复文件检测与清理(2026-12-24 方案 §5.6/§5.7;scan 异步作业化 §4.2/§4.6)─
// 用 POST 而非 GET:scan 会懒计算 SHA-256 并回写 assets.content_hash(有副作用)。
// scan 已异步作业化:POST 只向 arq 队列入队并立即返回 job_id(<1s,根治大项目首扫
// 被客户端 30s axios 超时掐断的问题),哈希计算移入 ms-worker,结果经下方 status
// 端点轮询获取。不自动 invalidate:扫描期间的哈希回写只补缓存列,不改变任何可见
// 列表数据(文件/文件夹集合与排序均不变),打翻 ['assets'] / ['folders'] 缓存反而无意义。
export const useScanProjectDuplicates = (projectId: string) =>
  useMutation({
    mutationFn: async () =>
      (await http.post<DuplicateScanStartOut>(
        `/api/v1/projects/${projectId}/duplicates/scan`,
      )).data,
  });

// GET scan/status/{job_id} — 扫描作业状态轮询(§4.2):running 每 2s 重查,终态
// (done/failed/not_found)自动停;data 为 null(首轮网络失败/5xx,此后 data 恒为
// undefined)也按 2s 续查,解除「首查即错后轮询死锁」(jobId 为 null = 未入队/
// 弹窗已关,enabled 不发请求)。
export const useScanProjectDuplicatesStatus = (projectId: string, jobId: string | null) =>
  useQuery({
    queryKey: ['project-duplicate-scan-status', projectId, jobId],
    queryFn: async () =>
      (await http.get<DuplicateScanStatusOut>(
        `/api/v1/projects/${projectId}/duplicates/scan/status/${jobId}`,
      )).data,
    enabled: !!jobId,
    // data == null(首轮失败)与 running 都续 2s;终态 false 停
    refetchInterval: (query) =>
      (query.state.data == null || query.state.data.state === 'running' ? 2_000 : false),
  });

// 清理成功后失效 ['assets'] 与 ['folders']:物理删除改变文件列表与文件夹计数徽标
// (标签合并到保留文件也随 ['assets'] 一起刷新)。clean 保持同步物理删除语义,
// 大项目/慢盘下可能远超 client 全局 30s 超时,该请求单独放大到 600s(per-request
// 覆盖;服务端持锁直至删除完成,超时重试只会吃 409)。
export const useCleanProjectDuplicates = (projectId: string) => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: DuplicateCleanIn) =>
      (await http.post<DuplicateCleanOut>(
        `/api/v1/projects/${projectId}/duplicates/clean`,
        body,
        { timeout: 600_000 },
      )).data,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['assets'] });
      qc.invalidateQueries({ queryKey: ['folders'] });
    },
  });
};

// ─── folders ───────────────────────────────────────────────────────────────
export const useCreateFolder = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: {
      project_id: string;
      parent_folder_id?: string;
      name: string;
      is_sensitive?: boolean;
      minio_prefix?: string;
    }) => (await http.post<Folder>('/api/v1/folders', body)).data,
    onSuccess: (_d, vars) => qc.invalidateQueries({ queryKey: ['folders', vars.project_id] }),
  });
};

export const useFolders = (projectId: string | undefined) =>
  useQuery({
    queryKey: ['folders', projectId],
    queryFn: async () =>
      (await http.get<Folder[]>('/api/v1/folders', { params: { project_id: projectId } })).data,
    enabled: !!projectId,
  });

// 删除文件夹(仅空文件夹;后端 enforce can_admin + 无子夹/无文件)
// 注意:不 invalidate ['folder', id] —— 删除成功瞬间该 query 的 observer 还挂在
// 已删 folder 上,失效/移除会立刻触发一次注定 404 的 GET;导航走后缓存自然无人引用
export const useDeleteFolder = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { folder_id: string; project_id: string }) => {
      await http.delete(`/api/v1/folders/${args.folder_id}`);
    },
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ['folders', vars.project_id] });
    },
  });
};

export const useFolder = (folderId: string | undefined) =>
  useQuery({
    queryKey: ['folder', folderId],
    queryFn: async () => (await http.get<Folder>(`/api/v1/folders/${folderId}`)).data,
    enabled: !!folderId,
  });

// ─── W4/W5:目录改名 / 移动(六项优化 2026-10-17)────────────────────────────
// 同端点 PATCH /folders/{id} 双语义(name / parent_folder_id 至少传一),前端拆两入口:
// 重命名弹窗 / 拖拽+「移动到」。后端 D1-B 重算子树 minio_prefix → ['folders', projectId]
// 整树失效(null 与值两个 key 都覆盖:invalidate 前缀 ['folders'] 只带 projectId 时
// 恰好命中本项目的 list 缓存);['folder', id] 刷新单条 my_can_* / prefix;
// ['assets'] 系一并失效(列表页 folder header 挂 prefix 展示)。
export const useRenameFolder = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { folder_id: string; name: string; project_id: string }) => {
      const body: FolderUpdateIn = { name: args.name };
      return (await http.patch<Folder>(`/api/v1/folders/${args.folder_id}`, body)).data;
    },
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ['folders', vars.project_id] });
      qc.invalidateQueries({ queryKey: ['folder', vars.folder_id] });
      qc.invalidateQueries({ queryKey: ['assets'] });
    },
  });
};

// parent_folder_id 显式 null = 移为项目一级(合法方向,§5.2);sensitive 源禁移动、
// 目标 sensitive 及其子树禁 —— 三句式在 FolderTree allowDrop / MoveFolderModal 预判,
// 后端 enforce 为准(409/400 反探测文案)
export const useMoveFolder = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      folder_id: string;
      parent_folder_id: string | null;
      project_id: string;
    }) => {
      const body: FolderUpdateIn = { parent_folder_id: args.parent_folder_id };
      return (await http.patch<Folder>(`/api/v1/folders/${args.folder_id}`, body)).data;
    },
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ['folders', vars.project_id] });
      qc.invalidateQueries({ queryKey: ['folder', vars.folder_id] });
      qc.invalidateQueries({ queryKey: ['assets'] });
    },
  });
};

export const useInviteFolder = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      folder_id: string;
      user_id?: string;      // users.id UUID(#148 起)
      group_id?: string;
      level: 'viewer' | 'downloader';
      duration_seconds?: number;
    }) => {
      const { folder_id, ...body } = args;
      await http.post(`/api/v1/folders/${folder_id}/invite`, body);
    },
    onSuccess: (_data, vars) => {
      qc.invalidateQueries({ queryKey: ['folder', vars.folder_id] });
      qc.invalidateQueries({ queryKey: ['folder-members', vars.folder_id] });
    },
  });
};

export const useRevokeFolder = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      folder_id: string;
      subject: string;             // 完整 "user:xxx" / "group:xxx#member"
      level: 'viewer' | 'downloader';
      permanent: boolean;
    }) => {
      await http.delete(`/api/v1/folders/${args.folder_id}/invite`, {
        params: {
          subject: args.subject,
          level: args.level,
          permanent: args.permanent,
        },
      });
    },
    onSuccess: (_data, vars) => {
      qc.invalidateQueries({ queryKey: ['folder', vars.folder_id] });
      qc.invalidateQueries({ queryKey: ['folder-members', vars.folder_id] });
    },
  });
};

// ─── assets ────────────────────────────────────────────────────────────────
// 服务端分页(page/pageSize 进 queryKey,各页独立缓存);上传/删除等失效走
// ['assets'] 前缀,天然命中所有页。placeholderData 保旧页,翻页不白屏。
export const ASSETS_PAGE_SIZE = 30;
export const useAssets = (
  folderId: string | undefined,
  page = 1,
  pageSize: number = ASSETS_PAGE_SIZE,
) =>
  useQuery({
    queryKey: ['assets', folderId, page, pageSize],
    queryFn: async () =>
      (await http.get<AssetList>('/api/v1/assets', {
        params: { folder_id: folderId, limit: pageSize, offset: (page - 1) * pageSize },
      })).data,
    enabled: !!folderId,
    placeholderData: keepPreviousData,
  });

// 盲搜跳转定位(方案 §4.1):UUID 格式门禁共用常量。URL ?asset= 是任意原文 ——
// 畸形串直接打后端是注定 422 的调用(还会触发全局错误 toast);FolderDetailPage
// 的滚动选择器拼接也靠它挡 querySelector SyntaxError。本页与 hook 两处共用。
export const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// 定位探测独立 hook,不复用 useAssets:limit=1 的探测结果混进
// ['assets', folderId, page, pageSize] 页缓存会把「目标页」误当「第 1 页」。
export const useLocateAsset = (folderId?: string, assetId?: string | null) =>
  useQuery({
    queryKey: ['assets-locate', folderId, assetId],
    queryFn: async () =>
      (await http.get<AssetList>('/api/v1/assets', {
        params: { folder_id: folderId, locate: assetId, limit: 1 },
      })).data,
    // UUID 格式前置校验:手工改坏的链接不发起请求,走 FolderDetailPage §4.2 失败兜底
    enabled: !!folderId && !!assetId && UUID_RE.test(assetId),
  });

// §3.5:可选 as_attachment —— 移动端直连系统下载器时签 attachment 头(后端可选 body,
// 响应结构不变)。传 assetId 字符串(既有调用)或不传 as_attachment,语义均为内联,零影响。
// livp-download-unpack §3:可选 variant —— 'unpacked' = livp 解包 zip;不传时 body 不带
// variant(后端默认 original),旧语义零变化。404 = 解包版未就绪(由 helper 回落原始)。
export const useDownloadLink = () =>
  useMutation({
    mutationFn: async (vars: string | {
      assetId: string;
      as_attachment?: boolean;
      variant?: DownloadVariant;
    }) => {
      const assetId = typeof vars === 'string' ? vars : vars.assetId;
      // 不传的字段不进 body:as_attachment / variant 缺省时与旧请求体完全一致
      const body = typeof vars === 'object'
        ? {
            ...(vars.as_attachment ? { as_attachment: true as const } : {}),
            ...(vars.variant ? { variant: vars.variant } : {}),
          }
        : {};
      return (await http.post<DownloadLink>(`/api/v1/assets/${assetId}/download-link`, body)).data;
    },
  });

export const useDeleteAsset = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (assetId: string) => {
      await http.delete(`/api/v1/assets/${assetId}`);
    },
    // 软删也进回收站:角标计数(assets-trash)必须一起失效,否则「回收站 N」不更新;
    // 侧栏「子树含文件」实心标记随 ['folders'] 走,软删后活跃计数减,一并失效;
    // 定位缓存(['assets-locate'])一并失效:目标被删后 locate_index 不得再定位成功
    // (方案 §4.1,缓存不过夜)
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['assets'] });
      qc.invalidateQueries({ queryKey: ['assets-trash'] });
      qc.invalidateQueries({ queryKey: ['folders'] });
      qc.invalidateQueries({ queryKey: ['assets-locate'] });
    },
  });
};

// ─── 回收站(软删列表 / 恢复 / 彻底删除)────────────────────────────────────
export const useTrashAssets = (folderId: string | undefined, enabled = true) =>
  useQuery({
    queryKey: ['assets-trash', folderId],
    queryFn: async () =>
      (await http.get<TrashAssets>('/api/v1/assets/trash', { params: { folder_id: folderId } }))
        .data,
    enabled: !!folderId && enabled,
  });

export const useRestoreAsset = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (assetId: string) => {
      await http.post(`/api/v1/assets/${assetId}/restore`);
    },
    // 恢复后活跃计数增,侧栏「子树含文件」实心标记随 ['folders'] 走,一并失效;
    // 恢复会改同夹排序窗口,['assets-locate'] 一并失效(方案 §4.1)
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['assets-trash'] });
      qc.invalidateQueries({ queryKey: ['assets'] });
      qc.invalidateQueries({ queryKey: ['folders'] });
      qc.invalidateQueries({ queryKey: ['assets-locate'] });
    },
  });
};

// 彻底删除:仅对已软删的文件(后端 enforce 两步制)
export const usePurgeAsset = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (assetId: string) => {
      await http.delete(`/api/v1/assets/${assetId}`, { params: { hard: true } });
    },
    // 彻底删除同样让定位目标消失,['assets-locate'] 一并失效(方案 §4.1)
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['assets-trash'] });
      qc.invalidateQueries({ queryKey: ['assets'] });
      qc.invalidateQueries({ queryKey: ['assets-locate'] });
    },
  });
};

// #151: 跨 folder 盲搜(文件名 / 标签 / 备注;后端已按 can_view 过滤)
export const useSearchAssets = (q: string | null) =>
  useQuery({
    queryKey: ['asset-search', q],
    queryFn: async () =>
      (await http.get<SearchResult[]>('/api/v1/assets/search', { params: { q } })).data,
    enabled: !!q && q.trim().length > 0,
  });

// PC 网盘化重构(2026-12-10 方案 §5.2/§5.4 第 12 条):全局文件夹搜索(名称 pg_trgm
// ILIKE;后端已按 can_view + 非敏感祖先链过滤,回填完整路径面包屑与直属文件计数)。
// 写法镜像 useSearchAssets:q 为 null / 空白时 enabled=false 不发请求。
export const useSearchFolders = (q: string | null) =>
  useQuery({
    queryKey: ['search-folders', q],
    queryFn: async () =>
      (await http.get<FolderSearchResult[]>('/api/v1/folders/search', { params: { q } })).data,
    enabled: !!q && q.trim().length > 0,
  });

// #151: 写 user_labels / notes(user_labels 显式传空数组 = 清空)
// labels_mode(PR-1):'merge' = 与 DB 现值取并集(旧值在前);缺省 'replace' 行为不变。
// 批量打标跨页提交未加载 id 时必须 merge,否则后端整条替换会清掉旧标签。
export const useUpdateAssetMeta = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      asset_id: string;
      user_labels?: string[];
      notes?: string;
      labels_mode?: 'merge' | 'replace';
    }) =>
      (await http.patch<Asset>(`/api/v1/assets/${args.asset_id}/meta`, {
        user_labels: args.user_labels,
        notes: args.notes,
        labels_mode: args.labels_mode,
      })).data,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['assets'] });
      qc.invalidateQueries({ queryKey: ['asset-search'] });
    },
  });
};

// PR-1: 批量文件名前缀(加/去前缀)。后端单事务逐 id UPDATE、NFC 两侧归一,
// 尽力而为 + skipped_reasons 对账;单批上限 1000,超出由前端分批顺序调用
export const useBatchPrefix = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: {
      asset_ids: string[];          // 1..1000
      action: BatchPrefixAction;
      prefix: string;               // 1..128,禁 "/" 与控制字符(服务端 NFC 归一后复检)
    }) => (await http.post<AssetBatchPrefixResult>('/api/v1/assets/batch-prefix', body)).data,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['assets'] });
      // 文件名可被盲搜命中,改名后同步失效搜索缓存
      qc.invalidateQueries({ queryKey: ['asset-search'] });
    },
  });
};

// ─── W6 一期:文件批量移动(六项优化 2026-10-17;项目内,key 不迁)──────────────
// 对账恒等式 moved + skipped + fga_pending = 提交数;HTTP 恒 200(FGA 失败不以 500
// 掩盖,fga_pending 清单由后台幂等巡检兜底)。object_key 不动,只 UPDATE folder_id。
// 失效:['assets'](源/目标夹列表两端)+ ['folders', projectId](subtree_file_count
// 两端变化);跨项目一期不做,projectId 恒为当前项目。
export const useBatchMoveAssets = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: {
      asset_ids: string[];          // 1..1000
      target_folder_id: string;
    }) => (await http.post<AssetBatchMoveResult>('/api/v1/assets/batch-move', body)).data,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['assets'] });
      qc.invalidateQueries({ queryKey: ['folders'] });
    },
  });
};

// ─── approvals ─────────────────────────────────────────────────────────────
export const useApprovals = (scope: 'self' | 'all', status?: string) =>
  useQuery({
    queryKey: ['approvals', scope, status],
    queryFn: async () =>
      (await http.get<Approval[]>('/api/v1/approvals', { params: { scope, status } })).data,
  });

export const useCreateApproval = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: {
      target_type: ApprovalTargetType;
      target_id: string;
      action: ApprovalAction;
      duration_seconds?: number;
      reason: string;
      // #112 PR-2: 来自 request-link 落地页时附带 token,backend enforce
      via_link?: string;
    }) => {
      const { via_link, ...rest } = body;
      const params = via_link ? { via_link } : undefined;
      return (await http.post<Approval>('/api/v1/approvals', rest, { params })).data;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['approvals'] }),
  });
};

// ─── request-links (#112) ──────────────────────────────────────────────────
export interface RequestLinkResolve {
  token: string;
  target_type: 'sensitive_folder' | 'asset' | 'project' | 'folder';
  target_id: string;
  target_name: string | null;
  allowed_actions: ('access' | 'download')[];
  expires_at: string;
  inviter_name: string | null;
  receiver_restricted: boolean;
  receiver_match: boolean;
}

export interface RequestLinkCreateOut {
  token: string;
  landing_url: string;
  expires_at: string;
  allowed_actions: string[];
}

export const useCreateRequestLink = () =>
  useMutation({
    mutationFn: async (body: {
      // #129: 加 folder 支持(全链路接通后)
      target_type: 'sensitive_folder' | 'asset' | 'project' | 'folder';
      target_id: string;
      allowed_actions: ('access' | 'download')[];
      receiver_user_id?: string;   // users.id UUID(#148 起)
      ttl_seconds?: number;
    }) => (await http.post<RequestLinkCreateOut>('/api/v1/request-links', body)).data,
  });

export const useResolveRequestLink = (token: string | undefined) =>
  useQuery({
    queryKey: ['request-link', token],
    queryFn: async () =>
      (await http.get<RequestLinkResolve>(`/api/v1/request-links/${token}`)).data,
    enabled: !!token,
    retry: false,
  });

export const useApproveApproval = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { id: string; decision_note?: string }) =>
      (await http.post<Approval>(`/api/v1/approvals/${args.id}/approve`, {
        decision_note: args.decision_note,
      })).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['approvals'] }),
  });
};

export const useRejectApproval = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { id: string; decision_note?: string }) =>
      (await http.post<Approval>(`/api/v1/approvals/${args.id}/reject`, {
        decision_note: args.decision_note,
      })).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['approvals'] }),
  });
};

// ─── share(iter3;#154:飞书 IM 推送下线,纯链接分享)──────────────────────────
export const useShareAsset = () =>
  useMutation({
    mutationFn: async (args: {
      asset_id: string;
      expires_in_seconds: number;
      requires_login?: boolean;
    }) => {
      const { asset_id, ...body } = args;
      return (await http.post<ShareCreateOut>(`/api/v1/share/assets/${asset_id}`, body)).data;
    },
  });

export const useShareFolder = () =>
  useMutation({
    mutationFn: async (args: {
      folder_id: string;
      expires_in_seconds: number;
      requires_login?: boolean;
    }) => {
      const { folder_id, ...body } = args;
      return (await http.post<ShareCreateOut>(`/api/v1/share/folders/${folder_id}`, body)).data;
    },
  });

export const useResolveShare = (token: string | undefined) =>
  useQuery({
    queryKey: ['share', token],
    queryFn: async () => (await http.get<ShareResolve>(`/api/v1/share/${token}`)).data,
    enabled: !!token,
    retry: false,
  });

// ─── directory(#150 本地用户/组管理,admin only)────────────────────────────
// params 传 null = 不启用(挂载但不取数;新建项目弹窗关闭期间不白打请求)。
// §4: 返回 {items,total,limit,offset}(D4 破坏性);limit/offset 进 queryKey 各页独立缓存,
// placeholderData 保旧页,翻页不白屏
export const USERS_PAGE_SIZE = 20;
export const useDirectoryUsers = (
  params: { q?: string; is_active?: boolean; limit?: number; offset?: number } | null = {},
) =>
  useQuery({
    queryKey: ['directory-users', params],
    queryFn: async () =>
      (await http.get<DirectoryUsersPage>('/api/v1/admin/directory/users', {
        params: params ?? {},
      })).data,
    enabled: params !== null,
    placeholderData: keepPreviousData,
  });

export const useCreateUser = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: {
      username: string;
      name: string;
      email?: string;
      // §1: 可选,默认 [];创建成功后逐组加成员双写(≤50,无效组 422 原子失败)
      group_ids?: string[];
    }) => (await http.post<DirectoryUserCreateOut>('/api/v1/admin/directory/users', body)).data,
    // 建用户带组会改组成员计数,组列表一起失效
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['directory-users'] });
      qc.invalidateQueries({ queryKey: ['directory-groups'] });
    },
  });
};

// §2: 用户详情(编辑弹窗回显:含 group_ids/group_names)
export const useDirectoryUserDetail = (userId: string | undefined) =>
  useQuery({
    queryKey: ['directory-user', userId],
    queryFn: async () =>
      (await http.get<DirectoryUserDetail>(`/api/v1/admin/directory/users/${userId}`)).data,
    enabled: !!userId,
  });

// §3: PATCH 用户(name/email/group_ids 全量同步终态;email 显式 null = 清空)。
// 组 diff 加/移成员会改组成员计数与各组成员列表,一并失效
export const useUpdateUser = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { userId: string; body: DirectoryUserUpdateIn }) => {
      const { userId, body } = args;
      return (await http.patch<DirectoryUser>(
        `/api/v1/admin/directory/users/${userId}`, body,
      )).data;
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['directory-users'] });
      qc.invalidateQueries({ queryKey: ['directory-user'] });
      qc.invalidateQueries({ queryKey: ['directory-groups'] });
      qc.invalidateQueries({ queryKey: ['directory-group-members'] });
    },
  });
};

export const useDisableUser = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (userId: string) =>
      (await http.post<DirectoryUser>(`/api/v1/admin/directory/users/${userId}/disable`)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['directory-users'] }),
  });
};

export const useEnableUser = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (userId: string) =>
      (await http.post<DirectoryUser>(`/api/v1/admin/directory/users/${userId}/enable`)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['directory-users'] }),
  });
};

export const useResetUserPassword = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (userId: string) =>
      (await http.post<{ temporary_password: string }>(
        `/api/v1/admin/directory/users/${userId}/reset-password`,
      )).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['directory-users'] }),
  });
};

// W1(2026-10-17): 管理员解锁登录锁定(require_system_admin;照 useDisableUser 同款 invalidate)。
// 后端清 user 维度锁/失败计数(username/email/name 三形态)+ 连带清近 24h 失败 IP 的锁,
// 并写审计 user_login_unlocked;reset-password 端点顺带同款清理。
export const useUnlockUser = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (userId: string) =>
      (await http.post<{
        cleared_user_forms: string[];   // 实际清除的登录名形态(lower 后)
        cleared_ips: string[];          // 连带清除的 IP 锁
        was_locked: boolean;
      }>(`/api/v1/admin/directory/users/${userId}/unlock`)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['directory-users'] }),
  });
};

// ─── 成员认领(2026-12-07 方案 F1-F6;docs/qdev/2026-12-07-member-claim-and-audit-search.md)──
/** GET /admin/directory/users/claimable — 认领成员模糊搜索(F2,仅按 username/name 匹配)。
 *  params 传 null = 未查询初始态(不取数):认领弹窗由「点击查询/回车」置 submittedQ
 *  后才传参,严禁每敲一字发请求;重查同词(认领成功 / 409 并发抢占后)由调用层 refetch。 */
export const useClaimableUsers = (params: { q: string; limit?: number } | null) =>
  useQuery({
    queryKey: ['claimable-users', params],
    queryFn: async () =>
      (await http.get<ClaimableUsersOut>('/api/v1/admin/directory/users/claimable', {
        params: params ?? {},
      })).data,
    enabled: params !== null,
    placeholderData: keepPreviousData,
  });

/** POST /admin/directory/users/{user_id}/claim — 执行认领(created_by → 当前用户,F5)。
 *  成功失效主列表与详情缓存(主列表自动出现该成员);toast 归页面层(照 useUnlockUser
 *  惯例),409 并发抢占提示 + 搜索结果重查由 ClaimMemberModal 处理。 */
export const useClaimMember = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (userId: string) =>
      (await http.post<DirectoryUser>(
        `/api/v1/admin/directory/users/${userId}/claim`,
      )).data,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['directory-users'] });
      qc.invalidateQueries({ queryKey: ['directory-user'] });
    },
  });
};

// §12 增量(2026-11-16 ②):增可选 limit(默认 200,向后兼容)——此前未传,服务端
// 默认 50 条,组多于 50 时「运营」等组在选择器里搜不到(服务端检索也进不了已加载
// 集合);后端 limit 上限即 200(directory.py Query(50, ge=1, le=200))。既有调用点
// (页面列表搜索等)随默认值一并放宽到「最多 200 条」,属修复性放宽。
export const useDirectoryGroups = (q = '', limit = 200) =>
  useQuery({
    queryKey: ['directory-groups', q, limit],
    queryFn: async () =>
      (await http.get<DirectoryGroup[]>('/api/v1/admin/directory/groups', { params: { q, limit } }))
        .data,
  });

// PR-2: can_create_project = 组级「新建项目」权限(Create bool,缺省 False 服务端兜底)
export const useCreateGroup = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: {
      name: string;
      description?: string;
      can_create_project?: boolean;
      // 目录模板(方案 §4.3):组级「管理目录模板」开关(同款 Create bool)
      can_manage_folder_templates?: boolean;
      // 艺人账号(方案 §4.3):组级「新建项目时创建艺人账号」开关(同款 Create bool)
      can_create_artist_account?: boolean;
      // 删除文件/文件夹权限可授予用户组(2026-10-16):组级「删除文件与文件夹」开关
      // (同款 Create bool,缺省 false 服务端兜底;true 时写 file_deleter tuple)
      can_delete_files?: boolean;
      // 重复文件清理(2026-12-24 方案 §5.4):组级「检测与清理重复文件」开关
      // (同款 Create bool,缺省 false 服务端兜底;true 时写 duplicate_cleaner tuple)
      can_clean_duplicates?: boolean;
      // 统计面板(2026-11-06 方案 §3.3):组级「查看统计面板」父开关 + 两子开关
      // (同款 Create bool,缺省 false 服务端兜底)
      can_view_stats?: boolean;
      can_view_usage_stats?: boolean;
      can_view_upload_stats?: boolean;
      // 用户模块组级授权开放(2026-11-15 方案 §5.2):「新建用户时可选择的用户组」
      // 目标组全量集合(Create list,缺省 [] 服务端兜底 = 不授权;授权态 = 集合非空)
      user_create_group_ids?: string[];
    }) =>
      (await http.post<DirectoryGroup>('/api/v1/admin/directory/groups', body)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['directory-groups'] }),
  });
};

export const useUpdateGroup = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      groupId: string;
      name?: string;
      description?: string | null;
      // PR-2 tri-state:仅在调用方显式传入时才携带(undefined 经 JSON 序列化自动省略
      // = None 不动;非 Optional 布尔会让仅改名的不带字段 PATCH 静默撤权,方案 §2.2)
      can_create_project?: boolean;
      // §5: can_delete_project 同款 tri-state(组级「删除项目」开关)
      can_delete_project?: boolean;
      // 目录模板(方案 §4.3):can_manage_folder_templates 同款 tri-state
      can_manage_folder_templates?: boolean;
      // 艺人账号(方案 §4.3):can_create_artist_account 同款 tri-state
      can_create_artist_account?: boolean;
      // 删除文件/文件夹权限可授予用户组(2026-10-16):can_delete_files 同款 tri-state
      can_delete_files?: boolean;
      // 重复文件清理(2026-12-24 方案 §5.4):can_clean_duplicates 同款 tri-state
      // (undefined 省略 = None 不动;仅表单改动过时由调用方显式传入)
      can_clean_duplicates?: boolean;
      // 统计面板(2026-11-06 方案 §3.3):can_view_stats 父开关 + 两子开关,同款 tri-state
      // (None 不动;父开关 true→false 的级联复位由页面显式发 false 清 tuple)
      can_view_stats?: boolean;
      can_view_usage_stats?: boolean;
      can_view_upload_stats?: boolean;
      // 用户模块组级授权开放(2026-11-15 方案 §5.2):user_create_group_ids 同款 tri-state
      // (undefined 省略 = None 不动;list = 全量替换终态;[] = 撤销授权)。
      // 调用方仅在表单改动过(开关或目标组选择)时显式传入,JSON 序列化自动省略 undefined
      user_create_group_ids?: string[];
    }) => {
      const { groupId, ...body } = args;
      return (await http.patch<DirectoryGroup>(`/api/v1/admin/directory/groups/${groupId}`, body)).data;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['directory-groups'] }),
  });
};

export const useDeleteGroup = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (groupId: string) => {
      await http.delete(`/api/v1/admin/directory/groups/${groupId}`);
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['directory-groups'] }),
  });
};

export const useGroupMembers = (groupId: string | undefined) =>
  useQuery({
    queryKey: ['directory-group-members', groupId],
    queryFn: async () =>
      (await http.get<DirectoryGroupMember[]>(
        `/api/v1/admin/directory/groups/${groupId}/members`,
      )).data,
    enabled: !!groupId,
  });

export const useAddGroupMember = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { groupId: string; user_id: string }) =>
      (await http.post<DirectoryGroupMember>(
        `/api/v1/admin/directory/groups/${args.groupId}/members`,
        { user_id: args.user_id },
      )).data,
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ['directory-group-members', vars.groupId] });
      qc.invalidateQueries({ queryKey: ['directory-groups'] });
    },
  });
};

export const useRemoveGroupMember = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: { groupId: string; userId: string }) => {
      await http.delete(`/api/v1/admin/directory/groups/${args.groupId}/members/${args.userId}`);
    },
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ['directory-group-members', vars.groupId] });
      qc.invalidateQueries({ queryKey: ['directory-groups'] });
    },
  });
};

// ─── 项目权限模板(方案 §4;require_system_admin)────────────────────────────
// 列表(含 items + 解析后的主体名)。非系统 admin 403 由全局 queryCache 静默跳过;
// 调用方(权限模板 Select)对 undefined 数据自行降级为只有「不使用模板」。
// enabled:NewProjectModal 对全员挂载,关闭态不取数。
export const useGrantTemplates = (enabled = true) =>
  useQuery({
    queryKey: ['grant-templates'],
    queryFn: async () => (await http.get<GrantTemplate[]>('/api/v1/admin/grant-templates')).data,
    enabled,
  });

export const useCreateGrantTemplate = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: {
      name: string;
      description?: string;
      is_default?: boolean;
      items: GrantEntry[];
    }) => (await http.post<GrantTemplate>('/api/v1/admin/grant-templates', body)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['grant-templates'] }),
  });
};

// PATCH:均可选;items 传即全量替换
export const useUpdateGrantTemplate = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      templateId: string;
      name?: string;
      description?: string | null;
      is_default?: boolean;
      items?: GrantEntry[];
    }) => {
      const { templateId, ...body } = args;
      return (await http.patch<GrantTemplate>(
        `/api/v1/admin/grant-templates/${templateId}`, body,
      )).data;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['grant-templates'] }),
  });
};

export const useDeleteGrantTemplate = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (templateId: string) => {
      await http.delete(`/api/v1/admin/grant-templates/${templateId}`);
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['grant-templates'] }),
  });
};

// PR-3: 刷新默认权限(存量项目按需补)。叠加不删 —— 只补缺失授权,不移除任何现有授权;
// 单批上限 100,部分成功语义(单项目失败继续其余,失败项 results[].error)
// 项目列表 / 组等授权数据不受影响,无需 invalidate
export const useApplyDefaultTemplate = () =>
  useMutation({
    mutationFn: async (body: { project_ids: string[] }) =>
      (await http.post<ApplyDefaultResult>(
        '/api/v1/admin/grant-templates/apply-default', body,
      )).data,
  });

// ─── 目录模板(方案 §4.1;/api/v1/admin/folder-templates)─────────────────────
// 列表(带全量 entries 供树预览)。读门为组合弱门(org admin ∨ project_creator ∨
// folder_template_manager flag),非授权 403 由全局 queryCache 静默跳过;调用方
// (新建项目弹窗的目录模板 Select)对 undefined 数据自行降级为只有「不使用模板」。
// enabled:NewProjectModal 对全员挂载,关闭态不取数,免无谓 403(照 useGrantTemplates)。
export const useFolderTemplates = (enabled = true) =>
  useQuery({
    queryKey: ['folder-templates'],
    queryFn: async () => (await http.get<FolderTemplate[]>('/api/v1/admin/folder-templates')).data,
    enabled,
  });

export const useCreateFolderTemplate = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: {
      name: string;
      description?: string;
      entries: FolderTemplateEntry[];   // 1..200 条;路径合法性服务端复检
    }) => (await http.post<FolderTemplate>('/api/v1/admin/folder-templates', body)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['folder-templates'] }),
  });
};

// PATCH:均可选;description 显式 null = 清空;entries 传即全量替换(至少 1 条)
export const useUpdateFolderTemplate = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      templateId: string;
      name?: string;
      description?: string | null;
      entries?: FolderTemplateEntry[];
    }) => {
      const { templateId, ...body } = args;
      return (await http.patch<FolderTemplate>(
        `/api/v1/admin/folder-templates/${templateId}`, body,
      )).data;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['folder-templates'] }),
  });
};

export const useDeleteFolderTemplate = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (templateId: string) => {
      await http.delete(`/api/v1/admin/folder-templates/${templateId}`);
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['folder-templates'] }),
  });
};

// ─── notifications(#153)— 轮询即可,不做 WebSocket ─────────────────────────
/** 未读计数 — Bell badge 轮询用(30s;页面聚焦时由 refetchOnWindowFocus 兜底)。
 *  enabled:桌面通知全局检测(AppShell)在未登录态整体不启用,避免登录页 401 轮询;
 *  既有调用方(AppHeader/MobileTabBar/通知页)不传参,行为不变。 */
export const useNotificationsUnread = (enabled = true) =>
  useQuery({
    queryKey: ['notifications', 'unread'],
    queryFn: async () =>
      (await http.get<NotificationsList>('/api/v1/notifications', { params: { limit: 1 } })).data
        .unread_count,
    refetchInterval: 30_000,
    retry: false,
    enabled,
  });

/** 通知列表页(分页)。 */
export const useNotifications = (limit: number, offset: number) =>
  useQuery({
    queryKey: ['notifications', 'list', limit, offset],
    queryFn: async () =>
      (await http.get<NotificationsList>('/api/v1/notifications', { params: { limit, offset } }))
        .data,
    retry: false,
  });

/** 标记已读(ids 或 all);成功后失效 unread + list。 */
export const useMarkNotificationsRead = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: { ids?: string[]; all?: boolean }) =>
      (await http.post<{ updated: number }>('/api/v1/notifications/mark-read', body)).data,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['notifications'] });
    },
  });
};

// ─── 百度网盘备份(方案 §5.2;路由挂 /api/v1/baidu)──────────────────────────
// 开关未启用时后端统一 404;前端菜单显隐已由 me.baidu_backup_enabled 门控,
// 抽屉关闭时 query 不发请求(enabled)。
export const BAIDU_BACKUP_BASE = '/api/v1/baidu/backup';

/** 方案 §5.2:netdisk folders 前端单独放宽 timeout —— 频控退避 + 后端多页聚合
 *  可能超过 client.ts 全局 30s,该请求单独放宽到 120s。 */
export const BAIDU_FOLDERS_TIMEOUT_MS = 120_000;

/** 任务/文件轮询节奏(§7):有进行中(含清单准备中)任务 5s,否则 15s。 */
const baiduTaskActive = (t: Pick<BaiduBackupTask, 'status'>) =>
  t.status === 'enumerating' || t.status === 'running';
const baiduPollMs = (data?: BaiduTasksPage) =>
  data && data.items.some(baiduTaskActive) ? 5_000 : 15_000;

/** GET /backup/binding — 绑定状态(enabled=false 不发请求,抽屉关闭不轮询)。 */
export const useBaiduBinding = (enabled = true) =>
  useQuery({
    queryKey: ['baidu-binding'],
    queryFn: async () => (await http.get<BaiduBinding>(`${BAIDU_BACKUP_BASE}/binding`)).data,
    enabled,
  });

/** POST /backup/binding/authorize-url — 生成 oob 授权链接。 */
export const useBaiduAuthorizeUrl = () =>
  useMutation({
    mutationFn: async () =>
      (await http.post<{ url: string }>(`${BAIDU_BACKUP_BASE}/binding/authorize-url`)).data,
  });

/** POST /backup/binding — 授权码换 token 落库(含重新授权/切换账号,覆盖同一行)。 */
export const useBaiduBind = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (code: string) =>
      (await http.post<{ bound: boolean }>(`${BAIDU_BACKUP_BASE}/binding`, { code })).data,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['baidu-binding'] });
      qc.invalidateQueries({ queryKey: ['baidu-tasks'] });
    },
  });
};

/** DELETE /backup/binding — 软解绑(名下活动中任务取消 + 断点作废)。 */
export const useBaiduUnbind = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await http.delete(`${BAIDU_BACKUP_BASE}/binding`);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['baidu-binding'] });
      qc.invalidateQueries({ queryKey: ['baidu-tasks'] });
    },
  });
};

/** GET /backup/netdisk/folders?path= — 网盘目录树懒加载取数器。
 *  走 queryClient.fetchQuery:同 path 结果缓存复用(后端另有 60s Redis 缓存),
 *  antd Tree loadData 直接 await 该函数。返回全条目(目录+文件)+ truncated 标记。 */
export const useBaiduNetdiskFolders = () => {
  const qc = useQueryClient();
  return useCallback(
    async (path: string): Promise<BaiduNetdiskFoldersOut> =>
      qc.fetchQuery({
        queryKey: ['baidu-netdisk-folders', path],
        queryFn: async () =>
          (await http.get<BaiduNetdiskFoldersOut>(
            `${BAIDU_BACKUP_BASE}/netdisk/folders`,
            { params: { path }, timeout: BAIDU_FOLDERS_TIMEOUT_MS },
          )).data,
        staleTime: 60_000,
        gcTime: 5 * 60_000,
      }),
    [qc],
  );
};

/** POST /backup/tasks — 创建备份任务(status=enumerating)。 */
export const useBaiduCreateTask = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: {
      source_dir: string;
      project_id: string;
      target_folder_id?: string;   // 不传 = 项目根(自动创建承接夹)
      create_same_name_folder?: boolean; // 开启=导入落 目标夹/<网盘目录末段名>(仅显式目标夹生效)
    }) => (await http.post<BaiduBackupTask>(`${BAIDU_BACKUP_BASE}/tasks`, body)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['baidu-tasks'] }),
  });
};

/** GET /backup/tasks — 仅本人任务分页(带进度/ETA;轮询 5s/15s)。 */
export const useBaiduTasks = (limit: number, offset: number, enabled = true) =>
  useQuery({
    queryKey: ['baidu-tasks', limit, offset],
    queryFn: async () =>
      (await http.get<BaiduTasksPage>(`${BAIDU_BACKUP_BASE}/tasks`, {
        params: { limit, offset },
      })).data,
    enabled,
    placeholderData: keepPreviousData,
    refetchInterval: (query) => baiduPollMs(query.state.data),
  });

/** GET /backup/tasks/{id} — 单任务详情(进度/ETA 轮询同列表口径)。 */
export const useBaiduTask = (taskId: string | undefined) =>
  useQuery({
    queryKey: ['baidu-task', taskId],
    queryFn: async () =>
      (await http.get<BaiduBackupTask>(`${BAIDU_BACKUP_BASE}/tasks/${taskId}`)).data,
    enabled: !!taskId,
    refetchInterval: (query) =>
      query.state.data && baiduTaskActive(query.state.data) ? 5_000 : 15_000,
  });

/** GET /backup/tasks/{id}/files — manifest 分页(status 筛选;active 时 5s 轮询)。 */
export const useBaiduTaskFiles = (
  taskId: string | undefined,
  status: string | undefined,
  limit: number,
  offset: number,
  active = false,
) =>
  useQuery({
    queryKey: ['baidu-task-files', taskId, status ?? 'all', limit, offset],
    queryFn: async () =>
      (await http.get<BaiduTaskFilesPage>(`${BAIDU_BACKUP_BASE}/tasks/${taskId}/files`, {
        params: { ...(status ? { status } : {}), limit, offset },
      })).data,
    enabled: !!taskId,
    placeholderData: keepPreviousData,
    refetchInterval: active ? 5_000 : false,
  });

/** 任务动作成功后的缓存失效(列表 + 全部详情 + 全部 manifest 筛选页)。 */
const useInvalidateBaiduTasks = () => {
  const qc = useQueryClient();
  return useCallback(() => {
    qc.invalidateQueries({ queryKey: ['baidu-tasks'] });
    qc.invalidateQueries({ queryKey: ['baidu-task'] });
    qc.invalidateQueries({ queryKey: ['baidu-task-files'] });
  }, [qc]);
};

/** POST /backup/tasks/{id}/cancel — 202 {finalized}(true=已终态化,false=交 worker 消费)。 */
export const useBaiduCancelTask = () => {
  const invalidate = useInvalidateBaiduTasks();
  return useMutation({
    mutationFn: async (taskId: string) =>
      (await http.post<{ finalized: boolean }>(
        `${BAIDU_BACKUP_BASE}/tasks/${taskId}/cancel`,
      )).data,
    onSuccess: () => invalidate(),
  });
};

/** DELETE /backup/tasks/{id} — 仅终态任务可删(204)。 */
export const useBaiduDeleteTask = () => {
  const invalidate = useInvalidateBaiduTasks();
  return useMutation({
    mutationFn: async (taskId: string) => {
      await http.delete(`${BAIDU_BACKUP_BASE}/tasks/${taskId}`);
    },
    onSuccess: () => invalidate(),
  });
};

/** POST /backup/tasks/{id}/retry-failed — 全部重试失败(仅 failed 任务;复活型)。 */
export const useBaiduRetryTaskFailed = () => {
  const invalidate = useInvalidateBaiduTasks();
  return useMutation({
    mutationFn: async (taskId: string) => {
      await http.post(`${BAIDU_BACKUP_BASE}/tasks/${taskId}/retry-failed`);
    },
    onSuccess: () => invalidate(),
  });
};

/** POST /backup/tasks/{id}/files/{fid}/retry — 单文件重试(仅 failed 任务失败行)。 */
export const useBaiduRetryFile = () => {
  const invalidate = useInvalidateBaiduTasks();
  return useMutation({
    mutationFn: async (args: { taskId: string; fileId: string }) => {
      await http.post(
        `${BAIDU_BACKUP_BASE}/tasks/${args.taskId}/files/${args.fileId}/retry`,
      );
    },
    onSuccess: () => invalidate(),
  });
};

/** POST /backup/tasks/{id}/files/{fid}/overwrite — 覆盖导入(failed/completed 任务跳过行
 *  与 key_conflict 失败行;清除-再导入,需对原 asset 有 can_admin)。 */
export const useBaiduOverwriteFile = () => {
  const invalidate = useInvalidateBaiduTasks();
  return useMutation({
    mutationFn: async (args: { taskId: string; fileId: string }) => {
      await http.post(
        `${BAIDU_BACKUP_BASE}/tasks/${args.taskId}/files/${args.fileId}/overwrite`,
      );
    },
    onSuccess: () => invalidate(),
  });
};

/** POST /backup/tasks/{id}/files/{fid}/random-suffix — key_conflict 失败行改用随机后缀
 *  key 重新导入(网盘原文件名不变;行已有预定 key 时幂等复用,不漂移)。 */
export const useBaiduFileRandomSuffix = () => {
  const invalidate = useInvalidateBaiduTasks();
  return useMutation({
    mutationFn: async (args: { taskId: string; fileId: string }) =>
      (await http.post<BaiduReviveOut>(
        `${BAIDU_BACKUP_BASE}/tasks/${args.taskId}/files/${args.fileId}/random-suffix`,
      )).data,
    onSuccess: () => invalidate(),
  });
};

// ─── 管理员备份任务视图(W3;/api/v1/admin/baidu-backup,require_system_admin)──
// 管理观测面看存量事实:不随 baidu_backup_enabled 门控;非系统 admin 后端 403
// (全局 queryCache 对 403 静默跳过,页面自行降级为提示)。只读,无 mutation。
export const ADMIN_BAIDU_BACKUP_BASE = '/api/v1/admin/baidu-backup';

/** admin 视角活动任务 = enumerating/running(§3.1① active_only 同口径)。 */
const adminBaiduTaskActive = (t: Pick<AdminBaiduTask, 'status'>) =>
  t.status === 'enumerating' || t.status === 'running';

/** 列表存在活动任务时 15s 轮询,无则不轮(需求 F12;节奏取用户侧 5s/15s 慢档)。 */
const adminBaiduPollMs = (data?: AdminBaiduTasksPage) =>
  data && data.items.some(adminBaiduTaskActive) ? 15_000 : false;

/** GET /admin/baidu-backup/tasks — 全系统任务分页(status/user_id/q/active_only 服务端过滤,
 *  排序固定 created_at DESC, id DESC)。params 传 null = 不启用。 */
export const useAdminBaiduTasks = (
  params: {
    status?: string;
    user_id?: string;
    q?: string;
    active_only?: boolean;
    limit?: number;
    offset?: number;
  } | null = {},
) =>
  useQuery({
    queryKey: ['admin-baidu-tasks', params],
    queryFn: async () =>
      (await http.get<AdminBaiduTasksPage>(`${ADMIN_BAIDU_BACKUP_BASE}/tasks`, {
        params: params ?? {},
      })).data,
    enabled: params !== null,
    placeholderData: keepPreviousData,
    refetchInterval: (query) => adminBaiduPollMs(query.state.data),
  });

/** GET /admin/baidu-backup/tasks/{id} — 任务详情(含绑定快照/当前绑定/取消原因/调度观测;
 *  活动任务 15s 轮询)。 */
export const useAdminBaiduTask = (taskId: string | undefined) =>
  useQuery({
    queryKey: ['admin-baidu-task', taskId],
    queryFn: async () =>
      (await http.get<AdminBaiduTaskDetail>(`${ADMIN_BAIDU_BACKUP_BASE}/tasks/${taskId}`)).data,
    enabled: !!taskId,
    refetchInterval: (query) =>
      query.state.data && adminBaiduTaskActive(query.state.data) ? 15_000 : false,
  });

/** GET /admin/baidu-backup/tasks/{id}/files — 文件明细分页(status 白名单服务端过滤,
 *  排序 rel_path, id;活动任务 15s 轮询)。 */
export const useAdminBaiduTaskFiles = (
  taskId: string | undefined,
  status: string | undefined,
  limit: number,
  offset: number,
  active = false,
) =>
  useQuery({
    queryKey: ['admin-baidu-task-files', taskId, status ?? 'all', limit, offset],
    queryFn: async () =>
      (await http.get<AdminBaiduTaskFilesPage>(
        `${ADMIN_BAIDU_BACKUP_BASE}/tasks/${taskId}/files`,
        { params: { ...(status ? { status } : {}), limit, offset } },
      )).data,
    enabled: !!taskId,
    placeholderData: keepPreviousData,
    refetchInterval: active ? 15_000 : false,
  });

// ─── 使用统计(F5;GET /api/v1/admin/usage/stats,require_usage_stats_viewer)──
// 响应模型照需求文档 §4 契约(后端并行开发中,字段名以文档为准)。users 均为
// count(DISTINCT actor_user_id) —— 跨分组不可加:totals / by_platform /
// by_platform_class / by_network / cross 各自独立分组去重,前端只展示不二次聚合。
// 无权用户后端 403(全局 queryCache 对 403 静默跳过,页面自行空态兜底)。
export type UsageMetric = 'active_users' | 'logins';

export interface UsageTotals { users: number; events: number; }
export interface UsagePlatformRow { platform: string; users: number; events: number; }
export interface UsagePlatformClassRow { platform_class: string; users: number; events: number; }
export interface UsageNetworkRow { network: string; users: number; events: number; }
export interface UsageCrossRow { platform: string; network: string; users: number; events: number; }
export interface UsageDailyRow {
  date: string;      // 'YYYY-MM-DD'(date_trunc day @ Asia/Shanghai)
  platform: string;
  network: string;
  users: number;     // (date, platform, network) 分组内去重 —— 跨行不可加
  events: number;    // 可加(计数非去重)
}

export interface UsageStatsOut {
  metric: UsageMetric;
  from: string;      // 服务端解析后的窗口起止(tz-aware ISO 回显)
  to: string;
  totals: UsageTotals;
  by_platform: UsagePlatformRow[];
  by_platform_class: UsagePlatformClassRow[];
  by_network: UsageNetworkRow[];
  cross: UsageCrossRow[];
  daily: UsageDailyRow[];   // daily=false 时为 []
}

export interface UsageStatsParams {
  from?: string;          // tz-aware ISO;缺省由后端时间规则补齐(now-30d / now)
  to?: string;
  metric?: UsageMetric;   // 缺省 active_users
  daily?: boolean;        // 缺省 true;false 时响应 daily=[]
}

/** GET /api/v1/admin/usage/stats。params 传 null = 不启用;参数整体进 queryKey,
 *  日期 / metric / daily 各组合独立缓存,keepPreviousData 保旧数据切参不白屏
 *  (照 useAdminBaiduTasks)。 */
export const useAdminUsageStats = (params: UsageStatsParams | null = {}) =>
  useQuery({
    queryKey: ['admin-usage-stats', params],
    queryFn: async () =>
      (await http.get<UsageStatsOut>('/api/v1/admin/usage/stats', {
        params: params ?? {},
      })).data,
    enabled: params !== null,
    placeholderData: keepPreviousData,
  });

// ─── 文件上传数量统计(2026-11-06 统计面板方案 §4.1;GET /api/v1/admin/stats/uploads,
//     require_upload_stats_viewer)──────────────────────────────────────────────
export interface UploadStatsTotals {
  life_images: number;   // 生活图文(图片 + livp)
  voice_videos: number;  // 口播视频(视频且 filename/minio_key 含「口播视频」)
  life_videos: number;   // 生活视频(其余视频)
  others: number;        // 其他
  total: number;         // 合计(= 四桶之和;后端 CASE 互斥保证)
}

export interface UploadStatsRow extends UploadStatsTotals {
  project_id: string;
  project_code: string;
  project_name: string;
}

export interface UploadStatsOut {
  rows: UploadStatsRow[];       // 按项目零填充,total desc → project_name asc
  summary: UploadStatsTotals;   // 汇总(rows 逐列求和,以后端为准)
}

export interface UploadStatsParams {
  /** 项目 id 列表(缺省/空 = 全部 in-scope 项目)。**序列化铁律**:hook 内先
   *  `join(',')` 成单字符串再交 axios —— 契约是单参数逗号串;数组直接交 axios
   *  默认序列化为 `project_ids[]=a&project_ids[]=b`,后端键名不匹配拿到 None →
   *  按「缺省=全部」返回,用户选了项目却查全部的静默错误。 */
  projectIds?: string[];
  dateFrom: string;   // 'YYYY-MM-DD';00:00:00/23:59:59 语义由后端归一,前端不拼时间
  dateTo: string;
}

/** GET /api/v1/admin/stats/uploads。params 传 null = 不启用(手动触发门:查询前
 *  恒 null,点「查询」才 setState 传参);参数整体进 queryKey,keepPreviousData
 *  保旧数据切参不白屏(照 useAdminUsageStats)。 */
export const useUploadStats = (params: UploadStatsParams | null) =>
  useQuery({
    queryKey: ['admin-upload-stats', params],
    queryFn: async () =>
      (await http.get<UploadStatsOut>('/api/v1/admin/stats/uploads', {
        params: params === null ? {} : {
          ...(params.projectIds?.length ? { project_ids: params.projectIds.join(',') } : {}),
          date_from: params.dateFrom,
          date_to: params.dateTo,
        },
      })).data,
    enabled: params !== null,
    placeholderData: keepPreviousData,
  });

// ─── 文件数量统计(2026-12-03 文件数量统计;GET /api/v1/admin/stats/assets,
//     require_upload_stats_viewer 同款合取口径)──────────────────────────────────
// 无时间参数 = 当前库存:含全部历史资产(软删资产不计数,恢复后重新计数;
// 归档 / 已删项目不进任何口径);分类口径与文件上传数量统计完全一致(D3)。
/** 项目 id 列表(缺省/空 = 全部 in-scope 项目);**无任何日期字段**(库存口径)。 */
export interface AssetStatsParams {
  /** **序列化铁律**(照 UploadStatsParams):hook 内先 `join(',')` 成单字符串再交
   *  axios —— 契约是单参数逗号串;数组直接交 axios 默认序列化为
   *  `project_ids[]=a&project_ids[]=b`,后端键名不匹配拿到 None → 按「缺省=全部」
   *  返回,用户选了项目却查全部的静默错误。 */
  projectIds?: string[];
}

// 响应形状与上传统计完全同形(后端复用 UploadStatsOut/Row/Totals 同一 schema,
// OpenAPI 单 schema 双端点共用;前端类型别名复用,不复制定义 —— 两页数字可互相验证)
export type AssetStatsRow = UploadStatsRow;
export type AssetStatsOut = UploadStatsOut;

/** GET /api/v1/admin/stats/assets。params 传 null = 不启用(手动触发门:查询前
 *  恒 null,点「查询」才 setState 传参);参数整体进 queryKey,keepPreviousData
 *  保旧数据切参不白屏(照 useUploadStats)。 */
export const useAssetStats = (params: AssetStatsParams | null) =>
  useQuery({
    queryKey: ['admin-asset-stats', params],
    queryFn: async () =>
      (await http.get<AssetStatsOut>('/api/v1/admin/stats/assets', {
        params: params === null ? {} : {
          ...(params.projectIds?.length ? { project_ids: params.projectIds.join(',') } : {}),
        },
      })).data,
    enabled: params !== null,
    placeholderData: keepPreviousData,
  });

// ─── 登录风控(2026-10-28;GET /api/v1/admin/risk/locks,require_system_admin)──
// 只读快照(拉取式):项目 QueryClient 全局 refetchOnWindowFocus: false + staleTime 30s,
// **不开轮询、不开聚焦刷新**,列表更新只靠挂载拉取与页面手动「刷新」按钮(方案 D1;
// 锁 15 分钟自动过期,列表自然清空)。非 admin 后端 403 由全局 queryCache 静默跳过,
// 页面自行 me 层 Alert 兜底(照 useAdminUsageStats / AdminUsageStatsPage 双层模式)。
export const useRiskLocks = () =>
  useQuery({
    queryKey: ['risk-locks'],
    queryFn: async () => (await http.get<RiskLocksOut>('/api/v1/admin/risk/locks')).data,
  });

/** POST /api/v1/admin/risk/locks/ips/{ip}/unlock — 单独解 IP 锁(写审计
 *  ip_login_unlocked;ip 不做格式校验仅 strip,此处 encodeURIComponent 防畸形 key 破坏
 *  路径)。成功 invalidate ['risk-locks'];**toast 归页面层,本 hook 不带**
 *  (照 useUnlockUser 惯例)。 */
export const useUnlockIp = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (ip: string) =>
      (await http.post<RiskIpUnlockOut>(
        `/api/v1/admin/risk/locks/ips/${encodeURIComponent(ip.trim())}/unlock`,
      )).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['risk-locks'] }),
  });
};

// ─── MCP 素材服务:个人访问令牌(PAT,2026-10-30 方案 A 节)──────────────────
// 自助三端点(/auth/tokens)对 PAT 一律 403(后端逐路由守卫),只能由 session 发起;
// 管理端两处(/admin/mcp-settings、/admin/tokens)require_system_admin。
// token 明文只在 useCreateToken 的响应出现一次(后端 Cache-Control: no-store),
// 页面用完即丢,不进任何列表缓存。

/** 列表信封归一:方案未钉死 {items} 信封,裸数组与分页信封都兼容。 */
function unwrapList<T>(data: T[] | { items?: T[] }): T[] {
  return Array.isArray(data) ? data : (data?.items ?? []);
}

/** GET /api/v1/auth/tokens — 本人令牌列表(无明文)。默认只回活跃行;
 *  includeRevoked=true 时带 ?include_revoked=1 含已吊销/已过期历史行。 */
export const useTokens = (includeRevoked = false) =>
  useQuery({
    queryKey: ['pat-tokens', includeRevoked],
    queryFn: async () =>
      unwrapList(
        (await http.get<PatTokenListResponse>('/api/v1/auth/tokens', {
          params: includeRevoked ? { include_revoked: 1 } : {},
        })).data,
      ),
    // 切换「显示历史」时保留旧列表,避免表格闪空(loading 由 isFetching 指示)
    placeholderData: keepPreviousData,
  });

/** POST /api/v1/auth/tokens — 创建令牌(201;token 明文仅此响应一次)。 */
export const useCreateToken = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: { name: string; expires_in_days?: number }) =>
      (await http.post<PatTokenCreated>('/api/v1/auth/tokens', body)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['pat-tokens'] }),
  });
};

/** DELETE /api/v1/auth/tokens/{id} — 吊销本人令牌(204;非本人/不存在 404;
 *  重复吊销幂等 204)。 */
export const useRevokeToken = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (tokenId: string) => {
      await http.delete(`/api/v1/auth/tokens/${tokenId}`);
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['pat-tokens'] }),
  });
};

/** 管理端全量令牌分页页大小(后端 limit 上限 500;50 足够一屏且请求轻)。 */
export const ADMIN_TOKENS_PAGE_SIZE = 50;

/** GET /api/v1/admin/tokens — 全部用户令牌(require_system_admin;limit/offset,
 *  排序 created_at DESC, id DESC)。params 传 null = 不启用(非管理员不取数)。
 *  返回 {items,total?};后端若回裸数组则 total 缺失,分页按「满页才可下一页」兜底。 */
export const useAdminTokens = (
  params: { limit?: number; offset?: number; user_id?: string } | null = {},
) =>
  useQuery({
    queryKey: ['admin-pat-tokens', params],
    queryFn: async () => {
      const raw = (await http.get<AdminPatTokenListResponse>('/api/v1/admin/tokens', {
        params: params ?? {},
      })).data;
      return Array.isArray(raw)
        ? { items: raw as AdminPatToken[], total: undefined as number | undefined }
        : { items: raw?.items ?? [], total: raw?.total };
    },
    enabled: params !== null,
    placeholderData: keepPreviousData,
  });

/** DELETE /api/v1/admin/tokens/{id} — 管理员吊销任意令牌(204;审计
 *  token_revoked,details.actor="admin")。 */
export const useAdminRevokeToken = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (tokenId: string) => {
      await http.delete(`/api/v1/admin/tokens/${tokenId}`);
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['admin-pat-tokens'] }),
  });
};

/** GET /api/v1/admin/mcp-settings — 通道配置 + 实时指标(指标读失败字段为 null)。
 *  enabled=false 时不取数(非管理员 / 未就绪)。 */
export const useMcpSettings = (enabled = true) =>
  useQuery({
    queryKey: ['mcp-settings'],
    queryFn: async () =>
      (await http.get<McpSettingsOut>('/api/v1/admin/mcp-settings')).data,
    enabled,
  });

/** PUT /api/v1/admin/mcp-settings — 整体覆盖配置(最后写赢,无乐观锁)。
 *  非法组合 / 跨字段冲突由后端 422,前端表单另有同款校验。成功后失效重取,
 *  让指标随配置一起刷新。 */
export const useUpdateMcpSettings = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: McpChannelConfig) =>
      (await http.put<McpSettingsOut>('/api/v1/admin/mcp-settings', body)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['mcp-settings'] }),
  });
};

// ─── subscriptions(2026-12-03 项目订阅;/api/v1/subscriptions)───────────────
// 所有登录用户可对自己可见(can_view)的项目增删改订阅(F1-F7);权限不足/不存在
// 的项目后端 404 反探测、重复订阅 409、第 101 条 409 —— 全部走全局 mutationCache
// toast,页面内不特判。webhook 格式(qyapi 官方域 + UUID key)前端先行校验,后端复检。
/** GET /api/v1/subscriptions — 本人全部订阅(含项目名/code,创建时间倒序)。 */
export const useSubscriptions = () =>
  useQuery({
    queryKey: ['subscriptions'],
    queryFn: async () => (await http.get<Subscription[]>('/api/v1/subscriptions')).data,
  });

/** POST /api/v1/subscriptions — 批量新建(1..50 个项目拆行落库)→ Subscription[]。 */
export const useCreateSubscriptions = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: {
      project_ids: string[];              // 1..50;重复/越权由后端 409/404
      channels: SubscriptionChannel[];    // 1..2 个,⊆ {app, wecom}
      wecom_webhook?: string;             // 仅 channels 含 wecom 时携带
    }) => (await http.post<Subscription[]>('/api/v1/subscriptions', body)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['subscriptions'] }),
  });
};

/** PATCH /api/v1/subscriptions/{id} — 仅本人;可改 channels 与 webhook,不可改项目(F4)。 */
export const useUpdateSubscription = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: {
      subscriptionId: string;
      channels?: SubscriptionChannel[];
      wecom_webhook?: string;
    }) => {
      const { subscriptionId, ...body } = args;
      return (await http.patch<Subscription>(
        `/api/v1/subscriptions/${subscriptionId}`, body,
      )).data;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['subscriptions'] }),
  });
};

/** DELETE /api/v1/subscriptions/{id} — 仅本人,204(F5)。 */
export const useDeleteSubscription = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (subscriptionId: string) => {
      await http.delete(`/api/v1/subscriptions/${subscriptionId}`);
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['subscriptions'] }),
  });
};
