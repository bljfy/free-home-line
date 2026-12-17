# free-home-line 部署包

这份部署包把原仓库补成一条可执行流水线：

1. 用自己的 URnetwork 账号筛住宅出口；
2. 把出口写进私有线路配置；
3. 在 Render Free 部署 VLESS-over-WebSocket 中转入口；
4. 生成 FlClash/mihomo、sing-box 和 VLESS 链接；
5. 用验收脚本跑连通、出口和 25MB 测速；
6. 最后在手机上导入订阅实测。

## 先说清边界

- 本项目不提供 URnetwork 账号、住宅出口或现成订阅。用你自己的账号和设备。
- `deployment.json`、`relay-config.json`、订阅文件和 VLESS 链接都含凭据，只能放在 `deploy/private/`，权限 600，不能发到聊天或公开仓库。
- Render Free 会在 15 分钟无入站流量后休眠，唤醒约 1 分钟；工作区每月 750 实例小时、5GB 带宽。入口能用，但冷启动和带宽上限要算进预期。重度使用需要第二入口或自有机器加隧道。
- 住宅对端是志愿者宽带，会离线。系统承诺快速发现和恢复，不承诺永不断线。

## 1. 本地准备

```bash
bash setup.sh
cd relay-entry && npm ci --omit=dev && cd ..
python3 -m unittest discover -s tests -v
bash tests/e2e-relay.sh
```

端到端测试会在本机起一个模拟 TLS CONNECT 上游，用 sing-box 以 VLESS+WS 连中转入口，并验证错误 UUID 被拒绝。

## 2. 筛住宅出口（四国四线）

本部署定为菲律宾、日本、美国、新加坡各 1 条线。每条常驻出口对应一个 URnetwork 账号，四条线就是四个账号；多账号有连带封号风险，账号越多风险越高，先想清楚再开。不要把 API key、auth code、钱包种子发到聊天。

先生成四线骨架（已生成时重跑不会覆盖已有 UUID 和线路字段）：

```bash
python3 tools/plan_lines.py
```

然后为每条线从模板建凭据文件，分别填该线自己的 URnetwork 账号：

```bash
cp scripts/creds-template.json scripts/creds-ph.json
cp scripts/creds-template.json scripts/creds-jp.json
cp scripts/creds-template.json scripts/creds-us.json
cp scripts/creds-template.json scripts/creds-sg.json
chmod 600 scripts/creds-*.json
```

每条线按国家逐个筛选（以菲律宾为例，其余把 PH/ph 换成 JP/jp、US/us、SG/sg）：

```bash
FHL_COUNTRY=PH FHL_CREDS=scripts/creds-ph.json FHL_SUFFIX=-ph1 python3 scripts/screen.py setup
FHL_COUNTRY=PH FHL_CREDS=scripts/creds-ph.json FHL_SUFFIX=-ph1 python3 scripts/screen.py enum
FHL_COUNTRY=PH FHL_CREDS=scripts/creds-ph.json FHL_SUFFIX=-ph1 python3 scripts/screen.py screen
FHL_COUNTRY=PH FHL_CREDS=scripts/creds-ph.json FHL_SUFFIX=-ph1 python3 scripts/ippure_test.py
FHL_COUNTRY=PH FHL_CREDS=scripts/creds-ph.json FHL_SUFFIX=-ph1 python3 scripts/screen.py finalize
```

美国线按城市枚举，其余三国按国家级枚举。`finalize` 会做两轮稳定性复测、出口国家复核和 25MB 测速，并把 winner 写回对应 creds 文件。某国没有合格出口时如实停下，不降标准拿机房 IP 凑数；四条线可以分开上线，不必等齐。

## 3. 生成私有线路配置

四线骨架已经由 `tools/plan_lines.py` 生成到 `deploy/private/deployment.json`。编辑它：

- `relay_host`：部署后 Render 给你的 `*.onrender.com` 主机名，或你的自有域名；
- `ur_host`：winner 的完整 UR 边缘主机名，通常是 `<auth_token小写>.<proxy_host>`；
- `ur_port`：winner 的 `https_proxy_port`；
- `tier`：按四门结果填 `treasure` / `qualified` / `expanded` / `low`；
- `direct`：可选，填 winner 的 `auth_token`、`proxy_host`、`https_proxy_port` 后会同时生成直连家宽节点。

生成：

```bash
python3 tools/generate_subscription.py
```

输出在 `deploy/private/out/`：

- `relay-config.json`：给中转入口拉取的线路配置；
- `subscription.yaml`：FlClash/mihomo 订阅；
- `sing-box.json`：sing-box 客户端配置；
- `vless-links.txt`：逐条 VLESS 链接；
- `summary.json`：不含 UUID 和上游主机名的摘要。

订阅含三组：速度优先、账号优选、全部家宽。账号优选只放家宽线，末项是 `REJECT`；合格出口全挂时直接阻断，不回落机房或直连。

## 4. 给入口注入 relay-config.json

`relay-config.json` 含 UUID 和上游令牌主机名，视同凭据。Render 部署优先把整份 JSON 放进服务的 `CONFIG_JSON` 环境变量；它只存在于 Render 的服务设置里，不需要再公开托管一份配置。更新线路时改环境变量并重新部署即可。

入口也支持原来的远程模式：把 JSON 放到只有你能控制的 HTTPS 位置，设置 `CONFIG_URL`，需要时再设 `CONFIG_TOKEN`（入口以 `x-config-token` 发送）。远程模式每 5 分钟热更新，适合巡逻频繁换绑时用。

不要把真实 `relay-config.json` 提交到公开 GitHub，也不要用“知道链接就能看”的公开链接长期托管它。

## 5. 部署 Render 入口

仓库根目录已有 `render.yaml`。把这份代码推到你自己的 GitHub 仓库后，在 Render 新建 Blueprint，选择该仓库，并把 `deploy/private/out/relay-config.json` 的内容填进 `CONFIG_JSON`。

服务名默认 `notes-sync`，区域默认新加坡。部署完成后打开根路径应返回 200；把实际主机名写回 `deployment.json` 的 `relay_host`，重新生成订阅。

不用 Render 时，任意能跑 Node 22 或 Docker 的 PaaS 都行：

```bash
cd relay-entry
npm ci --omit=dev
CONFIG_URL=https://your-config.example/relay-config.json node index.js
```

或在仓库根目录：

```bash
CONFIG_URL=https://your-config.example/relay-config.json docker compose up --build -d
```

## 6. 验收

```bash
python3 tools/acceptance_check.py --speed
```

验收脚本会逐线启动临时 sing-box 客户端，跑三次 `generate_204`、查出口 IP 和 ip-api 定性，并做 25MB 下载测速。报告写到 `deploy/private/out/acceptance.json`。

实验室通过还不算交付。最后把 `subscription.yaml` 导入手机 FlClash，或把 VLESS 链接导入你的客户端，真实打开网页，并确认账号组出口是住宅 IP。

## 7. 巡逻

上线后再启用巡逻：

- 住宅巡逻：每 30 分钟跑 `scripts/health.py`。它会改绑定和配置，只应由定时任务调用；手动跑前先确认它会动哪条线。
- 入口保活：每 10 分钟轻探入口根路径，异常才跑 `tools/acceptance_check.py`。
- 额度哨兵：盯 Render 的 750 小时和 5GB 带宽；接近上限前准备第二入口。

巡逻报告至少要说清：哪条线、旧出口发生了什么、新出口 IP/城市/运营商、四门分数，以及新订阅是否已生成。
