"""Dorm selections and per-user desktop preferences."""

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path


DORM_FIELDS = ("area", "building", "floor", "room")


def valid_dorm_label(label) -> bool:
    return (isinstance(label, str) and 1 <= len(label) <= 80 and label.strip() == label
            and not re.search(r"[\x00-\x1f\x7f-\x9f]", label)
            and not re.fullmatch(r"请选择.*|[-—]+|选择(?:缴费)?(?:区域|楼栋|楼层|房间)|正在加载.*|加载中.*|暂无数据",
                                 "".join(label.split())))


def validate_student(student_id: str) -> None:
    if (not isinstance(student_id, str) or not student_id or len(student_id) > 80
            or not student_id.isprintable() or any(c.isspace() for c in student_id)):
        raise ValueError("请输入学号，学号中不能有空格。")


def parse_threshold(text: str) -> Decimal:
    """Accept a positive number in the same units and precision as portal readings."""
    if isinstance(text, str) and re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,8})?", text):
        number = Decimal(text)
        if number > 0:
            return number
    raise ValueError("请输入大于 0 的度数，例如 20 或 12.5，最多 9 位整数和 8 位小数。")


@dataclass(frozen=True)
class Config:
    student_id: str = ""
    area: str = ""
    building: str = ""
    floor: str = ""
    room: str = ""
    monitor_id: str = ""
    autostart: bool = False
    keep_edge_open: bool = False
    background_query: bool = False
    independent_webview: bool = False
    alert_enabled: bool = True
    alert_threshold: str = "20"

    def validate(self) -> None:
        validate_student(self.student_id)
        # Persist the site's display labels verbatim. The live form verifies
        # their relationship again before a query, even for old settings.
        if not all(valid_dorm_label(getattr(self, key)) for key in DORM_FIELDS):
            raise ValueError("请从学校加载并依次选择区域、楼栋、楼层和房间。")
        modes = (self.keep_edge_open, self.background_query, self.independent_webview)
        if not all(isinstance(mode, bool) for mode in modes):
            raise ValueError("查询模式的设置值无效。")
        if sum(modes) > 1:
            raise ValueError("只能选择一种查询模式。")
        if not isinstance(self.alert_enabled, bool):
            raise ValueError("低电量提醒开关的设置值无效。")
        parse_threshold(self.alert_threshold)

    @property
    def alert_limit(self) -> Decimal | None:
        return parse_threshold(self.alert_threshold) if self.alert_enabled else None

    def query_fields(self) -> dict[str, str]:
        self.validate()
        return {key: getattr(self, key) for key in ("student_id", *DORM_FIELDS)}


def app_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "ECNUDormElectricity"


def load_config() -> Config:
    path = app_dir() / "settings.json"
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Config()
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise ValueError("设置文件内容损坏，请重新填写并保存。") from exc
    if not isinstance(values, dict):
        raise ValueError("无法读取设置，请重新填写并保存。")
    defaults = asdict(Config())
    for key, default_value in defaults.items():
        if key in values:
            if not isinstance(values[key], type(default_value)):
                raise ValueError("设置文件格式发生变化，请重新填写并保存。")
            defaults[key] = values[key]
    config = Config(**defaults)
    config.validate()
    return config


def save_config(config: Config) -> None:
    config.validate()
    directory = app_dir()
    directory.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", dir=directory, prefix="settings-", suffix=".tmp",
            encoding="utf-8", delete=False,
        ) as file:
            temp_path = Path(file.name)
            json.dump(asdict(config), file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_path, directory / "settings.json")
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
