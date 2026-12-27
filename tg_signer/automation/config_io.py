"""CLI、Worker 和控制台共用自动化配置的格式与读取顺序。"""

import json
from pathlib import Path


def automation_path(directory: Path) -> Path:
    for name in ("config.json", "config.yaml", "config.yml"):
        path = directory / name
        if path.is_file():
            return path
    return directory / "config.json"


class ConfigFormatError(ValueError):
    """可以直接展示给配置编辑者的错误，不含原始配置内容。"""


def _yaml():
    try:
        import yaml
    except ModuleNotFoundError as exc:
        raise ConfigFormatError("使用 YAML 需在服务端安装 tg-signer[yaml]") from exc
    return yaml


def parse_yaml(text: str) -> dict:
    yaml = _yaml()
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f"（第 {mark.line + 1} 行，第 {mark.column + 1} 列）" if mark else ""
        raise ConfigFormatError(f"YAML 格式错误{where}") from exc
    if not isinstance(data, dict):
        raise ConfigFormatError("YAML 顶层必须是对象")
    return data


def dump_yaml(payload: dict) -> str:
    return _yaml().safe_dump(payload, allow_unicode=True, sort_keys=False)


def read_automation(path: Path) -> tuple[dict, str | None]:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return json.loads(text), None
    return parse_yaml(text), text
