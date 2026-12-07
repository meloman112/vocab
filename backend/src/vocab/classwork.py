"""Тесты учителя без базы: вопросы от ИИ, проверка ответов, текст из .docx.

Вопрос — task (инструкция задания, общая для вопросов подряд) и parts: текст
и пропуски {answers, hint}. Пропуск с options ученик выбирает из вариантов,
остальные вписывает. long — ответ под текстом вопроса, а не в строке:
предложение целиком (перевод, исправленная ошибка) или выбор к утверждению.
"""

import io
import re
import zipfile
from typing import Any
from xml.etree import ElementTree

BLANK = "___"
HINT = re.compile(r"^\s*\(([^()]*)\)")

MAX_QUESTIONS = 100

Part = str | dict[str, Any]


class QuestionError(ValueError):
    """Вопрос ИИ нельзя показать ученику. Текст — для учителя."""


def _clean(s: Any) -> str:
    return " ".join(str(s or "").split())


def from_ai(item: dict[str, Any]) -> dict[str, Any]:
    """Вопрос от ИИ {task, text, answers, options, write} → task и parts."""
    task = _clean(item.get("task"))
    text = re.sub(r"_{3,}", BLANK, _clean(item.get("text")))
    answers = [[a for a in map(_clean, alts) if a] for alts in item.get("answers") or []]
    options = [o for o in map(_clean, item.get("options") or []) if o]
    if not text:
        raise QuestionError("пустой вопрос")
    if not answers or not all(answers):
        raise QuestionError("нет ответа")
    pieces = text.split(BLANK)
    # Модель часто пишет ответы двух пропусков одним списком: [["took", "had failed"]].
    if not options and len(answers) == 1 and len(pieces) > 2 and len(answers[0]) == len(pieces) - 1:
        answers = [[a] for a in answers[0]]
    if item.get("write") or (options and len(pieces) != 2):
        return {"task": task, "parts": [text, _whole(answers, options)]}
    if len(pieces) - 1 != len(answers):
        raise QuestionError("пропусков ___ не столько, сколько ответов")
    parts: list[Part] = [pieces[0]]
    for alts, piece in zip(answers, pieces[1:], strict=True):
        hint = HINT.match(piece)
        gap = {"answers": alts, "hint": hint[1].strip() if hint else ""}
        parts += [_with_options(gap, options), piece[hint.end():] if hint else piece]
    return {"task": task, "parts": [p for p in parts if p != ""]}


def _with_options(gap: dict[str, Any], options: list[str]) -> dict[str, Any]:
    if not options:
        return gap
    if not {norm(o) for o in options} & {norm(a) for a in gap["answers"]}:
        raise QuestionError("среди вариантов нет верного")
    return gap | {"options": options}


def _whole(answers: list[list[str]], options: list[str]) -> dict[str, Any]:
    """Ответ на вопрос целиком, под его текстом: развёрнутый или выбор,
    когда пропуска нет (True/False к утверждению) или он не один."""
    if len(answers) != 1:
        raise QuestionError("у вопроса без пропуска ответ один")
    return _with_options({"answers": answers[0], "hint": "", "long": True}, options)


def sentence(question: dict[str, Any], blank: int | None = None) -> str:
    """Вопрос текстом с ___ на месте пропусков. С blank пропуском остаётся
    только он, другие заполнены ключом: ИИ проверяет один ответ в контексте."""
    out, n = [], 0
    for p in question["parts"]:
        if isinstance(p, str):
            out.append(p)
            continue
        if blank is not None and n != blank:
            out.append(p["answers"][0])
        elif not p.get("long"):
            out.append(BLANK + (f" ({p['hint']})" if p["hint"] else ""))
        n += 1
    return "".join(out)


def to_ai(question: dict[str, Any]) -> dict[str, Any]:
    """Обратно в вид, в котором вопросы пишет ИИ: так он правит готовый тест."""
    gs = [p for p in question["parts"] if isinstance(p, dict)]
    item = {"task": question.get("task", ""), "text": sentence(question), "answers": [g["answers"] for g in gs]}
    if gs[0].get("long"):
        item["write"] = True
    if gs[0].get("options"):
        item["options"] = gs[0]["options"]
    return item


def check(questions: list[dict[str, Any]]) -> None:
    """Вопросы от мини-аппа: у каждого пропуск, у каждого пропуска ответ."""
    if not questions:
        raise QuestionError("В тесте нет ни одного вопроса")
    if len(questions) > MAX_QUESTIONS:
        raise QuestionError(f"Больше {MAX_QUESTIONS} вопросов")
    for n, q in enumerate(questions, 1):
        gs = [p for p in q["parts"] if isinstance(p, dict)]
        if not gs or not all(g.get("answers") for g in gs):
            raise QuestionError(f"Вопрос {n}: нет ответа")


def gaps(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Пропуски всех вопросов подряд: ответы ученика лежат в том же порядке."""
    return [p for q in questions for p in q["parts"] if isinstance(p, dict)]


def hide_answers(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        q | {"parts": [p if isinstance(p, str) else {k: v for k, v in p.items() if k != "answers"} for p in q["parts"]]}
        for q in questions
    ]


_CONTRACTIONS = [
    (r"\bi'm\b", "i am"), (r"'re\b", " are"), (r"'ve\b", " have"), (r"'ll\b", " will"),
    (r"\bwon't\b", "will not"), (r"\bcan't\b", "can not"), (r"\bcannot\b", "can not"),
    (r"\bshan't\b", "shall not"), (r"n't\b", " not"),
    (r"\b(travel|cancel|label|model|signal|quarrel|level|fuel)l(ed|ing)\b", r"\1\2"),
    (r"\b(real|recogn|apolog|organ|critic|summar|emphas|memor|special|practi)is(e|es|ed|ing)\b", r"\1iz\2"),
    (r"\bpractis", "practic"), (r"\bcentre\b", "center"), (r"\bcolour", "color"),
]


def norm(s: str) -> str:
    """Как norm() тетради (miniapp engine.ts): don't и do not — один ответ,
    регистр и пунктуация не важны. 's и 'd не раскрываются: is или has,
    would или had — правило не угадает."""
    t = s.lower().replace("’", "'").replace("`", "'").replace("‘", "'")
    t = re.sub(r"[?.!—–;:\"“”«»()…_,]", " ", t)
    for pattern, repl in _CONTRACTIONS:
        t = re.sub(pattern, repl, t)
    return " ".join(t.split())


def marks(questions: list[dict[str, Any]], answers: list[str],
          accepted: dict[int, set[str]]) -> list[bool]:
    """Верен ли каждый пропуск. accepted — засчитанные учителем, уже в norm."""
    result = []
    for i, gap in enumerate(gaps(questions)):
        given = norm(answers[i]) if i < len(answers) else ""
        ok = {norm(a) for a in gap["answers"]} | accepted.get(i, set())
        result.append(bool(given) and given in ok)
    return result


def for_ai_check(questions: list[dict[str, Any]], answers: list[str],
                 accepted: dict[int, set[str]]) -> list[tuple[int, str, str, list[str], str]]:
    """Неверные по ключу ответы, которые стоит показать ИИ: (пропуск, задание,
    вопрос с этим пропуском, ключ, ответ). Выбор из вариантов ИИ не судит."""
    owners = [(q, local, g) for q in questions for local, g in enumerate(gaps([q]))]
    out = []
    for i, ok in enumerate(marks(questions, answers, accepted)):
        question, local, gap = owners[i]
        if not ok and answers[i].strip() and not gap.get("options"):
            out.append((i, question.get("task") or "тест учителя", sentence(question, local), gap["answers"], answers[i]))
    return out


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def docx_text(data: bytes) -> str:
    """Текст .docx по абзацам. Своя распаковка: docx — zip с XML, и ради
    одного document.xml зависимость не нужна."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = ElementTree.fromstring(z.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise QuestionError("это не файл Word (.docx)") from exc
    lines = []
    for p in root.iter(f"{W}p"):
        text = "".join(
            (node.text or "") if node.tag == f"{W}t" else "\t" if node.tag == f"{W}tab" else ""
            for node in p.iter()
        )
        lines.append(text)
    return "\n".join(lines).strip()
