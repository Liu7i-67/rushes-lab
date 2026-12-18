/**
 * use-view-grid-columns — PC 视图列数(小图/大图每行数量)本地配置。
 * 方案出处:docs/qdev/2026-12-18-pc-view-grid-columns-config.md §5.1。
 * 职责边界:仅负责 key 'ms-pc-view-grid-columns' 的 localStorage 读写、
 * 1-20 整数清洗、跨组件/跨标签页(useSyncExternalStore + storage 事件)同步
 * 与密度档位派生;不感知页面与视口,不做 Context。
 * 默认值 small:5 / large:2;密度三档:cols<=6 normal,<=12 compact,13-20 dense。
 * 写法跟随 use-view-mode.ts 先例(key 常量 + try/catch get/set)。
 */
import { useSyncExternalStore } from 'react';

export interface ViewGridColumns {
  small: number; // 范围 1..20,默认 5
  large: number; // 范围 1..20,默认 2
}

export type GridDensity = 'normal' | 'compact' | 'dense';

export const VIEW_GRID_COLUMNS_KEY = 'ms-pc-view-grid-columns';

export const VIEW_GRID_COLS_MIN = 1;

export const VIEW_GRID_COLS_MAX = 20;

export const DEFAULT_VIEW_GRID_COLUMNS: Readonly<ViewGridColumns> = {
  small: 5,
  large: 2,
};

/** 非有限数字回落 fallback,否则钳制到 [1,20] 整数。 */
export function clampGridCols(value: unknown, fallback: number): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) return fallback;
  return Math.min(VIEW_GRID_COLS_MAX, Math.max(VIEW_GRID_COLS_MIN, Math.round(value)));
}

/** 列数密度档位:<=6 保持现状,7-12 紧凑,13-20 高密(方案 §1.2 D2)。 */
export function getGridDensity(cols: number): GridDensity {
  if (cols <= 6) return 'normal';
  if (cols <= 12) return 'compact';
  return 'dense';
}

/**
 * 密度档位 → 网格间距(px),与 getGridDensity 同源的三档映射:
 * normal 12 / compact 8 / dense 6。
 * 消费方:AssetWaterfallList(瀑布流列容器与列内 flex 共用)、
 * ExplorerFolderGrid(文件夹卡片网格)。
 */
export function getGridGap(density: GridDensity): number {
  if (density === 'normal') return 12;
  if (density === 'compact') return 8;
  return 6;
}

/** 读 localStorage 并逐字段清洗;无值/坏 JSON/非普通对象回落默认值。 */
export function readViewGridColumns(): ViewGridColumns {
  try {
    const raw = localStorage.getItem(VIEW_GRID_COLUMNS_KEY);
    if (!raw) return DEFAULT_VIEW_GRID_COLUMNS;
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
      return DEFAULT_VIEW_GRID_COLUMNS;
    }
    const obj = parsed as Record<string, unknown>;
    return {
      small: clampGridCols(obj.small, DEFAULT_VIEW_GRID_COLUMNS.small),
      large: clampGridCols(obj.large, DEFAULT_VIEW_GRID_COLUMNS.large),
    };
  } catch {
    return DEFAULT_VIEW_GRID_COLUMNS; // 隐私模式 localStorage 不可用等,静默回落
  }
}

/** 模块级快照缓存:保证 getSnapshot 引用稳定,防 useSyncExternalStore 无限重渲染。 */
let snapshot: ViewGridColumns | null = null;

const listeners = new Set<() => void>();

function getSnapshot(): ViewGridColumns {
  if (snapshot === null) snapshot = readViewGridColumns();
  return snapshot;
}

function notifyListeners(): void {
  listeners.forEach((listener) => listener());
}

/** 合并 patch 并逐字段钳制;与当前值相等时直接返回(防无效写入与重渲染)。 */
export function writeViewGridColumns(patch: Partial<ViewGridColumns>): ViewGridColumns {
  const current = getSnapshot();
  const next: ViewGridColumns = {
    small: clampGridCols(patch.small ?? current.small, current.small),
    large: clampGridCols(patch.large ?? current.large, current.large),
  };
  if (next.small === current.small && next.large === current.large) return current;
  snapshot = next;
  try {
    localStorage.setItem(VIEW_GRID_COLUMNS_KEY, JSON.stringify(next));
  } catch { /* ignore:落盘失败(隐私模式等)不影响本次会话,内存快照已生效 */ }
  notifyListeners();
  return next;
}

export function resetViewGridColumns(): ViewGridColumns {
  return writeViewGridColumns(DEFAULT_VIEW_GRID_COLUMNS);
}

/** 跨标签页 storage 事件:重读 localStorage 刷新缓存,值有变才换引用并通知。 */
function refreshFromStorage(): void {
  const next = readViewGridColumns();
  if (snapshot !== null && snapshot.small === next.small && snapshot.large === next.large) return;
  snapshot = next;
  notifyListeners();
}

function subscribe(listener: () => void): () => void {
  refreshFromStorage(); // 订阅挂载即对齐 localStorage,覆盖零订阅窗口期的外部写入(另一标签页/DevTools 手改)
  listeners.add(listener);
  const onStorage = (e: StorageEvent) => {
    if (e.key === VIEW_GRID_COLUMNS_KEY || e.key === null) refreshFromStorage();
  };
  window.addEventListener('storage', onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener('storage', onStorage);
  };
}

/** 惰性订阅快照 + 写入/重置回调;返回 readonly 元组。 */
export function useViewGridColumns(): readonly [
  ViewGridColumns,
  (patch: Partial<ViewGridColumns>) => void,
  () => void,
] {
  const cols = useSyncExternalStore(subscribe, getSnapshot);
  return [cols, writeViewGridColumns, resetViewGridColumns] as const;
}
