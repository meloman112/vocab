"""DTO. Доменная строка из базы наружу as is не уходит: новая техническая
колонка не должна автоматически утечь в ответ."""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field


class AddWord(BaseModel):
    # Не только слово: из фразы или предложения достаются устойчивые выражения.
    word: str = Field(min_length=1, max_length=300)
    # Какое из значений леммы нужно: кнопка «ещё: to book — глагол».
    pos: Literal["noun", "verb", "adjective", "adverb"] | None = None
    # «Добавить как есть» под подсказкой опечатки: helf — не help, а helf.
    as_is: bool = False


ReviewMode = Literal["card", "en-ru", "ru-en", "pairs", "listen", "spell", "cloze", "irregular", "warmup", "chat-quiz", "learn"]


class Review(BaseModel):
    card_id: int
    rating: int = Field(ge=1, le=4)
    # None — старый мини-апп из кэша Telegram, он режим не шлёт.
    mode: ReviewMode | None = None


class Note(BaseModel):
    note: str = Field(max_length=300)


class Example(BaseModel):
    en: str
    ru: str


class ContrastOther(BaseModel):
    word: str
    note: str


class ContrastQuiz(BaseModel):
    # Предложение с ___; options[0] — правильный, клиент перемешивает.
    text: str
    ru: str
    options: list[str]


class Contrast(BaseModel):
    """С чем слово путают и как различать. Пустой others — путать не с чем."""

    others: list[ContrastOther]
    note: str = ""
    collocations: list[str] = []
    quiz: ContrastQuiz | None = None


class CardOut(BaseModel):
    id: int
    # Жалоба идёт на слово общего словаря, а не на личную карточку.
    word_id: int
    word: str
    translation: str
    ipa: str
    pos: str
    forms: str
    irregular: bool
    examples: list[Example]
    # Рейтинг слова: место по частоте в языке («топ-500») и сколько людей учат.
    top: str
    learners: int
    # У леммы есть другие части речи: на лицевой стороне нужна подсказка,
    # иначе по «book» не понять, спрашивают «книгу» или «бронировать».
    homonym: bool
    # Когда карточка вернётся, если нажать «Помню»: подпись под кнопкой
    # говорит, что будет, а не заставляет гадать.
    remembered_due: datetime
    # Набор учителя и тема из его файла — метка «📘 …» на обороте.
    deck: str | None
    topic: str | None
    # 2 — Review, выучено: тест неправильных глаголов спрашивает такие
    # вводом, а свежие — выбором из вариантов.
    state: int
    due: datetime
    note: str | None
    # Сколько раз слово забывали: от LEECH_LAPSES просим свою ассоциацию.
    lapses: int
    # None — ИИ ещё не разобрал слово.
    contrast: Contrast | None


class OtherSense(BaseModel):
    """Другая часть речи той же леммы. translation — None, если в словаре
    её ещё нет: перевод появится, когда её выберут."""

    pos: str
    translation: str | None


class WordEntry(BaseModel):
    """Ответ на присланное слово: содержимое из общего словаря плюс то,
    что касается именно этого запроса."""

    # id слова в общем словаре — для кнопки «сообщить об ошибке».
    id: int
    lemma: str
    # «reading — форма на -ing: Continuous или герундий» — если прислали не лемму.
    form_note: str | None
    translation: str
    ipa: str
    pos: str
    forms: str
    irregular: bool
    examples: list[Example]
    top: str
    # Сколько человек учат слово, включая только что добавившего.
    learners: int
    # Различие «добавили» и «уже было» нужно боту, чтобы ответить честно.
    created: bool
    others: list[OtherSense]
    contrast: Contrast | None


class AddWordOut(BaseModel):
    entries: list[WordEntry]


class TextLookup(BaseModel):
    """Перевод выделенного предложения целиком — от модели, без карточки."""

    kind: Literal["text"]
    text: str
    translation: str


class WordLookup(BaseModel):
    """Перевод выделенного слова. Карточка не заводится: saved — есть ли
    она уже, чтобы вместо «Добавить» показать «Уже в твоих словах»."""

    kind: Literal["word"]
    id: int
    lemma: str
    form_note: str | None
    translation: str
    ipa: str
    pos: str
    forms: str
    examples: list[Example]
    saved: bool


LookupOut = Annotated[WordLookup | TextLookup, Field(discriminator="kind")]


class QueueOut(BaseModel):
    cards: list[CardOut]
    # Только у /discover: сколько новых слов ещё можно взять сегодня.
    new_left: int | None = None


class ReviewOut(BaseModel):
    card_id: int
    due: datetime
    state: int


class ForecastDay(BaseModel):
    day: date
    count: int


class DeckProgress(BaseModel):
    deck: str
    total: int
    learned: int


class StatsOut(BaseModel):
    total: int
    learned: int
    due_now: int
    due_today: int
    forecast: list[ForecastDay]
    # Дней подряд с повторением; пропущенный день — уже 0.
    streak: int
    best_streak: int
    decks: list[DeckProgress]
    # Сколько новых слов ещё можно взять сегодня.
    new_left: int


class LeaderRow(BaseModel):
    place: int
    name: str
    xp: int
    streak: int


class LeaderboardOut(BaseModel):
    top: list[LeaderRow]
    # Своё место, даже если оно ниже топа. None — на этой неделе не занимался.
    me: LeaderRow | None


class ReminderTarget(BaseModel):
    tg_id: int
    streak: int
    # Дней с последнего повторения; None — не повторял ни разу.
    gap: int | None
    due: int
    # Сейчас у пользователя последний час напоминаний: спасаем серию.
    evening: bool


class WordOfDay(BaseModel):
    tg_id: int
    lemma: str
    ipa: str
    translation: str
    exercise: int
    # Предложение из решённого задания с ответом и его перевод.
    en: str
    ru: str


class DigestStudent(BaseModel):
    name: str
    done: int
    first_try: int
    # Самый частый тип ошибки за неделю; None — ошибок не было.
    top_mistake: str | None
    top_count: int | None


class DigestItem(BaseModel):
    item: str
    students: int


class Digest(BaseModel):
    students: list[DigestStudent]
    hard_items: list[DigestItem]
    teachers: list[int]


class WarmupTarget(BaseModel):
    tg_id: int
    due: int


class Verb(BaseModel):
    word: str
    forms: str


class VerbsOut(BaseModel):
    verbs: list[Verb]
    best: int


class VerbsScore(BaseModel):
    score: int = Field(ge=0, le=1000)


class Best(BaseModel):
    best: int


class Ban(BaseModel):
    word: str = Field(min_length=1, max_length=100)


class TopWord(BaseModel):
    word: str
    translation: str
    top: str
    learners: int
    # Есть ли слово у того, кто спрашивает.
    mine: bool


class SearchHit(BaseModel):
    id: int
    word: str
    translation: str
    due: datetime


class WeakCard(BaseModel):
    id: int
    word: str
    translation: str
    examples: list[Example]
    lapses: int


class Cloze(BaseModel):
    # «She _____ home yesterday.» — пропуск на месте формы слова.
    text: str
    # Форма, стоящая в предложении (went), а не лемма.
    answer: str
    ru: str


class QuizCard(CardOut):
    # EN→RU: переводы; RU→EN: слова. Правильный среди них, порядок случайный.
    choices_ru: list[str]
    choices_en: list[str]
    # None — ни в одном примере формы слова не нашлось.
    cloze: Cloze | None


class QuizOut(BaseModel):
    cards: list[QuizCard]


ReportReason = Literal["typo", "translation", "example", "other"]


class Report(BaseModel):
    word_id: int
    reason: ReportReason
    comment: str | None = Field(default=None, max_length=500)


FeedbackKind = Literal["review", "idea", "bug", "exercise"]


class Feedback(BaseModel):
    kind: FeedbackKind
    text: str = Field(min_length=1, max_length=2000)
    # Задание тетради, о котором речь: «12-3».
    item: str | None = None


class FeedbackAnswer(BaseModel):
    # Пусто — уходит черновик ИИ как есть.
    text: str | None = Field(default=None, max_length=3000)


class ClientError(BaseModel):
    message: str = Field(max_length=500)
    stack: str = Field(default="", max_length=4000)
    where: str = Field(default="", max_length=200)
    ua: str = Field(default="", max_length=300)


class Me(BaseModel):
    is_admin: bool
    # Учителю в меню показывается «Ученики». Админ — всегда учитель.
    is_teacher: bool
    # Есть класс (ученик или учитель) — в рейтинге показывается «Мой класс».
    in_class: bool
    # Сколько заданий тетради сделано и сколько из них пока с ошибкой.
    grammar_done: int
    grammar_wrong: int


class AdminWord(BaseModel):
    id: int
    lemma: str
    translation: str
    ipa: str
    pos: str
    forms: str
    irregular: bool
    examples: list[Example]
    level: str | None
    banned: bool


class ReportedWord(AdminWord):
    reports: int
    reasons: list[ReportReason]
    comments: list[str]
    last_at: datetime


class WordEdit(BaseModel):
    """Всё, что админ может поменять. Лемму и часть речи — нет: это ключ
    слова, и карточки людей на него уже ссылаются."""

    translation: str = Field(min_length=1, max_length=200)
    ipa: str = Field(max_length=100)
    forms: str = Field(max_length=200)
    irregular: bool
    examples: list[Example] = Field(min_length=1, max_length=5)
    level: Literal["A1", "A2", "B1", "B2", "C1", "C2"] | None
    banned: bool


class AdminSummary(BaseModel):
    users: int
    active_week: int
    words: int
    banned: int
    open_reports: int


# --- тетрадь -------------------------------------------------------------------

# Ограничения — от мусора, а не от учеников: в задании до ~10 пропусков,
# полное предложение в Passive короче 200 символов.
class GrammarMistake(BaseModel):
    slot: int = Field(ge=0, le=30)
    answer: str = Field(min_length=1, max_length=300)
    # Разбор движка: «Не то время. «yesterday» — …». Учитель видит его как есть.
    why: str = Field(default="", max_length=300)


class GrammarAttempt(BaseModel):
    item: str = Field(pattern=r"^\d{1,3}-\d{1,3}$")
    clean: bool
    answers: list[str] = Field(max_length=30)
    mistakes: list[GrammarMistake] = Field(default=[], max_length=50)


class Recheck(BaseModel):
    item: str = Field(pattern=r"^\d{1,3}-\d{1,3}$")
    slot: int = Field(ge=0, le=30)
    answer: str = Field(min_length=1, max_length=100)
    # Ключ из движка мини-аппа для заданий без готовых вариантов на сервере.
    key: list[str] = Field(min_length=1, max_length=10)


class RecheckOut(BaseModel):
    ok: bool
    why: str


Short = Annotated[str, Field(min_length=1, max_length=60)]


class StoryRequest(BaseModel):
    level: Literal["A2", "B1", "B2"]
    topics: list[Short] = Field(min_length=1, max_length=8)
    theme: Short
    mine: bool


class Gloss(BaseModel):
    ru: str
    en: str


class StorySentence(BaseModel):
    ru: str
    en: str
    topic: str
    words: list[Gloss]


class TranslationCheck(BaseModel):
    # Предложение и образец присылает мини-апп: рассказ нигде не хранится.
    ru: str = Field(min_length=1, max_length=400)
    topic: str = Field(max_length=60)
    en: str = Field(min_length=1, max_length=400)
    answer: str = Field(min_length=1, max_length=400)


class GrammarResult(BaseModel):
    clean: bool
    was_wrong: bool
    answers: list[str]


class DrillVerb(BaseModel):
    lemma: str
    irregular: bool


class GrammarProgress(BaseModel):
    results: dict[str, GrammarResult]
    # item → номер пропуска → ответы, которые засчитал учитель.
    accepted: dict[str, dict[int, list[str]]]


class LegacyResult(BaseModel):
    """Запись прежнего мини-аппа из CloudStorage: {clean, wasWrong, answers}."""

    clean: bool
    wasWrong: bool = False
    answers: list[str | None] = Field(default=[], max_length=30)


class GrammarImport(BaseModel):
    items: dict[str, LegacyResult] = Field(max_length=5000)


class ImportOut(BaseModel):
    imported: int


class PdfPart(BaseModel):
    text: str | None = Field(default=None, max_length=2000)
    answer: str | None = Field(default=None, max_length=300)
    hint: str | None = Field(default=None, max_length=300)


class PdfItem(BaseModel):
    n: int
    done: bool
    parts: list[PdfPart] = Field(max_length=40)


class PdfExercise(BaseModel):
    id: int
    task: str = Field(max_length=500)
    items: list[PdfItem] = Field(max_length=40)


class PdfRequest(BaseModel):
    exercises: list[PdfExercise] = Field(min_length=1, max_length=200)


class Student(BaseModel):
    user_id: int
    name: str
    done: int
    first_try: int
    wrong_now: int
    # Ошибки, которые учитель ещё не засчитал: всего и за неделю.
    mistakes: int
    mistakes_week: int
    last_at: datetime | None


class StudentResult(BaseModel):
    item: str
    clean: bool
    was_wrong: bool
    answers: list[str | None]
    updated_at: datetime


class StudentMistake(BaseModel):
    id: int
    item: str
    slot: int
    answer: str
    why: str
    created_at: datetime
    accepted: bool


class StudentDetail(BaseModel):
    user_id: int
    name: str
    results: list[StudentResult]
    mistakes: list[StudentMistake]


class CommonMistake(BaseModel):
    item: str
    students: int
    attempts: int
    answers: list[str]


class Teacher(BaseModel):
    user_id: int
    tg_id: int
    name: str


# --- тесты учителя ---------------------------------------------------------------


class ClassIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class ClassOut(BaseModel):
    id: int
    name: str
    members: int
    # t.me/<bot>?start=class_<code> — по ней ученики заходят в класс.
    link: str
    # Группа Telegram, привязанная к классу.
    chat_id: int | None = None


class Joined(BaseModel):
    class_name: str
    teacher: str
    teacher_tg_id: int
    # False — ученик уже был в классе.
    joined: bool


class Gap(BaseModel):
    # Ученику до срока ответы не отдаются: None.
    answers: list[Annotated[str, Field(max_length=1000)]] | None = Field(default=None, max_length=20)
    hint: str = Field(default="", max_length=300)
    # Выбор из вариантов вместо поля ввода.
    options: list[Annotated[str, Field(max_length=300)]] | None = Field(default=None, max_length=10)
    # Ответ под текстом вопроса: предложение целиком или выбор к утверждению.
    long: bool = False


class Question(BaseModel):
    task: str = Field(default="", max_length=5000)
    parts: list[Annotated[str, Field(max_length=2000)] | Gap] = Field(max_length=40)


class ConvertedQuestion(Question):
    # ИИ поставил свой ответ или не согласен с ключом: что проверить учителю.
    note: str = ""


class TestIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    class_id: int
    due: date
    questions: list[Question] = Field(max_length=100)


class LiveTestIn(BaseModel):
    class_id: int
    title: str = Field(min_length=1, max_length=120)
    questions: list[Question] = Field(max_length=100)
    minutes: int = Field(ge=1, le=180)


class TestCreated(BaseModel):
    id: int
    sent: int


class ConvertIn(BaseModel):
    # Готовая контрольная или просьба учителя: составить, поправить.
    text: str = Field(default="", max_length=20000)
    # .docx целиком в base64: файл маленький, а multipart ради него — лишняя зависимость.
    docx: str = Field(default="", max_length=4_000_000)
    # Текущий тест: ИИ правит его по просьбе, а не собирает заново.
    questions: list[Question] = Field(default=[], max_length=100)


class ConvertJob(BaseModel):
    job: str


class ConvertOut(BaseModel):
    questions: list[ConvertedQuestion]
    # Вопросы ИИ, которые не удалось показать ученику: текст и причина.
    skipped: list[str]


class TestRow(BaseModel):
    id: int
    title: str
    due: date
    ends_at: datetime | None
    class_name: str
    closed: bool
    members: int
    submitted: int


class WrongAnswer(BaseModel):
    answer: str
    count: int


class GapStat(BaseModel):
    gap: int
    question: int
    correct: int
    wrong: list[WrongAnswer]


class StudentScore(BaseModel):
    user_id: int
    name: str
    submitted_at: datetime | None
    score: int | None
    answers: list[str] | None
    marks: list[bool] | None


class TestReport(BaseModel):
    id: int
    title: str
    due: date
    ends_at: datetime | None
    class_name: str
    closed: bool
    questions: list[Question]
    gaps: list[GapStat]
    students: list[StudentScore]


class AcceptIn(BaseModel):
    gap: int = Field(ge=0)
    answer: str = Field(min_length=1, max_length=1000)


class StudentTest(BaseModel):
    id: int
    title: str
    due: date
    # Контрольная на уроке: когда время выйдет.
    ends_at: datetime | None
    teacher: str
    closed: bool
    submitted_at: datetime | None
    total: int
    # Только после срока: балл, ответы и верность по пропускам.
    score: int | None
    questions: list[Question]
    answers: list[str] | None
    marks: list[bool] | None


class SubmitIn(BaseModel):
    answers: list[Annotated[str, Field(max_length=1000)]] = Field(max_length=500)


class SummaryStudent(BaseModel):
    name: str
    # None — не сдал.
    score: int | None


class HardQuestion(BaseModel):
    # Номер вопроса с единицы, как его видит ученик.
    question: int
    correct: int
    answered: int


class TestSummary(BaseModel):
    test_id: int
    chat_id: int
    title: str
    total: int
    students: list[SummaryStudent]
    hard: list[HardQuestion]


class TestReminder(BaseModel):
    tg_id: int
    test_id: int
    title: str
    due: date


# --- класс в группе Telegram ---


class BindIn(BaseModel):
    class_id: int | None = None
    title: str = Field(min_length=1, max_length=200)


class AssistantIn(BaseModel):
    tg_id: int
    name: str = Field(max_length=64)


class HomeworkIn(BaseModel):
    exercises: list[int] = Field(min_length=1, max_length=200)
