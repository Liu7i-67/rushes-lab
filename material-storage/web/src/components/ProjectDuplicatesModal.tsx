/**
 * ProjectDuplicatesModal — 项目重复文件检测与一键清理(2026-12-24 方案 §5.9)。
 * 入口:PC 工具栏「重复文件」(ExplorerToolbar,权限闸在页面 canCleanDuplicates)。
 * 交互流:打开即自动 POST scan(懒计算 SHA-256,大项目数十秒)→ 统计条 + failed
 * 黄色 Alert + 分组明细(默认全选,可整组取消)→ Popconfirm 二次确认(§7.3 红线
 * 文案:永久物理删除、不进回收站)→ POST clean → 结果摘要 + 自动重扫一次 +
 * onCleaned() 刷新文件列表与文件夹计数徽标。
 * 生命周期:关闭或切项目时递增 seq 作废在途回调并重置勾选/结果态(方案 §6);
 * Modal destroyOnHidden 只销毁子树,重置必须显式做(state 持有在本组件)。
 */
import { App, Alert, Badge, Button, Checkbox, Empty, Modal, Popconfirm, Spin, Tag } from 'antd';
import { RefreshCw } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { errorMessage } from '../api/client';
import { useCleanProjectDuplicates, useScanProjectDuplicates } from '../api/hooks';
import type {
  DuplicateAssetItem, DuplicateCleanOut, DuplicateFailedItem, DuplicateGroupOut, DuplicateScanOut,
} from '../api/types';

interface Props {
  /** 受控显隐(true 时 effect 自动发起一次扫描)。*/
  open: boolean;
  projectId: string;
  /** 弹窗标题标注项目名(检测范围恒为整个项目,与当前所在目录无关)。*/
  projectName: string;
  onClose: () => void;
  /** 清理成功后由页面刷新文件列表与文件夹计数徽标。*/
  onCleaned: () => void;
}

const CONFLICT_TIP = '该项目正在执行重复文件检测或清理，请稍候';

/** scan/clean 失败明细的 ASCII reason → 中文(未知名原样透出,不吞新键;
 *  键集对照 api/app/services/duplicate_cleanup.py 各抛出点)。*/
const REASON_LABEL: Record<string, string> = {
  read_failed: '读取失败',
  sensitive_forbidden: '敏感目录禁止清理',
  hash_mismatch: '内容已变化(哈希不一致)',
  keep_not_earliest: '保留项已非最早',
  not_found: '文件已不存在',
  wrong_project: '不属于本项目',
  purge_incomplete: '删除未证实(对象可能残留)',
  purge_failed: '删除失败',
  already_gone: '已被并发删除',
};

function reasonLabel(reason: string): string {
  return REASON_LABEL[reason] ?? reason;
}

// bytes 人类可读(源码无共享导出;与 FolderTrashModal/BaiduNewTaskModal 的本地
// fmtBytes 同口径,惯例为各组件就地一份)。
function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  if (n < 1024 ** 4) return `${(n / 1024 ** 3).toFixed(2)} GB`;
  return `${(n / 1024 ** 4).toFixed(2)} TB`;
}

/** ISO 时间 → 本地化格式(年月日时分;FolderTrashModal 同款 toLocaleString 口径)。*/
function fmtTime(iso: string): string {
  return new Date(iso).toLocaleString('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  });
}

/** 从 axios 错误抽 HTTP status(App.tsx 同款防御式取法;409 = 项目级并发锁冲突)。*/
function statusOf(err: unknown): number | undefined {
  return (err as { response?: { status?: number } } | undefined)?.response?.status;
}

/** keep 现有标签与合并结果是否不同(决定是否展示「合并后标签」预览)。*/
function labelsChanged(a: string[], b: string[]): boolean {
  return a.join('\n') !== b.join('\n');
}

export function ProjectDuplicatesModal({ open, projectId, projectName, onClose, onCleaned }: Props) {
  const { message } = App.useApp();
  const { mutate: mutateScan, isPending: scanning } = useScanProjectDuplicates(projectId);
  const { mutate: mutateClean, isPending: cleaning } = useCleanProjectDuplicates(projectId);

  // ── 过期回调防护:递增 seq 标记每次扫描/开关态,回调校验 seq 后才落 state ──
  const seqRef = useRef(0);
  const [scanData, setScanData] = useState<DuplicateScanOut | null>(null);
  const [scanError, setScanError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  // 勾选的组(content_hash 集合):扫描落地默认全选,清理成功后清空待重扫回填
  const [selectedHashes, setSelectedHashes] = useState<Set<string>>(new Set());
  const [cleanSummary, setCleanSummary] = useState<DuplicateCleanOut | null>(null);

  const runScan = useCallback((opts?: { keepSummary?: boolean }) => {
    const seq = ++seqRef.current;
    // setState 全部收敛在 mutate 的异步回调里(react-hooks/set-state-in-effect
    // 禁止 effect 同步链路上的 setState);扫描进行中的陈旧勾选/摘要/错误由渲染
    // 分支遮蔽(scanning 优先级最高),成功落地时统一替换/清空
    mutateScan(undefined, {
      onSuccess: (data) => {
        if (seq !== seqRef.current) return;   // 过期响应(已关闭/已切项目/已重扫)忽略
        setScanData(data);
        setSelectedHashes(new Set(data.groups.map(g => g.content_hash)));
        setScanError(null);
        setConflict(false);
        // 清理后的自动重扫(keepSummary)保留摘要,其余扫描落地即丢弃上次摘要
        if (opts?.keepSummary !== true) setCleanSummary(null);
      },
      onError: (e) => {
        if (seq !== seqRef.current) return;
        setScanData(null);
        if (statusOf(e) === 409) {            // 后端项目级 Redis 锁冲突
          setConflict(true);
          setScanError(CONFLICT_TIP);
          message.warning(CONFLICT_TIP);
        } else {
          setConflict(false);
          setScanError(errorMessage(e, '检测失败'));
        }
      },
    });
  }, [mutateScan, message]);

  // 打开(或 open 态下切项目)即自动扫描一次(方案 §5.9);关闭路径的状态重置
  // 在 Modal afterOpenChange(false) 中做(见下方 JSX)
  useEffect(() => {
    if (!open) return;
    runScan();
  }, [open, projectId, runScan]);

  // ── 勾选派生:所选组、可清理文件数与预计释放 ──
  const groups = useMemo(() => scanData?.groups ?? [], [scanData]);
  const selectedGroups = useMemo(
    () => groups.filter(g => selectedHashes.has(g.content_hash)),
    [groups, selectedHashes],
  );
  const cleanableCount = useMemo(
    () => selectedGroups.reduce((n, g) => n + g.remove.length, 0),
    [selectedGroups],
  );
  const cleanableBytes = useMemo(
    () => selectedGroups.reduce((n, g) => n + g.reclaimable_bytes, 0),
    [selectedGroups],
  );

  const toggleGroup = useCallback((hash: string, checked: boolean) => {
    setSelectedHashes(prev => {
      const next = new Set(prev);
      if (checked) next.add(hash); else next.delete(hash);
      return next;
    });
  }, []);

  // 二次确认后逐组提交(仅含勾选的组;后端会逐组重校验哈希/归属/最早项)
  const handleClean = () => {
    const seq = seqRef.current;   // 清理期间关闭弹窗会 bump seq → 迟到回调被忽略
    mutateClean(
      {
        groups: selectedGroups.map(g => ({
          keep_asset_id: g.keep.id,
          remove_asset_ids: g.remove.map(r => r.id),
          content_hash: g.content_hash,
        })),
      },
      {
        onSuccess: (out) => {
          // 物理删除已在服务端生效:无论弹窗是否仍开着都刷新页面列表与计数徽标
          onCleaned();
          if (seq !== seqRef.current) return;   // 弹窗已关/已切项目:不再更新弹窗内状态
          setCleanSummary(out);
          setSelectedHashes(new Set());
          if (out.failed.length === 0 && out.skipped.length === 0) {
            message.success(`已永久删除 ${out.deleted_count} 个重复文件,释放 ${fmtBytes(out.reclaimed_bytes)}`);
          } else {
            message.warning(`已删除 ${out.deleted_count} 个 · 失败 ${out.failed.length} · 跳过 ${out.skipped.length}`);
          }
          runScan({ keepSummary: true });       // 自动重扫一次反映清理后状态,摘要保留在顶部
        },
        onError: (e) => {
          if (seq !== seqRef.current) return;
          if (statusOf(e) === 409) message.warning(CONFLICT_TIP);
          else message.error(errorMessage(e, '清理失败'));
        },
      },
    );
  };

  const scanFailed = scanError != null;
  const failedAssets: DuplicateFailedItem[] = scanData?.failed_assets ?? [];

  return (
    <Modal
      title={`重复文件检测与清理 — ${projectName}`}
      open={open}
      onCancel={onClose}
      width="min(760px, 94vw)"
      destroyOnHidden
      maskClosable={false}
      afterOpenChange={(visible) => {
        // 关闭动画结束后重置全部弹窗内状态并作废在途回调(方案 §6:关闭/切项目
        // 忽略过期响应 + 重置勾选;BatchPrefixModal afterOpenChange 同款模式,
        // effect 内同步 setState 会被 react-hooks/set-state-in-effect 拦截)。
        // 重开时上方 effect 自动重扫,state 已全部归零无残留。
        if (visible) return;
        seqRef.current += 1;
        setSelectedHashes(new Set());
        setScanData(null);
        setScanError(null);
        setConflict(false);
        setCleanSummary(null);
      }}
      footer={
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 12, color: 'var(--ms-ink-muted)' }}>
            {!scanning && groups.length > 0
              ? `已选 ${selectedGroups.length}/${groups.length} 组 · 待清理 ${cleanableCount} 个文件 · 释放 ${fmtBytes(cleanableBytes)}`
              : '检测按文件内容哈希比对整个项目,不会修改任何文件'}
          </span>
          <div style={{ display: 'flex', gap: 8 }}>
            <Button icon={<RefreshCw size={13} strokeWidth={2} />}
                    disabled={scanning || cleaning} onClick={() => runScan()}>
              重新检测
            </Button>
            <Popconfirm
              title={`将永久物理删除 ${cleanableCount} 个重复文件（不可恢复，不进回收站），并自动将标签合并到保留文件，确认继续？`}
              okText="永久删除" okButtonProps={{ danger: true }}
              disabled={scanning || cleaning || cleanableCount === 0}
              onConfirm={handleClean}
            >
              <Button danger disabled={scanning || cleanableCount === 0} loading={cleaning}>
                一键清理所选({cleanableCount} 个文件)
              </Button>
            </Popconfirm>
          </div>
        </div>
      }
    >
      {scanning && (
        <div style={{ padding: '48px 0', textAlign: 'center' }}>
          <Spin />
          <div style={{ marginTop: 12, fontSize: 12.5, color: 'var(--ms-ink-muted)' }}>
            正在计算文件哈希，大项目可能需要数十秒…
          </div>
        </div>
      )}

      {!scanning && scanFailed && (
        <Alert
          type={conflict ? 'warning' : 'error'}
          showIcon
          style={{ marginTop: 8 }}
          message={scanError}
          action={(
            <Button size="small" onClick={() => runScan()}>重新检测</Button>
          )}
        />
      )}

      {!scanning && scanData && (
        <>
          {/* 顶部统计条 */}
          <div style={{
            display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap',
            padding: '8px 12px', marginTop: 4,
            background: 'var(--ms-canvas)', border: '1px solid var(--ms-hairline-soft)',
            borderRadius: 'var(--ms-radius-md)', fontSize: 12.5, color: 'var(--ms-ink)',
          }}>
            <span>共 <b>{scanData.duplicate_group_count}</b> 组重复</span>
            <span>可清理 <b>{scanData.duplicate_file_count}</b> 个文件</span>
            <span>预计释放 <b>{fmtBytes(scanData.reclaimable_bytes)}</b></span>
            <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--ms-ink-subtle)' }}>
              活跃文件 {scanData.total_active_files} · 本次补算哈希 {scanData.hashed_now_count} 个
            </span>
          </div>

          {/* 读取失败明细(不中断扫描,单文件粒度跳过) */}
          {failedAssets.length > 0 && (
            <Alert
              type="warning"
              showIcon
              style={{ marginTop: 12 }}
              message={`${failedAssets.length} 个文件读取失败,已跳过(不影响其它结果)`}
              description={(
                <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12, lineHeight: 1.8 }}>
                  {failedAssets.map(f => (
                    <li key={f.asset_id}>
                      {f.filename}（{reasonLabel(f.reason)}）
                    </li>
                  ))}
                </ul>
              )}
            />
          )}

          {/* 清理结果摘要(清理成功后展示,重扫落地后仍在顶部可见) */}
          {cleanSummary && (
            <Alert
              type={cleanSummary.failed.length > 0 || cleanSummary.skipped.length > 0 ? 'warning' : 'success'}
              showIcon
              style={{ marginTop: 12 }}
              message={`清理完成:已删除 ${cleanSummary.deleted_count} 个文件,释放 ${fmtBytes(cleanSummary.reclaimed_bytes)}`}
              description={(
                <div style={{ fontSize: 12, lineHeight: 1.8 }}>
                  标签合并 {cleanSummary.merged_group_count} 组 · 跳过 {cleanSummary.skipped.length} · 失败 {cleanSummary.failed.length}
                  {(cleanSummary.skipped.length > 0 || cleanSummary.failed.length > 0) && (
                    <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>
                      {cleanSummary.skipped.map(f => (
                        <li key={`s-${f.asset_id}`}>{f.filename}（跳过:{reasonLabel(f.reason)}）</li>
                      ))}
                      {cleanSummary.failed.map(f => (
                        <li key={`f-${f.asset_id}`}>{f.filename}（失败:{reasonLabel(f.reason)}）</li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            />
          )}

          {/* 分组列表 / 空态 */}
          {groups.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="未检测到重复文件"
                   style={{ padding: '32px 0' }} />
          ) : (
            <div style={{
              marginTop: 12, display: 'flex', flexDirection: 'column', gap: 12,
              maxHeight: 440, overflow: 'auto',
            }}>
              {groups.map((g, i) => (
                <GroupCard
                  key={g.content_hash}
                  group={g}
                  index={i}
                  checked={selectedHashes.has(g.content_hash)}
                  disabled={cleaning}
                  onToggle={toggleGroup}
                />
              ))}
            </div>
          )}
        </>
      )}
    </Modal>
  );
}

// ─── 单个重复组卡片:keep(保留,绿色)+ remove 逐行(待清理,红色)─────────────
function GroupCard({ group, index, checked, disabled, onToggle }: {
  group: DuplicateGroupOut;
  index: number;
  checked: boolean;
  disabled: boolean;
  onToggle: (hash: string, checked: boolean) => void;
}) {
  // 待删项有新标签时展示「合并后标签」预览(方案 §5.9)
  const showMergedPreview = labelsChanged(group.keep.user_labels, group.merged_labels);
  return (
    <div style={{
      border: '1px solid var(--ms-hairline)',
      borderRadius: 'var(--ms-radius-md)',
      padding: '10px 12px',
    }}>
      <Checkbox
        checked={checked}
        disabled={disabled}
        onChange={(e) => onToggle(group.content_hash, e.target.checked)}
      >
        <span style={{ fontSize: 12.5, color: 'var(--ms-ink)' }}>
          第 {index + 1} 组 · {group.remove.length + 1} 个文件内容完全相同 · 清理可释放 {fmtBytes(group.reclaimable_bytes)}
        </span>
      </Checkbox>

      {/* 保留项(组内 created_at ASC, id ASC 最早一张,后端保证) */}
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 8, marginTop: 8 }}>
        <Tag color="success" style={{ flexShrink: 0, marginTop: 1 }}>保留（最早）</Tag>
        <div style={{ minWidth: 0, fontSize: 12.5, lineHeight: 1.6 }}>
          <div style={{ color: 'var(--ms-ink)', fontWeight: 500, wordBreak: 'break-all' }}>
            {group.keep.filename}
          </div>
          <div style={{ fontSize: 11.5, color: 'var(--ms-ink-muted)', wordBreak: 'break-all' }}>
            {group.keep.folder_path} · 上传于 {fmtTime(group.keep.created_at)} · {fmtBytes(group.keep.size_bytes)}
          </div>
          {group.keep.user_labels.length > 0 && (
            <div style={{ fontSize: 11.5, marginTop: 2, color: 'var(--ms-ink-muted)' }}>
              现有标签:{group.keep.user_labels.map(l => <LabelChip key={l} label={l} />)}
            </div>
          )}
          {showMergedPreview && (
            <div style={{ fontSize: 11.5, marginTop: 2, color: 'var(--ms-ink-muted)' }}>
              合并后标签:{group.merged_labels.length > 0
                ? group.merged_labels.map(l => <LabelChip key={l} label={l} />)
                : '（无）'}
            </div>
          )}
        </div>
      </div>

      {/* 待清理项逐行(物理删除,不可恢复) */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginTop: 8 }}>
        {group.remove.map(r => <RemoveRow key={r.id} item={r} />)}
      </div>
    </div>
  );
}

function RemoveRow({ item }: { item: DuplicateAssetItem }) {
  const hasNotes = item.notes != null && item.notes.trim() !== '';
  return (
    <div style={{ display: 'flex', alignItems: 'flex-start', gap: 8, fontSize: 12.5, lineHeight: 1.6 }}>
      <Tag color="error" style={{ flexShrink: 0, marginTop: 1 }}>待清理（物理删除）</Tag>
      <span style={{ minWidth: 0, wordBreak: 'break-all' }}>
        {item.filename}
        <span style={{ color: 'var(--ms-ink-muted)', fontSize: 11.5 }}>
          {' '}{item.folder_path} · {fmtBytes(item.size_bytes)}
        </span>
        {hasNotes && (
          <Badge color="gold" text="含备注（不会自动合并）" style={{ marginLeft: 8 }} />
        )}
      </span>
    </div>
  );
}

function LabelChip({ label }: { label: string }) {
  return (
    <Tag style={{ marginRight: 4, fontSize: 11, lineHeight: '18px', padding: '0 6px' }}>{label}</Tag>
  );
}
