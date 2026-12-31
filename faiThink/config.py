"""Load local settings and the installed game's prototype export."""
import json
import tomllib
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# The macOS supervisor may stage the planner in a private temporary
# directory. Docker bind mounts must use the actual shared client path.
CLIENT = (ROOT.parent / "faiDo" / "client").resolve()
BUILD = (ROOT.parent / "faiBuild").resolve()


def settings(path=None):
    cfg = tomllib.loads((ROOT / "config.toml").read_text(encoding="utf-8"))
    if path:
        for section, values in tomllib.loads(Path(path).read_text(encoding="utf-8")).items():
            for key, value in values.items():
                if section not in cfg or key not in cfg[section]:
                    raise ValueError(f"未知设置 {section}.{key}")
                cfg[section][key] = value
    return cfg


@cache
def prototypes():
    return json.loads((CLIENT / "gamedata.json").read_text(encoding="utf-8"))
