"""快查 + 深查的输出检查（离线跑不了：需要联网；只做展示与断言）。"""
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "dsh-purge-plugin"
home = Path(tempfile.mkdtemp(prefix="dshpurge-check-"))
os.environ["HERMES_HOME"] = str(home)

spec = importlib.util.spec_from_file_location(
    "dshpurge_plugin", str(PLUGIN / "__init__.py"), submodule_search_locations=[str(PLUGIN)])
m = importlib.util.module_from_spec(spec)
sys.modules["dshpurge_plugin"] = m
spec.loader.exec_module(m)

from dshpurge_plugin import dshpurge_update as U

print("== 快查 ==")
info = U.check()
print(U.format_check(info))
print()
print("== 深查 ==")
deep = U.check(deep=True)
print(U.format_check(deep))
print()
print("verdict:", deep.get("verdict"))
print("errors:", deep.get("errors"))
sys.exit(0 if deep.get("verdict") != "unknown" else 1)
