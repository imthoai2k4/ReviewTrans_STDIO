"""Gộp các trường đã sửa thay vì ghi đè một bản ngữ cảnh cũ."""
from __future__ import annotations

from dataclasses import fields

from .context import normalized
from .models import ContextLog, ProjectContext, clone


def merge_context_edits(
    latest: ProjectContext, base: ProjectContext, edited: ProjectContext, *, manual: bool = True,
) -> ProjectContext:
    result = clone(latest)
    for name in ("summary", "core_summary", "style_notes"):
        old, value = getattr(base, name), getattr(edited, name)
        if value != old and (manual or getattr(latest, name) == old):
            setattr(result, name, value)
    for name in ("characters", "glossary"):
        original = {normalized(item.source): item for item in getattr(base, name)}
        proposed = {normalized(item.source): item for item in getattr(edited, name)}
        current = {normalized(item.source): clone(item) for item in getattr(latest, name)}
        opposite = getattr(latest, "glossary" if name == "characters" else "characters")
        opposite_sources = {normalized(item.source) for item in opposite}
        for source in original.keys() - proposed.keys():
            if manual:
                current.pop(source, None)
        for source, item in proposed.items():
            before = original.get(source)
            if before is None:
                if source not in current and (manual or source not in opposite_sources):
                    current[source] = clone(item)
                continue
            target = current.get(source)
            if target is None:  # Một phía đã chủ động xoá mục này.
                continue
            for attr in fields(item):
                key = attr.name
                old, value = getattr(before, key), getattr(item, key)
                if value != old and (manual or (not target.locked and getattr(target, key) == old)):
                    setattr(target, key, clone(value))
        setattr(result, name, list(current.values()))
    for suggestion in edited.suggestions:
        if suggestion not in base.suggestions and suggestion not in result.suggestions:
            result.suggestions.append(clone(suggestion))
    for log in edited.changelog:
        if log not in base.changelog and log not in result.changelog:
            result.changelog.append(clone(log))
    result.changelog = result.changelog[-200:]
    return result


def apply_suggestions(context: ProjectContext, selected: list[int], *, accept: bool) -> int:
    """Chỉ áp dụng nếu mục còn mở khoá và giá trị gốc chưa bị sửa tiếp."""
    removed = set()
    applied = 0
    for index in selected:
        if index < 0 or index >= len(context.suggestions):
            continue
        suggestion = context.suggestions[index]
        if suggestion.kind not in ("character", "glossary"):
            continue
        if not accept:
            removed.add(index)
            continue
        entries = context.characters if suggestion.kind == "character" else context.glossary
        entry = next((item for item in entries if item.source == suggestion.source), None)
        allowed = ("target", "gender", "role", "addressing", "note") if suggestion.kind == "character" else ("target", "note")
        if entry is None or entry.locked or suggestion.field not in allowed:
            continue
        if getattr(entry, suggestion.field) != suggestion.before:
            continue
        setattr(entry, suggestion.field, suggestion.after)
        context.changelog.append(ContextLog(
            video=suggestion.video,
            message=f"đã chốt {suggestion.source} ({suggestion.field}): {suggestion.before} → {suggestion.after}",
        ))
        removed.add(index)
        applied += 1
    context.suggestions = [s for index, s in enumerate(context.suggestions) if index not in removed]
    context.changelog = context.changelog[-200:]
    return applied
