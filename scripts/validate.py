#!/usr/bin/env python3
"""校验 dist 产物：写出来的文件必须能被客户端真正解析。

事故背景（2026-12-02）：egern 产物里的 UA/通配符条目以 % 或 * 开头且没加引号，
% 被 YAML 当成指令、* 被当成 alias，整份规则集解析失败，Egern 一条也没加载，
谷歌流量掉到兜底类目。build.py 已经会转义，这里再做一道全格式门禁。
"""
import json
import pathlib
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"

LIST_KINDS = {
    "DOMAIN-SUFFIX", "DOMAIN", "DOMAIN-KEYWORD", "DOMAIN-REGEX", "DOMAIN-WILDCARD",
    "URL-REGEX", "USER-AGENT", "IP-CIDR", "IP-CIDR6",
    "HOST-SUFFIX", "HOST", "HOST-KEYWORD", "IP6-CIDR",
}
EGERN_KEYS = {
    "domain_set", "domain_suffix_set", "domain_keyword_set", "domain_regex_set",
    "domain_wildcard_set", "url_regex_set", "user_agent_set", "ip_cidr_set", "ip_cidr6_set",
}


def check_egern(path, errs):
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return errs.append(f"{path.relative_to(ROOT)}: YAML 解析失败 — {str(exc).splitlines()[0]}")
    if not isinstance(doc, dict) or not doc:
        return errs.append(f"{path.relative_to(ROOT)}: 顶层不是非空映射")
    for key, vals in doc.items():
        where = f"{path.relative_to(ROOT)}: {key}"
        if key not in EGERN_KEYS:
            errs.append(f"{where} 是未知键")
        elif not isinstance(vals, list):
            errs.append(f"{where} 不是列表")
        else:
            for val in vals:
                if not isinstance(val, str) or not val.strip():
                    errs.append(f"{where} 有非法条目 {val!r}")


def check_clash(path, errs):
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return errs.append(f"{path.relative_to(ROOT)}: YAML 解析失败 — {str(exc).splitlines()[0]}")
    payload = (doc or {}).get("payload") if isinstance(doc, dict) else None
    if not isinstance(payload, list) or not payload:
        return errs.append(f"{path.relative_to(ROOT)}: payload 缺失或为空")
    for item in payload:
        kind = str(item).split(",")[0]
        if kind not in LIST_KINDS:
            errs.append(f"{path.relative_to(ROOT)}: 未知规则类型 {item!r}")


def check_json(path, errs):
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return errs.append(f"{path.relative_to(ROOT)}: JSON 解析失败 — {exc}")
    if not isinstance(doc, dict) or doc.get("version") != 1 or not isinstance(doc.get("rules"), list):
        return errs.append(f"{path.relative_to(ROOT)}: 不是 version=1 的 rule-set")


def check_list(path, errs):
    for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(",")]
        if parts[0] not in LIST_KINDS or not parts[1] or len(parts) > 3:
            errs.append(f"{path.relative_to(ROOT)}:{no}: 非法行 {line[:60]}")
            return


def main():
    errs, checked = [], 0
    for path in sorted(DIST.rglob("*")):
        if not path.is_file() or path.name.startswith("."):
            continue
        checked += 1
        if path.parent.name == "egern":
            check_egern(path, errs)
        elif path.parent.name == "clash":
            check_clash(path, errs)
        elif path.parent.name == "sing-box":
            check_json(path, errs)
        elif path.suffix == ".list":
            check_list(path, errs)

    for err in errs[:40]:
        print("  !!", err)
    if errs:
        print(f"产物校验失败：{len(errs)} 处问题（共检查 {checked} 个文件）")
        return 1
    print(f"产物格式校验通过：{checked} 个文件（egern/clash YAML、sing-box JSON、列表语法）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
