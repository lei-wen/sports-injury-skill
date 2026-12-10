---
name: sports-injury-skill
description: >-
  校验并同步足球伤停解读信息到红火后台 BatchAddInjuryCustom 接口。用于
  AI 或产运人员已生成伤停解读后，把吸引力文案、主客队伤停人数与球员名单、
  攻防影响比例、伤停解读标题和正文整理成接口 JSON，做结构与文案一致性校验
  后自动入库。触发词：伤停同步、伤停入库、上传伤停解读、同步伤停信息、
  BatchAddInjuryCustom。仅当用户明确要求同步/入库/上传时调用；只生成或修改
  解读文案时不要调用接口。
license: Apache-2.0
metadata:
  author: lei-wen
  version: "1.2.2"
  display_name_zh: "伤停解读自动同步"
  compatibility: "Requires Python 3.8+, outbound HTTPS, and environment variables MCN_API_APP_ID / MCN_API_APP_SECRET."
---

# 伤停解读自动同步

把已经生成好的足球伤停解读整理成 `BatchAddInjuryCustom` 接口要求的 JSON，
本地校验通过后一次性批量入库。本 Skill 不负责生成解读内容，也不改写事实；
它负责字段映射、格式归一、一致性检查和提交。

## 适用边界

调用接口属于对外写操作，只有用户明确表达以下意图时才执行：

- “同步/入库/上传这条伤停解读”
- “把伤停信息写到后台”
- “调用 BatchAddInjuryCustom”

用户只是让你生成、润色或检查伤停文案时，**不要**提交。可以先生成 JSON 并
用 `--dry-run` 展示，等用户确认后再同步。

## 凭据

只从启动 Agent 的进程环境读取，不询问、不回显、不写入文件：

| 环境变量 | 请求头 |
|---|---|
| `MCN_API_APP_ID` | `app-id` |
| `MCN_API_APP_SECRET` | `app-secret` |

提交前可只检查是否存在：

```bash
test -n "$MCN_API_APP_ID" && echo 'MCN_API_APP_ID 已配置'
test -n "$MCN_API_APP_SECRET" && echo 'MCN_API_APP_SECRET 已配置'
```

缺少时告诉用户在本地进程环境配置，不要要求用户把密钥发到聊天里。不要把密钥
拼进命令行参数、JSON、示例或日志。脚本通过环境变量读取，并以 HTTP 头发送。

## 流程

### 1. 收集并整理字段

为每场比赛生成一个记录。输入可以是单条对象、记录数组，或
`{"data": [...]}`；接口要求的最终结构由脚本生成。

字段集合、键名、嵌套层级和顺序严格以
[assets/example-injury.json](assets/example-injury.json) 为准；不要新增、改名、合并
或遗漏字段，也不要改写成其他层级。主队与客队字段必须成对完整。

**顶层字段（16 个，按示例顺序）**

| # | 字段 | 类型 | 要求 |
|---|---|---|---|
| 1 | `match_id2` | int | 比赛 ID，正整数；不要用 `match_id` 替代 |
| 2 | `attract_text` | string | 一句话吸引力文案，不写无依据的结论 |
| 3 | `injury_title` | string | 标题，建议格式“主队VS客队伤停解读” |
| 4 | `injury_text` | string | 伤停解读正文，保留事实与段落 |
| 5 | `home_injury_text` | string | 主队伤停人数/情况，如“受伤5人”“受伤3人、出战成疑2人”“无伤停” |
| 6 | `home_attack_text` | string | 主队进攻端解读，需包含第 8 项对应百分比与原场均进球变化 |
| 7 | `home_defense_text` | string | 主队防守端解读，需包含第 9 项对应百分比与原场均失球变化 |
| 8 | `home_attack_data` | object | 主队进攻端影响比例，含 `goal`、`assist`、`shot`、`key_pass` |
| 9 | `home_defense_data` | object | 主队防守端影响比例，含 `intercept`、`clearance`、`tackle` |
| 10 | `home_player_injury` | array | 主队伤停球员列表，可为空数组；元素结构见下 |
| 11 | `away_injury_text` | string | 客队伤停人数/情况，如“受伤3人、出战成疑2人”“无伤停” |
| 12 | `away_attack_text` | string | 客队进攻端解读，需包含第 14 项对应百分比与原场均进球变化 |
| 13 | `away_defense_text` | string | 客队防守端解读，需包含第 15 项对应百分比与原场均失球变化 |
| 14 | `away_attack_data` | object | 客队进攻端影响比例，含 `goal`、`assist`、`shot`、`key_pass` |
| 15 | `away_defense_data` | object | 客队防守端影响比例，含 `intercept`、`clearance`、`tackle` |
| 16 | `away_player_injury` | array | 客队伤停球员列表，可为空数组；元素结构见下 |

**`home_attack_data` / `away_attack_data`（对象）**

| 键 | 类型 | 要求 |
|---|---|---|
| `goal` | string | 进球影响比例，0–100，最多两位小数，不带 `%` |
| `assist` | string | 助攻影响比例 |
| `shot` | string | 射门影响比例 |
| `key_pass` | string | 关键传球影响比例 |

**`home_defense_data` / `away_defense_data`（对象）**

| 键 | 类型 | 要求 |
|---|---|---|
| `intercept` | string | 拦截影响比例 |
| `clearance` | string | 解围影响比例 |
| `tackle` | string | 抢断影响比例 |

**`home_player_injury` / `away_player_injury`（数组元素对象）**

| 键 | 类型 | 要求 |
|---|---|---|
| `player_name` | string | 球员中文名，必填 |
| `match_stats` | string | 场次数据，格式“13场3球”“10场”“21场2球3助” |
| `position` | string | 中文位置：门将/后卫/中场/前锋/边锋等 |
| `status` | string | 受伤/出战成疑/停赛/禁赛/伤退/生病/缺席 |
| `impact` | string | 大/中/小 |
| `sort_val` | string | 排序值，如“10”；必填，数字字符串或数字，输出统一为字符串 |

提取规则：

- 比例必须是“伤员合计占全队的比例”，只填数字；不要填小数（0.191）或带 `%`。
- 文案里的比例必须与对应 `*_attack_data` / `*_defense_data` 一致；脚本会交叉
  检查，不一致会给出警告。
- `home_injury_text` 与 `home_player_injury` 必须成对，`away_injury_text` 与
  `away_player_injury` 必须成对；两边都不能省略 `away_injury_text`。
- `*_injury_text` 声明的各状态人数必须与对应球员名单一致。
- 球员按实际伤停情况逐人列出，不要合并；没有伤停就用空数组，并在概况里写“无伤停”。
- 每名球员都必须带 `sort_val`；按上游/AI 给出的排序值填写，缺失时先确认，不要自行编造。脚本会按 `sort_val` 数值升序排列球员名单后再提交。
- 所有数据必须来自已生成的解读或上游资讯。来源里没有的比例、身价、伤情，
  **不要推测**；缺字段时先向用户确认，或用 `--allow-partial` 明确降级。
- 默认要求完整字段。只有补录历史数据等场景才使用 `--allow-partial`；此时
  `match_id2`、`injury_title`、`injury_text` 仍为必填。

完整示例见 [assets/example-injury.json](assets/example-injury.json)。字段细规则见
[references/field-schema.md](references/field-schema.md)。

### 2. 写入临时文件

把待同步 JSON 写到工作区临时文件（不要写进 Skill 目录），例如：

```bash
tmp=$(mktemp /tmp/injury-sync.XXXXXX.json)
chmod 600 "$tmp"
# 将整理好的 JSON 写入 $tmp
```

也可以直接把 JSON 通过标准输入传给脚本。

### 3. 先校验（不请求接口）

```bash
python3 <skill-dir>/scripts/sync_injury.py --input "$tmp" --dry-run
```

需要机器可读结果时加 `--json`。dry-run 不需要凭据，会输出规范化后的请求体、
错误和警告。**有错误就不要提交**；按提示修正文案或数据，不要自行编造。

### 4. 提交入库

```bash
python3 <skill-dir>/scripts/sync_injury.py --input "$tmp"
```

脚本会：

1. 再次校验；
2. 检查本地台账，阻止已成功同步过的 `match_id2`（确认要重发时加 `--force`）；
3. POST 到 `https://api.17honghuoyun.com/api/feishu/BatchAddInjuryCustom`；
4. 解析 HTTP 状态与 `errcode`，逐条汇总结果；
5. 仅当成功时把 `match_id2` 和请求哈希写入台账。

写入接口默认不自动重试。不要随意加 `--retries`：如果服务端其实已入库而响应
丢失，重试会造成重复记录。先检查台账或后台，再决定是否 `--force` 重发。

### 5. 汇报结果

- 成功：说明提交条数、HTTP 状态、业务码和 `match_id2`。
- 失败：原样转述 HTTP 状态、`errcode` / `message` 和响应摘录，不要声称已入库。
- 部分失败：列出失败项，说明失败记录未确认入库；不要静默重试。
- 重复被拦截：说明哪个 `match_id2` 何时已同步；未经用户确认不要 `--force`。

## 常见错误码

| HTTP / errcode | 含义 | 处理 |
|---|---|---|
| `10001` | 参数无效 | 按响应提示修正字段；先 dry-run |
| `10002` | 认证失败 | 检查 `MCN_API_APP_ID` / `MCN_API_APP_SECRET` 是否在启动环境中 |
| 401 / 403 | 认证或权限问题 | 不要重试；检查凭据与 IP 白名单 |
| 429 | 限流 | 等待后再试；写入接口避免并发 |
| 5xx | 服务端异常 | 先确认是否已入库，再决定是否重发 |

接口、响应和台账细节见 [references/api.md](references/api.md)。

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 校验通过（dry-run）或全部成功 |
| 1 | 输入或字段校验失败，未发起请求 |
| 2 | 凭据缺失、base URL 不合法等配置错误 |
| 3 | 网络、HTTP 或业务失败 |
| 5 | 台账检测到重复，已阻止提交 |

## 部署与自检

- 复制完整的 `sports-injury-skill/` 目录到宿主的用户级 Skill 目录
  （如 `~/.claude/skills/`、`~/.agents/skills/` 或 `~/.codex/skills/`），
  不要只复制 `SKILL.md`；脚本、示例和参考文档需要一起部署。
- 运行时只需要 Python 3.8+，无第三方依赖；提交需要放通
  `api.17honghuoyun.com:443`。
- 自检不请求接口、不需要凭据：

```bash
python3 scripts/sync_injury.py --input assets/example-injury.json --dry-run --no-ledger
```

预期看到 `错误 0` 和 `dry-run 通过`。若示例都过不了，先检查 Python 版本和
部署目录是否完整。

## 禁止事项

- 不把 `MCN_API_APP_ID` / `MCN_API_APP_SECRET` 的值写进命令、文件、示例或回复。
- 不把“HTTP 200”直接当成“业务成功”；必须看 `errcode` / 响应内容。
- 不在校验失败时提交，不跳过一致性警告而不告知用户。
- 不为了凑字段而编造比例、球员或伤情；缺数据就停下来确认。
