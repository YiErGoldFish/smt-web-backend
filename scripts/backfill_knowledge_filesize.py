"""回填知识库文件大小（Knowledge_Information.FileSize）
========================================================
旧版 format_file_size 用 `[:6]` 截断，100MB 以上的文件大小丢了单位
（"1000.0MB" → "1000.0"）。本脚本按磁盘实体实际字节数重算 FileSize。

- 只修正磁盘上有实体的记录；无实体的记录会列出（这些文件本来就会 404）
- 默认只预览，加 --apply 才写库

用法:
    python scripts/backfill_knowledge_filesize.py          # 预览
    python scripts/backfill_knowledge_filesize.py --apply  # 写库
"""
import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.database import engine
from app.core.storage import KNOWLEDGE_FILES_DIR
from app.models.knowledge_db import KnowledgeInformation
from app.services.knowledge_service import format_file_size


def scan_entities() -> dict[int, Path]:
    """扫描磁盘实体，返回 {file_id: path}（兼容 {ID}_名 与纯 {ID} 两种命名）"""
    entities: dict[int, Path] = {}
    if not KNOWLEDGE_FILES_DIR.exists():
        return entities
    for path in sorted(KNOWLEDGE_FILES_DIR.iterdir()):
        if not path.is_file():
            continue
        prefix = path.name.split("_", 1)[0] if "_" in path.name else path.stem
        if prefix.isdigit():
            entities.setdefault(int(prefix), path)
    return entities


async def main(apply: bool) -> None:
    entities = scan_entities()
    print(f"存储目录: {KNOWLEDGE_FILES_DIR}（实体 {len(entities)} 个）")

    fixed = missing_entity = 0
    async with AsyncSession(engine) as session:
        rows = (await session.execute(select(KnowledgeInformation))).scalars().all()
        row_ids = {row.ID for row in rows}

        for row in rows:
            path = entities.get(row.ID)
            if path is None:
                missing_entity += 1
                print(f"[无实体] ID={row.ID} {row.FileName} FileSize={row.FileSize!r}")
                continue
            size_str = format_file_size(path.stat().st_size)
            if size_str == row.FileSize:
                continue
            print(f"[修正] ID={row.ID} {row.FileName}: {row.FileSize!r} -> {size_str!r}")
            row.FileSize = size_str
            fixed += 1

        for file_id in sorted(set(entities) - row_ids):
            print(f"[无元数据] 磁盘文件 ID={file_id}: {entities[file_id].name}")

        if apply and fixed:
            await session.commit()

    print(f"\n完成：修正 {fixed} 条，无实体 {missing_entity} 条"
          f"{'' if apply else '（预览模式，未写库，加 --apply 生效）'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="按磁盘实际大小回填知识库 FileSize")
    parser.add_argument("--apply", action="store_true", help="实际写库（默认仅预览）")
    asyncio.run(main(parser.parse_args().apply))
