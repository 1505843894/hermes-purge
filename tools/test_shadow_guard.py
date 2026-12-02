"""回归测试：plugins/ 里的同名备份目录会按"后加载者胜"顶掉正式插件。

复现真实事故：8 个 dsh-purge.bak.* 把 1.7.26 顶回 1.6.45。
断言两件事：
  1. 宿主确实会选中排序靠后的备份（证明这是宿主行为，不是猜测）
  2. 把备份移出 plugins/ 后，加载的是正式目录
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERMES = ROOT / "build" / "ha-full" / "hermes-agent-main"
PLUGIN = ROOT / "dsh-purge-plugin"

if not HERMES.is_dir():
    print(f"跳过：缺少 Hermes 源码树 {HERMES}")
    sys.exit(0)

home = Path(tempfile.mkdtemp(prefix="dshpurge-shadow-"))
plugins = home / "plugins"
plugins.mkdir(parents=True)

shutil.copytree(PLUGIN, plugins / "dsh-purge",
                ignore=shutil.ignore_patterns("__pycache__", ".dsh-ops-*"))
# 造一个"旧备份"：改版本号，名字排序在正式目录之后
bak = plugins / "dsh-purge.bak.20200101-000000"
shutil.copytree(plugins / "dsh-purge", bak,
                ignore=shutil.ignore_patterns("__pycache__", ".dsh-ops-*"))
(bak / "plugin.yaml").write_text(
    (bak / "plugin.yaml").read_text(encoding="utf-8").replace(
        "version: 1.7.26", "version: 0.0.1"), encoding="utf-8")

os.environ["HERMES_HOME"] = str(home)
sys.path.insert(0, str(HERMES))
sys.dont_write_bytecode = True
(home / "config.yaml").write_text("plugins:\n  enabled:\n    - dsh-purge\n", encoding="utf-8")

from hermes_cli.plugins import PluginManager  # type: ignore

ok = True


def check(label, cond, detail=""):
    global ok
    ok = ok and bool(cond)
    print(f"  [{'ok ' if cond else 'FAIL'}] {label}{(' — ' + detail) if detail else ''}")


mgr = PluginManager()
mgr.discover_and_load(force=True)
entry = mgr._plugins.get("dsh-purge")
check("备份目录存在时，宿主选中了旧备份（复现事故）",
      entry is not None and entry.manifest.version == "0.0.1",
      entry.manifest.version if entry else "未加载")

# 插件自己的探测必须能发现
sys.path.insert(0, str(plugins / "dsh-purge"))
from dshpurge_config import shadow_backups  # noqa: E402

found = shadow_backups(home)
check("shadow_backups() 能发现同名备份", len(found) == 1, str([p.name for p in found]))

# 移出 plugins/ 后应恢复
backups_dir = home / "dsh-purge" / "backups"
backups_dir.mkdir(parents=True, exist_ok=True)
shutil.move(str(bak), str(backups_dir / bak.name))

mgr2 = PluginManager()
mgr2.discover_and_load(force=True)
entry2 = mgr2._plugins.get("dsh-purge")
check("移走备份后，加载的是正式版本",
      entry2 is not None and entry2.manifest.version == "1.7.26",
      entry2.manifest.version if entry2 else "未加载")
check("移走后探测为空", shadow_backups(home) == [])

print("\nSHADOW-GUARD:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
