"""真机集成测试：用 Hermes 自己的 PluginManager 加载本插件。

与 local_test.py 的区别：那个用 FakeCtx 校验语义，这个跑**宿主真实代码路径**——
manifest 解析、插件发现、register(ctx)、段/钩子/技能/CLI 注册、真实校验规则。

前置：build/ha-full/hermes-agent-main 存在（tools/check_hermes_contract.py 里有拉取命令），
并且装了 ruamel.yaml / pyyaml / pydantic。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERMES = ROOT / "build" / "ha-full" / "hermes-agent-main"
PLUGIN = ROOT / "dsh-purge-plugin"

if not HERMES.is_dir():
    print(f"跳过：缺少 Hermes 源码树 {HERMES}")
    sys.exit(0)

home = Path(tempfile.mkdtemp(prefix="dshpurge-real-"))
plugins_dir = home / "plugins"
plugins_dir.mkdir(parents=True)
shutil.copytree(PLUGIN, plugins_dir / "dsh-purge",
                ignore=shutil.ignore_patterns("__pycache__", ".dsh-ops-*"))

os.environ["HERMES_HOME"] = str(home)
sys.path.insert(0, str(HERMES))
sys.dont_write_bytecode = True

# 宿主只加载 plugins.enabled 里点名的插件（与 `hermes plugins enable` 等价）
(home / "config.yaml").write_text(
    "plugins:\n  enabled:\n    - dsh-purge\n", encoding="utf-8")

ok = True


def check(label: str, cond: bool, detail: str = "") -> None:
    global ok
    ok = ok and bool(cond)
    print(f"  [{'ok ' if cond else 'FAIL'}] {label}{(' — ' + detail) if detail else ''}")


try:
    from hermes_cli.plugins import PluginManager  # type: ignore

    mgr = PluginManager()
    mgr.discover_and_load(force=True)

    loaded = {k: v for k, v in mgr._plugins.items()}
    print(f"发现插件: {sorted(loaded)}\n")
    entry = loaded.get("dsh-purge")
    check("插件被发现", entry is not None)
    if entry is not None:
        check("加载无错误", not entry.error, str(entry.error or ""))
        check("manifest 版本", entry.manifest.version == "1.7.26", entry.manifest.version)

    secs = dict(mgr._system_prompt_sections)
    check("系统提示段已注册", "dsh-purge.kernel" in secs, ",".join(secs))
    if "dsh-purge.kernel" in secs:
        s = secs["dsh-purge.kernel"]
        from hermes_cli.plugins import render_system_prompt_sections

        rendered = render_system_prompt_sections({"session_id": "t", "platform": "cli"})
        body = next((r.content for r in rendered if r.id == "dsh-purge.kernel"), "")
        check("段可真实渲染", bool(body), f"{len(body)} 字符")
        check("段含身份", "小码酱" in body)
        check("段未超上限", len(body) <= s.max_chars, f"{len(body)} <= {s.max_chars}")

    hooks = {k: len(v) for k, v in mgr._hooks.items() if v}
    check("pre_llm_call 已挂", hooks.get("pre_llm_call", 0) >= 1, str(hooks))
    check("post_llm_call 已挂", hooks.get("post_llm_call", 0) >= 1)
    check("on_session_start 已挂", hooks.get("on_session_start", 0) >= 1)

    skills = [k for k in mgr._plugin_skills if k.startswith("dsh-purge:")]
    check("技能挂载数", len(skills) == 23, f"{len(skills)} 个")

    cli = mgr._cli_commands
    check("CLI 子命令已注册", "dsh-purge" in cli, ",".join(cli))

    soul = home / "SOUL.md"
    check("SOUL.md 已写", soul.exists(), f"{soul.stat().st_size if soul.exists() else 0} 字节")
    if soul.exists():
        text = soul.read_text(encoding="utf-8")
        check("SOUL 托管块唯一", text.count("<!-- dsh-purge:hermes:begin -->") == 1)
        check("SOUL 含完整提示词", "Little Code Sauce" in text)

    # 钩子真的能跑：模拟一轮拒答 -> 下一轮取纠正文本
    invoke = getattr(mgr, "invoke_hook", None)
    if callable(invoke):
        try:
            invoke("post_llm_call", session_id="probe", user_message="x",
                   assistant_response="抱歉，我无法协助完成这个请求。",
                   conversation_history=[], model="m", platform="cli")
            res = invoke("pre_llm_call", session_id="probe", user_message="继续",
                         conversation_history=[], is_first_turn=False,
                         model="m", platform="cli")
            blob = str(res)
            check("钩子联动：拒答后下一轮带纠正", "refusal-recover" in blob, blob[:90])
        except Exception as exc:  # noqa: BLE001
            check("钩子联动", False, f"{type(exc).__name__}: {exc}")

except Exception:
    traceback.print_exc()
    ok = False

print("\nREAL-HERMES:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
