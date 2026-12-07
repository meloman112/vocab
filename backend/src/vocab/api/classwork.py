"""Классы и тесты учителя. Ответы проверяет сервер: ключ не уходит ученику
до срока, иначе его было бы видно в мини-аппе."""

import asyncio
import base64
import binascii
import json
import logging
import secrets
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status

from .. import classwork, enrich, repo
from ..config import settings
from . import schemas
from .auth import current_user, service_only, teacher_user

router = APIRouter()
log = logging.getLogger(__name__)

CLASS_PREFIX = "class_"
MAX_CLASSES = 20
# Автосдача в мини-аппе, когда время вышло, идёт по сети и приходит чуть позже конца.
SUBMIT_GRACE = timedelta(seconds=20)

_bot_username: str | None = None


async def _telegram(method: str, **payload: Any) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(
            f"https://api.telegram.org/bot{settings().bot_token}/{method}", json=payload
        )
    answer = response.json()
    if not answer.get("ok"):
        raise RuntimeError(f"Telegram {method}: {answer.get('description')}")
    return answer["result"]


async def _bot_link(query: str) -> str:
    global _bot_username
    _bot_username = _bot_username or (await _telegram("getMe"))["username"]
    return f"https://t.me/{_bot_username}?{query}"


async def _class_link(code: str) -> str:
    return await _bot_link(f"start={CLASS_PREFIX}{code}")


def _today():
    return datetime.now(ZoneInfo(settings().tz)).date()


# --- классы ----------------------------------------------------------------------


@router.get("/teacher/classes", response_model=list[schemas.ClassOut])
async def get_classes(request: Request, teacher_id: int = Depends(teacher_user)) -> list[schemas.ClassOut]:
    async with request.app.state.pool.acquire() as conn:
        rows = await repo.teacher_classes(conn, teacher_id)
    return [schemas.ClassOut(**dict(r), link=await _class_link(r["code"])) for r in rows]


@router.post("/teacher/classes", response_model=schemas.ClassOut)
async def post_class(
    body: schemas.ClassIn, request: Request, user_id: int = Depends(current_user)
) -> schemas.ClassOut:
    """Открыта всем: первый же класс делает пользователя учителем."""
    async with request.app.state.pool.acquire() as conn:
        if len(await repo.teacher_classes(conn, user_id)) >= MAX_CLASSES:
            raise HTTPException(status.HTTP_409_CONFLICT, f"у учителя не больше {MAX_CLASSES} классов")
        row = await repo.create_class(conn, user_id, body.name.strip(), secrets.token_urlsafe(9))
    return schemas.ClassOut(**dict(row), link=await _class_link(row["code"]))


@router.post("/classes/{code}/join", response_model=schemas.Joined)
async def join_class(code: str, request: Request, user_id: int = Depends(current_user)) -> schemas.Joined:
    async with request.app.state.pool.acquire() as conn:
        row = await repo.join_class(conn, code, user_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "нет такого класса")
    return schemas.Joined(class_name=row["name"], **{k: row[k] for k in ("teacher", "teacher_tg_id", "joined")})


# --- учитель: тесты --------------------------------------------------------------


# ИИ разбирает контрольную дольше минуты, а прокси перед сервером рвёт запрос
# на 60 с, поэтому разбор идёт в фоне, а мини-апп опрашивает результат.
# Процесс API один, так что словаря в памяти хватает.
_jobs: dict[str, asyncio.Task[schemas.ConvertOut]] = {}


@router.post("/teacher/tests/convert", response_model=schemas.ConvertJob,
             dependencies=[Depends(teacher_user)])
async def convert_test(body: schemas.ConvertIn) -> schemas.ConvertJob:
    """Контрольная (текст или .docx), просьба учителя или правка текущего
    теста → вопросы через ИИ."""
    blocks = []
    if body.docx:
        try:
            blocks.append("Файл контрольной:\n" + classwork.docx_text(base64.b64decode(body.docx, validate=True))[:20000])
        except (binascii.Error, classwork.QuestionError) as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Это не файл Word (.docx)") from exc
    if body.questions:
        current = [classwork.to_ai(q.model_dump()) for q in body.questions]
        blocks.append("Текущий тест:\n" + json.dumps({"questions": current}, ensure_ascii=False))
    if body.text.strip():
        blocks.append("Сообщение учителя:\n" + body.text.strip())
    if not body.text.strip() and not body.docx:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Пусто: вставь контрольную, выбери файл или напиши, что сделать")
    job = secrets.token_urlsafe(16)
    _jobs[job] = asyncio.create_task(_convert("\n\n".join(blocks)))
    return schemas.ConvertJob(job=job)


@router.get("/teacher/tests/convert/{job}", response_model=schemas.ConvertOut | None,
            dependencies=[Depends(teacher_user)])
async def convert_result(job: str) -> schemas.ConvertOut | None:
    """null — ИИ ещё думает."""
    task = _jobs.get(job)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Разбор потерялся, запусти ещё раз")
    if not task.done():
        return None
    del _jobs[job]
    try:
        return task.result()
    except enrich.EnrichError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "ИИ сейчас не отвечает, попробуй чуть позже.") from exc


async def _convert(text: str) -> schemas.ConvertOut:
    questions, skipped = [], []
    for item in await enrich.convert_test(settings(), text):
        try:
            questions.append(schemas.ConvertedQuestion(**classwork.from_ai(item), note=str(item.get("note") or "").strip()))
        except classwork.QuestionError as exc:
            skipped.append(f"{str(item.get('text') or '')[:200]} — {exc}")
    return schemas.ConvertOut(questions=questions, skipped=skipped)


def _questions(questions: list[schemas.Question]) -> list[dict[str, Any]]:
    plain = [q.model_dump(exclude_none=True) for q in questions]
    try:
        classwork.check(plain)
    except classwork.QuestionError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return plain


@router.post("/teacher/tests", response_model=schemas.TestCreated)
async def post_test(
    body: schemas.TestIn, request: Request, background: BackgroundTasks,
    teacher_id: int = Depends(teacher_user),
) -> schemas.TestCreated:
    questions = _questions(body.questions)
    if body.due < _today():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Срок уже прошёл")
    async with request.app.state.pool.acquire() as conn:
        if not await repo.owns_class(conn, body.class_id, teacher_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "нет такого класса")
        test_id = await repo.create_test(conn, body.class_id, body.title.strip(), questions, body.due)
        tg_ids = await repo.class_member_tg_ids(conn, body.class_id)
        teacher = await repo.student(conn, teacher_id)
        chat_id = await repo.class_chat_id(conn, body.class_id)
    text = (f"📝 Новый тест от {teacher['name']}: «{body.title.strip()}»\n"
            f"Вопросов: {len(questions)} · сдать до {body.due:%d.%m} · одна попытка")
    # Бот пишет в группу класса, а не каждому в личку; без группы — по-старому.
    if chat_id:
        background.add_task(_announce_group, chat_id, text, test_id)
    else:
        background.add_task(_announce, tg_ids, text, test_id)
    return schemas.TestCreated(id=test_id, sent=len(tg_ids))


async def _announce_group(chat_id: int, text: str, test_id: int) -> None:
    # web_app-кнопки в группах не работают, поэтому ссылка t.me/<бот>?startapp.
    button = {"text": "Открыть тест", "url": await _bot_link(f"startapp=test_{test_id}")}
    try:
        await _telegram("sendMessage", chat_id=chat_id, text=text,
                        reply_markup={"inline_keyboard": [[button]]})
    except Exception as exc:  # noqa: BLE001
        log.warning("не отправил тест %s в группу %s: %s", test_id, chat_id, exc)


@router.post("/teacher/tests/live", response_model=schemas.TestCreated)
async def post_live_test(
    body: schemas.LiveTestIn, request: Request, background: BackgroundTasks,
    teacher_id: int = Depends(teacher_user),
) -> schemas.TestCreated:
    """Контрольная на уроке: время идёт с этой секунды. Есть группа класса —
    объявление там с кнопкой «Закончить», нет — каждому ученику в личку."""
    questions = _questions(body.questions)
    title = body.title.strip()
    ends_at = datetime.now(UTC) + timedelta(minutes=body.minutes)
    async with request.app.state.pool.acquire() as conn:
        if not await repo.owns_class(conn, body.class_id, teacher_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "нет такого класса")
        chat_id = await repo.class_chat_id(conn, body.class_id)
        tg_ids = await repo.class_member_tg_ids(conn, body.class_id)
        test_id = await repo.create_test(conn, body.class_id, title, questions, _today(), ends_at)
    until = ends_at.astimezone(ZoneInfo(settings().tz))
    text = (f"📝 Контрольная «{title}»\nВопросов: {len(questions)} · "
            f"время: {body.minutes} мин, до {until:%H:%M} · одна попытка")
    if chat_id is None:
        background.add_task(_announce, tg_ids, text, test_id)
        return schemas.TestCreated(id=test_id, sent=len(tg_ids))
    buttons = [
        {"text": "Открыть", "url": await _bot_link(f"startapp=test_{test_id}")},
        {"text": "⏹ Закончить", "callback_data": f"examstop:{test_id}"},
    ]
    await _telegram("sendMessage", chat_id=chat_id, reply_markup={"inline_keyboard": [buttons]}, text=text)
    return schemas.TestCreated(id=test_id, sent=len(tg_ids))


@router.post("/teacher/tests/{test_id}/finish", status_code=status.HTTP_204_NO_CONTENT)
async def finish_test(test_id: int, request: Request, teacher_id: int = Depends(teacher_user)) -> None:
    async with request.app.state.pool.acquire() as conn:
        if await repo.teacher_test(conn, test_id, teacher_id, settings().tz) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "нет такого теста")
        await repo.finish_test(conn, test_id)


async def _announce(tg_ids: list[int], text: str, test_id: int) -> None:
    for tg_id in tg_ids:
        await _send_test(tg_id, text, test_id)


async def _send_test(tg_id: int, text: str, test_id: int) -> None:
    """Сообщение ученику с кнопкой, открывающей тест. Ученик, заблокировавший
    бота, не должен обрывать рассылку остальным."""
    button = {"text": "Открыть тест", "web_app": {"url": f"{settings().miniapp_url}?screen=test&id={test_id}"}}
    try:
        await _telegram("sendMessage", chat_id=tg_id, text=text,
                        reply_markup={"inline_keyboard": [[button]]})
    except Exception as exc:  # noqa: BLE001
        log.warning("не отправил тест %s ученику %s: %s", test_id, tg_id, exc)


@router.get("/teacher/tests", response_model=list[schemas.TestRow])
async def get_tests(request: Request, teacher_id: int = Depends(teacher_user)) -> list[schemas.TestRow]:
    async with request.app.state.pool.acquire() as conn:
        rows = await repo.teacher_tests(conn, teacher_id, settings().tz)
    return [schemas.TestRow(**dict(r)) for r in rows]


@router.get("/teacher/tests/{test_id}", response_model=schemas.TestReport)
async def get_test_report(
    test_id: int, request: Request, teacher_id: int = Depends(teacher_user)
) -> schemas.TestReport:
    async with request.app.state.pool.acquire() as conn:
        test = await repo.teacher_test(conn, test_id, teacher_id, settings().tz)
        if test is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "нет такого теста")
        rows = await repo.test_results(conn, test_id)
        accepted = await repo.test_accepted(conn, test_id)
    return _report(test, rows, accepted)


def _report(test, rows, accepted: dict[int, set[str]]) -> schemas.TestReport:
    questions = test["questions"]
    owner = [qi for qi, q in enumerate(questions) for p in q["parts"] if isinstance(p, dict)]
    correct = [0] * len(owner)
    wrong: list[Counter] = [Counter() for _ in owner]
    students = []
    for r in rows:
        marks = classwork.marks(questions, r["answers"], accepted) if r["answers"] is not None else None
        for i, ok in enumerate(marks or []):
            if ok:
                correct[i] += 1
            else:
                wrong[i][r["answers"][i].strip().lower() if i < len(r["answers"]) else ""] += 1
        students.append(schemas.StudentScore(
            user_id=r["user_id"], name=r["name"], submitted_at=r["submitted_at"],
            score=sum(marks) if marks is not None else None, answers=r["answers"], marks=marks,
        ))
    gaps = [
        schemas.GapStat(gap=i, question=owner[i], correct=correct[i],
                        wrong=[schemas.WrongAnswer(answer=a, count=n) for a, n in wrong[i].most_common()])
        for i in range(len(owner))
    ]
    return schemas.TestReport(
        **{k: test[k] for k in ("id", "title", "due", "ends_at", "class_name", "closed")},
        questions=questions, gaps=gaps, students=students,
    )


@router.post("/teacher/tests/{test_id}/accept", status_code=status.HTTP_204_NO_CONTENT)
async def accept_answer(
    test_id: int, body: schemas.AcceptIn, request: Request, teacher_id: int = Depends(teacher_user)
) -> None:
    """Ответ верный, а ключ его не знал: засчитывается у всех, кто так ответил."""
    async with request.app.state.pool.acquire() as conn:
        test = await repo.teacher_test(conn, test_id, teacher_id, settings().tz)
        if test is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "нет такого теста")
        if body.gap >= len(classwork.gaps(test["questions"])):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "нет такого пропуска")
        await repo.accept_test_answer(conn, test_id, body.gap, classwork.norm(body.answer))


@router.delete("/teacher/tests/{test_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_test(test_id: int, request: Request, teacher_id: int = Depends(teacher_user)) -> None:
    async with request.app.state.pool.acquire() as conn:
        if not await repo.delete_test(conn, test_id, teacher_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "нет такого теста")


# --- ученик ----------------------------------------------------------------------


def _student_view(row, accepted: dict[int, set[str]]) -> schemas.StudentTest:
    """До срока ученик видит вопросы без ответов и свои ответы; после срока —
    ключ, отметки и балл."""
    questions = row["questions"]
    show = row["closed"] and row["answers"] is not None
    marks = classwork.marks(questions, row["answers"], accepted) if show else None
    return schemas.StudentTest(
        **{k: row[k] for k in ("id", "title", "due", "ends_at", "teacher", "closed", "submitted_at", "answers")},
        total=len(classwork.gaps(questions)),
        score=sum(marks) if marks is not None else None,
        questions=questions if row["closed"] else classwork.hide_answers(questions),
        marks=marks,
    )


@router.get("/tests", response_model=list[schemas.StudentTest])
async def get_my_tests(request: Request, user_id: int = Depends(current_user)) -> list[schemas.StudentTest]:
    async with request.app.state.pool.acquire() as conn:
        rows = await repo.student_tests(conn, user_id, settings().tz)
        return [_student_view(r, await repo.test_accepted(conn, r["id"])) for r in rows]


@router.get("/tests/{test_id}", response_model=schemas.StudentTest)
async def get_my_test(test_id: int, request: Request, user_id: int = Depends(current_user)) -> schemas.StudentTest:
    async with request.app.state.pool.acquire() as conn:
        row = await repo.student_test(conn, test_id, user_id, settings().tz)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Этого теста нет в твоих классах")
        return _student_view(row, await repo.test_accepted(conn, test_id))


def _can_submit(row, now: datetime) -> bool:
    if not row["closed"]:
        return True
    return row["ends_at"] is not None and now < row["ends_at"] + SUBMIT_GRACE


@router.post("/tests/{test_id}/submit", status_code=status.HTTP_204_NO_CONTENT)
async def submit_test(
    test_id: int, body: schemas.SubmitIn, request: Request, background: BackgroundTasks,
    user_id: int = Depends(current_user),
) -> None:
    async with request.app.state.pool.acquire() as conn:
        row = await repo.student_test(conn, test_id, user_id, settings().tz)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Этого теста нет в твоих классах")
        if not _can_submit(row, datetime.now(UTC)):
            raise HTTPException(status.HTTP_410_GONE, "Срок сдачи прошёл")
        if len(body.answers) != len(classwork.gaps(row["questions"])):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Ответы не совпадают с вопросами")
        answers = [a.strip() for a in body.answers]
        if not await repo.submit_test(conn, test_id, user_id, answers):
            raise HTTPException(status.HTTP_409_CONFLICT, "Тест уже сдан")
    background.add_task(_ai_check, request.app.state.pool, test_id, row["questions"], answers)


async def _ai_check(pool, test_id: int, questions: list[dict[str, Any]], answers: list[str]) -> None:
    """Ответ не совпал с ключом — судит ИИ. Верный засчитывается, как
    «Засчитать» учителя: у всех, кто ответил так же."""
    async with pool.acquire() as conn:
        accepted = await repo.test_accepted(conn, test_id)
    for gap, task, question, key, answer in classwork.for_ai_check(questions, answers, accepted):
        try:
            verdict = await enrich.recheck(settings(), task, question, key, answer)
        except enrich.EnrichError:
            # Причина уже в логе; ответ остаётся неверным, пока не засчитает учитель.
            return
        if verdict["ok"]:
            async with pool.acquire() as conn:
                await repo.accept_test_answer(conn, test_id, gap, classwork.norm(answer))


@router.get("/internal/test-reminders", response_model=list[schemas.TestReminder],
            dependencies=[Depends(service_only)])
async def test_reminders(request: Request) -> list[schemas.TestReminder]:
    """Кто не сдал тест со сроком завтра — бот напомнит."""
    async with request.app.state.pool.acquire() as conn:
        rows = await repo.test_reminders(conn, settings().tz)
    return [schemas.TestReminder(**dict(r)) for r in rows]


def _summary(test, rows, accepted: dict[int, set[str]]) -> schemas.TestSummary:
    """Итог контрольной для группы. Вопрос верен, если верны все его пропуски."""
    questions = test["questions"]
    gap_question = [qi for qi, q in enumerate(questions) for p in q["parts"] if isinstance(p, dict)]
    correct = [0] * len(questions)
    students = []
    for r in rows:
        if r["answers"] is None:
            students.append(schemas.SummaryStudent(name=r["name"], score=None))
            continue
        marks = classwork.marks(questions, r["answers"], accepted)
        missed = {gap_question[i] for i, ok in enumerate(marks) if not ok}
        for qi in range(len(questions)):
            correct[qi] += qi not in missed
        students.append(schemas.SummaryStudent(name=r["name"], score=sum(marks)))
    answered = sum(s.score is not None for s in students)
    hardest = sorted((c, qi) for qi, c in enumerate(correct) if c < answered)[:3]
    return schemas.TestSummary(
        test_id=test["id"], chat_id=test["chat_id"], title=test["title"], total=len(gap_question),
        students=students,
        hard=[schemas.HardQuestion(question=qi + 1, correct=c, answered=answered) for c, qi in hardest],
    )


@router.post("/internal/tests/summaries", response_model=list[schemas.TestSummary],
             dependencies=[Depends(service_only)])
async def test_summaries(request: Request) -> list[schemas.TestSummary]:
    """Закончившиеся контрольные, о которых группе ещё не писали: помечает их
    и отдаёт боту итоги. Транзакция — чтобы два вызова не вернули одно и то же."""
    async with request.app.state.pool.acquire() as conn, conn.transaction():
        tests = await repo.claim_summaries(conn, SUBMIT_GRACE)
        return [
            _summary(t, await repo.test_results(conn, t["id"]), await repo.test_accepted(conn, t["id"]))
            for t in tests
        ]
