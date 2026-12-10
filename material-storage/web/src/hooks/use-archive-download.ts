/**
 * use-archive-download — 统一打包下载编排 hook(2026-12-10 PC 网盘化重构 §5.4 第 14 条)。
 *
 * 整夹 / 多选文件夹+文件混合 / 纯多选文件三类选集统一走
 * POST /api/v1/folders/archive-download-link:纯文件选集 folder_ids=[](后端把文件放
 * ZIP 根),前端只维护一套打包链路;原 postBatchDownloadLink 保留导出不破坏兼容。
 *
 * 编排完全复用现有两段式 FSA 设施(download-store.tsx / asset-download.ts,不复制):
 *   触发(或确认弹窗 onOk)→ 第一时间 pickSaveTarget(Chromium transient activation
 *   ~5s,「轮询分钟级再弹」必 SecurityError)→ DownloadProvider 占位任务(note 提示
 *   打包中)→ 3s 轮询(resume_key = 最近响应 key;上限 bulkPollCapMs 自适应 180s–900s,
 *   文件夹按 subtree_file_count × 50MB 估算)→ ready 后 streamToHandle 复用同一 handle
 *   写盘。无 FSA(火狐/移动)不弹框,as_attachment 直连系统下载器。
 *
 * 卸载安全:组件卸载后本 hook 不再 setState(archiveBusy 冻结在卸载前值;并发闸走
 * busyRef)。轮询循环本身只触碰全局 DownloadProvider,卸载后继续推进直至 ready/failed
 * —— 已开始的 streamToHandle 归全局任务中心,切页不中断。卸载后抑制交互类 toast
 * (通用错误 / 超时提示 / 带重试按钮的失败通知);「N 个文件已跳过」弱提示保留 ——
 * ZIP 已落盘而内容缺失是用户必须知道的事实,antd message 不依赖本组件存活。
 * cancelArchive 只终止轮询并清理占位任务,不碰已在写盘的任务;服务端打包继续,
 * 确定性 key 保证重新点击秒级命中缓存。
 */
import { createElement, useEffect, useRef, useState } from 'react';
import { App, Button } from 'antd';
import { errorMessage } from '../api/client';
import {
  BULK_UNLOADED_EST_BYTES,
  bulkPollCapMs,
  postArchiveDownloadLink,
  sanitizeBasename,
  type ArchiveDownloadResult,
} from '../lib/asset-download';
import { hasFSA, pickSaveTarget, useDownloads } from '../lib/download-store';

/** 触发前校验 / 估算用的文件夹元数据(页面从 folders 全量列表按选中 id 过滤传入;
 *  元数据缺省时空夹预检跳过(后端兜底),轮询时长按单文件保守估算)。*/
export interface ArchiveFolderMeta {
  id: string;
  name: string;
  subtree_file_count?: number;
}

/** startArchiveDownload 的选集:folderIds + assetIds 任意组合(不可同时为空)。*/
export interface ArchiveDownloadSelection {
  folderIds: string[];
  assetIds: string[];
  /** 空夹预检 / >20 文件确认 / 轮询上限估算所用的文件夹元数据。 */
  folderMeta?: ArchiveFolderMeta[];
  /** 已加载文件字节数(size_bytes);缺失项按 BULK_UNLOADED_EST_BYTES 保守估算。 */
  assetSizeById?: Record<string, number>;
  /** 弱提示渲染用 id → 已加载文件名(未加载 id 只计入总数,防侧信道同款)。 */
  assetNameById?: Record<string, string>;
}

export interface ArchiveDownloadApi {
  /** 统一打包下载入口(三类选集同构;>20 文件先弹确认,单空夹直接提示不发请求)。 */
  startArchiveDownload: (selection: ArchiveDownloadSelection) => void;
  /** 打包/轮询/写盘进行中(打包按钮 loading 同闸,防并发再点)。 */
  archiveBusy: boolean;
  /** 主动取消:终止轮询并清理占位任务(已开始的流式写盘不受影响)。 */
  cancelArchive: () => void;
}

const POLL_INTERVAL_MS = 3000;
/** modal.confirm 阈值(与现有批量下载 >20 同口径,§5.4 第 14 条第 2 点)。 */
const CONFIRM_FILE_THRESHOLD = 20;

/** 选集规模上限(前端预检;与后端 `ArchiveDownloadLinkIn` 的 Pydantic max_length 对齐,
 *  出处:api/app/services/archive_download_dto.py — folder_ids ≤200 / asset_ids ≤1000)。
 *  超限时后端回 422 英文校验文案直出不可读,前端先行拦截不发请求。 */
export const ARCHIVE_MAX_FOLDER_IDS = 200;
export const ARCHIVE_MAX_ASSET_IDS = 1000;

// axios 错误里的 HTTP 状态码(与 asset-download.ts 私有 helper 同款,本地复制避免
// 为单一消费方扩散既有文件导出面)
function httpStatus(e: unknown): number | undefined {
  return (e as { response?: { status?: number } } | undefined)?.response?.status;
}

function folderMetaOf(sel: ArchiveDownloadSelection, fid: string): ArchiveFolderMeta | undefined {
  return sel.folderMeta?.find(m => m.id === fid);
}

/** 预估入包文件数(空夹预检与 >20 确认弹窗用;元数据缺失按 0 计,后端兜底精准文案)。 */
function estimateFileCount(sel: ArchiveDownloadSelection): number {
  let n = sel.assetIds.length;
  for (const fid of sel.folderIds) n += folderMetaOf(sel, fid)?.subtree_file_count ?? 0;
  return n;
}

/** 轮询上限估算输入(§5.4 第 14 条第 3 点):文件夹按 subtree_file_count × 50MB 计;
 *  元数据缺失按 1 个未加载文件保守计入,封顶/兜底交给 bulkPollCapMs。 */
function estimateBytes(sel: ArchiveDownloadSelection): number {
  let total = 0;
  for (const fid of sel.folderIds) {
    total += (folderMetaOf(sel, fid)?.subtree_file_count ?? 1) * BULK_UNLOADED_EST_BYTES;
  }
  for (const aid of sel.assetIds) {
    total += sel.assetSizeById?.[aid] ?? BULK_UNLOADED_EST_BYTES;
  }
  return total;
}

/** 建议保存名(与后端 filename 生成规则同口径、省时间戳 —— FSA 最终落盘名以保存框
 *  输入为准;直连路径用服务端返回的 res.filename)。*/
function suggestZipName(sel: ArchiveDownloadSelection): string {
  if (sel.folderIds.length === 1 && sel.assetIds.length === 0) {
    const f = folderMetaOf(sel, sel.folderIds[0]);
    return `${sanitizeBasename(f?.name ?? '文件夹', f?.id ?? sel.folderIds[0])}.zip`;
  }
  const parts: string[] = ['打包下载'];
  if (sel.folderIds.length > 0) parts.push(`${sel.folderIds.length}个文件夹`);
  if (sel.assetIds.length > 0) parts.push(`${sel.assetIds.length}个文件`);
  return `${parts.join('_')}.zip`;
}

/** 可中止 sleep(轮询等待;cancelArchive 触发 abort 立即返回,循环顶部统一收尾)。 */
function sleepMs(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise(resolve => {
    const t = setTimeout(resolve, ms);
    signal.addEventListener('abort', () => { clearTimeout(t); resolve(); }, { once: true });
  });
}

export function useArchiveDownload(): ArchiveDownloadApi {
  const { message, modal } = App.useApp();
  const downloads = useDownloads();
  const [archiveBusy, setArchiveBusy] = useState(false);
  // 并发闸与卸载感知走 ref:轮询循环跨卸载继续推进(只触碰全局 provider,不 setState);
  // 卸载后闭包里的 setBusy 是安全 no-op,失败重试按钮闭包不会炸已卸载组件
  const busyRef = useRef(false);
  const unmountedRef = useRef(false);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => () => { unmountedRef.current = true; }, []);

  const setBusy = (v: boolean) => {
    busyRef.current = v;
    if (!unmountedRef.current) setArchiveBusy(v);
  };

  // 跳过与弱提示聚合(§5.4 第 14 条第 5 点):无权限 / 已不存在 / livp 原始兜底
  // 分别提示。服务端只回 id 不回文件名(防侧信道),用选集里已加载的 Asset 名渲染,
  // 未加载 id 只计入总数
  const notifySkipped = (res: ArchiveDownloadResult, sel: ArchiveDownloadSelection) => {
    const skipped = res.skipped_no_permission ?? [];
    const total = res.skipped_no_permission_count || skipped.length;
    if (total > 0) {
      const names = skipped
        .map(id => sel.assetNameById?.[id])
        .filter((n): n is string => !!n);
      const shown = names.slice(0, 3);
      const rest = total - shown.length;
      const head = shown.length > 0
        ? `${shown.map(n => `「${n}」`).join('、')}${rest > 0 ? ` 等 ${total} 个文件` : ''}`
        : `${total} 个文件`;
      message.warning(`${head}无下载权限已跳过,可单个申请下载`);
    }
    if (res.skipped_missing_count > 0) {
      message.warning(`${res.skipped_missing_count} 个文件已不存在,已跳过`);
    }
    if (res.livp_raw_count > 0) {
      message.info(`${res.livp_raw_count} 个实况照片暂以原始格式保留`);
    }
  };

  // 打包/轮询主流程(镜像现有 runBulkDownload,端点换 archive):POST 创建/轮询
  // (3s,附 resume_key = 最近响应 key)→ ready 一次写盘。handle 由点击瞬间的
  // pickSaveTarget 提供(FSA 主路径),null = 无 FSA 直连路径;retry = failed 后
  // 手动重试(带 retry:true 清服务端失败标记重新入队)。ctrl = cancelArchive 的
  // 取消信号,只在循环边界检查(不打断在途请求,不碰已在写盘的任务)
  async function runArchive(
    sel: ArchiveDownloadSelection, handle: unknown, retry: boolean, ctrl: AbortController,
  ): Promise<void> {
    const fsa = handle != null;
    const capMs = bulkPollCapMs(estimateBytes(sel));

    // FSA:占位任务(「正在打包」)先插任务中心;ready 后 streamToHandle 复用同一 task 显进度
    const placeholderId = fsa
      ? downloads.addPlaceholder(suggestZipName(sel), '正在服务端打包…(保留目录层级)')
      : null;

    let resumeKey: string | null = null;
    let wantRetry = retry;
    const startedAt = Date.now();

    for (;;) {
      if (ctrl.signal.aborted) {
        if (placeholderId) downloads.remove(placeholderId);
        return;
      }
      const sentResumeKey = resumeKey;
      let res: ArchiveDownloadResult;
      try {
        res = await postArchiveDownloadLink({
          folder_ids: sel.folderIds,
          asset_ids: sel.assetIds,
          as_attachment: !fsa,   // 无 FSA(火狐/移动)直连路径签 attachment
          ...(sentResumeKey ? { resume_key: sentResumeKey } : {}),
          ...(wantRetry ? { retry: true } : {}),
        });
      } catch (e: unknown) {
        const status = httpStatus(e);
        if (status === 400 && sentResumeKey) {
          // resume 400(作业记录过期/校验不符)→ 静默去掉 resume_key 按全新 POST 重走
          resumeKey = null;
          continue;
        }
        if (placeholderId) downloads.remove(placeholderId);
        if (unmountedRef.current || ctrl.signal.aborted) return;
        if (status === 403 && sentResumeKey) {
          // 轮询期权限被整体回收(ready 复检 403)→ 不进通用错误通道
          message.error('下载权限已被回收');
        } else if (status === 429) {
          // 撞跨用户打包闸(每用户同时 1 个打包任务)
          message.warning('已有打包进行中,请稍候');
        } else {
          // 首次 403 / 400(空夹/超限/跨项目/全不存在,文案由后端精准下发)→ 通用通道
          message.error(errorMessage(e, '打包下载失败'));
        }
        return;
      }
      wantRetry = false;
      // 轮询 resume_key 恒取最近一次响应的 key(权限/就绪位变化时服务端收敛新 key,透明跟随)
      resumeKey = res.key;

      if (res.status === 'ready' && res.url) {
        if (placeholderId && handle) {
          await downloads.streamToHandle(handle, res.url, placeholderId);
        } else {
          // 无 FSA:直连分支对无 assetId 的 URL 直接使用(单次程序化 anchor 下载)
          await downloads.start(res.url, res.filename);
        }
        // 弱提示不因卸载抑制:ZIP 已落盘而内容有缺失必须让用户知道;仅主动取消时静默
        if (!ctrl.signal.aborted) notifySkipped(res, sel);
        return;
      }

      if (res.status === 'failed') {
        if (placeholderId) downloads.remove(placeholderId);
        if (unmountedRef.current || ctrl.signal.aborted) return;
        // 失败标记 EX 600;重试带 retry:true 清标记立即重新入队,复用已选 handle
        // 不再弹保存框。sticky(duration 0)+ 点击即销毁 — 自动消失会让重试入口失联
        // (与现有批量下载 P2-4 同口径)。content 走 createElement 保持本文件 .ts
        const closer = message.error({
          content: createElement(
            'span',
            null,
            '打包失败',
            createElement(Button, {
              size: 'small',
              type: 'link',
              onClick: () => { closer(); retryArchive(sel, handle); },
            }, '重试'),
          ),
          duration: 0,
        });
        return;
      }

      // packing:撞跨用户 per-key 闸时带 retry_after_seconds(闸剩余 TTL),透出到占位 note
      if (placeholderId && res.retry_after_seconds != null) {
        downloads.patchTask(placeholderId, {
          note: `正在服务端打包…(同批任务进行中,约 ${res.retry_after_seconds}s)`,
        });
      }
      if (Date.now() - startedAt >= capMs) {
        if (placeholderId) downloads.remove(placeholderId);
        if (!unmountedRef.current && !ctrl.signal.aborted) {
          // 权限有变化的边缘场景重点击会重新生成,不承诺绝对「不会重新生成」
          message.info('仍在打包,稍后重新点击打包下载即可获取');
        }
        return;
      }
      await sleepMs(POLL_INTERVAL_MS, ctrl.signal);
    }
  }

  // 统一起跑:置 busy(并发闸)+ 挂当前 AbortController + 跑主流程;卸载时 setBusy
  // 自动降级为 ref-only,状态干净
  async function beginRun(
    sel: ArchiveDownloadSelection, handle: unknown, retry: boolean,
  ): Promise<void> {
    setBusy(true);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      await runArchive(sel, handle, retry, ctrl);
    } finally {
      abortRef.current = null;
      setBusy(false);
    }
  }

  // failed 重试:复用统一主流程 — 闭包保住已选保存路径的 handle,带 retry:true 重新
  // POST + 继续轮询/写盘,不再弹保存框;与打包按钮同闸防并发再点
  function retryArchive(sel: ArchiveDownloadSelection, handle: unknown): void {
    if (busyRef.current) return;
    void beginRun(sel, handle, true);
  }

  const startArchiveDownload = (sel: ArchiveDownloadSelection) => {
    if (busyRef.current) return;
    if (sel.folderIds.length === 0 && sel.assetIds.length === 0) return;

    // 选集规模预检(后端 ArchiveDownloadLinkIn max_length 兜底):超上限直接中文提示
    // 并返回 —— 不弹保存框、不发请求、不进轮询(否则 422 英文校验文案直出)
    if (sel.folderIds.length > ARCHIVE_MAX_FOLDER_IDS || sel.assetIds.length > ARCHIVE_MAX_ASSET_IDS) {
      message.warning(
        `一次最多打包 ${ARCHIVE_MAX_FOLDER_IDS} 个文件夹 / ${ARCHIVE_MAX_ASSET_IDS} 个文件,请减少勾选或分批下载`,
      );
      return;
    }

    // 触发前校验(§5.4 第 14 条第 2 点,后端仍兜底):单文件夹且子树无文件 →
    // 前端提前提示,不发请求(元数据缺失时不武断判空,交后端 400)
    if (sel.folderIds.length === 1 && sel.assetIds.length === 0) {
      const f = folderMetaOf(sel, sel.folderIds[0]);
      if (f && (f.subtree_file_count ?? 0) === 0) {
        message.info('该文件夹为空,无可下载文件');
        return;
      }
    }

    // 触发主链:FSA 手势窗口保护 —— pickSaveTarget 必须在「点击确认」瞬间第一时间
    // 调用(onOk 即点击手势),先于任何异步;用户取消保存框 = 取消整个打包(不发请求)
    const begin = () => {
      void (async () => {
        let handle: unknown = null;
        if (hasFSA()) {
          handle = await pickSaveTarget(suggestZipName(sel));
          if (!handle) return;
        }
        await beginRun(sel, handle, false);
      })();
    };

    const estFiles = estimateFileCount(sel);
    if (estFiles > CONFIRM_FILE_THRESHOLD) {
      modal.confirm({
        title: `打包下载约 ${estFiles} 个文件?`,
        content: '将连同子目录结构打包为一个 zip 下载(大目录打包可能需要几分钟),期间请保持页面打开。',
        okText: '继续打包',
        // 立即关弹窗:打包/轮询分钟级,确认按钮不能转几分钟圈;进度在任务中心
        onOk: begin,
      });
    } else {
      begin();
    }
  };

  const cancelArchive = () => {
    abortRef.current?.abort();
  };

  return { startArchiveDownload, archiveBusy, cancelArchive };
}
