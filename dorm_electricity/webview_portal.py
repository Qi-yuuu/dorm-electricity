"""Build JavaScript for a single trusted top-level WebView2 document."""

from functools import lru_cache
import json
from pathlib import Path
import sys


@lru_cache(maxsize=1)
def _portal_sources() -> str:
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    return "\n".join((root / "extension" / name).read_text(encoding="utf-8")
                     for name in ("portal.js", "webview-portal.js"))


def make_script(*, token: str, document: str, config: dict, phase: str,
                login_clicked: bool, interactive: bool, catalog: bool = False) -> str:
    """The native host supplies post(data) and delivers checked JSON replies."""
    if phase not in ("entry", "type", "form", "read"):
        raise ValueError("查询阶段无效。")
    if catalog and (not interactive or phase == "read"):
        raise ValueError("读取寝室列表只能在交互式选择期间进行。")
    job = {
        "token": token,
        "document": document,
        "config": {} if catalog else {
            key: config[key] for key in ("student_id", "area", "building", "floor", "room")
        },
        "phase": phase,
        "loginClicked": login_clicked,
        "interactive": interactive,
    }
    if catalog:
        job["catalog"] = True
    arguments = json.dumps(job, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    return "(() => {\n" + _portal_sources() + "\nstartWebViewPortal(" + arguments + ", post);\n})();"
