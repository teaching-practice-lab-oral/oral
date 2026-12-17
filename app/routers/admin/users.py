import asyncio
import io
import logging
import uuid
from zipfile import BadZipFile, ZipFile

from pydantic import ValidationError
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, UploadFile, File, Path, Query, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

import openpyxl
from openpyxl.utils.exceptions import InvalidFileException

from app.auth import get_current_admin, verify_admin_password_or_raise
from app.config import settings
from app.database import get_db, SessionLocal
from app.models import (
    User, Assignment, Submission, ApiUsageLog, CostlyActionUsageLog, LoginEvent, ActiveSession,
    EmailJob, AssignmentReminder,
)
from app.schemas import (
    UserCreate, UserUpdate, UserResponse, UserListResponse,
    AdminDashboardStats,
    ImportSummary, ImportedUserDetail, SendImportEmailsRequest,
    SendPasswordLinkRequest, DeleteConfirmRequest,
    DeliveryJobStartResponse, DeliveryJobStatusResponse, UserMailActionResponse,
)
from app.services import mail
from app.services.admin_audit import log_admin_action, snapshot_user, summarize_imported_users
from app.services.admin_scope import (
    apply_student_visibility_filter,
    apply_user_visibility_filter,
    ensure_admin_can_access_user,
    ensure_admin_can_assign_course_num,
    assignment_visible_to_admin,
    ensure_privileged_admin,
    is_privileged_admin,
    normalize_course_num,
)
from app.services.password_links import (
    issue_password_link,
    link_purpose_for,
    unusable_password_hash,
)
from app.services.input_validator import normalize_http_text, normalize_user_text
from app.services.submission_assets import (
    enqueue_submission_asset_cleanup,
    list_submission_asset_refs,
    process_object_deletion_queue_async,
)
from app.utils import taipei_now

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin"])

_IMPORT_FIELD_LABELS = {
    "student_id": "學號",
    "name": "姓名",
    "email": "電子郵件",
    "backup_email": "備用信箱",
    "course_num": "課號",
}
MAX_IMPORT_XLSX_BYTES = 6 * 1024 * 1024
MAX_IMPORT_XLSX_EXPANDED_BYTES = 50 * 1024 * 1024
MAX_IMPORT_XLSX_MEMBER_BYTES = 20 * 1024 * 1024
MAX_IMPORT_XLSX_MEMBERS = 100
# Matches the deployment's supported concurrent-student scale and keeps a
# single synchronous request within a practical reverse-proxy time budget.
MAX_IMPORT_ROWS = 200
MAX_IMPORT_COLUMNS = 5
MAX_IMPORT_SCAN_ROWS = MAX_IMPORT_ROWS + 1  # one header row plus data
_import_capacity = asyncio.Semaphore(2)
_import_guard = asyncio.Lock()
_active_import_admin_ids: set[int] = set()
_IMPORT_ADVISORY_LOCK_KEY = 7_681_000_001


def _validate_xlsx_archive(content: bytes) -> None:
    """Bound XLSX ZIP expansion before openpyxl reads shared strings/XML."""
    try:
        with ZipFile(io.BytesIO(content)) as archive:
            members = archive.infolist()
            if len(members) > MAX_IMPORT_XLSX_MEMBERS:
                raise HTTPException(status_code=400, detail="XLSX 內含過多檔案，請重新匯出後再上傳。")
            expanded = 0
            for member in members:
                if member.file_size > MAX_IMPORT_XLSX_MEMBER_BYTES:
                    raise HTTPException(status_code=413, detail="XLSX 解壓後內容過大，請縮小資料量。")
                expanded += member.file_size
                if expanded > MAX_IMPORT_XLSX_EXPANDED_BYTES:
                    raise HTTPException(status_code=413, detail="XLSX 解壓後內容過大，請縮小資料量。")
    except BadZipFile:
        raise HTTPException(status_code=400, detail="匯入檔案格式不正確，請上傳有效的 XLSX 檔案。")


def _validate_xlsx_dimensions(ws) -> None:
    """Reject sparse sheets whose declared grid would make read-only iteration expensive."""
    if (ws.max_row or 0) > MAX_IMPORT_SCAN_ROWS or (ws.max_column or 0) > MAX_IMPORT_COLUMNS:
        raise HTTPException(
            status_code=400,
            detail=f"XLSX 僅可使用 A:E 欄，且一次最多匯入 {MAX_IMPORT_ROWS} 筆學生資料。",
        )


def _acquire_cross_worker_import_lock(db: Session):
    """Use a dedicated Postgres advisory-lock connection across the whole job."""
    engine = db.get_bind()
    if engine.dialect.name != "postgresql":
        return None
    connection = engine.connect()
    acquired = connection.execute(
        text("SELECT pg_try_advisory_lock(:key)"),
        {"key": _IMPORT_ADVISORY_LOCK_KEY},
    ).scalar()
    if not acquired:
        connection.close()
        raise HTTPException(status_code=429, detail="目前已有匯入作業正在處理，請稍後再試。")
    return connection


def _release_cross_worker_import_lock(connection) -> None:
    if connection is None:
        return
    try:
        connection.execute(
            text("SELECT pg_advisory_unlock(:key)"),
            {"key": _IMPORT_ADVISORY_LOCK_KEY},
        )
    finally:
        connection.close()

def _ensure_can_disable_user(admin: User, user: User) -> None:
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="無法停用自己的帳號")
    if user.student_id == settings.PROTECTED_ADMIN_STUDENT_ID:
        raise HTTPException(status_code=403, detail="此帳號不允許被停用")
    if user.role == "admin":
        ensure_privileged_admin(admin, "只有指定管理員可管理管理員帳號")
    if user.role == "student" and not is_privileged_admin(admin):
        raise HTTPException(status_code=403, detail="只有指定管理員可停用學生帳號")


def _ensure_can_delete_user(admin: User, user: User) -> None:
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="無法刪除自己的帳號")
    if user.student_id == settings.PROTECTED_ADMIN_STUDENT_ID:
        raise HTTPException(status_code=403, detail="此帳號不允許被刪除")
    if user.role == "admin":
        ensure_privileged_admin(admin, "只有指定管理員可管理管理員帳號")
    if user.role == "student" and not is_privileged_admin(admin):
        raise HTTPException(status_code=403, detail="只有指定管理員可刪除學生帳號")


def _ensure_protected_admin_course_num(user: User, course_num: str | None) -> None:
    if user.student_id == settings.PROTECTED_ADMIN_STUDENT_ID and normalize_course_num(course_num) is not None:
        raise HTTPException(status_code=403, detail="受保護管理員不可被指定課號")


def _validate_setup_link_batch(
    user_ids: list[int],
    admin: User,
    db: Session,
) -> list[User]:
    """Accept only in-scope students who have not yet set their own password."""
    if len(set(user_ids)) != len(user_ids):
        raise HTTPException(status_code=400, detail="帳號清單包含重複使用者")

    rows = db.query(User).filter(User.id.in_(user_ids)).all()
    rows_by_id = {row.id: row for row in rows}
    validated: list[User] = []
    for user_id in user_ids:
        user = rows_by_id.get(user_id)
        if user is None:
            raise HTTPException(status_code=404, detail=f"找不到使用者：{user_id}")
        ensure_admin_can_access_user(admin, user)
        if user.role != "student":
            raise HTTPException(status_code=400, detail="帳號清單只能包含學生帳號")
        if not user.is_active:
            raise HTTPException(status_code=400, detail=f"帳號已停用：{user.student_id}")
        if not user.must_change_password:
            raise HTTPException(
                status_code=400,
                detail=f"{user.student_id} 已設定過密碼，請改用使用者列表的「寄送密碼設定連結」",
            )
        validated.append(user)
    return validated


def _get_account_email_job_for_admin(
    db: Session,
    admin: User,
    job_id: str,
) -> EmailJob:
    """Return an account-delivery job only to its creator or protected admin."""
    job = (
        db.query(EmailJob)
        .filter(
            EmailJob.id == job_id,
            EmailJob.kind == "account",
        )
        .first()
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Email job not found")
    if job.created_by_id != admin.id and not is_privileged_admin(admin):
        # Do not reveal whether another administrator's unguessable job ID is valid.
        raise HTTPException(status_code=404, detail="Email job not found")
    return job


# ── Dashboard ─────────────────────────────────────────────────────────────────

@router.get("/dashboard", response_model=AdminDashboardStats)
def dashboard(
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    visible_students = apply_student_visibility_filter(db.query(User), admin).all()
    visible_student_ids = [student.id for student in visible_students]
    visible_assignments = [
        assignment
        for assignment in db.query(Assignment).all()
        if assignment_visible_to_admin(admin, assignment)
    ]
    visible_assignment_ids = [assignment.id for assignment in visible_assignments]

    total_students = len(visible_students)
    total_assignments = len(visible_assignments)
    total_submissions = (
        db.query(Submission)
        .filter(
            Submission.user_id.in_(visible_student_ids) if visible_student_ids else False,
            Submission.assignment_id.in_(visible_assignment_ids) if visible_assignment_ids else False,
        )
        .count()
        if visible_student_ids and visible_assignment_ids
        else 0
    )
    completed_submissions = db.query(Submission).filter(
        Submission.submitted_at.isnot(None),
        Submission.user_id.in_(visible_student_ids) if visible_student_ids else False,
        Submission.assignment_id.in_(visible_assignment_ids) if visible_assignment_ids else False,
    ).count() if visible_student_ids and visible_assignment_ids else 0
    today_start = taipei_now().replace(hour=0, minute=0, second=0, microsecond=0)
    today_api_calls = db.query(ApiUsageLog).filter(
        ApiUsageLog.called_at >= today_start,
        ApiUsageLog.user_id.in_(visible_student_ids) if visible_student_ids else False,
    ).count() if visible_student_ids else 0
    return AdminDashboardStats(
        total_students=total_students,
        total_assignments=total_assignments,
        total_submissions=total_submissions,
        completed_submissions=completed_submissions,
        today_api_calls=today_api_calls,
    )


# ── Classes ───────────────────────────────────────────────────────────────────

@router.get("/classes")
def list_classes(
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    rows = (
        apply_student_visibility_filter(db.query(User.course_num), admin)
        .filter(User.course_num.isnot(None))
        .distinct()
        .order_by(User.course_num)
        .all()
    )
    return [r[0] for r in rows]


# ── Users ─────────────────────────────────────────────────────────────────────

@router.get("/users", response_model=UserListResponse)
def list_users(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    course_num: str = Query(None, max_length=64),
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    course_num = normalize_http_text(course_num, field_name="course_num")
    query = apply_user_visibility_filter(db.query(User), admin)
    if course_num:
        query = query.filter(User.course_num == course_num)
    total = query.count()
    users = query.offset(skip).limit(limit).all()
    return UserListResponse(total=total, users=[UserResponse.model_validate(u) for u in users])


@router.post("/users", response_model=UserMailActionResponse, status_code=201)
async def create_user(
    payload: UserCreate,
    request: Request,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    existing = db.query(User).filter(User.student_id == payload.student_id).first()
    if existing:
        raise HTTPException(status_code=400, detail="Student ID already exists")
    if payload.role == "admin":
        ensure_privileged_admin(admin, "只有指定管理員可建立管理員帳號")
        if payload.backup_email is not None:
            raise HTTPException(status_code=400, detail="僅學生帳號可設定備用信箱")
    ensure_admin_can_assign_course_num(admin, payload.course_num)
    user = User(
        student_id=payload.student_id,
        name=payload.name,
        email=str(payload.email),
        backup_email=str(payload.backup_email) if payload.backup_email else None,
        hashed_password=await asyncio.to_thread(unusable_password_hash),
        role=payload.role,
        course_num=payload.course_num or None,
        is_active=True,
        must_change_password=True,
    )
    _ensure_protected_admin_course_num(user, payload.course_num)
    db.add(user)
    db.flush()
    log_admin_action(
        db,
        admin,
        "admin.user.create",
        request=request,
        target_type="user",
        target_id=user.id,
        target_label=user.student_id,
        after=snapshot_user(user),
        summary=f"建立 {user.role} 帳號 {user.student_id}",
    )
    setup_url, expires_at = issue_password_link(db, user, purpose="setup", issued_by=admin)
    db.commit()
    db.refresh(user)
    try:
        await mail.send_account_setup_link(
            user.email, user.name, user.student_id, setup_url, expires_at,
            user.backup_email, user.role,
        )
    except Exception:
        logger.exception("Failed to send account setup link to user id=%s", user.id)
        return UserMailActionResponse(
            message="使用者已建立，但密碼設定連結寄送失敗，請確認信箱後在使用者列表按「寄送密碼設定連結」補寄。",
            email_sent=False,
        )
    return UserMailActionResponse(message="使用者建立成功，已寄送密碼設定連結。")


@router.post("/users/import", response_model=ImportSummary)
async def import_users(
    request: Request,
    file: UploadFile = File(...),
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    try:
        original_filename = normalize_user_text(file.filename or "xlsx-import", field_name="匯入檔名")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not original_filename or len(original_filename) > 256:
        raise HTTPException(status_code=422, detail="匯入檔名不可為空且不得超過 256 個字元。")
    content = await file.read(MAX_IMPORT_XLSX_BYTES + 1)
    if len(content) > MAX_IMPORT_XLSX_BYTES:
        raise HTTPException(status_code=413, detail="匯入檔案過大，上限為 6 MiB。")
    _validate_xlsx_archive(content)
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except (BadZipFile, InvalidFileException, OSError, ValueError):
        raise HTTPException(status_code=400, detail="匯入檔案格式不正確，請上傳有效的 XLSX 檔案。")
    ws = wb.active
    try:
        _validate_xlsx_dimensions(ws)
    except HTTPException:
        wb.close()
        raise

    async with _import_guard:
        if admin.id in _active_import_admin_ids:
            wb.close()
            raise HTTPException(status_code=429, detail="您已有一個匯入作業正在處理，請完成後再試。")
        _active_import_admin_ids.add(admin.id)

    advisory_connection = None
    try:
        advisory_connection = _acquire_cross_worker_import_lock(db)
        async with _import_capacity:
            created = 0
            skipped = 0
            errors = []
            imported_users: list[ImportedUserDetail] = []
            data_rows = 0

            for row_idx, row in enumerate(
                ws.iter_rows(
                    min_row=2,
                    max_row=MAX_IMPORT_SCAN_ROWS,
                    max_col=MAX_IMPORT_COLUMNS,
                    values_only=True,
                ),
                start=2,
            ):
                if not row or all(v is None for v in row):
                    continue
                data_rows += 1
                if data_rows > MAX_IMPORT_ROWS:
                    db.rollback()
                    raise HTTPException(
                        status_code=400,
                        detail=f"一次最多匯入 {MAX_IMPORT_ROWS} 筆學生資料，請分批上傳。",
                    )
                try:
                    student_id = str(row[0]).strip() if row[0] is not None else ""
                    name = str(row[1]).strip() if len(row) > 1 and row[1] is not None else ""
                    email = str(row[2]).strip() if len(row) > 2 and row[2] is not None else ""
                    course_num = str(row[3]).strip() if len(row) > 3 and row[3] is not None else None
                    backup_email = str(row[4]).strip() if len(row) > 4 and row[4] is not None else None
                    course_num = course_num or None
                    backup_email = backup_email or None

                    if not student_id or not name or not email:
                        errors.append(f"第 {row_idx} 列：學號、姓名與電子郵件不可空白")
                        skipped += 1
                        continue

                    validated_input = UserCreate(
                        student_id=student_id,
                        name=name,
                        email=email,
                        backup_email=backup_email,
                        role="student",
                        course_num=course_num,
                    )
                    student_id = validated_input.student_id
                    name = validated_input.name
                    email = str(validated_input.email)
                    backup_email = (
                        str(validated_input.backup_email)
                        if validated_input.backup_email
                        else None
                    )
                    course_num = validated_input.course_num
                    ensure_admin_can_assign_course_num(admin, course_num)

                    existing = db.query(User).filter(User.student_id == student_id).first()
                    if existing:
                        skipped += 1
                        continue

                    # bcrypt is deliberately off the event-loop thread.  The
                    # module semaphore caps total concurrent import CPU work.
                    hashed_password = await asyncio.to_thread(unusable_password_hash)
                    with db.begin_nested():
                        user = User(
                            student_id=student_id,
                            name=name,
                            email=email,
                            backup_email=backup_email,
                            hashed_password=hashed_password,
                            role="student",
                            course_num=course_num,
                            is_active=True,
                            must_change_password=True,
                        )
                        db.add(user)
                        db.flush()
                        imported_detail = ImportedUserDetail(
                            user_id=user.id,
                            student_id=student_id,
                            name=name,
                            email=email,
                            backup_email=backup_email,
                            course_num=course_num,
                        )
                    imported_users.append(imported_detail)
                    created += 1
                except HTTPException:
                    raise
                except ValidationError as exc:
                    fields = dict.fromkeys(
                        _IMPORT_FIELD_LABELS.get(str(error["loc"][0]), "資料") if error["loc"] else "資料"
                        for error in exc.errors()
                    )
                    errors.append(f"第 {row_idx} 列：{'、'.join(fields)}格式不正確")
                    skipped += 1
                except Exception:
                    logger.exception("Import of spreadsheet row %s failed", row_idx)
                    errors.append(f"第 {row_idx} 列：系統無法匯入此筆資料，請稍後再試")
                    skipped += 1

            db.commit()
    finally:
        wb.close()
        _release_cross_worker_import_lock(advisory_connection)
        async with _import_guard:
            _active_import_admin_ids.discard(admin.id)
    log_admin_action(
        db,
        admin,
        "admin.user.import_xlsx",
        request=request,
        target_type="user_batch",
        target_label=original_filename,
        summary=f"匯入 XLSX 使用者：建立 {created} 筆，略過 {skipped} 筆",
        details={
            "filename": original_filename,
            "created": created,
            "skipped": skipped,
            "error_count": len(errors),
            "errors": errors[:20],
            "imported_users": summarize_imported_users(imported_users),
        },
    )
    db.commit()
    return ImportSummary(
        total=created + skipped,
        created=created,
        skipped=skipped,
        errors=errors,
        imported_users=imported_users,
    )


# Bounded fan-out + per-message retry. Outlook throttles bursts of concurrent logins,
# so we keep concurrency low and back off on failure rather than hammering. With a
# batch of 150+ this runs for minutes — far past the ~100s Cloudflare/gunicorn request
# window — so it MUST run in the background, not inline with the HTTP response.
_EMAIL_CONCURRENCY = 2
_EMAIL_MAX_ATTEMPTS = 3
_EMAIL_RETRY_BACKOFF = 2.0  # seconds, multiplied by attempt number
_EMAIL_PACE = 0.4           # small gap after each send to ease Outlook rate limits


async def _run_email_job(job_id: str, user_ids: list[int], admin_id: int) -> None:
    """Background worker: issue and send every account setup link, recording progress to EmailJob."""
    sem = asyncio.Semaphore(_EMAIL_CONCURRENCY)
    db = SessionLocal()
    sent = 0
    failed_emails: list[str] = []
    failed_user_ids: list[int] = []

    job = db.get(EmailJob, job_id)
    if job is not None:
        job.state = "running"
        db.commit()

    def _record_progress(*, final: bool = False) -> None:
        job = db.get(EmailJob, job_id)
        if job is None:
            return
        job.processed = sent + len(failed_user_ids)
        job.succeeded = sent
        job.failed = len(failed_user_ids)
        job.details = {"failed_emails": list(failed_emails), "failed_user_ids": list(failed_user_ids)}
        if final:
            job.state = "completed"
            job.completed_at = taipei_now()
        db.commit()

    async def _send_one(user_id: int) -> tuple[int, str | None]:
        async with sem:
            # Issue exactly one link per user; retries resend the same link.
            # The DB session is only touched here, before any await, so the
            # concurrent sends never interleave on it.
            email = None
            try:
                admin = db.get(User, admin_id)
                user = db.get(User, user_id)
                if user is None or not user.is_active or not user.must_change_password:
                    return user_id, (user.email if user else str(user_id))
                email, name, student_id, backup = user.email, user.name, user.student_id, user.backup_email
                setup_url, expires_at = issue_password_link(db, user, purpose="setup", issued_by=admin)
                db.commit()
            except Exception:
                # One account must not abort the rest of the batch.
                logger.exception("Failed to issue account setup link for user id=%s", user_id)
                db.rollback()
                return user_id, email or str(user_id)
            for attempt in range(1, _EMAIL_MAX_ATTEMPTS + 1):
                try:
                    await mail.send_account_setup_link(
                        email, name, student_id, setup_url, expires_at, backup,
                    )
                    await asyncio.sleep(_EMAIL_PACE)
                    return user_id, None
                except Exception:
                    if attempt < _EMAIL_MAX_ATTEMPTS:
                        await asyncio.sleep(_EMAIL_RETRY_BACKOFF * attempt)
                        continue
                    logger.exception(
                        "Failed to send account setup link to %s (student_id=%s) after %d attempts",
                        email, student_id, _EMAIL_MAX_ATTEMPTS,
                    )
            return user_id, email

    tasks = [asyncio.create_task(_send_one(user_id)) for user_id in user_ids]
    try:
        for fut in asyncio.as_completed(tasks):
            user_id, failure = await fut
            if failure:
                failed_emails.append(failure)
                failed_user_ids.append(user_id)
            else:
                sent += 1
            _record_progress()
        _record_progress(final=True)
        logger.info("send-import-emails job %s done: %d sent, %d failed", job_id, sent, len(failed_user_ids))
    except Exception:
        logger.exception("Email job %s crashed", job_id)
        # Progress can no longer be recorded, so stop sends that would go untracked.
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            db.rollback()
            job = db.get(EmailJob, job_id)
            if job is not None:
                job.state = "failed"
                job.error = "帳號設定信寄送工作意外中止"
                job.completed_at = taipei_now()
                db.commit()
        except Exception:
            logger.exception("Could not mark email job %s as failed", job_id)
    finally:
        db.close()


@router.post("/users/send-import-emails", response_model=DeliveryJobStartResponse)
async def send_import_emails(
    payload: SendImportEmailsRequest,
    request: Request,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    users = _validate_setup_link_batch(payload.user_ids, admin, db)
    job_id = uuid.uuid4().hex
    job = EmailJob(
        id=job_id,
        kind="account",
        created_by_id=admin.id,
        state="queued",
        total=len(users),
        details={"failed_emails": [], "failed_user_ids": []},
    )
    db.add(job)
    db.commit()
    log_admin_action(
        db,
        admin,
        "admin.user.send_import_emails",
        request=request,
        target_type="email_job",
        target_id=job_id,
        target_label="import-account-emails",
        summary=f"啟動匯入帳號設定信寄送，共 {len(users)} 筆",
        details={
            "job_id": job_id,
            "total": len(users),
            "users": summarize_imported_users(users),
        },
    )
    db.commit()
    # Fire-and-forget: the task keeps the user list in this worker's memory and writes
    # progress to the DB, which the status endpoint reads back (possibly from another worker).
    asyncio.create_task(_run_email_job(job_id, [user.id for user in users], admin.id))
    return DeliveryJobStartResponse(job_id=job_id, total=len(users), state="queued")


@router.get("/users/send-import-emails/{job_id}", response_model=DeliveryJobStatusResponse)
def get_email_job_status(
    job_id: str = Path(min_length=1, max_length=64),
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    job_id = normalize_http_text(job_id, field_name="job_id") or ""
    job = _get_account_email_job_for_admin(db, admin, job_id)
    return DeliveryJobStatusResponse(
        job_id=job.id,
        kind=job.kind,
        state=job.state,
        total=job.total,
        processed=job.processed,
        succeeded=job.succeeded,
        failed=job.failed,
        details=job.details or {},
        error=job.error,
    )


@router.post("/users/{user_id}/send-password-link", response_model=UserMailActionResponse)
async def send_password_link(
    user_id: int,
    payload: SendPasswordLinkRequest,
    request: Request,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Email a one-time link; the account's current password keeps working until replaced."""
    verify_admin_password_or_raise(admin, payload.admin_password, "寄送密碼設定連結")
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    ensure_admin_can_access_user(admin, user)
    if user.role == "admin" and user.id != admin.id:
        ensure_privileged_admin(admin, "只有指定管理員可管理管理員帳號")
    if user.student_id == settings.PROTECTED_ADMIN_STUDENT_ID and user.id != admin.id:
        raise HTTPException(status_code=403, detail="不可替受保護管理員寄送密碼設定連結")
    if not user.is_active:
        raise HTTPException(status_code=400, detail="帳號已停用，請先啟用後再寄送密碼設定連結")
    purpose = link_purpose_for(user)
    link_url, expires_at = issue_password_link(db, user, purpose=purpose, issued_by=admin)
    log_admin_action(
        db,
        admin,
        "admin.user.send_password_link",
        request=request,
        target_type="user",
        target_id=user.id,
        target_label=user.student_id,
        summary=f"寄送密碼{'設定' if purpose == 'setup' else '重設'}連結：{user.student_id}",
        details={"email": user.email, "purpose": purpose, "expires_at": expires_at.isoformat()},
    )
    db.commit()
    logger.info(
        "Admin %s (id=%s) sent a %s password link to user %s (id=%s)",
        admin.student_id, admin.id, purpose, user.student_id, user.id,
    )
    try:
        if purpose == "setup":
            await mail.send_account_setup_link(
                user.email, user.name, user.student_id, link_url, expires_at,
                user.backup_email, user.role,
            )
        else:
            await mail.send_admin_password_reset_link(
                user.email, user.name, link_url, expires_at, user.backup_email, user.role,
            )
    except Exception:
        logger.exception("Failed to send password link to user id=%s", user.id)
        return UserMailActionResponse(
            message="密碼設定連結寄送失敗，請確認使用者信箱與郵件設定後再試一次。",
            email_sent=False,
        )
    return UserMailActionResponse(message="已寄送密碼設定連結到使用者信箱。")


@router.patch("/users/{user_id}", response_model=UserResponse)
def update_user(
    user_id: int,
    payload: UserUpdate,
    request: Request,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    ensure_admin_can_access_user(admin, user)
    if user.role == "admin" and user.id != admin.id:
        ensure_privileged_admin(admin, "只有指定管理員可管理管理員帳號")
    before = snapshot_user(user)
    if payload.role is not None and payload.role != user.role:
        raise HTTPException(status_code=403, detail="不允許變更使用者角色")
    if payload.is_active is not None:
        if not payload.is_active:
            _ensure_can_disable_user(admin, user)
        user.is_active = payload.is_active
    if payload.name is not None:
        user.name = payload.name
    if payload.email is not None:
        user.email = str(payload.email)
    if "backup_email" in payload.model_fields_set:
        if user.role != "student":
            raise HTTPException(status_code=400, detail="僅學生帳號可設定備用信箱")
        user.backup_email = str(payload.backup_email) if payload.backup_email else None
    if "course_num" in payload.model_fields_set:
        ensure_admin_can_assign_course_num(admin, payload.course_num)
        _ensure_protected_admin_course_num(user, payload.course_num)
        user.course_num = payload.course_num or None
    log_admin_action(
        db,
        admin,
        "admin.user.update",
        request=request,
        target_type="user",
        target_id=user.id,
        target_label=user.student_id,
        before=before,
        after=snapshot_user(user),
        summary=f"更新使用者資料：{user.student_id}",
    )
    db.commit()
    db.refresh(user)
    return UserResponse.model_validate(user)


@router.post("/users/{user_id}/delete", status_code=204)
def delete_user_confirmed(
    user_id: int,
    payload: DeleteConfirmRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    verify_admin_password_or_raise(admin, payload.admin_password, "刪除操作")
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    ensure_admin_can_access_user(admin, user)
    _ensure_can_delete_user(admin, user)
    before = snapshot_user(user)
    asset_refs = list_submission_asset_refs(db, user_id=user.id)
    queued_prefixes = enqueue_submission_asset_cleanup(db, asset_refs)
    logger.warning("Admin %s (id=%s) deleted user '%s' (id=%s, role=%s)", admin.student_id, admin.id, user.student_id, user.id, user.role)
    db.query(LoginEvent).filter(LoginEvent.user_id == user.id).update({"user_id": None})
    db.query(ActiveSession).filter(ActiveSession.user_id == user.id).delete()
    db.query(ApiUsageLog).filter(ApiUsageLog.user_id == user.id).delete()
    db.query(CostlyActionUsageLog).filter(CostlyActionUsageLog.user_id == user.id).delete()
    db.query(AssignmentReminder).filter(AssignmentReminder.user_id == user.id).delete()
    db.query(Submission).filter(Submission.user_id == user.id).delete()
    log_admin_action(
        db,
        admin,
        "admin.user.delete",
        request=request,
        target_type="user",
        target_id=user.id,
        target_label=user.student_id,
        before=before,
        summary=f"刪除使用者：{user.student_id}",
        details={"queued_object_prefixes": queued_prefixes},
    )
    db.delete(user)
    db.commit()
    background_tasks.add_task(process_object_deletion_queue_async)
