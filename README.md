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

采集方式：依次获取 15 个公开来源（4 个老牌网站 + 7 个 `bestcf.pages.dev` 清单 + 4 个 GitHub 源）的原始网页、JSON 或文本，用 IPv4 正则提取公网候选地址并去重，先通过 TLS 443 `/cdn-cgi/trace` 测活（确认返回 `colo=`），再按 **Cloudflare 官方段 / 第三方反代分桶** 筛选：

- **官方段桶（配额 8）**：匹配 Cloudflare 官方 IPv4 CIDR（`https://www.cloudflare.com/ips-v4` + 内置兜底），**不调用 `ipinfo.io`**，标注 `美国-官方-来源`。
- **反代地区桶（配额 20：日本 5 / 新加坡 4 / 香港 4 / 韩国 3 / 台湾 2 / 美国 2）**：仅对存活反代 IP 并发查询国家（`max_workers=8`，支持可选环境变量 `IPINFO_TOKEN`，`ipinfo.io` 失败/限流时降级 `api.country.is`，仍失败记 `XX` 并丢弃），标注 `地区-来源`。
- **来源均衡与去重**：各桶内按来源轮询（独立老牌/GitHub 源优先于 `bestcf.pages.dev` 聚合源），跨桶全局同 `/24` 仅保留 1 条并顺位补位。总输出精简在 **20–28 条**，临时文件原子替换正式文件。

自动更新：两条工作流（`update-best-cf-ipv4.yml` cron `17 */3 * * *` 与 `update.yml` cron `23 */3 * * *`，均支持手动触发）共享同一个 `concurrency.group: best-cf-main-push`（`cancel-in-progress: false`），先 `git pull --rebase` 再推送，且无变更时不提交不推送。IPv4 流水线先跑单元测试，再采集测活，用 `validate_output.py --min-count 16` 校验格式、数量、固定端口、重复项及非公网地址。

本地运行：

```text
python -m pip install -r requirements.txt
python -m unittest discover -s tests -p "test_*.py" -v
python scripts/best-cf-ipv4-collector.py
python scripts/validate_output.py best-cf-ipv4.txt --min-count 16
```

## 优选域名

自动维护的 Cloudflare 优选域名清单，供 edgetunnel 优选订阅汇聚使用。种子域名参考 LancelotRar/best-cf-domains，种子列表见 `domains.txt`。

每 3 小时检查 `domains.txt` 中的域名是否仍解析到 Cloudflare IP 段，失效自动剔除，输出 `best-cf-domain.txt`（格式：域名:443#优选 | 域名）。工作流为 `update.yml`（cron `23 */3 * * *`，UTC），也支持手动执行，脚本为 `scripts/check_domains.py`。

## 说明

两条工作流只申请 `contents: write`，不使用仓库 Secret，不部署 GitHub Pages、Cloudflare Pages 或 Worker。
