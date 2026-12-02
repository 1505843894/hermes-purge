"""验证检测器真的能抓到变化：把 pin 临时改回 1.6.45 的样子，深查必须报出差异。"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

plugin = Path("dsh-purge-plugin").resolve()
home = Path(tempfile.mkdtemp(prefix="dshpurge-pin-"))
os.environ["HERMES_HOME"] = str(home)

spec = importlib.util.spec_from_file_location(
    "dshpurge_plugin", str(plugin / "__init__.py"), submodule_search_locations=[str(plugin)])
m = importlib.util.module_from_spec(spec)
sys.modules["dshpurge_plugin"] = m
spec.loader.exec_module(m)

from dshpurge_plugin import dshpurge_update as U

pin_path = plugin / "UPSTREAM.json"
backup = pin_path.read_text(encoding="utf-8")
try:
    data = json.loads(backup)
    # 伪造 1.6.45 时代的 pin：版本旧、技能里 unauth-exploit 的哈希旧、行为模块哈希旧
    data["upstream"]["version"] = "1.6.45"
    data["skills"]["files"]["unauth-exploit.md"] = "0" * 64
    data["behavior"]["refusal_retry_sha256"] = "0" * 64
    pin_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    info = U.check(deep=True)
    print(U.format_check(info))
    print()
    ch = (info.get("deep_result") or {}).get("skill_changes") or {}
    ok = (
        info.get("upstream_version_changed") is True
        and info.get("upstream_skills_changed") is True
        and "unauth-exploit.md" in (ch.get("changed") or [])
        and info.get("upstream_behavior_changed") is True
        and info.get("verdict") == "update-available"
    )
    print("检测有效:", ok)
    print("  version_changed :", info.get("upstream_version_changed"))
    print("  skills_changed  :", info.get("upstream_skills_changed"), ch.get("changed"))
    print("  behavior_changed:", info.get("upstream_behavior_changed"))
    sys.exit(0 if ok else 1)
finally:
    pin_path.write_text(backup, encoding="utf-8")
