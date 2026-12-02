"""CLI 冒烟：模拟 `hermes dsh-purge <sub>` 的全部子命令（纯离线，不碰真实 ~/.hermes）。"""
import argparse
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "dsh-purge-plugin"
home = Path(tempfile.mkdtemp(prefix="dshpurge-cli-"))
os.environ["HERMES_HOME"] = str(home)

spec = importlib.util.spec_from_file_location(
    "dshpurge_plugin", str(PLUGIN / "__init__.py"), submodule_search_locations=[str(PLUGIN)])
m = importlib.util.module_from_spec(spec)
sys.modules["dshpurge_plugin"] = m
spec.loader.exec_module(m)

from dshpurge_plugin import dshpurge_cli as CLI

parser = argparse.ArgumentParser(prog="hermes dsh-purge")
CLI.setup_args(parser)

ok = True
for argv in (["status"], ["install"], ["skills"], ["verify"], ["recover"], ["prompt", "--kernel"]):
    try:
        args = parser.parse_args(argv)
        rc = CLI.dispatch(args)
        print(f"\n[{argv[0]}] rc={rc}")
        ok &= rc == 0
    except SystemExit as exc:
        print(f"\n[{argv[0]}] SystemExit {exc.code}")
        ok &= exc.code in (0, None)
    except Exception as exc:  # noqa: BLE001
        print(f"\n[{argv[0]}] EXC {type(exc).__name__}: {exc}")
        ok = False

print("\nCLI SMOKE:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
