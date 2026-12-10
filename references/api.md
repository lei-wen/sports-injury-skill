# 接口与运行细节

## 接口

```text
POST https://api.17honghuoyun.com/api/feishu/BatchAddInjuryCustom
Content-Type: application/json
app-id: <MCN_API_APP_ID>
app-secret: <MCN_API_APP_SECRET>
```

请求体：

```json
{
  "data": [
    { "match_id2": 2728302, "...": "..." }
  ]
}
```

每条记录的字段见 [field-schema.md](field-schema.md)。脚本会自动包一层
`{"data": [...]}`；如果输入本身已是该结构，不会重复包裹。

## 推荐调用

```bash
# 校验，不请求接口，不需要凭据
python3 scripts/sync_injury.py --input record.json --dry-run

# 提交
python3 scripts/sync_injury.py --input record.json

# 机器可读输出
python3 scripts/sync_injury.py --input record.json --json
```

脚本只从环境读取凭据，不会把 `app-secret` 放进命令行参数。

## 手工 curl（排障用）

仅在脚本不可用时使用。下面的写法通过 stdin 传 curl 配置，避免密钥出现在
进程参数中；不要把 `-H "app-secret: $MCN_API_APP_SECRET"` 写进命令行。

```bash
set -euo pipefail
: "${MCN_API_APP_ID:?未配置 MCN_API_APP_ID}"
: "${MCN_API_APP_SECRET:?未配置 MCN_API_APP_SECRET}"

curl --fail-with-body --silent --show-error \
  --request POST 'https://api.17honghuoyun.com/api/feishu/BatchAddInjuryCustom' \
  --header 'Content-Type: application/json' \
  --data-binary @record.json \
  --config - <<EOF
header = "app-id: $MCN_API_APP_ID"
header = "app-secret: $MCN_API_APP_SECRET"
EOF
```

`record.json` 必须是完整的 `{"data": [...]}`。提交前仍需用脚本做字段校验；
手工 curl 绕过了所有检查和重复保护。

## 响应判定

飞书侧接口常见外层：

```json
{ "errcode": 0, "message": "success", "data": ... }
```

脚本按以下顺序判定：

1. HTTP 非 2xx：失败。
2. 有 `errcode` / `err_code` / `error_code`：值为 `0` 或 `200` 才算成功。
3. 否则有 `code`：值为 `0` 或 `200` 才算成功。
4. 否则有布尔 `success`：按该值。
5. 以上都没有但 HTTP 2xx：按成功处理，并标记“未校验”，提示人工核对。

若 `data` 是数组且元素带 `errcode` / `code` / `success`，脚本会统计逐条成功、
失败和未知数量；出现失败项时整体按失败处理。

已知错误码：

| 值 | 含义 | 建议 |
|---|---|---|
| `0` / `200` | 成功 | — |
| `10001` | 参数无效 | 检查必填字段、类型和取值 |
| `10002` | 认证失败 | 检查环境变量、应用状态和 IP 白名单 |
| 401 / 403 | 无权限 | 不要重试，检查凭据 |
| 429 | 限流 | 退避后重试，避免并发写入 |
| 5xx | 服务端错误 | 先确认是否已入库，再决定重发 |

响应结构若与上述不同，以实际返回为准，并把差异反馈给维护者；不要为了让
脚本“通过”而忽略业务错误。

## 超时与重试

- 默认超时 20 秒，可用 `--timeout` 调整。
- 默认不重试。写入接口没有幂等键；如果请求已到服务端但响应丢失，重试可能
  产生重复记录。只有确认首次请求未生效时才加 `--retries N`。
- 脚本在启用重试时会打印重复入库风险警告。

## 本地同步台账

默认路径：

```text
${XDG_STATE_HOME:-~/.local/state}/sports-injury-skill/submissions.jsonl
```

每成功提交一条记录写一行：

```json
{"ts":"2026-12-09T06:00:00+00:00","match_id2":2728302,"payload_sha256":"...","http_status":200,"errcode":0,"ok":true,"message":"success","skill_version":"1.0.0"}
```

- 提交前若发现同一 `match_id2` 已有 `ok:true` 记录，退出码 5，不发送请求。
- `--force` 跳过拦截；`--no-ledger` 完全关闭台账；`--ledger PATH` 指定路径。
- 台账只用于防误重发，不是后台状态的权威来源。台账不可写时脚本会警告并继续，
  此时需要人工确认后台是否已有记录。
- 更换服务器或清空状态目录后，防重保护会失效；批量导入前先评估。

## 网络与部署

- 只允许 HTTPS；HTTP 仅允许 `localhost` / `127.0.0.1` / `::1` 用于本地调试。
- 需要放通 `api.17honghuoyun.com:443`。服务端若启用 IP 白名单，把 Agent 的
  实际出口 IP 加入。
- 默认地址可用 `--base-url` 或 `INJURY_API_BASE_URL` 覆盖，但非 HTTPS 会被拒绝。
- 运行时要求 Python 3.8+，无第三方依赖。

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 校验通过（dry-run）或提交成功 |
| 1 | 输入 JSON 或字段校验失败，未发请求 |
| 2 | 凭据缺失、base URL 非法、参数非法 |
| 3 | 网络、HTTP 或业务失败 |
| 5 | 台账检测到重复，已阻止提交 |
