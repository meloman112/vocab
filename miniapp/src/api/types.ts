export interface Example {
  en: string;
  ru: string;
}

/** С чем слово путают и как различать; пишет ИИ фоном. */
export interface Contrast {
  others: { word: string; note: string }[];
  note: string;
  collocations: string[];
  /** options[0] — правильный. */
  quiz: { text: string; ru: string; options: string[] } | null;
}

export interface Card {
  id: number;
  /** Слово общего словаря: жалоба идёт на него, а не на карточку. */
  word_id: number;
  word: string;
  translation: string;
  ipa: string;
  pos: string;
  /** go · went · gone; пустая строка, если формы правильные. */
  forms: string;
  irregular: boolean;
  examples: Example[];
  /** «топ-500» — место по частоте в языке. */
  top: string;
  /** Сколько человек учат слово. */
  learners: number;
  /** У леммы есть другие части речи (a book / to book). */
  homonym: boolean;
  /** Когда карточка вернётся, если нажать «Помню». */
  remembered_due: string;
  /** Набор учителя и тема из его файла; у остальных слов null. */
  deck: string | null;
  topic: string | null;
  /** FSRS: 1 — учится, 2 — выучено, 3 — переучивается. */
  state: number;
  due: string;
  /** Своя ассоциация или пример к слову, которое не держится. */
  note: string | null;
  /** Сколько раз слово забывали. */
  lapses: number;
  /** null — ИИ ещё не разобрал слово. */
  contrast: Contrast | null;
}

/** Перевод выделенного: слово — карточкой из словаря, предложение — моделью. */
export type Lookup = WordLookup | TextLookup;

export interface TextLookup {
  kind: 'text';
  text: string;
  translation: string;
}

/** saved — слово уже есть в карточках. */
export interface WordLookup {
  kind: 'word';
  id: number;
  lemma: string;
  /** «went — прошедшее время», если выделили не лемму. */
  form_note: string | null;
  translation: string;
  ipa: string;
  pos: string;
  forms: string;
  examples: Example[];
  saved: boolean;
}

/** Как XP_PER_REVIEW в backend/repo.py: XP — это число повторений × 10. */
export const XP_PER_REVIEW = 10;

export interface DeckProgress {
  deck: string;
  total: number;
  learned: number;
}

export interface Stats {
  /** Слов в карточках. */
  total: number;
  due_now: number;
  decks: DeckProgress[];
  /** Дней подряд с повторением; пропущенный день — уже 0. */
  streak: number;
  best_streak: number;
}

export interface LeaderRow {
  place: number;
  name: string;
  xp: number;
  streak: number;
}

/** Рейтинг недели: XP с понедельника. me — своё место, даже ниже топа. */
export interface Leaderboard {
  top: LeaderRow[];
  me: LeaderRow | null;
}

/** 1 Again, 2 Hard, 3 Good, 4 Easy — нумерация py-fsrs, не своя. */
export type Rating = 1 | 2 | 3 | 4;

export interface ReviewResult {
  card_id: number;
  due: string;
  state: number;
}

export interface Cloze {
  /** «She _____ home.» */
  text: string;
  /** Форма из предложения (went), а не лемма. */
  answer: string;
  ru: string;
}

/** Карточка для теста: варианты собирает сервер, правильный среди них. */
export interface QuizCard extends Card {
  choices_ru: string[];
  choices_en: string[];
  cloze: Cloze | null;
}

/** Откуда сервер берёт карточки теста. */
export type QuizSource = 'any' | 'irregular' | 'cloze' | 'learn';

export type ReportReason = 'typo' | 'translation' | 'example' | 'other';

export const REPORT_REASONS: Record<ReportReason, string> = {
  typo: 'Опечатка, нет такого слова',
  translation: 'Неверный перевод',
  example: 'Плохой пример',
  other: 'Другое',
};

export type FeedbackKind = 'review' | 'idea' | 'bug' | 'exercise';

export interface Me {
  is_admin: boolean;
  is_teacher: boolean;
  in_class: boolean;
  grammar_done: number;
  grammar_wrong: number;
}

// --- тетрадь ---------------------------------------------------------------

export interface Rule {
  title: string;
  formula: string;
  text: string;
}

export interface ExerciseData {
  id: number;
  /** Времена упражнения кодами движка: «CS», «DWX». Пусто — ручные ответы. */
  tenses: string;
  task: string;
  items: string[];
  /** Правило, которое открывает подсказка, — если не по времени пропуска. */
  rule?: string;
  /** Варианты для плиток: who / which / that… */
  choices?: string[];
  /** Запятые проверяются (non-defining clauses). */
  commas?: boolean;
  /** Перевод и разбор по заданиям, в порядке items: показываются после верного ответа. */
  notes?: Note[];
}

export interface Note {
  ru: string;
  why: string;
  rule?: string;
  cue?: string;
}

export interface TopicData {
  id: string;
  title: string;
  rules: string[];
  exercises: ExerciseData[];
}

export interface GrammarContent {
  rules: Record<string, Rule>;
  topics: TopicData[];
}

export interface GrammarResult {
  clean: boolean;
  was_wrong: boolean;
  answers: string[];
}

export interface DrillVerb {
  lemma: string;
  irregular: boolean;
}

export interface GrammarProgress {
  results: Record<string, GrammarResult>;
  /** Засчитанные учителем ответы: item → номер пропуска → ответы. */
  accepted: Record<string, Record<string, string[]>>;
}

export interface GrammarMistakeIn {
  slot: number;
  answer: string;
  why: string;
}

export interface RecheckOut {
  ok: boolean;
  why: string;
}

export interface GrammarAttempt {
  item: string;
  clean: boolean;
  answers: string[];
  mistakes: GrammarMistakeIn[];
}

/** Предложение для PDF: текст книги, ответ ученика или скобки несделанного. */
export interface PdfPart {
  text?: string;
  answer?: string;
  hint?: string;
}

export interface PdfExercise {
  id: number;
  task: string;
  items: { n: number; done: boolean; parts: PdfPart[] }[];
}

export interface Student {
  user_id: number;
  name: string;
  done: number;
  first_try: number;
  wrong_now: number;
  /** Неразобранные ошибки — учитель их ещё не засчитал. */
  mistakes: number;
  mistakes_week: number;
  last_at: string | null;
}

export interface StudentResult {
  item: string;
  clean: boolean;
  was_wrong: boolean;
  answers: (string | null)[];
  updated_at: string;
}

export interface StudentMistake {
  id: number;
  item: string;
  slot: number;
  answer: string;
  why: string;
  created_at: string;
  accepted: boolean;
}

export interface StudentDetail {
  user_id: number;
  name: string;
  results: StudentResult[];
  mistakes: StudentMistake[];
}

export interface CommonMistake {
  item: string;
  students: number;
  attempts: number;
  answers: string[];
}

export type Level = 'A1' | 'A2' | 'B1' | 'B2' | 'C1' | 'C2';

export interface AdminWord {
  id: number;
  lemma: string;
  translation: string;
  ipa: string;
  pos: string;
  forms: string;
  irregular: boolean;
  examples: Example[];
  level: Level | null;
  banned: boolean;
}

export interface ReportedWord extends AdminWord {
  reports: number;
  reasons: ReportReason[];
  comments: string[];
  last_at: string;
}

/** Что админ может поменять: лемма и часть речи — ключ слова. */
export type WordEdit = Omit<AdminWord, 'id' | 'lemma' | 'pos'>;

export interface AdminSummary {
  users: number;
  active_week: number;
  words: number;
  banned: number;
  open_reports: number;
}

/* --- тесты учителя --- */

/** Ответы ученику до срока не приходят. */
export interface Gap {
  answers?: string[] | null;
  hint: string;
  /** Выбор из вариантов вместо поля ввода. */
  options?: string[] | null;
  /** Предложение целиком: перевод, исправленная ошибка. */
  long?: boolean;
}

export interface Question {
  /** Инструкция задания, общая для вопросов подряд. */
  task: string;
  parts: (string | Gap)[];
  /** Только из ИИ в редакторе: что учителю проверить. */
  note?: string;
}

export interface SchoolClass {
  id: number;
  name: string;
  members: number;
  /** t.me/<bot>?start=class_… — раздать ученикам. */
  link: string;
}

export interface Converted {
  questions: Question[];
  /** Вопросы ИИ, которые не удалось показать ученику: текст и причина. */
  skipped: string[];
}

export interface TestRow {
  id: number;
  title: string;
  due: string;
  /** Контрольная на уроке: когда время выйдет. */
  ends_at: string | null;
  class_name: string;
  closed: boolean;
  members: number;
  submitted: number;
}

export interface GapStat {
  gap: number;
  question: number;
  correct: number;
  wrong: { answer: string; count: number }[];
}

export interface StudentScore {
  user_id: number;
  name: string;
  submitted_at: string | null;
  score: number | null;
  answers: string[] | null;
  marks: boolean[] | null;
}

export interface TestReport {
  id: number;
  title: string;
  due: string;
  ends_at: string | null;
  class_name: string;
  closed: boolean;
  questions: Question[];
  gaps: GapStat[];
  students: StudentScore[];
}

export interface StudentTest {
  id: number;
  title: string;
  due: string;
  ends_at: string | null;
  teacher: string;
  closed: boolean;
  submitted_at: string | null;
  total: number;
  /** Балл, ответы с отметками — только после срока. */
  score: number | null;
  questions: Question[];
  answers: string[] | null;
  marks: boolean[] | null;
}

export type StoryLevel = 'A2' | 'B1' | 'B2';

/** Слово-подсказка под предложением рассказа. */
export interface Gloss {
  ru: string;
  en: string;
}

export interface StorySentence {
  ru: string;
  /** Образец перевода: ученику показывается после проверки. */
  en: string;
  topic: string;
  words: Gloss[];
}

export interface TranslationVerdict {
  ok: boolean;
  mistakes: { wrong: string; right: string; why: string }[];
  tip: string;
}
