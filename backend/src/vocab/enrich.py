"""Запросы к DeepSeek: содержимое карточки для леммы и поиск фраз в тексте."""

import json
import logging
import re
from collections.abc import AsyncIterator
from typing import Any

import httpx

from .config import Settings

log = logging.getLogger(__name__)

WORD_PROMPT = """\
Ты составляешь карточки для запоминания английских слов и устойчивых фраз.
Отвечай только JSON-объектом с полями:

translation — перевод на русский, 1-3 самых частых значения через запятую.
ipa — транскрипция IPA без косых черт.
pos — часть речи одним английским словом (noun, verb, adjective, adverb, phrase).
forms — для глагола три формы через « · » (go · went · gone), для
  существительного с неправильным множественным числом — ед. и мн. (child · children),
  иначе пустая строка.
irregular — true, если глагол неправильный или множественное число неправильное.
examples — массив из двух объектов {"en": ..., "ru": ...}: простые предложения
  уровня A2-B1 не длиннее 12 слов и их перевод.
zipf — насколько часто это встречается в английском, по шкале Zipf с одним
  знаком после запятой: 7 — как "the", 6 — как "go", 5 — как "read",
  4 — как "reliable", 3 — как "redundant", 2 — совсем редко.
level — уровень CEFR, на котором это обычно изучают: A1, A2, B1, B2, C1 или C2.

Если указана часть речи, вся карточка — перевод, примеры, формы — должна быть
в этой части речи, и pos в ответе — ровно она: «book, часть речи: verb» —
бронировать, а не книга.

Никаких пояснений и markdown вне JSON.
"""

PHRASES_PROMPT = """\
Тебе пришлют английский текст. Найди в нём устойчивые выражения, которые стоит
учить целиком: фразовые глаголы (give up), идиомы (by the way), парные и
повторные конструкции (more and more, the more... the better), устойчивые
связки (as soon as, in order to).

Отдельные слова и свободные сочетания не нужны. Каждую фразу приведи к
словарной форме в нижнем регистре: gave up → give up.

Отвечай только JSON-объектом {"phrases": [...]}. Ничего не нашёл — пустой массив.
"""

SENSE_PROMPT = """\
Тебе пришлют английское слово, его перевод из словаря и предложение, где
оно встретилось. Подходит ли этот перевод к значению слова именно в этом
предложении? flat «плоский» в «We cleaned our flat» — нет (там «квартира»).
Отвечай только JSON-объектом {"fits": true|false}.
"""
FEEDBACK_PROMPT = """\
Ты помогаешь команде Vocab — бесплатного приложения в Telegram для изучения
английского (тетрадь по грамматике и карточки слов) — отвечать пользователям.
Тебе пришлют вид сообщения (отзыв, идея, ошибка в приложении или ошибка в
задании тетради) и текст пользователя; для задания — само предложение,
задание, перевод и разбор правильного ответа из ключа.

Напиши черновик ответа по-русски на «ты», 1–4 предложения, тепло и по делу.
Не обещай сроков и того, чего не знаешь: «передали», «посмотрим», «учтём».
Если человек сообщил об ошибке в задании, проверь по грамматике, кто прав.
Ключ верен — мягко объясни правило на этом предложении. Прав ученик —
поблагодари и скажи, что исправим. Не подписывайся.

Отвечай только JSON-объектом {"reply": "..."}.
"""
TRANSLATE_PROMPT = """\
Ты переводчик для русскоязычного ученика, который учит английский.
Тебе пришлют английский текст — фразу или предложение из учебника, иногда
с пропусками (___) или подсказками в скобках. Переведи его на русский
естественно и точно; пропуски и скобки оставь как есть.

Отвечай только JSON-объектом {"translation": "..."}.
"""

TEST_PROMPT = """\
Ты помогаешь учителю английского собрать онлайн-тест. Тебе пришлют файл
контрольной, сообщение учителя или текущий тест — что-то одно или вместе.
- Есть готовая контрольная (файл или текст в сообщении) — перенеси все её
  задания по порядку, ничего не добавляя. Образец («Example», «0.») не переноси.
- Сообщение — просьба составить тест («15 вопросов на Past Simple, B1») —
  составь сам; если вид заданий не назван, смешай разные виды.
- Есть текущий тест — верни его целиком, изменив только то, о чём просит учитель.

Вопрос — объект {"task", "text", "answers", "options", "write", "note"}.
task — инструкция задания по-русски, одна и та же у всех вопросов задания.
Текст для чтения тоже пиши в task. Виды вопросов:

1. Вписать: в text на месте пропуска ___, подсказку из задания ставь сразу
   после ___ в круглых скобках. answers — отдельный список верных ответов
   на каждый ___: {"text": "She ___ (not like) tea, but I ___ (love) it.",
   "answers": [["doesn't like"], ["love"]]}. Так — раскрыть скобки, вставить
   предлог, артикль, слово из рамки, образовать слово.
2. Выбрать: options — все варианты, верный среди них, answers — [[верный]].
   Пропуск в text — один ___: {"text": "I ___ at home yesterday.",
   "options": ["am", "was", "were"], "answers": [["was"]]}. Для True/False
   text — утверждение без ___. Так — a/b/c, True/False, выбор из пары.
3. Написать целиком: "write": true, в text без ___ то, что дано ученику:
   русское предложение для перевода, предложение с ошибкой, предложение
   для перефразирования, слова для порядка, вопрос. answers — [[верный
   ответ целиком, 2–3 других верных варианта]]. Так — перевод, найти
   и исправить ошибку, перефразировать, составить предложение, ответить.

Сокращения не дублируй: don't и do not и так считаются одним ответом.
Если ответ есть в контрольной (ключ, ответы в конце) — бери его. Если ответа
нет или в ключе, по-твоему, ошибка — поставь свой и в note коротко по-русски
напиши учителю, что проверить; иначе note пустая.

Отвечай только JSON-объектом {"questions": [...]}.
"""

RECHECK_PROMPT = """\
Ты проверяешь упражнение по грамматике английского. Тебе пришлют задание,
предложение с пропуском ___ (подсказка в скобках) или то, что дано для
развёрнутого ответа (перевод, исправление ошибки), ответ из ключа и ответ
ученика. Ключ иногда знает не все верные ответы. Реши, верен ли ответ
ученика: грамматически правильный, подходит по смыслу и выполняет задание
(то время, тот глагол; перевод передаёт смысл). Опечатка — это неверно.

Отвечай только JSON-объектом {"ok": true|false, "why": "..."}, в why —
одно-два коротких предложения по-русски для ученика.
"""
STORY_PROMPT = """\
Ты учитель английского. Составь связный мини-рассказ на русском из 8
предложений: ученик будет переводить его на английский по одному
предложению. Тебе пришлют уровень (CEFR), грамматические темы, тему
рассказа и, может быть, английские слова, которые ученик сейчас учит.

Каждое предложение по-русски должно естественно требовать одной из тем:
маркеры «сейчас», «обычно», «завтра», «когда приедем» подсказывают время
по смыслу, а не прямо. Распредели темы примерно поровну. Длина и лексика —
по уровню: A2 — до 10 слов, B1 — до 15, B2 — сложнее, с придаточными.
Слова ученика, если они есть, вставь в 3-5 предложений по смыслу.

Для каждого предложения:
ru — предложение по-русски;
en — естественный перевод, точно по смыслу ru, без лишних слов;
  перепроверь в нём грамматику и выбор слов (lend, а не borrow me);
topic — какая из присланных тем здесь тренируется, ровно как в списке;
words — 1-3 слова или выражения из этого предложения, которые ученик
  этого уровня может не знать: {"ru": как в предложении, "en": как в en}.
  Простые слова (дом, погода, идти) не давай; нет трудных — [].

Отвечай только JSON-объектом {"sentences": [...]}.
"""

CHECK_PROMPT = """\
Ты учитель английского для русскоязычного ученика. Тебе пришлют
предложение по-русски, грамматическую тему, образец перевода и перевод
ученика. Образец — лишь один из вариантов: засчитывай любой правильный
перевод, близкий по смыслу к русскому. Мелочи пунктуации и заглавные
буквы не ошибка.

Отвечай простым текстом, без markdown, построчно:
первая строка — ВЕРНО или ОШИБКИ;
дальше по строке на каждую ошибку: фрагмент ученика | как надо | почему —
  одно короткое предложение по-русски, какое правило здесь действует,
  например «после when о будущем — Present Simple»;
последняя строка, только если есть что сказать: Совет: как сказать
  естественнее, коротко.
"""

CONTRAST_PROMPT = """\
Ты помогаешь русскоязычному ученику уровня A2-B1 не путать английские слова.
Тебе пришлют английское слово, часть речи и перевод. Отвечай только JSON-объектом:

others — до 3 разных английских слов, которые с этим словом реально путают
  русскоязычные: у них тот же перевод на русский, но другое употребление
  (wear — carry — put on), или похожее написание и звучание (lie — lay).
  Каждое — {"word": ..., "note": ...}, note — по-русски до 6 слов, когда
  нужно именно оно («нести в руках, с собой»). Не с чем путать — [].
note — по-русски до 10 слов: когда нужно именно это слово.
collocations — 2-3 самых частых сочетания с этим словом по-английски.
quiz — если others не пуст: {"text": английское предложение до 12 слов, где на
  месте этого слова стоит ___, а слова из others там были бы явной ошибкой;
  "ru": перевод предложения; "options": это слово и слова из others в той
  форме, что нужна в предложении, правильное первым}. Если others пуст — null.

Никаких пояснений и markdown вне JSON.
"""

LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")

# Локальная Qwen на общем сервере: карточка генерируется ~50 с, а занятый
# чужим запросом слот добавляет очередь.
TIMEOUT = httpx.Timeout(120.0)
ATTEMPTS = 2


BLANK = "___"


class EnrichError(Exception):
    """ИИ не ответил или ответил не по формату — и так оба раза."""


def parse_word(content: str) -> dict[str, Any]:
    """Разбирает ответ модели. Отдельно от запроса, потому что ломается
    именно здесь: сеть либо работает, либо нет, а формат ответа плавает."""
    data = json.loads(content)
    # Валидный JSON без перевода — самый вероятный кривой ответ. Без проверки
    # слово уехало бы в общий словарь пустым, сразу всем.
    missing = [name for name in ("translation", "ipa", "pos") if not data.get(name)]
    if missing:
        raise ValueError(f"в ответе модели нет полей: {', '.join(missing)}")

    examples = [
        {"en": str(e["en"]).strip(), "ru": str(e["ru"]).strip()}
        for e in data.get("examples") or []
        if isinstance(e, dict) and e.get("en") and e.get("ru")
    ]
    if not examples:
        raise ValueError("в ответе модели нет примеров")

    return {
        "translation": str(data["translation"]).strip(),
        "ipa": str(data["ipa"]).strip(),
        "pos": str(data["pos"]).strip(),
        "forms": str(data.get("forms") or "").strip(),
        "irregular": data.get("irregular") is True,
        "examples": examples,
        "zipf": _zipf(data.get("zipf")),
        # Уровень только упорядочивает выдачу: незнакомое значение — не повод
        # терять перевод, слово просто уйдёт в конец.
        "level": data.get("level") if data.get("level") in LEVELS else None,
    }


def parse_contrast(content: str, lemma: str) -> dict[str, Any]:
    """С чем путают слово. Кривой тест выбрасывается, а не чинится сверх
    простого: без пропуска или с одним вариантом это не упражнение.
    Само слово среди «путают с» модель иногда пишет (market: market) — отсеивается."""
    data = json.loads(content)
    others, seen = [], {lemma.lower()}
    for other in data.get("others") or []:
        word = str(other.get("word") or "").strip() if isinstance(other, dict) else ""
        if word and word.lower() not in seen:
            seen.add(word.lower())
            others.append({"word": word, "note": str(other.get("note") or "").strip()})
    collocations = [str(c).strip() for c in data.get("collocations") or [] if str(c).strip()]
    return {
        "others": others,
        "note": str(data.get("note") or "").strip(),
        "collocations": collocations[:3],
        "quiz": _contrast_quiz(data.get("quiz")) if others else None,
    }


def _contrast_quiz(quiz: Any) -> dict[str, Any] | None:
    if not isinstance(quiz, dict):
        return None
    options = list(dict.fromkeys(str(o).strip() for o in quiz.get("options") or [] if str(o).strip()))
    text = str(quiz.get("text") or "").strip()
    if len(options) < 2 or not quiz.get("ru"):
        return None
    if BLANK not in text:
        # Модель иногда пишет слово вместо пропуска: «She likes to wear a hat».
        text = re.sub(rf"\b{re.escape(options[0])}\b", BLANK, text, count=1)
    if BLANK not in text:
        return None
    return {"text": text, "ru": str(quiz["ru"]).strip(), "options": options}


async def fetch_contrast(cfg: Settings, lemma: str, pos: str, translation: str) -> dict[str, Any]:
    return await _ask(cfg, CONTRAST_PROMPT, f"{lemma}\n{pos}\n{translation}",
                      lambda content: parse_contrast(content, lemma))


def _zipf(value: Any) -> float:
    # Оценка нужна только фразам и только для порядка выдачи: кривое
    # число не повод терять перевод, но и выйти за шкалу оно не должно.
    try:
        return min(max(float(value), 0.0), 8.0)
    except (TypeError, ValueError):
        return 0.0


def parse_phrases(content: str) -> list[str]:
    phrases = json.loads(content)["phrases"]
    return [" ".join(str(p).split()).lower() for p in phrases if str(p).strip()]


# Сколько запросов к модели в пути: фоновое заполнение ждёт, пока их нет,
# чтобы не занимать общий слот, когда человек ждёт карточку.
in_flight = 0


async def _chat(cfg: Settings, system: str, user: str, timeout: httpx.Timeout = TIMEOUT) -> str:
    global in_flight
    in_flight += 1
    try:
        return await _post(cfg, system, user, timeout)
    finally:
        in_flight -= 1


def _payload(cfg: Settings, system: str, user: str) -> dict[str, Any]:
    return {
        "model": cfg.deepseek_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.3,
        # Qwen3 по умолчанию сначала рассуждает: при ~4 токенах в секунду
        # это минуты ожидания ради карточки, которую она пишет и без них.
        "chat_template_kwargs": {"enable_thinking": False},
    }


async def _post(cfg: Settings, system: str, user: str, timeout: httpx.Timeout) -> str:
    # Строгий JSON на стороне API: без него модель периодически
    # оборачивает ответ в ```json и парсер падает.
    payload = _payload(cfg, system, user) | {"response_format": {"type": "json_object"}}
    async with httpx.AsyncClient(base_url=cfg.deepseek_base_url, timeout=timeout) as client:
        response = await client.post(
            "/chat/completions",
            json=payload,
            headers={"Authorization": f"Bearer {cfg.deepseek_api_key}"},
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]


async def _lines(cfg: Settings, system: str, user: str, timeout: httpx.Timeout) -> AsyncIterator[str]:
    """Ответ модели построчно, по мере того как она его пишет."""
    global in_flight
    in_flight += 1
    try:
        async with httpx.AsyncClient(base_url=cfg.deepseek_base_url, timeout=timeout) as client, client.stream(
            "POST", "/chat/completions", json=_payload(cfg, system, user) | {"stream": True},
            headers={"Authorization": f"Bearer {cfg.deepseek_api_key}"},
        ) as response:
            response.raise_for_status()
            text = ""
            async for event in response.aiter_lines():
                if not event.startswith("data: ") or event == "data: [DONE]":
                    continue
                text += json.loads(event[6:])["choices"][0]["delta"].get("content") or ""
                *done, text = text.split("\n")
                for line in done:
                    if line.strip():
                        yield line.strip()
            if text.strip():
                yield text.strip()
    finally:
        in_flight -= 1


async def _ask(cfg: Settings, system: str, user: str, parse):
    """Запрос с одним повтором. Очередь с бэкоффом не нужна: пользователь
    ждёт ответа в чате и при отказе просто пришлёт слово ещё раз."""
    if not cfg.deepseek_api_key:
        raise EnrichError("DEEPSEEK_API_KEY пуст")

    for attempt in range(1, ATTEMPTS + 1):
        try:
            return parse(await _chat(cfg, system, user))
        except Exception as exc:  # noqa: BLE001 — причина уходит в лог, итог — в EnrichError
            log.warning("ИИ: попытка %s для %r не удалась: %s", attempt, user, exc)
    raise EnrichError(f"ИИ не ответил на {user!r}")


async def fetch_word(cfg: Settings, lemma: str, pos: str | None = None) -> dict[str, Any]:
    """Карточка для леммы. С pos — именно в этой части речи: to book
    «бронировать», а не основное «книга»."""
    if pos is None:
        return await _ask(cfg, WORD_PROMPT, lemma, parse_word)
    return await _ask(cfg, WORD_PROMPT, f"{lemma}\nЧасть речи: {pos}", _parse_as(pos))


def _parse_as(pos: str):
    def parse(content: str) -> dict[str, Any]:
        fields = parse_word(content)
        # Модель иногда отвечает про основное значение вопреки просьбе. Такую
        # карточку под этой частью речи сохранять нельзя: под verb лежала бы
        # «книга», поэтому ответ считается кривым и уходит на повтор.
        if fields["pos"] != pos:
            raise ValueError(f"просили {pos}, модель ответила {fields['pos']}")
        return fields
    return parse


async def find_phrases(cfg: Settings, text: str) -> list[str]:
    return await _ask(cfg, PHRASES_PROMPT, text, parse_phrases)


def parse_translation(content: str) -> str:
    text = " ".join(str(json.loads(content).get("translation") or "").split())
    if not text:
        raise ValueError("в ответе модели нет перевода")
    return text


async def translate(cfg: Settings, text: str) -> str:
    """Перевод фразы или предложения целиком — для выделенного в мини-аппе."""
    return await _ask(cfg, TRANSLATE_PROMPT, text, parse_translation)


def parse_test(content: str) -> list[dict[str, Any]]:
    rows = json.loads(content)["questions"]
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError("questions — не список объектов")
    return rows


async def convert_test(cfg: Settings, text: str) -> list[dict[str, Any]]:
    """Контрольная или просьба учителя → вопросы теста в виде ИИ (classwork.from_ai).
    Одна попытка с долгим ожиданием:
    ответ длинный, а учитель ждёт и при отказе нажмёт ещё раз."""
    if not cfg.deepseek_api_key:
        raise EnrichError("DEEPSEEK_API_KEY пуст")
    try:
        return parse_test(await _chat(cfg, TEST_PROMPT, text, httpx.Timeout(300.0)))
    except Exception as exc:  # noqa: BLE001 — причина уходит в лог, итог — в EnrichError
        log.warning("ИИ: контрольная не разобрана: %s", exc)
        raise EnrichError("ИИ не разобрал контрольную") from exc


def parse_reply(content: str) -> str:
    text = str(json.loads(content).get("reply") or "").strip()
    if not text:
        raise ValueError("в ответе модели нет reply")
    return text


async def feedback_reply(cfg: Settings, about: str) -> str:
    """Черновик ответа на отзыв: его читает админ, прежде чем отправить."""
    return await _ask(cfg, FEEDBACK_PROMPT, about, parse_reply)


def parse_fits(content: str) -> bool:
    fits = json.loads(content).get("fits")
    if not isinstance(fits, bool):
        raise ValueError("в ответе модели нет fits")
    return fits


async def sense_fits(cfg: Settings, lemma: str, translation: str, sentence: str) -> bool:
    """Перевод из словаря — в том ли значении, что в предложении: слово дня
    не должно учить «плоский» на примере про квартиру."""
    return await _ask(cfg, SENSE_PROMPT, f"Слово: {lemma}\nПеревод: {translation}\nПредложение: {sentence}", parse_fits)


def parse_recheck(content: str) -> dict[str, Any]:
    data = json.loads(content)
    if not isinstance(data.get("ok"), bool):
        raise ValueError("в ответе модели нет ok")
    return {"ok": data["ok"], "why": " ".join(str(data.get("why") or "").split())}


async def recheck(cfg: Settings, task: str, sentence: str, key: list[str], answer: str) -> dict[str, Any]:
    """Второе мнение по ответу, который движок тетради не принял. Одна
    попытка: прокси рвёт запрос на 60 с, а ученик и так может нажать ещё раз."""
    if not cfg.deepseek_api_key:
        raise EnrichError("DEEPSEEK_API_KEY пуст")
    text = f"Задание: {task}\nПредложение: {sentence}\nКлюч: {' / '.join(key)}\nУченик: {answer}"
    try:
        return parse_recheck(await _chat(cfg, RECHECK_PROMPT, text, httpx.Timeout(50.0)))
    except Exception as exc:  # noqa: BLE001 — причина уходит в лог, итог — в EnrichError
        log.warning("ИИ: перепроверка %r не удалась: %s", text, exc)
        raise EnrichError("ИИ не ответил") from exc


def parse_story(content: str) -> list[dict[str, Any]]:
    rows = json.loads(content)["sentences"]
    story = [
        {"ru": " ".join(str(r["ru"]).split()), "en": " ".join(str(r["en"]).split()),
         "topic": str(r.get("topic") or "").strip(),
         "words": [{"ru": str(w["ru"]).strip(), "en": str(w["en"]).strip()}
                   for w in r.get("words") or [] if str(w.get("ru") or "").strip() and str(w.get("en") or "").strip()]}
        for r in rows if str(r.get("ru") or "").strip() and str(r.get("en") or "").strip()
    ]
    if len(story) < 3:
        raise ValueError(f"в рассказе {len(story)} предложений")
    return story


async def _once(cfg: Settings, system: str, user: str, parse, failed: str, timeout: float):
    """Одна попытка: ученик ждёт и при отказе просто нажмёт ещё раз."""
    if not cfg.deepseek_api_key:
        raise EnrichError("DEEPSEEK_API_KEY пуст")
    try:
        return parse(await _chat(cfg, system, user, httpx.Timeout(timeout)))
    except Exception as exc:  # noqa: BLE001 — причина уходит в лог, итог — в EnrichError
        log.warning("ИИ: %s (%r): %s", failed, user, exc)
        raise EnrichError(failed) from exc


async def story(cfg: Settings, level: str, topics: list[str], theme: str, words: list[str]) -> list[dict[str, Any]]:
    """Рассказ для перевода с русского: модель пишет его ~25 с, а под
    нагрузкой общего сервера и дольше — мини-апп ждёт его опросом."""
    text = f"Уровень: {level}\nТемы: {'; '.join(topics)}\nТема рассказа: {theme}"
    if words:
        text += f"\nСлова ученика: {', '.join(words)}"
    return await _once(cfg, STORY_PROMPT, text, parse_story, "рассказ не составлен", 180.0)


def parse_check_line(line: str) -> dict[str, Any]:
    """Строка разбора после вердикта: ошибка «было | надо | почему» или совет."""
    line = " ".join(line.split())
    if line.lower().startswith("совет:"):
        return {"tip": line[6:].strip()}
    parts = [p.strip() for p in line.split("|")]
    if len(parts) != 3 or not parts[2]:
        raise ValueError(f"не разобрать строку модели {line!r}")
    return {"mistake": {"wrong": parts[0], "right": parts[1], "why": parts[2]}}


async def check_translation(cfg: Settings, ru: str, topic: str, en: str, answer: str) -> AsyncIterator[dict[str, Any]]:
    """Разбор перевода, как у учителя, по мере того как модель его пишет:
    сначала {"ok": ...}, потом ошибки и совет по одному."""
    if not cfg.deepseek_api_key:
        raise EnrichError("DEEPSEEK_API_KEY пуст")
    text = f"По-русски: {ru}\nТема: {topic}\nОбразец: {en}\nУченик: {answer}"
    lines = _lines(cfg, CHECK_PROMPT, text, httpx.Timeout(50.0))
    try:
        verdict = (await anext(lines)).strip(" .!").upper()
        if verdict not in ("ВЕРНО", "ОШИБКИ"):
            raise ValueError(f"вместо вердикта {verdict!r}")
        yield {"ok": verdict == "ВЕРНО"}
        async for line in lines:
            try:
                yield parse_check_line(line)
            except ValueError as exc:
                log.warning("ИИ: проверка перевода %r: %s", answer, exc)
    except Exception as exc:  # noqa: BLE001 — причина уходит в лог, итог — в EnrichError
        log.warning("ИИ: перевод %r не проверен: %s", answer, exc)
        raise EnrichError("перевод не проверен") from exc
