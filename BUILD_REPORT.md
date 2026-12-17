# free-home-line 本地构建报告

日期：2026-12-17（Asia/Shanghai）

## 结论

本地可独立验证的部分已经做完并通过测试；真实住宅出口、公网中转和手机订阅还没有上线，因为它们需要项目所有者自己的 URnetwork 账号、部署账号和手机验收。

这不是一份现成可用的代理订阅。不要把本地模拟结果当成真实家宽出口已经交付。

## 已完成

- 下载并验证 sing-box 1.14.9。
- 安装 relay-entry 的 Node 依赖并生成 `package-lock.json`。
- 修复 `setup.sh` 在 GitHub API 无返回时无法解析 sing-box 版本的问题，并给脚本加执行权限。
- 修复筛选脚本的 API key 读取：`api_key` 与 `urn_key` 都能用。
- 补齐筛选门：ip-api 的 proxy 标记、IP2Location、IPPure、Scamalytics 都会参与判定；测量失败会标记为未验证，不会冒充已验证。
- 修复 IPPure 脚本的未定义变量问题，并让它把结果合并回筛选结果，供 finalize 排名和判定。
- 把 finalize 测速样本改回 25MB。
- 修复 `make_auto_best_yaml.py` 缺少 `sys` 导入、输出目录不存在的问题。
- 加固 relay-entry：远程线路配置必须走 HTTPS，本机 HTTP 只用于测试；校验线路 path、主机名和端口；修复预热连接的超时处理。
- Docker 构建改用 `npm ci`，根目录 Compose 改为本地构建，不再默认拉上游作者的镜像。
- 新增订阅生成器：输出 relay 配置、FlClash/mihomo YAML、sing-box JSON、VLESS 链接和脱敏摘要；账号组末项为 `REJECT`，不会回落机房或直连。
- 新增 Render Blueprint、部署说明和非破坏性验收脚本；Render 部署用 `CONFIG_JSON` 环境变量注入私有线路配置，不需要公开托管配置文件。

## 实测结果

- Python 单元测试：9 项通过。
- Node 语法检查：通过。
- 生成的 sing-box 配置：`sing-box check` 通过。
- 生成的 Clash/mihomo YAML：可解析，账号组为家宽线加 `REJECT`。
- 本地端到端测试：通过。链路为 sing-box 客户端 → VLESS+WebSocket → relay-entry → TLS CONNECT 模拟上游 → 本地目标站；错误 UUID 被拒绝；`CONFIG_URL` 与 `CONFIG_JSON` 两种配置模式都通过。
- Docker 镜像构建：未实测。本机没有 Docker、Podman、Buildah 或 nerdctl。Dockerfile 与 Compose 只做了静态解析。

## 仍未完成

1. 没有注册或登录 URnetwork，没有筛选、绑定真实住宅出口。
2. 没有把 relay 部署到公网 PaaS，没有真实 `relay_host` 和受控 HTTPS 线路配置地址。
3. 没有生成可导入手机的真实订阅，没有做手机端网页验收。
4. 没有启用 30 分钟住宅巡逻和 10 分钟入口保活；这些要在真实线路上线后由定时任务调用。

## 上线时需要所有者确认

- 目标国家和线路条数；每条常驻出口通常对应一个 URnetwork 账号。
- 是否已有 URnetwork 账号。不要在聊天里发送密码、API key、auth code 或钱包种子；登录和验证码由所有者在浏览器里完成。
- 入口部署方式：Render Free、自有机器加隧道，或其他 PaaS。Render Free 有休眠、每月 750 实例小时和 5GB 带宽限制。
- 手机客户端：FlClash、Shadowrocket、sing-box 或其他。
- 是否接受多账号和免费平台的封号、休眠、额度风险。

## 关键文件

- `deploy/README.md`：完整上线步骤。
- `tools/generate_subscription.py`：私有线路与订阅生成器。
- `tools/acceptance_check.py`：上线后验收脚本。
- `tests/e2e-relay.sh`：本地端到端测试。
- `render.yaml`：Render 部署蓝图。
