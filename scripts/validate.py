#!/usr/bin/env python3
"""校验 dist 产物：客户端能解析 + 值本身合法。

分两层：
1. 格式层：egern/clash 是 YAML、sing-box 是 JSON、surge/loon/qx 是纯文本列表。
2. 值层（与格式无关）：IP/CIDR 用 ipaddress 校验、正则用 re 编译、域名按 DNS 语法检查、
   通配符按 wc2re 转换后编译。值层只对「确定非法」的报错，可疑但客户端能吃的只 warn。

自检：--self-test（以及每次运行的默认前置检查）保证校验器自己不会误杀合法内容，
例如 IPv6、`::`、带端口的域名、含逗号的正则、以 % 或 * 开头的 UA 规则。
"""
import ipaddress
import json
import pathlib
import re
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"

SURGE_KINDS = {
    "DOMAIN-SUFFIX", "DOMAIN", "DOMAIN-KEYWORD", "DOMAIN-REGEX", "DOMAIN-WILDCARD",
    "URL-REGEX", "USER-AGENT", "IP-CIDR", "IP-CIDR6",
}
QX_KINDS = {"HOST-SUFFIX", "HOST", "HOST-KEYWORD", "URL-REGEX", "IP-CIDR", "IP6-CIDR"}
LIST_KINDS = SURGE_KINDS | QX_KINDS
IP_KINDS = {"IP-CIDR": 4, "IP-CIDR6": 6, "IP6-CIDR": 6}
DOMAIN_KINDS = {"DOMAIN-SUFFIX", "DOMAIN", "HOST-SUFFIX", "HOST"}
REGEX_KINDS = {"DOMAIN-REGEX", "URL-REGEX"}
EGERN_KEYS = {
    "domain_set": "DOMAIN", "domain_suffix_set": "DOMAIN-SUFFIX",
    "domain_keyword_set": "DOMAIN-KEYWORD", "domain_regex_set": "DOMAIN-REGEX",
    "domain_wildcard_set": "DOMAIN-WILDCARD", "url_regex_set": "URL-REGEX",
    "user_agent_set": "USER-AGENT", "ip_cidr_set": "IP-CIDR", "ip_cidr6_set": "IP-CIDR6",
}

_LABEL = re.compile(r"^(?!-)[A-Za-z0-9_-]{1,63}(?<!-)$")


def wc2re(pattern):
    """与 build.py 保持一致：* → [^.]*，? → [^.]"""
    out, i = [], 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            out.append("[^.]*")
        elif ch == "?":
            out.append("[^.]")
        else:
            out.append(re.escape(ch))
        i += 1
    return "".join(out)


def check_value(kind, val, where, errs, warns):
    if not isinstance(val, str) or not val.strip():
        return errs.append(f"{where}: 空值或非字符串 {val!r}")
    if "\n" in val or "\r" in val:
        return errs.append(f"{where}: 含换行 {val!r}")

    if kind in IP_KINDS:
        try:
            net = ipaddress.ip_network(val, strict=False)
        except ValueError:
            return errs.append(f"{where}: 非法 IP/CIDR {val!r}")
        if net.version != IP_KINDS[kind]:
            warns.append(f"{where}: {kind} 里是 v{net.version} 地址 {val!r}")
        return

    if kind in REGEX_KINDS:
        try:
            re.compile(val)
        except re.error as exc:
            return errs.append(f"{where}: 正则无法编译 {val!r} — {exc}")
        return

    if kind == "DOMAIN-WILDCARD":
        if not re.fullmatch(r"[\w.*?\-]+", val):
            return errs.append(f"{where}: 通配符含非法字符 {val!r}")
        try:
            re.compile(wc2re(val))
        except re.error:
            return errs.append(f"{where}: 通配符转正则失败 {val!r}")
        return

    if kind == "DOMAIN-KEYWORD" or kind == "HOST-KEYWORD":
        if not val.strip():
            errs.append(f"{where}: 空关键字")
        return

    if kind in DOMAIN_KINDS:
        host = val.lstrip(".")
        if len(host) > 253:
            return errs.append(f"{where}: 域名超长 {val!r}")
        for label in host.split("."):
            if not label:
                return errs.append(f"{where}: 空标签 {val!r}")
            if not _LABEL.match(label):
                if not label.isascii():
                    warns.append(f"{where}: 非 ASCII（IDN）标签 {val!r}")
                elif "_" in label:
                    warns.append(f"{where}: 标签含下划线 {val!r}")
                else:
                    errs.append(f"{where}: 非法标签 {label!r}（来自 {val!r}）")
        return
    # USER-AGENT 等自由文本：只要非空即可


def split_list_line(line):
    """类型,值[,no-resolve]。值本身可能含逗号（正则/UA），所以只按前两个逗号切。"""
    kind, sep, rest = line.partition(",")
    kind, rest = kind.strip(), rest.strip()
    if not sep or not rest:
        return kind, None, False
    no_resolve = rest.endswith(",no-resolve")
    if no_resolve:
        rest = rest[: -len(",no-resolve")]
    elif "," in rest and rest.rsplit(",", 1)[1].strip() != "no-resolve":
        # 末段不是 no-resolve，说明逗号属于值本身，保留原样
        pass
    return kind, rest.strip(), no_resolve


def check_list(path, kind_filter, errs, warns):
    rel = path.relative_to(ROOT)
    for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        kind, val, _ = split_list_line(line)
        where = f"{rel}:{no}"
        if kind not in LIST_KINDS or kind not in kind_filter:
            errs.append(f"{where}: 未知或不匹配的规则类型 {kind!r}")
            continue
        if val is None:
            errs.append(f"{where}: 缺少值 {line[:60]!r}")
            continue
        check_value(kind, val, where, errs, warns)


def check_egern(path, errs, warns):
    rel = path.relative_to(ROOT)
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return errs.append(f"{rel}: YAML 解析失败 — {str(exc).splitlines()[0]}")
    if not isinstance(doc, dict) or not doc:
        return errs.append(f"{rel}: 顶层不是非空映射")
    for key, vals in doc.items():
        where = f"{rel}: {key}"
        if key not in EGERN_KEYS:
            errs.append(f"{where} 是未知键")
            continue
        if not isinstance(vals, list):
            errs.append(f"{where} 不是列表")
            continue
        for idx, val in enumerate(vals, 1):
            if not isinstance(val, str):
                errs.append(f"{where}[{idx}]: YAML 解析成了 {type(val).__name__}（漏了引号）{val!r}")
                continue
            check_value(EGERN_KEYS[key], val, f"{where}[{idx}]", errs, warns)


def check_clash(path, errs, warns):
    rel = path.relative_to(ROOT)
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return errs.append(f"{rel}: YAML 解析失败 — {str(exc).splitlines()[0]}")
    payload = (doc or {}).get("payload") if isinstance(doc, dict) else None
    if not isinstance(payload, list) or not payload:
        return errs.append(f"{rel}: payload 缺失或为空")
    for idx, item in enumerate(payload, 1):
        kind, val, _ = split_list_line(str(item))
        if kind not in LIST_KINDS:
            errs.append(f"{rel}: payload[{idx}] 未知规则类型 {item!r}")
        elif val is None:
            errs.append(f"{rel}: payload[{idx}] 缺少值 {item!r}")
        else:
            check_value(kind, val, f"{rel}: payload[{idx}]", errs, warns)


def check_json(path, errs, warns):
    rel = path.relative_to(ROOT)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return errs.append(f"{rel}: JSON 解析失败 — {exc}")
    if not isinstance(doc, dict) or doc.get("version") != 1 or not isinstance(doc.get("rules"), list):
        return errs.append(f"{rel}: 不是 version=1 的 rule-set")
    for rule in doc["rules"]:
        for cidr in rule.get("ip_cidr", []):
            try:
                ipaddress.ip_network(cidr, strict=False)
            except ValueError:
                errs.append(f"{rel}: 非法 ip_cidr {cidr!r}")
        for rx in rule.get("domain_regex", []):
            try:
                re.compile(rx)
            except re.error as exc:
                errs.append(f"{rel}: 非法 domain_regex {rx!r} — {exc}")


def self_test():
    """合法内容必须放过、确定非法必须拦住 —— 防止校验器自己误杀。"""
    must_pass = [
        ("IP-CIDR6", "2001:db8::/32"), ("IP-CIDR6", "::1/128"), ("IP-CIDR6", "2402:4e00:1900:1700:0:9554:1ad9:c3a/128"),
        ("IP-CIDR", "1.2.3.4/32"), ("DOMAIN-SUFFIX", "example.com"), ("DOMAIN-SUFFIX", "cn"),
        ("DOMAIN", "no"), ("DOMAIN", "on"), ("DOMAIN-SUFFIX", "xn--fiqs8s"), ("DOMAIN-SUFFIX", "foo_bar.com"),
        ("DOMAIN-WILDCARD", "*.example.com"), ("DOMAIN-WILDCARD", "example.com"), ("DOMAIN-WILDCARD", "a?c.com"),
        ("URL-REGEX", r"^https://a\.com/x,y"), ("URL-REGEX", r"^https?://(www.)?youtube.com/api/timedtext"),
        ("DOMAIN-REGEX", r"^ad\.|^ads\."), ("USER-AGENT", "AppStore*"), ("USER-AGENT", "%e4%ba%91%e7%ab%af*"),
        ("USER-AGENT", "*com.google.drive*"), ("USER-AGENT", "prime video*"), ("DOMAIN-SUFFIX", "localhost"),
    ]
    must_fail = [
        ("IP-CIDR", "1.2.3.999/32"), ("IP-CIDR", "not-an-ip"), ("DOMAIN-REGEX", "("),
        ("DOMAIN-SUFFIX", "bad_domain-.com"), ("USER-AGENT", ""), ("IP-CIDR6", "1.2.3.4/32"),
    ]
    bad = []
    for kind, val in must_pass:
        e, w = [], []
        check_value(kind, val, "self-test", e, w)
        if e:
            bad.append(f"误杀 {kind},{val} → {e[0]}")
    for kind, val in must_fail:
        e, w = [], []
        check_value(kind, val, "self-test", e, w)
        if not e and not w:
            bad.append(f"漏放 {kind},{val}")
    return bad


def main(argv):
    errs, warns = [], []
    for problem in self_test():
        errs.append(f"self-test: {problem}")
    if "--self-test" in argv:
        for e in errs:
            print("  !!", e)
        print("自检通过" if not errs else "自检失败")
        return 1 if errs else 0

    checked = 0
    for path in sorted(DIST.rglob("*")):
        if not path.is_file() or path.name.startswith("."):
            continue
        checked += 1
        if path.parent.name == "egern":
            check_egern(path, errs, warns)
        elif path.parent.name == "clash":
            check_clash(path, errs, warns)
        elif path.parent.name == "sing-box":
            check_json(path, errs, warns)
        elif path.suffix == ".list":
            kinds = QX_KINDS if path.parent.name == "quantumultx" else SURGE_KINDS
            check_list(path, kinds, errs, warns)

    for w in warns[:10]:
        print("  ~~", w)
    if len(warns) > 10:
        print(f"  ~~ 另有 {len(warns) - 10} 条告警")
    for e in errs[:40]:
        print("  !!", e)
    if errs:
        print(f"产物校验失败：{len(errs)} 处问题（共检查 {checked} 个文件）")
        return 1
    print(f"产物校验通过：{checked} 个文件（格式 + 值）"
          + (f"，{len(warns)} 条告警" if warns else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
