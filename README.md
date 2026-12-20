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

采集方式：依次获取 10 个公开来源的原始网页、JSON 或文本，用 IPv4 正则提取候选地址，用 Python 标准 `ipaddress` 库验证并按 IPv4 去重，通过 `https://ipinfo.io/{ip}/country` 并发查询国家代码（失败写入 `XX`，不删除对应 IPv4），用临时文件原子替换正式文件并稳定排序。

本项目不解析域名、节点协议、订阅、UUID、Host、SNI 或路径，不执行测速、TCP、TLS、WebSocket 或代理连通性测试。

自动更新：工作流 `update-best-cf-ipv4.yml` 每 3 小时运行一次（cron `17 */3 * * *`，UTC），也支持手动执行；先跑单元测试，再采集和标注地址，验证格式、数量、固定端口、重复项及非公网地址，仅在 `best-cf-ipv4.txt` 内容变化时提交。

本地运行：

```text
python -m pip install -r requirements.txt
python -m unittest discover -s tests -p "test_*.py" -v
python scripts/best-cf-ipv4-collector.py
python scripts/validate_output.py best-cf-ipv4.txt --min-count 50
```

## 优选域名

自动维护的 Cloudflare 优选域名清单，供 edgetunnel 优选订阅汇聚使用。种子域名参考 LancelotRar/best-cf-domains，种子列表见 `domains.txt`。

每 3 小时检查 `domains.txt` 中的域名是否仍解析到 Cloudflare IP 段，失效自动剔除，输出 `best-cf-domain.txt`（格式：域名:443#优选 | 域名）。工作流为 `update.yml`（cron `23 */3 * * *`，UTC），也支持手动执行，脚本为 `scripts/check_domains.py`。

## 说明

两条工作流只申请 `contents: write`，不使用仓库 Secret，不部署 GitHub Pages、Cloudflare Pages 或 Worker。
