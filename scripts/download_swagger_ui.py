"""
下载Swagger UI静态资源
=====================
将Swagger UI的CSS和JS文件下载到本地,避免依赖外网CDN

使用方法:
    python scripts/download_swagger_ui.py
"""

import urllib.request
from pathlib import Path


def download_swagger_ui():
    """
    下载Swagger UI静态文件到本地
    """
    # 目标目录
    project_root = Path(__file__).parent.parent
    static_dir = project_root / "static" / "swagger-ui"

    # 创建目录
    static_dir.mkdir(parents=True, exist_ok=True)
    print(f"创建目录: {static_dir}")

    # Swagger UI文件列表(版本5.9.0)
    files = {
        "swagger-ui-bundle.js": "https://unpkg.com/swagger-ui-dist@5.9.0/swagger-ui-bundle.js",
        "swagger-ui.css": "https://unpkg.com/swagger-ui-dist@5.9.0/swagger-ui.css",
        "swagger-ui-standalone-preset.js": "https://unpkg.com/swagger-ui-dist@5.9.0/swagger-ui-standalone-preset.js",
    }

    # 下载文件
    for filename, url in files.items():
        target_path = static_dir / filename
        print(f"下载: {filename}...")

        try:
            urllib.request.urlretrieve(url, target_path)
            print(f"✓ 下载成功: {filename}")
        except Exception as e:
            print(f"✗ 下载失败: {filename} - {e}")
            print(f"请手动下载: {url}")
            print(f"保存到: {target_path}")

    print("\n下载完成!")
    print(f"静态文件位置: {static_dir}")
    print("\n重启应用后即可使用本地Swagger UI")


if __name__ == "__main__":
    download_swagger_ui()