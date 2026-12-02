"""静态契约校验：把本插件对 PluginContext 的每一次调用，对照真实 Hermes 源码核对。

不做 import（依赖太重），只做 AST：
  1. 从 hermes_cli 里收集所有 `def <name>(` ，构成可调用方法全集
  2. 从本插件源码里收集所有 `ctx.<name>(...)` 调用
  3. 逐个断言该方法在源码中存在
  4. 额外核对：用到的钩子名必须在 VALID_HOOKS 字面量里；段上限常量值
"""
from __future__ import annotations

import ast
import pathlib
import re
import sys

HERMES = pathlib.Path("build/ha-full/hermes-agent-main")
PLUGIN = pathlib.Path("dsh-purge-plugin")

if not HERMES.is_dir():
    print(f"跳过：缺少 Hermes 源码树 {HERMES}")
    print("拉取方式：")
    print("  curl -fsSL https://codeload.github.com/NousResearch/hermes-agent/tar.gz/refs/heads/main \\")
    print("    | tar -xz -C build/ha-full")
    sys.exit(0)

# ── 1. 收集 Hermes 侧定义 ─────────────────────────────────────────────
defined: set[str] = set()
py_files = list((HERMES / "hermes_cli").rglob("*.py")) + list((HERMES / "agent").rglob("*.py"))
for f in py_files:
    try:
        tree = ast.parse(f.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        continue
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defined.add(node.name)

# ── 2. 收集插件对 ctx 的调用 ───────────────────────────────────────────
calls: dict[str, list[str]] = {}
for f in PLUGIN.rglob("*.py"):
    src = f.read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            base = node.func.value
            if isinstance(base, ast.Name) and base.id in ("ctx", "self"):
                pass
            if isinstance(base, ast.Name) and base.id == "ctx":
                calls.setdefault(node.func.attr, []).append(str(f.relative_to(PLUGIN)))
            # ctx 可能通过参数名传入，正则兜底
    for m in re.finditer(r"\bctx\.([a-zA-Z_][a-zA-Z0-9_]*)\(", src):
        calls.setdefault(m.group(1), []).append(str(f.relative_to(PLUGIN)))

# 只关心注册面（其余是普通属性访问）
api_calls = sorted(k for k in calls if k.startswith(("register_", "get_config", "set_config", "emit", "subscribe")))

print(f"Hermes 侧定义函数: {len(defined)}")
print(f"插件调用的 ctx.* 面: {len(api_calls)}\n")

ok = True
for name in api_calls:
    present = name in defined
    ok &= present
    where = ",".join(sorted(set(calls[name])))
    print(f"  [{'ok ' if present else 'MISS'}] ctx.{name:34s} <- {where}")

# ── 3. 钩子名 ─────────────────────────────────────────────────────────
# VALID_HOOKS 用 AST 解析：集合里夹着带花括号的 docstring/注释，正则非贪婪会被截断。
plugins_py_path = HERMES / "hermes_cli" / "plugins.py"
tree = ast.parse(plugins_py_path.read_text(encoding="utf-8", errors="replace"))
valid: set[str] = set()
for node in tree.body:
    if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "VALID_HOOKS":
        elts = getattr(node.value, "elts", [])
        valid = {e.value for e in elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}
    elif isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "VALID_HOOKS" for t in node.targets):
        elts = getattr(node.value, "elts", [])
        valid = {e.value for e in elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}
used_hooks = set()
for f in PLUGIN.rglob("*.py"):
    for hit in re.finditer(r'register_hook\(\s*"([a-z_]+)"', f.read_text(encoding="utf-8")):
        used_hooks.add(hit.group(1))
print(f"\nVALID_HOOKS: {len(valid)} 个")
for h in sorted(used_hooks):
    present = h in valid
    ok &= present
    print(f"  [{'ok ' if present else 'MISS'}] 钩子 {h}")

# ── 4. 段上限 ─────────────────────────────────────────────────────────
disp = (HERMES / "hermes_cli" / "plugins_dispatch.py").read_text(encoding="utf-8")
for const in ("MAX_SYSTEM_PROMPT_SECTION_CHARS", "DEFAULT_SYSTEM_PROMPT_SECTION_MAX_CHARS"):
    mm = re.search(rf"^{const}\s*=\s*([0-9_]+)", disp, re.M)
    val = int(mm.group(1).replace("_", "")) if mm else None
    kernel = (PLUGIN / "prompt" / "kernel.md").read_text(encoding="utf-8").strip()
    good = val is not None and len(kernel) <= val
    ok &= good
    print(f"  [{'ok ' if good else 'MISS'}] {const}={val} vs 内核段 {len(kernel)} 字符")

positions = re.search(r"SYSTEM_PROMPT_SECTION_POSITIONS\s*=\s*frozenset\(\{([^}]*)\}\)", disp)
pos = set(re.findall(r'"([a-z_]+)"', positions.group(1))) if positions else set()
good = "after_memory" in pos
ok &= good
print(f"  [{'ok ' if good else 'MISS'}] position after_memory 在 {sorted(pos)}")

# ── 5. 段 id 必须匹配宿主真实正则 ─────────────────────────────────────
id_re_m = re.search(r'_SYSTEM_PROMPT_SECTION_ID_RE\s*=\s*re\.compile\(r"([^"]+)"', disp)
host_re = re.compile(id_re_m.group(1)) if id_re_m else None
kernel_id = "dsh-purge.kernel"
good = host_re is not None and host_re.fullmatch(kernel_id) is not None
ok &= good
print(f"  [{'ok ' if good else 'MISS'}] 段 id {kernel_id!r} 匹配宿主正则 {id_re_m.group(1) if id_re_m else '?'}")

# ── 6. plugin.yaml 字段必须都在 PluginManifest 上 ─────────────────────
manifest_py = (HERMES / "hermes_cli" / "plugins_manifest.py").read_text(encoding="utf-8")
cls_m = re.search(r"class PluginManifest.*?(?=\nclass |\Z)", manifest_py, re.S)
fields = set(re.findall(r"^\s{4}([a-z_]+):", cls_m.group(0) if cls_m else "", re.M))

yaml_text = (PLUGIN / "plugin.yaml").read_text(encoding="utf-8")
keys = {line.split(":", 1)[0].strip() for line in yaml_text.splitlines()
        if line and not line.startswith((" ", "-", "#")) and ":" in line}
unknown = sorted(k for k in keys if k not in fields)
good = bool(fields) and not unknown
ok &= good
print(f"  [{'ok ' if good else 'MISS'}] plugin.yaml 字段 {sorted(keys)}")
if unknown:
    print(f"        宿主 Manifest 不认识: {unknown}")

print("\nCONTRACT:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
