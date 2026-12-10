"""Model discovery under models_dir."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .gguf_meta import GgufInfo, human_bytes, read_gguf_info


# Split GGUF naming: <base>-00001-of-00002.gguf
_SHARD_RE = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)


@dataclass
class ModelEntry:
    info: GgufInfo
    mmproj: Path | None = None
    total_size_bytes: int = 0
    shard_count: int = 1

    @property
    def path(self) -> Path:
        return self.info.path

    @property
    def is_split(self) -> bool:
        return self.shard_count > 1

    @property
    def total_size_human(self) -> str:
        return human_bytes(self.total_size_bytes or self.info.size_bytes)


def discover_models(
    models_dir: Path,
    *,
    include_mmproj: bool = False,
) -> list[ModelEntry]:
    if not models_dir.is_dir():
        return []

    ggufs = sorted(models_dir.rglob("*.gguf"))
    mmproj_map: dict[Path, Path] = {}
    shards: dict[Path, list[Path]] = {}

    for p in ggufs:
        if p.name.lower().startswith("mmproj"):
            mmproj_map[p.parent] = p
            continue
        m = _SHARD_RE.search(p.name)
        if m:
            shards.setdefault(p.parent / p.name[: m.start()], []).append(p)

    entries: list[ModelEntry] = []
    for p in ggufs:
        if p.name.lower().startswith("mmproj"):
            continue
        m = _SHARD_RE.search(p.name)
        count = 1
        total = p.stat().st_size
        if m:
            # Only the first shard is a launchable entry; llama.cpp loads the rest.
            if int(m.group(1)) != 1:
                continue
            group = shards.get(p.parent / p.name[: m.start()], [p])
            count = len(group)
            total = sum(q.stat().st_size for q in group)
        info = read_gguf_info(p)
        entries.append(
            ModelEntry(
                info=info,
                mmproj=mmproj_map.get(p.parent),
                total_size_bytes=total,
                shard_count=count,
            )
        )

    if include_mmproj:
        for parent, mp in sorted(mmproj_map.items(), key=lambda x: str(x[1])):
            # Only add orphan mmproj if somehow not paired; usually skip.
            if all(e.mmproj != mp for e in entries):
                entries.append(ModelEntry(info=read_gguf_info(mp), mmproj=None))

    return entries


def find_by_path(entries: list[ModelEntry], path: str | Path) -> ModelEntry | None:
    target = Path(path).expanduser().resolve()
    raw = Path(path).expanduser()
    candidates = [target]
    names = [raw.name]
    m = _SHARD_RE.search(raw.name)
    if m and int(m.group(1)) != 1:
        # Any later shard maps back to the first one
        first = raw.name[: m.start()] + f"-00001-of-{m.group(2)}.gguf"
        candidates.append(target.with_name(first))
        names.append(first)
    for cand in candidates:
        for e in entries:
            if e.path.resolve() == cand:
                return e
    # Also allow matching by filename stem
    for e in entries:
        if e.path.name in names:
            return e
    return None
