import io
import zipfile

import pytest

from vocab import classwork
from vocab.enrich import parse_test


def test_ai_gap_with_hint_and_several_answers():
    q = classwork.from_ai({"task": "Раскройте скобки", "text": "I ___ (live) here. She ____ coffee.",
                           "answers": [["have lived", "have been living"], ["likes"]]})
    assert q == {"task": "Раскройте скобки", "parts": [
        "I ", {"answers": ["have lived", "have been living"], "hint": "live"}, " here. She ",
        {"answers": ["likes"], "hint": ""}, " coffee.",
    ]}


def test_ai_choice_and_write():
    choice = classwork.from_ai({"text": "I ___ there.", "options": ["am", "was"], "answers": [["was"]]})
    assert choice["parts"][1] == {"answers": ["was"], "hint": "", "options": ["am", "was"]}
    write = classwork.from_ai({"text": "Я там ___ был.", "answers": [["I was there."]], "write": True})
    assert write["parts"] == ["Я там ___ был.", {"answers": ["I was there."], "hint": "", "long": True}]


def test_ai_answers_of_two_gaps_in_one_list_and_choice_without_gap():
    two = classwork.from_ai({"text": "I ___ (go), he ___ (stay).", "answers": [["went", "stayed"]]})
    assert [g["answers"] for g in classwork.gaps([two])] == [["went"], ["stayed"]]
    tf = classwork.from_ai({"text": "Ago goes with Past Simple.", "options": ["True", "False"], "answers": [["True"]]})
    assert tf["parts"] == ["Ago goes with Past Simple.", {"answers": ["True"], "hint": "", "long": True, "options": ["True", "False"]}]
    assert classwork.from_ai(classwork.to_ai(tf)) == tf


@pytest.mark.parametrize("item", [
    {"text": "No gap.", "answers": [["x"]]},
    {"text": "I ___ here.", "answers": [[""]]},
    {"text": "I ___ there.", "options": ["am", "is"], "answers": [["was"]]},
    {"text": "Ago?", "options": ["True", "False"], "answers": [["True"], ["False"]]},
])
def test_bad_ai_questions(item):
    with pytest.raises(classwork.QuestionError):
        classwork.from_ai(item)


def test_to_ai_round_trip():
    item = {"task": "T", "text": "I ___ (be) here, ___ you?", "answers": [["am"], ["are"]]}
    assert classwork.to_ai(classwork.from_ai(item)) == item


def test_ai_check_skips_right_empty_and_choice_and_shows_one_blank():
    q = [{"task": "", "parts": [{"answers": ["am"], "hint": "be"}, " and ", {"answers": ["was"], "hint": "be"}]},
         {"task": "", "parts": [{"answers": ["a"], "hint": "", "options": ["a", "b"]}]},
         {"task": "Переведи", "parts": ["Я тут.", {"answers": ["I am here."], "hint": "", "long": True}]}]
    assert classwork.for_ai_check(q, ["am", "were", "b", "Here I am"], {}) == [
        (1, "тест учителя", "am and ___ (be)", ["was"], "were"),
        (3, "Переведи", "Я тут.", ["I am here."], "Here I am"),
    ]
    assert classwork.for_ai_check(q, ["", "", "", ""], {}) == []


@pytest.mark.parametrize("given", ["does not like", "DOESN'T LIKE", "doesn’t  like.", "doesn't like"])
def test_contractions_count(given):
    q = [{"parts": [{"answers": ["doesn't like"], "hint": ""}]}]
    assert classwork.marks(q, [given], {}) == [True]


def test_will_not_and_have():
    q = [{"parts": [{"answers": ["won't come"], "hint": ""}, " ", {"answers": ["I have lived"], "hint": ""}]}]
    assert classwork.marks(q, ["will not come", "I've lived"], {}) == [True, True]


def test_s_is_not_expanded():
    q = [{"parts": [{"answers": ["he has gone"], "hint": ""}]}]
    assert classwork.marks(q, ["he's gone"], {}) == [False]


def test_empty_and_accepted():
    q = [{"parts": [{"answers": ["were"], "hint": ""}]}]
    assert classwork.marks(q, [""], {}) == [False]
    assert classwork.marks(q, ["Was"], {0: {classwork.norm("was")}}) == [True]


def test_hide_answers():
    q = [{"task": "T", "parts": ["I ", {"answers": ["am"], "hint": "", "options": ["am", "is"]}]}]
    assert classwork.hide_answers(q) == [{"task": "T", "parts": ["I ", {"hint": "", "options": ["am", "is"]}]}]


def test_docx_text():
    xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        "<w:p><w:r><w:t>1. She (not like)</w:t></w:r><w:r><w:t xml:space=\"preserve\"> coffee.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>2. Look!</w:t></w:r></w:p></w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    assert classwork.docx_text(buf.getvalue()) == "1. She (not like) coffee.\n2. Look!"
    with pytest.raises(classwork.QuestionError):
        classwork.docx_text(b"not a zip")


def test_parse_ai_answer():
    assert parse_test('{"questions": [{"text": "I ___ here."}]}') == [{"text": "I ___ here."}]
    with pytest.raises(ValueError):
        parse_test('{"questions": ["I am"]}')
