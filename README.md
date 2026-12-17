# tvsource

自用 TVBox 配置源。CMS 采用标准采集接口；Sopan 网盘搜索由自建适配服务提供，
玩偶哥哥搜索和详情由独立自研 Jar 在 TV 本地解析。夸克转存、授权和取链同样在 TV 本地完成，
不依赖第三方 Jar 或加密 JS。

- 点播：维护苹果 CMS 接口候选清单，定时验活、测速、打分，自动生成 `config.json`
- 分类：逐站审计分类内容，隐藏空壳、低内容量、购物及成人分类
- 网盘：接入 Sopan 与独立解析的玩偶哥哥，结果进入 TV 全局搜索；夸克支持 TV 内扫码、选集、本地转存和直连播放
- 封面：玩偶哥哥直接使用搜索页海报；Sopan 按片名、年份、季数匹配 CMS 海报，不确定时回退 PNG 图标
- 自制榜单：剧集、电影、热门、综艺、国漫、动漫、短剧与个人推荐；豆瓣近期热门定时采集并混合总榜，360 兜底，国漫和短剧由合格 CMS 分类补充；个人推荐支持后台 CRUD、启停和排序，点击卡片进入全网搜索
- 失效治理：明确失效的分享自动加入黑名单并在后续搜索过滤；点击到失效结果时自动尝试最多 6 个同标题备选；玩偶哥哥同页多链接先经夸克公开校验再选择；临时故障不误杀
- 直播：尚未部署，当前仅保留 `iptv-api` 与 `lives` 的后续接入设计
- 分发：阿里云 VPS + Nginx，按 User-Agent 分流（App 返回 JSON，浏览器返回落地页）

## 当前状态

- [x] 调研与详细设计：[`docs/设计.md`](docs/设计.md)
- [x] CMS 候选首轮收集与实测：[`docs/CMS候选清单.md`](docs/CMS候选清单.md)（62 个接口、40 存活、31 个品牌）
- [x] 阶段 1：本地探针、搜索质量检测与配置生成（配置上限 30 站，实际以探针结果为准）
- [x] 分类治理：29 个站点完成有效分类审计并生成名称白名单；量子资源本轮未完整审计，保持原分类
- [x] 网盘搜索：Sopan 适配、相关性过滤、链接缓存与真实夸克详情链路验证
- [x] 本地服务：配置静态文件、`/pan/sopan`、`/pan/wogg`、榜单和后台共用 8931 端口
- [x] 夸克最小闭环：模拟器完成扫码、选集、IJK 播放、切集和拖动验证，重启后保持授权
- [x] 玩偶哥哥 TV 直连：v3 Jar 在模拟器完成搜索、海报、详情、多链接解析和夸克取链验证，VPS 不参与网页请求
- [x] 阶段 2：VPS 上线、独立用户、systemd 守护、HTTPS、UA 分流与每日两次验活更新
- [x] 自制榜单与运营后台：豆瓣热门榜、混合热门、国漫/短剧 CMS 补充、360 降级、海报代理、SQLite 个人推荐、登录后台、跨站搜索辅助、定时更新与每日备份；设计见 [`docs/自制榜单与运营后台设计.md`](docs/自制榜单与运营后台设计.md)
- [x] 定时自动化：CMS 每日两次验活、榜单每 6 小时更新、推荐数据库每日备份
- [ ] 阶段 3：直播源接入
- [ ] 阶段 4：备用镜像与异地容灾（定时自动化已完成）

## 设计文档

- [总体详细设计](docs/设计.md)
- [自制榜单与运营后台设计](docs/自制榜单与运营后台设计.md)
- [网盘播放与扫码授权方案](docs/网盘播放与扫码授权方案.md)
- [CMS 候选清单](docs/CMS候选清单.md)
- [上线运维](docs/上线运维.md)
- [18+ 独立源方案](docs/18plus独立源方案.md)
- [18+ 公开候选清单（首轮技术筛选）](docs/18plus候选清单.md)
- [18+ 独立源本地预览](adult/README.md)

## 设计约束

- CMS 使用 `type: 0/1`，不设置全局 Jar；只有夸克站点使用独立 `type: 3` 和站点级 Jar
- 夸克 Cookie/token 仅加密保存在当前 TV，不上传服务端；转存和播放取链均由 TV 直连网盘
- 自建服务提供配置和 Sopan 公开搜索；玩偶哥哥由 TV 直接访问公开网页，VPS 被 Cloudflare 拦截时不影响 TV 端搜索
- 不绕过 Cloudflare 或访问控制；TV 端遇到访问验证时明确提示切换网络，不做验证破解
- 不中转视频、不保存网盘凭据；夸克 Cookie/token 仅加密保存在当前 TV
- 明确失效的分享记录在 `data/pan_link_health.json`，默认屏蔽 7 天；可删除该文件重新复检
- 候选接口走域名白名单，探针禁止访问内网地址
- 源地址使用随机路径，不公开传播，仅个人设备使用

## 本地使用

```bash
# 1. 跑探针，产物写入 sources/vod_status.json
python3 scripts/probe_vod.py

# 立即重测搜索能力（默认每 7 天一次）
python3 scripts/probe_vod.py --force-search

# 2. 可选但建议：审计分类内容（全量入选站约 1 分钟，建议每周或手动运行）
python3 scripts/audit_categories.py

# 只审计指定站点（--key 可重复）
python3 scripts/audit_categories.py --key cms_app_bfzyapi_com

# 3. 按打分生成 output/config.json（同品牌只保留最高分站点，上限 30）
# base-url 必须是电视能访问到的本机地址；IP 变化后重新生成
TVSOURCE_BASE_URL="http://192.168.1.23:8931" \
python3 scripts/build_config.py

# 4. 单元测试（当前 72 项）
python3 -m unittest discover -s tests

# 5. 修改 TV 端 Jar 后重新构建（依赖本机 Android SDK 与 webhtv 编译产物）
./scripts/build_spider.sh

# 6. 玩偶哥哥 HTML 解析测试；也可传入真实搜索页和详情页路径
./scripts/test_spider_parser.sh
```

玩偶哥哥站点使用 `search_mode: "wogg"`，生成的站点扩展参数包含 `"mode":"wogg"`。
该模式不要配置 `TVSOURCE_DISABLED_PAN_KEYS=pan_wogg_quark`，因为线上服务不再请求玩偶哥哥；
若 TV 所在网络触发 Cloudflare 验证，Jar 会显示明确错误，而不是回退到被拦截的 VPS。

本地网络存在 DNS 污染时，用环境变量启用 DoH 解析兜底（默认关闭，VPS 正常网络不需要）：

```bash
TVSOURCE_DOH="https://dns.alidns.com/resolve" python3 scripts/probe_vod.py
```

海报与玩偶哥哥站点可用环境变量覆盖：

```bash
TVSOURCE_POSTER_API="https://www.huyaapi.com/api.php/provide/vod/" \
TVSOURCE_WOGG_BASE="https://www.wogg.net" \
python3 scripts/serve.py --host 0.0.0.0 --port 8931
```

电视/盒子局域网验证：

```bash
python3 scripts/serve.py --host 0.0.0.0 --port 8931
```

配置地址填 `http://<电脑局域网 IP>:8931/config.json`，当前局域网地址为
`http://192.168.1.23:8931/config.json`（示例，IP 变化时以本机当前地址为准）。`/pan/sopan` 是 Sopan 搜索接口，
`/pan/wogg` 是玩偶哥哥搜索接口，`/api/pan/resolve` 是公开分享解析接口，`/healthz`
是健康检查。榜单接口为 `/rank/cms`，健康检查为 `/rank/health`，运营后台为 `/admin/rank`；
豆瓣海报由 `/rank/poster` 代理。玩偶哥哥网页结构或域名变化时，本地 Python 调试链路只需调整
Python 适配器；TV 直连模式仍需按需更新 Jar；
电脑休眠、关机或 IP 变化后，电视将无法更新配置和使用网盘搜索；已打开的网盘详情和
已取得的播放地址不依赖该服务中转视频。

本地榜单默认写入 `data/rank.db` 与 `output/rank.json`。如需手动采集和发布：

```bash
python3 scripts/rank_updater.py
python3 scripts/rank_backup.py
```

后台密码和会话密钥通过 `TVSOURCE_ADMIN_PASSWORD_HASH`、`TVSOURCE_ADMIN_SESSION_SECRET`
配置；可用 `PYTHONPATH=scripts python3 -c 'import getpass, rank_store; print(rank_store.hash_password(getpass.getpass()))'`
生成密码哈希，不要把真实值写入 Git。
