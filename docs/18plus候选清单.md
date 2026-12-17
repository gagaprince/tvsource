# 18+ CMS 候选清单（公开接口首轮技术筛选）

日期：2026-12-17

状态：调研快照，**不是上线名单**

探测地点：开发机家庭宽带，尚未在 VPS 复测

## 1. 结论摘要

本轮从公开 TVBox 配置中提取标准 `type: 0/1` CMS 接口，按主机去重后抽检 143 个：

- 29 个通过 `ac=list` 分类结构校验，并在首页详情请求中返回条目和非空播放字段。
- 114 个未通过首轮列表校验，主要是 DNS 失败、超时、TLS/连接重置、跳转或 HTTP 错误。
- 29 个技术可用地址中，只有 5 个未检出普通影视分类信号；8 个仅有少量普通分类信号，可优先评估“关闭搜索、只允许复核分类”的浏览模式。
- 4 个 XML 接口能返回详情，但现有 JSON/XML 分类解析规则尚未正确读出分类名称，需要单独适配后复核。
- 11 个包含大量普通影视分类，其中多个就是老源已接入品牌；首版应排除，不能因为出现在成人向配置中就视为成人专用站。

即使接口技术可用，也仍需完成分类逐页复核、搜索验证、实际播放验证、来源合规与未成年人/偷拍/非自愿内容排查。**不得直接把本清单复制到发布配置。**

## 2. 采样与验证方法

1. 从公开配置提取 `type: 0/1` 且以 HTTP/HTTPS 开头的站点。
2. 规范化接口地址并按主机去重，每个主机优先选择 HTTPS、JSON 和 `provide/vod` 路径。
3. 第一次请求 `ac=list`，检查 JSON `class` 或 XML 分类结构；单站超时 6～8 秒，最多 4 并发。
4. 对通过列表校验的站点请求首页 `ac=detail&pg=1`；XML 使用 `ac=videolist&pg=1`。
5. 只记录 HTTP 状态、延迟、响应大小、分类数量、条目数量和播放字段数量，不保存影片标题、简介、海报、搜索词或播放地址。
6. 对分类名称只做普通影视、成人和购物类别的计数；Git 中仅保留少量用于准入复核的分类 ID、名称和数量快照，不保存完整成人分类、影片元数据或搜索词。

首轮失败分布：

| 类型 | 数量 |
|---|---:|
| DNS 解析失败 | 48 |
| 超时 | 17 |
| TLS 失败或连接重置 | 13 |
| 列表结构无法解析 | 10 |
| 3xx 未跟随 | 13 |
| 403/404/5xx 等 HTTP 错误 | 11 |
| 解析到受限地址并主动拦截 | 2 |

这些失败只代表本次开发机网络与请求路径下的结果。DNS 污染、机房线路和源站地区限制都可能改变结果，因此失败地址暂存为“待 VPS 复测”，不永久判死。

## 3. 优先复核候选

下表“详情通过”表示首页详情响应包含条目和非空播放字段，**不代表播放地址实际可播放**。延迟约为本次列表/详情请求的 0.5～2.8 秒，不能作为 VPS 打分依据。

### 3.1 未检出普通影视分类信号

| 主机 | 接口 | 协议 | 分类数 | 详情通过 | 初步处置 |
|---|---|---|---:|---|---|
| `91md.me` | `https://91md.me/api.php/provide/vod/` | JSON | 20 | 是，30 条 | 优先人工复核 |
| `ckzy.me` | `https://ckzy.me/api.php/provide/vod/` | JSON | 2 | 是，20 条 | 分类过少，评估内容量与稳定性 |
| `lbapi9.com` | `https://lbapi9.com/api.php/provide/vod/` | JSON | 17 | 是，20 条 | 优先人工复核 |
| `lebozy5.com` | `https://lebozy5.com/api.php/provide/vod/` | JSON | 17 | 是，20 条 | HTTPS 列表和详情均已复验 |
| `madouse.la` | `https://madouse.la/api.php/provide/vod/` | JSON | 8 | 是，30 条 | 优先人工复核 |

“未检出普通影视分类信号”只表示没有命中本轮普通分类关键词，不等于已经证明全站均为成人内容。

### 3.2 少量普通分类信号，建议评估分类锁模式

这些站点有 1～2 个普通分类命中，可能是成人主导站，也可能是混合站。首版只有在逐分类复核后，才允许以 `searchable=0`、`quickSearch=0`、仅展示批准分类的方式接入。

| 主机 | 接口 | 协议 | 分类数 | 普通分类命中 | 详情通过 |
|---|---|---|---:|---:|---|
| `155api.com` | `https://155api.com/api.php/provide/vod/at/xml` | XML | 约 20 | 1 | 是，20 条 |
| `aosikazy.com` | `https://aosikazy.com/api.php/provide/vod/` | JSON | 28 | 1 | 是，50 条 |
| `apilj.com` | `https://apilj.com/api.php/provide/vod/at/json/` | JSON | 30 | 1 | 是，20 条；HTTPS 已复验 |
| `apiyutu.com` | `https://apiyutu.com/api.php/provide/vod/` | JSON | 25 | 1 | 是，10 条，其中 9 条检出播放字段 |
| `jkunzy.com` | `https://jkunzy.com/api.php/provide/vod/` | JSON | 25 | 1 | 是，20 条 |
| `naixxzy.com` | `https://naixxzy.com/api.php/provide/vod/` | JSON | 33 | 1 | 是，50 条 |
| `senlinzy2.com` | `https://senlinzy2.com/api.php/provide/vod/` | JSON | 42 | 2 | 是，20 条 |
| `shayuapi.com` | `https://shayuapi.com/api.php/provide/vod/` | JSON | 22 | 1 | 是，20 条 |

### 3.3 XML 分类解析待适配

以下接口首轮均检出约 20 个分类标记，详情也返回 20 条内容；但二次分类名称解析为空。完成 XML schema 适配和人工复核前，不得生成 `categories` 白名单。

| 主机 | 接口 | 协议 | 详情通过 |
|---|---|---|---|
| `www.gdlsp.com` | `https://www.gdlsp.com/api/xml.php` | XML | 是，20 条 |
| `www.kxgav.com` | `https://www.kxgav.com/api/xml.php` | XML | 是，20 条 |
| `www.msnii.com` | `https://www.msnii.com/api/xml.php` | XML | 是，20 条 |
| `www.xrbsp.com` | `https://www.xrbsp.com/api/xml.php` | XML | 是，20 条 |

### 3.4 暂缓

| 主机 | 接口 | 原因 |
|---|---|---|
| `www.jingpinx.com` | `https://www.jingpinx.com/api.php/provide/vod/` | 29 个分类中 5 个命中普通影视，需先确认是否仍适合分类锁模式 |

## 4. 首版建议排除的混合/普通影视站

以下地址虽然出现在成人向公开配置中，但分类结构显示大量普通影视内容，或与老源属于同品牌。首版不直接接入，避免搜索和推荐范围失控，也避免重复老源。

| 主机 | 接口 | 普通分类命中 |
|---|---|---:|
| `api.guangsuapi.com` | `https://api.guangsuapi.com/api.php/provide/vod/from/gsm3u8/` | 21 |
| `api.wujinapi.me` | `https://api.wujinapi.me/api.php/provide/vod/` | 26 |
| `api.zeqaht.com` | `https://api.zeqaht.com/api.php/provide/vod/` | 20 |
| `bdzy.tv` | `https://bdzy.tv/api.php/provide/vod/` | 26 |
| `cj.ffzyapi.com` | `http://cj.ffzyapi.com/api.php/provide/vod/` | 18 |
| `cj.lziapi.com` | `http://cj.lziapi.com/api.php/provide/vod/` | 22 |
| `hhzyapi.com` | `https://hhzyapi.com/api.php/provide/vod/` | 21 |
| `ikunzyapi.com` | `https://ikunzyapi.com/api.php/provide/vod/from/ikm3u8/at/json` | 20 |
| `suoniapi.com` | `https://suoniapi.com/api.php/provide/vod/` | 29 |
| `taopianapi.com` | `https://taopianapi.com/cjapi/mc/vod/json.html` | 30 |
| `www.hongniuzy2.com` | `https://www.hongniuzy2.com/api.php/provide/vod/` | 22 |

其中 `cj.ffzyapi.com`、`cj.lziapi.com` 本轮使用 HTTP；即使后续重新评估，也必须先验证 HTTPS，不应把明文接口作为首选。

## 5. 短剧 / AI 短剧专项

### 5.1 调研结论

- **存在短剧相关分类**：已检出“短剧、爽文短剧、反转爽剧、女频恋爱、擦边短剧、AI 短剧、AI 漫剧”等名称。
- **尚未发现已验证的独立 AI 成人短剧 CMS 采集站**。本轮发现的相关分类全部位于综合或混合影视站，尚不能证明存在稳定、公开、标准 `provide/vod` 接口的成人短剧专用资源站。
- **分类名不等于成人内容**。尤其是“擦边短剧”通常只能先按暧昧、软色情或普通短剧线索对待；“AI 短剧 / AI 漫剧”也可能只是 AI 生成的普通剧情或动漫内容，必须逐页人工抽查。
- 这些站点大多属于第 4 节的 B2 混合站。首版不会因为多出一个短剧栏目就放开整站搜索或分类；如要接入，只能在专项复核后重新判定为 A/B1，或走后续独立过滤网关。
- “传媒剧情”“剧情介绍”不能直接等同于短剧；`155api.com` 的“AI 换脸”也不是短剧分类。AI 换脸、深度合成内容还需额外核查肖像、授权和内容合规，不能仅凭分类名放行。

### 5.2 已检出相关分类的标准 CMS 线索

下表均来自本轮公开接口的 `ac=list` 分类响应。“数量”是当时接口返回的对应分类 `total` 快照，会随时间变化，不代表当前库存，也不代表其中内容均为 18+。

| 主机 | 相关分类（ID） | 数量快照 | 当前判断 |
|---|---|---:|---|
| `www.jingpinx.com` | AI 短剧（42） | 4209 | 分类首屏复核受网络重置影响，需先复验；站点有普通影视分类 |
| `api.guangsuapi.com` | 短剧（31）、反转爽剧（49）、擦边短剧（51）、AI 漫剧（52） | 擦边短剧 197 | B2 混合站，首版排除；可做短剧专项抽样 |
| `api.wujinapi.me` | 短剧（41）、女频恋爱（54）、反转爽剧（55）、擦边短剧（62）、漫剧（63） | 擦边短剧 124 | B2 混合站，首版排除；可做短剧专项抽样 |
| `www.hongniuzy2.com` | 短剧（30）、反转爽剧（48）、擦边短剧（50）、AI 漫剧（51） | 擦边短剧 197 | B2 混合站，首版排除；可做短剧专项抽样 |
| `suoniapi.com` | 爽文短剧（54）、女频恋爱（64）、反转爽剧（65）、擦边短剧（73）、漫剧（76） | 擦边短剧 115 | B2 混合站，首版排除；可做短剧专项抽样 |
| `hhzyapi.com` | 短剧（38）、反转爽剧（50）、擦边短剧（52）、AI 漫剧（53） | 擦边短剧 197 | B2 混合站，首版排除；可做短剧专项抽样 |
| `bdzy.tv` | ai 短剧（54）、女频恋爱（64）、反转爽剧（65） | AI 短剧 449 | B2 混合站，首版排除；需确认 AI 短剧实际内容 |
| `ikunzyapi.com` | 爽文短剧（45） | 未记录 | B2 混合站，首版排除 |
| `cj.ffzyapi.com` | 短剧（36） | 未记录 | B2 混合站；当前仅确认 HTTP，需先验证 HTTPS |
| `api.zeqaht.com` | 短剧（88） | 未记录 | B2 混合站，首版排除 |
| `cj.lziapi.com` | 短剧（46）、AI 漫剧（52） | AI 漫剧 18178 | AI 漫剧数量较大，更像综合/动漫栏目，不能视为成人短剧；需验证 HTTPS |

若短剧是新源的首发重点，建议只先抽取 `www.jingpinx.com`、`api.guangsuapi.com`、`api.wujinapi.me`、`www.hongniuzy2.com`、`suoniapi.com`、`hhzyapi.com` 和 `bdzy.tv` 的目标分类首屏及分页，不保存片名、简介和播放地址。只有确认内容范围、播放链路、关联推荐和搜索隔离均可控后，才进入站点准入流程。

App 下载页、短视频引流页、私域推广页以及需要专用 App、登录或付费的页面，未作为公开 CMS 候选；`huangguoaitv.com` 等未核实线索也未通过标准接口验证，不进入候选清单。

## 6. 阿里云 VPS 复测快照

2026-12-17 通过 `gagaprince` 阿里云服务器（Ubuntu 20.04，杭州公网出口）直连测试当前 12 个候选，显式不使用代理，并对失败项强制 IPv4 复测。以下只代表当时机房线路，不是长期可用性或实际视频播放结论。

| 站点 | 分类列表 | 首个白名单分类 | 列表耗时快照 | 结论 |
|---|---|---|---:|---|
| `a18_lebozy5_com` | 200，17 类 | 200，20 条 | 1.8s | VPS 可用；可优先替代不通的同品牌 `lbapi9` |
| `a18_155api_com` | 200，24 类 | 200，20 条 | 1.6s | VPS 可用 |
| `a18_aosikazy_com` | 200，28 类 | 200，50 条 | 1.3s | VPS 可用 |
| `a18_apiyutu_com` | 200，25 类 | 200，10 条 | 3.3s | VPS 可用 |
| `a18_jkunzy_com` | 200，25 类 | 200，20 条 | 3.6s | VPS 可用 |
| `a18_91md_me` | 连接重置 | 未继续 | 0.9s | IPv4 仍重置 |
| `a18_lbapi9_com` | 超时 / Network unreachable | 未继续 | 12.1s | IPv4 超时；同品牌 `lebozy5` 可用 |
| `a18_madouse_la` | 连接拒绝 / Network unreachable | 未继续 | 0.04s | IPv4 连接拒绝 |
| `a18_apilj_com` | 超时 / Network unreachable | 未继续 | 12.2s | IPv4 超时 |
| `a18_naixxzy_com` | 连接重置 | 未继续 | 0.4s | IPv4 仍重置 |
| `a18_senlinzy2_com` | 连接重置 | 未继续 | 0.7s | IPv4 仍重置 |
| `a18_shayuapi_com` | 连接重置 | 未继续 | 1.5s | IPv4 仍重置 |

结果：**5/12 的分类列表和抽样分类可从阿里云访问**。其中当前本地预览使用的 11 站里只有 4 站通过；`lebozy5` 是尚未进入当前发布选择的同品牌备用站。此次未测试详情完整链路、实际 m3u8/MP4、图片域名和播放 CDN，因此不能据此认定 5 站均可播放。

## 7. 下一步复核顺序

1. 对第 6 节 VPS 可用的 5 站进行多轮复测和实际播放验证；失败站不进入 VPS 直连发布配置。
2. 优先复核第 3.1、3.2 节共 13 个候选（12 个 JSON、1 个 XML），再处理第 3.3 节其余 4 个 XML 候选。
3. 逐分类请求第一页和足够数量的分页，人工确认内容范围、更新情况、总数和是否存在违法违规分类。
4. 对申请开启搜索的 A 类站执行真实关键词、无结果词和首页重复词测试；B 类分类锁站点首版强制关闭搜索。
5. 抽样验证详情、选集、播放地址和实际流媒体可用性；仅有 `vod_play_url` 字段不能视为播放成功。
6. 检查 HTTPS、证书、重定向、鉴权和地区限制；不绕过登录、付费、验证码、Cloudflare 或签名。
7. 按品牌去重并保留备用域名。最终发布站点数硬上限为 20，质量或合规不达标时可以少于 20，不为凑数放行。

## 8. 公开来源

候选发现使用了以下公开配置或其公开索引，接口可用性与配置维护者无关：

- [HyperCN/tvbox 的 18.json](https://github.com/HyperCN/tvbox/blob/main/18.json)：公开订阅索引。
- [13174771/tvboxlist 的 18+.json](https://github.com/13174771/tvboxlist/blob/main/18%2B.json)：首轮 75 个主机的主要来源。
- [abc99571875/tvboxqq 的 c18h/18h.json](https://github.com/abc99571875/tvboxqq/blob/master/c18h/18h.json)：第二轮来源之一。
- [Supprise0901/Fetch 的 adult18.json](https://github.com/Supprise0901/Fetch/blob/main/single_lines/adult18.json)：第二轮来源之一。
- [yrr1833/tvbox 的 adult-2.json](https://github.com/yrr1833/tvbox/blob/main/adult-2.json)：第二轮来源之一。

部分公开配置存在注释、非标准 JSON 或读取限制，未纳入自动提取；也未使用需要 Jar、私有协议、签名破解或付费鉴权的站点。
