"""Dorm selections and per-user desktop preferences."""

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path


AREAS = ("剑川路公寓", "虹梅南路公寓", "普陀校外公寓", "普陀校内宿舍")
SUPPORTED_AREA = "普陀校外公寓"
BUILDINGS = (
    *(f"同普路{number}号楼" for number in (1, 2, 6, 7, 8, 9, 10, 12)),
    "白玉路学生公寓",
    "同普路4号楼",
)
SUPPORTED_BUILDING = "同普路1号楼"
FLOORS = tuple(str(i) for i in range(1, 8))


def rooms_for(floor: str) -> tuple[str, ...]:
    if floor not in FLOORS:
        return ()
    return tuple(f"1{floor}0{number}" for number in (1, 2, 3))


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

    def validate(self) -> None:
        if not self.student_id.strip() or any(c.isspace() for c in self.student_id):
            raise ValueError("请输入学号，学号中不能有空格。")
        if self.area != SUPPORTED_AREA or self.building != SUPPORTED_BUILDING:
            raise ValueError("当前版本支持普陀校外公寓的同普路1号楼。")
        if self.room not in rooms_for(self.floor):
            raise ValueError("请选择楼层及对应房间。")
        modes = (self.keep_edge_open, self.background_query, self.independent_webview)
        if not all(isinstance(mode, bool) for mode in modes):
            raise ValueError("查询模式的设置值无效。")
        if sum(modes) > 1:
            raise ValueError("只能选择一种查询模式。")

    def query_fields(self) -> dict[str, str]:
        self.validate()
        return {key: getattr(self, key) for key in ("student_id", "area", "building", "floor", "room")}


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
