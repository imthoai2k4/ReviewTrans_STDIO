"""Thư viện mẫu hàng loạt. Mỗi project sử dụng bản sao độc lập của mẫu."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .models import LAYER_IMAGE, BatchSettings, clone, from_dict, new_id, to_dict
from .paths import user_data_dir
from .store import _write_json


class BatchPresets:
    def __init__(self):
        self.root = user_data_dir() / "batch_presets"
        self.path = self.root / "presets.json"
        self.assets = self.root / "assets"
        self.items: dict[str, BatchSettings] = {}
        self.default_id = ""
        if not self.path.exists():
            return
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("presets"), list):
            raise ValueError("Thư viện mẫu hàng loạt không hợp lệ.")
        for entry in data["presets"]:
            preset = from_dict(BatchSettings, entry)
            if not preset.preset_id or preset.preset_id in self.items or not preset.preset_name:
                raise ValueError("Mẫu thiếu tên hoặc trùng mã.")
            for layer in preset.layers:
                if layer.type == LAYER_IMAGE and layer.image_path:
                    layer.image_path = str(self.assets / Path(layer.image_path).name)
            self.items[preset.preset_id] = preset
        default = data.get("default_id", "")
        if isinstance(default, str) and default in self.items:
            self.default_id = default

    def _write(self, items: dict[str, BatchSettings], default_id: str) -> None:
        entries = []
        for preset in items.values():
            entry = to_dict(preset)
            for layer in entry["layers"]:
                if layer["type"] == LAYER_IMAGE and layer["image_path"]:
                    layer["image_path"] = Path(layer["image_path"]).name
            entries.append(entry)
        _write_json(self.path, {"default_id": default_id, "presets": entries})
        self.items, self.default_id = items, default_id

    def _name(self, name: str, exclude: str = "") -> str:
        name = name.strip()
        if not name or len(name) > 80:
            raise ValueError("Tên mẫu cần có từ 1 đến 80 ký tự.")
        if any(p.preset_name.casefold() == name.casefold() for k, p in self.items.items() if k != exclude):
            raise ValueError("Tên mẫu đã tồn tại. Hãy chọn tên khác.")
        return name

    def get(self, preset_id: str) -> BatchSettings:
        return clone(self.items[preset_id])

    def default(self) -> BatchSettings | None:
        if not self.default_id:
            return None
        preset = self.get(self.default_id)
        for layer in preset.layers:
            if preset.apply_layers and layer.enabled and layer.type == LAYER_IMAGE and not Path(layer.image_path).is_file():
                raise ValueError(f"Thiếu ảnh “{layer.label()}” của mẫu “{preset.preset_name}”. Hãy chọn lại ảnh và cập nhật mẫu.")
        return preset

    def save(self, settings: BatchSettings, name: str, preset_id: str = "") -> BatchSettings:
        if preset_id and preset_id not in self.items:
            raise ValueError("Mẫu không còn tồn tại.")
        preset = clone(settings)
        preset.enabled = True
        preset.preset_name = self._name(name, preset_id)
        preset.preset_id = preset_id or new_id()
        for layer in preset.layers:
            if layer.type != LAYER_IMAGE:
                continue
            source = Path(layer.image_path)
            if not source.is_file():
                raise ValueError(f"Không tìm thấy ảnh của layer “{layer.label()}”. Hãy chọn lại ảnh trước khi lưu mẫu.")
            # Không ghi đè ảnh cũ vì project hoặc công việc đã lưu có thể còn dùng.
            content = source.read_bytes()
            target = self.assets / (hashlib.sha256(content).hexdigest() + source.suffix.lower())
            if not target.exists():
                self.assets.mkdir(parents=True, exist_ok=True)
                temp = target.with_suffix(".tmp")
                temp.write_bytes(content)
                temp.replace(target)
            layer.image_path = str(target)
        self._write({**self.items, preset.preset_id: preset}, self.default_id)
        return clone(preset)

    def rename(self, preset_id: str, name: str) -> None:
        preset = self.get(preset_id)
        preset.preset_name = self._name(name, preset_id)
        self._write({**self.items, preset_id: preset}, self.default_id)

    def delete(self, preset_id: str) -> None:
        items = self.items.copy()
        del items[preset_id]
        self._write(items, "" if self.default_id == preset_id else self.default_id)

    def set_default(self, preset_id: str) -> None:
        if preset_id and preset_id not in self.items:
            raise ValueError("Mẫu không còn tồn tại.")
        self._write(self.items, preset_id)
