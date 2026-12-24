/**
 * workspace:compact(<1024)单栏骨架(树 Drawer + AssetCardList + 详情 bottom Drawer +
 * 批量操作栏)/ 桌面 PC ≥1024:纯单栏网盘式项目详情(2026-12-10 方案
 * docs/qdev/2026-12-10-pc-project-explorer-and-folder-search.md §5.5 第 21 条)——
 * ProjectExplorerBreadcrumb + ExplorerToolbar + 单栏滚动区(详情表 / 文件夹网格 +
 * 瀑布流)+ 钉底分页,ExplorerContextMenu 四态右键单实例、FolderInspectorDrawer
 * 按需滑出、双击文件直开 AssetPreviewModal、?asset= 深链定位(hooks/
 * use-project-explorer-state.ts 镜像 FolderDetailPage §4.2 模式)、整夹/混合打包
 * 走 useArchiveDownload。状态与 URL 单一真源:activeFolderId 纯派生自路由 param
 * (PC null = 项目根视图;compact 保留「无 param 落首个可见夹」),导航 push 历史栈。
 * compact 分支零结构改动(仅随 setActiveFolderId state 派生化同步等价改写)。
 * 存量行数豁免记档(compact 分支占大量行数),PC 新逻辑收敛到辅助 hooks 文件。
 */
import {
  App, Button, Checkbox, Drawer, Modal, Pagination, Popconfirm, Select,
  Skeleton, Space, Tooltip,
} from 'antd';
import {
  Archive, ChevronDown, ChevronLeft, ChevronRight, FileText,
  Folder as FolderIcon, FolderInput, FolderPlus, Key, Link2, Lock, Menu, Pencil, RotateCw,
  Settings, Tags, Trash2, Type, Upload, Users as UsersIcon,
} from 'lucide-react';
import { useNavigate, useParams } from 'react-router-dom';
import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent, type ReactNode } from 'react';
import {
  ASSETS_PAGE_SIZE, useAssets, useDeleteAsset, useDeleteFolder, useDeleteProject,
  useDownloadLink, useFolder, useFolders, useMe, useProject, useTrashAssets,
  useUpdateAssetMeta,
} from '../api/hooks';
import { AppBreadcrumb } from '../components/AppBreadcrumb';
import { FolderTree } from '../components/FolderTree';
import { AssetSummaryPanel } from '../components/AssetSummaryPanel';
import { AssetCardList } from '../components/AssetCardList';
import { AssetWaterfallList } from '../components/AssetWaterfallList';
import { AssetPreviewModal } from '../components/AssetPreviewModal';
import { ProjectExplorerBreadcrumb } from '../components/ProjectExplorerBreadcrumb';
import { ExplorerToolbar } from '../components/ExplorerToolbar';
import { ExplorerContextMenu } from '../components/ExplorerContextMenu';
import type { ExplorerContextMenuCallbacks } from '../components/ExplorerContextMenu';
import { ExplorerDetailTable } from '../components/ExplorerDetailTable';
import type { ExplorerRow } from '../components/ExplorerDetailTable';
import { ExplorerFolderGrid } from '../components/ExplorerFolderGrid';
import { FolderInspectorDrawer } from '../components/FolderInspectorDrawer';
import { ShareModal } from '../components/ShareModal';
import { BatchMoveAssetsModal } from '../components/BatchMoveAssetsModal';
import { BatchPrefixModal } from '../components/BatchPrefixModal';
import { FolderTrashModal } from '../components/FolderTrashModal';
import { MoveFolderModal } from '../components/MoveFolderModal';
import { ProjectDuplicatesModal } from '../components/ProjectDuplicatesModal';
import { ProjectMembersDrawer } from '../components/ProjectMembersDrawer';
import { RenameFolderModal } from '../components/RenameFolderModal';
import { RequestAccessModal } from '../components/RequestAccessModal';
import { RequestLinkCreateModal } from '../components/RequestLinkCreateModal';
import { NewFolderModal } from '../components/NewFolderModal';
import { useViewMode } from '../hooks/use-view-mode';
import { useArchiveDownload } from '../hooks/use-archive-download';
import {
  useDualSelection, useExplorerContextMenuState, usePcAssetDeepLink, folderChainNames,
} from '../hooks/use-project-explorer-state';
import { useCompactViewport } from '../lib/use-viewports';
import { scrollMainToTop } from '../lib/main-scroll';
import { useKeyboardVisible, useKeyboardViewportHeight } from '../lib/use-keyboard-visible';
import { useUpload } from '../lib/upload-store';
import { useDownloads } from '../lib/download-store';
import { downloadAsset } from '../lib/asset-download';
import { errorMessage } from '../api/client';
import type { Asset, Folder } from '../api/types';

export default function ProjectDetailPage() {
  const { projectId, folderId: paramFolderId } = useParams<{ projectId: string; folderId?: string }>();
  const navigate = useNavigate();
  // hooks 置顶(compact 判定唯一源,见 use-viewports 模块注释:首过返回 mobile,
  // 分支只切 JSX,不挂不同数量的 hook)
  const compact = useCompactViewport();
  const kbVisible = useKeyboardVisible();
  const kbViewportHeight = useKeyboardViewportHeight();
  // 三视图模式(localStorage 持久化,hooks 置顶):compact 分支不消费,仅桌面分支读写
  const [viewMode, setViewMode] = useViewMode();
  const { message, modal } = App.useApp();

  const { data: project } = useProject(projectId);
  // 项目级上传权限(uploader/admin):建根目录、FolderTree 新建入口用;
  // 后端对建目录/上传都强制 can_upload,这里只是 UI 门控
  const canUploadProject = !!project?.my_roles?.includes('admin')
    || !!project?.my_roles?.includes('uploader');
  const { data: me } = useMe();
  const {
    data: folders, isLoading: foldersLoading, isFetching: foldersRefreshing,
    refetch: refetchFolders,
  } = useFolders(projectId);

  // ── 状态与 URL 单一真源(§5.5 第 21.1):activeFolderId 纯派生自路由 param ──
  // PC 端不再自动纠正到 folders[0](null = 项目根视图);compact 保留「无 param
  // 落首个可见夹」。删除原 useEffect 自动选中(state → 派生,消除竞态与幽灵纠正)。
  const activeFolderId = paramFolderId ?? (compact ? folders?.[0]?.id ?? null : null);

  // paramFolderId 失效(folders 加载完确认不可见:被删/失权)→ replace 回项目根 +
  // 轻提示(§5.5 第 21.1)。folders 后台刷新窗口(foldersRefreshing)不判定:
  // 新建夹 onCreated 先导航后刷新,stale 列表里还没有新夹,贸然回弹会吞掉导航。
  useEffect(() => {
    if (!paramFolderId || foldersLoading || foldersRefreshing) return;
    if (folders && !folders.some(f => f.id === paramFolderId)) {
      navigate(`/projects/${projectId}`, { replace: true });
      if (!compact) message.info('目标文件夹可能已被删除或无访问权限,已返回项目根');
    }
  }, [paramFolderId, folders, foldersLoading, foldersRefreshing, navigate, projectId, compact, message]);

  const { data: folder } = useFolder(activeFolderId ?? undefined);
  // 服务端分页:超一页的 folder 走后端 limit/offset,旧文件不再被 100 条截断吞掉
  const [page, setPage] = useState(1);
  const { data: assets, isLoading: assetsLoading, isFetching, refetch } =
    useAssets(activeFolderId ?? undefined, page, ASSETS_PAGE_SIZE);
  // useMemo 包稳 `?? []` 兜底数组的引用(兜底时每 render 新建导致下游 useMemo 失效,规则建议的等价变换)
  const assetItems = useMemo(() => assets?.items ?? [], [assets]);
  const assetTotal = assets?.total ?? 0;
  // 空态 JSX:PC 网盘式详情表/瀑布流的 emptyText 共用同一常量
  // (照 FolderDetailPage emptyDesc 模式去重);compact 分支 AssetCardList 的空态是
  // 另一形态(带 textAlign),不在本次范围
  const tableEmpty: ReactNode = (
    <div style={{ padding: '60px 16px' }}>
      <FileText size={32} strokeWidth={1.3}
                style={{ color: 'var(--ms-hairline)' }} />
      <div style={{
        marginTop: 12, fontSize: 13, color: 'var(--ms-ink-muted)',
      }}>{folder?.my_can_upload ? '空文件夹 — 上传文件开始' : '空文件夹(无上传权限,如需上传请联系项目管理员)'}</div>
    </div>
  );

  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  // PR-1: 批量文件名前缀 — 选中多个文件时统一加/去前缀
  const [batchPrefixOpen, setBatchPrefixOpen] = useState(false);
  // compact 专属 UI 状态(桌面分支不消费;hooks/状态置顶约定 → 无条件声明):
  // 树 Drawer / folder 管理 Drawer / 详情 Drawer(state 存 assetItems 的 index 而非 id,
  // ‹ n/N › 切张只换内容,Drawer 常驻)
  const [treeOpen, setTreeOpen] = useState(false);
  const [manageOpen, setManageOpen] = useState(false);
  const [detailIndex, setDetailIndex] = useState<number | null>(null);

  // ── PC 网盘化状态(§5.5 第 21 条;hooks 置顶无条件调用,compact 不消费)──
  // 双选集:文件夹 + 文件分离(§5.5 第 21.2;compact 继续消费上方 selectedIds 原语义)
  const selection = useDualSelection();
  // 右键悬浮菜单受控状态(单实例,四态 context 由 PC 分支构建注入)
  const ctxMenu = useExplorerContextMenuState();
  // 双击文件直开预览(§5.5 第 21.4;index 进 assetItems 全序)
  const [previewIndex, setPreviewIndex] = useState<number | null>(null);
  // 右侧属性/权限抽屉(§5.5 第 21.8):folder 态存 Folder 对象,asset 态存 assetItems
  // 下标(与 compact detailIndex 同「存 index 不存 id」口径,‹ n/N › 切张只换内容)
  const [inspectorFolder, setInspectorFolder] = useState<Folder | null>(null);
  const [inspectorAssetIndex, setInspectorAssetIndex] = useState<number | null>(null);
  // 抽屉 folder 态的「完整路径」名链(面包屑同源回溯;hook 必须置顶,compact 恒空数组不消费)
  const inspectorPathNames = useMemo(
    () => folderChainNames(folders ?? [], inspectorFolder?.id ?? null),
    [folders, inspectorFolder],
  );
  // 分享弹窗两态(§5.5 第 21.8:folder 与 asset)
  const [shareTarget, setShareTarget] = useState<
    { kind: 'asset' | 'folder'; id: string; label: string } | null
  >(null);
  // 右键「新建子文件夹」的父夹(默认 null = compact/工具栏语义,以当前所在夹为父)
  const [newFolderParent, setNewFolderParent] = useState<Folder | null>(null);
  // 整夹 / 混合多选打包下载编排(§5.4 第 14 条)
  const archive = useArchiveDownload();

  // 切 folder 回第一页并清空选择:分页选择只针对当前窗口,跨页保留会产生
  // 「选中但未加载 → 批量操作静默漏掉」的错位。render 期比较旧值重置
  // (React「adjust state on prop change」模式,不走 setState-in-effect)。
  // §5.5 第 21.2:PC 双选集 / 预览 / 详情抽屉 / 右键菜单随目录切换一并重置
  const [prevFolder, setPrevFolder] = useState<string | null>(activeFolderId);
  if (prevFolder !== activeFolderId) {
    setPrevFolder(activeFolderId);
    setPage(1);
    setSelectedIds([]);
    setDetailIndex(null);
    selection.reset();
    setPreviewIndex(null);
    setInspectorFolder(null);
    setInspectorAssetIndex(null);
    ctxMenu.closeMenu();
  }

  // ── PC 搜索深链定位 ?asset=<uuid>(§5.5 第 21.5)──
  // FolderDetailPage §4.2 完整模式复用(实现收敛在 use-project-explorer-state.ts):
  // locate 定位页码 → 跳页 → consumedAsset 一次性消费 → highlightId +
  // [data-asset-id] scrollIntoView + onHit 自动滑出 FolderInspectorDrawer(asset 态)。
  // 置于 prevFolder 重置块之后:同 render 的「切夹重置」先执行,深链命中再开抽屉。
  const highlightId = usePcAssetDeepLink({
    folderId: activeFolderId,
    items: assetItems,
    isFetching,
    goToPage: setPage,
    onHit: (index) => { if (!compact) setInspectorAssetIndex(index); },
  });

  // 分页器钉在表格区下方(不随行滚动);翻页/切夹把表格滚回顶部
  const tableScrollRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    tableScrollRef.current?.scrollTo({ top: 0 });
  }, [activeFolderId]);

  const selectedAssets = useMemo(
    () => assetItems.filter(a => selectedIds.includes(a.id)),
    [assetItems, selectedIds],
  );
  // PR-1 跨页保留选中:selectedIds 可能含未加载页的 id。id → Asset 索引供批量
  // 操作区分「已加载(有 filename)/未加载(用 id 占位)」;当前页 id 集合供
  // 自绘全选做并/差集与 checked/indeterminate 派生
  const assetById = useMemo(() => new Map(assetItems.map(a => [a.id, a])), [assetItems]);
  const pageIdSet = useMemo(() => new Set(assetItems.map(a => a.id)), [assetItems]);
  // 自绘全选的派生态:按「当前页 id 与 selectedIds 的交集数」对比当前页行数
  // (不再用 selectedIds.length 对比全量行数 — 跨页保留后语义坏)。selectedAssets
  // 即交集(按当前页过滤),长度可直接用
  const allPageSelected = assetItems.length > 0 && selectedAssets.length === assetItems.length;
  const somePageSelected = selectedAssets.length > 0 && !allPageSelected;

  // ── PC 派生(§5.5 第 21.3):当前目录直接子文件夹 / 根视图 / PC 已加载选中 ──
  // (hooks 置顶;compact 渲染不消费但派生成本低)
  const childFolders = useMemo(
    () => (folders ?? []).filter(f => (f.parent_folder_id ?? null) === activeFolderId),
    [folders, activeFolderId],
  );
  const pcSelectedAssets = useMemo(
    () => assetItems.filter(a => selection.selectedAssetIds.includes(a.id)),
    [assetItems, selection.selectedAssetIds],
  );

  const upload = useUpload();
  const downloads = useDownloads();
  const dlLink = useDownloadLink();
  const del = useDeleteAsset();
  const delFolder = useDeleteFolder();
  // 项目逻辑删除(project_deleter 权限):详情页头部入口,删除后跳回项目列表
  const delProject = useDeleteProject();
  // 同 PR-2 回落口径:is_project_deleter 已含系统 admin,旧后端无字段回落 is_system_admin
  const canDeleteProject = !!me && (me.is_project_deleter ?? me.is_system_admin);
  // 删除文件闸门(2026-10-16/F12):对象级管理员(my_can_admin)∨ 组织级「删除文件与
  // 文件夹」组授权(my_delete_grant)任一即放行;旧后端无 my_delete_grant → undefined
  // 视为 false。sensitive 的差异口径不在此收口,见回收站/删夹各使用点
  const canDeleteFiles = !!(folder?.my_can_admin || folder?.my_delete_grant);
  // 删除文件夹闸门(F12):普通夹 = can_upload(与创建对称)∨ my_delete_grant;
  // sensitive 夹维持仅对象级管理员 can_admin(组织开关不穿透 sensitive)
  const canDeleteThisFolder = !!folder
    && (folder.is_sensitive
      ? !!folder.my_can_admin
      : !!(folder.my_can_upload || folder.my_delete_grant));
  // W4/W5 目录重组闸门(六项优化 2026-10-17):普通夹 can_upload(与创建对称;
  // 移动是重组不是删除,不复用删除闸门,方案决策点 19)、sensitive 夹 can_admin。
  // sensitive 源「移动」一律禁(FGA parent 必挂 project,后端 enforce)
  const canRenameThisFolder = !!folder
    && (folder.is_sensitive ? !!folder.my_can_admin : !!folder.my_can_upload);
  const canMoveThisFolder = !!folder && !folder.is_sensitive && !!folder.my_can_upload;
  // W6 批量移动源夹闸门:与重命名同式(源 sensitive 需 can_admin,后端逐源夹 enforce)
  const canBatchMoveFromThisFolder = canRenameThisFolder;

  const [applyAsset, setApplyAsset] = useState<Asset | null>(null);
  const [applySensitive, setApplySensitive] = useState(false);
  const [newFolderMode, setNewFolderMode] = useState<'root' | 'child' | null>(null);
  const [membersOpen, setMembersOpen] = useState(false);
  // W4/W5:目录改名 / 移动目标(folder 对象来自树节点菜单或 header 入口)
  const [renameTarget, setRenameTarget] = useState<Folder | null>(null);
  const [moveTarget, setMoveTarget] = useState<Folder | null>(null);
  // W6:批量移动弹窗(一期项目内)
  const [batchMoveOpen, setBatchMoveOpen] = useState(false);
  // #151: 批量打标 — 选中多个文件时统一加标签
  const [bulkTagOpen, setBulkTagOpen] = useState(false);
  // #129: folder admin 才显"申请链接"按钮 — folder 级精细化授权入口(compact header)
  const [linkOpen, setLinkOpen] = useState(false);
  // 回收站:普通夹 folder admin 或持组织级删除授权(my_delete_grant)者可管理;
  // sensitive 夹仅系统 admin(后端同规则 — 敏感目录 can_view 不含项目 admin,
  // 回收站不能成为其窥探文件名的侧信道)
  const [trashOpen, setTrashOpen] = useState(false);
  const canSeeTrash = canDeleteFiles
    && (!folder?.is_sensitive || !!me?.is_system_admin);
  const { data: trash } = useTrashAssets(activeFolderId ?? undefined, canSeeTrash);
  const trashCount = trash?.total ?? 0;

  // 重复文件检测与清理(2026-12-24 方案 §5.9):PC 工具栏入口,权限 = 组级
  // duplicate_cleaner 开关,旧后端无该可选字段时回落 is_system_admin 口径
  // (检测/清理端点守门本就含 admin 直通)
  const [duplicatesOpen, setDuplicatesOpen] = useState(false);
  const canCleanDuplicates = !!me && (me.is_duplicate_cleaner ?? me.is_system_admin);

  // ── 目录导航统一出口(§5.5 第 21.1)──
  // compact 沿用 replace(FolderTree 选夹原行为);PC 浏览导航 push 浏览器历史栈
  const navigateFolder = (fid: string, replace: boolean) => {
    navigate(`/projects/${projectId}/folders/${fid}`, { replace });
  };
  const onFolderSelect = (fid: string) => navigateFolder(fid, true);

  const handleDownload = async (a: Asset, opts?: { forceOriginal?: boolean }) => {
    try {
      // F12:统一走共享 helper(livp 默认请求解包 zip,未就绪回落原始 + 提示;
      // 非 livp 行为零变化)。403 上抛 → 申请弹窗(既有行为)。
      // forceOriginal = 右键「下载源文件 (.livp)」次选项
      await downloadAsset({ dlLink, downloads, message }, a, opts);
    } catch (e: unknown) {
      const err = e as { response?: { status?: number } };
      if (err.response?.status === 403) setApplyAsset(a);
      else message.error(errorMessage(e, '下载失败'));
    }
  };

  // ── 批量删除(双选集共用同一流程,各自包装;compact 包装签名不变 JSX 零改动)──
  // 逐条 DELETE;已加载项逐条报错,未加载项按 id 聚合计数;删光当前页回退一页
  const runBulkDelete = async (ids: string[], clearSelection: () => void) => {
    let ok = 0, fail = 0, unloadedFail = 0, okOnPage = 0;
    for (const id of ids) {
      const a = assetById.get(id);
      try {
        await del.mutateAsync(id);
        ok++;
        if (pageIdSet.has(id)) okOnPage++;
      } catch (e) {
        fail++;
        if (a) message.error(`${a.filename}: ${errorMessage(e)}`);
        else unloadedFail++;
      }
    }
    if (unloadedFail > 0) message.error(`${unloadedFail} 个未加载文件删除失败`);
    if (ok > 0) message.success(`删除 ${ok} 个文件${fail > 0 ? ` · 失败 ${fail}` : ''}`);
    clearSelection();
    // 删光当前页时回退一页,避免停在空尾页(page 变化触发重取,无需再 refetch);
    // 跨页删除后选中行从当前页消失,按「当前页剩余未删行数」判定
    if (page > 1 && assetItems.length - okOnPage === 0) setPage(page - 1);
    else refetch();
  };

  // 删除 >100 加耗时提示(逐条 DELETE 循环,量大时明显变慢)
  const confirmBulkDeleteFor = (ids: string[], clearSelection: () => void) => {
    if (ids.length > 100) {
      modal.confirm({
        title: `删除 ${ids.length} 个文件?`,
        content: '数量较多,逐个提交需要一些时间,期间请保持页面打开。',
        okText: '继续删除',
        okButtonProps: { danger: true },
        onOk: () => runBulkDelete(ids, clearSelection),
      });
    } else {
      void runBulkDelete(ids, clearSelection);
    }
  };

  // compact 包装(消费 selectedIds 原语义;JSX 调用点签名不变)
  const confirmBulkDelete = () => confirmBulkDeleteFor(selectedIds, () => setSelectedIds([]));

  // 删除文件夹:须 文件夹空(无子夹 + 无活跃文件)**且 回收站空**。
  // UI 预判只为按钮禁用态,真实判定以后端为准(后端 enforce 同规则)
  const folderChildCount = folders?.filter(f => f.parent_folder_id === activeFolderId).length ?? 0;
  const folderIsEmpty = assetTotal === 0 && folderChildCount === 0;
  const folderDeletable = folderIsEmpty && trashCount === 0;

  // 项目逻辑删除(§6):深隐藏 + 可恢复;成功跳回项目列表(详情已 404,不能停留)。
  // 列表/已删除列表缓存由 useDeleteProject onSuccess 失效
  const handleDeleteProject = async () => {
    if (!projectId || !project) return;
    try {
      await delProject.mutateAsync(projectId);
      message.success(`项目「${project.name}」已删除,可在项目列表「已删除项目」中恢复`);
      navigate('/projects');
    } catch (e) {
      message.error(errorMessage(e, '删除项目失败'));
    }
  };

  const handleDeleteFolder = async () => {
    if (!folder || !projectId) return;
    const parentId = folder.parent_folder_id;
    try {
      await delFolder.mutateAsync({ folder_id: folder.id, project_id: projectId });
      message.success(`文件夹「${folder.name}」已删除`);
      // 回上一级:有父文件夹则切到父;根夹顺延到剩余列表第一个。不能回项目页
      // 依赖自动选中 effect —— 它跑在 folders 旧缓存上,被删夹排序第一时会被
      // 重新选回且 staleTime 内无自愈(幽灵文件夹)
      const rest = (folders ?? []).filter(f => f.id !== folder.id);
      if (parentId) onFolderSelect(parentId);
      else if (rest.length > 0) onFolderSelect(rest[0].id);
      else {
        navigate(`/projects/${projectId}`);
      }
    } catch (e) {
      message.error(errorMessage(e, '删除文件夹失败'));
    }
  };

  // W4/W5:FolderTree 节点菜单闸门(compact Drawer 用)。列表端点不回填 my_can_*
  // (仅 get_folder 回填),节点级只能按项目角色 + is_system_admin 预判;sensitive
  // 节点不渲菜单(can_admin 无法从列表判定,避免 403 入口),sensitive 改名走
  // header 入口(get_folder 回填真实 my_can_admin)。真实判定以后端 enforce 为准
  const folderNodeActions = useCallback((f: Folder): { rename: boolean; move: boolean } | null => {
    if (me?.is_system_admin) return { rename: true, move: !f.is_sensitive };
    if (!canUploadProject || f.is_sensitive) return null;
    return { rename: true, move: true };
  }, [me?.is_system_admin, canUploadProject]);

  if (foldersLoading) return <Skeleton active />;

  // 项目没有任何可见 folder(compact 沿用旧空态整屏,零结构改动;
  // PC 走下方单栏布局内的项目根友好空态,§5.5 第 21.7)
  if (compact && (!folders || folders.length === 0)) {
    return (
      <div>
        <AppBreadcrumb />
        <div style={{
          marginTop: 60, padding: '60px 40px', textAlign: 'center',
          background: 'var(--ms-surface)', border: '1px dashed var(--ms-hairline)',
          borderRadius: 'var(--ms-radius-lg)',
        }}>
          <FolderIcon size={36} strokeWidth={1.3}
                      style={{ color: 'var(--ms-hairline)', marginBottom: 18 }} />
          <div style={{
            fontFamily: 'var(--ms-font-display)', fontSize: 18, fontWeight: 500,
            color: 'var(--ms-ink)', marginBottom: 8,
          }}>本项目还没有文件夹</div>
          <p style={{ margin: 0, fontSize: 13, color: 'var(--ms-ink-muted)',
                      maxWidth: 320, marginInline: 'auto' }}>
            {canUploadProject
              ? '新建一个开始管理素材,或申请加入已有的 sensitive 目录。'
              : '该项目还没有文件夹;无上传权限,如需上传素材请联系项目管理员。'}
          </p>
          <Space style={{ marginTop: 24 }}>
            {canUploadProject && (
              <Button type="primary" icon={<FolderPlus size={14} strokeWidth={2} />}
                      onClick={() => setNewFolderMode('root')}>
                新建第一个文件夹
              </Button>
            )}
            <Button onClick={() => setApplySensitive(true)}
                    icon={<Key size={14} strokeWidth={2} />}>
              申请 sensitive 目录
            </Button>
            {canDeleteProject && project && (
              <Popconfirm
                title={`删除项目「${project.name}」?`}
                description="删除后所有成员均不可见;数据保留,可在项目列表「已删除项目」中恢复"
                okText="删除" okButtonProps={{ danger: true }}
                onConfirm={handleDeleteProject}
              >
                <Button danger icon={<Trash2 size={14} strokeWidth={1.8} />}
                        loading={delProject.isPending}>
                  删除项目
                </Button>
              </Popconfirm>
            )}
          </Space>
        </div>
        {applySensitive && (
          <RequestAccessModal
            open onClose={() => setApplySensitive(false)}
            targetId="" targetName="(请输入 folder UUID)"
            targetType="sensitive_folder" defaultAction="access"
          />
        )}
        {newFolderMode && projectId && (
          <NewFolderModal
            open
            onClose={() => setNewFolderMode(null)}
            projectId={projectId}
            onCreated={(fid) => navigateFolder(fid, true)}
          />
        )}
      </div>
    );
  }

  // ─── 共享 modal/抽屉群:PC / compact 两分支共用 ──────────────────────────
  // (均 portal 渲染,挂在哪个 return 里与最终 DOM 位置无关;抽出来避免两分支重复)
  // 批量打标/前缀/移动的选集 props 按分支取:compact 消费 selectedIds 原语义,
  // PC 消费双选集的 selectedAssetIds(§5.5 第 21.2)
  const hasSelection = selectedIds.length > 0;
  const modals = (
    <>
      {applyAsset && (
        <RequestAccessModal
          open onClose={() => setApplyAsset(null)}
          targetId={applyAsset.id} targetName={applyAsset.filename}
          targetType="asset" defaultAction="download"
        />
      )}

      {/* PC 项目根空态的「申请 sensitive 目录」入口(compact 空态整屏自带一份,
          两分支不同时挂载,不重复) */}
      {applySensitive && !compact && (
        <RequestAccessModal
          open onClose={() => setApplySensitive(false)}
          targetId="" targetName="(请输入 folder UUID)"
          targetType="sensitive_folder" defaultAction="access"
        />
      )}

      {newFolderMode && projectId && (
        <NewFolderModal
          open
          onClose={() => { setNewFolderMode(null); setNewFolderParent(null); }}
          projectId={projectId}
          // 右键「新建子文件夹」指定父夹;其余入口(compact 树/工具栏/空白区)
          // newFolderParent=null → 以当前所在夹为父,与原行为一致
          parentFolderId={newFolderMode === 'child'
            ? (newFolderParent?.id ?? activeFolderId ?? undefined) : undefined}
          parentName={newFolderMode === 'child'
            ? (newFolderParent?.minio_prefix ?? folder?.minio_prefix) : undefined}
          parentIsSensitive={newFolderMode === 'child'
            ? (newFolderParent ? newFolderParent.is_sensitive : folder?.is_sensitive) : false}
          onCreated={(fid) => navigateFolder(fid, compact)}
        />
      )}

      {project && me && (
        <ProjectMembersDrawer
          open={membersOpen}
          onClose={() => setMembersOpen(false)}
          project={project}
          me={me}
        />
      )}

      {/* #129: folder admin 的"申请链接"modal — 生成 folder 级请求链接(compact header) */}
      {folder && folder.my_can_admin && (
        <RequestLinkCreateModal
          open={linkOpen}
          onClose={() => setLinkOpen(false)}
          targetType={folder.is_sensitive ? 'sensitive_folder' : 'folder'}
          targetId={folder.id}
          targetName={folder.name}
        />
      )}

      {/* #151: 批量打标 modal(assets 仅当前页已加载选中项,明细展示用;
          提交按选中集全量逐 id PATCH + labels_mode=merge) */}
      <BulkTagModal
        open={bulkTagOpen}
        onClose={() => setBulkTagOpen(false)}
        assets={compact ? selectedAssets : pcSelectedAssets}
        selectedIds={compact ? selectedIds : selection.selectedAssetIds}
      />

      {/* PR-1: 批量前缀 modal(桌面 + compact 共用;全部成功清空选中,
          中途失败保留未提交的剩余选中供重试) */}
      <BatchPrefixModal
        open={batchPrefixOpen}
        onClose={() => setBatchPrefixOpen(false)}
        assets={compact ? selectedAssets : pcSelectedAssets}
        selectedIds={compact ? selectedIds : selection.selectedAssetIds}
        onSettle={(remaining) => {
          setBatchPrefixOpen(false);
          if (compact) setSelectedIds(remaining);
          else selection.setSelectedAssetIds(remaining);
        }}
      />

      {/* 回收站:本文件夹软删文件(恢复 / 彻底清除) */}
      {folder && (
        <FolderTrashModal
          folderId={folder.id}
          open={trashOpen}
          onClose={() => setTrashOpen(false)}
        />
      )}

      {/* W4/W5:目录改名 / 移动(入口 = compact header/树节点菜单 + PC 右键菜单;
          条件挂载 → 弹窗内 state 随目标切换自动复位) */}
      {renameTarget && (
        <RenameFolderModal
          open
          onClose={() => setRenameTarget(null)}
          folder={renameTarget}
        />
      )}
      {moveTarget && (
        <MoveFolderModal
          open
          onClose={() => setMoveTarget(null)}
          folder={moveTarget}
          folders={folders ?? []}
          projectName={project?.name}
        />
      )}

      {/* W6:批量移动(一期项目内;结果视图含 skipped 逐条中文原因与 fga_pending。
          提交成功关闭时清空选中 —— 已移动/跳过的行不再属于本夹语义,保留会误导批量操作;
          条件挂载 → result/target 随重开自动复位,防上次结果残留成「幽灵成功弹窗」;
          sourceFolderId 仅禁选源夹自身,不级联子夹) */}
      {batchMoveOpen && (
        <BatchMoveAssetsModal
          open
          onClose={() => setBatchMoveOpen(false)}
          onMoved={() => {
            setBatchMoveOpen(false);
            if (compact) setSelectedIds([]);
            else selection.reset();
          }}
          projectId={projectId ?? ''}
          projectName={project?.name}
          folders={folders ?? []}
          assets={compact ? selectedAssets : pcSelectedAssets}
          selectedIds={compact ? selectedIds : selection.selectedAssetIds}
          sourceFolderId={activeFolderId}
        />
      )}

      {/* PC 网盘化(§5.5 第 21.8):分享弹窗 folder / asset 两态 */}
      {shareTarget && (
        <ShareModal
          open
          onClose={() => setShareTarget(null)}
          target={shareTarget}
        />
      )}
    </>
  );

  // ─── compact(<1024):单栏工作区(方案 §3.1)─────────────────────────────
  // 放弃 PC 的 height:calc(100vh-…) 内滚,自然文档流滚动;外层无固定高/圆角/阴影。
  if (compact) {
    const detailAsset = detailIndex != null ? assetItems[detailIndex] : null;
    // 键盘弹起:Drawer 收缩为 visualViewport.height - 顶栏(56),打标输入框不被遮挡
    const drawerHeight = kbViewportHeight != null ? kbViewportHeight - 56 : 'min(72vh, 72dvh)';
    const toggleSelect = (id: string) =>
      setSelectedIds(prev => prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id]);

    return (
      <div className="ms-enter">
        {/* folder header — 最左 = 树 Drawer 触发(hamburger + 当前夹名 + chevron-down) */}
        <div style={{ padding: '2px 0 10px', borderBottom: '1px solid var(--ms-hairline-soft)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Button type="text" onClick={() => setTreeOpen(true)} style={{
              flex: 1, minWidth: 0, height: 44, maxWidth: '100%',
              justifyContent: 'flex-start', padding: '0 8px', gap: 8,
            }}>
              <Menu size={18} strokeWidth={1.8} style={{ flexShrink: 0, color: 'var(--ms-ink-muted)' }} />
              <span style={{
                flex: 1, minWidth: 0, textAlign: 'left',
                overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                fontFamily: 'var(--ms-font-display)', fontSize: 16, fontWeight: 500,
                color: 'var(--ms-ink)', letterSpacing: '-0.01em',
              }}>{folder?.name ?? '—'}</span>
              <ChevronDown size={16} strokeWidth={1.8}
                           style={{ flexShrink: 0, color: 'var(--ms-ink-subtle)' }} />
            </Button>
            {folder?.is_sensitive && (
              <span title="敏感目录" style={{
                display: 'inline-flex', alignItems: 'center', gap: 4,
                padding: '2px 8px', flexShrink: 0,
                background: 'var(--ms-accent-soft)',
                color: 'var(--ms-accent)',
                borderRadius: 3,
                fontSize: 10.5, fontWeight: 500, letterSpacing: '0.02em',
              }}>
                <Lock size={10} strokeWidth={2.2} />
                SENSITIVE
              </span>
            )}
            {folder && folder.my_can_admin && (
              <Button size="small" icon={<Settings size={13} strokeWidth={1.8} />}
                      onClick={() => setManageOpen(true)}>
                管理
              </Button>
            )}
          </div>
          {/* 第二行(wrap):权限 chips + folder 级操作(成员/申请链接/删除文件夹) */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginTop: 6 }}>
            {folder && <MyFolderPerms folder={folder} />}
            {project && me && (
              <Button size="small" icon={<UsersIcon size={13} strokeWidth={1.8} />}
                      onClick={() => setMembersOpen(true)}>
                成员
              </Button>
            )}
            {folder && folder.my_can_admin && (
              <Tooltip title="生成申请链接,发给别人让他申请这个文件夹的临时下载权限">
                <Button size="small" icon={<Link2 size={13} strokeWidth={1.8} />}
                        onClick={() => setLinkOpen(true)}>
                  申请链接
                </Button>
              </Tooltip>
            )}
            {/* W4/W5:目录改名/移动到(普通夹 can_upload;sensitive 夹 can_admin 且禁移动) */}
            {canRenameThisFolder && (
              <Button size="small" icon={<Pencil size={13} strokeWidth={1.8} />}
                      onClick={() => { if (folder) setRenameTarget(folder); }}>
                重命名
              </Button>
            )}
            {canMoveThisFolder && (
              <Button size="small" icon={<FolderInput size={13} strokeWidth={1.8} />}
                      onClick={() => { if (folder) setMoveTarget(folder); }}>
                移动到
              </Button>
            )}
            {canDeleteThisFolder && (
              <Popconfirm
                title={`删除文件夹「${folder.name}」?`}
                description={trashCount > 0
                  ? `回收站内还有 ${trashCount} 个已删除文件,请先清空回收站`
                  : '删除后不可恢复'}
                okText="删除" okButtonProps={{ danger: true }}
                onConfirm={handleDeleteFolder}
              >
                <Tooltip title={folderDeletable
                  ? '删除当前文件夹(不可恢复)'
                  : trashCount > 0
                    ? `请先清空回收站(还有 ${trashCount} 个已删除文件)`
                    : '先删除文件夹内所有文件'}>
                  <Button size="small" danger icon={<Trash2 size={13} strokeWidth={1.8} />}
                          disabled={!folderDeletable} loading={delFolder.isPending}>
                    删除文件夹
                  </Button>
                </Tooltip>
              </Popconfirm>
            )}
            {/* 项目逻辑删除(project_deleter):详情页头部入口 */}
            {canDeleteProject && project && (
              <Popconfirm
                title={`删除项目「${project.name}」?`}
                description="删除后所有成员均不可见;数据保留,可在项目列表「已删除项目」中恢复"
                okText="删除" okButtonProps={{ danger: true }}
                onConfirm={handleDeleteProject}
              >
                <Button size="small" danger icon={<Trash2 size={13} strokeWidth={1.8} />}
                        loading={delProject.isPending}>
                  删除项目
                </Button>
              </Popconfirm>
            )}
          </div>
          {folder?.minio_prefix && (
            <div style={{
              marginTop: 4,
              fontFamily: 'var(--ms-font-mono)',
              fontSize: 11,
              color: 'var(--ms-ink-subtle)',
              // 长路径窄屏不撑破 x 轴(单行省略);PC 分支保持换行原样
              overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
            }}>{folder.minio_prefix}</div>
          )}
        </div>

        {/* actions bar — 允许 wrap;批量打标/删除收进底部批量操作栏,批量下载不做(§3.1) */}
        <div style={{
          padding: '10px 0',
          borderBottom: '1px solid var(--ms-hairline-soft)',
          display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap',
        }}>
          {/* 全选只作用于当前页(服务端分页只加载本页):勾选 = 当前页 id 并入选中,
              取消 = 从选中剔除当前页 id(跨页保留的其它页 id 不受影响);
              checked/indeterminate 按「当前页 id 与 selectedIds 的交集数」派生 */}
          <Checkbox
            indeterminate={somePageSelected}
            checked={allPageSelected}
            onChange={(e) => setSelectedIds(prev => e.target.checked
              ? [...new Set([...prev, ...assetItems.map(a => a.id)])]
              : prev.filter(id => !pageIdSet.has(id)))}
          />
          <span style={{ fontSize: 12.5, color: 'var(--ms-ink-muted)' }}>
            {hasSelection ? (
              <>已选 <span className="ms-mono" style={{ color: 'var(--ms-accent)', fontWeight: 500 }}>
                {selectedIds.length}</span> / 本页 {assetItems.length}</>
            ) : (
              <>共 <span className="ms-mono">{assetTotal}</span> 个文件</>
            )}
          </span>
          <Space size={6} wrap>
            <Tooltip title={folder?.my_can_upload ? '' : '无上传权限 — 请联系项目管理员授 uploader 角色'}>
              <Button size="small" type="primary"
                      icon={<Upload size={13} strokeWidth={2} />}
                      disabled={!folder?.my_can_upload}
                      onClick={() => activeFolderId && upload.open(activeFolderId)}>上传</Button>
            </Tooltip>
            {/* 回收站:普通夹 folder admin 或删除授权者;sensitive 夹仅系统 admin */}
            {canSeeTrash && (
              <Button size="small" icon={<Archive size={13} strokeWidth={2} />}
                      onClick={() => setTrashOpen(true)}>
                回收站{trashCount > 0 ? ` ${trashCount}` : ''}
              </Button>
            )}
            <Button size="small" icon={<RotateCw size={13} strokeWidth={2} />}
                    onClick={() => refetch()}>刷新</Button>
          </Space>
        </div>

        {/* 卡片列表 + 分页器(文档流普通块);勾选态追加批量栏高度 padding-bottom,
            防末端内容被 sticky 批量栏盖住。
            180 = 三块批量栏高度估算:行1 32 + 行2 2×2(两行 × 44)+ 行间 gap 8×2
            + 栏内上下 padding 12 + 栏 marginTop 12,再留真机余量(以真机实测微调) */}
        <div style={{ padding: '12px 0 0', paddingBottom: hasSelection ? 180 : 12 }}>
          <AssetCardList
            assets={assetItems}
            loading={assetsLoading || isFetching}
            emptyText={
              <div style={{ padding: '60px 16px', textAlign: 'center' }}>
                <FileText size={32} strokeWidth={1.3}
                          style={{ color: 'var(--ms-hairline)' }} />
                <div style={{
                  marginTop: 12, fontSize: 13, color: 'var(--ms-ink-muted)',
                }}>{folder?.my_can_upload ? '空文件夹 — 上传文件开始' : '空文件夹(无上传权限,如需上传请联系项目管理员)'}</div>
              </div>
            }
            selectable
            selectedIds={selectedIds}
            onToggle={toggleSelect}
            onOpen={setDetailIndex}
          />
          {assetTotal > ASSETS_PAGE_SIZE && (
            <div style={{
              padding: '4px 0 8px',
              display: 'flex', justifyContent: 'flex-end',
            }}>
              <Pagination
                size="small"
                current={page}
                pageSize={ASSETS_PAGE_SIZE}
                total={assetTotal}
                showSizeChanger={false}
                showTotal={(t) => `共 ${t} 个文件`}
                onChange={(p) => {
                  setPage(p);
                  // PR-1:跨页保留选中,翻页不再清空(切 folder 仍清空,见上方 prevFolder 逻辑)
                  setDetailIndex(null);
                  // compact 下 main 是滚动容器(window 不滚),回顶滚 main
                  scrollMainToTop();
                }}
              />
            </div>
          )}
        </div>

        {/* 批量操作栏(§3.1):sticky 钉在 main 滚动容器可视底(= TabBar 上沿);
            键盘弹起隐藏。不放「下载」— 移动端浏览器拦截连续多下载,下载走每卡行内按钮。
            确定性布局(方案 §4.2):刻意不引入 flexWrap,高度可静态预算 ——
            行1 = 已选计数 + flex 占位 + 「清空选择」(text 型视觉弱化);
            行2 = 打标/前缀/移动/删除 4 动作按钮 2×2 等宽网格(antd Button min-content
            ~85px,4 列在 320/375px 视口最小需 364px 溢出被裁;2 列每列 ≥124px 全宽安全)。
            扩展约定:行2 已占满 4 格,后续新按钮按行内追加或改 3×2 网格(轻操作可移入行1) */}
        {hasSelection && (
          <div style={{
            position: 'sticky',
            bottom: 0,
            zIndex: 'var(--ms-z-batchbar)',
            marginTop: 12,
            display: kbVisible ? 'none' : 'block',
            padding: '6px 8px 6px 14px',
            background: 'var(--ms-surface)',
            border: '1px solid var(--ms-hairline)',
            borderRadius: 'var(--ms-radius-lg)',
            boxShadow: 'var(--ms-shadow-md)',
          }}>
            {/* 行1:计数 + 轻操作(清空选择) */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span style={{ fontSize: 13, color: 'var(--ms-ink-muted)', flexShrink: 0 }}>
                已选 <span className="ms-mono" style={{ color: 'var(--ms-accent)', fontWeight: 500 }}>
                  {selectedIds.length}</span>
              </span>
              <div style={{ flex: 1 }} />
              <Button type="text" style={{ height: 32, flexShrink: 0 }}
                      onClick={() => setSelectedIds([])}>
                清空选择
              </Button>
            </div>
            {/* 行2:4 动作 2×2 等宽网格(4 列在 320/375px 视口溢出,见上注释);
                单钮 height 44 维持触达标准,icon 尺寸不变 */}
            <div style={{
              display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)',
              gap: 8, marginTop: 8,
            }}>
              <Button style={{ height: 44 }} icon={<Tags size={14} strokeWidth={2} />}
                      disabled={!folder?.my_can_upload} onClick={() => setBulkTagOpen(true)}>
                打标
              </Button>
              {/* PR-1: 批量前缀 — 门控随打标 = folder.my_can_upload */}
              <Button style={{ height: 44 }} icon={<Type size={14} strokeWidth={2} />}
                      disabled={!folder?.my_can_upload} onClick={() => setBatchPrefixOpen(true)}>
                前缀
              </Button>
              {/* W6: 批量移动(一期项目内)— 源夹门控:非 sensitive 需 my_can_upload、
                  sensitive 需 my_can_admin(后端逐源夹 enforce);移动端批量栏常显,
                  AssetCardList 多选后同款入口 */}
              <Button style={{ height: 44 }} icon={<FolderInput size={14} strokeWidth={2} />}
                      disabled={!canBatchMoveFromThisFolder} onClick={() => setBatchMoveOpen(true)}>
                移动
              </Button>
              <Popconfirm
                title={`删除 ${selectedIds.length} 个文件?`}
                description="软删除;管理员可在回收站恢复或彻底清除"
                okText="删除" okButtonProps={{ danger: true }}
                disabled={!canDeleteFiles}
                onConfirm={confirmBulkDelete}
              >
                <Button danger style={{ height: 44 }} icon={<Trash2 size={14} strokeWidth={2} />}
                        disabled={!canDeleteFiles} loading={del.isPending}>
                  删除
                </Button>
              </Popconfirm>
            </div>
          </div>
        )}

        {/* 左:FolderTree Drawer(替代 PC 左栏) */}
        <Drawer
          placement="left"
          open={treeOpen}
          onClose={() => setTreeOpen(false)}
          width="min(320px, 84vw)"
          title={project?.name}
          styles={{ body: { padding: 0, overflowY: 'auto' } }}
        >
          <FolderTree
            folders={folders ?? []}
            projectName={project?.name}
            activeFolderId={activeFolderId}
            onSelect={(fid) => { onFolderSelect(fid); setTreeOpen(false); }}
            onCreateRoot={canUploadProject ? () => setNewFolderMode('root') : undefined}
            onCreateChild={canUploadProject ? () => setNewFolderMode('child') : undefined}
            canUpload={canUploadProject}
            // W4/W5:移动端 Drawer 树不适合拖拽 → 走「移动到」菜单(§5.2)
            nodeActions={folderNodeActions}
            onRenameFolder={setRenameTarget}
            onMoveFolder={setMoveTarget}
          />
        </Drawer>

        {/* 单文件详情 bottom Drawer:内容 = AssetSummaryPanel 单选态原样复用;
            头部 ‹ n/N › 行内切换(批量过图选片)。预览 Modal 在 Drawer 内叠层:
            两者同 z 1000,靠 DOM 挂载序后者在上 — 不改 getContainer */}
        <Drawer
          placement="bottom"
          open={detailAsset != null}
          onClose={() => setDetailIndex(null)}
          height={drawerHeight}
          styles={{ body: { padding: 0, overflowY: 'auto' } }}
          title={
            <div style={{ display: 'flex', alignItems: 'center', gap: 4, minWidth: 0 }}>
              <Button type="text" size="small" aria-label="上一个"
                      icon={<ChevronLeft size={16} strokeWidth={1.8} />}
                      disabled={(detailIndex ?? 0) <= 0}
                      onClick={() => setDetailIndex(i => (i == null ? null : i - 1))} />
              <span className="ms-mono" style={{
                fontSize: 12.5, color: 'var(--ms-ink-muted)', flexShrink: 0,
              }}>{(detailIndex ?? 0) + 1} / {assetItems.length}</span>
              <Button type="text" size="small" aria-label="下一个"
                      icon={<ChevronRight size={16} strokeWidth={1.8} />}
                      disabled={(detailIndex ?? 0) >= assetItems.length - 1}
                      onClick={() => setDetailIndex(i => (i == null ? null : i + 1))} />
              <span style={{
                flex: 1, minWidth: 0, marginLeft: 6, fontSize: 13,
                color: 'var(--ms-ink-muted)',
                overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
              }}>{detailAsset?.filename}</span>
            </div>
          }
        >
          {detailAsset && (
            <AssetSummaryPanel selected={[detailAsset]} me={me} folder={folder}
              // B 包:同 FolderDetailPage 接线 — Drawer 标题与 modal 导航翻同一
              // state 天然同步;null 传 undefined 防导航条渲染
              list={assetItems} listIndex={detailIndex ?? undefined}
              onListIndexChange={setDetailIndex} />
          )}
        </Drawer>

        {/* folder 级管理面板:AssetSummaryPanel 空选态原样复用
            (内部自动渲染 FolderInvitePanel / FolderGrantsPanel) */}
        <Drawer
          placement="bottom"
          open={manageOpen}
          onClose={() => setManageOpen(false)}
          height={drawerHeight}
          title="文件夹管理"
          styles={{ body: { padding: 0, overflowY: 'auto' } }}
        >
          {folder && me && <AssetSummaryPanel selected={[]} me={me} folder={folder} />}
        </Drawer>

        {modals}
      </div>
    );
  }

  // ════════════════════════════════════════════════════════════════════════
  // PC(≥1024):纯单栏网盘式项目详情(§5.5 第 21.7,替代原三栏 Layout)
  // ════════════════════════════════════════════════════════════════════════
  const atRoot = activeFolderId == null;
  const pcSelFolders = selection.selectedFolderIds;
  const pcSelAssets = selection.selectedAssetIds;
  const totalPcSelected = pcSelFolders.length + pcSelAssets.length;
  // 仅选单文件夹时的 Folder 对象(工具栏单夹批量条;选集随切夹重置,恒在当前子夹内)
  const singleSelFolder = pcSelFolders.length === 1 && pcSelAssets.length === 0
    ? childFolders.find(f => f.id === pcSelFolders[0]) ?? null
    : null;
  const previewAsset = previewIndex != null ? assetItems[previewIndex] : undefined;
  const inspectorAsset = inspectorAssetIndex != null ? assetItems[inspectorAssetIndex] : undefined;
  const inspectorOpen = inspectorFolder != null || inspectorAsset != null;
  // 目标夹是否含直接子文件夹(列表端点不回子夹信息,由 folders 全量派生;禁删判定)
  const hasChildFolders = (fid: string) =>
    (folders ?? []).some(f => f.parent_folder_id === fid);

  // ── 权限初态(§5.5 第 21.6):夹内用父夹 my_can_*(OpenFGA 继承规则下子夹权限
  //    不弱于父夹);项目根用 project.my_roles + me.is_system_admin。精确权限由
  //    FolderInspectorDrawer 内 useFolder 拉;最终以后端 enforce 为准 ──
  const rootRoles = project?.my_roles ?? [];
  const ctxCanUpload = atRoot
    ? !!me?.is_system_admin || rootRoles.includes('admin') || rootRoles.includes('uploader')
    : folder?.my_can_upload === true;
  const ctxCanAdmin = atRoot
    ? !!me?.is_system_admin || rootRoles.includes('admin')
    : folder?.my_can_admin === true;
  const ctxCanDeleteFolder = atRoot
    ? ctxCanUpload
    : !!(folder?.my_can_upload || folder?.my_delete_grant);

  // 项目根无文件夹的友好空态(§5.5 第 21.7;文案与 compact 旧空态一致,
  // 删除项目入口收归工具栏不在此重复)
  const rootEmpty: ReactNode = (
    <div style={{
      marginTop: 60, padding: '60px 40px', textAlign: 'center',
      background: 'var(--ms-surface)', border: '1px dashed var(--ms-hairline)',
      borderRadius: 'var(--ms-radius-lg)',
    }}>
      <FolderIcon size={36} strokeWidth={1.3}
                  style={{ color: 'var(--ms-hairline)', marginBottom: 18 }} />
      <div style={{
        fontFamily: 'var(--ms-font-display)', fontSize: 18, fontWeight: 500,
        color: 'var(--ms-ink)', marginBottom: 8,
      }}>本项目还没有文件夹</div>
      <p style={{ margin: 0, fontSize: 13, color: 'var(--ms-ink-muted)',
                  maxWidth: 320, marginInline: 'auto' }}>
        {canUploadProject
          ? '新建一个开始管理素材,或申请加入已有的 sensitive 目录。'
          : '该项目还没有文件夹;无上传权限,如需上传素材请联系项目管理员。'}
      </p>
      <Space style={{ marginTop: 24 }}>
        {canUploadProject && (
          <Button type="primary" icon={<FolderPlus size={14} strokeWidth={2} />}
                  onClick={() => { setNewFolderParent(null); setNewFolderMode('root'); }}>
            新建第一个文件夹
          </Button>
        )}
        <Button onClick={() => setApplySensitive(true)}
                icon={<Key size={14} strokeWidth={2} />}>
          申请 sensitive 目录
        </Button>
      </Space>
    </div>
  );

  // 全选当前页可见项(§5.5 第 16 条):作用域 = 直接子文件夹(第 1 页)+ 当前页文件;
  // 勾选 = 可见 id 并入双选集,取消 = 从双选集剔除可见 id(跨页保留不受影响)
  const selectAllVisible = (checked: boolean) => {
    const folderIds = page === 1 ? childFolders.map(f => f.id) : [];
    const assetIds = assetItems.map(a => a.id);
    if (checked) {
      selection.setSelectedFolderIds(prev => [...new Set([...prev, ...folderIds])]);
      selection.setSelectedAssetIds(prev => [...new Set([...prev, ...assetIds])]);
    } else {
      const remove = new Set([...folderIds, ...assetIds]);
      selection.setSelectedFolderIds(prev => prev.filter(id => !remove.has(id)));
      selection.setSelectedAssetIds(prev => prev.filter(id => !remove.has(id)));
    }
  };

  // 打包下载(§5.5 第 21.10):工具栏 onBatchDownload 与右键 multi「打包下载」共入口 —
  // 组装 folderMeta / assetSizeById / assetNameById 交 useArchiveDownload;
  // 仅单选 1 个文件时直接走既有单文件 downloadAsset(§5.5 第 16 条中区)
  const handleBatchDownload = () => {
    if (pcSelFolders.length === 0 && pcSelAssets.length === 0) return;
    if (pcSelFolders.length === 0 && pcSelAssets.length === 1) {
      const a = assetById.get(pcSelAssets[0]);
      if (a) void handleDownload(a);
      return;
    }
    const allFolders = folders ?? [];
    const folderMeta = pcSelFolders.map(id => {
      const f = allFolders.find(x => x.id === id);
      return f
        ? { id: f.id, name: f.name, subtree_file_count: f.subtree_file_count }
        : { id, name: '' };
    });
    const assetSizeById: Record<string, number> = {};
    const assetNameById: Record<string, string> = {};
    for (const id of pcSelAssets) {
      const a = assetById.get(id);
      if (a) {
        assetSizeById[id] = a.size_bytes;
        assetNameById[id] = a.filename;
      }
    }
    archive.startArchiveDownload({
      folderIds: [...pcSelFolders],
      assetIds: [...pcSelAssets],
      folderMeta, assetSizeById, assetNameById,
    });
  };

  // 右键整夹打包(§5.5 第 21.10):单夹选集直入 archive 链路
  const downloadFolderArchive = (f: Folder) => {
    archive.startArchiveDownload({
      folderIds: [f.id],
      assetIds: [],
      folderMeta: [{ id: f.id, name: f.name, subtree_file_count: f.subtree_file_count }],
    });
  };

  // 右键「详情」快捷入口(工具栏仅选 1 项时):文件夹 → folder 态抽屉;文件 → asset 态
  const inspectSingle = () => {
    if (pcSelFolders.length === 1 && pcSelAssets.length === 0) {
      const f = childFolders.find(x => x.id === pcSelFolders[0]);
      if (f) setInspectorFolder(f);
    } else if (pcSelFolders.length === 0 && pcSelAssets.length === 1) {
      const i = assetItems.findIndex(x => x.id === pcSelAssets[0]);
      if (i >= 0) setInspectorAssetIndex(i);
    }
  };

  // PC 右键删除文件夹(§5.5 第 17 条:danger + Modal.confirm;菜单项已按
  // subtree_file_count/子夹预判禁用,后端 DELETE 最终兜底)
  const deleteExplorerFolder = (f: Folder) => {
    if (!projectId) return;
    modal.confirm({
      title: `删除文件夹「${f.name}」?`,
      content: '需先清空文件夹;删除后不可恢复',
      okText: '删除',
      okButtonProps: { danger: true },
      onOk: async () => {
        try {
          await delFolder.mutateAsync({ folder_id: f.id, project_id: projectId });
          message.success(`文件夹「${f.name}」已删除`);
          selection.setSelectedFolderIds(prev => prev.filter(id => id !== f.id));
          // 删的是当前所在夹(菜单已禁用,防御性兜底):回父夹或项目根
          if (f.id === activeFolderId) {
            if (f.parent_folder_id) navigateFolder(f.parent_folder_id, true);
            else navigate(`/projects/${projectId}`);
          }
        } catch (e) {
          message.error(errorMessage(e, '删除文件夹失败'));
        }
      },
    });
  };

  // PC 右键删除单个文件(danger + Modal.confirm;canDeleteFiles 门控在菜单项)
  const deleteExplorerAsset = (a: Asset) => {
    modal.confirm({
      title: `删除文件「${a.filename}」?`,
      content: '软删除;管理员可在回收站恢复或彻底清除',
      okText: '删除',
      okButtonProps: { danger: true },
      onOk: async () => {
        try {
          await del.mutateAsync(a.id);
          message.success(`已删除「${a.filename}」`);
          selection.setSelectedAssetIds(prev => prev.filter(id => id !== a.id));
          // 抽屉(asset 态)正展示该文件时一并关闭:同「存 index 不存 id」口径,删除后
          // refetch 会把同下标顶成别的文件,不关会「同一位置静默换内容」
          if (inspectorAssetIndex != null && assetItems[inspectorAssetIndex]?.id === a.id) {
            setInspectorAssetIndex(null);
          }
        } catch (e) {
          message.error(errorMessage(e, '删除失败'));
        }
      },
    });
  };

  // ── 右键联动选中规则(§5.5 第 17 条)──
  // 右键已选且总选数≥2 → multi 菜单;否则切单选弹单体菜单;空白右键不清选
  const openFolderMenu = (e: MouseEvent, f: Folder) => {
    if (pcSelFolders.includes(f.id) && totalPcSelected >= 2) {
      ctxMenu.openMenu(e.clientX, e.clientY, {
        kind: 'multi',
        multiFolderCount: pcSelFolders.length,
        multiAssetCount: pcSelAssets.length,
        canEditFiles: ctxCanUpload,
        canDeleteFiles,
      });
      return;
    }
    selection.selectOnlyFolder(f.id);
    ctxMenu.openMenu(e.clientX, e.clientY, {
      kind: 'folder',
      folder: f,
      folderHasChildFolders: hasChildFolders(f.id),
      canUpload: ctxCanUpload,
      insideFolder: !atRoot,
      canManageFolder: f.is_sensitive ? ctxCanAdmin : ctxCanUpload,
      canMoveFolder: !f.is_sensitive && ctxCanUpload,
      canDeleteFolder: ctxCanDeleteFolder,
    });
  };

  const openAssetMenu = (e: MouseEvent, a: Asset, index?: number) => {
    if (pcSelAssets.includes(a.id) && totalPcSelected >= 2) {
      ctxMenu.openMenu(e.clientX, e.clientY, {
        kind: 'multi',
        multiFolderCount: pcSelFolders.length,
        multiAssetCount: pcSelAssets.length,
        canEditFiles: ctxCanUpload,
        canDeleteFiles,
      });
      return;
    }
    selection.selectOnlyAsset(a.id);
    ctxMenu.openMenu(e.clientX, e.clientY, {
      kind: 'asset',
      asset: a,
      assetIndex: index,
      canUpload: ctxCanUpload,
      insideFolder: !atRoot,
      canEditFiles: ctxCanUpload,
      canDeleteFiles,
      canDownloadAsset: folder?.my_can_download,
    });
  };

  // 空白区右键(§5.5 第 17 条):不清空现有选择,弹 blank 菜单
  const openBlankMenu = (e: MouseEvent) => {
    e.preventDefault();
    ctxMenu.openMenu(e.clientX, e.clientY, {
      kind: 'blank',
      canUpload: ctxCanUpload,
      insideSensitiveFolder: folder?.is_sensitive === true,
      insideFolder: !atRoot,
      viewMode,
    });
  };

  // 右键四态菜单动作回调(与工具栏批量条共用同一套页面函数,§5.5 第 21.8)
  const ctxCallbacks: ExplorerContextMenuCallbacks = {
    // folder 单体
    onOpenFolder: (f) => navigateFolder(f.id, false),
    onDownloadFolder: downloadFolderArchive,
    onNewSubFolder: (f) => {
      // 敏感夹菜单项已隐藏(防历史 FGA 孤儿);此处只接非敏感目标
      setNewFolderParent(f);
      setNewFolderMode('child');
    },
    onRenameFolder: setRenameTarget,
    onMoveFolder: setMoveTarget,
    onShareFolder: (f) => setShareTarget({ kind: 'folder', id: f.id, label: f.name }),
    onInspectFolder: setInspectorFolder,
    onDeleteFolder: deleteExplorerFolder,
    // asset 单体
    onPreviewAsset: (a, index) => {
      const i = index ?? assetItems.findIndex(x => x.id === a.id);
      if (i >= 0) setPreviewIndex(i);
    },
    onDownloadAsset: (a) => { void handleDownload(a); },
    onDownloadLivpOriginal: (a) => { void handleDownload(a, { forceOriginal: true }); },
    onInspectAsset: (a) => {
      const i = assetItems.findIndex(x => x.id === a.id);
      if (i >= 0) setInspectorAssetIndex(i);
    },
    // 单体打标/前缀/移动复用批量弹窗(切单选后打开,弹窗选集 = PC selectedAssetIds)
    onTagAsset: (a) => { selection.selectOnlyAsset(a.id); setBulkTagOpen(true); },
    onPrefixAsset: (a) => { selection.selectOnlyAsset(a.id); setBatchPrefixOpen(true); },
    onMoveAsset: (a) => { selection.selectOnlyAsset(a.id); setBatchMoveOpen(true); },
    onShareAsset: (a) => setShareTarget({ kind: 'asset', id: a.id, label: a.filename }),
    onRequestDownloadAccess: setApplyAsset,
    onDeleteAsset: deleteExplorerAsset,
    // multi 批量
    onBatchDownload: handleBatchDownload,
    onBatchTag: () => setBulkTagOpen(true),
    onBatchPrefix: () => setBatchPrefixOpen(true),
    onBatchMove: () => setBatchMoveOpen(true),
    onBatchDelete: () => confirmBulkDeleteFor(pcSelAssets, () => selection.reset()),
    onClearSelection: () => selection.reset(),
    // blank 空白区
    onNewFolder: () => {
      setNewFolderParent(null);
      setNewFolderMode(atRoot ? 'root' : 'child');
    },
    onUpload: () => { if (activeFolderId) upload.open(activeFolderId); },
    onRefresh: () => {
      // 刷新同时失效文件夹列表(子夹计数/新增夹)与当前页文件(§5.5 第 16 条)
      void refetchFolders();
      refetch();
    },
    onViewModeChange: setViewMode,
  };

  const enterFolder = (fid: string) => navigateFolder(fid, false);

  return (
    <div
      className="ms-enter"
      style={{
        // §5.5 第 21.7:单栏容器固高(56=header,32=main 顶 padding,40=main 底 padding),
        // 全宽上限 1480 居中;内部滚动收敛到中间滚动区
        height: 'calc(100vh - 56px - 32px - 40px)',
        maxWidth: 1480,
        width: '100%',
        margin: '0 auto',
        display: 'flex',
        flexDirection: 'column',
        background: 'var(--ms-surface)',
        border: '1px solid var(--ms-hairline)',
        borderRadius: 'var(--ms-radius-lg)',
        overflow: 'hidden',
        boxShadow: 'var(--ms-shadow-sm)',
      }}
    >
      {/* 顶部动态路径面包屑(§5.5 第 21.7;折叠/返回上一级在组件内,跳转 push 历史栈) */}
      <ProjectExplorerBreadcrumb
        project={project}
        folders={folders ?? []}
        activeFolderId={activeFolderId}
        activeFolder={folder}
        onNavigateRoot={() => navigate(`/projects/${projectId}`)}
        onNavigateFolder={enterFolder}
      />

      {/* 顶部双态工具栏:容器级操作 + 勾选动态批量条 + 三视图切换 */}
      <ExplorerToolbar
        project={project}
        currentFolder={folder}
        isSystemAdmin={me?.is_system_admin}
        visibleFolderIds={page === 1 ? childFolders.map(f => f.id) : []}
        visibleAssetIds={assetItems.map(a => a.id)}
        selectedFolderIds={pcSelFolders}
        selectedAssetIds={pcSelAssets}
        folderCount={childFolders.length}
        assetCount={assetTotal}
        selectedFolder={singleSelFolder}
        selectedFolderHasChildren={singleSelFolder ? hasChildFolders(singleSelFolder.id) : false}
        onSelectAll={selectAllVisible}
        onClearSelection={() => selection.reset()}
        viewMode={viewMode}
        onViewModeChange={setViewMode}
        onNewFolder={() => {
          setNewFolderParent(null);
          setNewFolderMode(atRoot ? 'root' : 'child');
        }}
        onUpload={() => { if (activeFolderId) upload.open(activeFolderId); }}
        onRefresh={() => { void refetchFolders(); refetch(); }}
        canCleanDuplicates={canCleanDuplicates}
        onOpenDuplicates={() => setDuplicatesOpen(true)}
        canSeeTrash={canSeeTrash}
        trashCount={trashCount}
        onTrash={() => setTrashOpen(true)}
        onMembers={() => setMembersOpen(true)}
        canDeleteProject={canDeleteProject}
        onDeleteProject={handleDeleteProject}
        onBatchDownload={handleBatchDownload}
        batchDownloadBusy={archive.archiveBusy}
        onInspect={inspectSingle}
        onBatchTag={() => setBulkTagOpen(true)}
        onBatchPrefix={() => setBatchPrefixOpen(true)}
        onBatchMove={() => setBatchMoveOpen(true)}
        onBatchDelete={() => confirmBulkDeleteFor(pcSelAssets, () => selection.reset())}
        onRenameFolder={setRenameTarget}
        onMoveFolder={setMoveTarget}
        onFolderPerms={setInspectorFolder}
        onDeleteFolder={deleteExplorerFolder}
      />

      {/* 中间滚动区:详情表(子夹置顶 + 文件)或 文件夹网格 + 瀑布流;
          空白区右键弹 blank 菜单(行/卡右键已 stopPropagation,互不串扰) */}
      <div
        ref={tableScrollRef}
        onContextMenu={openBlankMenu}
        style={{ flex: 1, minHeight: 0, overflow: 'auto', padding: '0 8px' }}
      >
        {viewMode === 'detail' ? (
          <ExplorerDetailTable
            childFolders={childFolders}
            assets={assetItems}
            page={page}
            selectedFolderIds={pcSelFolders}
            selectedAssetIds={pcSelAssets}
            onToggleFolder={selection.toggleFolder}
            onToggleAsset={selection.toggleAsset}
            onEnterFolder={enterFolder}
            onPreviewAsset={setPreviewIndex}
            onRowContextMenu={(e, row: ExplorerRow) => {
              if (row.kind === 'folder') openFolderMenu(e, row.folder);
              else openAssetMenu(e, row.asset, row.assetIndex);
            }}
            onGoToFirstPage={() => setPage(1)}
            highlightAssetId={highlightId}
            loading={assetsLoading || isFetching}
            emptyText={atRoot ? rootEmpty : tableEmpty}
          />
        ) : (
          <div style={{ padding: '12px 8px 16px' }}>
            {/* 子夹卡片区:仅第 1 页展示(文件夹列表不分页,第 1 页 = 全部直接子夹);
                分组标题由 ExplorerFolderGrid 自带 */}
            {page === 1 && (
              <ExplorerFolderGrid
                folders={childFolders}
                mode={viewMode}
                selectedFolderIds={pcSelFolders}
                onToggleFolder={selection.toggleFolder}
                onEnterFolder={enterFolder}
                onFolderContextMenu={openFolderMenu}
              />
            )}
            {/* 文件瀑布流:项目根不直存文件(assets.folder_id 必填),仅文件夹内渲染 */}
            {!atRoot && (
              <AssetWaterfallList
                assets={assetItems}
                variant={viewMode}
                loading={assetsLoading || isFetching}
                selectable
                selectedIds={pcSelAssets}
                onToggle={selection.toggleAsset}
                highlightId={highlightId}
                onDoubleClick={(_a, i) => setPreviewIndex(i)}
                onContextMenu={(e, a, i) => openAssetMenu(e, a, i)}
                emptyText={tableEmpty}
              />
            )}
            {atRoot && childFolders.length === 0 && rootEmpty}
          </div>
        )}
      </div>

      {/* 分页器钉底:仅文件夹内且超一页;翻页后自动回顶 */}
      {!atRoot && assetTotal > ASSETS_PAGE_SIZE && (
        <div style={{
          flexShrink: 0,
          borderTop: '1px solid var(--ms-hairline-soft)',
          padding: '8px 16px',
          display: 'flex', justifyContent: 'flex-end',
          background: 'var(--ms-surface)',
        }}>
          <Pagination
            size="small"
            current={page}
            pageSize={ASSETS_PAGE_SIZE}
            total={assetTotal}
            showSizeChanger={false}
            showTotal={(t) => `共 ${t} 个文件`}
            onChange={(p) => {
              setPage(p);
              // 跨页保留选中(双选集不清);预览与详情抽屉都指向旧页列表下标,随翻页关闭
              // (抽屉同「存 index 不存 id」,不关会指向翻页后同下标的另一个文件)
              setPreviewIndex(null);
              setInspectorAssetIndex(null);
              tableScrollRef.current?.scrollTo({ top: 0 });
            }}
          />
        </div>
      )}

      {/* ── 伴随挂载(§5.5 第 21.8):右键菜单单实例 + 抽屉 + 预览 + 既有业务弹窗 ── */}
      <ExplorerContextMenu
        open={ctxMenu.open}
        x={ctxMenu.menu?.x ?? 0}
        y={ctxMenu.menu?.y ?? 0}
        context={ctxMenu.menu?.context ?? null}
        callbacks={ctxCallbacks}
        onClose={ctxMenu.closeMenu}
      />

      {/* 右侧属性/权限抽屉:folder 态(属性与权限管理)/ asset 态(详情/打标/备注) */}
      <FolderInspectorDrawer
        open={inspectorOpen}
        onClose={() => { setInspectorFolder(null); setInspectorAssetIndex(null); }}
        mode={inspectorFolder != null ? 'folder' : 'asset'}
        me={me}
        selectedAssets={inspectorFolder == null && inspectorAsset ? [inspectorAsset] : undefined}
        currentFolder={folder}
        assetList={assetItems}
        assetListIndex={inspectorAssetIndex ?? undefined}
        onAssetListIndexChange={(i) => { if (assetItems[i]) setInspectorAssetIndex(i); }}
        targetFolder={inspectorFolder}
        folderPathNames={inspectorPathNames}
      />

      {/* PC 双击预览直连(§5.5 第 21.4):独立于详情抽屉,←/→ 切张与一键下载齐备 */}
      {previewAsset && (
        <AssetPreviewModal
          open
          asset={previewAsset}
          onClose={() => setPreviewIndex(null)}
          list={assetItems}
          index={previewIndex}
          onIndexChange={setPreviewIndex}
          canDownload={folder?.my_can_download}
        />
      )}

      {/* 重复文件检测与清理(2026-12-24 方案 §5.9):入口仅在 PC 工具栏,compact
          分支无工具栏故不挂载;清理成功后刷新文件夹计数徽标与当前目录文件列表 */}
      {project && projectId && (
        <ProjectDuplicatesModal
          open={duplicatesOpen}
          projectId={projectId}
          projectName={project.name}
          onClose={() => setDuplicatesOpen(false)}
          onCleaned={() => { void refetchFolders(); refetch(); }}
        />
      )}

      {modals}
    </div>
  );
}

// ─── 批量打标(#151;PR-1 merge 化 + 选中集全量口径)────────────────────
function BulkTagModal({ open, onClose, assets, selectedIds }: {
  open: boolean; onClose: () => void;
  /** 当前页已加载的选中项(明细展示用;跨页保留选中后仅为全量选中的子集)。*/
  assets: Asset[];
  /** 全量选中 id(提交数据源;逐 id PATCH,无需加载行对象)。*/
  selectedIds: string[];
}) {
  const { message, modal } = App.useApp();
  const meta = useUpdateAssetMeta();
  // 表单态存在本组件(Modal 的父级),destroyOnHidden 重置不到这里 —
  // 关闭动画结束后 afterOpenChange 显式归零(与 BatchPrefixModal 同款)
  const [labels, setLabels] = useState<string[]>([]);
  const [submitting, setSubmitting] = useState(false);

  const totalCount = selectedIds.length;
  // 明细仅为当前页子集时明示口径,避免「列表 N 个、明细 M 个」的错位困惑
  const scopeNote = totalCount > assets.length ? '(明细为当前页已加载项)' : '';

  const apply = async () => {
    const next = [...new Set(labels.map(s => s.trim()).filter(Boolean))];
    if (next.length === 0) { message.warning('先输入至少一个标签'); return; }
    const run = async () => {
      setSubmitting(true);
      let ok = 0, fail = 0, unloadedFail = 0;
      for (const id of selectedIds) {
        const a = assets.find(x => x.id === id);
        try {
          // merge 后端化:与 DB 现值取并集,未加载 id 的旧标签不会被整条替换清掉
          await meta.mutateAsync({ asset_id: id, user_labels: next, labels_mode: 'merge' });
          ok++;
        } catch (e) {
          fail++;
          // 已加载项逐条报错;未加载项按 id 聚合计数
          if (a) message.error(`${a.filename}: ${errorMessage(e)}`);
          else unloadedFail++;
        }
      }
      setSubmitting(false);
      if (unloadedFail > 0) message.error(`${unloadedFail} 个未加载文件打标失败`);
      if (ok > 0) message.success(`已为 ${ok} 个文件打标${fail > 0 ? ` · 失败 ${fail}` : ''}`);
      onClose();
    };
    // 跨页放大后 >100 提示耗时,确认后再提交
    if (totalCount > 100) {
      modal.confirm({
        title: `即将为 ${totalCount} 个文件打标`,
        content: '数量较多,逐个提交需要一些时间,期间请保持页面打开。',
        okText: '继续打标',
        onOk: run,
      });
    } else {
      void run();
    }
  };

  return (
    <Modal
      title={`批量打标 — ${totalCount} 个文件`}
      open={open}
      onCancel={onClose}
      okText="打标"
      okButtonProps={{ disabled: labels.length === 0, loading: meta.isPending || submitting }}
      onOk={apply}
      destroyOnHidden
      afterOpenChange={(o) => {
        if (!o) setLabels([]);
      }}
    >
      <div style={{ fontSize: 12.5, color: 'var(--ms-ink-muted)', marginBottom: 10 }}>
        给选中的 {totalCount} 个文件统一加标签{scopeNote}。与已有标签合并(不清除旧标签)。
        输入后回车确认,支持多个。
      </div>
      <Select
        mode="tags"
        value={labels}
        onChange={setLabels}
        placeholder="例:棚拍 / 现场 / VIP / 修图…"
        style={{ width: '100%' }}
        tokenSeparators={[',', '，']}
        open
        autoFocus
      />
    </Modal>
  );
}

// ─── MyFolderPerms — compact folder header 上的"我的有效权限"chip ─────────
function MyFolderPerms({ folder }: { folder: Folder }) {
  const perms = [
    folder.my_can_admin && { label: '管理', color: 'var(--ms-accent)', bg: 'var(--ms-accent-soft)' },
    folder.my_can_upload && { label: '上传', color: 'var(--ms-amber)', bg: '#FEF3E8' },
    folder.my_can_download && { label: '下载', color: 'var(--ms-emerald)', bg: 'var(--ms-emerald-soft)' },
    folder.my_can_view && !folder.my_can_download && !folder.my_can_upload
      && { label: '查看', color: 'var(--ms-ink-muted)', bg: 'var(--ms-hairline-soft)' },
  ].filter(Boolean) as { label: string; color: string; bg: string }[];

  if (perms.length === 0) return null;

  return (
    <span style={{
      display: 'inline-flex', alignItems: 'center', gap: 3,
      marginLeft: 8,
    }}>
      <span style={{
        fontSize: 10, letterSpacing: '0.04em', color: 'var(--ms-ink-subtle)',
        fontFamily: 'var(--ms-font-mono)', marginRight: 2,
      }}>我:</span>
      {perms.map(p => (
        <span key={p.label} style={{
          padding: '1px 6px',
          background: p.bg, color: p.color,
          borderRadius: 3,
          fontSize: 10.5, fontWeight: 500, letterSpacing: '0.02em',
        }}>{p.label}</span>
      ))}
    </span>
  );
}
