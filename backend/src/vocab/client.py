"""HTTP-клиент к собственному API. Им пользуются бот и MCP-сервер.

Ни тот, ни другой не ходят в базу напрямую: тогда схему знали бы три
процесса, а обогащение пришлось бы запускать в каждом заново.
"""

from typing import Any
from urllib.parse import quote

import httpx

from .config import Settings


class VocabAPI:
    def __init__(self, cfg: Settings) -> None:
        self._client = httpx.AsyncClient(
            base_url=cfg.api_base_url,
            headers={"X-Token": cfg.api_token},
            # Новое слово ждёт ответа ИИ: до двух попыток по 120 секунд, а для
            # фразы ещё и поиск фраз перед ними.
            timeout=httpx.Timeout(360.0),
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _call(
        self, method: str, url: str, tg_id: int | None = None,
        tg_name: str | None = None, **kwargs: Any,
    ) -> Any:
        headers = {"X-Tg-Id": str(tg_id)} if tg_id is not None else {}
        if tg_name:
            # Заголовок HTTP — только latin-1, а имена бывают кириллицей.
            headers["X-Tg-Name"] = quote(tg_name)
        response = await self._client.request(method, url, headers=headers, **kwargs)
        # raise_for_status, а не молчаливый разбор: ошибку API должен увидеть
        # хендлер бота и сказать о ней пользователю, а не проглотить.
        response.raise_for_status()
        if response.status_code == 204:
            return None
        return response.json()

    async def add_word(
        self, tg_id: int, word: str, pos: str | None = None, as_is: bool = False
    ) -> list[dict[str, Any]]:
        body = await self._call(
            "POST", "/words", tg_id, json={"word": word, "pos": pos, "as_is": as_is}
        )
        return body["entries"]

    async def quiz(self, tg_id: int, limit: int) -> list[dict[str, Any]]:
        body = await self._call("GET", "/quiz", tg_id, params={"limit": limit})
        return body["cards"]

    async def review(self, tg_id: int, card_id: int, rating: int, mode: str) -> None:
        await self._call("POST", "/review", tg_id, json={"card_id": card_id, "rating": rating, "mode": mode})

    async def report(self, tg_id: int, word_id: int, reason: str) -> None:
        await self._call("POST", "/reports", tg_id, json={"word_id": word_id, "reason": reason})

    async def stats(self, tg_id: int) -> dict[str, Any]:
        return await self._call("GET", "/stats", tg_id)

    async def search(self, tg_id: int, query: str, limit: int = 20) -> list[dict[str, Any]]:
        return await self._call(
            "GET", "/words/search", tg_id, params={"q": query, "limit": limit}
        )

    async def top(self, tg_id: int) -> list[dict[str, Any]]:
        return await self._call("GET", "/words/top", tg_id)

    async def weak(self, tg_id: int, limit: int = 20) -> list[dict[str, Any]]:
        return await self._call("GET", "/words/weak", tg_id, params={"limit": limit})

    async def leaderboard(self, tg_id: int) -> dict[str, Any]:
        return await self._call("GET", "/leaderboard", tg_id)

    async def queue(self, tg_id: int) -> list[dict[str, Any]]:
        return (await self._call("GET", "/queue", tg_id))["cards"]

    async def warmup_targets(self) -> list[dict[str, Any]]:
        return await self._call("GET", "/internal/warmup")

    async def verbs(self, tg_id: int) -> dict[str, Any]:
        return await self._call("GET", "/games/verbs", tg_id)

    async def verbs_score(self, tg_id: int, score: int) -> int:
        return (await self._call("POST", "/games/verbs", tg_id, json={"score": score}))["best"]

    async def reminder_targets(self) -> list[dict[str, Any]]:
        return await self._call("GET", "/internal/reminders")

    async def digest(self) -> list[dict[str, Any]]:
        return await self._call("GET", "/internal/digest")

    async def ban(self, word: str) -> None:
        await self._call("POST", "/internal/ban", json={"word": word})

    async def me(self, tg_id: int, tg_name: str | None = None) -> dict[str, Any]:
        return await self._call("GET", "/me", tg_id, tg_name)

    async def teachers(self, tg_id: int) -> list[dict[str, Any]]:
        return await self._call("GET", "/admin/teachers", tg_id)

    async def remove_teacher(self, tg_id: int, user_id: int) -> None:
        await self._call("DELETE", f"/admin/teachers/{user_id}", tg_id)

    async def students(self, tg_id: int) -> list[dict[str, Any]]:
        return await self._call("GET", "/teacher/students", tg_id)

    async def join_class(self, tg_id: int, tg_name: str, code: str) -> dict[str, Any]:
        return await self._call("POST", f"/classes/{code}/join", tg_id, tg_name)

    async def bind_group(
        self, tg_id: int, tg_name: str, chat_id: int, title: str, class_id: int | None = None
    ) -> dict[str, Any]:
        return await self._call(
            "POST", f"/groups/{chat_id}/bind", tg_id, tg_name,
            json={"class_id": class_id, "title": title},
        )

    async def join_group(self, tg_id: int, tg_name: str, chat_id: int) -> dict[str, Any]:
        return await self._call("POST", f"/groups/{chat_id}/join", tg_id, tg_name)

    async def toggle_assistant(
        self, tg_id: int, tg_name: str, chat_id: int, helper_tg_id: int, helper_name: str
    ) -> dict[str, Any]:
        return await self._call(
            "POST", f"/groups/{chat_id}/assistant", tg_id, tg_name,
            json={"tg_id": helper_tg_id, "name": helper_name},
        )

    async def set_homework(
        self, tg_id: int, tg_name: str, chat_id: int, exercises: list[int]
    ) -> dict[str, Any]:
        return await self._call(
            "PUT", f"/groups/{chat_id}/homework", tg_id, tg_name, json={"exercises": exercises}
        )

    async def homework(self, tg_id: int, tg_name: str, chat_id: int) -> dict[str, Any]:
        return await self._call("GET", f"/groups/{chat_id}/homework", tg_id, tg_name)

    async def homework_report(self, tg_id: int, tg_name: str, chat_id: int) -> dict[str, Any]:
        return await self._call("GET", f"/groups/{chat_id}/report", tg_id, tg_name)

    async def test_reminders(self) -> list[dict[str, Any]]:
        return await self._call("GET", "/internal/test-reminders")

    async def teacher_classes(self, tg_id: int) -> list[dict[str, Any]]:
        return await self._call("GET", "/teacher/classes", tg_id)

    async def convert_test(self, tg_id: int, text: str) -> dict[str, Any]:
        return await self._call("POST", "/teacher/tests/convert", tg_id, json={"text": text})

    async def convert_result(self, tg_id: int, job: str) -> dict[str, Any] | None:
        return await self._call("GET", f"/teacher/tests/convert/{job}", tg_id)

    async def start_live_test(
        self, tg_id: int, class_id: int, title: str, questions: list[dict[str, Any]], minutes: int,
    ) -> dict[str, Any]:
        return await self._call(
            "POST", "/teacher/tests/live", tg_id,
            json={"class_id": class_id, "title": title, "questions": questions, "minutes": minutes},
        )

    async def finish_test(self, tg_id: int, test_id: int) -> None:
        await self._call("POST", f"/teacher/tests/{test_id}/finish", tg_id)

    async def test_summaries(self) -> list[dict[str, Any]]:
        return await self._call("POST", "/internal/tests/summaries")

    async def word_of_day(self) -> list[dict[str, Any]]:
        return await self._call("GET", "/internal/word-of-day")

    async def stop_word_of_day(self, tg_id: int) -> None:
        await self._call("POST", "/me/word-of-day/off", tg_id)

    async def answer_feedback(self, tg_id: int, feedback_id: int, text: str | None = None) -> None:
        await self._call("POST", f"/admin/feedback/{feedback_id}/answer", tg_id, json={"text": text})

    async def skip_feedback(self, tg_id: int, feedback_id: int) -> None:
        await self._call("POST", f"/admin/feedback/{feedback_id}/skip", tg_id)
