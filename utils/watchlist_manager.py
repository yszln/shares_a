import json
from datetime import date
from pathlib import Path

WATCHLIST_PATH = Path("watchlist.json")


def load() -> list[dict]:
    """读取自选股列表。"""
    if not WATCHLIST_PATH.exists():
        return []
    with open(WATCHLIST_PATH, encoding="utf-8") as f:
        return json.load(f)


def _save(items: list[dict]) -> None:
    with open(WATCHLIST_PATH, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


def add(code: str, name: str) -> None:
    """添加自选股（自动去重）。"""
    code = code.strip()
    items = load()
    if any(i["code"] == code for i in items):
        return
    items.append({"code": code, "name": name.strip(), "added": str(date.today())})
    _save(items)


def remove(code: str) -> None:
    """按代码删除自选股。"""
    _save([i for i in load() if i["code"] != code.strip()])
