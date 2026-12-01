"""Разбор ответов DeepSeek. Модель отвечает свободным текстом, поэтому
падать здесь должно громко и предсказуемо."""

import json

import pytest

from vocab.enrich import _parse_as, parse_check, parse_phrases, parse_recheck, parse_story, parse_translation, parse_word


def test_translation_is_trimmed():
    assert parse_translation('{"translation": "  Я закончил\\n домашнее задание. "}') == "Я закончил домашнее задание."


def test_empty_translation_raises():
    with pytest.raises(ValueError):
        parse_translation('{"translation": ""}')

FULL = {
    "translation": "идти, ехать",
    "ipa": "ɡoʊ",
    "pos": "verb",
    "forms": "go · went · gone",
    "irregular": True,
    "examples": [
        {"en": "I go to work by bus.", "ru": "Я езжу на работу на автобусе."},
        {"en": "She has gone home.", "ru": "Она ушла домой."},
    ],
    "zipf": 6.4,
    "level": "A1",
}


def test_full_answer_is_parsed():
    assert parse_word(json.dumps(FULL)) == FULL


def test_extra_fields_are_dropped():
    # Лишнее поле не должно доехать до колонок: проигнорировать его безопаснее,
    # чем уронить запрос из-за болтливой модели.
    assert parse_word(json.dumps({**FULL, "note": "лишнее"})) == FULL


def test_optional_fields_default():
    answer = {k: v for k, v in FULL.items() if k not in ("forms", "irregular", "zipf")}
    parsed = parse_word(json.dumps(answer))
    assert parsed["forms"] == "" and parsed["irregular"] is False and parsed["zipf"] == 0


def test_unknown_level_is_dropped():
    assert parse_word(json.dumps({**FULL, "level": "B1"}))["level"] == "B1"
    assert parse_word(json.dumps({**FULL, "level": "intermediate"}))["level"] is None


def test_zipf_is_clamped_to_scale():
    # Кривая оценка не должна ни уронить перевод, ни вытолкнуть фразу
    # в начало выдачи числом вроде 100.
    assert parse_word(json.dumps({**FULL, "zipf": 100}))["zipf"] == 8.0
    assert parse_word(json.dumps({**FULL, "zipf": "часто"}))["zipf"] == 0.0


def test_irregular_must_be_real_bool():
    # "false" строкой — истина в Python; пометить правильный глагол
    # неправильным хуже, чем не пометить.
    assert parse_word(json.dumps({**FULL, "irregular": "false"}))["irregular"] is False


def test_missing_translation_raises():
    # Валидный JSON без перевода — самый вероятный кривой ответ. Без проверки
    # слово уехало бы в общий словарь пустым, сразу всем.
    with pytest.raises(ValueError):
        parse_word(json.dumps({**FULL, "translation": ""}))


def test_no_examples_raises():
    with pytest.raises(ValueError):
        parse_word(json.dumps({**FULL, "examples": [{"en": "only english"}]}))


def test_non_json_raises():
    with pytest.raises(json.JSONDecodeError):
        parse_word("извини, не понял")


def test_phrases_are_normalized():
    answer = json.dumps({"phrases": ["Give  Up", "more and more", " "]})
    assert parse_phrases(answer) == ["give up", "more and more"]


def test_requested_part_of_speech_is_enforced():
    # Попросили to book, а модель ответила про «книгу» — такой ответ не годится.
    assert _parse_as("verb")(json.dumps(FULL))["pos"] == "verb"
    with pytest.raises(ValueError):
        _parse_as("noun")(json.dumps(FULL))


def test_recheck_verdict_is_parsed():
    assert parse_recheck('{"ok": true, "why": "  Тоже  верно: процесс. "}') == {"ok": True, "why": "Тоже верно: процесс."}


def test_recheck_without_verdict_raises():
    with pytest.raises(ValueError):
        parse_recheck('{"why": "не знаю"}')


def test_contrast_dedupes_and_puts_blank_where_model_forgot():
    from vocab.enrich import parse_contrast

    raw = {
        "others": [{"word": "carry", "note": "нести в руках"}, {"word": "carry", "note": "дубль"}, {"note": "без слова"}],
        "note": "на себе", "collocations": ["wear glasses", "wear a hat"],
        "quiz": {"text": "She likes to wear a hat.", "ru": "Она любит носить шляпу.", "options": ["wear", "carry"]},
    }
    got = parse_contrast(json.dumps(raw), "wear")
    assert [o["word"] for o in got["others"]] == ["carry"]
    assert got["quiz"]["text"] == "She likes to ___ a hat."


def test_contrast_without_others_has_no_quiz_and_bad_quiz_is_dropped():
    from vocab.enrich import parse_contrast

    assert parse_contrast('{"others": [], "quiz": {"text": "x ___", "ru": "x", "options": ["a", "b"]}}', "a")["quiz"] is None
    one_option = {"others": [{"word": "lay", "note": "класть"}],
                  "quiz": {"text": "Please ___ down.", "ru": "Ляг.", "options": ["lie"]}}
    assert parse_contrast(json.dumps(one_option), "lie")["quiz"] is None


def test_contrast_drops_the_word_itself():
    from vocab.enrich import parse_contrast

    raw = {"others": [{"word": "Market", "note": "рынок"}, {"word": "mark", "note": "отметка"}], "quiz": None}
    assert [o["word"] for o in parse_contrast(json.dumps(raw), "market")["others"]] == ["mark"]


def test_story_drops_empty_sentences_and_words():
    story = parse_story(json.dumps({"sentences": [
        {"ru": " Я  обычно встаю рано. ", "en": "I usually get up early.", "topic": "Present Simple",
         "words": [{"ru": "вставать", "en": "get up"}, {"ru": "", "en": "x"}]},
        {"ru": "", "en": "Empty."},
        {"ru": "Сейчас идёт дождь.", "en": "It is raining now.", "topic": "Present Continuous"},
        {"ru": "Завтра будет солнечно.", "en": "It will be sunny tomorrow.", "topic": "Future Simple", "words": []},
    ]}))
    assert [s["ru"] for s in story] == ["Я обычно встаю рано.", "Сейчас идёт дождь.", "Завтра будет солнечно."]
    assert story[0]["words"] == [{"ru": "вставать", "en": "get up"}]
    assert story[1]["words"] == []


def test_too_short_story_raises():
    with pytest.raises(ValueError):
        parse_story('{"sentences": [{"ru": "Привет.", "en": "Hi."}]}')


def test_check_keeps_only_explained_mistakes():
    verdict = parse_check(json.dumps({
        "ok": False, "fixed": "When they  arrive, we will wait.",
        "mistakes": [{"wrong": "will arrive", "right": "arrive", "why": "После when — Present Simple."},
                     {"wrong": "a", "right": "the", "why": ""}],
    }))
    assert verdict == {"ok": False, "fixed": "When they arrive, we will wait.", "tip": "",
                       "mistakes": [{"wrong": "will arrive", "right": "arrive", "why": "После when — Present Simple."}]}


def test_check_without_verdict_raises():
    with pytest.raises(ValueError):
        parse_check('{"fixed": "x"}')
