# CMS 候选清单（首轮实测）

> 历史调研快照（2026-12-15）。当前入选状态、分类审计和搜索能力以
> `sources/vod_candidates.json`、`sources/vod_status.json` 及线上探针结果为准。

实测日期：2026-12-15
探测地点：开发机家庭宽带（非 VPS），结果用于首轮筛选，**VPS 部署后必须复测**，延迟绝对值会变化

## 1. 样本来源与方法

- 样本池：从开源聚合仓 `tvbox-sync-config` 的全部输出配置中提取 `type: 0/1` 的纯苹果 CMS 接口，按域名去重得 62 个
- 第一轮：`GET {api}?ac=list` 验活并校验分类结构，两轮请求取第二轮延迟
- 第二轮：`GET {api}?ac=detail&pg=1`（XML 源用 `ac=videolist`）校验首页真实返回影片
- 请求 UA：`Mozilla/5.0`；单站超时 10 秒
- 结果：**40 个存活且全部通过列表验证，22 个失败**

## 2. 品牌去重后的短名单（31 个品牌）

同一品牌常有多个备用域名（如非凡是 4 个、量子 3 个），只保留实测最快的一个；备用域名仍保留在 `sources/vod_candidates.json` 中作为故障切换，探针会持续测量。

### 第一梯队（延迟 < 800ms，建议作为主力）

| 品牌 | 类型 | 延迟 | 分类数 | 接口域名 |
|---|---|---|---|---|
| 光速资源 | 1 JSON | 321ms | 44 | api.guangsuapi.com |
| 非凡资源 | 1 JSON | 387ms | 31 | ffzy.tv |
| 天涯资源 | 1 JSON | 446ms | 39 | tyyszy.com |
| 暴风资源 | 1 JSON | 465ms | 48 | app.bfzyapi.com |
| 索尼资源 | 1 JSON | 479ms | 61 | suoniapi.com |
| 建安资源 | 1 JSON | 484ms | 21 | 154.219.117.232:9981（IP 直连，域名失效风险高） |
| 最大资源 | 1 JSON | 588ms | 59 | api.zuidapi.com |
| 闪电资源 | 1 JSON | 633ms | 59 | sdzyapi.com |
| 百度资源 | 1 JSON | 667ms | 54 | api.apibdzy.com |
| 樱花资源 | 1 JSON | 707ms | 33 | m3u8.apiyhzy.com |
| 极速资源 | 1 JSON | 722ms | 48 | jszyapi.com |
| 猫眼资源 | 1 JSON | 767ms | 53 | api.maoyanapi.top |
| 无尽资源 | 1 JSON | 791ms | 63 | api.wujinapi.com |

### 第二梯队（800ms～2s，作为内容补充）

| 品牌 | 类型 | 延迟 | 分类数 | 接口域名 |
|---|---|---|---|---|
| 量子资源 | 1 JSON | 876ms | 40 | lzizy1.com |
| iKun 资源 | 0 XML | 939ms | 20 | ikunzyapi.com（样本中唯一 XML 源） |
| 魔都动漫 | 1 JSON | 1006ms | 42 | caiji.moduapi.cc（动漫向） |
| 红牛资源 | 1 JSON | 1045ms | 44 | www.hongniuzy2.com |
| 虎牙资源 | 1 JSON | 1130ms | 44 | www.huyaapi.com |
| OK 资源 | 1 JSON | 1150ms | 59 | api.okzyw.net |
| 新浪资源 | 1 JSON | 1235ms | 48 | api.xinlangapi.com |
| 豪华资源 | 1 JSON | 1248ms | 48 | hhzyapi.com |
| U 酷资源 | 1 JSON | 1363ms | 30 | api.ukuapi88.com |
| 牛牛资源 | 1 JSON | 1491ms | 59 | api.niuniuzy.me |
| 丫丫资源 | 1 JSON | 1646ms | 59 | cj.yayazy.net |
| 速博资源 | 1 JSON | 1983ms | 44 | subocaiji.com |

### 第三梯队（>2s，保留观察，默认不入选）

| 品牌 | 延迟 | 分类数 | 接口域名 |
|---|---|---|---|
| 如意资源 | 2159ms | 39 | cj.rycjapi.com |
| 优质资源 | 2202ms | 62 | api.yyzy-tv.vip |
| 天堂资源 | 2681ms | 32 | caiji.dyttzyapi.com |
| 淘片采集 | 2897ms | 30 | taopianapi.com |
| 爱奇艺资源 | 3074ms | 43 | iqiyizyapi.com |
| 茅台资源 | 3632ms | 54 | caiji.maotaizy.cc |

## 3. 首轮失败的 22 个（保留候选，VPS 复测）

失败原因分布：SSL/连接中断 11、403 拒绝 4、超时 3、源站网关故障 3、401 需鉴权 1。

这些失败大概率是**本机网络路径问题而非源站死亡**（SSL 中断和 403 在国内资源站上常见于跨境/家宽线路），阿里云 VPS 上复测可能恢复。其中 401 的「明星 MV」属于需要鉴权的特殊接口，预期放弃。

完整失败明细与错误信息见 `sources/vod_candidates.json` 中 `enabled: false` 条目。

## 4. 观察与下一步

- 61 个 JSON 源、1 个 XML 源，苹果 CMS 的 `provide/vod` 协议高度统一，探针一套逻辑即可覆盖
- 分类数普遍 30～60，内容同质化严重，品牌间主要差异是线路码率和更新时效——这正是探针打分要持续测量的
- 建安资源是 IP 直连无域名，稳定性天然差一档，不建议 pinned
- 阶段 1 在 VPS 上跑正式探针后，以 VPS 实测数据重排本清单，目标保留 20～30 个入选站点
- 后续扩充候选的渠道：公开「苹果 CMS 采集接口大全」文章、其它开源配置中的 type 0/1 站点，按同样流程验活后入库
