"""诊断.env加载问题"""
from pathlib import Path
from dotenv import load_dotenv
import os

p = Path("app/core/config.py").resolve().parent.parent / ".env"
print(f"Path: {p}")
print(f"Exists: {p.exists()}")

result = load_dotenv(p, override=True)
print(f"load_dotenv result: {result}")
print(f"DB_HOST from os.environ: {os.environ.get('DB_HOST', 'NOT FOUND')}")
