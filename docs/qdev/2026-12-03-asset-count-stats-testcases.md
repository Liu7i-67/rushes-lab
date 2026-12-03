# 测试用例:统计面板新增「文件数量统计」

- 日期:2026-12-03
- 需求依据:[2026-12-03-asset-count-stats.md](./2026-12-03-asset-count-stats.md)(**唯一需求依据**,重点 §2 功能点 / §5 接口 / §7 测试功能点 14 条;§8 决策 D1-D6 为口径仲裁)
- 分支/工作区:`feat/asset-count-stats`(worktree `E:\qbb\github_not_me\rushes-lab-feat-asset-count-stats`)
- 参考对齐:`material-storage/api/tests/test_upload_stats.py`(既有同构测试,造数与跑法)、`material-storage/web/src/pages/AdminUploadStatsPage.tsx`(参考页交互)
- 本文档是**用例编制**,不含产品代码改动;执行时点按需求 D6:合并 → 部署 dev 之后(dev 站点已能看到「文件数量统计」卡片才算部署到位)。

**用例统计:33 条 = 【容器 pytest】19 / 【dev API 实测】3 / 【web 手测】11(P0 21 / P1 12)。**

---

## 0. 执行说明

### 0.1 环境事实(hh2 dev)

| 项 | 值 |
| --- | --- |
| dev 站点(内网) | `http://192.168.110.221:8090`(外网 `http://47.108.196.211:8080` 同源等价) |
| SPA 基址 | `/ms-static/web`(根路径 `/` 302 跳过来);页面 URL = `http://192.168.110.221:8090/ms-static/web/admin/stats` 等 |
| API 基址 | dev 站点**同源** `/api/v1`(nginx 反代到 ms-api);本机直连或 `ssh hh2` 后打 `http://127.0.0.1:8090` 均可 |
| SSH | `ssh hh2`(msdev 身份);API 容器 `ms-api-dev`;DB 容器 `ms-db-dev`(PG:`psql -U msuser -d material_storage`) |
| 管理员账号 | `evan` / `Evan-hh2dev-1002!qz`(local/login;system admin + org admin,seed ID `EVAN_ID=3f1b659e-9ef1-4e65-aa03-4407ad7bcfc4`) |
| dev 身份模拟 | `X-User-Id: <user_id>` 请求头(仅 dev 生效;带有效 session cookie 时 **X-User-Id 不生效**——鉴权链 session → PAT → X-User-Id,session 优先,故纯 header 抽测时 curl **不要带** `-b`) |
| 登录限流 | `POST /api/v1/auth/local/login` 失败 5 次锁 15 分钟(per IP + per username)——**别拿错误密码试** |

### 0.2 三种执行方式

| 标记 | 含义 |
| --- | --- |
| 【容器 pytest】 | 包 A 已在 `api/tests/test_asset_stats.py` 自动化,专职测试只需在 dev 容器跑全量(命令序列见 §5.1),无需逐条手工执行;每条用例下注明其「自动化载体」函数 |
| 【dev API 实测】 | `ssh hh2` 用 curl 打真实 dev 服务(HTTP 栈 + nginx + 真实 cookie),命令可直接拷贝执行 |
| 【web 手测】 | 浏览器打开 dev 站点页面,按点击路径操作,DevTools 辅助观测 |

### 0.3 cookie 获取方式(dev API 实测通用前置,一次性执行)

```bash
# ① 登录取 cookie(成功响应 {"status":"ok",...} 并 Set-Cookie: ms_session=...)
ssh hh2 'curl -s -c /tmp/ms-cookie-evan.txt -X POST http://127.0.0.1:8090/api/v1/auth/local/login \
  -H "content-type: application/json" \
  --data-raw "{\"username\":\"evan\",\"password\":\"Evan-hh2dev-1002!qz\"}"'

# ② 验活:HTTP 200 且 JSON 含 "username":"evan"
ssh hh2 'curl -s -b /tmp/ms-cookie-evan.txt http://127.0.0.1:8090/api/v1/auth/me'
```

### 0.4 造数身份 API(dev API 实测 / web 手测共用)

- 建用户:`POST /api/v1/admin/directory/users` `{"username":"<小写字母数字._->","name":"..."}` → 响应含 `id` 与 `temporary_password`(**只回显一次**,先存);新建用户 `must_change_password=true`,首次登录被引导改密。
- 建组(三 flag 全量入参):`POST /api/v1/admin/directory/groups` `{"name":"...","can_view_stats":true,"can_view_usage_stats":false,"can_view_upload_stats":true}` → `id`。
- 入组:`POST /api/v1/admin/directory/groups/{gid}/members` `{"user_id":"<uid>"}`。
- 守门口径(需求 D1,两页共用):系统 admin 直通;org admin 200;`stats_viewer ∧ upload_stats_viewer` 200;仅父 / 仅子 / 无 flag 403。403 响应体 `detail` 固定为:`"upload stats viewer permission required(仅系统管理员或被授权「文件上传数量统计」的组成员可查看文件上传数量统计)"`(**≠** require_system_admin 的 `"system admin permission required(只有系统管理员可执行此操作)"`)。
- 测试用户/组命名统一带 `astats_` 前缀圈定;用户无删除 API(建后留存,组可删,成员关系级联清)。

### 0.5 通用通过标准

该用例预期结果逐条满足 + 浏览器 Console 无新增 error + 页面不白屏。凡标注「不发请求」的用例,操作前先清一次 DevTools Network 记录。

---

## 1. 后端用例(【容器 pytest】;TC-01 ~ TC-18、TC-29)

**跑法**:包 A 已交付 `api/tests/test_asset_stats.py`(镜像 `test_upload_stats.py` / `test_upload_stats_perms.py` 的 fixture 与 DB 直插造数手法,共 8 个用例函数),专职测试**在 dev 容器跑全量文件即可**(§5.1),不必逐名过滤。每条 TC 的「自动化载体」列标注其在 `test_asset_stats.py` 中的覆盖函数(一个函数覆盖多条 TC 属正常拆分)。

> ⚠ 前提:dev 库 OpenFGA store 已含 `stats_viewer / usage_stats_viewer / upload_stats_viewer` 三条 relation(2026-11-06 上传统计上线时已推,正常无需动作);若权限用例报 unknown relation,照 `test_upload_stats.py:12-14` 的 ⚠ 说明重推模型。测试自造数据在 finally 清理(purge 资产 → 删夹 → 项目软删),dev 库无残留。

**TC-01|admin 不传 project_ids:全部活性项目 rows(零填充)+ 老资产计入|P0**
- 对应:§7.1(与窗口版区分的核心断言)
- 前置:【容器 pytest】;EVAN 身份;DB 直插资产 `created_at=2020-01-01`(远早于上传统计默认近 30 天窗,天然区分窗口口径)。
- 步骤:`GET /api/v1/admin/stats/assets`(无 project_ids);对照用例:同批资产在 `GET /admin/stats/uploads?date_from=<近30天>&date_to=<今日>` 下不计。
- 期望:200;body.rows 含**全部活性项目**(含零资产项目,逐行四桶全 0 的零填充行)+ 自建项目行(老资产计入其计数);`summary = rows 逐列和`;同批资产在 uploads 窗口查询里对应行为 0/不现。
- 自动化载体:`test_asset_stats.py::test_current_inventory_includes_old_assets`。

**TC-02|软删资产不计;归档/软删项目不进 rows|P0**
- 对应:§7.2(需求 §2.3 口径)
- 前置:【容器 pytest】;自建项目×3(正常 / 将归档 / 将软删),各插 1 资产。
- 步骤:① 正常项目行计数 = 1;② 该资产 API 软删(`DELETE /assets/{id}`)→ 查询;③ restore → 查询;④ 归档项目(DB 置 `is_archived=true`)与软删项目(`DELETE /projects/{id}`)→ 无 project_ids 全量查询。
- 期望:① `total==1`;② 该行 `total==0`(行仍在,零填充);③ 恢复后重计 `total==1`;④ 归档/软删项目的行**不出现**(`rows` 中查无此 project_id),正常项目行仍在。
- 自动化载体:`test_asset_stats.py::test_soft_delete_and_project_liveness_excluded`。

**TC-03|project_ids 指定 id 过滤生效(多选交集)|P0**
- 对应:§7.3 第 1 分支
- 前置:【容器 pytest】;自建两项目各插资产(p1×2、p2×1)。
- 步骤:① 只传 `project_ids=<p1>`;② 传 `project_ids=<p1>,<p2>`。
- 期望:① rows 恰一行(p1),`total==2`,p2 不出现;② rows 恰两行,均含资产计数。
- 自动化载体:`test_asset_stats.py::test_project_ids_filter_silent_drop_and_422_bounds`(过滤/静默丢弃/422 边界合一函数)。

**TC-04|不可见/未知 id 静默丢弃(不 403 防探测)|P1**
- 对应:§7.3 第 2 分支
- 前置:【容器 pytest】;admin 视角传 `project_ids=<p1>,<随机不存在 UUID>`;非 admin 视角(仅 flag 组员)传完全不可见 / 归档 / 软删 / 未知 id 各一。
- 步骤:两个视角各发一次带上述 id 的 `GET /admin/stats/assets`。
- 期望:均 HTTP **200**(不 403);admin:结果与单选 p1 一致(未知 id 丢弃);非 admin:全部丢弃 → `rows == []`。
- 自动化载体:`test_project_ids_filter_silent_drop_and_422_bounds`(admin 未知 id)+ `test_folder_grant_supplement_row_and_silent_drop`(成员视角静默丢弃)。

**TC-05|project_ids 非法 UUID → 422|P0**
- 对应:§7.3 第 3 分支
- 前置:【容器 pytest】。
- 步骤:`GET /admin/stats/assets?project_ids=not-a-uuid`;再发混入形态 `?project_ids=<合法UUID>,garbage`。
- 期望:两次均 HTTP **422**。
- 自动化载体:`test_project_ids_filter_silent_drop_and_422_bounds`。

**TC-06|201 个 id → 422|P1**
- 对应:§7.3 第 4 分支
- 前置:【容器 pytest】。
- 步骤:`GET /admin/stats/assets?project_ids=<201 个逗号分隔的合法 UUID>`。
- 期望:HTTP **422**。
- 自动化载体:`test_project_ids_filter_silent_drop_and_422_bounds`(201>200 条目)。

**TC-07|恰 200 个 id 放行|P1**
- 对应:§7.3 第 5 分支(边界正例)
- 前置:【容器 pytest】。
- 步骤:`GET /admin/stats/assets?project_ids=<恰 200 个随机 UUID>`。
- 期望:HTTP **200**;未知 id 静默丢弃 → `rows == []`。
- 自动化载体:`test_project_ids_filter_silent_drop_and_422_bounds`(恰 200 放行条目)。

**TC-08|非 admin:仅 folder 级 grant 的不可见项目 → 补充行现形|P1**
- 对应:§7.4 第 1 分支(「有数即现」,不零填充)
- 前置:【容器 pytest】;组员仅持 stats∧upload flag,对某不可达项目的**一级夹**打 folder 级 explicit grant(`POST /folders/{fid}/grants {"user_id":uid,"level":"viewer"}`),夹内插 1 资产。
- 步骤:① 缺省全量查询;② 显式 `project_ids=<该项目>` 查询。
- 期望:① 该项目行**出现**且计数 1(补充行,项目本身在 `/projects` 不可见);② 200 且 rows 恰一行、计数 1(显式传 id 合法,不视为越权)。
- 自动化载体:`test_asset_stats.py::test_folder_grant_supplement_row_and_silent_drop`。

**TC-09|非 admin:public 项目非敏感夹计入 + 宇宙零填充|P1**
- 对应:§7.4 第 2 分支
- 前置:【容器 pytest】;组员身份;两个 public 项目(DB 置 `visibility='public'`),其一插 1 资产,另一为零资产。
- 步骤:`project_ids=<两项目>` 查询。
- 期望:200;有数项目行 `life_images==1`;零资产项目行**零填充全 0 行存在**(rows 恒为数组,非空集)。
- 自动化载体:`test_asset_stats.py::test_public_counted_and_sensitive_zero_leak`。

**TC-10|非 admin:sensitive 未受邀不计(零泄露)|P0**
- 对应:§7.4 第 3 分支
- 前置:【容器 pytest】;组员对某 private 项目有 viewer 授权;项目内普通夹插 1 图、sensitive 夹(未受邀)插 1 视频。
- 步骤:`project_ids=<该项目>` 查询(组员视角);admin 同参数正控查询。
- 期望:组员行:`life_images==1、life_videos==0、total==1`(sensitive 资产零泄露);admin 行:`total==2`(正控,证明夹具无假绿)。补正例:sensitive 夹**受邀**后组员行 `total==2`。
- 自动化载体:`test_asset_stats.py::test_public_counted_and_sensitive_zero_leak`(零泄露正反两分支)。

**TC-11|org admin(系统 admin 直通)→ 200|P0**
- 对应:§7.5 第 1 分支
- 前置:【容器 pytest】;EVAN(org admin / system admin)。
- 步骤:`GET /admin/stats/assets`(无参)。
- 期望:HTTP **200**;rows = 全部活性项目宇宙。
- 自动化载体:`test_asset_stats.py::test_permission_matrix_conjunction_gate`。

**TC-12|stats_viewer ∧ upload_stats_viewer → 200|P0**
- 对应:§7.5 第 2 分支(合取正例)
- 前置:【容器 pytest】;现建组 `(stats=true, usage=false, upload=true)` + 组员。
- 步骤:组员 `GET /admin/stats/assets`;同组员 `GET /admin/usage/stats`(跨模块)。
- 期望:前者 **200**;后者 **403**(子 flag 不互换)。
- 自动化载体:`test_permission_matrix_conjunction_gate`。

**TC-13|仅 stats_viewer(仅父无子)→ 403|P0**
- 对应:§7.5 第 3 分支(合取防「子开父关」反向:父开子关同样拦)
- 前置:【容器 pytest】;现建组 `(stats=true, usage=false, upload=false)` + 组员。
- 步骤:组员 `GET /admin/stats/assets`。
- 期望:HTTP **403**;`detail` 为 §0.4 的 upload stats 守门文案,且 ≠ require_system_admin 文案。
- 自动化载体:`test_permission_matrix_conjunction_gate`。

**TC-14|仅 upload_stats_viewer(仅子无父)→ 403|P0**
- 对应:§7.5 第 4 分支(合取核心性质,显式钉死)
- 前置:【容器 pytest】;现建组 `(stats=false, usage=false, upload=true)` + 组员。
- 步骤:组员 `GET /admin/stats/assets`。
- 期望:HTTP **403**(同 §0.4 文案)。
- 自动化载体:`test_permission_matrix_conjunction_gate`。

**TC-15|普通用户(无 flag)→ 403;未认证 → 401|P0**
- 对应:§7.5 第 5 分支 + §5 错误码
- 前置:【容器 pytest】;现建无 flag 组 + 组员。
- 步骤:① 组员 `GET /admin/stats/assets`;② 不带任何身份头发同请求。
- 期望:① **403**;② **401**。
- 自动化载体:`test_permission_matrix_conjunction_gate`(无 flag 403 + 未认证 401 分支)。

**TC-16|分类口径表驱动(livp/口播/生活视频/图片/其他)|P0**
- 对应:§7.6(需求 §2.8,D3 与上传统计完全一致)
- 前置:【容器 pytest】;自建项目 + 普通夹 + 名含「口播视频」的夹;DB 直插下列样本(`created_at` 任意历史日期——本端点无时间过滤)。
- 步骤与期望(`project_ids=<该项目>`,逐桶断言):

| 样本 | content_type | 期望桶 |
| --- | --- | --- |
| `memo.livp` | 空 | 生活图文 |
| `memo2.livp` | `video/mp4`(冲突 mime) | 生活图文(livp 置顶) |
| `口播视频_开场.mp4` | `video/mp4` | 口播视频(文件名命中) |
| `take3.mp4` 置于名含「口播视频」的夹 | `video/mp4` | 口播视频(当前位置 `folder.minio_prefix+filename` 命中) |
| `口播视频_封面.png` | `image/png` | 生活图文(关键词只作用于视频) |
| `a.mp4` | `video/mp4` | 生活视频 |
| `b.mov` | `application/octet-stream` | 生活视频(扩展名兜底) |
| `pic.png` | `image/png` | 生活图文 |
| `notes.txt` | `text/plain` | 其他 |
| `clip.ts` | 空 | 其他(`VIDEO_EXTS` 刻意不含 .ts) |
| `icon.svg` | `application/octet-stream` | 其他(`IMAGE_EXTS` 刻意不含 .svg) |
| `conflict.mp4` | `image/png`(冲突) | 生活视频(**恰落一桶**——桶互斥) |

  且该行 `total == 四桶之和 == 该行样本数`(恰等断言,桶互斥)。
- 自动化载体:`test_asset_stats.py::test_classification_matrix_table_driven`——上表前 7 行即 §7.6 点名样本(livp 空 mime / livp+video mime / 口播文件名 / 口播目录 / 普通 mp4 / png / txt,`total == 四桶之和 == 7`);`.ts`/`.svg`/冲突 mime 等边界样本由同口径的窗口版 `test_upload_stats.py::test_classification_matrix_table_driven` 持续钉死(两页共用同一 `_CATEGORY_CASE` 单点实现),「当前位置」语义由 `test_voice_over_follows_current_folder` 钉死。

**TC-17|恒等式:每行 total = 四桶之和;summary = rows 逐列求和|P0**
- 对应:§7.7(需求 §2.8/§2.9)
- 前置:【容器 pytest】;三个项目各插不同类别样本(如 3 图 / 2 图+2 视频+1 zip / 1 livp),外加一个零资产项目。
- 步骤:`project_ids=<四项目>` 查询,逐行、逐列断言。
- 期望:200;**每行** `total == life_images+voice_videos+life_videos+others`;`summary` 五列 == rows 对应列求和;零资产项目行全 0;`rows`/`summary` 键面固定(`project_id,project_code,project_name,life_images,voice_videos,life_videos,others,total` / 五列 totals)。
- 自动化载体:`test_asset_stats.py::test_identity_summary_and_sorting`(恒等式部分)+ 各用例内嵌桶互斥断言。

**TC-18|排序:total desc → project_name asc|P1**
- 对应:§7.8(需求 §2.9)
- 前置:【容器 pytest】;ASCII 项目名,计数 5/3/5 + 一个零计数项目。
- 步骤:`project_ids=<全部>` 查询后读 rows 序列。
- 期望:rows 顺序恰为 `(us-a,5)、(us-c,5)、(us-b,3)、(零填充项目,0)`(并列按名字典序;零行排最后)。
- 自动化载体:`test_identity_summary_and_sorting`(排序部分)。

**TC-29|回归:GET /api/v1/admin/stats/uploads 行为不变(R1 = §7.14)|P0**
- 对应:§7.14 + 补充维度 R1
- 前置:【容器 pytest】;`stats()` 签名改动(from_dt/to_dt 转可选)后既有窗口版测试必须全绿。
- 步骤:在 dev 容器跑 `tests/test_upload_stats.py` + `tests/test_upload_stats_perms.py` 全量(命令见 §5.1;含带窗口参数的查询用例——窗口归一/422 族/分类/权限,数字口径与改动前一致)。
- 期望:两个文件**全部用例 PASS(0 failed)**;uploads 端点带 `date_from/date_to` 的用例计数断言逐字成立。
- 自动化载体:两文件即全部存量用例(零改动,`stats()` 新签名向下兼容的直接证据)。

---

## 2. dev API 实测用例(【dev API 实测】;TC-30、TC-32、TC-33)

前置:§0.3 cookie 已就绪(`/tmp/ms-cookie-evan.txt`)。所有命令 `ssh hh2` 后打 `http://127.0.0.1:8090`(nginx 同源 `/api/v1`)。

**TC-30|回归:GET /api/v1/projects 正常(R2)|P0**
- 对应:补充维度 R2(API 面;stats() 改签名不波及既有路由)
- 步骤:
  ```bash
  ssh hh2 'curl -s -o /dev/null -w "%{http_code}\n" -b /tmp/ms-cookie-evan.txt \
    "http://127.0.0.1:8090/api/v1/projects?limit=5"'
  ssh hh2 'curl -s -b /tmp/ms-cookie-evan.txt "http://127.0.0.1:8090/api/v1/projects?limit=1" | head -c 200; echo'
  ```
- 期望:第一条输出 **200**;第二条为 JSON 数组(元素含 `id/code/name` 字段)——项目列表路由行为与改动前一致。

**TC-32|新端点无 project_ids 与 admin 全库口径 SQL 对账(R3)|P0**
- 对应:补充维度 R3
- 前置:TC-30 通过;对账两次查询间隔 < 1 分钟(dev 并发上传可能引起漂移,数字对不上先复跑一次排除时差)。
- 步骤:
  ① API 取 summary(同时抽一眼首行与排序):
  ```bash
  ssh hh2 'curl -s -b /tmp/ms-cookie-evan.txt "http://127.0.0.1:8090/api/v1/admin/stats/assets" > /tmp/astats-api.json; head -c 400 /tmp/astats-api.json; echo'
  ```
  ② 同库 SQL 对账(与后端 `_CATEGORY_CASE` 逐分支同序:livp → 视频∧口播 → 视频 → 图片 → 其他):
  ```bash
  ssh hh2 "docker exec -i ms-db-dev psql -U msuser -d material_storage" <<'SQL'
  SELECT CASE
      WHEN a.filename ~* '\.livp$' THEN 'life_images'
      WHEN (a.content_type LIKE 'video/%' OR a.filename ~* '\.(3gp|avi|m2ts|mkv|m4v|mov|mp4|mpeg|mpg|mts|webm|wmv)$')
           AND (a.filename ILIKE '%口播视频%' OR (f.minio_prefix || a.filename) ILIKE '%口播视频%') THEN 'voice_videos'
      WHEN a.content_type LIKE 'video/%' OR a.filename ~* '\.(3gp|avi|m2ts|mkv|m4v|mov|mp4|mpeg|mpg|mts|webm|wmv)$' THEN 'life_videos'
      WHEN (a.content_type LIKE 'image/%' AND a.content_type <> 'image/svg+xml')
           OR a.filename ~* '\.(bmp|gif|heic|heif|jpeg|jpg|png|tif|tiff|webp)$' THEN 'life_images'
      ELSE 'others'
    END AS bucket,
    count(*) AS cnt
  FROM assets a
  JOIN folders f ON f.id = a.folder_id
  JOIN projects p ON p.id = f.project_id
  WHERE a.deleted_at IS NULL AND p.is_archived = false AND p.deleted_at IS NULL
  GROUP BY 1 ORDER BY 1;
  SQL
  ```
- 期望(全部可判定):
  1. API HTTP 200;`summary` 恰含五键 `life_images/voice_videos/life_videos/others/total`;
  2. **`summary.total == 四桶 cnt 之和`**(SQL 侧)且 `summary` 四桶与 SQL 四桶**逐列相等**;
  3. 量级基线:prod 2026-12-03 调研实测全库活资产 **67,560**(image/video 合计参考值)——dev 数据独立,断言 dev total 与 dev SQL 一致即可;同一条 SQL 拿到 prod 容器(`ms-db`)跑可与 prod API 对出同量级(允许因数据增长偏离,断言的是量级与恒等式,不是精确相等)。
  4. rows 首元素为 total 最大的项目(total desc);`/tmp/astats-api.json` 完档备查。

**TC-33|三身份抽测:org admin 200 / 普通用户 403 / upload_stats_viewer 组员 200(R4)|P0**
- 对应:补充维度 R4(真实 HTTP 栈 + dev 通道;pytest 之外的活体冒烟)
- 步骤:
  ```bash
  # ① 造数:建组(父∧子 flag)+ 两个用户(响应含 id,先各存下)
  ssh hh2 'curl -s -b /tmp/ms-cookie-evan.txt -X POST http://127.0.0.1:8090/api/v1/admin/directory/groups \
    -H "content-type: application/json" \
    --data-raw "{\"name\":\"astats-r4-grp\",\"description\":\"R4 抽测,测完删\",\"can_view_stats\":true,\"can_view_usage_stats\":false,\"can_view_upload_stats\":true}"'
  ssh hh2 'curl -s -b /tmp/ms-cookie-evan.txt -X POST http://127.0.0.1:8090/api/v1/admin/directory/users \
    -H "content-type: application/json" --data-raw "{\"username\":\"astats_r4_ok\",\"name\":\"R4 授权组员\"}"'
  ssh hh2 'curl -s -b /tmp/ms-cookie-evan.txt -X POST http://127.0.0.1:8090/api/v1/admin/directory/users \
    -H "content-type: application/json" --data-raw "{\"username\":\"astats_r4_plain\",\"name\":\"R4 普通用户\"}"'
  # 把 astats_r4_ok 的 id 填入下一行(gid/uid 分别替换)
  ssh hh2 'curl -s -o /dev/null -w "%{http_code}\n" -b /tmp/ms-cookie-evan.txt -X POST \
    http://127.0.0.1:8090/api/v1/admin/directory/groups/<gid>/members \
    -H "content-type: application/json" --data-raw "{\"user_id\":\"<uid_ok>\"}"'   # 期望 201

  # ② 三抽(X-User-Id 纯 header 时不要带 cookie;session 会压过 header)
  ssh hh2 'curl -s -o /dev/null -w "%{http_code}\n" -H "X-User-Id: <uid_ok>" http://127.0.0.1:8090/api/v1/admin/stats/assets'
  ssh hh2 'curl -s -o /dev/null -w "%{http_code}\n" -H "X-User-Id: <uid_plain>" http://127.0.0.1:8090/api/v1/admin/stats/assets'
  ssh hh2 'curl -s -o /dev/null -w "%{http_code}\n" -b /tmp/ms-cookie-evan.txt http://127.0.0.1:8090/api/v1/admin/stats/assets'
  # 403 文案抽一眼(普通用户)
  ssh hh2 'curl -s -H "X-User-Id: <uid_plain>" http://127.0.0.1:8090/api/v1/admin/stats/assets; echo'

  # ③ 收尾:删组(成员关系级联清);用户无删除 API,astats_r4_* 前缀圈定不复用
  ssh hh2 'curl -s -o /dev/null -w "%{http_code}\n" -b /tmp/ms-cookie-evan.txt \
    -X DELETE http://127.0.0.1:8090/api/v1/admin/directory/groups/<gid>'
  ```
- 期望:组员 **200**;普通用户 **403** 且 detail = §0.4 文案;evan(org/system admin)**200**;删组 **200**。

---

## 3. web 手测用例(【web 手测】;TC-19 ~ TC-28、TC-31)

页面 URL(dev 站点,SPA basename `/ms-static/web`):

- 统计面板:`http://192.168.110.221:8090/ms-static/web/admin/stats`
- 新页(文件数量统计):`http://192.168.110.221:8090/ms-static/web/admin/asset-stats`
- 上传统计(回归):`http://192.168.110.221:8090/ms-static/web/admin/upload-stats`

web 手测账号(§0.4 现建;首登按引导改密,改密后密码测试自留):

- **U-admin**:evan(system admin);
- **U-flagged**:仅入 `astats-r4-grp` 型组(stats=true ∧ upload=true,usage=false)的组员(如 TC-33 的 astats_r4_ok,需真实登录则另建一个带密码的,如 `astats_web_flag`);
- **U-plain**:无任何组/flag 的普通用户(如 `astats_web_plain`)。
- 入组/改 flag 后**重新登录**再验页面(me 缓存)。

**TC-31|回归:三个统计页面均可正常打开(R2,兼 §7.14 web 面)|P0**
- 前置:U-admin 已登录。
- 步骤:依次直接打开上述三个 URL;在 /admin/upload-stats 保持默认近 30 天窗口点「查询」一次。
- 期望:三页均渲染出各自页标题(`统计面板` / `文件数量统计` / `文件上传数量统计`),无白屏、无 Console 新增 error;upload-stats 页出表且**首行为「全部项目汇总」**(改动前同款行为,窗口/日期件仍在);Network 无 4xx/5xx。

**TC-19|面板第三卡片按 upload flag 显隐:admin 三卡齐现|P0**
- 对应:§7.9(需求 §2.1;显隐 = `me.is_upload_stats_viewer ?? me.is_system_admin`)
- 前置:U-admin 打开 `/admin/stats`。
- 步骤:观察卡片列表顺序与文案,点击第三卡。
- 期望:三卡齐现且顺序为「使用统计 → 文件上传数量统计 → **文件数量统计**」;第三卡 icon 为 Files、描述含「当前文件数量」;**整卡可点**,点击后跳转 `/admin/asset-stats`(URL 与页标题「文件数量统计」一致)。

**TC-20|仅授 upload flag 的组员:卡片只现其应有的|P1**
- 对应:§7.9「只现其一」
- 前置:U-flagged(有 stats∧upload、无 usage flag)登录,打开 `/admin/stats`。
- 步骤:观察卡片集合。
- 期望:只见「文件上传数量统计」+「文件数量统计」两卡,**无「使用统计」卡**;两卡均可点进对应页面;无 Alert。

**TC-21|无 flag 用户直达面板:全无 → Alert|P1**
- 对应:§7.9「全无(Alert)」
- 前置:U-plain 登录。
- 步骤:地址栏直达 `/admin/stats`。
- 期望:无任何卡片;渲染 Alert:message=`无可用的统计模块,请联系管理员开通`,description=`统计面板按用户组授权,开通后此处将展示可用的统计模块。`;不白屏。

**TC-22|页面守卫:无 flag 直达 /admin/asset-stats → Alert|P0**
- 对应:§7.10 前半(需求 §2.6 双层守卫的 me 层)
- 前置:U-plain 已登录。
- 步骤:地址栏直达 `/admin/asset-stats`。
- 期望:不渲染查询表单;渲染 Alert:message=`只有获得授权的用户可以查看文件数量统计`,description=`如需查看各项目文件数量统计,请联系系统管理员开通。`;Network 面板对该页**未发出** `/admin/stats/assets` 请求(前端守卫先拦)。

**TC-23|后端 403 全局静默兜底|P1**
- 对应:§7.10 后半(双层守卫的后端兜底)
- 前置:U-flagged 已打开 `/admin/asset-stats`(此前查询过一次正常);管理员在另一会话把其所在组的 `can_view_upload_stats` PATCH 为 false(或把用户移出组);**不刷新**页面。
- 步骤:回旧页面直接点「查询」;DevTools Network 观察。
- 期望:`GET /api/v1/admin/stats/assets` 返回 **403**,响应 detail 为 §0.4 守门文案(≠ system admin 文案);页面不白屏、无未处理异常弹层(全局 queryCache 静默跳过 403,无多余 toast 轰炸;页面 error Alert 出现与否不判失败);用户重新登录后页面变为 TC-22 同款 Alert(守卫恢复)。

**TC-24|选 2 项目查询:单参数逗号串(禁 project_ids[]=)|P0**
- 对应:§7.11(需求 §5 契约;hook 内 `join(',')`)
- 前置:U-admin 打开 `/admin/asset-stats`;Network 面板清空。
- 步骤:项目多选下拉选 2 个项目 → 点「查询」→ Network 找到 `assets` 请求,右键 Copy as cURL 看 query 原文。
- 期望:请求恰为 `GET /api/v1/admin/stats/assets?project_ids=<idA>,<idB>`(**单参数**、逗号分隔,`%2C` 编码等价;**不得出现** `project_ids[]=` 或重复参数 `project_ids=..&project_ids=..`);响应 200,rows 恰含所选两项目两行,首行「全部项目汇总」的合计 = 两行合计之和;**无日期参数**(无 `date_from/date_to`)。

**TC-25|已选项目 >200:warning 拦截不发请求|P1**
- 对应:§7.12(需求 §2.5;与上传统计同款文案)
- 前置:dev 可选项目 >200(不足则先造数——**预计 1~2 分钟**):
  ```bash
  ssh hh2 'bash -s' <<'EOF'
  BASE=http://127.0.0.1:8090; CJ=/tmp/ms-cookie-evan.txt
  rm -f /tmp/astats-tc25-ids.txt
  for i in $(seq 1 201); do
    CODE="astats-tc25-$i"
    R=$(curl -s -b $CJ -X POST $BASE/api/v1/projects -H "content-type: application/json" \
      -d "{\"code\":\"$CODE\",\"name\":\"TC25 z$CODE\",\"minio_bucket\":\"ms-dev\",\"admin_user_id\":\"3f1b659e-9ef1-4e65-aa03-4407ad7bcfc4\"}")
    echo "$R" | grep -o "\"id\":\"[0-9a-f-]*\"" | head -1 >> /tmp/astats-tc25-ids.txt
  done
  wc -l /tmp/astats-tc25-ids.txt   # 期望 201
  EOF
  ```
  U-admin 打开 `/admin/asset-stats`,点开项目下拉并**保持展开**,在 Console 执行(antd 虚拟列表滚动连点;若该脚本在当前 antd 版本失效,降级判定见下):
  ```js
  (async () => {
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    let n = 0;
    for (let round = 0; round < 80 && n < 201; round++) {
      for (const o of [...document.querySelectorAll('.ant-select-item-option')]
           .filter(o => o.getAttribute('aria-selected') !== 'true')) {
        o.click(); if (++n >= 201) break;
      }
      const h = document.querySelector('.rc-virtual-list-holder');
      if (h) h.scrollTop += 200;
      await sleep(150);
    }
    console.log('已点选:', n);
  })();
  ```
- 步骤:选满 ≥201 个后点「查询」,观察 toast 与 Network。
- 期望:出现 `message.warning`,文案恰为 `已选项目 201 个,超出单次上限 200;查全部请清空选择,勿逐个手选`(数字随实际选择数);**Network 无新增** `/admin/stats/assets` 请求;Select placeholder 变为 `查全部请清空选择,勿逐个手选`。
- 收尾(软删造数项目):`ssh hh2 'for ID in $(grep -o "[0-9a-f-]\{36\}" /tmp/astats-tc25-ids.txt); do curl -s -o /dev/null -b /tmp/ms-cookie-evan.txt -X DELETE http://127.0.0.1:8090/api/v1/projects/$ID; done; rm -f /tmp/astats-tc25-ids.txt'`(逐条期望 200)。
- 降级判定(console 脚本失效时):后端 422 防线已由 TC-06 自动化钉死;本条改判「前端文案与 AdminUploadStatsPage 同款逐字一致(读 bundle 或对比两页行为)+ warning 分支不触发网络请求」。

**TC-26|汇总行置顶:首行「全部项目汇总」,数值 = 后端 summary|P0**
- 对应:§7.13 第 1 分支(需求 §2.2;参考页同款「置顶哨兵」形态)
- 前置:U-admin 打开 `/admin/asset-stats`(rows 必非空的 dev 库即满足)。
- 步骤:不选项目直接点「查询」;读表首行与任意 3 个项目行;与 TC-32 的 `/tmp/astats-api.json` summary 对照。
- 期望:首行恒为「全部项目汇总」(加粗浅底,项目列无编码副行),五列数值与 API `summary` **逐列相等**;抽验任意 3 行:各行 total = 该行四桶之和;抽验汇总 total = 其下各行 total 之和(行数多时用 TC-32 的 SQL/API 汇总口径替代人工全加);列头恰为 `项目/生活图文/口播视频/生活视频/其他/合计`,数字千分位渲染(如 `67,560` 形态)。

**TC-27|rows 为空仍显全 0 汇总|P1**
- 对应:§7.13 第 2 分支(rows==[] → 汇总全 0 仍置顶)
- 前置:U-flagged 登录(仅 flag、无任何项目授权);**前置核对**:dev 无 public 项目——`ssh hh2 "docker exec -i ms-db-dev psql -U msuser -d material_storage -c \"SELECT count(*) FROM projects WHERE visibility='public' AND is_archived=false AND deleted_at IS NULL;\""` 结果为 0(>0 时该用户宇宙含 public 项目,rows 非空,本条降级为「汇总 = rows 逐列和且无报错」)。
- 步骤:打开 `/admin/asset-stats`,不选项目点「查询」。
- 期望:200;表体空,空态文案 `暂无数据(无可访问的项目或当前库存为空)`;**首行仍为「全部项目汇总」且五列全为 0**;无报错 Alert。

**TC-28|未查询时空态引导文案 + 手动触发门|P1**
- 对应:§7.13 第 3 分支 + §2.5 D2(点「查询」才发请求)
- 前置:U-admin 打开 `/admin/asset-stats`;Network 清空。
- 步骤:① 观察未查询时的表体;② 在多选框里勾选/取消若干项目;③ 观察 Network;④ 点「查询」再观察。
- 期望:① 表体空态文案恰为 `选择筛选条件后点击「查询」`,且**无汇总行**(未发起过查询不渲染汇总);② ③ 勾选过程 Network **零请求**(无自动取数风暴);④ 点查询后恰发出 1 条请求。

---

## 4. 需求 §7 ↔ 用例映射与回归维度

| 需求 §7 条目 | 内容摘要 | 用例 ID |
| --- | --- | --- |
| §7.1 | admin 全量 rows + 老资产计入 | TC-01 |
| §7.2 | 软删不计;归档/软删项目不进 rows | TC-02 |
| §7.3 | project_ids 过滤/静默丢弃/非法 UUID 422/201→422/恰 200 放行 | TC-03 ~ TC-07 |
| §7.4 | folder grant 补充行 / public 非敏感计入 / sensitive 未受邀零泄露 | TC-08 ~ TC-10 |
| §7.5 | 权限矩阵(org admin 200 / 合取 200 / 仅父 403 / 仅子 403 / 普通 403) | TC-11 ~ TC-15(dev 活体抽测另见 TC-33) |
| §7.6 | 分类口径表驱动 | TC-16 |
| §7.7 | 恒等式 total=四桶和;summary=逐列和 | TC-17 |
| §7.8 | 排序 total desc → project_name asc | TC-18 |
| §7.9 | 面板第三卡显隐(齐现/只现其一/全无 Alert) | TC-19 ~ TC-21 |
| §7.10 | 页面守卫 Alert + 后端 403 兜底 | TC-22 ~ TC-23 |
| §7.11 | 单参数逗号串 | TC-24 |
| §7.12 | >200 warning 拦截 | TC-25 |
| §7.13 | 汇总置顶 / rows 空全 0 / 未查询空态 | TC-26 ~ TC-28 |
| §7.14 | 回归 upload-stats 不变 | TC-29(R1)+ TC-31(web 面) |

补充回归维度(超出 §7):

- **R1** uploads 端点在 `stats()` 签名改动后行为不变 → TC-29(`test_upload_stats.py` + `test_upload_stats_perms.py` 全绿即覆盖);
- **R2** `/api/v1/projects`、`/admin/stats` 面板、`/admin/upload-stats` 可正常打开 → TC-30(API)+ TC-31(web);
- **R3** 新端点无 project_ids 与 admin 全库 SQL 对账(total=四桶之和;prod 基线 67,560 量级参考)→ TC-32;
- **R4** 三身份活体抽测(org admin 200 / 普通 403 / 授权组员 200)→ TC-33。

---

## 5. 专职测试执行清单

### 5.1 容器 pytest 完整命令序列(dev 合并部署后执行;tests 目录 docker cp 进容器,先备份 rm 防嵌套,跑完恢复原状)

```bash
# 0) 本地打包 tests(Git Bash,worktree 内;包 A 的 test_asset_stats.py + 既有测试一起带上)
cd /e/qbb/github_not_me/rushes-lab-feat-asset-count-stats/material-storage/api
tar czf /tmp/ms-tests-astats.tgz tests

# 1) 推到 hh2(分片通道,防跳板隧道 ~800KB 断流)
bash /e/qbb/github_not_me/rushes-lab/.agents/skills/deploy-hh2/scripts/chunked-push.sh \
  /tmp/ms-tests-astats.tgz /tmp/ms-tests-astats.tgz

# 2) hh2 解压 + 容器内原 tests 备份(防 docker cp 嵌套成 /app/tests/tests)
ssh hh2 'rm -rf /tmp/ms-tests-x && mkdir -p /tmp/ms-tests-x && tar xzf /tmp/ms-tests-astats.tgz -C /tmp/ms-tests-x'
ssh hh2 'docker exec ms-api-dev sh -c "[ -d /app/tests ] && mv /app/tests /app/tests.bak-astats || true"'
ssh hh2 'docker cp /tmp/ms-tests-x/tests ms-api-dev:/app/tests'

# 3) 跑新增 + 同构回归面(必须全绿)
ssh hh2 'docker exec ms-api-dev sh -c "cd /app && python -m pytest \
  tests/test_asset_stats.py tests/test_upload_stats.py tests/test_upload_stats_perms.py \
  -v -o asyncio_mode=auto"'

# 3b)(可选)全量回归,覆盖 R1/R2 的全部既有面
ssh hh2 'docker exec ms-api-dev sh -c "cd /app && python -m pytest tests/ -q -o asyncio_mode=auto"'

# 4) 恢复原状(删拷入的 tests,还回原备份)并清理 /tmp
ssh hh2 'docker exec ms-api-dev sh -c "rm -rf /app/tests && [ -d /app/tests.bak-astats ] && mv /app/tests.bak-astats /app/tests || true"'
ssh hh2 'rm -rf /tmp/ms-tests-x /tmp/ms-tests-astats.tgz'
```

判据:第 3 步输出 `passed` 且 `failed=0`(R1 覆盖:uploads 两文件全绿 = `stats()` 签名改动行为不变);`3b` 若跑,基线全绿。异常排查:权限用例报 unknown relation → 重推 FGA 模型(见 §1 前提);造数 201/unique 冲突 → 复跑前确认收尾清理已执行(测试 finally 自清理,重跑幂等)。

### 5.2 web 手测清单(入口:dev 站点 `/admin/stats`)

1. 登录与账号准备:evan 登录;按 §0.4/TC-33 造 U-flagged / U-plain(首登改密),入组后重新登录。
2. 推荐执行顺序:
   - TC-31(三页可开,含 upload-stats 回归)→ TC-19(三卡齐现)→ TC-26(汇总置顶)→ TC-24(逗号串)→ TC-28(空态+手动触发门)→ TC-25(>200 拦截,含造数与收尾)→ TC-27(rows 空全 0,U-flagged)→ TC-20(只现其一)→ TC-22(无 flag Alert,U-plain)→ TC-23(403 兜底)→ TC-21(面板全无 Alert)。
3. dev API 实测穿插:TC-30 → TC-32(含 SQL 对账)→ TC-33(含造数/收尾)。
4. 通用观测:DevTools Network(过滤 `stats/assets`)+ Console(无新增 error);外网入口 `http://47.108.196.211:8080` 可整清单复抽一轮(同源行为一致)。
5. 结果留档:pytest 输出全文 + 每条 TC 的判定截图/记录;数字类断言引用 TC-32 的 `/tmp/astats-api.json` 与 SQL 输出。

---

## 6. 模糊点与执行注意(测试侧)

- **D6 时序**:合并部署 dev 之前本清单不可执行(dev 站点看不到「文件数量统计」卡即停,先催部署)。
- 函数名锚点:§1 各 TC 的「自动化载体」已按包 A 交付的 `tests/test_asset_stats.py` 实际函数名标注;专职测试执行单元是**文件级全量**(§5.1),不受后续命名微调影响。
- TC-32 漂移:API 与 SQL 两次读数之间若有真实上传,四桶可能差个位数——复跑一次仍不等再判失败(并附两侧原始输出)。
- TC-25 的 console 连点脚本依赖 antd 虚拟列表 DOM 结构(`.ant-select-item-option` / `.rc-virtual-list-holder`),antd 大版本升级可能失效;失效走降级判定,不阻塞其余用例。
- 登录限流:任何密码尝试失败 5 次会锁 15 分钟(IP + 用户名双维度),临时密码只回显一次,先落再登。
