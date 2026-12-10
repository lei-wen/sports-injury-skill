# 伤停解读同步 Agent Skill

`sports-injury-skill` 是遵循 [Agent Skills 开放格式](https://agentskills.io/) 的足球伤停解读同步技能。它把 AI 或产运人员已经生成的伤停解读整理成红火后台 `BatchAddInjuryCustom` 接口要求的 16 字段 JSON，在本地完成结构、数值和文案一致性校验后批量提交。

本技能只负责字段映射、格式归一、校验和入库，不生成解读内容，也不改写事实。调用写入接口属于对外写操作，只有用户明确要求同步、入库或上传时才执行。

## 能力范围

| 能力 | 说明 |
|---|---|
| 字段强映射 | 按固定顺序整理比赛信息、主客队伤停人数、攻防文案与比例、球员名单、标题和正文 |
| 输入兼容 | 支持单条记录、记录数组或 `{"data": [...]}`，也支持从标准输入读取 |
| 结构校验 | 校验必填字段、类型、嵌套层级、百分比范围、枚举值和球员字段 |
| 文案一致性 | 检查伤停人数与球员名单、文案百分比与数据、无伤停文案与空名单等冲突 |
| 球员排序 | 按 `sort_val` 数值升序排列每队球员名单后再提交 |
| 安全提交 | 凭据只从环境变量读取；默认不自动重试；本地台账阻止重复 `match_id2` |
| 结果汇报 | 输出 HTTP 状态、业务码、逐条结果和失败项，不把 HTTP 200 直接当作成功 |

## 字段映射

完整规则见 [字段规范](references/field-schema.md)，示例见 [assets/example-injury.json](assets/example-injury.json)。默认要求以下 16 个顶层字段全部存在，顺序和层级严格按示例：

| # | 字段 | 说明 |
|---|---|---|
| 1 | `match_id2` | 比赛 ID，正整数；不要用 `match_id` 替代 |
| 2 | `attract_text` | 吸引力文案 |
| 3 | `injury_title` | 伤停解读标题 |
| 4 | `injury_text` | 伤停解读正文 |
| 5 | `home_injury_text` | 主队伤停人数/情况 |
| 6 | `home_attack_text` | 主队进攻端文案 |
| 7 | `home_defense_text` | 主队防守端文案 |
| 8 | `home_attack_data` | 主队进攻端比例：`goal`、`assist`、`shot`、`key_pass` |
| 9 | `home_defense_data` | 主队防守端比例：`intercept`、`clearance`、`tackle` |
| 10 | `home_player_injury` | 主队伤停球员名单 |
| 11 | `away_injury_text` | 客队伤停人数/情况 |
| 12 | `away_attack_text` | 客队进攻端文案 |
| 13 | `away_defense_text` | 客队防守端文案 |
| 14 | `away_attack_data` | 客队进攻端比例：`goal`、`assist`、`shot`、`key_pass` |
| 15 | `away_defense_data` | 客队防守端比例：`intercept`、`clearance`、`tackle` |
| 16 | `away_player_injury` | 客队伤停球员名单 |

### 球员名单字段

`home_player_injury` / `away_player_injury` 的每个元素包含：

| # | 字段 | 说明 |
|---|---|---|
| 1 | `player_name` | 球员中文名 |
| 2 | `match_stats` | 场次数据，如“13场3球”“10场”“21场2球3助” |
| 3 | `position` | 中文位置：门将/后卫/中场/前锋/边锋等 |
| 4 | `status` | 受伤/出战成疑/停赛/禁赛/伤退/生病/缺席 |
| 5 | `impact` | 大/中/小 |
| 6 | `sort_val` | 排序值，数字或数字字符串；按数值升序排序 |

球员名单字段和每队人数不设上限，实际大小只受输入文件总大小限制。

### 校验规则

- 默认要求 16 个顶层字段完整；`--allow-partial` 仅强制 `match_id2`、`injury_title`、`injury_text`。
- 比例字段是 0–100 的数字或数字字符串，输出统一为不带 `%` 的十进制字符串。
- `home_injury_text` 与 `home_player_injury`、`away_injury_text` 与 `away_player_injury` 必须成对。
- 伤停文案声明的各状态人数应与球员名单一致。
- 文案中的百分比与对应 `*_attack_data` / `*_defense_data` 相差超过 0.15 时给出警告。
- 没有伤停时使用空数组，并在伤停概况中写“无伤停”。
- 同一批次内 `match_id2` 不能重复，单次最多 100 条记录。

## 使用方式

### 1. 准备 JSON

把已生成的伤停解读整理成符合字段映射的 JSON。推荐先在临时目录准备文件，不要写进技能目录：

```bash
tmp=$(mktemp /tmp/injury-sync.XXXXXX.json)
chmod 600 "$tmp"
# 将整理好的 JSON 写入 $tmp
```

### 2. 先校验，不请求接口

```bash
python3 scripts/sync_injury.py --input "$tmp" --dry-run
```

需要机器可读结果时加 `--json`。dry-run 不需要凭据，会输出规范化后的请求体、错误、警告和校验结果。**有错误就不要提交。**

### 3. 提交入库

```bash
python3 scripts/sync_injury.py --input "$tmp"
```

也可以通过标准输入传入：

```bash
python3 scripts/sync_injury.py --dry-run < record.json
python3 scripts/sync_injury.py < record.json
```

### 常用参数

| 参数 | 用途 |
|---|---|
| `--input`, `-i` | 输入 JSON 文件；省略时读取标准输入 |
| `--dry-run` | 只校验并展示请求体，不发起写入请求 |
| `--allow-partial` | 允许省略非核心字段，核心字段仍必需 |
| `--json` | 以 JSON 输出校验或提交结果 |
| `--force` | 忽略台账中的重复 `match_id2` 记录 |
| `--no-ledger` | 不读取也不写入本地台账 |
| `--ledger PATH` | 自定义台账路径 |
| `--timeout SECONDS` | HTTP 超时，默认 20 秒 |
| `--retries N` | 失败重试次数，默认 0；写入接口重试可能重复入库 |
| `--base-url URL` | 覆盖接口基地址，也可用 `INJURY_API_BASE_URL` |
| `--show-payload` | 提交模式下保留规范化后的请求体 |

## 目录结构

```text
sports-injury-skill/
├── SKILL.md                       # 技能入口、适用边界、流程与字段表
├── README.md                      # 本文件
├── agents/openai.yaml             # Agent 界面元数据
├── assets/
│   └── example-injury.json        # 完整 16 字段示例
├── references/
│   ├── api.md                     # 接口、响应判定、台账与退出码
│   └── field-schema.md            # 字段规范与一致性校验
└── scripts/
    └── sync_injury.py             # 校验、dry-run、提交与防重脚本
```

## 支持的 Agent

| Agent | 用户级安装目录 | 调用方式 |
|---|---|---|
| Codex | `${CODEX_HOME:-$HOME/.codex}/skills/sports-injury-skill` | `$sports-injury-skill` 或自然语言 |
| Claude Code | `~/.claude/skills/sports-injury-skill` | `/sports-injury-skill` 或自然语言 |
| GitHub Copilot | `~/.copilot/skills/sports-injury-skill` 或 `~/.agents/skills/sports-injury-skill` | 自然语言 |
| 其他兼容 Agent Skills 的客户端 | 客户端指定的技能根目录下的 `sports-injury-skill/` | 按客户端规则调用 |

Claude Code 和 GitHub Copilot 也支持项目级安装。具体目录见 [Claude Code 技能文档](https://code.claude.com/docs/en/skills) 和 [GitHub Copilot 技能文档](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/add-skills)。

## 安装

本仓库根目录就是技能目录。可以把仓库直接克隆到宿主的用户级技能目录：

```bash
# Claude Code
git clone https://github.com/lei-wen/sports-injury-skill.git \
  ~/.claude/skills/sports-injury-skill
```

```bash
# Codex
git clone https://github.com/lei-wen/sports-injury-skill.git \
  "${CODEX_HOME:-$HOME/.codex}/skills/sports-injury-skill"
```

也可以先克隆到本地，再复制或软链接到技能根目录：

```bash
git clone --depth 1 https://github.com/lei-wen/sports-injury-skill.git
cp -R sports-injury-skill ~/.claude/skills/
```

安装时必须保留 `SKILL.md`、`agents/`、`assets/`、`references/` 和 `scripts/`，不能只复制 `SKILL.md`。安装后开启新会话或按客户端要求刷新技能索引。

## 本地配置

写入接口只从启动 Agent 的进程环境读取以下变量：

| 环境变量 | 请求头 | 用途 |
|---|---|---|
| `MCN_API_APP_ID` | `app-id` | 应用 ID |
| `MCN_API_APP_SECRET` | `app-secret` | 应用密钥 |

提交前可只检查是否存在，不输出变量值：

```bash
test -n "$MCN_API_APP_ID" && echo 'MCN_API_APP_ID 已配置'
test -n "$MCN_API_APP_SECRET" && echo 'MCN_API_APP_SECRET 已配置'
```

技能不会自动加载 `.env`。桌面应用需要在继承这些变量的环境中启动。不要把密钥写进命令行参数、JSON、示例、日志或仓库文件；脚本通过环境变量读取，并以 HTTP 头发送。

运行要求：

- Python 3.8+，只使用标准库，无第三方依赖。
- 需要放通 `api.17honghuoyun.com:443`。
- 服务端若启用 IP 白名单，需要把 Agent 的实际出口 IP 加入允许列表。

## 安全与防重

- 只有用户明确要求“同步/入库/上传”时才调用写入接口。
- 写入接口默认不自动重试。请求可能已到服务端但响应丢失时，重试会产生重复记录。
- 提交前检查本地台账，发现同一 `match_id2` 已成功同步时默认阻止提交，退出码为 5。
- 确认需要重发时加 `--force`；不要为了绕过检查而静默强制提交。
- 台账默认路径：

```text
${XDG_STATE_HOME:-~/.local/state}/sports-injury-skill/submissions.jsonl
```

- 台账只用于防误重发，不是后台状态的权威来源。台账不可写时脚本会警告并继续，此时需要人工确认后台是否已有记录。

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 校验通过（dry-run）或全部成功 |
| 1 | 输入或字段校验失败，未发起请求 |
| 2 | 凭据缺失、base URL 不合法等配置错误 |
| 3 | 网络、HTTP 或业务失败 |
| 5 | 台账检测到重复，已阻止提交 |

## 调用示例

```text
把这条伤停解读同步到后台。
先 dry-run 检查这份伤停 JSON 有没有字段错误。
上传 assets/example-injury.json 里的伤停解读。
检查主客队伤停人数和球员名单是否一致。
```

## 参考

- [技能入口](SKILL.md)
- [字段规范](references/field-schema.md)
- [接口与台账](references/api.md)
- [完整示例](assets/example-injury.json)
- [Agent Skills 开放格式](https://agentskills.io/)
