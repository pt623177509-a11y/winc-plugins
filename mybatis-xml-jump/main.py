#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MyBatis XML 跳转：从 Java 里的 baseMapper.xxx / mapperField.xxx 跳到 XML 的 id 行。

Winc 代码插件协议：stdin/stdout 上 Content-Length 帧的 JSON-RPC 2.0。
键盘动作由 plugin.json 的 main:<id>.jump 触发，收到 winc/action 后：
  1. winc/getEditor 读当前 Java 文本与光标；
  2. 解析光标所在的 接收者.方法( 调用，结合 ServiceImpl<Mapper, T> 或字段声明得到 Mapper 接口；
  3. 按 Mapper 的全限定名匹配 XML 的 namespace，定位 id=方法名 的标签行；
  4. winc/openFile 定位打开 XML。
"""

import json
import os
import re
import subprocess
import sys
import time

DEBUG_LOG = None  # 调试时可改为 "/tmp/mybatis_xml_jump_debug.log"

SKIP_DIRS = {
    ".git", ".svn", ".hg", ".idea", ".gradle", ".mvn", ".winc",
    "target", "build", "out", "dist", "node_modules", ".next", ".nuxt",
    "bin", "obj",
}

STMT_RE_TEMPLATE = r"<\s*(select|insert|update|delete|sql)\b[^>]*?\bid\s*=\s*[\"']{method}[\"']"
NS_RE = re.compile(r"<\s*mapper\b[^>]*?\bnamespace\s*=\s*[\"']([^\"']+)[\"']", re.S)
PKG_RE = re.compile(r"^\s*package\s+([A-Za-z_$][\w$.]*)\s*;", re.M)

state = {
    "settings": {},
    "workspace": None,
    "next_id": 1,
    "index_root": None,
    "java_by_base": None,
    "xml_entries": None,
    # 当前跟随的 Mapper.java 文档：document id -> {target, revision, ...}
    "followed": {},
}


def debug(msg):
    if DEBUG_LOG:
        try:
            with open(DEBUG_LOG, "a", encoding="utf-8") as f:
                f.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
        except OSError:
            pass


# ---------------------------------------------------------------------------
# JSON-RPC 帧
# ---------------------------------------------------------------------------


def read_message():
    length = None
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None
        line = line.strip()
        if not line:
            break
        name, _, value = line.partition(b":")
        if name.lower() == b"content-length":
            length = int(value)
    if length is None:
        return None
    try:
        return json.loads(sys.stdin.buffer.read(length))
    except ValueError:
        return None


def write_message(obj):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
    sys.stdout.buffer.flush()


def notify(method, params):
    debug("notify %s %s" % (method, json.dumps(params, ensure_ascii=False)[:300]))
    write_message({"jsonrpc": "2.0", "method": method, "params": params})


def request(method, params):
    rid = state["next_id"]
    state["next_id"] += 1
    debug("request %s %d %s" % (method, rid, json.dumps(params, ensure_ascii=False)[:300]))
    write_message({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
    while True:
        msg = read_message()
        if msg is None:
            return None
        if "method" not in msg and msg.get("id") == rid:
            debug("response %d: %s" % (rid, json.dumps(msg, ensure_ascii=False)[:500]))
            if "error" in msg:
                return None
            return msg.get("result")
        # 等待回复期间的其它通知
        m = msg.get("method")
        if m == "winc/workspaceChanged":
            state["workspace"] = (msg.get("params") or {}).get("workspace")
        elif m == "winc/exit":
            return None
        elif m == "winc/settingsChanged":
            state["settings"] = (msg.get("params") or {}).get("settings", {})
        # 忽略其它通知，当前动作会继续


# ---------------------------------------------------------------------------
# Java 文本解析
# ---------------------------------------------------------------------------


def is_ident_char(ch):
    return ch.isalnum() or ch in "_$"


def line_offsets(text):
    starts = [0]
    pos = 0
    while True:
        j = text.find("\n", pos)
        if j < 0:
            break
        starts.append(j + 1)
        pos = j + 1
    return starts


def word_at(text, idx):
    n = len(text)
    idx = max(0, min(idx, n))
    if idx < n and is_ident_char(text[idx]):
        a = idx
        b = idx
    elif idx > 0 and is_ident_char(text[idx - 1]):
        a = idx - 1
        b = idx - 1
    else:
        return None, None
    while a > 0 and is_ident_char(text[a - 1]):
        a -= 1
    while b + 1 < n and is_ident_char(text[b + 1]):
        b += 1
    return text[a:b + 1], a


def find_call_at_line(line, cursor_col0):
    """在光标所在行查找包含光标的 `receiver.method(` 调用。返回 (receiver, method) 或 None。"""
    pattern = re.compile(r"(?:([A-Za-z_$][\w$]*)\s*\.\s*)?([A-Za-z_$][\w$]*)\s*\(")
    best = None
    for m in pattern.finditer(line):
        receiver = m.group(1)
        method = m.group(2)
        start, end = m.start(2), m.end(2)
        if start <= cursor_col0 <= end + 1:
            best = (receiver, method)
            break
        # 光标在参数或括号内时也允许
        if m.start() <= cursor_col0 <= m.end() and receiver:
            best = (receiver, method)
            break
    return best


def receiver_before(text, word_start):
    """word_start 前若是 `.`（可含空白），返回圆点前的接收者标识符。"""
    i = word_start - 1
    while i >= 0 and text[i].isspace():
        i -= 1
    if i < 0 or text[i] != ".":
        return None
    j = i - 1
    while j >= 0 and text[j].isspace():
        j -= 1
    if j < 0 or not is_ident_char(text[j]):
        return None
    end = j + 1
    while j >= 0 and is_ident_char(text[j]):
        j -= 1
    ident = text[j + 1:end]
    # this.baseMapper / super.baseMapper 统一成 baseMapper
    return ident


def enclosing_class_start(text, idx):
    start = None
    for m in re.finditer(r"\bclass\s+([A-Za-z_$][\w$]*)", text[:idx]):
        start = m.start()
    if start is None:
        for m in re.finditer(r"\bclass\s+([A-Za-z_$][\w$]*)", text):
            if m.start() <= idx:
                start = m.start()
    return start


def class_scope_end(text, start):
    # 下一个顶层 class/interface/enum/record（简单启发：下一个 class 声明）
    m = re.search(r"\bclass\s+[A-Za-z_$][\w$]*", text[start + 5:])
    if m:
        return start + 5 + m.start()
    return len(text)


def resolve_receiver_type(text, idx, receiver):
    if not receiver:
        return None
    if receiver in ("this", "super"):
        return None
    cls_start = enclosing_class_start(text, idx)
    if cls_start is None:
        return None
    cls_end = class_scope_end(text, cls_start)
    scope = text[cls_start:cls_end]
    debug("receiver=%s class_start=%s" % (receiver, cls_start))

    if receiver == "baseMapper":
        m = re.search(
            r"\bextends\s+(?:[A-Za-z_$][\w$]*\.)?(?:ServiceImpl|BaseServiceImpl|ServiceImplEx|AbstractServiceImpl)\s*<\s*([A-Za-z_$][\w$.]*)",
            scope,
        )
        if m:
            return m.group(1).split(".")[-1]
        # 兼容未使用 ServiceImpl 泛型的写法：private XxxMapper baseMapper;
    # 字段声明：Type receiver; 或 Type receiver = ...；允许泛型
    pat = re.compile(
        r"\b([A-Za-z_$][\w$.]*(?:\s*<[^;{}()]*>)?)\s+" + re.escape(receiver) + r"\s*(?:;|=)"
    )
    m = pat.search(scope)
    if m:
        typ = m.group(1)
        # 去掉泛型、数组
        typ = re.sub(r"<.*$", "", typ).strip()
        typ = typ.replace("[]", "").strip()
        # 排除修饰符/基本类型误匹配
        if typ not in ("private", "protected", "public", "static", "final", "volatile", "transient"):
            return typ.split(".")[-1]
    # 方法参数：Type receiver, 或 Type receiver)
    pat2 = re.compile(r"\b([A-Za-z_$][\w$.]*)\s+" + re.escape(receiver) + r"\s*[,)]")
    m = pat2.search(scope)
    if m:
        return m.group(1).split(".")[-1]
    # 接收者本身可能是类名（静态调用 XxxMapper.method）
    if receiver[:1].isupper():
        return receiver
    return None


# ---------------------------------------------------------------------------
# 项目索引：Mapper 接口与 XML namespace
# ---------------------------------------------------------------------------


def build_index(root):
    root = os.path.realpath(root)
    if state["index_root"] == root and state["java_by_base"] is not None:
        return
    java_by_base = {}
    xml_files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        # 跳过典型前端依赖目录
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            if fn.endswith(".java"):
                base = fn[:-5]
                java_by_base.setdefault(base, []).append(full)
            elif fn.endswith(".xml"):
                xml_files.append(full)
    state["index_root"] = root
    state["java_by_base"] = java_by_base
    state["xml_entries"] = None
    debug("index built root=%s java=%d xml=%d" % (root, len(java_by_base), len(xml_files)))


def load_xml_entries():
    if state["xml_entries"] is not None:
        return state["xml_entries"]
    entries = []
    for path in state.get("xml_files_cache", []):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        m = NS_RE.search(text)
        if m:
            entries.append((m.group(1), path, text))
    state["xml_entries"] = entries
    return entries


def get_xml_files(root):
    # build_index 已扫描，但未保存列表；重新收集一次很便宜，这里缓存
    if state.get("xml_scan_root") != root:
        files = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in filenames:
                if fn.endswith(".xml"):
                    files.append(os.path.join(dirpath, fn))
        state["xml_scan_root"] = root
        state["xml_files_cache"] = files
        state["xml_entries"] = None


def mapper_fqn(mapper_simple):
    root = state["index_root"]
    candidates = state["java_by_base"].get(mapper_simple, [])
    if not candidates:
        # 文件名不完全等于接口名时，扫描近似文件名（少）
        for base, paths in state["java_by_base"].items():
            if mapper_simple.lower() in base.lower():
                candidates = paths
                break
    for path in candidates:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        if not re.search(r"\binterface\s+" + re.escape(mapper_simple) + r"\b", text):
            continue
        m = PKG_RE.search(text)
        if m:
            return m.group(1) + "." + mapper_simple, path
    return None, (candidates[0] if candidates else None)


def jump_target(root, mapper_simple, method):
    build_index(root)
    get_xml_files(root)
    fqn, _ = mapper_fqn(mapper_simple)
    entries = load_xml_entries()
    candidates = []
    if fqn:
        candidates = [(p, t) for ns, p, t in entries if ns == fqn]
    if not candidates:
        # namespace 可能不完全一致：按结尾 .MapperName 匹配
        suffix = "." + mapper_simple
        candidates = [(p, t) for ns, p, t in entries if ns == mapper_simple or ns.endswith(suffix)]
    if not candidates:
        # 最后兜底：同名 XML 文件
        candidates = [(p, t) for ns, p, t in entries if os.path.basename(p) == mapper_simple + ".xml"]
    if not candidates:
        return None, "未找到 %s 对应的 MyBatis XML（namespace=%s）" % (mapper_simple, fqn or "?")

    stmt_re = re.compile(STMT_RE_TEMPLATE.format(method=re.escape(method)), re.S | re.I)
    for path, text in candidates:
        m = stmt_re.search(text)
        if not m:
            continue
        line = text.count("\n", 0, m.start()) + 1
        line_start = text.rfind("\n", 0, m.start()) + 1
        col = m.start() - line_start + 1
        return (path, line, col, mapper_simple, fqn), None
    # XML 找不到 id 时，看看 Mapper 接口里是否有 @Select/@Update 等注解
    return None, "在 %s 的 XML 中未找到 id=\"%s\"（接口 %s）" % (
        os.path.basename(candidates[0][0]), method, mapper_simple)


# ---------------------------------------------------------------------------
# 动作
# ---------------------------------------------------------------------------


def do_jump():
    ed = request("winc/getEditor", {"text": True})
    if not isinstance(ed, dict) or ed.get("text") is None:
        notify("winc/notify", {"message": "MyBatis 跳转：当前没有打开的文本编辑器"})
        return
    if ed.get("language") and ed.get("language") != "java":
        notify("winc/notify", {"message": "MyBatis 跳转：请把光标放在 Java 文件的方法调用上"})
        return
    text = ed.get("text") or ""
    path = ed.get("path")
    debug("editor path=%s language=%s selections=%s len=%d" % (path, ed.get("language"), json.dumps(ed.get("selections"))[:200], len(text)))
    selections = ed.get("selections") or []
    line_no, col_no = 1, 1
    if selections:
        s = selections[0] or {}
        start = s.get("start") or {}
        line_no = int(start.get("line", 1))
        col_no = int(start.get("column", 1))
    starts = line_offsets(text)
    if line_no < 1 or line_no > len(starts):
        notify("winc/notify", {"message": "MyBatis 跳转：光标位置无效"})
        return
    line_start = starts[line_no - 1]
    idx = min(len(text), line_start + max(0, col_no - 1))

    word, word_start = word_at(text, idx)
    receiver = None
    method = None
    if word:
        receiver = receiver_before(text, word_start)
        if receiver:
            method = word
    if not method:
        # 兜底：在当前行找包含光标的 .method( 调用
        line_end = text.find("\n", line_start)
        if line_end < 0:
            line_end = len(text)
        line_text = text[line_start:line_end]
        found = find_call_at_line(line_text, idx - line_start)
        if found and found[0]:
            receiver, method = found
    if not method or not receiver:
        notify("winc/notify", {"message": "MyBatis 跳转：光标请放在 baseMapper.方法名 或 mapper字段.方法名 的调用上"})
        return
    debug("word=%r receiver=%r method=%r" % (word, receiver, method))

    mapper_simple = resolve_receiver_type(text, idx, receiver)
    debug("mapper_simple=%r" % (mapper_simple,))
    if not mapper_simple:
        notify("winc/notify", {"message": "MyBatis 跳转：无法推断 %s 的 Mapper 类型（支持 ServiceImpl<Mapper,T> 的 baseMapper 和 Mapper 字段）" % receiver})
        return
    # 去掉可能残留的前缀
    mapper_simple = mapper_simple.split(".")[-1]

    ws = state.get("workspace") or {}
    root = ws.get("path") if isinstance(ws, dict) else None
    if not root or not os.path.isdir(root):
        # 退回当前文件所属目录向上找 pom.xml
        root = os.path.dirname(path) if path else None
        while root and root != "/" and not os.path.exists(os.path.join(root, "pom.xml")) and not os.path.isdir(os.path.join(root, ".git")):
            root = os.path.dirname(root)
    if not root or not os.path.isdir(root):
        notify("winc/notify", {"message": "MyBatis 跳转：未找到项目根目录"})
        return

    target, err = jump_target(root, mapper_simple, method)
    if not target:
        notify("winc/notify", {"message": "MyBatis 跳转：" + err})
        return
    xml_path, line, col, mapper_simple2, fqn = target
    debug("target %s:%s:%s" % (xml_path, line, col))
    open_with_cli(xml_path, line, col)


def open_with_cli(path, line, col):
    """用 Winc 命令行在指定行打开文件（避免依赖插件的 winc/openFile）。"""
    cli = os.environ.get("WINC_CLI") or "/Applications/winc.app/Contents/MacOS/winc"
    if not os.path.isfile(cli):
        import shutil
        cli = shutil.which("winc") or cli
    try:
        subprocess.run(
            [cli, "%s:%d:%d" % (path, line, col)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=8,
        )
        debug("cli opened target")
    except Exception as e:  # noqa
        debug("cli open failed %r" % (e,))
        notify("winc/notify", {"message": "MyBatis 跳转：调用 Winc 命令行打开失败：%s" % e})


# ---------------------------------------------------------------------------
# Mapper.java 行号栏的跳转按钮
# ---------------------------------------------------------------------------

INTERFACE_RE = re.compile(r"\binterface\s+([A-Za-z_$][\w$]*)")


def project_root(path):
    ws = state.get("workspace") or {}
    root = ws.get("path") if isinstance(ws, dict) else None
    if root and os.path.isdir(root):
        return root
    root = os.path.dirname(path) if path else None
    while root and root not in ("/", os.path.dirname(root)):
        if os.path.exists(os.path.join(root, "pom.xml")) or os.path.isdir(os.path.join(root, ".git")):
            return root
        root = os.path.dirname(root)
    return None


XML_STMT_RE = re.compile(
    r"<\s*(select|insert|update|delete|sql)\b[^>]*?\bid\s*=\s*[\"']([^\"']+)[\"']",
    re.S | re.I,
)
METHOD_KEYWORDS = {
    "if", "for", "while", "switch", "catch", "synchronized", "return", "new",
    "throw", "else", "do", "try", "assert", "super", "this",
}


def find_xml_for_mapper(root, java_text, mapper_simple):
    build_index(root)
    get_xml_files(root)
    m = PKG_RE.search(java_text)
    fqn = (m.group(1) + "." + mapper_simple) if m else None
    entries = load_xml_entries()
    candidates = []
    if fqn:
        candidates = [(p, t) for ns, p, t in entries if ns == fqn]
    if not candidates:
        suffix = "." + mapper_simple
        candidates = [(p, t) for ns, p, t in entries if ns == mapper_simple or ns.endswith(suffix)]
    if not candidates:
        candidates = [(p, t) for ns, p, t in entries if os.path.basename(p) == mapper_simple + ".xml"]
    return candidates[0] if candidates else None


def brace_delta(line):
    """统计一行（忽略字符串、字符和 // 注释）里 { 与 } 的净数量。"""
    delta = 0
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == '"' or ch == "'":
            quote = ch
            i += 1
            while i < n:
                if line[i] == "\\":
                    i += 2
                    continue
                if line[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch == "/" and i + 1 < n and line[i + 1] == "/":
            break
        if ch == "{":
            delta += 1
        elif ch == "}":
            delta -= 1
        i += 1
    return delta


def interface_methods(text, interface_match):
    """返回接口中声明的方法 [(方法名, 1 起始行号)]，只解析接口体第一层。"""
    lines = text.splitlines()
    start = text.count("\n", 0, interface_match.end())
    methods = []
    depth = 0
    seen_body = False
    for idx in range(start, len(lines)):
        line = lines[idx]
        if idx > start and depth == 1:
            stripped = line.strip()
            if stripped and not stripped.startswith(("@", "//", "/*", "*")):
                code = line.split("//", 1)[0]
                paren = code.find("(")
                if paren >= 0:
                    prefix = code[:paren].strip()
                    if prefix and "=" not in prefix:
                        mm = re.search(r"([A-Za-z_$][\w$]*)\s*$", prefix)
                        if mm:
                            name = mm.group(1)
                            before = prefix[:mm.start()].strip()
                            if before and name not in METHOD_KEYWORDS:
                                methods.append((name, idx + 1))
        depth += brace_delta(line)
        if depth > 0:
            seen_body = True
        if seen_body and depth <= 0:
            break
    return methods


def xml_statements(xml_text):
    """XML 中语句 id -> (1 起始行号, 1 起始列号)。"""
    out = {}
    for m in XML_STMT_RE.finditer(xml_text):
        name = m.group(2)
        if name in out:
            continue
        line = xml_text.count("\n", 0, m.start()) + 1
        line_start = xml_text.rfind("\n", 0, m.start()) + 1
        out[name] = (line, m.start() - line_start + 1)
    return out


def sync_mapper_decoration(params):
    doc = params.get("document")
    revision = params.get("revision")
    text = params.get("text")
    path = params.get("path")
    if doc is None:
        return
    if not path:
        path = (state["followed"].get(doc) or {}).get("path")
    debug("documentOpened/Changed doc=%r path=%r rev=%r len=%s" % (doc, path, revision, None if text is None else len(text)))
    if not text:
        return
    state["followed"].pop(doc, None)
    root = project_root(path)
    if not root:
        return
    m = INTERFACE_RE.search(text)
    if not m:
        return
    mapper = m.group(1)
    found = find_xml_for_mapper(root, text, mapper)
    if not found:
        return
    xml_path, xml_text = found
    stmts = xml_statements(xml_text)
    targets = {}
    items = []
    for name, line in interface_methods(text, m):
        stmt = stmts.get(name)
        if not stmt:
            continue
        stmt_line, stmt_col = stmt
        targets[name] = (xml_path, stmt_line, stmt_col)
        items.append({
            "line": line,
            "icon": "winc:file-code",
            "tooltip": "跳转到 XML：%s（%s:%d）" % (name, os.path.basename(xml_path), stmt_line),
            "id": "mapper-xml:" + name,
        })
    debug("mapper=%r methods=%d items=%r" % (mapper, len(targets), [(i["line"], i["id"]) for i in items]))
    state["followed"][doc] = {
        "path": path,
        "mapper": mapper,
        "targets": targets,
        "revision": revision,
    }
    notify("winc/setDecorations", {"document": doc, "revision": revision, "items": items})


def on_decoration_clicked(params):
    doc = params.get("document")
    debug("decorationClicked %r" % (params,))
    info = state["followed"].get(doc)
    if not info:
        return
    ident = params.get("id") or ""
    if ident.startswith("mapper-xml:"):
        method = ident.split(":", 1)[1]
        target = (info.get("targets") or {}).get(method)
        if target:
            open_with_cli(*target)


def main():
    while True:
        msg = read_message()
        if msg is None:
            return
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "winc/initialize":
            state["settings"] = params.get("settings", {})
            state["workspace"] = params.get("workspace")
            if isinstance(state["workspace"], dict) and state["workspace"].get("path"):
                state["index_root"] = None  # 重新建立索引
            debug("init workspace=%r" % (state["workspace"],))
        elif method == "winc/settingsChanged":
            state["settings"] = params.get("settings", {})
        elif method == "winc/workspaceChanged":
            state["workspace"] = params.get("workspace")
            state["index_root"] = None
        elif method == "winc/documentOpened":
            try:
                sync_mapper_decoration(params)
            except Exception as e:  # noqa
                debug("documentOpened ERROR %r" % (e,))
        elif method == "winc/documentChanged":
            try:
                if params.get("document") in state["followed"] or params.get("text"):
                    sync_mapper_decoration(params)
            except Exception as e:  # noqa
                debug("documentChanged ERROR %r" % (e,))
        elif method == "winc/documentClosed":
            state["followed"].pop(params.get("document"), None)
        elif method == "winc/decorationClicked":
            try:
                on_decoration_clicked(params)
            except Exception as e:  # noqa
                debug("decorationClicked ERROR %r" % (e,))
        elif method == "winc/action":
            if params.get("action") == "jump":
                try:
                    do_jump()
                except Exception as e:  # noqa
                    debug("ERROR %r" % (e,))
                    notify("winc/notify", {"message": "MyBatis 跳转出错：%s" % e})
        elif method == "winc/exit":
            return


if __name__ == "__main__":
    main()
