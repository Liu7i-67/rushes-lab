/**
 * use-project-explorer-state — PC 项目详情页网盘化(2026-12-10 方案
 * docs/qdev/2026-12-10-pc-project-explorer-and-folder-search.md §5.5 第 21 条)的
 * 页面级状态编排辅助。ProjectDetailPage compact(<1024)分支零结构改动,
 * PC 新逻辑收敛于此(页面侧只做 JSX 与接线)。
 *
 * 三个 hook + 一对纯函数:
 *  - useDualSelection:文件夹/文件双选集(§5.5 第 21.2)—— 单击勾选互不串扰,
 *    右键「切单选」(§5.5 第 17 条联动规则)与「随目录重置」共用同一出口。
 *  - useExplorerContextMenuState:右键悬浮菜单受控显隐/坐标/上下文(§5.5 第 21.8
 *    单实例伴随挂载;四态 context 由页面构建后经 openMenu 注入,本 hook 不感知权限)。
 *  - usePcAssetDeepLink:?asset=<uuid> 深链定位(§5.5 第 21.5),逐行镜像
 *    FolderDetailPage §4.2 模式 —— locate 定位页码 → render 期幂等跳页 →
 *    consumedAsset 一次性消费 → highlightId + [data-asset-id] scrollIntoView +
 *    onHit(页面侧自动滑出 FolderInspectorDrawer asset 态);定位失败 toast
 *    「目标文件可能已被删除或移动」。
 *  - folderChain / folderChainNames:folders 扁平列表回溯完整路径(迭代 + visited
 *    防环,与 ProjectExplorerBreadcrumb 同构;FolderInspectorDrawer「完整路径」用)。
 */
import { useEffect, useRef, useState } from 'react';
import { App } from 'antd';
import type { Dispatch, SetStateAction } from 'react';
import { useSearchParams } from 'react-router-dom';
import { ASSETS_PAGE_SIZE, UUID_RE, useLocateAsset } from '../api/hooks';
import type { Asset, Folder } from '../api/types';
import type { ExplorerContextMenuContext } from '../components/ExplorerContextMenu';

// ─── 双选集(§5.5 第 21.2)────────────────────────────────────────────────────
export interface DualSelectionApi {
  selectedFolderIds: string[];
  selectedAssetIds: string[];
  /** 单击/勾选切换文件夹选中。 */
  toggleFolder: (id: string) => void;
  /** 单击/勾选切换文件选中。 */
  toggleAsset: (id: string) => void;
  /** 右键切单选:文件夹单选并清空文件选集(§5.5 第 17 条联动规则)。 */
  selectOnlyFolder: (id: string) => void;
  /** 右键切单选:文件单选并清空文件夹选集。 */
  selectOnlyAsset: (id: string) => void;
  /** 批量前缀 onSettle 回写剩余选中 / 删夹后剔除单 id(页面直写双选集出口)。 */
  setSelectedFolderIds: Dispatch<SetStateAction<string[]>>;
  setSelectedAssetIds: Dispatch<SetStateAction<string[]>>;
  /** 清空双选集(取消选择 / 批量完成 / 随目录重置)。 */
  reset: () => void;
}

export function useDualSelection(): DualSelectionApi {
  const [selectedFolderIds, setSelectedFolderIds] = useState<string[]>([]);
  const [selectedAssetIds, setSelectedAssetIds] = useState<string[]>([]);
  const toggleFolder = (id: string) =>
    setSelectedFolderIds(prev => (prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id]));
  const toggleAsset = (id: string) =>
    setSelectedAssetIds(prev => (prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id]));
  const selectOnlyFolder = (id: string) => {
    setSelectedFolderIds([id]);
    setSelectedAssetIds([]);
  };
  const selectOnlyAsset = (id: string) => {
    setSelectedAssetIds([id]);
    setSelectedFolderIds([]);
  };
  const reset = () => {
    setSelectedFolderIds([]);
    setSelectedAssetIds([]);
  };
  return {
    selectedFolderIds, selectedAssetIds,
    toggleFolder, toggleAsset, selectOnlyFolder, selectOnlyAsset,
    setSelectedFolderIds, setSelectedAssetIds, reset,
  };
}

// ─── 右键菜单受控状态(§5.5 第 21.8 单实例伴随挂载)──────────────────────────
export interface ExplorerMenuState {
  x: number;
  y: number;
  context: ExplorerContextMenuContext;
}

export interface ExplorerContextMenuStateApi {
  /** 当前菜单(null = 关闭;ExplorerContextMenu.context 直传)。 */
  menu: ExplorerMenuState | null;
  /** open = menu != null(受控显隐)。 */
  open: boolean;
  /** 弹出(x/y = e.clientX/clientY;context 由页面按 folder/asset/multi/blank 四态构建)。 */
  openMenu: (x: number, y: number, context: ExplorerContextMenuContext) => void;
  closeMenu: () => void;
}

export function useExplorerContextMenuState(): ExplorerContextMenuStateApi {
  const [menu, setMenu] = useState<ExplorerMenuState | null>(null);
  return {
    menu,
    open: menu != null,
    openMenu: (x, y, context) => setMenu({ x, y, context }),
    closeMenu: () => setMenu(null),
  };
}

// ─── 路径回溯(FolderInspectorDrawer「完整路径」)────────────────────────────
/** folders 扁平列表回溯 folderId 的祖先链([一级夹, …, 目标夹];迭代 + visited 防环,断链提前停止)。 */
export function folderChain(folders: Folder[], folderId: string | null | undefined): Folder[] {
  if (!folderId) return [];
  const byId = new Map(folders.map(f => [f.id, f] as const));
  const chain: Folder[] = [];
  const visited = new Set<string>();
  let cur = byId.get(folderId);
  while (cur && !visited.has(cur.id)) {
    visited.add(cur.id);
    chain.push(cur);
    cur = cur.parent_folder_id ? byId.get(cur.parent_folder_id) : undefined;
  }
  return chain.reverse();
}

/** 完整路径名链(FolderInspectorDrawer folderPathNames 消费)。 */
export function folderChainNames(folders: Folder[], folderId: string | null | undefined): string[] {
  return folderChain(folders, folderId).map(f => f.name);
}

// ─── ?asset= 深链定位(§5.5 第 21.5;FolderDetailPage §4.2 完整模式镜像)──────
export interface PcAssetDeepLinkOptions {
  /** 当前所在文件夹 id(null = 项目根;根下无文件,定位自然走失败兜底)。 */
  folderId: string | null;
  /** 当前页文件(命中检测数据源,分页窗口)。 */
  items: Asset[];
  /** 当前页取数/后台刷新中(命中门禁,比 isLoading 严格;keepPreviousData 防旧页误命中)。 */
  isFetching: boolean;
  /** 定位页码跳页(render 期调用,父组件同一次 render 完成状态调整)。 */
  goToPage: (page: number) => void;
  /** 命中回调(页面侧自动滑出 FolderInspectorDrawer;参数 = 命中文件在 items 中的下标)。 */
  onHit: (index: number) => void;
}

export function usePcAssetDeepLink({
  folderId, items, isFetching, goToPage, onHit,
}: PcAssetDeepLinkOptions): string | null {
  // 盲搜跳转深链:?asset= 参数不主动清除(刷新可重放;防重复触发靠 consumedAsset)
  const [sp] = useSearchParams();
  const focusAssetId = sp.get('asset');
  const { message } = App.useApp();
  // ── 以下 state/ref 全部置于 hook 顶部声明区:render 期消费分支会引用,
  //    声明靠后会踩 const 时间死区(FolderDetailPage 同款)──
  // 定位页码 render 期比较基准(幂等跳页;防同值重复跳页)
  const [prevTarget, setPrevTarget] = useState<number | null>(null);
  // 一次性消费标记:定位成功/失败各赋值一次,永不清空 —— 防 Drawer 重弹/提示
  // 重复的唯一闸(翻页/切夹清高亮时绝不动它,否则翻回目标页违背承诺再弹)
  const [consumedAsset, setConsumedAsset] = useState<string | null>(null);
  // 失败标记单列:toast 是跨组件副作用,严禁 render 期发(StrictMode 双弹 +
  // 「updating a component while rendering」),由下方 effect 发
  const [consumeOutcome, setConsumeOutcome] = useState<'failed' | null>(null);
  // 视觉高亮,独立于消费标记:切夹清 null(纯视觉态)
  const [highlightId, setHighlightId] = useState<string | null>(null);
  const [prevFolderId, setPrevFolderId] = useState<string | null>(folderId);
  // 失败 toast 去重:StrictMode 双跑 effect 也只弹一次
  const notifiedFor = useRef<string | null>(null);
  // 滚动一次性标记:置位后任何 ['assets'] 前缀失效引发的 refetch(isFetching 翻转)
  // 都不再重滚 —— 否则用户此后打标/上传都会被反复拖回目标行
  const scrolledFor = useRef<string | null>(null);

  // 切夹:高亮跟夹走(纯视觉态);consumedAsset 不清(§4.2)
  if (prevFolderId !== folderId) {
    setPrevFolderId(folderId);
    setHighlightId(null);
  }

  const { data: locateData } = useLocateAsset(folderId ?? undefined, focusAssetId);

  // ── render 期:定位结果到达 → 跳页;幂等(同值 no-op)。第二个条件:已消费后
  //    locate 缓存失效重取(index 漂移)不再把用户拉回目标页 ──
  const targetPage = locateData?.locate_index != null
    ? Math.floor(locateData.locate_index / ASSETS_PAGE_SIZE) + 1
    : null;
  if (targetPage !== prevTarget && consumedAsset !== focusAssetId) {
    setPrevTarget(targetPage);
    if (targetPage) goToPage(targetPage);
  }

  // ── render 期:目标页数据到达后,在本页 items 里按 id 找,一次性消费。
  //    门禁用 !isFetching(比 !isLoading 严格):keepPreviousData 下跳页首取
  //    isPending+isFetching → isLoading 其实为 true,但同 key 的后台 refetch
  //    窗口只有 isFetching 能拦住 ──
  const hitIndex = items.findIndex(a => a.id === focusAssetId);
  if (focusAssetId && hitIndex >= 0 && consumedAsset !== focusAssetId && !isFetching) {
    setConsumedAsset(focusAssetId);   // 只消费一次,永不清空(防重弹的唯一闸)
    setHighlightId(focusAssetId);     // 视觉高亮,切夹时清 null
    onHit(hitIndex);                  // 页面侧自动滑出详情抽屉(asset 态)
  }

  // ── render 期:定位失败兜底的完整守卫(三层口径,缺一层都有确定性反例)──
  // ① 格式非法:useLocateAsset enabled 拦下不发请求,locateData 恒 undefined;
  // ② 已返回但无法定位:locate_index 为 null 或键不存在(老后端混合部署窗口)
  //    —— 用「是不是 number」判而非 == null,区分「还没返回」;
  // ③ 之外(query 出错:网络/5xx)→ 静默停留当前页不判失败(全局 queryCache
  //    onError 已弹 toast,页面再补是重复;403 本就与现状一致)。
  const locateFailed =
    focusAssetId != null && consumedAsset !== focusAssetId && (
      !UUID_RE.test(focusAssetId)
      || (locateData !== undefined
          && typeof locateData.locate_index !== 'number')
    );
  if (locateFailed) {
    // 与成功分支共用一次性标记(串可能是任意 URL 原文,安全性由滚动 effect 的
    // 格式门禁兜住)
    setConsumedAsset(focusAssetId);
    setConsumeOutcome('failed');
  }

  // 失败提示 effect:render 期调 message.info 会触发 React「updating a component
  // while rendering」且 StrictMode 双调用 render 弹两次 —— ref 去重保证只出一次。
  // 停留当前页,不开抽屉。
  useEffect(() => {
    if (consumeOutcome !== 'failed' || !consumedAsset) return;
    if (notifiedFor.current === consumedAsset) return;
    notifiedFor.current = consumedAsset;
    message.info('目标文件可能已被删除或移动');
  }, [consumeOutcome, consumedAsset, message]);

  // 滚动 effect:纯 DOM 副作用(无 setState),必须在 DOM 提交后执行 —— render 期
  // setState 同遍 DOM 尚未提交,querySelector 看不到新行;跳页取数期间整区渲染
  // loading 占位,[data-asset-id] 根本不在 DOM。data-asset-id 由 ExplorerDetailTable
  // 文件行 <tr> / AssetWaterfallItem 瓦片根节点挂载,双视图天然可达。
  useEffect(() => {
    if (!consumedAsset || isFetching || scrolledFor.current === consumedAsset) return;
    if (!UUID_RE.test(consumedAsset)) {
      // 失败路径的 consumedAsset 是未消毒的 URL 原文,含引号等字符直接拼选择器
      // 会 SyntaxError 打穿 ErrorBoundary
      scrolledFor.current = consumedAsset;
      return;
    }
    const el = document.querySelector(`[data-asset-id="${consumedAsset}"]`);
    if (!el) return;   // 骨架屏刚结束的极端时序:未置位,下轮重试
    el.scrollIntoView({ block: 'center', behavior: 'smooth' });
    scrolledFor.current = consumedAsset;
  }, [consumedAsset, isFetching]);

  return highlightId;
}
