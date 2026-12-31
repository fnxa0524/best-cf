#!/bin/sh
# Minis 一键运行：关 VPN 后执行 sh run.sh
set -e
cd "$(dirname "$0")"
apk add --no-cache python3 py3-requests py3-aiohttp curl >/dev/null 2>&1 || pip install -q requests aiohttp || true
python3 main.py
# 输出改名对齐 EDT 格式 host:443#本地快N-速度
python3 - <<'PY'
import re
lines=[l.strip() for l in open('local-best.txt') if l.strip()]
out=[]
for i,l in enumerate(lines,1):
    hostport=l.split('#')[0]
    extra=l.split('#',1)[1] if '#' in l else ''
    m=re.search(r'([\d.]+)\s*Mbps\s*([\d.]+)\s*ms',extra)
    kind='IP' if re.fullmatch(r'[\d.]+',hostport.split(':')[0]) else '域名'
    name=f"优选{kind}{i}-{float(m.group(1)):.0f}Mbps-{float(m.group(2)):.0f}ms" if m else f"优选{kind}{i}"
    out.append(f"{hostport}#{name}")
open('local-best.txt','w').write("\n".join(out)+"\n")
print("\n".join(out))
PY
# 上传覆盖 best-cf 仓 local-best.txt（令牌从环境变量 GH_TOKEN 读，不写进文件）
if [ -n "$GH_TOKEN" ]; then
python3 - <<'PY'
import os, json, base64, urllib.request
tok=os.environ['GH_TOKEN']
api='https://api.github.com/repos/fnxa0524/best-cf/contents/local-best.txt'
h={'Authorization':f'Bearer {tok}','Accept':'application/vnd.github+json','User-Agent':'minis-cfnb'}
sha=None
try:
    with urllib.request.urlopen(urllib.request.Request(api,headers=h),timeout=20) as r:
        sha=json.load(r).get('sha')
except Exception:
    pass
body={'message':'local speedtest update (Minis)','content':base64.b64encode(open('local-best.txt','rb').read()).decode()}
if sha: body['sha']=sha
req=urllib.request.Request(api,data=json.dumps(body).encode(),headers=h,method='PUT')
with urllib.request.urlopen(req,timeout=30) as r:
    print('上传成功', r.status)
PY
else
echo "未设 GH_TOKEN，跳过上传。export GH_TOKEN=你的令牌 后重跑，或把 local-best.txt 发给 Tony。"
fi
