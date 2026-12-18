/**
 * AssetWaterfallItem — PC 瀑布流单瓦片(variant 决定缩略图规格;列数密度档位由 density prop 注入)。
 * 方案出处:docs/qdev/2026-11-25-pc-folder-view-modes.md §3.1 C;
 * 密度三档适配(2026-12-18 方案 §5.3):density 由 AssetWaterfallList 按本地列数配置派生,
 * normal(≤6 列)与历史写死值逐像素一致,compact(7-12)/dense(13-20)微缩图标/角标/内边距/字号。
 * 职责边界:只渲染单个资产瓦片(aspect-ratio 盒 + 封面图 + 选中/高亮/hover 视觉 + 点击回调);
 * 列数/网格布局由 AssetWaterfallList 负责,页面层状态(选中集合/Drawer)不在此感知。
 * 缩略图 URL 走 react-query,queryKey ['thumbnail-url', asset.id, size] 与 AssetThumbnail.tsx:21-31
 * 同族共享缓存(staleTime 25min 同口径);无缩略图/加载失败回落 FileText 文件图标(沿用其兜底视觉)。
 */
import { FileText, Check, Play } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { http } from '../api/client';
import type { Asset } from '../api/types';
import { isLivpAsset } from '../lib/asset-download';
import type { GridDensity } from '../hooks/use-view-grid-columns';

// color-mix() 支持检测(P2-1 渐变回退门控):老浏览器(<Chrome 111)不支持时,
// 含 color-mix 的 background 声明会在 CSS 解析期整条丢弃。检测一次存模块级常量,
// 不随渲染重复求值
const supportsColorMix = typeof CSS !== 'undefined'
  && typeof CSS.supports === 'function'
  && CSS.supports('color', 'color-mix(in srgb, red 50%, transparent)');

// ---- 列数密度三档视觉参数表(2026-12-18 方案 §5.3,按 density 查表避免内联三目地狱) ----
// normal 档与历史写死值逐像素一致;compact/dense 仅微缩图标/角标/内边距/字号。
// variant 联动差异(小图/大图规格)统一用 small/large 两键表达,仅 normal 档两键不同。
interface DensityStyle {
  /** 瓦片容器圆角令牌 */
  radius: string;
  /** 兜底 FileText 图标尺寸(无缩略图 / 签名失败 / img onError) */
  fallbackIcon: { small: number; large: number };
  /** 左上角选中对勾徽标:size=徽标直径,offset=top/left,inset=内嵌 Check 尺寸 */
  checkBadge: { size: number; offset: number; inset: number };
  /** 左下角媒体格式角标:size=容器直径(按 variant),offset=left/bottom,live/play=图标尺寸(按 variant) */
  mediaBadge: {
    size: { small: number; large: number };
    offset: number;
    liveIcon: { small: number; large: number };
    playIcon: { small: number; large: number };
  };
  /** hover 文件名浮层:padding 顶留给遮罩渐变,fontSize 单行文件名 */
  hoverOverlay: { padding: string; fontSize: number };
}

const DENSITY_STYLES: Readonly<Record<GridDensity, DensityStyle>> = {
  normal: {
    radius: 'var(--ms-radius-md)',
    fallbackIcon: { small: 32, large: 48 },
    checkBadge: { size: 22, offset: 8, inset: 14 },
    mediaBadge: {
      size: { small: 22, large: 26 },
      offset: 8,
      liveIcon: { small: 13, large: 15 },
      playIcon: { small: 10, large: 12 },
    },
    hoverOverlay: { padding: '22px 10px 8px', fontSize: 12.5 },
  },
  compact: {
    radius: 'var(--ms-radius-md)',
    fallbackIcon: { small: 24, large: 24 },
    checkBadge: { size: 18, offset: 5, inset: 11 },
    mediaBadge: {
      size: { small: 18, large: 18 },
      offset: 5,
      liveIcon: { small: 11, large: 11 },
      playIcon: { small: 9, large: 9 },
    },
    hoverOverlay: { padding: '14px 6px 5px', fontSize: 11 },
  },
  dense: {
    radius: 'var(--ms-radius-sm)',
    fallbackIcon: { small: 18, large: 18 },
    checkBadge: { size: 15, offset: 3, inset: 10 },
    mediaBadge: {
      size: { small: 15, large: 15 },
      offset: 3,
      liveIcon: { small: 9, large: 9 },
      playIcon: { small: 8, large: 8 },
    },
    hoverOverlay: { padding: '10px 4px 3px', fontSize: 10 },
  },
};

interface Props {
  asset: Asset;
  /** 点击打开详情时的下标(容器传入,语义与 AssetCardList.onOpen 的 index 一致) */
  index: number;
  /** small→240px 规格(size=small);large→1024px 规格(size=large) */
  variant: 'small' | 'large';
  /** 列数密度档位(由 AssetWaterfallList 按列数派生;默认 'normal' 与现状像素一致) */
  density?: GridDensity;
  selectable?: boolean;
  selected?: boolean;
  /** 盲搜深链定位高亮(与 AssetCardList.tsx:76,:86-87 同视觉语言) */
  highlight?: boolean;
  onOpen?: (index: number) => void;
  onToggle?: (id: string) => void;
  // PC 网盘化交互扩展(2026-12-10 方案 §5.5 第 19 条,全部可选):
  // 不传时根节点不挂对应 handler,渲染输出与现状逐字节一致(FolderDetailPage 复用零破坏)
  /** 双击瓦片(文件 → 直接开预览;页面层决定语义) */
  onDoubleClick?: (asset: Asset, index: number) => void;
  /** 右键瓦片:本组件内先 preventDefault + stopPropagation 拦浏览器默认菜单,再交页面统一菜单 */
  onContextMenu?: (e: React.MouseEvent, asset: Asset, index: number) => void;
}

// ---- 左下角媒体格式角标(2026-12-18 方案 §5.1,全部模块私有不 export) ----
type MediaBadgeKind = 'livp' | 'video';

// 与后端 api/app/services/thumb_exts.py 的 VIDEO_EXTS 同口径(12 个扩展名);
// 刻意不含 .ts:与 TypeScript 源码撞扩展名,素材库误派发成本高于 MPEG-TS 素材收益
const VIDEO_EXTS = new Set([
  '.mp4', '.mov', '.webm', '.m4v', '.avi', '.mkv',
  '.3gp', '.mts', '.m2ts', '.wmv', '.mpg', '.mpeg',
]);

// 判定顺序:① livp 优先(防止异常 video/* content_type 误归为视频);
// ② content_type video/* 前缀(大小写不敏感);
// ③ 扩展名兜底(覆盖 Firefox 等上传落 application/octet-stream 的场景);
// 其余返回 null(不渲染角标)
function getMediaBadgeKind(asset: Asset): MediaBadgeKind | null {
  if (isLivpAsset(asset)) return 'livp';
  const ct = (asset.content_type ?? '').toLowerCase();
  if (ct.startsWith('video/')) return 'video';
  const name = (asset.filename ?? '').toLowerCase();
  const dot = name.lastIndexOf('.');
  if (dot >= 0 && VIDEO_EXTS.has(name.slice(dot))) return 'video';
  return null;
}

// 经典 Live Photo 三层同心图标:外圈虚线圆 + 内圈实线圆 + 中心实心点(内联 SVG 零外部依赖)
function LivePhotoIcon({ size }: { size: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.9"
      strokeLinecap="round"
      aria-hidden="true"
    >
      {/* 外圈虚线圆 */}
      <circle cx="12" cy="12" r="9.5" strokeDasharray="2.2 2.4" />
      {/* 内圈实线圆 */}
      <circle cx="12" cy="12" r="5.2" />
      {/* 中心实心点 */}
      <circle cx="12" cy="12" r="1.6" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function AssetWaterfallItem({
  asset, index, variant, density = 'normal', selectable, selected, highlight, onOpen, onToggle,
  onDoubleClick, onContextMenu,
}: Props) {
  const hasThumb = !!asset.tags?.thumbnail_key;
  const [imgError, setImgError] = useState(false);
  const [hover, setHover] = useState(false);

  const { data } = useQuery({
    // key 含规格维度(全局契约):variant='small' 时与 AssetThumbnail 列表缓存互通共享
    queryKey: ['thumbnail-url', asset.id, variant],
    queryFn: async () =>
      (await http.get<{ url: string; expires_in: number; variant?: 'small' | 'large' }>(
        `/api/v1/assets/${asset.id}/thumbnail-url?size=${variant}`,
      )).data,
    enabled: hasThumb && !imgError,
    staleTime: 25 * 60 * 1000,   // 25 min(presigned 30 min,留余量;与 AssetThumbnail 一致)
    retry: false,
  });

  // 纵横比:tags.thumbnail_width/height;缺失或非法 → 1:1 兜底(方案 §2.11 不破版式)
  const w = asset.tags?.thumbnail_width;
  const h = asset.tags?.thumbnail_height;
  const ratio = typeof w === 'number' && w > 0 && typeof h === 'number' && h > 0 ? w / h : 1;
  const showImg = hasThumb && data?.url && !imgError;

  // 左下角媒体格式角标(livp=实况同心圆 / video=播放三角;纯同步派生,零 state 零请求),
  // hover 展示文件名浮层时隐藏避免遮挡文件名开头(方案 §3.1 D2);不依赖 showImg,
  // 缩略图生成中/失败(FileText 兜底)时仍可识别
  const badgeKind = getMediaBadgeKind(asset);
  // 密度档位查表(§5.3 映射表):normal 与历史写死值逐像素一致,compact/dense 微缩
  const ds = DENSITY_STYLES[density];
  const large = variant === 'large';
  const badgeBoxSize = large ? ds.mediaBadge.size.large : ds.mediaBadge.size.small;

  const handleClick = () => {
    // selectable 时点击=多选切换(项目详情页语义);否则=打开详情(独立文件夹页语义)。
    // dev-only 漏配告警(P2-3):selectable 传了但 onToggle 未传(或反之)时点击会
    // 静默 no-op,开发期直接提示;生产构建 DEV 恒 false 被静态消除,零行为变化
    if (import.meta.env.DEV
        && ((selectable && !onToggle) || (!selectable && !onOpen))) {
      console.warn('[AssetWaterfallItem] selectable/onOpen 回调缺失', asset.id);
    }
    if (selectable) onToggle?.(asset.id);
    else onOpen?.(index);
  };

  // 双击/右键透传(仅当回调传入才挂 handler):右键先拦浏览器默认菜单与冒泡,
  // 再把事件原样交页面层统一上下文菜单(§5.5 第 19 条)
  const handleDoubleClick = () => onDoubleClick?.(asset, index);
  const handleContextMenu = (e: React.MouseEvent) => {
    if (!onContextMenu) return;
    e.preventDefault();
    e.stopPropagation();
    onContextMenu(e, asset, index);
  };

  return (
    <div
      data-asset-id={asset.id}
      title={asset.filename}
      role="button"
      tabIndex={0}
      onClick={handleClick}
      onDoubleClick={onDoubleClick ? handleDoubleClick : undefined}
      onContextMenu={onContextMenu ? handleContextMenu : undefined}
      onKeyDown={(e) => {
        // 键盘可达性(P2-4):Enter/Space 与点击同款 handleClick;Space 需
        // preventDefault,否则按键会滚动页面。仅改交互,视觉零变化
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          handleClick();
        }
      }}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        position: 'relative',
        width: '100%',
        aspectRatio: String(ratio),
        overflow: 'hidden',
        borderRadius: ds.radius,
        background: 'var(--ms-hairline-soft)',
        // 描边分层:选中=accent 2px;深链高亮=accent 1px+soft 环(AssetCardList 同语言);
        // 平时 hairline,hover 描边加深给可点击反馈
        border: selected ? '2px solid var(--ms-accent)'
          : highlight ? '1px solid var(--ms-accent)'
          : hover ? '1px solid var(--ms-ink-subtle)'
          : '1px solid var(--ms-hairline)',
        boxShadow: highlight ? '0 0 0 3px var(--ms-accent-soft)' : undefined,
        cursor: 'pointer',
      }}
    >
      {showImg ? (
        <img
          src={data.url}
          alt=""
          loading="lazy"
          decoding="async"
          onError={() => setImgError(true)}
          style={{
            position: 'absolute', inset: 0,
            width: '100%', height: '100%',
            objectFit: 'cover',
            display: 'block',
          }}
        />
      ) : (
        // 兜底:无缩略图资产 / 签名失败 / img onError(视觉沿用 AssetThumbnail 的 FileText)
        <span style={{
          position: 'absolute', inset: 0,
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          color: 'var(--ms-ink-subtle)',
        }}>
          <FileText size={large ? ds.fallbackIcon.large : ds.fallbackIcon.small} strokeWidth={1.5} />
        </span>
      )}

      {selected && (
        // 选中徽标:左上角 accent 圆点 + 对勾(方案 §2.8)
        <span style={{
          position: 'absolute', top: ds.checkBadge.offset, left: ds.checkBadge.offset, zIndex: 2,
          width: ds.checkBadge.size, height: ds.checkBadge.size, borderRadius: '50%',
          background: 'var(--ms-accent)', color: 'var(--ms-surface)',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
        }}>
          <Check size={ds.checkBadge.inset} strokeWidth={3} />
        </span>
      )}

      {badgeKind && !hover && (
        // 格式角标:左下角圆形深色磨砂胶囊(纯图标,不拦截事件:pointerEvents none +
        // aria-hidden,单击/双击/右键/键盘交互全部穿透至卡片根节点)。rgba 硬编码与
        // hover 浮层遮罩色同族(非主题令牌);backdropFilter 旧浏览器不支持时自动
        // 回退为实色半透明底
        <span
          aria-hidden="true"
          style={{
            position: 'absolute',
            left: ds.mediaBadge.offset,
            bottom: ds.mediaBadge.offset,
            zIndex: 1,
            width: badgeBoxSize,
            height: badgeBoxSize,
            borderRadius: '50%',
            background: 'rgba(26, 26, 26, 0.62)',
            border: '1px solid rgba(255, 255, 255, 0.22)',
            backdropFilter: 'blur(4px)',
            color: '#FFFFFF',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            pointerEvents: 'none',
          }}
        >
          {badgeKind === 'livp' ? (
            <LivePhotoIcon size={large ? ds.mediaBadge.liveIcon.large : ds.mediaBadge.liveIcon.small} />
          ) : (
            <Play
              size={large ? ds.mediaBadge.playIcon.large : ds.mediaBadge.playIcon.small}
              fill="currentColor"
              strokeWidth={1.8}
              style={{ marginLeft: 1 }}
            />
          )}
        </span>
      )}

      {hover && (
        // hover 浮层:底部渐变 + 文件名单行截断。两层同位(P2-1):外层浮层带纯色
        // 半透明回退底(rgba 硬编码:无令牌对应的遮罩色,非主题色),内层满尺寸 span
        // 叠 --ms-ink 的 color-mix 渐变。老浏览器不支持 color-mix → 渐变整条声明
        // 被丢弃,显示外层纯色;支持 color-mix 的浏览器按 supportsColorMix 跳过外层
        // 纯色只渲染渐变(两层同显会让渐变顶部透明段透出纯色,柔和渐变变硬边色块)。
        // 渐变层 zIndex:-1 落在外层背景之上、文件名文字之下,两种情况下都可读;
        // 单行截断与现有视觉不变
        <span style={{
          position: 'absolute', left: 0, right: 0, bottom: 0, zIndex: 1,
          padding: ds.hoverOverlay.padding,
          background: supportsColorMix ? undefined : 'rgba(26, 26, 26, 0.72)',
          color: 'var(--ms-canvas)',
          fontSize: ds.hoverOverlay.fontSize, lineHeight: 1.4,
          whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
        }}>
          <span aria-hidden style={{
            position: 'absolute', inset: 0, zIndex: -1,
            background: 'linear-gradient(to top, color-mix(in srgb, var(--ms-ink) 78%, transparent), transparent)',
          }} />
          {asset.filename}
        </span>
      )}
    </div>
  );
}
