# cfnb 本地测速改造版（Minis）
上游：xinyitang3/cfnb（MIT，见 LICENSE）。改造：数据源换 best-cf 候选池 domains-pool.txt + best-cf-ipv4.txt；支持域名节点（原生只测 IP）；关 Cloudflare DNS 更新/微信通知/ipinfo 校准；输出 local-best.txt Top10。
Minis 运行：关 VPN 后 `sh run.sh`（令牌 export GH_TOKEN=... 后自动覆盖上传仓库 local-best.txt）。
