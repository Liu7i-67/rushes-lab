/**
 * ExplorerContextMenu — 全页单实例受控右键悬浮菜单(folder / asset / multi / blank 四态)。
 * 方案出处:docs/qdev/2026-12-10-pc-project-explorer-and-folder-search.md §5.5 第 17 条。
 *
 * 定位与生命周期:
 *  - createPortal 到 document.body,fixed 定位 z-index 1200,菜单卡片复用
 *    --ms-surface / --ms-hairline / --ms-shadow-md 样式令牌,零新增依赖。
 *  - 视口边缘碰撞修正:useLayoutEffect(绘前,无闪烁)读取 getBoundingClientRect(),
 *    右溢出左翻、下溢出上翻,四周保留 8px 边距并钳位,右下角右键永不裁切。
 *  - 自动关闭:mousedown 菜单外(含 AntD 子菜单弹出层豁免)、Escape、容器滚动
 *    (scroll capture;菜单自身内部滚动不关)、窗口 resize / blur;open=false 或卸载时
 *    useEffect cleanup 完整移除全部监听。
 *
 * 职责边界:受控组件 — 显隐/坐标/上下文/回调全部由页面注入,本组件不持业务状态、
 * 不调 API;仅「复制文件 ID / 复制存储 Key」走本地剪贴板(统一 copyToClipboard 工具)。
 * 菜单项清单构建拆至 ./ExplorerContextMenu.items(类型契约亦在该文件导出)。
 */
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { App, Menu } from 'antd';
import type { CSSProperties } from 'react';
import type { MenuProps } from 'antd';
import { createPortal } from 'react-dom';
import { copyToClipboard } from '../utils/copy';
import {
  buildAssetMenuItems, buildBlankMenuItems, buildFolderMenuItems, buildMultiMenuItems,
} from './ExplorerContextMenu.items';
import type {
  ExplorerContextMenuCallbacks, ExplorerContextMenuContext,
} from './ExplorerContextMenu.items';

export type {
  ExplorerContextMenuCallbacks, ExplorerContextMenuContext, ExplorerContextMenuKind,
} from './ExplorerContextMenu.items';

export interface ExplorerContextMenuProps {
  /** 显隐(受控;页面在 onContextMenu 里 set 后由本组件的自动关闭回调收回)。*/
  open: boolean;
  /** 触发点视口坐标(e.clientX / e.clientY)。*/
  x: number;
  y: number;
  /** 菜单目标上下文(kind + 目标对象 + 权限门控;null 视为关闭)。*/
  context: ExplorerContextMenuContext | null;
  /** 全部菜单动作回调(与顶部工具栏共用同一套页面函数)。*/
  callbacks: ExplorerContextMenuCallbacks;
  /** 请求关闭(外部点击/Escape/滚动/resize/blur/菜单项点击后本组件都会调用)。*/
  onClose: () => void;
}

const VIEWPORT_MARGIN = 8;
const Z_INDEX = 1200;

function cardStyle(left: number, top: number): CSSProperties {
  return {
    position: 'fixed',
    left,
    top,
    zIndex: Z_INDEX,
    minWidth: 216,
    maxWidth: 320,
    background: 'var(--ms-surface)',
    border: '1px solid var(--ms-hairline)',
    borderRadius: 'var(--ms-radius-md)',
    boxShadow: 'var(--ms-shadow-md)',
    overflow: 'hidden',
    paddingBlock: 4,
  };
}

export function ExplorerContextMenu({
  open, x, y, context, callbacks, onClose,
}: ExplorerContextMenuProps) {
  const { message } = App.useApp();
  const menuRef = useRef<HTMLDivElement | null>(null);
  // 初值取 (x, y);布局效应在绘制前按真实尺寸修正,肉眼无闪烁
  const [pos, setPos] = useState({ left: x, top: y });

  // 视口边缘碰撞修正:右溢出左翻、下溢出上翻(边距 8px),再钳位不越左/上边
  useLayoutEffect(() => {
    if (!open) return;
    let left = x;
    let top = y;
    const el = menuRef.current;
    if (el) {
      const rect = el.getBoundingClientRect();
      if (x + rect.width > window.innerWidth - VIEWPORT_MARGIN) left = x - rect.width;
      if (y + rect.height > window.innerHeight - VIEWPORT_MARGIN) top = y - rect.height;
    }
    setPos({
      left: Math.max(VIEWPORT_MARGIN, left),
      top: Math.max(VIEWPORT_MARGIN, top),
    });
  }, [open, x, y, context]);

  // 自动关闭监听(open 期间挂载,关闭/卸载时完整移除)
  useEffect(() => {
    if (!open) return;
    const isInside = (target: EventTarget | null): boolean => {
      const el = menuRef.current;
      if (!(target instanceof Node)) return false;
      // AntD 子菜单(视图切换)弹出层 portal 到 body、在 menuRef 之外,豁免避免误关
      if (target instanceof Element && target.closest('.ant-menu-submenu-popup')) return true;
      return el != null && el.contains(target);
    };
    const onMouseDown = (e: MouseEvent) => {
      if (!isInside(e.target)) onClose();
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    // scroll capture:任意容器滚动即关;菜单自身内部滚动除外
    const onScroll = (e: Event) => {
      if (!isInside(e.target)) onClose();
    };
    const onResize = () => onClose();
    const onBlur = () => onClose();
    document.addEventListener('mousedown', onMouseDown);
    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('scroll', onScroll, true);
    window.addEventListener('resize', onResize);
    window.addEventListener('blur', onBlur);
    return () => {
      document.removeEventListener('mousedown', onMouseDown);
      document.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('scroll', onScroll, true);
      window.removeEventListener('resize', onResize);
      window.removeEventListener('blur', onBlur);
    };
  }, [open, onClose]);

  if (!open || !context) return null;

  const items = context.kind === 'folder'
    ? buildFolderMenuItems(context, callbacks)
    : context.kind === 'asset'
      ? buildAssetMenuItems(context, callbacks)
      : context.kind === 'multi'
        ? buildMultiMenuItems(context, callbacks)
        : buildBlankMenuItems(context, callbacks);

  const copyField = (text: string, what: string) => {
    // 内网 HTTP 非安全上下文由统一工具自动 execCommand 兜底;失败给手动复制提示
    if (copyToClipboard(text)) message.success(`已复制${what}`);
    else message.warning('复制失败 — 请手动复制');
    onClose();
  };

  const handleMenuClick: MenuProps['onClick'] = ({ key }) => {
    const f = context.folder ?? null;
    const a = context.asset ?? null;
    const run = <T,>(v: T | null, fn?: (x: T) => void) => {
      if (v != null && fn) fn(v);
    };
    switch (key) {
      // folder 单体
      case 'open': run(f, callbacks.onOpenFolder); break;
      case 'download-folder': run(f, callbacks.onDownloadFolder); break;
      case 'new-subfolder': run(f, callbacks.onNewSubFolder); break;
      case 'rename': run(f, callbacks.onRenameFolder); break;
      case 'move': run(f, callbacks.onMoveFolder); break;
      case 'share-folder': run(f, callbacks.onShareFolder); break;
      case 'inspect-folder': run(f, callbacks.onInspectFolder); break;
      case 'delete-folder': run(f, callbacks.onDeleteFolder); break;
      // asset 单体
      case 'preview': run(a, (asset) => callbacks.onPreviewAsset?.(asset, context.assetIndex)); break;
      case 'download': run(a, callbacks.onDownloadAsset); break;
      case 'download-livp': run(a, callbacks.onDownloadLivpOriginal); break;
      case 'inspect-asset': run(a, callbacks.onInspectAsset); break;
      case 'tag': run(a, callbacks.onTagAsset); break;
      case 'prefix': run(a, callbacks.onPrefixAsset); break;
      case 'move-asset': run(a, callbacks.onMoveAsset); break;
      case 'share-asset': run(a, callbacks.onShareAsset); break;
      case 'request-access': run(a, callbacks.onRequestDownloadAccess); break;
      case 'copy-id': if (a) copyField(a.id, '文件 ID'); break;
      case 'copy-key': if (a) copyField(a.minio_key, '存储 Key'); break;
      case 'delete-asset': run(a, callbacks.onDeleteAsset); break;
      // multi 批量
      case 'batch-download': callbacks.onBatchDownload?.(); break;
      case 'batch-tag': callbacks.onBatchTag?.(); break;
      case 'batch-prefix': callbacks.onBatchPrefix?.(); break;
      case 'batch-move': callbacks.onBatchMove?.(); break;
      case 'batch-delete': callbacks.onBatchDelete?.(); break;
      case 'clear-selection': callbacks.onClearSelection?.(); break;
      // blank 空白区
      case 'new-folder': callbacks.onNewFolder?.(); break;
      case 'upload': callbacks.onUpload?.(); break;
      case 'refresh': callbacks.onRefresh?.(); break;
      case 'view-detail': callbacks.onViewModeChange?.('detail'); break;
      case 'view-small': callbacks.onViewModeChange?.('small'); break;
      case 'view-large': callbacks.onViewModeChange?.('large'); break;
      default: break;
    }
    onClose();
  };

  return createPortal(
    <div ref={menuRef} role="menu" style={cardStyle(pos.left, pos.top)}>
      <Menu
        mode="vertical"
        items={items}
        selectable={false}
        onClick={handleMenuClick}
        style={{ borderInlineStart: 'none', background: 'transparent', minWidth: 216 }}
      />
    </div>,
    document.body,
  );
}
