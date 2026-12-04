# vivo / iQOO 机型 livp 下载实况图兼容修复(2026-12-04)

> 范围约束:**仅 `manufacturer ∈ {'vivo', 'iqoo'}` 机型的下载合成产物形态变化**;其余品牌
> (`google`/`xiaomi`/`oppo`/`oneplus`/`realme`)与非 livp 下载路径行为零回归。
> **纯 App Dart 侧改动:零原生(Kotlin/Gradle/Manifest)、零 pubspec、零后端、零 web、零 iOS。**

## 1. 背景与根因

- 用户反馈:vivo X200 Pro mini(OriginOS 6)下载 `.livp` 实况图后,相册无法识别为实况图:
  1. **部分触发降级 D1**(相册保存独立静图+视频+`Download/浣花视界` 保留原 `.livp`),设备日志
     `msapp.log` 实锤在 `derivatives/.../livp.zip` 补抓合成后报 `降级 D1:合成产物自校验失败`;
  2. **部分仅存为静态图**(合成与自校验通过、写入单文件 `.jpg`,但 OriginOS 相册不认实况)。
- 根因定位:
  - vivo 此前未接入专用合成器,落入 `flutter_live_motion` 0.1.0(`flm`)缺省路径:
    1. 源 `.jpg` 携带非 motion XMP(如 iOS/Photoshop XMP,后端 `livp.zip` 对 `.jpg` 原字节透传)时,
       `flm` 只原位更新不写入 `GCamera:MotionPhoto`,或全图扫 `ftyp` 误截断,触发自校验失败 → 现象 1;
    2. `flm` 产物缺少 vivo OriginOS 单文件实况识别所需的两项硬性私有结构:
       - **XMP 缺失 `VCamera` 三件套**(`VMotionPhotoVersion="1"` / `VMotionPhotoSource="1"` /
         `VMediaKitVersion="1.0.0.5"`,缺任意一个 vivo 相册即当静图,参考 `lucky0523/lossless-motionphoto-mux` 坑 8);
       - **非 vivo 源 MP4 末尾缺少 92 字节顶层 `uuid vivoMediaExtInfo` box**(含空 JSON `{}` +
         `cameralbum!` + 28B 固定 ID `motionphoto00010000000000000` + magic),且 XMP `Item:Length`
         必须包含该 92 字节(参考 `LengxiQwQ/live-photo-box#11` iPhone 源→vivo X300 Ultra 实测)。
- 真机前置确认:vivo X200 Pro mini(OriginOS 6)原生相机拍摄实况图已落盘为单文件 `.jpg` 且相册可播放,
  适用单文件方案 A。

## 2. 方案实现

### 2.1 纯格式层(`app/lib/services/motion_photo_vivo_format.dart`)

- **`kVivoMediaExtInfoBox`(92B 常量)**:完整合法 ISO/IEC 14496-12 顶层 `uuid` box(`0000005c` +
  `uuid` + `vivoMediaExtInfo` + `vivo{}` + json_len=2 + `cameralbum!` + record_len=47 +
  `motionphoto00010000000000000` + `ffffffff` + `1b2a39485766758493a2b3`)。
- **`hasVivoMediaExtInfoBox(List<int> video)`**:按顶层 ISO-BMFF box 严格遍历(支持 32/64 位 box size
  与 `size==0` 至 EOF,不误扫 `mdat` 载荷),若输入 MP4 已含该 box(如 vivo 原拍快路径)则不重复追加。
- **`buildVivoMotionXmp`**:纯 Google MotionPhoto v1 三件套 + `VCamera` 三件套 + `Container:Directory`
  (Primary 与 MotionPhoto 均写 `Item:Padding="0"` 规避 exiftool ≤13.50 标量崩溃),**零 `MicroVideo*` /
  零 `MiCamera` / 零 `OpCamera`**,`xmlns:rdf` 留在 `<rdf:RDF>`、其余四个 `xmlns` 留在 `<rdf:Description>`。
- **`composeVivoMotionPhotoBytes`**:在 JPEG 头部段遍历(兼容 ITU-T.81 `FF FF` 填充字节,遇 `SOS`/`EOI`
  即止),整段剔除旧 Adobe XMP APP1(同时清掉非 motion XMP 与残留旧标记),原 Exif APP1 一字节不动,
  新 XMP 紧随 Exif(无 Exif 但有 JFIF APP0 时紧随 APP0,否则紧随 SOI),尾部紧贴最终 MP4(必要时追加 92B box)。

### 2.2 分流与文件封装(`app/lib/services/motion_photo_vivo.dart`)

- `defaultVivoComposer`:同构 `defaultOplusComposer`,非 Android / `ms/device_info` 异常或字段缺失 /
  `manufacturer.toLowerCase() ∉ {'vivo', 'iqoo'}` 返回 `null`(零影响其余品牌);命中返回
  `(supported: true, generate: ...)`。
- `composeVivoMotionPhotoFile`:在 `Isolate.run` 内完成读写与纯 Dart 合成(复用
  `extractPresentationTimestampUs`,缺失兜 0),彻底绕开 `flm`;任何异常先删半成品、记 ERROR 日志并抛
  `vivo 合成失败` 交编排层降级 D1。

### 2.3 自校验与编排接线

- **`motion_photo_verify.dart`**:
  - `verifyMotionPhotoProduct` / `verifyMotionProductWithInputs` 新增可选参数 `optionalVideoTail`:
    vivo 支路传入 `kVivoMediaExtInfoBox`,仅允许 `xmp.videoBytes == videoLength` 或
    `videoLength + 92`(后者额外逐字节核验产物尾 92B == `kVivoMediaExtInfoBox`),非 vivo 支路为 `null`
    行为完全不变;
  - 细化失败日志原因(`XMP 缺失`/`video 长度失配`/`video 附加尾块失配`/`video ftyp 头失配`/`image 尾段失配`),
    保留 `合成产物自校验失败(...)` 前缀向后兼容。
- **`motion_photo_save.dart`**:步骤 `-1.6` 接入 `vivoComposer`,显式优先级
  `xiaomi > oplus > vivo > 注入 > flm`,仅在 vivo 实际生效时把 `kVivoMediaExtInfoBox` 传给自校验。

## 3. 验证结果

- `flutter analyze`:0 issues
- 全量 `flutter test`:1743/1743 全部通过(新增 `motion_photo_vivo_format_test.dart`、
  `motion_photo_vivo_test.dart` 及 `motion_photo_save_test.dart` vivo 编排回归组)
- 上传侧 `probeMotionPhoto` 闭环互验通过(vivo 产物可无损拆回主图 + 含 `vivoMediaExtInfo` 的 MP4,二次下载不重复追加)。

## 4. 真机验收与降级边界

- **真机验收**:vivo X200 Pro mini(OriginOS 6)升级后下载 `.livp`(含 iOS 来源需补抓 `unpacked` 与安卓来源快路径)→
  相册直接展示带实况标识的动态照片且长按有声播放;不再出现因非 motion XMP / `ftyp` 误命中导致的降级 D1。
- **降级兜底**:任何合成/校验/入库异常均自动走既有 D1 降级通道(相册存静图+视频、`Download/浣花视界` 保留原 `.livp`),
  不阻断下载、不丢素材;若极老系统(如早期双文件 OriginOS)经实测不识别单文件,后续可按 `sdkInt` 收窄门控直接回落 D1。
