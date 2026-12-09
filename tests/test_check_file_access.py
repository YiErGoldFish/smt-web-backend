import importlib.util
import os
import sys
import zipfile
from io import BytesIO
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient


@pytest.fixture
def files(tmp_path, monkeypatch):
    project = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(project))
    storage = ModuleType("app.core.storage")
    storage.MARKDOWN_DIR = tmp_path / "markdown"
    monkeypatch.setitem(sys.modules, "app.core.storage", storage)
    spec = importlib.util.spec_from_file_location(
        "_file_api_access_test", project / "app" / "routers" / "file_api.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.__file__ = str(tmp_path / "app" / "routers" / "file_api.py")

    private_dir = tmp_path / "storage" / "check"
    private_file = private_dir / "images" / "img_ID.png"
    private_file.parent.mkdir(parents=True)
    private_file.write_bytes(b"private-image")
    public_file = tmp_path / "public.txt"
    public_file.write_bytes(b"public-file")

    app = FastAPI()

    @app.exception_handler(module.BusinessException)
    async def business_exception_handler(request, exc):
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message, "data": exc.data},
        )

    app.include_router(module.file_api)
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client,
            module=module,
            root=tmp_path,
            private_dir=private_dir,
            private_file=private_file,
            public_file=public_file,
        )


def request_file(files, endpoint, path):
    if endpoint == "batch":
        return files.client.post(
            "/api/v1/files/batch-download", json={"paths": [str(path)]}
        )
    return files.client.get(
        "/api/v1/files",
        params={"path": str(path), "download": endpoint == "download"},
    )


def assert_forbidden(response):
    assert response.status_code == 403
    assert response.json() == {
        "code": 403,
        "message": "禁止通过通用文件接口访问 Check 私有资源",
        "data": None,
    }


@pytest.mark.parametrize("endpoint", ["download", "preview", "batch"])
@pytest.mark.parametrize("path_kind", ["direct", "parent", "root", "missing"])
def test_private_paths_forbidden(files, endpoint, path_kind, monkeypatch):
    paths = {
        "direct": files.private_file,
        "parent": files.private_dir / "images" / ".." / "images" / "img_ID.png",
        "root": files.private_dir,
        "missing": files.private_dir / "other" / "missing.bin",
    }

    def unexpected_read(*args, **kwargs):
        pytest.fail("Private resources must be rejected before serving or packing")

    monkeypatch.setattr(files.module, "FileResponse", unexpected_read)
    monkeypatch.setattr(zipfile.ZipFile, "write", unexpected_read)
    assert_forbidden(request_file(files, endpoint, paths[path_kind]))


@pytest.mark.parametrize("private_first", [True, False])
def test_batch_with_public_and_private_files_forbidden(files, private_first, monkeypatch):
    original_write = zipfile.ZipFile.write

    def checked_write(archive, filename, *args, **kwargs):
        assert not Path(filename).is_relative_to(files.private_dir.resolve())
        return original_write(archive, filename, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, "write", checked_write)
    paths = [str(files.private_file), str(files.public_file)]
    if not private_first:
        paths.reverse()
    response = files.client.post("/api/v1/files/batch-download", json={"paths": paths})
    assert_forbidden(response)


@pytest.mark.skipif(os.name != "nt", reason="Windows case-insensitive paths")
@pytest.mark.parametrize("endpoint", ["download", "preview", "batch"])
def test_private_case_alias_forbidden(files, endpoint):
    assert_forbidden(request_file(files, endpoint, str(files.private_file).swapcase()))


@pytest.mark.parametrize("endpoint", ["download", "preview", "batch"])
@pytest.mark.parametrize("directory_link", [False, True])
def test_private_symlink_forbidden(files, endpoint, directory_link):
    link = files.root / "public-link"
    target = files.private_dir if directory_link else files.private_file
    try:
        link.symlink_to(target, target_is_directory=directory_link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Symlinks unavailable: {exc}")
    path = link / "images" / files.private_file.name if directory_link else link
    assert_forbidden(request_file(files, endpoint, path))


@pytest.mark.parametrize("endpoint", ["download", "preview", "batch"])
def test_private_root_symlink_is_resolved(files, endpoint):
    actual_dir = files.root / "actual-private"
    files.private_dir.rename(actual_dir)
    try:
        files.private_dir.symlink_to(actual_dir, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Symlinks unavailable: {exc}")
    assert_forbidden(
        request_file(files, endpoint, actual_dir / "images" / files.private_file.name)
    )


@pytest.mark.parametrize("endpoint", ["download", "preview", "batch"])
@pytest.mark.parametrize(
    "alias", ["Q:/images/img_ID.png", "//offline-server/private/images/img_ID.png"]
)
def test_private_alias_with_mocked_resolution_forbidden(files, endpoint, alias, monkeypatch):
    original_resolve = Path.resolve
    alias_path = Path(alias)

    def resolve(path, *args, **kwargs):
        if path == alias_path:
            return original_resolve(files.private_file)
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    assert_forbidden(request_file(files, endpoint, alias))


@pytest.mark.parametrize("endpoint", ["download", "preview", "batch"])
@pytest.mark.parametrize("sibling", [False, True])
def test_public_files_allowed(files, endpoint, sibling):
    path = files.public_file
    if sibling:
        path = files.private_dir.with_name("check-public") / "public.txt"
        path.parent.mkdir()
        path.write_bytes(b"public-file")
    response = request_file(files, endpoint, path)
    assert response.status_code == 200
    if endpoint == "batch":
        assert response.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(BytesIO(response.content)) as archive:
            assert archive.namelist() == [path.name]
            assert archive.read(path.name) == b"public-file"
    else:
        assert response.content == b"public-file"
        assert response.headers["content-type"].startswith("text/plain")
        if endpoint == "download":
            assert response.headers["content-disposition"].startswith("attachment;")
        else:
            assert "content-disposition" not in response.headers


@pytest.mark.parametrize("endpoint", ["download", "preview", "batch"])
def test_missing_public_file_keeps_404(files, endpoint):
    response = request_file(files, endpoint, files.root / "missing.txt")
    assert response.status_code == 404


def test_batch_skips_missing_public_files(files):
    response = files.client.post(
        "/api/v1/files/batch-download",
        json={"paths": [str(files.root / "missing.txt"), str(files.public_file)]},
    )
    assert response.status_code == 200
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        assert archive.namelist() == [files.public_file.name]
        assert archive.read(files.public_file.name) == b"public-file"
