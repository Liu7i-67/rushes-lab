/**
 * ProjectDuplicatesModal — 项目重复文件检测与一键清理(2026-12-24 方案 §5.9)。
 * 入口:PC 工具栏「重复文件」(ExplorerToolbar,权限闸在页面 canCleanDuplicates)。
 * 交互流:打开即自动 POST scan(异步作业化 §4.2:只入队,立即返回 job_id)→
 * 轮询 status 端点(running 每 2s,展示已算 X/Y 进度;done 拿到完整结果)→
 * 统计条 + failed 黄色 Alert + 分组明细(默认全选,可整组取消)→ Popconfirm 二次
 * 确认(§7.3 红线文案:永久物理删除、不进回收站)→ POST clean(前端单独 600s
 * 超时)→ 结果摘要 + 自动重扫一次(同一异步流) + onCleaned() 刷新文件列表与
 * 文件夹计数徽标。
 * 生命周期:关闭或切项目时递增 seq 作废在途回调/过期轮询并重置勾选/结果/job 态
 * (方案 §6);Modal destroyOnHidden 只销毁子树,重置必须显式做(state 持有在本组件)。
 */
import { App, Alert, Badge, Button, Checkbox, Empty, Modal, Popconfirm, Spin, Tag } from 'antd';
import { RefreshCw } from 'lucide-react';
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';
import { errorMessage } from '../api/client';
import { useCleanProjectDuplicates, useScanProjectDuplicates, useScanProjectDuplicatesStatus } from '../api/hooks';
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

/** not_found 宽限期:入队后该时间内收到 not_found 视为占位键未就绪/worker 未起跑,
 *  忽略并续查(双层防御的前端侧,配合后端「入队即写占位 running 键」)。*/
const NOT_FOUND_GRACE_MS = 15_000;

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
  // 宽限续拍驱动:not_found 恒为常量 JSON,structural sharing 返回旧引用不通知
  // 重渲染,续拍链会断(无限 Spin);bump() 强制重渲染保每拍存活、超期终局化可达
  const [tick, bump] = useReducer((x: number) => x + 1, 0);
  // 异步作业句柄:job_id 供轮询;冗余存发起时 seq(落地时校验 job 仍属最近一次
  // 扫描,重扫/切项目/关弹窗后旧 job 迟到状态一律忽略,与 mutate 回调 seq 防护
  // 同语义)与 startedAt(not_found 宽限期起点)
  const [job, setJob] = useState<{ id: string; seq: number; startedAt: number } | null>(null);
  const jobId = job?.id ?? null;
  const [scanData, setScanData] = useState<DuplicateScanOut | null>(null);
  const [scanError, setScanError] = useState<string | null>(null);
  // 勾选的组(content_hash 集合):扫描落地默认全选,清理成功后清空待重扫回填
  const [selectedHashes, setSelectedHashes] = useState<Set<string>>(new Set());
  const [cleanSummary, setCleanSummary] = useState<DuplicateCleanOut | null>(null);

  // 轮询作业状态:running 每 2s 重查,终态自动停;open=false 或未入队时不发请求
  const { data: scanStatus, refetch: refetchScanStatus } =
    useScanProjectDuplicatesStatus(projectId, open ? jobId : null);

  const runScan = useCallback((opts?: { keepSummary?: boolean }) => {
    const seq = ++seqRef.current;
    // setState 全部收敛在 mutate 的异步回调里(react-hooks/set-state-in-effect
    // 禁止 effect 同步链路上的 setState);旧 job/旧结果在新结果落地前由 loading
    // 分支遮蔽(scanPending 优先级最高),入队成功即切到新 job 起轮询
    mutateScan(undefined, {
      onSuccess: (data) => {
        if (seq !== seqRef.current) return;   // 过期响应(已关闭/已切项目/已重扫)忽略
        setJob({ id: data.job_id, seq, startedAt: Date.now() });   // 入队成功,起轮询
        setScanError(null);
        // 清理后的自动重扫(keepSummary)保留摘要,其余扫描入队即丢弃上次摘要
        if (opts?.keepSummary !== true) setCleanSummary(null);
      },
      onError: (e) => {
        if (seq !== seqRef.current) return;
        setJob(null);
        setScanData(null);
        setScanError(errorMessage(e, '检测失败'));
      },
    });
  }, [mutateScan]);

  // 打开(或 open 态下切项目)即自动扫描一次(方案 §5.9);关闭路径的状态重置
  // 在 Modal afterOpenChange(false) 中做(见下方 JSX)
  useEffect(() => {
    if (!open) return;
    runScan();
  }, [open, projectId, runScan]);

  // ── 轮询数据落地:done → 结果进 state 并默认全选;failed/not_found → 清旧结果。
  // react-query 数据流只能经 effect 落 state,同步 setState 按仓内惯例局部豁免
  // react-hooks/set-state-in-effect(AssetPreviewModal 同款);job.seq 防过期落地。
  /* eslint-disable react-hooks/set-state-in-effect */
  useEffect(() => {
    if (!open) return;
    if (job == null || job.seq !== seqRef.current) return;   // 过期轮询(已重扫/已关/已切项目)
    if (scanStatus == null) return;                          // 首轮状态未回,loading 分支遮蔽
    if (scanStatus.state === 'done' && scanStatus.result != null) {
      if (scanStatus.result === scanData) return;            // 已落地(幂等,重跑不覆盖勾选)
      setScanData(scanStatus.result);
      setSelectedHashes(new Set(scanStatus.result.groups.map(g => g.content_hash)));
    } else if (scanStatus.state === 'done') {
      // 防御:done 必带 result(契约 §4.3),null 属状态损坏 —— 停轮询按失败兜底
      setScanData(null);
      setScanError('状态损坏');
      setJob(null);
    } else if (scanStatus.state === 'failed') {
      setScanData(null);   // 清旧结果让 Alert 分支接管;locked/异常文案在渲染分支派生
    } else if (scanStatus.state === 'not_found') {
      // 双层防御:后端「入队即写占位 running 键」为主,前端宽限期兜底 redis 键缺失
      // 的降级场景 —— 入队 15s 内的 not_found 视为占位键未就绪,忽略本次并延时 2s
      // 续查(loading 分支持续遮蔽);超宽限期(Redis TTL 3600s 过期/键真缺失)才终局化
      if (Date.now() - job.startedAt < NOT_FOUND_GRACE_MS) {
        // bump 必不可少:not_found 恒返回相同引用(structural sharing),无重渲染则下一拍永不排
        const timer = setTimeout(() => { void refetchScanStatus(); bump(); }, 2_000);
        return () => clearTimeout(timer);
      }
      setJob(null);
      setScanData(null);
      setScanError('检测任务已过期，请重新检测');
    }
  }, [open, job, scanStatus, scanData, refetchScanStatus, tick]);
  /* eslint-enable react-hooks/set-state-in-effect */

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

  // ── 作业态派生(scan 异步化后的渲染分支输入)───────────────────────────────
  // done 已回但落地 effect 尚未跑的一帧也按 pending 遮蔽,避免闪现旧分组/空态
  const doneResult = scanStatus?.state === 'done' ? scanStatus.result : null;
  // not_found 且回调 job 仍在 = 宽限期内(超期由落地 effect 终局化;渲染期不做
  // 时间比较——react-hooks/purity 禁 render 期 Date.now(),语义见落地 effect)
  const notFoundInGrace = scanStatus?.state === 'not_found' && job != null;
  const scanPending = scanning
    || (jobId != null && scanStatus == null)                 // 入队成功,首轮状态未回
    || scanStatus?.state === 'running'
    || (doneResult != null && doneResult !== scanData)
    || notFoundInGrace;
  // running 进度文案(total=0 或尚未回报 progress 时为 null,回落通用文案)
  const progressLine = useMemo(() => {
    if (scanStatus?.state !== 'running' || scanStatus.progress == null) return null;
    const { hashed, total } = scanStatus.progress;
    if (total <= 0) return null;
    const pct = Math.min(100, Math.round((hashed / total) * 100));
    return `正在计算文件哈希… 已算 ${hashed} / ${total}（${pct}%）`;
  }, [scanStatus]);
  // failed 派生:error='locked' → 既有 conflict 黄色 Alert(409 同款文案),其它
  // error → errorMessage 分支;防御:error 缺失兜底「状态损坏」,不渲染空白
  const jobLocked = scanStatus?.state === 'failed' && scanStatus.error === 'locked';
  const jobError = scanStatus?.state === 'failed' && !jobLocked
    ? `检测失败：${scanStatus.error ?? '状态损坏'}`
    : null;
  const scanFailed = scanError != null || jobLocked || jobError != null;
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
        setJob(null);           // 归零作业句柄:轮询 hook 随 open=false/jobId=null 停止
        setSelectedHashes(new Set());
        setScanData(null);
        setScanError(null);
        setCleanSummary(null);
      }}
      footer={
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 12, color: 'var(--ms-ink-muted)' }}>
            {!scanPending && groups.length > 0
              ? `已选 ${selectedGroups.length}/${groups.length} 组 · 待清理 ${cleanableCount} 个文件 · 释放 ${fmtBytes(cleanableBytes)}`
              : '检测按文件内容哈希比对整个项目,不会修改任何文件'}
          </span>
          <div style={{ display: 'flex', gap: 8 }}>
            <Button icon={<RefreshCw size={13} strokeWidth={2} />}
                    disabled={scanPending || cleaning} onClick={() => runScan()}>
              重新检测
            </Button>
            <Popconfirm
              title={`将永久物理删除 ${cleanableCount} 个重复文件（不可恢复，不进回收站），并自动将标签合并到保留文件，确认继续？`}
              okText="永久删除" okButtonProps={{ danger: true }}
              disabled={scanPending || cleaning || cleanableCount === 0}
              onConfirm={handleClean}
            >
              <Button danger disabled={scanPending || cleanableCount === 0} loading={cleaning}>
                一键清理所选({cleanableCount} 个文件)
              </Button>
            </Popconfirm>
          </div>
        </div>
      }
    >
      {/* 入队 pending 与作业 running 同走 loading 态;running 且回报了进度则展示
          已算 X / Y(百分比),total=0(尚未过候选统计)或无 progress 回落通用文案 */}
      {scanPending && (
        <div style={{ padding: '48px 0', textAlign: 'center' }}>
          <Spin />
          <div style={{ marginTop: 12, fontSize: 12.5, color: 'var(--ms-ink-muted)' }}>
            {progressLine ?? '正在计算文件哈希，大项目可能需要数十秒…'}
          </div>
        </div>
      )}

      {/* failed(error='locked' 黄色 conflict 文案 / 其它异常摘要)与 POST 失败、
          not_found 过期提示统一走 Alert + 重新检测 */}
      {!scanPending && scanFailed && (
        <Alert
          type={jobLocked ? 'warning' : 'error'}
          showIcon
          style={{ marginTop: 8 }}
          message={jobLocked ? CONFLICT_TIP : (jobError ?? scanError)}
          action={(
            <Button size="small" onClick={() => runScan()}>重新检测</Button>
          )}
        />
      )}

      {!scanPending && scanData && (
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
