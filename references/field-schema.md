# 字段规范

## 顶层结构

脚本接受三种输入，最终都转成接口要求的 `{"data": [record, ...]}`：

- 单条记录对象；
- 记录数组；
- 已包裹的 `{"data": [...]}`。

单次最多 100 条记录。同一批次内 `match_id2` 不能重复。

```json
{
  "match_id2": 2728302,
  "attract_text": "女王公园巡游者三首发伤退，防线与边锋多人缺阵！",
  "injury_title": "女王公园巡游者VS狼队伤停解读",
  "injury_text": "联赛第 20 轮，女王公园巡游者将在洛夫图斯路球场对阵狼队……",
  "home_injury_text": "受伤5人",
  "home_attack_text": "进攻端，伤员合计占全队进球19.1%……",
  "home_defense_text": "防守端，防线伤员合计占全队拦截25.6%……",
  "home_attack_data": {
    "goal": "19.1",
    "assist": "11.2",
    "shot": "27.7",
    "key_pass": "11.5"
  },
  "home_defense_data": {
    "intercept": "25.6",
    "clearance": "36.8",
    "tackle": "25.2"
  },
  "home_player_injury": [
    {
      "player_name": "吉米·邓恩",
      "match_stats": "13场3球",
      "position": "后卫",
      "status": "受伤",
      "impact": "小",
      "sort_val": "10"
    }
  ],
  "away_injury_text": "受伤3人、出战成疑2人",
  "away_attack_text": "进攻端，伤员合计占全队进球22.4%……",
  "away_defense_text": "防守端，防线伤员合计占全队拦截20.1%……",
  "away_attack_data": {
    "goal": "22.4",
    "assist": "9.8",
    "shot": "18.6",
    "key_pass": "13.2"
  },
  "away_defense_data": {
    "intercept": "20.1",
    "clearance": "31.4",
    "tackle": "18.9"
  },
  "away_player_injury": [
    {
      "player_name": "劳尔·希门尼斯",
      "match_stats": "6场3球",
      "position": "前锋",
      "status": "受伤",
      "impact": "中",
      "sort_val": "10"
    }
  ]
}
```

完整样例：[../assets/example-injury.json](../assets/example-injury.json)。

## 字段与校验

### 必填

默认（完整模式）要求以下 16 个顶层字段全部存在：

`match_id2`、`attract_text`、`injury_title`、`injury_text`、
`home_injury_text`、`home_attack_text`、`home_defense_text`、
`home_attack_data`、`home_defense_data`、`home_player_injury`、
`away_injury_text`、`away_attack_text`、`away_defense_text`、
`away_attack_data`、`away_defense_data`、`away_player_injury`。

`--allow-partial` 只强制 `match_id2`、`injury_title`、`injury_text`，其余字段
缺失时从请求中省略并给出警告。只要字段存在，就仍按完整规则校验。

### `match_id2`

- 正整数，或只含数字的字符串（`"2728302"`）。
- 拒绝布尔值、浮点数、0、负数和 `match_id` 字段。
- 输出时统一为 int。

### 文本字段

- 必须是字符串，不能为空；首尾空白会被去掉，CRLF 统一为 LF。
- 不允许除换行、制表符以外的控制字符。
- 长度上限：`attract_text` 1000；`*_injury_text` 500；`*_attack_text` /
  `*_defense_text` 2000；`injury_title` 300；`injury_text` 8000。
- 不要放 HTML、Markdown 表格或转义后的 `\n` 字面量。

### 百分比

`home_attack_data` / `away_attack_data` 必须有 `goal`、`assist`、`shot`、
`key_pass`；`home_defense_data` / `away_defense_data` 必须有 `intercept`、
`clearance`、`tackle`。

- 值是 0–100 的数字或数字字符串，可带 `%`，脚本会去掉。
- 超过两位小数会四舍五入并给出警告。
- 输出统一为不带 `%` 的十进制字符串，如 `"19.1"`、`"0"`、`"100"`。
- 拒绝 `NaN`、`Infinity`、负数、超过 100 的值。
- 未知子键会被忽略并警告。

也支持用点号扁平键传入，脚本自动组装：

```json
{
  "home_attack_data.goal": "19.1",
  "home_attack_data.assist": "11.2",
  "home_attack_data.shot": "27.7",
  "home_attack_data.key_pass": "11.5"
}
```

同一子键不要同时用嵌套和扁平两种写法，否则报错。

### 球员名单

`home_player_injury` / `away_player_injury` 必须是数组，每项必须包含且仅使用：

| 键 | 校验 |
|---|---|
| `player_name` | 必填、非空 |
| `match_stats` | 必填；建议格式“13场3球”“10场”“21场2球3助” |
| `position` | 必填；非常见位置仅警告 |
| `status` | 必填；非常见状态警告 |
| `impact` | 必填；只建议“大/中/小” |
| `sort_val` | 必填；数字或数字字符串，输出统一为字符串 |

- `sort_val` 是球员排序值，每名球员都必须提供；缺失或非数字会报错。
- 脚本会按 `sort_val` 数值升序排列每队球员名单后再提交。
- 空数组合法，但会提示确认该队是否确实无伤停。
- 同队球员重名会警告。
- 未知键会被忽略并警告。
- 球员名单字段和每队人数不设上限，实际大小受输入文件总大小限制。

常见状态：`受伤`、`出战成疑`、`停赛`、`禁赛`、`伤退`、`生病`、`缺席`。

## 文案一致性检查

以下问题只产生警告，不阻止提交；应在汇报时告知用户，能改则先改：

1. `home_injury_text` / `away_injury_text` 中写的状态人数与名单实际人数不符。
   例如文案写“受伤5人”，名单只有 4 个 `status=受伤`。
2. 文案称“无伤停/全员健康”，但名单非空。
3. 文案未写人数，但名单非空。
4. 名单里没有 `status=受伤` 的球员，却存在伤停名单。
5. `*_attack_text` / `*_defense_text` 中提到的比例与对应 `*_data` 相差超过 0.15。
   例如文案写“进球19.1%”，数据是 `goal: "18.9"`。

文案与数据不一致会让前台展示与统计口径冲突。优先以实际统计口径修正数据，
再让文案跟随；不要为了过校验而修改文案中的事实。

## 空伤停队伍

如果某队确实没有伤停：

```json
{
  "home_injury_text": "无伤停",
  "home_attack_text": "进攻端无伤停影响。",
  "home_defense_text": "防守端无伤停影响。",
  "home_attack_data": { "goal": "0", "assist": "0", "shot": "0", "key_pass": "0" },
  "home_defense_data": { "intercept": "0", "clearance": "0", "tackle": "0" },
  "home_player_injury": []
}
```

不要因为名单为空就省略整组字段；完整模式仍要求字段存在。

## 未知字段

未知顶层字段或对象子键会被丢弃并给出警告，不会发给接口。若 AI 产出了新字段，
应先确认接口是否支持，再更新本规范和脚本，而不是直接忽略警告。
