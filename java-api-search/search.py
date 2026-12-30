#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按 URL 路径搜索 Java Controller 接口（Spring MVC 注解）。

输出给 Winc Quick Open 的格式：每行 value<TAB>label<TAB>detail。
value 为 绝对路径:行号，供 open.py 打开。

解析器是一个轻量的 Java 词法扫描 + 注解解析：
  * 忽略注释和字符串外的代码，不会把被 /* */ 或 // 注释掉的映射当成接口；
  * 支持 @RequestMapping/@GetMapping/@PostMapping/@PutMapping/@DeleteMapping/@PatchMapping；
  * 支持类级别 @RequestMapping 前缀（含多路径数组）、方法级多路径；
  * 支持 value/path 属性、字符串拼接常量、多行注解；
  * 跳过 @FeignClient 接口。
结果按项目根目录缓存，文件 mtime/size 变化时只重新解析改动的文件。
"""

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile

INDEX_VERSION = 4

MAPPING_ANNOTATIONS = {
    "GetMapping": "GET",
    "PostMapping": "POST",
    "PutMapping": "PUT",
    "DeleteMapping": "DELETE",
    "PatchMapping": "PATCH",
    "RequestMapping": None,  # HTTP 方法从 method 属性取
}

SKIP_DIRS = {
    ".git", ".svn", ".hg", ".idea", ".gradle", ".mvn", ".winc",
    "target", "build", "out", "dist", "node_modules", ".next", ".nuxt",
    "bin", "obj",
}

MODIFIERS = {
    "public", "private", "protected", "static", "final", "abstract", "sealed",
    "non-sealed", "strictfp", "synchronized", "native", "transient", "volatile",
    "default",
}

# ---------------------------------------------------------------------------
# 词法
# ---------------------------------------------------------------------------


def tokenize(text):
    """返回 [(kind, value, line)]，kind: id | str | sym。忽略注释。"""
    tokens = []
    i = 0
    n = len(text)
    line = 1
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if c in " \t\r\f\v﻿":
            i += 1
            continue
        # 注释
        if c == "/" and i + 1 < n:
            nc = text[i + 1]
            if nc == "/":
                j = text.find("\n", i + 2)
                i = n if j < 0 else j
                continue
            if nc == "*":
                j = text.find("*/", i + 2)
                if j < 0:
                    line += text.count("\n", i)
                    i = n
                else:
                    line += text.count("\n", i, j + 2)
                    i = j + 2
                continue
        # 字符串
        if c == '"':
            start_line = line
            i += 1
            buf = []
            while i < n:
                ch = text[i]
                if ch == '"':
                    i += 1
                    break
                if ch == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt == "u" and i + 5 < n:
                        hexs = text[i + 2:i + 6]
                        try:
                            buf.append(chr(int(hexs, 16)))
                            i += 6
                            continue
                        except ValueError:
                            pass
                    mapping = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "'": "'", "\\": "\\", "b": "\b", "f": "\f"}
                    if nxt == "\n":
                        line += 1
                        i += 2
                        continue
                    buf.append(mapping.get(nxt, nxt))
                    i += 2
                    continue
                if ch == "\n":
                    line += 1
                buf.append(ch)
                i += 1
            tokens.append(("str", "".join(buf), start_line))
            continue
        # 字符字面量
        if c == "'":
            start_line = line
            i += 1
            while i < n:
                ch = text[i]
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == "\n":
                    line += 1
                if ch == "'":
                    i += 1
                    break
                i += 1
            tokens.append(("str", "", start_line))
            continue
        # 标识符
        if c.isalpha() or c in "_$":
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] in "_$"):
                j += 1
            tokens.append(("id", text[i:j], line))
            i = j
            continue
        # 数字（注解里基本用不到，跳过即可）
        if c.isdigit():
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] in "._"):
                j += 1
            tokens.append(("num", text[i:j], line))
            i = j
            continue
        tokens.append(("sym", c, line))
        i += 1
    return tokens


# ---------------------------------------------------------------------------
# 注解与表达式解析
# ---------------------------------------------------------------------------


def annotation_name(tokens):
    """tokens 为 '@' 之后的标识符链，取最后一段。"""
    return tokens[-1] if tokens else ""


def parse_annotation(tokens, idx):
    """tokens[idx] 是 '@'。返回 (annotation | None, next_idx)。"""
    n = len(tokens)
    j = idx + 1
    parts = []
    if j < n and tokens[j][0] == "id":
        parts.append(tokens[j][1])
        j += 1
        while j + 1 < n and tokens[j][1] == "." and tokens[j + 1][0] == "id":
            parts.append(tokens[j + 1][1])
            j += 2
    if not parts:
        return None, idx + 1
    ann = {"name": parts[-1], "line": tokens[idx][2], "args": None}
    if j < n and tokens[j][1] == "(":
        depth = 0
        k = j
        while k < n:
            v = tokens[k][1] if tokens[k][0] == "sym" else None
            if v == "(":
                depth += 1
            elif v == ")":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        ann["args"] = tokens[j + 1:k]
        j = k + 1
    return ann, j


def split_top_level(tokens, sep=","):
    parts = []
    cur = []
    depth = 0
    for t in tokens:
        v = t[1] if t[0] == "sym" else None
        if v in ("(", "[", "{"):
            depth += 1
        elif v in (")", "]", "}"):
            depth -= 1
        if v == sep and depth == 0:
            parts.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur or parts:
        parts.append(cur)
    return [p for p in parts if p]


def parse_attrs(args):
    attrs = {}
    for seg in split_top_level(args or []):
        if len(seg) >= 2 and seg[0][0] == "id" and seg[1][0] == "sym" and seg[1][1] == "=":
            attrs.setdefault(seg[0][1], seg[2:])
        else:
            attrs.setdefault("value", seg)
    return attrs


def eval_string_expr(expr, constants, depth=0):
    """计算字符串字面量与常量用 + 拼接的表达式；无法求值返回 None。"""
    if depth > 16 or not expr:
        return None
    # 去掉整体包裹的括号
    while len(expr) >= 2 and expr[0][1] == "(" and expr[-1][1] == ")":
        expr = expr[1:-1]
    parts = split_top_level(expr, "+")
    if not parts:
        return None
    out = []
    for part in parts:
        if not part:
            return None
        while len(part) >= 2 and part[0][1] == "(" and part[-1][1] == ")":
            part = part[1:-1]
        if len(part) == 1 and part[0][0] == "str":
            out.append(part[0][1])
            continue
        # 标识符 / 限定名常量
        if all(t[0] == "id" or t[1] == "." for t in part):
            full = "".join(t[1] for t in part)
            last = part[-1][1]
            val = constants.get(full)
            if val is None:
                val = constants.get(last)
            if val is None:
                return None
            out.append(val)
            continue
        val = eval_string_expr(part, constants, depth + 1)
        if val is None:
            return None
        out.append(val)
    return "".join(out)


def parse_path_values(expr, constants):
    """解析 value/path 的属性表达式，返回路径列表（至少 ['']）。"""
    if expr is None:
        return [""]
    # {a, b} 数组
    if len(expr) >= 2 and expr[0][1] == "{" and expr[-1][1] == "}":
        items = split_top_level(expr[1:-1])
        vals = []
        for it in items:
            v = eval_string_expr(it, constants)
            if v is not None:
                vals.append(v)
        return vals if vals else None
    v = eval_string_expr(expr, constants)
    if v is None:
        return None
    return [v]


def collect_constants(tokens):
    """收集 static final String 常量（支持简单拼接、引用其他常量）。"""
    raw = {}
    n = len(tokens)
    for i in range(n - 4):
        if tokens[i][0] != "id" or tokens[i][1] != "String":
            continue
        # 前面若干 token 包含 static 和 final
        prev = [t[1] for t in tokens[max(0, i - 4):i] if t[0] == "id"]
        if "static" not in prev or "final" not in prev:
            continue
        if tokens[i + 1][0] != "id" or tokens[i + 2][1] != "=":
            continue
        name = tokens[i + 1][1]
        j = i + 3
        expr = []
        while j < n and not (tokens[j][0] == "sym" and tokens[j][1] == ";"):
            expr.append(tokens[j])
            j += 1
        raw[name] = expr
    constants = {}
    for _ in range(5):
        changed = False
        for name, expr in raw.items():
            if name in constants:
                continue
            v = eval_string_expr(expr, constants)
            if v is not None:
                constants[name] = v
                changed = True
        if not changed:
            break
    return constants


def extract_mapping(ann, constants):
    """返回 (paths, methods) 或 None。"""
    kind = ann["name"]
    if kind not in MAPPING_ANNOTATIONS:
        return None
    attrs = parse_attrs(ann["args"])
    expr = attrs.get("value")
    if expr is None:
        expr = attrs.get("path")
    paths = parse_path_values(expr, constants)
    if not paths:
        return None
    fixed = MAPPING_ANNOTATIONS[kind]
    if fixed:
        methods = [fixed]
    else:
        methods = []
        mt = attrs.get("method")
        if mt:
            for k in range(len(mt) - 1):
                if mt[k][0] == "id" and mt[k + 1][0] == "sym" and mt[k + 1][1] == "." \
                        and k + 2 < len(mt) and mt[k + 2][0] == "id" \
                        and mt[k][1] == "RequestMethod":
                    methods.append(mt[k + 2][1].upper())
        if not methods:
            methods = ["ANY"]
    return paths, methods


def join_path(base, sub):
    base = (base or "").strip()
    sub = (sub or "").strip()
    if base and not base.startswith("/"):
        base = "/" + base
    if sub and not sub.startswith("/"):
        sub = "/" + sub
    if not base:
        path = sub or "/"
    elif not sub or sub == "/":
        path = base
    else:
        path = base.rstrip("/") + "/" + sub.lstrip("/")
    if not path.startswith("/"):
        path = "/" + path
    # Spring 会把连续斜杠规范化；这里只折叠类前缀拼接产生的重复斜杠，不动路径内部
    path = re.sub(r"/{2,}", "/", path)
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    return path or "/"


def guess_member_name(tokens, idx):
    n = len(tokens)
    j = idx
    steps = 0
    while j < n and steps < 40:
        t = tokens[j]
        if t[0] == "sym":
            if t[1] == "(":
                if j > idx and tokens[j - 1][0] == "id":
                    return tokens[j - 1][1]
                return ""
            if t[1] in (";", "=", "{", "}"):
                return ""
        j += 1
        steps += 1
    return ""


# ---------------------------------------------------------------------------
# 单文件解析
# ---------------------------------------------------------------------------


def parse_java(text):
    tokens = tokenize(text)
    if not tokens:
        return []
    constants = collect_constants(tokens)
    endpoints = []
    # 栈帧：{"class": bool, "base": [..], "controller": bool}
    stack = []
    pending = []
    i = 0
    n = len(tokens)
    while i < n:
        kind, val, line = tokens[i]

        if kind == "sym" and val == "@":
            ann, ni = parse_annotation(tokens, i)
            if ann is not None:
                pending.append(ann)
            i = ni
            continue

        # package / import 语句
        if kind == "id" and val in ("package", "import") and not stack:
            j = i
            while j < n and not (tokens[j][0] == "sym" and tokens[j][1] == ";"):
                j += 1
            pending = []
            i = j + 1
            continue

        # 类声明
        if kind == "id" and val in ("class", "interface", "enum", "record") \
                and not (i > 0 and tokens[i - 1][1] == "."):
            # 找到类体 {
            j = i + 1
            while j < n and not (tokens[j][0] == "sym" and tokens[j][1] == "{"):
                j += 1
            base = [""]
            has_feign = False
            has_stereotype = False
            has_class_mapping = False
            for a in pending:
                if a["name"] == "FeignClient":
                    has_feign = True
                if a["name"] in ("RestController", "Controller"):
                    has_stereotype = True
                if a["name"] == "RequestMapping":
                    res = extract_mapping(a, constants)
                    if res and res[0]:
                        has_class_mapping = True
                        base = [p if p.startswith("/") else "/" + p for p in res[0]]
                        base = [re.sub(r"/{2,}", "/", p) or "/" for p in base]
            # 只保留 Spring MVC 控制器：@RestController/@Controller，或有类级 @RequestMapping
            is_controller = (not has_feign) and (has_stereotype or has_class_mapping)
            stack.append({"class": True, "base": base, "controller": is_controller})
            pending = []
            i = j + 1
            continue

        if kind == "sym" and val == "{":
            stack.append({"class": False})
            pending = []
            i += 1
            continue

        if kind == "sym" and val == "}":
            if stack:
                stack.pop()
            pending = []
            i += 1
            continue

        if kind == "sym" and val == ";":
            pending = []
            i += 1
            continue

        # 修饰符保留 pending 注解
        if kind == "id" and val in MODIFIERS:
            i += 1
            continue

        # 成员声明开始：消费掉挂在成员上的注解
        if pending:
            if stack and stack[-1].get("class"):
                frame = stack[-1]
                if frame.get("controller", True):
                    handler = guess_member_name(tokens, i)
                    for a in pending:
                        res = extract_mapping(a, constants)
                        if not res:
                            continue
                        paths, methods = res
                        for bp in frame["base"]:
                            for p in paths:
                                full = join_path(bp, p)
                                for m in methods:
                                    endpoints.append({
                                        "path": full,
                                        "method": m,
                                        "line": a["line"],
                                        "handler": handler,
                                    })
            pending = []
            i += 1
            continue

        i += 1
    return endpoints


# ---------------------------------------------------------------------------
# 索引与缓存
# ---------------------------------------------------------------------------


def cache_dir():
    if sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Caches")
    elif os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    else:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    path = os.path.join(base, "winc-java-api-search")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        path = os.path.join(tempfile.gettempdir(), "winc-java-api-search")
        os.makedirs(path, exist_ok=True)
    return path


def iter_java_files(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            if fn.endswith(".java"):
                yield os.path.join(dirpath, fn)


def build_index(root):
    root = os.path.realpath(root)
    key = hashlib.sha1(root.encode("utf-8")).hexdigest()[:16]
    cpath = os.path.join(cache_dir(), key + ".json")
    cache = None
    try:
        with open(cpath, "r", encoding="utf-8") as f:
            cache = json.load(f)
        if not isinstance(cache, dict) or cache.get("version") != INDEX_VERSION \
                or cache.get("root") != root:
            cache = None
    except (OSError, ValueError):
        cache = None
    old_files = (cache or {}).get("files", {})

    files = {}
    changed = cache is None
    for abs_path in iter_java_files(root):
        rel = os.path.relpath(abs_path, root)
        try:
            st = os.stat(abs_path)
        except OSError:
            continue
        prev = old_files.get(rel)
        if prev and prev.get("mtime") == st.st_mtime_ns and prev.get("size") == st.st_size:
            files[rel] = prev
            continue
        changed = True
        eps = []
        try:
            with open(abs_path, "rb") as f:
                data = f.read()
            if b"Mapping" in data:
                text = data.decode("utf-8-sig", errors="replace")
                eps = parse_java(text)
        except OSError:
            pass
        files[rel] = {"mtime": st.st_mtime_ns, "size": st.st_size, "endpoints": eps}

    if changed or set(files) != set(old_files):
        payload = {"version": INDEX_VERSION, "root": root, "files": files}
        tmp = cpath + ".%d.tmp" % os.getpid()
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, cpath)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    endpoints = []
    for rel, info in files.items():
        for ep in info.get("endpoints", []):
            item = dict(ep)
            item["file"] = os.path.join(root, rel)
            item["basename"] = os.path.basename(rel)
            endpoints.append(item)
    return endpoints


# ---------------------------------------------------------------------------
# 搜索排序
# ---------------------------------------------------------------------------


def is_subsequence(needle, hay):
    it = iter(hay)
    return all(ch in it for ch in needle)


def score_endpoint(ep, q_lower, q_path, req_method):
    method = ep["method"]
    if req_method and method != req_method and method != "ANY":
        return None
    path = ep["path"]
    p = path.lower()
    if not q_lower:
        return 0
    p_norm = p.strip("/")
    q_norm = q_path.strip("/")
    if not q_norm:
        # 只输入了 HTTP 方法
        return 500 if req_method else None
    score = None
    if p_norm == q_norm:
        score = 1000
    elif p_norm.endswith("/" + q_norm):
        score = 860 - min(len(p_norm) - len(q_norm), 60)
    elif p_norm.endswith(q_norm):
        score = 840 - min(len(p_norm) - len(q_norm), 60)
    elif q_norm in p_norm:
        pos = p_norm.find(q_norm)
        score = 700 - min(pos, 50) - min(len(p_norm) - len(q_norm), 60)
    else:
        combined = (method.lower() + " " + p_norm)
        toks = [t for t in re.split(r"[\s/]+", q_lower) if t]
        if toks and all(t in combined for t in toks):
            score = 450
        elif len(q_norm) >= 3 and is_subsequence(q_norm, p_norm):
            score = 150
    if score is None:
        return None
    if req_method and method == req_method:
        score += 20
    return score


def search(endpoints, query):
    q = (query or "").strip()
    q_lower = q.lower()
    req_method = None
    q_path = q_lower
    m = re.match(r"^(get|post|put|delete|patch|head|options|any)\s+(.+)$", q_lower)
    if m:
        req_method = m.group(1).upper()
        q_path = m.group(2).strip()
        if req_method == "ANY":
            req_method = None
    ranked = []
    for ep in endpoints:
        sc = score_endpoint(ep, q_lower, q_path, req_method)
        if sc is None:
            continue
        ranked.append((-sc, len(ep["path"]), ep["path"].lower(), ep["method"], ep["file"], ep["line"], ep))
    ranked.sort(key=lambda x: x[:6])
    limit = 300 if q else 1200
    return [x[6] for x in ranked[:limit]]


def sanitize(s):
    return re.sub(r"[\t\r\n]+", " ", str(s))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="")
    ap.add_argument("--query", default="")
    args = ap.parse_args()
    root = (args.root or "").strip()
    if not root or root == "${project:root}" or not os.path.isdir(root):
        return 0
    try:
        endpoints = build_index(root)
        results = search(endpoints, args.query)
    except Exception as e:  # 不让 picker 卡住，失败时无结果
        sys.stderr.write("java-api-search: %s\n" % e)
        return 0
    out = []
    for ep in results:
        method = ep["method"]
        label = "%s %s" % (method, ep["path"])
        detail = "%s:%d" % (ep["basename"], ep["line"])
        value = "%s:%d" % (ep["file"], ep["line"])
        out.append("%s\t%s\t%s" % (sanitize(value), sanitize(label), sanitize(detail)))
    if out:
        try:
            sys.stdout.write("\n".join(out) + "\n")
        except BrokenPipeError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
