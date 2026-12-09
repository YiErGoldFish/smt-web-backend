"""28 Check endpoints. Existing inspection routes are intentionally untouched."""
import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException

from app.core.response import success
from app.dependencies.auth import CurrentUser, get_current_user_info
from app.dependencies.db import get_db
from app.schemas.check import (
    PageQuery, DeviceQuery, TemplateQuery, PlanQuery, TaskQuery, RecordQuery,
    DateResourceQuery, DeviceBatch, DevicePatch, TemplateCreate, DraftInput,
    TemplatePatch, RevisionInput, PlanCreate, PlanPatch, PreviewInput,
    TaskCancel, SubmissionInput, ImageUploadInput,
)
from app.services.check_service import CheckService, fail


class CheckRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request):
            too_large = False
            if request.method == "POST" and self.path == "/api/v1/check/images":
                # Bound transport/spooling, not merely UploadFile reads after the
                # multipart parser has already received the entire request.
                receive = request._receive
                received = 0

                async def limited_receive():
                    nonlocal received, too_large
                    message = await receive()
                    received += len(message.get("body", b""))
                    if received > 10 * 1024 * 1024 + 64 * 1024:
                        too_large = True
                        # MultiPartException makes Starlette close every temporary
                        # multipart file before converting this to HTTP 400.
                        raise MultiPartException("Check image request exceeds size limit")
                    return message

                request._receive = limited_receive
            try:
                if not self.dependant.query_params and request.query_params:
                    fail(400, "VALIDATION_ERROR", "此接口不接受查询参数")
                # No-body mutations must not silently accept forged/unknown fields.
                if request.method in ("PUT", "DELETE") and not self.body_field and await request.body():
                    fail(400, "VALIDATION_ERROR", "此接口不接受请求 Body")
                return await original(request)
            except StarletteHTTPException as exc:
                if too_large:
                    fail(413, "IMAGE_TOO_LARGE", "图片文件不能超过 10 MiB")
                if exc.status_code == 400:
                    fail(400, "VALIDATION_ERROR", "请求内容无法解析")
                raise
            except (RequestValidationError, ValidationError) as exc:
                errors = []
                for error in exc.errors():
                    parts = [str(part) for part in error["loc"] if part not in ("body", "query")]
                    field = ""
                    for part in parts:
                        field += f"[{part}]" if part.isdigit() else ("." if field else "") + part
                    errors.append({"field": field, "message": error["msg"]})
                key = "INVALID_SCHEDULE" if any("schedule" in item["field"] for item in errors) else "VALIDATION_ERROR"
                fail(400, key, "请求参数不合法", field_errors=errors)
        return handler


check_api = APIRouter(prefix="/api/v1/check", tags=["Check"], route_class=CheckRoute)


def get_check_service(db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(get_current_user_info)):
    # 延迟读取配置：离线契约测试覆盖本依赖，且不加载生产 config/.env
    from app.core.config import settings
    return CheckService(db, user.user_id, retention_days=settings.CHECK_IMAGE_RETENTION_DAYS)


Service = Annotated[CheckService, Depends(get_check_service)]


@check_api.get("/access")
async def access(service: Service):
    return success(data=await service.access())


@check_api.get("/devices")
async def devices(service: Service, query: Annotated[DeviceQuery, Query()]):
    return success(data=await service.list_devices(query))


@check_api.post("/devices")
async def create_devices(payload: DeviceBatch, service: Service):
    return success(data=await service.create_devices(payload))


@check_api.get("/devices/{device_id}")
async def device(device_id: str, service: Service):
    return success(data=await service.get_device(device_id))


@check_api.patch("/devices/{device_id}")
async def patch_device(device_id: str, payload: DevicePatch, service: Service):
    return success(data=await service.patch_device(device_id, payload))


@check_api.get("/templates")
async def templates(service: Service, query: Annotated[TemplateQuery, Query()]):
    return success(data=await service.list_templates(query))


@check_api.post("/templates")
async def create_template(payload: TemplateCreate, service: Service):
    return success(data=await service.create_template(payload))


@check_api.get("/templates/{template_id}")
async def template(template_id: str, service: Service):
    return success(data=await service.get_template(template_id))


@check_api.put("/templates/{template_id}/draft")
async def save_draft(template_id: str, payload: DraftInput, service: Service):
    return success(data=await service.save_draft(template_id, payload))


@check_api.patch("/templates/{template_id}")
async def patch_template(template_id: str, payload: TemplatePatch, service: Service):
    return success(data=await service.patch_template(template_id, payload))


@check_api.get("/templates/{template_id}/versions")
async def versions(template_id: str, service: Service, query: Annotated[PageQuery, Query()]):
    return success(data=await service.list_versions(template_id, query))


@check_api.post("/templates/{template_id}/versions")
async def publish_version(template_id: str, payload: RevisionInput, service: Service):
    return success(data=await service.publish_version(template_id, payload))


@check_api.get("/templates/{template_id}/versions/{version_id}")
async def version(template_id: str, version_id: str, service: Service):
    return success(data=await service.get_version(template_id, version_id))


@check_api.get("/plans")
async def plans(service: Service, query: Annotated[PlanQuery, Query()]):
    return success(data=await service.list_plans(query))


@check_api.post("/plans")
async def create_plan(payload: PlanCreate, service: Service):
    return success(data=await service.create_plan(payload))


@check_api.get("/plans/{plan_id}")
async def plan(plan_id: str, service: Service):
    return success(data=await service.get_plan(plan_id))


@check_api.patch("/plans/{plan_id}")
async def patch_plan(plan_id: str, payload: PlanPatch, service: Service):
    return success(data=await service.patch_plan(plan_id, payload))


@check_api.post("/schedule-previews")
async def preview(payload: PreviewInput, service: Service):
    return success(data=await service.preview(payload))


@check_api.get("/tasks")
async def tasks(service: Service, query: Annotated[TaskQuery, Query()]):
    return success(data=await service.list_tasks(query))


@check_api.get("/tasks/{task_id}")
async def task(task_id: str, service: Service):
    return success(data=await service.get_task(task_id))


@check_api.patch("/tasks/{task_id}")
async def cancel_task(task_id: str, payload: TaskCancel, service: Service):
    return success(data=await service.cancel_task(task_id, payload))


@check_api.get("/statistics")
async def statistics(service: Service, query: Annotated[DateResourceQuery, Query()]):
    return success(data=await service.statistics(query))


@check_api.post("/images")
async def upload_image(request: Request, service: Service,
                       file: UploadFile = File(...), purpose: str = Form(...),
                       template_id: str | None = Form(None), task_id: str | None = Form(None)):
    form = await request.form()
    if any(key not in {"file", "purpose", "template_id", "task_id"} or len(form.getlist(key)) != 1 for key in form):
        await file.close()
        fail(400, "VALIDATION_ERROR", "图片上传包含未知或重复字段")
    try:
        payload = ImageUploadInput(purpose=purpose, template_id=template_id, task_id=task_id)
    except ValidationError:
        await file.close()
        raise
    return success(data=await service.upload_image(payload, file))


@check_api.get("/images/{image_id}/content")
async def image_content(image_id: str, service: Service):
    path, content_type = await service.image_content(image_id)
    try:
        # Images are bounded to 10 MiB. Finish opening/reading before response
        # headers, so a concurrent deletion returns 404 rather than a broken 200.
        content = await asyncio.to_thread(path.read_bytes)
    except FileNotFoundError:
        fail(404, "RESOURCE_NOT_FOUND", "图片已清理")
    except OSError:
        fail(503, "SERVICE_UNAVAILABLE", "图片存储暂不可用")
    return Response(content, media_type=content_type,
                    headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@check_api.delete("/images/{image_id}")
async def delete_image(image_id: str, service: Service):
    return success(data=await service.delete_image(image_id))


@check_api.post("/tasks/{task_id}/submissions")
async def submit(task_id: str, payload: SubmissionInput, service: Service):
    return success(data=await service.submit(task_id, payload))


@check_api.get("/records")
async def records(service: Service, query: Annotated[RecordQuery, Query()]):
    return success(data=await service.list_records(query))


@check_api.get("/records/{record_id}")
async def record(record_id: str, service: Service):
    return success(data=await service.get_record(record_id))
