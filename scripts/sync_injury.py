#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验足球伤停解读记录并同步到 BatchAddInjuryCustom。

设计原则：
- 凭据只从环境变量 MCN_API_APP_ID / MCN_API_APP_SECRET 读取，绝不出现在
  命令行参数、输出或日志中。
- 提交前做结构、类型、枚举和文案一致性校验；严重问题直接拒绝提交。
- POST 属于写入操作，默认不自动重试，避免重复入库。
- 本地 ledger 记录已成功提交的 match_id2，默认阻止重复提交，--force 可覆盖。

仅使用 Python 标准库（3.8+）。
"""

from __future__ import annotations

import argparse
import copy
import datetime as _dt
import hashlib
import json
import os
import re
import socket
import sys
import time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

SKILL_VERSION = "1.2.2"
DEFAULT_BASE_URL = "https://api.17honghuoyun.com"
ENDPOINT_PATH = "/api/feishu/BatchAddInjuryCustom"
MAX_INPUT_BYTES = 10 * 1024 * 1024
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_RECORDS = 100

ATTACK_KEYS = ("goal", "assist", "shot", "key_pass")
DEFENSE_KEYS = ("intercept", "clearance", "tackle")
PLAYER_KEYS = (
    "player_name",
    "match_stats",
    "position",
    "status",
    "impact",
    "sort_val",
)

TOP_FIELDS = (
    "match_id2",
    "attract_text",
    "injury_title",
    "injury_text",
    "home_injury_text",
    "home_attack_text",
    "home_defense_text",
    "home_attack_data",
    "home_defense_data",
    "home_player_injury",
    "away_injury_text",
    "away_attack_text",
    "away_defense_text",
    "away_attack_data",
    "away_defense_data",
    "away_player_injury",
)

CORE_REQUIRED = ("match_id2", "injury_title", "injury_text")
TEXT_FIELDS = (
    "attract_text",
    "injury_title",
    "injury_text",
    "home_injury_text",
    "home_attack_text",
    "home_defense_text",
    "away_injury_text",
    "away_attack_text",
    "away_defense_text",
)
TEXT_LIMITS = {
    "attract_text": 1000,
    "home_injury_text": 500,
    "home_attack_text": 2000,
    "home_defense_text": 2000,
    "away_injury_text": 500,
    "away_attack_text": 2000,
    "away_defense_text": 2000,
    "injury_title": 300,
    "injury_text": 8000,
}

# 支持 AI 以点号扁平键传入，脚本自动还原为接口要求的嵌套结构。
FLAT_KEYS: Dict[str, Tuple[str, str]] = {}
for _group, _keys in (
    ("home_attack_data", ATTACK_KEYS),
    ("home_defense_data", DEFENSE_KEYS),
    ("away_attack_data", ATTACK_KEYS),
    ("away_defense_data", DEFENSE_KEYS),
):
    for _key in _keys:
        FLAT_KEYS["%s.%s" % (_group, _key)] = (_group, _key)

KNOWN_STATUS = {
    "受伤",
    "出战成疑",
    "停赛",
    "禁赛",
    "伤退",
    "生病",
    "缺席",
}
KNOWN_IMPACT = {"大", "中", "小"}
KNOWN_POSITIONS = {
    "门将",
    "后卫",
    "中场",
    "前锋",
    "边锋",
    "中锋",
    "前腰",
    "后腰",
    "边前卫",
    "边后卫",
    "中后卫",
    "左后卫",
    "右后卫",
    "左前卫",
    "右前卫",
}
STATUS_ORDER = ("受伤", "出战成疑", "停赛", "禁赛", "伤退", "生病", "缺席")
MATCH_STATS_RE = re.compile(r"^\d+场(?:\d+球)?(?:\d+助)?$")
SORT_VAL_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
COUNT_RE = re.compile(
    r"(受伤|出战成疑|停赛|禁赛|伤退|生病|缺席)\s*(\d+)\s*(?:人|名)"
)
NO_INJURY_RE = re.compile(r"(无伤停|无伤员|全员健康|没有伤停|没有伤员)")

PCT_CHECK = (
    ("goal", "进球", re.compile(r"(?:进球|全队进球)[^%％\n]{0,12}?(\d+(?:\.\d+)?)\s*[%％]")),
    ("assist", "助攻", re.compile(r"助攻[^%％\n]{0,12}?(\d+(?:\.\d+)?)\s*[%％]")),
    ("shot", "射门", re.compile(r"射门[^%％\n]{0,12}?(\d+(?:\.\d+)?)\s*[%％]")),
    ("key_pass", "关键传球", re.compile(r"关键传球[^%％\n]{0,12}?(\d+(?:\.\d+)?)\s*[%％]")),
    ("intercept", "拦截", re.compile(r"拦截[^%％\n]{0,12}?(\d+(?:\.\d+)?)\s*[%％]")),
    ("clearance", "解围", re.compile(r"解围[^%％\n]{0,12}?(\d+(?:\.\d+)?)\s*[%％]")),
    ("tackle", "抢断", re.compile(r"抢断[^%％\n]{0,12}?(\d+(?:\.\d+)?)\s*[%％]")),
)


class InputError(Exception):
    pass


class ConfigError(Exception):
    pass


def eprint(message: str) -> None:
    print(message, file=sys.stderr)


def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def load_input(path: Optional[str]) -> Any:
    if path:
        try:
            with open(path, "rb") as fh:
                raw = fh.read(MAX_INPUT_BYTES + 1)
        except OSError as exc:
            raise InputError("无法读取输入文件 %s：%s" % (path, exc))
    else:
        if sys.stdin.isatty():
            raise InputError("未提供 --input，且标准输入不是 JSON 管道")
        raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)

    if len(raw) > MAX_INPUT_BYTES:
        raise InputError("输入超过 %d 字节限制" % MAX_INPUT_BYTES)
    if not raw.strip():
        raise InputError("输入为空")

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError("输入必须是 UTF-8 编码：%s" % exc)

    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(
            "JSON 解析失败：第 %d 行第 %d 列：%s" % (exc.lineno, exc.colno, exc.msg)
        )


def extract_records(document: Any) -> List[Dict[str, Any]]:
    if isinstance(document, dict):
        if "data" in document:
            data = document["data"]
            if not isinstance(data, list):
                raise InputError("顶层 data 必须是数组")
            records = data
        elif any(key in document for key in TOP_FIELDS):
            records = [document]
        else:
            raise InputError("未找到伤停记录：顶层对象既不是单条记录，也不含 data 数组")
    elif isinstance(document, list):
        records = document
    else:
        raise InputError("输入必须是单条记录对象、记录数组或 {\"data\": [...]}")

    if not records:
        raise InputError("没有可提交的记录")
    if len(records) > MAX_RECORDS:
        raise InputError("单次最多提交 %d 条记录，当前 %d 条" % (MAX_RECORDS, len(records)))
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise InputError("第 %d 条记录必须是 JSON 对象" % (index + 1))
    return records


def normalize_text(
    value: Any, label: str, limit: Optional[int]
) -> Tuple[Optional[str], List[str]]:
    errors: List[str] = []
    if not isinstance(value, str):
        return None, ["%s 必须是字符串" % label]
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return None, ["%s 不能为空" % label]
    if limit is not None and len(text) > limit:
        return None, ["%s 超过 %d 字符（当前 %d）" % (label, limit, len(text))]
    bad = [ch for ch in text if ord(ch) < 32 and ch not in "\n\t"]
    if bad:
        return None, ["%s 含不可见控制字符" % label]
    return text, errors


def normalize_percent(value: Any, label: str) -> Tuple[Optional[str], List[str]]:
    if isinstance(value, bool) or value is None:
        return None, ["%s 必须是 0-100 的数值" % label]
    if isinstance(value, (int, float)):
        raw = str(value)
    elif isinstance(value, str):
        raw = value.strip().rstrip("%％").strip()
        if not raw:
            return None, ["%s 不能为空" % label]
    else:
        return None, ["%s 必须是数值或数值字符串" % label]

    try:
        number = Decimal(raw)
    except (InvalidOperation, ValueError):
        return None, ["%s 不是有效数值：%r" % (label, value)]
    if not number.is_finite():
        return None, ["%s 必须是有限数值" % label]
    if number < 0 or number > 100:
        return None, ["%s 超出 0-100：%s" % (label, raw)]

    warnings: List[str] = []
    exponent = -number.as_tuple().exponent
    if exponent > 2:
        number = number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        warnings.append("%s 超过两位小数，已四舍五入为 %s" % (label, format(number, "f")))
    if number == 0:
        return "0", warnings
    text = format(number.normalize(), "f")
    return text, warnings


def normalize_group(
    value: Any,
    group: str,
    keys: Sequence[str],
    errors: List[str],
    warnings: List[str],
) -> Optional[Dict[str, str]]:
    if not isinstance(value, dict):
        errors.append("%s 必须是对象" % group)
        return None

    extra = sorted(set(value) - set(keys))
    if extra:
        warnings.append("%s 含未知字段，已忽略：%s" % (group, ", ".join(extra)))

    result: Dict[str, str] = {}
    for key in keys:
        label = "%s.%s" % (group, key)
        if key not in value or value[key] is None or value[key] == "":
            errors.append("%s 缺失" % label)
            continue
        normalized, messages = normalize_percent(value[key], label)
        if normalized is None:
            errors.extend(messages)
        else:
            result[key] = normalized
            warnings.extend(messages)
    return result if len(result) == len(keys) else None


def normalize_sort_val(value: Any, label: str) -> Tuple[Optional[str], List[str]]:
    """sort_val 必须是数字或数字字符串，输出统一为字符串。"""
    if isinstance(value, bool) or value is None:
        return None, ["%s 必须是数字或数字字符串" % label]
    if isinstance(value, (int, float)):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None, ["%s 必须是数字或数字字符串" % label]
    if not text:
        return None, ["%s 不能为空" % label]
    bad = [ch for ch in text if ord(ch) < 32 and ch not in "\n\t"]
    if bad:
        return None, ["%s 含不可见控制字符" % label]
    if not SORT_VAL_RE.match(text):
        return None, ["%s 必须是数字或数字字符串，当前为 %r" % (label, text)]
    return text, []


def normalize_players(
    value: Any,
    group: str,
    errors: List[str],
    warnings: List[str],
) -> Optional[List[Dict[str, str]]]:
    if not isinstance(value, list):
        errors.append("%s 必须是数组" % group)
        return None

    result: List[Dict[str, str]] = []
    seen_names = set()
    for index, item in enumerate(value):
        label = "%s[%d]" % (group, index)
        if not isinstance(item, dict):
            errors.append("%s 必须是对象" % label)
            continue

        extra = sorted(set(item) - set(PLAYER_KEYS))
        if extra:
            warnings.append("%s 含未知字段，已忽略：%s" % (label, ", ".join(extra)))

        player: Dict[str, str] = {}
        for key in PLAYER_KEYS:
            if key not in item or item[key] is None:
                errors.append("%s.%s 缺失" % (label, key))
                continue
            if key == "sort_val":
                normalized, item_errors = normalize_sort_val(
                    item[key], "%s.%s" % (label, key)
                )
            else:
                normalized, item_errors = normalize_text(
                    item[key], "%s.%s" % (label, key), None
                )
            if normalized is None:
                errors.extend(item_errors)
            else:
                player[key] = normalized

        if len(player) != len(PLAYER_KEYS):
            continue

        name = player["player_name"]
        if name in seen_names:
            warnings.append("%s 球员姓名重复：%s" % (group, name))
        seen_names.add(name)

        if player["impact"] not in KNOWN_IMPACT:
            warnings.append(
                "%s.%s.impact 建议使用 大/中/小，当前为 %r"
                % (label, name, player["impact"])
            )
        if player["status"] not in KNOWN_STATUS:
            warnings.append(
                "%s.%s.status 非常见状态 %r（常见：%s）"
                % (label, name, player["status"], "/".join(STATUS_ORDER))
            )
        if player["position"] not in KNOWN_POSITIONS:
            warnings.append(
                "%s.%s.position 非常见位置 %r" % (label, name, player["position"])
            )
        if not MATCH_STATS_RE.match(player["match_stats"]):
            warnings.append(
                "%s.%s.match_stats 建议格式为“13场3球”或“13场3球2助”，当前为 %r"
                % (label, name, player["match_stats"])
            )
        result.append(player)

    if not value:
        warnings.append("%s 为空数组，请确认该队确实无伤停" % group)
        return result
    if len(result) != len(value):
        return None
    result.sort(key=lambda player: Decimal(player["sort_val"]))
    return result


def check_consistency(
    record: Dict[str, Any],
    warnings: List[str],
    side: str,
    injury_text_key: str,
    players_key: str,
    attack_text_key: str,
    attack_data_key: str,
    defense_text_key: str,
    defense_data_key: str,
) -> None:
    injury_text = record.get(injury_text_key)
    players = record.get(players_key)
    if isinstance(injury_text, str) and isinstance(players, list):
        declared: Dict[str, int] = {}
        for status, count in COUNT_RE.findall(injury_text):
            declared[status] = declared.get(status, 0) + int(count)
        actual: Dict[str, int] = {}
        for player in players:
            status = player.get("status")
            if isinstance(status, str):
                actual[status] = actual.get(status, 0) + 1

        for status in STATUS_ORDER:
            if status in declared and declared[status] != actual.get(status, 0):
                warnings.append(
                    "%s：%s写“%s%d人”，名单中实际 %d 人"
                    % (side, injury_text_key, status, declared[status], actual.get(status, 0))
                )
        if NO_INJURY_RE.search(injury_text) and players:
            warnings.append(
                "%s：%s称无伤停，但名单有 %d 人" % (side, injury_text_key, len(players))
            )
        if not declared and players and not NO_INJURY_RE.search(injury_text):
            warnings.append(
                "%s：%s未写明人数，名单有 %d 人" % (side, injury_text_key, len(players))
            )

    for text_key, data_key in ((attack_text_key, attack_data_key), (defense_text_key, defense_data_key)):
        text = record.get(text_key)
        data = record.get(data_key)
        if not isinstance(text, str) or not isinstance(data, dict):
            continue
        for field, label, pattern in PCT_CHECK:
            if field not in data:
                continue
            match = pattern.search(text)
            if not match:
                continue
            try:
                mentioned = Decimal(match.group(1))
                provided = Decimal(str(data[field]))
            except (InvalidOperation, ValueError):
                continue
            if abs(mentioned - provided) > Decimal("0.15"):
                warnings.append(
                    "%s：%s 文案写%s %s%%，但 %s.%s 为 %s"
                    % (
                        side,
                        text_key,
                        label,
                        match.group(1),
                        data_key,
                        field,
                        data[field],
                    )
                )


def normalize_record(raw: Dict[str, Any], index: int, allow_partial: bool) -> Dict[str, Any]:
    errors: List[str] = []
    warnings: List[str] = []
    record = copy.deepcopy(raw)

    for flat_key, (parent, child) in FLAT_KEYS.items():
        if flat_key not in record:
            continue
        value = record.pop(flat_key)
        if parent in record:
            if not isinstance(record[parent], dict):
                errors.append("%s 与扁平键 %s 冲突" % (parent, flat_key))
                continue
            if child in record[parent]:
                errors.append("%s 与扁平键 %s 重复提供" % (parent + "." + child, flat_key))
                continue
            record[parent][child] = value
        else:
            record[parent] = {child: value}

    unknown = sorted(set(record) - set(TOP_FIELDS))
    if unknown:
        warnings.append("未知顶层字段已忽略：%s" % ", ".join(unknown))
        for key in unknown:
            record.pop(key, None)

    required = CORE_REQUIRED if allow_partial else TOP_FIELDS
    for key in required:
        if key not in record or record[key] is None:
            errors.append("缺少必需字段 %s" % key)

    normalized: Dict[str, Any] = {}

    if record.get("match_id2") is not None:
        value = record["match_id2"]
        if isinstance(value, bool):
            errors.append("match_id2 必须是正整数")
        elif isinstance(value, int):
            if value <= 0:
                errors.append("match_id2 必须是正整数")
            else:
                normalized["match_id2"] = value
        elif isinstance(value, str) and re.fullmatch(r"[1-9]\d*", value.strip()):
            normalized["match_id2"] = int(value.strip())
        else:
            errors.append("match_id2 必须是正整数或数字字符串，当前为 %r" % (value,))

    for key in TEXT_FIELDS:
        if key not in record or record[key] is None:
            continue
        text, item_errors = normalize_text(record[key], key, TEXT_LIMITS[key])
        if text is None:
            errors.extend(item_errors)
        else:
            normalized[key] = text

    for group, keys in (
        ("home_attack_data", ATTACK_KEYS),
        ("home_defense_data", DEFENSE_KEYS),
        ("away_attack_data", ATTACK_KEYS),
        ("away_defense_data", DEFENSE_KEYS),
    ):
        if group not in record or record[group] is None:
            continue
        value = normalize_group(record[group], group, keys, errors, warnings)
        if value is not None:
            normalized[group] = value

    for group in ("home_player_injury", "away_player_injury"):
        if group not in record or record[group] is None:
            continue
        value = normalize_players(record[group], group, errors, warnings)
        if value is not None:
            normalized[group] = value

    if allow_partial:
        for key in TOP_FIELDS:
            if key not in record or record[key] is None:
                warnings.append("部分模式：%s 未提供，已从请求中省略" % key)

    if not errors:
        check_consistency(
            normalized,
            warnings,
            "主队",
            "home_injury_text",
            "home_player_injury",
            "home_attack_text",
            "home_attack_data",
            "home_defense_text",
            "home_defense_data",
        )
        check_consistency(
            normalized,
            warnings,
            "客队",
            "away_injury_text",
            "away_player_injury",
            "away_attack_text",
            "away_attack_data",
            "away_defense_text",
            "away_defense_data",
        )

        if normalized.get("home_player_injury") or normalized.get("away_player_injury"):
            eprint(
                "记录 %d：主队伤停 %d 人，客队伤停 %d 人"
                % (
                    index + 1,
                    len(normalized.get("home_player_injury", [])),
                    len(normalized.get("away_player_injury", [])),
                )
            )

    normalized = {key: normalized[key] for key in TOP_FIELDS if key in normalized}

    return {
        "index": index,
        "match_id2": normalized.get("match_id2"),
        "record": normalized,
        "errors": errors,
        "warnings": warnings,
    }


def validate_records(
    records: List[Dict[str, Any]], allow_partial: bool
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    reports = [
        normalize_record(raw, index, allow_partial) for index, raw in enumerate(records)
    ]

    seen: Dict[int, int] = {}
    for report in reports:
        match_id2 = report["match_id2"]
        if match_id2 is None:
            continue
        if match_id2 in seen:
            report["errors"].append(
                "match_id2 %d 与第 %d 条重复" % (match_id2, seen[match_id2] + 1)
            )
        else:
            seen[match_id2] = report["index"]

    valid = [item["record"] for item in reports if not item["errors"]]
    return reports, valid


def default_ledger_path() -> str:
    state_root = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(state_root, "sports-injury-skill", "submissions.jsonl")


def read_ledger(path: str) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict):
                    entries.append(item)
    except FileNotFoundError:
        return []
    except OSError as exc:
        eprint("警告：无法读取同步台账 %s：%s（本次跳过重复检查）" % (path, exc))
    return entries


def find_duplicates(
    path: str, records: Sequence[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    by_match: Dict[int, Dict[str, Any]] = {}
    for entry in read_ledger(path):
        if entry.get("ok") is True and isinstance(entry.get("match_id2"), int):
            by_match[entry["match_id2"]] = entry

    duplicates = []
    for record in records:
        match_id2 = record["match_id2"]
        if match_id2 in by_match:
            previous = by_match[match_id2]
            duplicates.append(
                {
                    "match_id2": match_id2,
                    "previous_ts": previous.get("ts"),
                    "previous_sha256": previous.get("payload_sha256"),
                    "same_payload": previous.get("payload_sha256")
                    == payload_hash(record),
                }
            )
    return duplicates


def payload_hash(record: Dict[str, Any]) -> str:
    canonical = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def append_ledger(
    path: str, records: Sequence[Dict[str, Any]], response: Dict[str, Any]
) -> bool:
    directory = os.path.dirname(path)
    entries = []
    ts = utc_now()
    for record in records:
        entries.append(
            {
                "ts": ts,
                "match_id2": record["match_id2"],
                "payload_sha256": payload_hash(record),
                "http_status": response.get("http_status"),
                "errcode": response.get("errcode"),
                "ok": bool(response.get("ok")),
                "message": (response.get("message") or "")[:300],
                "skill_version": SKILL_VERSION,
            }
        )

    try:
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            for entry in entries:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return True
    except OSError as exc:
        eprint("警告：无法写入同步台账 %s：%s（请自行确认是否已入库）" % (path, exc))
        return False


def resolve_base_url(value: Optional[str]) -> str:
    base = value or os.environ.get("INJURY_API_BASE_URL") or DEFAULT_BASE_URL
    parsed = urlsplit(base)
    if parsed.username or parsed.password:
        raise ConfigError("base URL 不能包含用户名或密码")
    if parsed.scheme == "https":
        if not parsed.hostname:
            raise ConfigError("base URL 缺少主机名")
    elif parsed.scheme == "http":
        if parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ConfigError("仅允许 HTTPS；HTTP 只允许 localhost 调试")
    else:
        raise ConfigError("base URL 必须使用 HTTPS（localhost 可用 HTTP）")
    if parsed.query or parsed.fragment:
        raise ConfigError("base URL 不能包含查询串或片段")
    return base.rstrip("/")


def credentials() -> Tuple[str, str]:
    app_id = os.environ.get("MCN_API_APP_ID", "")
    app_secret = os.environ.get("MCN_API_APP_SECRET", "")
    missing = [
        name
        for name, value in (
            ("MCN_API_APP_ID", app_id),
            ("MCN_API_APP_SECRET", app_secret),
        )
        if not value
    ]
    if missing:
        raise ConfigError(
            "缺少本地环境变量：%s。请在启动 Agent 的进程环境中配置后重试。"
            % ", ".join(missing)
        )
    for name, value in (
        ("MCN_API_APP_ID", app_id),
        ("MCN_API_APP_SECRET", app_secret),
    ):
        if "\n" in value or "\r" in value:
            raise ConfigError("%s 不能包含换行符" % name)
    return app_id, app_secret


def http_post_json(
    base_url: str,
    payload: bytes,
    headers: Dict[str, str],
    timeout: float,
    retries: int,
) -> Tuple[int, str, bytes]:
    import http.client

    parsed = urlsplit(base_url)
    path = parsed.path.rstrip("/") + ENDPOINT_PATH
    if parsed.query:
        path += "?" + parsed.query

    if retries > 0:
        eprint(
            "警告：已启用写入接口自动重试（%d 次）。若首次请求实际已在服务端生效，"
            "重试可能产生重复入库。" % retries
        )

    attempts = retries + 1
    last_error: Optional[BaseException] = None
    for attempt in range(attempts):
        connection = None
        try:
            if parsed.scheme == "https":
                import ssl

                context = ssl.create_default_context()
                connection = http.client.HTTPSConnection(
                    parsed.hostname, parsed.port, timeout=timeout, context=context
                )
            else:
                connection = http.client.HTTPConnection(
                    parsed.hostname, parsed.port, timeout=timeout
                )
            connection.request("POST", path, body=payload, headers=headers)
            response = connection.getresponse()
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise ConnectionError("服务端响应超过 %d 字节" % MAX_RESPONSE_BYTES)
            charset = response.headers.get_content_charset() or "utf-8"
            try:
                text = body.decode(charset, errors="replace")
            except LookupError:
                text = body.decode("utf-8", errors="replace")
            return response.status, text, body
        except (OSError, socket.timeout, http.client.HTTPException) as exc:
            last_error = exc
            if attempt < attempts - 1:
                delay = 2 ** attempt
                eprint("请求失败（%s），%d 秒后重试…" % (exc, delay))
                time.sleep(delay)
        finally:
            if connection is not None:
                connection.close()

    raise ConnectionError(str(last_error))


def response_verdict(status: int, text: str) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "http_status": status,
        "ok": False,
        "verified": False,
        "errcode": None,
        "message": "",
        "body_excerpt": "",
        "per_record": None,
    }

    body = text.strip()
    parsed: Any = None
    if body:
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = None

    if isinstance(parsed, dict):
        message = ""
        for key in ("message", "msg", "errmsg", "error"):
            value = parsed.get(key)
            if isinstance(value, str) and value:
                message = value
                break
        result["message"] = message[:500]

        for key in ("errcode", "err_code", "error_code"):
            if parsed.get(key) is not None:
                result["errcode"] = parsed.get(key)
                result["ok"] = str(parsed.get(key)) in ("0", "200")
                result["verified"] = True
                break
        else:
            if parsed.get("code") is not None:
                result["errcode"] = parsed.get("code")
                result["ok"] = str(parsed.get("code")) in ("0", "200")
                result["verified"] = True
            elif isinstance(parsed.get("success"), bool):
                result["ok"] = parsed["success"]
                result["verified"] = True

        data = parsed.get("data")
        if isinstance(data, list):
            ok_count = 0
            fail_count = 0
            unknown = 0
            details = []
            for item in data:
                if not isinstance(item, dict):
                    unknown += 1
                    continue
                marker = None
                for key in ("errcode", "err_code", "code"):
                    if item.get(key) is not None:
                        marker = str(item.get(key))
                        break
                if marker is None and isinstance(item.get("success"), bool):
                    marker = "0" if item["success"] else "1"
                if marker is None:
                    unknown += 1
                elif marker in ("0", "200"):
                    ok_count += 1
                else:
                    fail_count += 1
                    details.append(item)
            result["per_record"] = {
                "ok": ok_count,
                "failed": fail_count,
                "unknown": unknown,
                "failed_items": details[:10],
            }
            if fail_count:
                result["ok"] = False
                result["verified"] = True

        if 200 <= status < 300 and not result["verified"]:
            result["ok"] = True
            result["message"] = result["message"] or (
                "HTTP 2xx，响应未包含统一错误码，按成功处理"
            )
        if not (200 <= status < 300):
            result["ok"] = False
        result["body_excerpt"] = body[:1000]
        return result

    if 200 <= status < 300 and not body:
        result["ok"] = True
        result["message"] = "HTTP 2xx，响应体为空，按成功处理"
        return result

    if 200 <= status < 300 and body:
        result["ok"] = True
        result["message"] = "HTTP 2xx，响应不是 JSON"
        result["body_excerpt"] = body[:500]
        return result

    result["message"] = "HTTP %d" % status
    result["body_excerpt"] = body[:500]
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="校验并同步足球伤停解读到 BatchAddInjuryCustom",
        epilog="凭据只从环境变量 MCN_API_APP_ID / MCN_API_APP_SECRET 读取。",
    )
    parser.add_argument("--input", "-i", help="输入 JSON 文件；省略时读取标准输入")
    parser.add_argument(
        "--dry-run", action="store_true", help="只校验并展示待提交内容，不发起请求"
    )
    parser.add_argument(
        "--allow-partial",
        action="store_true",
        help="允许省略非核心字段（match_id2/injury_title/injury_text 仍必需）",
    )
    parser.add_argument(
        "--force", action="store_true", help="忽略台账中的重复 match_id2 记录"
    )
    parser.add_argument(
        "--no-ledger", action="store_true", help="不读取也不写入本地同步台账"
    )
    parser.add_argument("--ledger", help="自定义台账路径")
    parser.add_argument(
        "--timeout", type=float, default=20.0, help="HTTP 超时秒数，默认 20"
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=0,
        help="失败重试次数，默认 0；写入接口重试可能重复入库",
    )
    parser.add_argument(
        "--base-url",
        help="覆盖接口基地址（默认 %s，也可用 INJURY_API_BASE_URL）" % DEFAULT_BASE_URL,
    )
    parser.add_argument(
        "--show-payload",
        action="store_true",
        help="提交模式下也在输出中保留规范化后的请求体",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    if args.timeout <= 0:
        eprint("错误：--timeout 必须大于 0")
        return 2
    if args.retries < 0:
        eprint("错误：--retries 不能为负数")
        return 2

    try:
        document = load_input(args.input)
        raw_records = extract_records(document)
    except InputError as exc:
        eprint("输入错误：%s" % exc)
        return 1

    reports, records = validate_records(raw_records, args.allow_partial)
    error_count = sum(len(item["errors"]) for item in reports)
    warning_count = sum(len(item["warnings"]) for item in reports)

    if not args.json:
        print("输入校验：%d 条记录，错误 %d，警告 %d" % (len(reports), error_count, warning_count))
        for report in reports:
            label = "第 %d 条" % (report["index"] + 1)
            if report["match_id2"] is not None:
                label += "（match_id2=%s）" % report["match_id2"]
            for message in report["errors"]:
                print("  [错误] %s %s" % (label, message))
            for message in report["warnings"]:
                print("  [警告] %s %s" % (label, message))

    if error_count:
        if args.json:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "mode": "validate",
                        "record_count": len(reports),
                        "errors": error_count,
                        "warnings": warning_count,
                        "records": reports,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        eprint("校验未通过，未发起任何请求。")
        return 1

    base_url = None
    if not args.dry_run:
        try:
            base_url = resolve_base_url(args.base_url)
            app_id, app_secret = credentials()
        except ConfigError as exc:
            eprint("配置错误：%s" % exc)
            return 2

    ledger_path = None if args.no_ledger else (args.ledger or default_ledger_path())
    duplicates: List[Dict[str, Any]] = []
    if ledger_path:
        duplicates = find_duplicates(ledger_path, records)
        if duplicates and not args.dry_run and not args.force:
            if args.json:
                print(
                    json.dumps(
                        {
                            "ok": False,
                            "mode": "submit",
                            "error": "duplicate_guard",
                            "duplicates": duplicates,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            else:
                for item in duplicates:
                    print(
                        "  [重复] match_id2=%s 已于 %s 成功同步"
                        % (item["match_id2"], item.get("previous_ts") or "未知时间")
                    )
            eprint("检测到可能重复入库，已阻止提交。确认需要重新同步时加 --force。")
            return 5
        if duplicates:
            for item in duplicates:
                eprint(
                    "提示：match_id2=%s 已有成功同步记录；%s"
                    % (
                        item["match_id2"],
                        "dry-run 不做拦截" if args.dry_run else "已按 --force 继续",
                    )
                )

    request_body = {"data": records}
    payload = json.dumps(request_body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    preview_base = (
        base_url
        or args.base_url
        or os.environ.get("INJURY_API_BASE_URL")
        or DEFAULT_BASE_URL
    )
    request_info = {
        "url": preview_base.rstrip("/") + ENDPOINT_PATH,
        "record_count": len(records),
        "payload_bytes": len(payload),
    }

    if args.dry_run:
        result = {
            "ok": True,
            "mode": "dry-run",
            "dry_run": True,
            "record_count": len(records),
            "validation": {
                "errors": 0,
                "warnings": warning_count,
                "records": reports,
            },
            "duplicates": duplicates,
            "request": request_info,
            "payload": request_body,
            "ledger": ledger_path,
        }
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print("\n待提交请求体：")
            print(json.dumps(request_body, ensure_ascii=False, indent=2))
            print("\ndry-run 通过，未发起请求。")
        return 0

    headers = {
        "app-id": app_id,
        "app-secret": app_secret,
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "User-Agent": "sports-injury-skill/%s" % SKILL_VERSION,
    }

    if not args.json:
        print("\n提交 %d 条记录 → %s" % (len(records), request_info["url"]))
        if args.show_payload:
            print(json.dumps(request_body, ensure_ascii=False, indent=2))

    try:
        status, text, _body = http_post_json(
            base_url, payload, headers, args.timeout, args.retries
        )
    except (ConnectionError, OSError) as exc:
        eprint("请求失败：%s" % exc)
        if args.json:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "mode": "submit",
                        "error": "network",
                        "message": str(exc)[:500],
                        "request": request_info,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        return 3

    response = response_verdict(status, text)
    ledger_written = None
    if ledger_path:
        ledger_written = append_ledger(ledger_path, records, response)

    if not args.json:
        marker = "成功" if response["ok"] else "失败"
        verified = "已校验" if response["verified"] else "未校验"
        print(
            "HTTP %d · errcode=%s · %s（%s）"
            % (response["http_status"], response["errcode"], marker, verified)
        )
        if response["message"]:
            print("消息：%s" % response["message"])
        per_record = response.get("per_record")
        if per_record:
            print(
                "逐条结果：成功 %d，失败 %d，未知 %d"
                % (per_record["ok"], per_record["failed"], per_record["unknown"])
            )
            for item in per_record["failed_items"]:
                print("  失败项：%s" % json.dumps(item, ensure_ascii=False)[:500])
        if not response["ok"] and response["body_excerpt"]:
            print("响应摘录：%s" % response["body_excerpt"][:500])
        if ledger_path:
            print("同步台账：%s" % ("已写入" if ledger_written else "写入失败（见 stderr）"))
        print("\n结果：%s" % ("全部成功" if response["ok"] else "存在失败"))

    if args.json:
        print(
            json.dumps(
                {
                    "ok": response["ok"],
                    "mode": "submit",
                    "dry_run": False,
                    "record_count": len(records),
                    "validation": {
                        "errors": 0,
                        "warnings": warning_count,
                        "records": reports,
                    },
                    "duplicates": duplicates,
                    "request": request_info,
                    "response": response,
                    "ledger": {"path": ledger_path, "written": ledger_written},
                    "payload": request_body if args.show_payload else None,
                },
                ensure_ascii=False,
                indent=2,
            )
        )

    return 0 if response["ok"] else 3


if __name__ == "__main__":
    sys.exit(main())
