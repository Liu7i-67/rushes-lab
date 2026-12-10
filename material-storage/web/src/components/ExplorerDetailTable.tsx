/**
 * ExplorerDetailTable — PC 项目详情页「详情」视图统一表格(直接子文件夹置顶 + 当前页文件)。
 * 方案出处:docs/qdev/2026-12-10-pc-project-explorer-and-folder-search.md §5.5 第 18 条。
 *
 * 职责边界:纯展示 + 行三手势(单击勾选 / 双击进夹或开预览 / 右键回调父级统一菜单);
 * 选中集合与分页状态全部由页面持有 —— rowSelection 把 `f:`/`a:` 双前缀 key 差量映射回
 * selectedFolderIds / selectedAssetIds 双选集回调,preserveSelectedRowKeys 跨页保留文件选中
 * (差量法:直接按 keys 重建全量会丢掉不在当前 dataSource 里的跨页选中)。
 * 操作按钮一律不渲染(收归右键菜单),去掉原行尾下载按钮。
 * 第 1 页 = 子文件夹行 + 文件行;page > 1 仅文件行(顶部轻提示 + 回第 1 页按钮)。
 * `data-asset-id` 挂在文件行 <tr> 上(支持 ?asset= 深链 querySelector 定位与高亮描边)。
 */
import { Button, Table, Tag, Tooltip } from 'antd';
import type { TableProps } from 'antd';
import { Folder as FolderIcon, Lock } from 'lucide-react';
import { useMemo } from 'react';
import type { MouseEvent, ReactNode } from 'react';
import { AssetThumbnail } from './AssetThumbnail';
import type { Asset, Folder } from '../api/types';

/** 详情表统一行模型:key 用 `f:`/`a:` 前缀隔离双命名空间(文件夹行 / 文件行)。 */
export type ExplorerRow =
  | { key: string; kind: 'folder'; folder: Folder }
  | { key: string; kind: 'asset'; asset: Asset; assetIndex: number };

// fmtBytes 与 ProjectDetailPage.tsx:56 / AssetSummaryPanel.tsx:24 的本地实现逐字一致
// (源码中无共享导出;本次只允许新增文件,不可改动既有文件 → 就地同形复制)。
function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

interface Props {
  /** 当前目录的直接子文件夹(页面从 GET /folders 扁平列表按 parent_folder_id 派生)。 */
  childFolders: Folder[];
  /** 当前页文件(数组下标即列表全序,双击预览回调透传该下标)。 */
  assets: Asset[];
  /** 当前页号(1 基):page===1 渲染子文件夹行 + 文件行;page>1 仅文件行。 */
  page: number;
  /** 文件夹选中集(页面持有)。 */
  selectedFolderIds: string[];
  /** 文件选中集(页面持有;preserveSelectedRowKeys 跨页保留,切目录由页面清空)。 */
  selectedAssetIds: string[];
  /** 勾选/单击切换文件夹选中(映射回 selectedFolderIds)。 */
  onToggleFolder: (id: string) => void;
  /** 勾选/单击切换文件选中(映射回 selectedAssetIds)。 */
  onToggleAsset: (id: string) => void;
  /** 双击文件夹 → 进入该目录。 */
  onEnterFolder: (folderId: string) => void;
  /** 双击文件 → 打开预览(assetIndex 为 assets 数组下标)。 */
  onPreviewAsset: (assetIndex: number) => void;
  /** 行右键(preventDefault + stopPropagation 后回调,页面统一弹出右键菜单)。 */
  onRowContextMenu: (e: MouseEvent, row: ExplorerRow) => void;
  /** 提示条「回到第 1 页」回调;缺省时提示条不带按钮。 */
  onGoToFirstPage?: () => void;
  /** 深链定位:命中的文件 id(行 accent 淡底),配合 tr 上的 data-asset-id 滚动定位。 */
  highlightAssetId?: string | null;
  loading?: boolean;
  /** 空数据占位(透传 Table locale.emptyText,惯例同 AssetCardList / AssetWaterfallList)。 */
  emptyText?: ReactNode;
}

/** 行创建时间(Folder/Asset 均只有 created_at;updated_at 不在列表端点契约内)。 */
function rowCreatedAt(row: ExplorerRow): string {
  return row.kind === 'folder' ? row.folder.created_at : row.asset.created_at;
}

export function ExplorerDetailTable({
  childFolders, assets, page,
  selectedFolderIds, selectedAssetIds,
  onToggleFolder, onToggleAsset,
  onEnterFolder, onPreviewAsset, onRowContextMenu,
  onGoToFirstPage, highlightAssetId, loading, emptyText,
}: Props) {
  // ── 行模型:第 1 页 = 文件夹行 + 文件行;page>1 仅文件行(§5.5 第 18 条) ──
  const dataSource = useMemo<ExplorerRow[]>(() => {
    const folderRows: ExplorerRow[] = page === 1
      ? childFolders.map(f => ({ key: `f:${f.id}`, kind: 'folder' as const, folder: f }))
      : [];
    const assetRows: ExplorerRow[] = assets.map((a, i) => ({
      key: `a:${a.id}`, kind: 'asset' as const, asset: a, assetIndex: i,
    }));
    return [...folderRows, ...assetRows];
  }, [childFolders, assets, page]);

  // ── 双选集 ↔ 前缀 key 双向映射 ──
  const currentKeySet = useMemo(() => new Set([
    ...selectedFolderIds.map(id => `f:${id}`),
    ...selectedAssetIds.map(id => `a:${id}`),
  ]), [selectedFolderIds, selectedAssetIds]);

  const toggleKey = (key: string) => {
    if (key.startsWith('f:')) onToggleFolder(key.slice(2));
    else if (key.startsWith('a:')) onToggleAsset(key.slice(2));
  };

  const rowSelection: TableProps<ExplorerRow>['rowSelection'] = {
    selectedRowKeys: useMemo(() => [...currentKeySet], [currentKeySet]),
    // 翻页后第 1 页的文件夹行(以及其它页文件行)不在 dataSource,保留其选中 key 不丢
    preserveSelectedRowKeys: true,
    columnWidth: 44,
    // antd 选择列 checkbox 自带 stopPropagation(useSelection.js),点勾选不会误触行单击;
    // 行单击切换 + 双击 2 次 click 自然正反抵消 → 双击开预览不残留错误勾选
    onChange: (keys) => {
      const nextSet = new Set(keys.map(String));
      // 差量映射回双选集(重建全量会丢跨页选中):消失的键逐个取消,新增的键逐个勾上
      for (const k of currentKeySet) if (!nextSet.has(k)) toggleKey(k);
      for (const k of nextSet) if (!currentKeySet.has(k)) toggleKey(k);
    },
  };

  // ── 行手势 ──
  const buildRowProps = (row: ExplorerRow) => ({
    onClick: () => {
      if (row.kind === 'folder') onToggleFolder(row.folder.id);
      else onToggleAsset(row.asset.id);
    },
    onDoubleClick: () => {
      if (row.kind === 'folder') onEnterFolder(row.folder.id);
      else onPreviewAsset(row.assetIndex);
    },
    onContextMenu: (e: MouseEvent) => {
      e.preventDefault();
      e.stopPropagation();
      onRowContextMenu(e, row);
    },
    style: {
      cursor: 'pointer' as const,
      ...(row.kind === 'asset' && row.asset.id === highlightAssetId
        ? { background: 'var(--ms-accent-faint)' }
        : null),
    },
    // 深链定位锚点:只挂文件行(§5.5 第 18 条,data-asset-id 上 tr)
    ...(row.kind === 'asset' ? { 'data-asset-id': row.asset.id } : null),
  });

  // ── 列定义(§5.5 第 18 条;清爽全宽,操作收归右键) ──
  const columns: TableProps<ExplorerRow>['columns'] = [
    {
      title: '名称', ellipsis: true,
      render: (_v, row) => (row.kind === 'folder'
        ? <FolderNameCell folder={row.folder} />
        : <AssetNameCell asset={row.asset} />),
    },
    {
      title: '大小 / 项数', width: 110,
      render: (_v, row) => {
        if (row.kind === 'asset') {
          return (
            <span className="ms-mono" style={{ fontSize: 12.5, color: 'var(--ms-ink-muted)' }}>
              {fmtBytes(row.asset.size_bytes)}
            </span>
          );
        }
        const f = row.folder;
        return (
          <Tooltip title={`直属 ${f.direct_file_count ?? 0} 个文件;子树(含直属)共 ${f.subtree_file_count ?? 0} 个文件`}>
            <span className="ms-mono" style={{ fontSize: 12.5, color: 'var(--ms-ink-muted)' }}>
              {f.subtree_file_count ?? 0} 项
            </span>
          </Tooltip>
        );
      },
    },
    {
      // 只读标签 chips(最多 4 个 + N):完整打标走右键 / 属性抽屉,避免行内编辑器
      // 与单击/双击手势冲突(§5.5 第 18 条)
      title: '标签', width: 220, responsive: ['lg'],
      render: (_v, row) => {
        if (row.kind === 'folder') return <span style={{ color: 'var(--ms-ink-subtle)' }}>—</span>;
        const labels = row.asset.user_labels ?? [];
        if (labels.length === 0) return <span style={{ color: 'var(--ms-ink-subtle)' }}>—</span>;
        return (
          <span style={{ display: 'inline-flex', flexWrap: 'wrap', gap: 4 }}>
            {labels.slice(0, 4).map(l => (
              <Tag key={l} style={{ marginInlineEnd: 0, fontSize: 11, lineHeight: '18px' }}>{l}</Tag>
            ))}
            {labels.length > 4 && (
              <Tag style={{ marginInlineEnd: 0, fontSize: 11, lineHeight: '18px' }}>
                +{labels.length - 4}
              </Tag>
            )}
          </span>
        );
      },
    },
    {
      // Folder/Asset 列表契约均只有 created_at(无 updated_at 字段)→ 展示创建时间,
      // 当前页客户端排序(Table sorter 即「当前页排序」;分页由页面持有)
      title: '时间', width: 150, responsive: ['lg'],
      render: (_v, row) => (
        <span style={{ color: 'var(--ms-ink-muted)', fontSize: 12.5 }}>
          {new Date(rowCreatedAt(row)).toLocaleString('zh-CN', {
            month: '2-digit', day: '2-digit',
            hour: '2-digit', minute: '2-digit',
          })}
        </span>
      ),
      sorter: (a, b) => rowCreatedAt(a).localeCompare(rowCreatedAt(b)),
    },
  ];

  return (
    <div>
      {/* page>1 轻提示:子文件夹仅在第 1 页展示(§5.5 第 18 条) */}
      {page > 1 && childFolders.length > 0 && (
        <div style={{
          display: 'flex', alignItems: 'center', gap: 8,
          padding: '8px 12px 0',
          fontSize: 12, color: 'var(--ms-ink-muted)',
        }}>
          <FolderIcon size={12} strokeWidth={1.7} style={{ flexShrink: 0 }} />
          <span>共 {childFolders.length} 个子文件夹,仅在第 1 页展示</span>
          {onGoToFirstPage && (
            <Button type="link" size="small" style={{ padding: 0, height: 'auto' }}
                    onClick={onGoToFirstPage}>
              回到第 1 页
            </Button>
          )}
        </div>
      )}
      <Table<ExplorerRow>
        dataSource={dataSource}
        rowKey="key"
        loading={loading}
        columns={columns}
        size="middle"
        pagination={false}
        rowSelection={rowSelection}
        onRow={buildRowProps}
        locale={emptyText !== undefined ? { emptyText } : undefined}
      />
    </div>
  );
}

// ─── 名称列单元格 ───────────────────────────────────────────────────────────

/** 文件夹名称:实心/空心文件夹图标 + 名称 + SENSITIVE 徽标(§5.5 第 18 条)。 */
function FolderNameCell({ folder }: { folder: Folder }) {
  const hasFiles = (folder.subtree_file_count ?? 0) > 0;
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, maxWidth: '100%' }}>
      <FolderIcon size={15} strokeWidth={1.7}
                  fill={hasFiles ? 'currentColor' : 'none'}
                  style={{
                    color: folder.is_sensitive ? 'var(--ms-sensitive)' : 'var(--ms-ink-muted)',
                    flexShrink: 0,
                  }} />
      <span style={{
        overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        color: 'var(--ms-ink)', fontSize: 13,
      }}>{folder.name}</span>
      {folder.is_sensitive && (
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
    </span>
  );
}

/** 文件名称:AssetThumbnail(32) + 文件名 + 类型短签(§5.5 第 18 条)。 */
function AssetNameCell({ asset }: { asset: Asset }) {
  const typeShort = asset.content_type?.split('/').pop();
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 10, maxWidth: '100%' }}>
      <AssetThumbnail asset={asset} size={32} />
      <span title={asset.filename} style={{
        overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        color: 'var(--ms-ink)', fontSize: 13,
      }}>{asset.filename}</span>
      {typeShort && (
        <span className="ms-mono" style={{
          fontSize: 10.5, color: 'var(--ms-ink-subtle)',
          padding: '1px 6px', flexShrink: 0,
          background: 'var(--ms-hairline-soft)',
          borderRadius: 3,
        }}>{typeShort}</span>
      )}
    </span>
  );
}
