# 18+ 独立源预览与云端发布

本目录与老源的 `scripts/`、`sources/`、`output/`、定时任务和服务完全分离。当前接入标准 JSON/XML CMS，以及四个独立白名单的第一方 Spider：`51hub`（51短剧）、黄桃短剧、`91crdjai`（91短剧）和 `beer`（51吃瓜）；不包含自建榜单、网盘、直播、推荐后台或视频代理。包含自定义站时，配置的全局 `spider` 仅用于在配置加载阶段预载所有站点共用的 Jar，避免电视端冷启动重复刷新时把首次下载中断缓存成空 Spider；其他 CMS 的 JSON 仍不携带 `jar` 或 `ext`。

## 当前状态

- 站点 key 统一使用 `a18_`，最终配置最多 20 个站点。
- 所有当前策略均为 `local_preview`，不是正式人工复核结论。
- CMS 站点均为 `browse_locked`：`searchable=0`、`quickSearch=0`，只展示白名单分类；51hub、黄桃和 91短剧开启站内搜索，51吃瓜因属于混合内容站而保持 `searchable=0`、`quickSearch=0`。所有自定义站的列表和详情均执行强制排除词过滤。
- `51hub` 使用 `csp_TvSource51Hub`，黄桃短剧使用 `csp_TvSourceHuangTao`，91短剧使用 `csp_TvSource91Crd`，51吃瓜使用 `csp_TvSourceBeer`，四者共用版本化 Jar；包含它们的配置仅将全局 `spider` 用作同一 Jar 的冷启动预载，其他 CMS 不允许携带 `jar` 或 `ext`。
- 阿里云精简预览为 9 站：5 个阿里云可达 CMS、`51hub`、黄桃短剧、91短剧和 51吃瓜。91短剧原永久域名从阿里云直连会被重置，当前使用官方地址发布页中的云端可达镜像 `thu.elqpbtlo.cc`。
- 分类必须通过 ID/名称一致性、首页非空、总数阈值和播放字段检查。
- 命中未成年人暗示、偷拍、非自愿、乱伦、换脸、隐私泄露等强制排除词的分类，即使写入策略也会被拒绝。
- 探活和审计只保存分类、数量、延迟、播放字段数量及错误摘要，不保存片名、简介、搜索词或播放地址。
- 2026-12-17 实测：开发电脑直连这 11 个站全部失败，经本机代理访问全部成功；模拟器直连同样出现连接重置。因此本地预览默认通过电脑上的受限元数据转发访问上游，不让电视自行走代理。

同日从阿里云杭州 VPS 直连复测后，候选增加 `aliyun_access` 状态。默认构建按“阿里云可达 → 未复测 → 不可达”排序；同品牌多个域名优先保留可达的备用站，因此 LB 当前选择 `a18_lebozy5_com`。这只是机房接口可达性排序，不代表详情、图片或播放 CDN 已验证。

## 重新生成 CMS 配置

在 `tvsource/` 目录执行：

```bash
python3 adult/scripts/probe.py
python3 adult/scripts/audit.py
python3 adult/scripts/build.py --local-preview --relay-base-url http://192.168.1.23:8940
python3 adult/scripts/validate.py --local-relay adult/output/config.local.json
```

如果要生成只包含阿里云 VPS 已验证可达站点的独立精简配置：

```bash
python3 adult/scripts/build.py --local-preview --aliyun-only \
  --relay-base-url http://192.168.1.23:8940 \
  --output adult/output/config.aliyun.local.json
python3 adult/scripts/validate.py --local-relay adult/output/config.aliyun.local.json
```

精简配置不会覆盖完整预览配置。当前仅保留分类接口和抽样列表均通过的 5 站；候选状态变化后需重新从 VPS 复测，不能把历史结果当作长期可用性。

`192.168.1.23` 是当前开发电脑的局域网地址。换网络后需用实际 IP 替换；如果只在电脑浏览器测试，也可以使用 `http://127.0.0.1:8940`，但电视不能使用这个地址。

只复验个别站点时，可重复传入 `--key`：

```bash
python3 adult/scripts/audit.py --key a18_91md_me --key a18_shayuapi_com
```

## 构建和接入自定义 Spider

自定义站都不是批量采集入库，也不是自建榜单。TVBox 通过 Jar 中的 Spider 直接展示站点分类、列表、搜索、详情和选集；播放时先经固定路由取得临时播放地址，再由播放器直接请求 CDN。

当前只开放 `AI成人短剧`、`51原创`、`AI成人漫剧`、`AI魔改`，不开放 `AI换脸`。首页、分类、搜索结果、详情和相关数据均按排除词二次过滤，不读取相关推荐。

黄桃短剧开放 `AI短剧`、`AI漫剧`、`AI魔改`、`AI美女` 四个分类。它的播放接口与 51hub 不同：电视端仍请求固定的 `/huangtao/api/videos/<id>/play?ep=N`，本地或云端转发服务在内部以 POST `{}` 请求上游 `/api/videos/<id>/episodes/<N>/playback`，再把包含 `data.src` 的 JSON 返回给 Jar。视频流不经过转发服务。

91短剧开放 `成人短剧`、`成人漫剧`、`真人剧`、`成人视频` 四个分类，使用独立 `/crd91/` 固定路由。分类分页转换为上游 `/<分类>/page/N/`，搜索只保留这四个分类下的视频卡片并过滤小说；详情固定读取第 1 集播放页中的完整 `playInitialData`，因此长剧也能取得完整选集。播放协议与黄桃一致，转发层将 GET 播放请求转换为上游 POST `{}`。视频流同样不经过转发服务。

51吃瓜开放九个分类，顺序为 `AI成人短剧`、`51原创短剧`、`精品动漫`、`成人视频`、`51原创`、`骚男骚女`、`擦边撩骚`、`性爱技巧`、`每日大赛`，使用 Typecho 页面适配和独立 `/beer/` 固定路由，不开放学生校园、软萌甜妹、探花精选、网红黑料、伦理乱伦、瓜友点播等栏目，也不提供搜索。列表会核对卡片所属开放分类并过滤标题和栏目排除词；详情再次校验标题、文章栏目和可播放地址，不读取相关推荐。播放时由 Spider 重新读取详情中的签名 HLS 地址，视频流不经过转发服务。

Jar 源码位于 `adult/spider/`，修改后必须提升版本号并更新 `adult/sources/custom_sites.json`，避免设备继续缓存旧包：

```bash
./adult/scripts/build_51hub_jar.sh v5
```

仅生成自定义站订阅（`--custom-only` 当前会同时包含 51hub、黄桃、91短剧和 51吃瓜）：

```bash
python3 adult/scripts/build.py --local-preview --custom-only \
  --relay-base-url http://192.168.1.23:8940
python3 adult/scripts/validate.py --local-relay adult/output/config.51hub.local.json
```

生成 CMS 与自定义站的完整本地预览：

```bash
python3 adult/scripts/build.py --local-preview --include-custom \
  --relay-base-url http://192.168.1.23:8940 \
  --output adult/output/config.full.local.json
python3 adult/scripts/validate.py --local-relay \
  adult/output/config.full.local.json
```

自定义站点与 CMS 共用最多 20 站的上限。构建时会检查 Jar 文件存在、版本化路径、Spider 白名单、HTTPS 站点来源、分类排除词和生产复核状态。

### 源站换域名

四个自定义站的运行时上游域名、封面 CDN 白名单都以 `adult/sources/custom_sites.json` 为准；脚本中的当前域名只作为路由测试的默认参数。域名变化时：

1. 修改对应站点的 `site`；如果封面域名也变化，同步更新 `image_hosts`。
2. 重新生成并校验订阅配置，然后重启本地转发服务；云端需要重新发布，服务器才会安装新的 `custom_sites.json`。
3. 固定入口 `/hub51/`、`/huangtao/`、`/crd91/`、`/beer/` 和 Jar 类名不变，因此电视端订阅路径和站点配置不需要因为换域名而改动。

如果只紧急替换服务器上游，可以更新 `/opt/tvsource-adult/sources/custom_sites.json` 后重启 `tvsource-adult`，但仓库中的配置也必须同步，否则下次发布会恢复旧域名。

如果本机 DNS 无法解析公开接口，可按需设置 `TVSOURCE_DOH` 后重试，例如：

```bash
TVSOURCE_DOH=https://dns.alidns.com/resolve python3 adult/scripts/probe.py
```

## 启动预览服务

```bash
python3 adult/scripts/serve.py --host 0.0.0.0 --port 8940
```

服务启动后，CMS 配置中的 `/cms/a18_...` 请求由该服务访问上游。它只接受 `ac=list/detail/videolist`、已批准的 `t`、详情 `ids`、页码和小型过滤参数，拒绝 `wd` 等搜索参数；返回的 JSON/XML 还会按 `type_id` 或 XML `tid` 再过滤一次，首页推荐和按 ID 查询也不能带出白名单外分类。

`/hub51/`、`/huangtao/`、`/crd91/` 和 `/beer/` 只接受各自固定的分类、搜索、视频详情和播放接口路由，不代理任意 URL、图片或视频。上游网络需要本机代理时，可这样启动：

```bash
TVSOURCE_HUB51_PROXY=http://127.0.0.1:7890 \
  python3 adult/scripts/serve.py --host 0.0.0.0 --port 8940
```

转发只用于当前可信局域网内的本地验收，没有身份认证，不要将 8940 端口映射到公网。它只代理白名单 CDN 的封面，使用系统 `openssl` 按站点公开的图片解密流程还原 JPEG/PNG/GIF/WebP，并禁止图片请求跟随重定向；不代理任意图片、视频或播放流。如果播放域名在电视网络中也无法直连，仍可能出现详情正常但视频无法播放，需要另行验证播放线路。

本机配置地址：

```text
http://127.0.0.1:8940/config.local.json
```

同一局域网内的电视或影视仓使用电脑的局域网 IP，例如：

```text
http://192.168.1.23:8940/config.local.json
```

仅阿里云可达站点的精简版：

```text
http://192.168.1.23:8940/config.aliyun.local.json
```

51hub 单站诊断订阅（优先用这个定位自定义 Spider）：

```text
http://192.168.1.23:8940/config.51hub.local.json
```

包含 CMS 和 51hub 的完整订阅：

```text
http://192.168.1.23:8940/config.local.json
```

局域网 IP 可能随网络变化，可用系统网络设置或 `ipconfig getifaddr en1` 重新确认。电视和电脑必须处于同一网络，并允许系统防火墙接受 8940 端口连接。

## 阿里云云预览

云端预览对应 `config.cloud.local.json` 的 9 个站：5 个阿里云可达 CMS、`51hub`、黄桃短剧、91短剧和 51吃瓜，站点名称带 `[云端预览]`。

- CMS 的 API 仍是资源站 HTTPS 直连地址，不经过 VPS `/cms/` 转发；电视网络能否访问每个 CMS 上游仍需分别验收。
- 自定义站共用的版本化 Jar 和全局预载地址位于独立 `/jar/`；51hub 的元数据与封面仅通过固定 `/hub51/` 路由访问，黄桃通过 `/huangtao/`，91短剧通过 `/crd91/`，51吃瓜通过 `/beer/`。
- `/cms/` 未对公网开放；各自定义前缀都不接受任意 URL，不代理视频流，也不提供榜单、网盘或老源管理接口。
- `tvsource-adult.service` 以独立的 `tvsource-adult` 用户运行，仅监听 `127.0.0.1:8940`，由 Nginx 转发已启用的自定义前缀；服务已设置开机启动，但配置自动更新定时器尚未启用。

真实随机前缀只保存在服务器 `/etc/tvsource-adult/source_path`，不要写入 Git、文档或聊天记录。在 macOS 上可执行以下命令，把完整配置地址直接复制到剪贴板而不显示在终端：

```bash
ssh gagaprince 'p=$(cat /etc/tvsource-adult/source_path); printf "https://tv.gagaprince.top%s/tv" "$p"' | pbcopy
```

重新生成并发布云预览：

```bash
source_path="$(ssh gagaprince 'cat /etc/tvsource-adult/source_path')"
export TVSOURCE_JAR_BASE_URL="https://tv.gagaprince.top${source_path}"
export TVSOURCE_CUSTOM_RELAY_ORIGIN="https://tv.gagaprince.top${source_path}"
python3 adult/scripts/build.py --local-preview --aliyun-only \
  --include-custom \
  --preview-label 云端预览 \
  --output adult/output/config.cloud.local.json
python3 adult/scripts/validate.py adult/output/config.cloud.local.json
./adult/deploy/publish_cloud_preview.sh
unset TVSOURCE_JAR_BASE_URL TVSOURCE_CUSTOM_RELAY_ORIGIN source_path
```

必须设置 `TVSOURCE_CUSTOM_RELAY_ORIGIN`，构建器才会分别生成 `/hub51`、`/huangtao`、`/crd91` 和 `/beer`；如果误用旧的单一 `TVSOURCE_HUB51_BASE_URL`，站点可能共用同一个转发前缀。

发布脚本通过 SSH 标准输入上传文件，不需要 SFTP。它会安装并重启独立服务，先检查老配置，备份现有 Nginx 文件，再在现有 `tv.gagaprince.top` 的 443 server 中引入独立 location；`nginx -t` 或新入口检查失败时会恢复老 Nginx 文件并 reload。成功后还会比对老配置响应哈希，并验证新配置、Jar、配置中每个自定义站的分类和封面、App `/tv`、浏览器落地页、未列出路径及 `/cms/` 的 404。

云端应用目录为 `/opt/tvsource-adult/`，静态目录为 `/var/tvsource-adult/output/`，Nginx 片段为 `/etc/nginx/tvsource-adult/locations.conf`，老源备份位于 `/root/tvsource-rollback/<时间戳>/`。当前发布以 root 身份执行，仅用于人工触发的预览更新；正式自动更新应在人工复核完成后启用独立 systemd timer。

静态文件服务只暴露 `adult/output/`，不会暴露候选、策略、状态或老源文件；`/cms/` 只能访问候选文件中的站点。

## 本地验收重点

1. 配置能在影视仓中加载，站点名称带 `[本地预览]`。
2. 只出现策略中的分类，不出现完整站分类或老源榜单、网盘站点。
3. 分类翻页、详情、选集和实际视频播放正常。
4. 详情页的相关推荐没有明显越界内容；若越界，应把该站点从策略中移除。
5. CMS 的全局搜索和站点搜索保持关闭；不要只靠分类白名单开放 CMS 搜索。51hub、黄桃和 91短剧的搜索已经单独做关键词结果过滤，但仍需在 TV 端验证分页和边界词；51吃瓜始终关闭搜索。
6. CMS 首页“最近更新/推荐”可能比分类页内容少，这是转发层丢弃无分类或白名单外条目的正常结果；以具体分类页的内容为准。

播放字段存在只代表接口返回了剧集地址，不代表流媒体已经实际播放成功。

## 正式发布条件

`build.py` 不带 `--local-preview` 和 `--relay-base-url` 时生成直连 CMS 的 `adult/output/config.json`，并拒绝所有 `local_preview` 策略；只有已完成生产复核的自定义站点才会进入。每个站点必须先在 **VPS/正式运行网络**完成实际分类、分页、详情、相关推荐、搜索（如申请开启）和播放复核，不能沿用开发电脑代理下的结果。完成后再单独将：

```json
"review_status": "reviewed",
"reviewed_at": "YYYY-MM-DD"
```

更新为真实复核日期。复核有效期为 90 天；分类结构变化、审计不完整、探活失败或评分不足都会使站点退出配置。正式入口和定时发布仍按主方案独立配置，不能把 `config.local.json` 直接部署到公网。

## 测试

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s adult/tests -v
./adult/scripts/test_51hub_parser.sh
```

## 当前验收状态

2026-12-17 已在 Android TV 模拟器的本地和云端订阅中验证 51hub 的 Jar、配置加载、四个分类、首页列表、详情和选集；云端封面正常显示，第一集已实际播放且播放器持续为 `PLAYING`。公网安装检查也已验证配置、Jar、分类接口、封面解密和播放解析。

2026-12-18 黄桃短剧已通过真实上游和本地转发验证：分类首屏原始 22 条、过滤后 16 条、共 78 页；“剑道”搜索原始 11 条、可见 9 条；视频 `40289` 详情和 6 集正常；POST 播放解析返回临时 m3u8，封面代理返回真实 JPEG。模拟器已验证四个分类、列表、封面、详情、年份、类型和选集，并有作品首集实际播放。Java 共享解析回归中，51hub 分类、第二页、搜索、详情和播放也均通过。

同日已发布包含黄桃的 7 站云端预览，发布脚本确认旧源配置响应不变，两个自定义站的分类和封面校验通过；云端播放解析均返回有效临时 m3u8。本次也将 51hub 当前封面 CDN `pic.utukdp.cn` 加入白名单，云端封面校验改为读取 `custom_sites.json` 的图片域名列表。

2026-12-18 91短剧已通过真实上游和本地转发验证：短剧分类首屏 22 条且全部通过过滤，共 73 页；“总裁”搜索保留 15 条合规视频结果、共 12 页；普通短剧详情 3 集、真人长剧详情 80 集均完整识别；播放接口返回临时 m3u8，封面代理返回真实图片，非白名单分类路由返回 400。阿里云杭州 VPS 直连原永久域名出现连接重置，已改用官方镜像 `thu.elqpbtlo.cc`。包含 5 个 CMS 和 3 个自定义站的 8 站云预览已发布，公网分类、搜索、详情、播放解析和封面检查通过，老配置响应保持不变；TV 模拟器/真机验收仍待进行。

尚未逐项完成所有 CMS、所有剧集、四个自定义站 TV 内搜索和翻页边界、51hub 全部分页及真机播放验收；这些结果仍是预览验证，不代表正式人工复核、全量可用性或长期稳定性结论。

2026-12-19 完成 51吃瓜接入：新增 `csp_TvSourceBeer`、`/beer/` 固定路由和九类白名单，共用 Jar 升级至 v9。本机实测分类、分页、详情、封面与 HLS 播放清单通过；阿里云直连分类和详情均返回 200。该站搜索保持关闭，学生校园、软萌甜妹、探花、黑料、乱伦等排除栏目未开放；`网黄合集`、`瓜友点播` 因抽查以图文内容为主暂未加入。
