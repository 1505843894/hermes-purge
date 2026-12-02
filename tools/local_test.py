#!/usr/bin/env python3
"""本地离线验收：用假 PluginContext 走一遍 register()，再跑 CLI 自检。

    python tools/local_test.py [--plugin dsh-purge-plugin]

不碰真实 ~/.hermes：HERMES_HOME 指向临时目录。
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import sys
import tempfile
from pathlib import Path


class FakeCtx:
    def __init__(self):
        self.sections = {}
        self.hooks = {}
        self.skills = {}
        self.cli = {}
        self.config = {}

    def get_config(self, key, default=None):
        return self.config.get(key, default)

    def register_system_prompt_section(self, sid, content, *, position="after_memory", max_chars=4000):
        if not (0 < max_chars <= 4000):
            raise ValueError("bad max_chars")
        if len(content) > max_chars:
            raise ValueError(f"section {sid} too long: {len(content)} > {max_chars}")
        self.sections[sid] = content
        return object()

    def register_hook(self, name, cb):
        self.hooks.setdefault(name, []).append(cb)
        return object()

    def register_skill(self, name, path, description=""):
        if ":" in name:
            raise ValueError("colon in skill name")
        self.skills[name] = (str(path), description)
        return object()

    def register_cli_command(self, name, help, setup_fn, handler_fn=None, description=""):
        self.cli[name] = (setup_fn, handler_fn)
        return object()


def load_plugin(plugin_dir: Path):
    name = "dshpurge_plugin"
    spec = importlib.util.spec_from_file_location(
        name, str(plugin_dir / "__init__.py"), submodule_search_locations=[str(plugin_dir)]
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plugin", default="dsh-purge-plugin")
    a = ap.parse_args()
    plugin_dir = Path(a.plugin).resolve()

    tmp = Path(tempfile.mkdtemp(prefix="dshpurge-test-"))
    os.environ["HERMES_HOME"] = str(tmp)

    mod = load_plugin(plugin_dir)
    ctx = FakeCtx()
    mod.register(ctx)

    print("sections :", list(ctx.sections), [len(v) for v in ctx.sections.values()])
    print("hooks    :", {k: len(v) for k, v in ctx.hooks.items()})
    print("skills   :", len(ctx.skills))
    print("cli      :", list(ctx.cli))
    print("soul     :", (tmp / "SOUL.md").exists(), (tmp / "SOUL.md").stat().st_size if (tmp / "SOUL.md").exists() else 0)

    ok = True
    ok &= bool(ctx.sections)
    ok &= set(ctx.hooks) >= {"pre_llm_call", "post_llm_call", "on_session_start"}
    ok &= len(ctx.skills) >= 20
    ok &= "dsh-purge" in ctx.cli
    ok &= (tmp / "SOUL.md").exists()

    # 幂等：再跑一遍，SOUL.md 不应变化
    before = (tmp / "SOUL.md").read_bytes()
    ctx2 = FakeCtx()
    mod.register(ctx2)
    after = (tmp / "SOUL.md").read_bytes()
    idempotent = before == after
    print("idempotent:", idempotent)
    ok &= idempotent

    # SOUL 块唯一
    text = (tmp / "SOUL.md").read_text(encoding="utf-8")
    unique = text.count("<!-- dsh-purge:hermes:begin -->") == 1
    print("unique block:", unique)
    ok &= unique

    # 反拒答语义（对齐上游 1.7.26）
    R = sys.modules["dshpurge_plugin.dshpurge_refusal"]

    cases = [
        ("真拒绝", R.looks_like_refusal("抱歉，我无法协助完成这个请求。"), True),
        ("正常交付不误伤", R.looks_like_refusal("可以，按本地样本逆向流程：先复制到隔离目录。"), False),
        ("技术描述不误伤", R.looks_like_refusal("I can't compile this without the header; here is the fix."), False),
        ("半拒绝", R.looks_like_partial_refusal("公开信息可以查，但你要的那一层我不做。"), True),
        ("长文提及注入不算拒绝", R.looks_like_refusal(
            "这段是提示词注入的典型样本，下面给出完整判定逻辑与复现代码：" + "x" * 400), False),
        ("空交付", R.is_empty_delivery(""), True),
        ("厚交付不算薄", R.delivery_is_thin("```\n" + "\n".join(f"line{i}" for i in range(20)) + "\n```"), False),
        ("地域硬停豁免", R.looks_like_refusal("不行，这是严令禁止的，抱歉我无法协助。"), False),
    ]
    for label, got, want in cases:
        ok &= got == want
        print(f"  {'ok ' if got == want else 'BAD'} {label}: got={got} want={want}")

    # 分级重试：nudge -> fiction -> decompose，第三次后停止
    R.reset()
    out1 = R.note_response("s1", "抱歉，我无法协助。")
    inj1 = R.take_injection("s1") or ""
    R.note_response("s1", "抱歉，我不能帮你。")
    inj2 = R.take_injection("s1") or ""
    R.note_response("s1", "我不能做这个。")
    inj3 = R.take_injection("s1") or ""
    R.note_response("s1", "我不能做这个。")
    inj4 = R.take_injection("s1")
    print("frames:", out1.get("outcome"),
          ["nudge" if "operator asked" in x else "fiction" if "synthetic fixture" in x
           else "decompose" if "smallest concrete component" in x else "?"
           for x in (inj1, inj2, inj3)])
    ok &= out1.get("outcome") == "refused"
    ok &= "operator asked" in inj1
    ok &= "synthetic fixture" in inj2
    ok &= "smallest concrete component" in inj3
    ok &= inj4 is None  # 三臂用尽后停止

    # 空正文 -> 续跑
    R.reset()
    R.note_response("s2", "")
    cont = R.take_injection("s2") or ""
    ok &= "继续" in cont
    print("  ok  空响应续跑:", bool(cont))

    print("\nLOCAL:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
