# realme 机型 livp 下载实况图兼容修复(2026-11-30)

> 周期铁律:**仅 manufacturer=realme 机型的下载合成产物形态变化**;其余品牌
> (google/oppo/oneplus/vivo/iqoo/xiaomi)与非 livp 下载路径行为与 liuqi HEAD(86e3556,
> App 0.1.20+24)逐字节一致。**纯 App 侧改动:零原生(Kotlin/Gradle/Manifest)、零 pubspec、
> 零后端、零 web、零 iOS。**

## 1. 背景与目标

- 用户反馈:realme 真我 GT6(realme UI 7.0,ColorOS 系;`Build.MANUFACTURER`="realme")下载
  livp 实况图后,相册只有一张静态图。设备日志(`D:/Downloads/313/real.log`)实锤:App 走完了
  合成链并报 `✓ 2026-11-07 115853.livp → 实况图已存入相册`(原始档→heic/mov 补抓 unpacked
  →flm 合成→自校验过→photo_manager 入相册),即**产物写成功但 realme 相册不识别**。
- 机制定位(代码实证):realme 在能力白名单内(motion_photo_capability.dart:60-63,
  `realme` ∈ `_capableManufacturers`)→ 进合成链;不在小米 SDK 白名单
  (motion_photo_xiaomi.dart:105-107)→ 走 flm(flutter_live_motion 0.1.0)缺省生成器
  (motion_photo_save.dart:90-91)。这是 2026-11-16 小米 SDK 周期文档显式遗留
  「oppo·vivo 私有字段适配(另周期)」的落地(docs/qdev/2026-11-16-xiaomi-motionphoto-sdk.md:324)。
- 目标:realme GT6 等机型发版升级后,下载 livp 存入相册即为**实况图**(相册带实况标识、
  按压/点开播放实况短片);任何失败照旧降级 D1 双落盘,绝不比现状差。

## 2. 根因(网络字节级调研结论,三源交叉)

flm 默认 XMP 模板(XmpMerger.kt:63-104,已通读)同时打四族标记,与 ColorOS 系相册识别
条件有三处差量:

| # | 当前 flm 产物 | realme/ColorOS 要求 | 证据 |
|---|---|---|---|
| 1 | **写了 `GCamera:MicroVideo="1"`/`MicroVideoVersion`/`MicroVideoOffset`/`MicroVideoPresentationTimestampUs` 四件套** | **绝不能写**——ColorOS 相册见到 MicroVideo 即按旧 MicroVideo 格式分支处理、**拒绝解析 `Container:Directory`**,当普通照片显示(单变量对照实测;Google 官方规范亦已废弃该族字段) | ★★★ https://github.com/lucky0523/lossless-motionphoto-mux (坑5) + https://developer.android.com/media/platform/motion-photo-format |
| 2 | 无 Exif 输入时 XMP APP1 紧贴 SOI、位于 Exif 之前(MotionPhotoGeneratorHtml.kt:53-64 embedXMP 分支恒插在最前) | **Exif APP1 在前、XMP APP1 紧随其后**(Adobe XMP Part 3 惯例;厂商相册按第一 APP1 找 Exif) | ★★ https://blog.zzbd.org/motion-live-photo-webui/ |
| 3 | 带 `MiCamera:XMPMeta` 畸形属性值 | 无此要求;纯噪音且可能干扰严格解析器 | ★★ |

其余要点(均非必需、不阻塞识别):OpCamera 私有字段(`http://ns.oplus.com/photos/1.0/camera/`)
写了无害(lucky0523 坑6);Exif `UserComment=oplus_*` 非必需(小红书保存链实证带上可过,
zzbd/flashlab 路线);MPF APP2 非必需;视频 H.264/HEVC 均可、必须为文件最后字节;
XMP 序列化必须 `xmlns:rdf` 在 `rdf:RDF` 上、厂商命名空间在 `rdf:Description` 上(lucky0523 坑4);
ColorOS 用**累加法**定位视频,我们的形态(主图 EOI 后紧贴视频、`Item:Length`=视频字节数)
与倒推法恒一致。realme/OnePlus 与 OPPO 同一相册格式判定(https://github.com/21Z121Z1/XDRemux
将三者归同一 `oppo` 目标);「纯 Google MotionPhoto v1 标准+视频贴尾」形态在 ColorOS 14/16
真机被 oppo-live-photo-maker、lossless-motionphoto-mux、小红书保存链三方实证可识别。
**App 自身上传侧探测内核(motion_photo.dart `extractMotionXmp`)对「仅有 MotionPhoto、
无 MicroVideo」的 XMP 已兼容**(单标记 gcontainer 路径),产物自校验链无需扩格式。

## 3. 方案总览

```
runMotionPhotoDownload(motion_photo_save.dart,编排零结构变化):
  步骤 -1   xiaomi 分流(现状零改动:xiaomi→SDK 通道;非 xiaomi→null)
  步骤 -1.5 (新增)oplus 分流:defaultOplusComposer()
              manufacturer 归一 ≠ 'realme' → null(一切照旧 flm,其余品牌零影响)
              = 'realme' → (supported:true, generate: Dart 纯实现合成器)
  步骤 0-3  闸门/下载/解包/补抓(现状零改动)
  步骤 4    生成器选择链(原位改 1 行):
              xiaomi?.generate ?? oplus?.generate ?? generate ?? defaultMotionPhotoGenerator()
              realme 支路 = 纯 Dart 合成(新模块,绕开 flm):
                输出 = SOI → [原 JPEG 头段(剔除旧 XMP APP1)至 Exif APP1 止]
                     → (无 Exif 时)插入最小 Exif APP1(UserComment=oplus_8388608)
                     → 新 XMP APP1(纯 MotionPhoto 族+OpCamera,零 MicroVideo)
                     → 其余 JPEG 段(SOS+熵数据+EOI 原样)
                     → mp4 视频字节贴尾
              compute isolate 执行(根治 flm 缺陷1 ftyp 误命中/缺陷2 主线程阻塞——
              独立输入文件,截断点=输入文件边界,无需任何搜索)
  步骤 4b   自校验(现状零改动):xiaomiOracle=null(realme 支路)→ 仅三段字节校验
            (verifyMotionProductWithInputs 对纯 MotionPhoto XMP 已兼容)
  步骤 5-7  D1 收尾/成功清理/文案(现状零改动)
```

## 4. 组件拆分方案

### 4.1 可复用资产(直接复用,不新建)

| 资产 | 位置 | 用途 |
|---|---|---|
| `extractPresentationTimestampUs(File)` | motion_photo_xiaomi.dart:222(公开) | realme 产物时间戳:快路径 jpg 残留 XMP 取值,缺失兜 0(D3 同款语义) |
| `extractMotionXmp`/`minVideoBytes`/`xmpHeadWindow` | motion_photo.dart | 产物自校验 ① 的 XMP 解析内核(单 MotionPhoto 标记已兼容) |
| `verifyMotionProductWithInputs`/`guardFastPathInputs` | motion_photo_verify.dart | 编排自校验/快路径输入门(零改动) |
| `MotionPhotoGenerator` typedef 与注入缝 | motion_photo_save.dart:50-56 | realme 生成器即同签名闭包 |
| `XiaomiComposer` probe 模式 | motion_photo_xiaomi.dart:88-137 | `defaultOplusComposer` 逐条同构(平台门/device_info 门/归一/全兜 null) |
| `LivpService.baseNameOf`、`AppLog`、`Directory.systemTemp`+`<时间戳>_motion.jpg` 命名 | 既有 | 编排收尾共用 |

### 4.2 新建/修改文件清单

| 文件 | 动作 | 预估行数(≤300 硬顶) |
|---|---|---|
| `app/lib/services/motion_photo_oplus_format.dart` | 新建:纯格式层(XMP 模板/最小 Exif APP1/段遍历/合成内核) | ~200 |
| `app/lib/services/motion_photo_oplus.dart` | 新建:probe(`defaultOplusComposer`)+`composeOplusMotionPhotoFile`(compute 封装) | ~150 |
| `app/lib/services/motion_photo_save_gallery.dart` | 新建:补偿拆件(迁 `defaultEnsureGalleryPermission`/`defaultSaveMotionImage`,函数体零变化) | ~35 |
| `app/lib/services/motion_photo_save.dart` | 修改:步骤 -1.5 + 生成器链 1 行 + import 迁移(298→~290) | ~290 |
| `app/test/services/motion_photo_oplus_format_test.dart` | 新建(包 A) | ~260 |
| `app/test/services/motion_photo_oplus_test.dart` | 新建(包 A) | ~150 |
| `app/test/services/motion_photo_save_test.dart` | 增补(包 B) | +~90 |

**零改动清单(审查必查)**:`motion_photo_xiaomi.dart`/`motion_photo_capability.dart`/
`motion_photo_verify.dart`/`motion_photo_refetch.dart`/`motion_photo.dart`/`downloads.dart`/
`legacy_download.dart`/`media_save.dart`/`download_savers.dart`/`livp.dart`/上传侧全部/
iOS 全部/MainActivity.kt/AndroidManifest/gradle 全系/pubspec.yaml/后端/web。
(oplus 模块 import xiaomi 模块取时间戳助手属**只 import 不改本体**,依赖方向 oplus→xiaomi 单向,无环。)

## 5. 接口定义(契约,派发前定死,两端按此开发)

### 5.1 `motion_photo_oplus_format.dart`(纯函数层,零 IO,PC 可单测)

```dart
/// 最小 Exif APP1 段(完整段含 FF E1 长度字节):SOI 后无 Exif 时插入。
/// 结构 = FF E1 <len:2B> "Exif\0\0" + TIFF 大端(IFD0 单条目:tag 0x9286 UserComment,
/// type 7 UNDEFINED,count=22,值="ASCII\0\0\0"+"oplus_8388608\0");
/// 字节常量预构建(顶层 const,勿运行时拼);flashlab/motion-live-photo
/// exifHex.oppo 同构(小红书→ColorOS 真机实证形态)。
const List<int> kOplusMinimalExifApp1 = …;

/// realme 产物 XMP 字符串(变量用 String 插值,禁止动态拼接破坏字面布局):
///   GCamera:MotionPhoto="1" / MotionPhotoVersion="1" / MotionPhotoPresentationTimestampUs="{ts}"
///   OpCamera:MotionPhotoOwner="oplus" / MotionPhotoPrimaryPresentationTimestampUs="{ts}"
///   / OLivePhotoVersion="2" / VideoLength="{n}"
///   Container:Directory 元素形(child):[Primary image/jpeg Length="0" Padding="0",
///     MotionPhoto video/mp4 Length="{n}"]
///   布局铁律:xmlns:rdf 在 <rdf:RDF> 上;GCamera/OpCamera/Container/Item 四个 xmlns
///   在 <rdf:Description> 上;**全文不得出现 MicroVideo/MiCamera 字样**(根因 #1/#3)。
String buildOplusMotionXmp({required int videoLength, required int presentationTimestampUs});

/// 合成内核(纯字节,主 isolate 禁直调大数据;生产走 compute 封装):
/// 1. 断言 image 以 FF D8 开头、video[4..8]=='ftyp'、video.length >= 1024 → 违者 throw
///    (fail-safe→编排层 D1);
/// 2. 遍历 image 头部段(SOI 后逐段 FF En/FF FE,按 2 字节大端段长推进;
///    遇 FF DA(SOS) 即止,其后全部视为尾部块原样保留):段长非法/越界/截断 → throw;
/// 3. 标记全部 XMP APP1(payload 以 "http://ns.adobe.com/xap/1.0/\0" 开头)→ 从头部剔除
///    (**残留 MicroVideo 清理的落点:源 jpg 的旧 XMP 整段移除**);
/// 4. 找首个 Exif APP1(payload 以 "Exif\0\0" 开头):
///    有 → 产物 = SOI + [SOI 后各段至 Exif APP1 止(不含被剔除段)] + 新 XMP APP1 + 其余段(不含被剔除段)+ 尾部块 + video
///    无 → 产物 = SOI + kOplusMinimalExifApp1 + 新 XMP APP1 + [SOI 后全部段(不含被剔除段)] + 尾部块 + video
///    (新 XMP APP1 = FF E1 <len:2B> + "http://ns.adobe.com/xap/1.0/\0" + buildOplusMotionXmp 字节 + '\n')
/// 5. 产物 video 恒为最后 N 字节(Item:Length 语义与倒推法/累加法恒一致)。
Uint8List composeOplusMotionPhotoBytes({
  required List<int> image,
  required List<int> video,
  required int presentationTimestampUs,
});
```

### 5.2 `motion_photo_oplus.dart`(probe + 文件封装,注入缝同构 xiaomi)

```dart
/// 同构 XiaomiComposer(motion_photo_xiaomi.dart:44):realme 无需 SDK 探活,
/// 命中即 supported=true;generate 为 [composeOplusMotionPhotoFile] 适配闭包。
/// **generate 字段用结构性函数类型(MotionPhotoGenerator 的展开形),勿引用
/// motion_photo_save.dart 的 typedef——save→oplus 单向依赖,反向 import 成环
/// (xiaomi 模块同款钉子,2026-11-16 文档 §4.4)。**
typedef OplusComposer =
    Future<
      ({bool supported,
        Future<String> Function({required String imagePath, required String videoPath})? generate})
    >?
    Function();

/// probe(全兜 null=fail-safe「一切照旧 flm」;不缓存不记忆化,与 xiaomi 同款;
/// 非 Android 平台显式门;manufacturer 归一后 != 'realme' → null)。
Future<
  ({bool supported,
    Future<String> Function({required String imagePath, required String videoPath})? generate})
>?
defaultOplusComposer({
  bool? isAndroidPlatform,
  Future<Map<Object?, Object?>?>? fetchDeviceInfo,
});

/// generate 封装:系统临时目录生成 out 路径(钉后缀 `<时间戳>_motion.jpg`,
/// 同 xiaomi :149-161)→ compute isolate 内:读两文件 →
/// `extractPresentationTimestampUs(File(imagePath)) ?? 0`(复用 xiaomi 公开助手,
/// 读头 256KB,MotionPhoto 优先/MicroVideo 次之)→ composeOplusMotionPhotoBytes →
/// 写 outPath → 返回 outPath。**任何异常:静默删 out 半成品(幂等防孤儿)→
/// AppLog.error('motion', 'oplus 合成失败', e) → 抛带 oplus 前缀的 Exception**
/// (编排层既有 catch 文案「flm 合成异常」不改——xiaomi 周期先例,reason 前缀可分诊)。
Future<String> composeOplusMotionPhotoFile({
  required String imagePath,
  required String videoPath,
  required String outPath,
});
```

### 5.3 `motion_photo_save.dart` 接线(包 B)

```dart
import 'motion_photo_oplus.dart' show OplusComposer, defaultOplusComposer;

// runMotionPhotoDownload 增可选参:
//   OplusComposer? oplusComposer(缺省=生产 probe;测试注入桩)

// 步骤 -1.5(插在 xiaomi 分流语句之后):
final oplus = await (oplusComposer ?? defaultOplusComposer())();

// 生成器选择链(原位改,显式优先级 xiaomi > oplus > 注入 > flm):
final doGenerate =
    xiaomi?.generate ?? oplus?.generate ?? generate ?? defaultMotionPhotoGenerator();
```

自校验段零改动:`xiaomi?.generate != null` 为 false(realme 支路)→ xiaomiOracle=null →
仅跑 `verifyMotionProductWithInputs` 三段字节校验;失败→D1(reason 既有文案,无 T3 标记)。
补偿拆件:`defaultEnsureGalleryPermission`/`defaultSaveMotionImage`(现 :59-72)迁至
`motion_photo_save_gallery.dart`,**函数体逐字零变化**,save.dart 改 import
(迁前 grep 确认仅 motion_photo_save.dart 自身引用——已核实,2026-11-30)。

## 6. 数据库修改方案

不涉及。

## 7. 前端/后端改动点

不涉及(纯 App 客户端)。

## 8. 决策记录(用户已授权自行决策,模糊点自行拍板)

- **D1 机型门=仅 `manufacturer=='realme'`**:用户点名 realme;oppo/oneplus/vivo/iqoo
  继续走 flm(现状不变,不扩行为变化面)。格式层按 oplus/ColorOS 家族通用实现,
  后续扩机型=白名单判据加一项(one-line),不在本周期拍板。
- **D2 实现形态=纯 Dart 合成器(compute isolate),不用 flm、不动原生**:
  ① flm 的产物必然带着 MicroVideo+MiCamera+XMP 前置三处差量,改它=vendor fork,改动面更大;
  ② 独立输入文件的合成无需任何 ftyp 搜索,天然根治 flm 缺陷1(ftyp 误命中静默损坏);
  ③ compute isolate 根治 flm 缺陷2(主线程同步 IO);④ 纯函数层 PC 字节级单测,
  零平台通道零模拟器依赖。内存峰值≈image+video+输出≈2× 原件,150MB 闸门(现状)内
  与 flm 同暴露面,isolate 内分配失败=任务失败(fail-safe)。
- **D3 XMP 形态=纯 MotionPhoto 三件套 + OpCamera 五件套 + Container 目录,
  零 MicroVideo、零 MiCamera**:三源实证的最小充分形态;OpCamera 保留对齐 OPPO 原生
  文件(写了无害);时间戳取残留 XMP 优先、兜 0(D3 同款,0=可识别,播放精度列遗留)。
- **D4 最小 Exif APP1 仅在输入无 Exif 时插入,固定值 `UserComment=oplus_8388608\0`**
  (flashlab exifHex.oppo 同款,小红书→ColorOS 真机实证形态):输入已有 Exif 时**一字节不动**(保持相机元数据/方向语义,改动
  存量 Exif 风险大于收益);zzbd 路线(小红书文件 WinHex 分析)证明该形态 ColorOS 可过,
  lucky0523 路线证明无它也可过——取并集,无害。
- **D5 产物语义**:命名仍 `$base.jpg`、photo_manager `saveImageWithPath` 入相册、
  同名系统加后缀——与现状完全一致,**只换字节内容不换落盘语义**。
- **D6 失败方向**:probe 异常→null(照旧 flm);合成/校验任一失败→既有 D1 收尾
  (静图+视频+Downloads 原档)。D1 相比现状「误导性成功」严格更优,fail-safe 方向成立。
- **D7 probe 成本**:全部白名单机型每次 livp 下载多一次 `ms/device_info` 无状态往返
  (oplus probe 无法预判机型,必须先取 manufacturer;轻量 channel RPC,xiaomi 周期 §3-3
  同款接受,不缓存)。
- **D8 优先级 xiaomi > oplus**:manufacturer 互斥现实不可能双命中;链式顺序仅为
  显式文档化,防御未来白名单手误。

## 9. 测试功能点(逐条可验收)

1. **模板**:buildOplusMotionXmp 含 MotionPhoto 三件套+OpCamera 五件套+Container 目录
   (Item:Length=视频字节数);**全文无 `MicroVideo`、无 `MiCamera` 子串**;xmlns 布局
   (xmlns:rdf 在 rdf:RDF 行、四 xmlns 在 rdf:Description 行);XMP 总长 <64KB(APP1 上限)。
2. **最小 Exif APP1**:kOplusMinimalExifApp1 以 FF E1 开头、含 "Exif\0\0"、含
   "oplus_8388608\0"、段长字段自洽(bytes[2..4] 大端 == 段总长-2)。
3. **合成内核**(字节级 fixture):
   - 无 Exif 无 XMP 输入 → 产物=SOI+最小Exif+XMP+原段+SOS 尾块+video;videoStart==
     image.length+插入段总长;尾 32B/视频字节逐字节一致;**产物全文无 MicroVideo 子串**;
   - 有 Exif 输入 → XMP 紧随 Exif;原 Exif 字节原位保留;
   - 有旧 motion XMP(含 MicroVideo 残留)输入 → 该段被剔除、产物无 MicroVideo;
   - 有 ICC APP2 → 内容原样保留(位置在后段亦可);
   - 熵数据含 FF D9 假象 → 尾部块原样不动(header walk 不进 SOS 之后);
   - 阴例:非 SOI image / 非 ftyp video / video<1KB / 段长越界 → throw;
   - **内核互验**:产物头 256KB 喂 `extractMotionXmp` → gcontainer 命中、videoBytes==
     video.length;单标记(无 MicroVideo)形态可解析(App 自有内核兼容性锚)。
4. **probe 五分支**(注入缝,零平台通道):非 Android→null;device_info 异常→null;
   字段缺失→null;'REALME'/'Realme' 大小写归一命中→(true,generate 非空);
   'oppo'/'xiaomi'/'google'→null。
5. **generate 封装**:临时文件真读真写→返回 outPath 且文件存在;image 缺失→抛
   (oplus 前缀)且 out 无半成品残留;时间戳:残留 MotionPhoto 时间戳被采用、无残留兜 0。
6. **编排分流**(motion_photo_save_test 增补):realme 桩→oplus generate 被调、产物
   入相册、`实况图已存入相册` 文案不变;null 桩→flm 假件被调(**其余品牌回归锚**);
   oplus generate 抛→D1;oplus 产物字节校验不过→D1;xiaomi 与 oplus 同时注入→
   xiaomi 胜出、oplus 假件零调用;既有全部用例断言零漂移。
7. **全量门槛**:`flutter analyze` 0 + 全量 `flutter test` 绿(基线 1622,合并实测为准)。

## 10. 风险与遗留

- **R1 realme UI 7.0 真机行为未本地实证**:判定依据=三源真机实证(小红书链/两个开源工具
  在 ColorOS 14/16)+官方规范,覆盖同一相册代码系;残余不确定性只能发版后用户侧验证。
  兜底:失败一律 D1(绝不比现状差);若真机仍不识别,后路按序=①产物 exiftool 取证比对
  ②补 MPF APP2(Young-Spark muxer.py 字节模板)③UserComment 换真机原生值——小改不另起周期。
- **R2 快路径 Android 来源 jpg 若带 Ultra HDR GainMap(EOI 后第二图)**:本合成器与 flm
  同样整体保留(主图=输入全字节);Container 目录不列 GainMap 条目,严格累加法读取器
  理论可错位——unpacked 转码 jpg 无此形态、快路径安卓原拍罕见,列遗留观察项(与 flm
  现状同暴露,非回归)。
- **R3 播放时间戳精度**:残留 XMP 缺失时兜 0(iOS 来源 livp 恒此形态)——识别不受影响,
  起播帧精度列遗留(同小米 D3 口径)。
- **R4 compute isolate 内大分配失败**(150MB 档低端机):Error 非 Exception,
  VM 级失败=任务失败重试,不静默——与上传侧打包同暴露,已知取舍。
- **R5 周期验收 P2 遗留(2026-11-30 专职测试,48/0 对抗+格式独立复核,全部
  fail-safe 方向或生产不可达,不强修)**:① 头部区独立标记(RSTn/TEM/SOI 重现)
  静默跳过丢 2 字节(oplus_format.dart:153-156,仅畸形输入可达,产物仍为合法
  JPEG,与「全字节保留」注释相悖待后续统一为 throw);② 头部区 FF FF 填充字节
  (ITU-T.81 合法)被拒→D1(比 flm 多拒一类罕见合法输入);③ 非 Adobe 前缀
  XMP 携带 MicroVideo 漏剔(相机/合成产物恒带 marker,真实清理面完整);④
  image<32B 输入被既有自校验误拒(生产不可达);⑤ format_test 的 XMP APP1
  期望值与 lib 同式(半自证),后续触碰时换独立字节期望+补 IFD 条目断言。
- 回滚口径:整分支不合入即回滚,零数据/迁移面;两新模块+接线随分支同退,主线零残留。

## 11. 实施顺序(qdev 派发包切分)

1. **包 A**(格式层):motion_photo_oplus_format.dart + motion_photo_oplus.dart +
   两个新测试文件(§9-1~5);
2. **包 B**(编排接线):motion_photo_save.dart 步骤 -1.5+生成器链+补偿拆件
   (motion_photo_save_gallery.dart)+motion_photo_save_test.dart 增补(§9-6);
   依赖 §5 契约,与包 A 并行;
3. **PM 验收**:diff 逐文件对照、行数核查、analyze 0、全量测试亲跑;
4. **专职测试**:全方位+回归(§9-7 + 既有 motion/livp/downloads 族全量);
5. **收尾**:no-ff 合并 liuqi → release.mjs 发版 0.1.21+25 → changelog 记账 →
   push fork → worktree/分支清理。

## 12. 真机验收清单(交付后用户侧/tester)

1. realme GT6(realme UI 7.0)升级新版 App → 下载 livp → 相册出现**实况图**
   (实况标识+按压播放);Downloads 无冗余文件;
2. 产物取证(可选,pc 侧):`exiftool 产物.jpg` 应见 `Motion Photo=1`/
   `Container Directory`(MotionPhoto item Length=视频字节数)、**无 MicroVideo 族**;
3. 回归锚:非 realme 白名单机型(如小米 HyperOS/任一 oppo 机型)行为与升级前一致;
   华为/三星等白名单外机型仍 D1 双落盘。
