"""Config: what the module gets from its environment (AGI_MODULE_*, AGI_URL,
AGI_WORK_DIR, AGI_SETTING_<KEY>) and from its own module.json, read once at
start. Run by hand (no AGI_MODULE_KEY) it makes up a key for that run."""

import json
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional


def read_manifest(module_dir: Path) -> dict:
    try:
        return json.loads((Path(module_dir) / "module.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


@dataclass(frozen=True)
class Config:
    module_id: str
    name: str
    version: str
    port: int
    key: str
    data_dir: Path
    module_dir: Path
    agi_url: str = ""
    work_dir: Optional[Path] = None
    ui_path: str = ""
    settings: Mapping[str, str] = field(default_factory=dict)
    alone: bool = False

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None, module_dir: Optional[Path] = None) -> "Config":
        env = os.environ if env is None else env
        module_dir = Path(module_dir or env.get("AGI_MODULE_DIR") or Path(__file__).resolve().parent.parent)
        manifest = read_manifest(module_dir)
        settings = {}
        for s in manifest.get("settings") or []:
            name = str(s.get("key") or "")
            if name:
                settings[name] = env.get("AGI_SETTING_" + name.upper(), str(s.get("default") or ""))
        key = env.get("AGI_MODULE_KEY", "")
        work = env.get("AGI_WORK_DIR", "")
        ui = str(manifest.get("ui") or "").strip("/")
        return cls(
            module_id=env.get("AGI_MODULE_ID") or str(manifest.get("id") or module_dir.name),
            name=str(manifest.get("name") or manifest.get("id") or module_dir.name),
            version=str(manifest.get("version") or "0.0.0"),
            port=int(env.get("AGI_MODULE_PORT") or 47400),
            key=key or secrets.token_urlsafe(24),
            data_dir=Path(env.get("AGI_MODULE_DATA") or module_dir / "data"),
            module_dir=module_dir,
            agi_url=env.get("AGI_URL", "").rstrip("/"),
            work_dir=Path(work) if work else None,
            ui_path="/" + ui + "/" if ui else "",
            settings=settings,
            alone=not key,
        )

    def setting(self, name: str, default: str = "") -> str:
        return (self.settings.get(name) or "").strip() or default

    def number(self, name: str, default: float) -> float:
        try:
            return float(self.setting(name).replace(",", "."))
        except ValueError:
            return default

    def flag(self, name: str, default: bool = False) -> bool:
        value = self.setting(name).lower()
        if not value:
            return default
        return value in ("true", "1", "yes", "on")

    def data_path(self, *parts: str) -> Path:
        path = self.data_dir.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def out_dir(self, *parts: str) -> Path:
        base = self.work_dir / self.name if self.work_dir else self.data_dir / "files"
        path = base.joinpath(*parts)
        path.mkdir(parents=True, exist_ok=True)
        return path
