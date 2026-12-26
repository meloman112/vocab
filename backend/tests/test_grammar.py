"""Контент тетради: сервер знает каждое задание и число пропусков в нём.

Ключи ответов проверяет scripts/grammar-keys.ts в мини-аппе — там движок.
"""

import asyncio
import json
from unittest.mock import AsyncMock, patch

from fastapi import Request

from vocab import grammar
from vocab.api import grammar as grammar_api, schemas
from vocab.api.auth import Identity


def test_all_exercises_from_the_book():
    content = grammar.content()
    assert sorted(content.exercises) == list(range(1, 135))


def test_item_keys_match_old_miniapp():
    """Ключ «упражнение-индекс с нуля» — как в CloudStorage прежней тетради:
    иначе перенесённый прогресс не встал бы на свои задания."""
    items = grammar.content().items
    first = items["4-0"]
    assert (first.exercise, first.n, first.slots) == (4, 1, 2)
    assert "15-19" in items and "15-20" not in items


def test_every_item_has_a_gap():
    assert all(item.slots > 0 for item in grammar.content().items.values())


def test_plain_shows_book_brackets():
    assert grammar.plain("I {|to take|C1} my brother. {You|to study|CP} now?") == (
        "I (to take) my brother. You (to study) now?"
    )
    assert grammar.plain("The woman {||=who|that} helped me.") == "The woman ___ helped me."


def test_every_item_has_a_note():
    """Перевод и разбор идут параллельно items: сдвиг показал бы чужой перевод."""
    data = json.loads(grammar.content().raw)
    for topic in data["topics"]:
        for ex in topic["exercises"]:
            assert len(ex["notes"]) == len(ex["items"]), ex["id"]
            assert all(n["en"] and n["ru"] and n["why"] for n in ex["notes"]), ex["id"]


def test_modals_cover_the_eleven_grammar_book_functions():
    content = grammar.content()
    topic = next(t for t in json.loads(content.raw)["topics"] if t["id"] == "modals")
    items = [item for item in content.items.values() if item.topic == "modals"]
    assert len(items) == 99
    assert set(topic["rules"]) == {item.rule for item in items}
    assert [content.rules[key]["title"].split(".")[0] for key in topic["rules"]] == [str(n) for n in range(1, 12)]
    assert all(item.slots == 1 and grammar.SLOT.search(item.text)[3].startswith("=") for item in items)


def test_modal_recheck_uses_the_book_rule_instead_of_the_client_key():
    body = schemas.Recheck(item="109-3", slot=0, answer="must", key=["must"])
    model = AsyncMock(return_value={"ok": True, "why": "В обычном английском так тоже говорят."})
    with patch.object(grammar_api.enrich, "recheck", model), patch.object(grammar_api, "settings"):
        result = asyncio.run(grammar_api.recheck(body, Request({"type": "http"}), Identity(1, ""), 1))
    assert not result.ok
    assert "Внешнюю обязанность здесь выражает have to" in result.why
    _, task, sentence, key, answer = model.await_args.args
    assert "1. Необходимость" in task and "обязанность, заданную извне" in task
    assert "___ wear protective gloves" in sentence
    assert key == ["have to"] and answer == "must"


def test_modal_recheck_recognizes_the_full_form_of_a_contraction():
    body = schemas.Recheck(item="109-0", slot=0, answer="CANNOT", key=["can"])
    with patch.object(grammar_api.enrich, "recheck", AsyncMock()) as model:
        result = asyncio.run(grammar_api.recheck(body, Request({"type": "http"}), Identity(1, ""), 1))
    assert result.ok
    model.assert_not_awaited()
