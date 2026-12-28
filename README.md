# best-cf

个人自用的 Cloudflare 优选 IP 与优选域名清单，由 GitHub Actions 每 3 小时自动更新。

## Raw 链接

优选 IP（`best-cf-ipv4.txt`）：

```text
https://raw.githubusercontent.com/fnxa0524/best-cf/main/best-cf-ipv4.txt
```

优选域名（`best-cf-domain.txt`）：

```text
https://raw.githubusercontent.com/fnxa0524/best-cf/main/best-cf-domain.txt
```

## 优选 IP

基于 [LancelotRar/best-cf-ips](https://github.com/LancelotRar/best-cf-ips) 建立的个人自用迁移版本。

- 原作者：LancelotRar
- 参考提交：`2c43ab86b2403a9b60abb94ac0a72245ca8717e0`
- 本仓库不代表原作者官方版本，也不冒充原作者
- 地址数据来自公开第三方来源，各来源仍受其自身规则和使用条件约束，详细来源见 [THIRD_PARTY.md](THIRD_PARTY.md)

输出格式：

```text
bestips updated at#YYYY-MM-DD HH:MM
IPv4:443#国家代码
```

时间使用北京时间。每个 IPv4 只保留一次，端口统一为 443。

采集方式：依次获取 15 个公开来源（4 个老牌网站 + 7 个 `bestcf.pages.dev` 清单 + 4 个 GitHub 源，反代源保留在 `SOURCES` 中不动）的原始网页、JSON 或文本，用 IPv4 正则提取公网候选地址并去重，通过环境变量开关 **`OFFICIAL_ONLY`** 控制输出范围（默认 `true`）：

- **默认模式（`OFFICIAL_ONLY=true`，仅官方段）**：只对匹配 Cloudflare 官方 IPv4 CIDR（`https://www.cloudflare.com/ips-v4` + 内置兜底）的候选执行 TLS 443 `/cdn-cgi/trace` 测活（确认返回 `colo=`），**跳过反代测活与 `ipinfo.io` / `api.country.is` 地区查询**。官方配额 **28**（目标输出 **25–28 条**），沿用标注 `美国-官方-来源`，按来源轮询（独立老牌/GitHub 源优先于 `bestcf.pages.dev` 聚合源），同 `/24` 仅保留 1 条并顺位补位。
- **复原双桶模式（`OFFICIAL_ONLY=false`，官方 8 + 反代 20）**：恢复原有官方与反代双桶逻辑——官方段桶配额 **8**（标注 `美国-官方-来源`），反代地区桶配额 **20**（日本 5 / 新加坡 4 / 香港 4 / 韩国 3 / 台湾 2 / 美国 2，仅对存活反代 IP 并发查询国家，支持 `IPINFO_TOKEN`，`ipinfo.io` 失败/限流时降级 `api.country.is`，仍失败记 `XX` 并丢弃，标注 `地区-来源`），跨桶全局同 `/24` 仅保留 1 条。
- **如何关闭 / 复原**：
  - 本地运行：`OFFICIAL_ONLY=false python scripts/best-cf-ipv4-collector.py`
  - GitHub Actions 长期复原：在仓库 `Settings → Secrets and variables → Actions → Variables` 新增变量 `OFFICIAL_ONLY` 设为 `false`
  - GitHub Actions 单次触发：手动运行 `Update Best CF IPv4` 时将 `official_only` 输入设为 `false`

自动更新：两条工作流（`update-best-cf-ipv4.yml` cron `17 */3 * * *` 与 `update.yml` cron `23 */3 * * *`，均支持手动触发）共享同一个 `concurrency.group: best-cf-main-push`（`cancel-in-progress: false`），先 `git pull --rebase` 再推送，且无变更时不提交不推送。IPv4 流水线先跑单元测试，再采集测活，用 `validate_output.py --min-count 16` 校验格式、数量、固定端口、重复项及非公网地址。

本地运行：

```text
python -m pip install -r requirements.txt
python -m unittest discover -s tests -p "test_*.py" -v
python scripts/best-cf-ipv4-collector.py
python scripts/validate_output.py best-cf-ipv4.txt --min-count 16
```

## 优选域名

自动维护的 Cloudflare 优选域名清单，供 edgetunnel 优选订阅汇聚使用。候选池见 `domains-pool.txt`（约 370 条验证通过的 Cloudflare 前置域名；`domains.txt` 为原 18 条种子，保留备查）。

每 3 小时对候选池全量验证（解析落 Cloudflare 官方段或 HTTPS 带 cf-ray 头）并做 TLS 握手测速，输出 `best-cf-domain.txt`：**测速最快的 10 个**（命名带延迟，如 `优选-快1-42ms`）**+ 7 条固定保留线路**（seeck 三网/电信/移动/联通、icook.hk、saas.sin.fan、nrtcfdns.zone.id，运营商优化线路不占测速名额，验证不过则不输出）。共约 17 条。测速在 GitHub Actions 机房进行，反映机房到 Cloudflare 边缘的延迟。工作流为 `update.yml`（cron `23 */3 * * *`，UTC），也支持手动执行，脚本为 `scripts/check_domains.py`。

## 说明

两条工作流只申请 `contents: write`，不使用仓库 Secret，不部署 GitHub Pages、Cloudflare Pages 或 Worker。
