import { apiUrl, initData } from '../lib/telegram';
import type {
  AdminSummary,
  AdminWord,
  Card,
  CommonMistake,
  DrillVerb,
  FeedbackKind,
  GrammarAttempt,
  RecheckOut,
  GrammarContent,
  GrammarProgress,
  StoryLevel,
  StorySentence,
  TranslationVerdict,
  Leaderboard,
  Lookup,
  PdfExercise,
  Student,
  StudentDetail,
  Me,
  QuizCard,
  QuizSource,
  Rating,
  ReportedWord,
  ReportReason,
  ReviewResult,
  Stats,
  WordEdit,
  ConvertedLine,
  SchoolClass,
  StudentTest,
  TestPreview,
  TestReport,
  TestRow,
} from './types';
import type { ModeId } from '../features/quiz/modes';

async function call(path: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(apiUrl(path), {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      'X-Init-Data': initData,
      // «Сегодня» и часы напоминаний сервер считает по поясу пользователя.
      'X-TZ': Intl.DateTimeFormat().resolvedOptions().timeZone,
      ...init?.headers,
    },
  });

  if (!response.ok) {
    // Текст ошибки не показываем как есть: там бывает detail от FastAPI,
    // пользователю от него пользы нет. Статус в сообщении — чтобы 401
    // (открыли вне Telegram) отличался от 500. Исключение — 502 от
    // Telegram при отправке PDF: там detail объясняет, что нажать Start,
    // и 422 от перевода — «не знаю такого слова». Тесты учителя объясняют
    // 404/409/410 по-русски: «срок прошёл», «тест уже сдан».
    const detail = [404, 409, 410, 422, 502].includes(response.status) ?((await response.json().catch(() => null)) as { detail?: unknown } | null)?.detail : null;
    throw new Error(typeof detail === 'string' ? detail : `Запрос ${path} вернул ${response.status}`);
  }
  return response;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await call(path, init);
  // 204 — тела нет, и json() упал бы на пустой строке.
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

function send<T>(method: string, path: string, body?: unknown): Promise<T> {
  return request<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) });
}

export const api = {
  queue: () => request<{ cards: Card[]; new_left?: number | null }>('/queue'),

  /** Новые слова из общего словаря — сервер сразу заводит на них карточки. */
  discover: (deck?: string) =>
    request<{ cards: Card[]; new_left?: number | null }>(deck ? `/discover?deck=${encodeURIComponent(deck)}` : '/discover', { method: 'POST' }),

  stats: () => request<Stats>('/stats'),

  leaderboard: (scope: 'global' | 'class' = 'global') => request<Leaderboard>(`/leaderboard?scope=${scope}`),

  /** mode — карточка или режим теста: по нему видно, чем пользуются. */
  review: (cardId: number, rating: Rating, mode: 'card' | ModeId) =>
    send<ReviewResult>('POST', '/review', { card_id: cardId, rating, mode }),

  note: (cardId: number, note: string) => send<void>('PUT', `/cards/${cardId}/note`, { note }),

  known: (cardId: number) => send<void>('PUT', `/cards/${cardId}/known`),

  unknown: (cardId: number) => send<void>('DELETE', `/cards/${cardId}/known`),

  quiz: (mode: QuizSource, limit: number, choices = 4) =>
    request<{ cards: QuizCard[] }>(`/quiz?mode=${mode}&limit=${limit}&choices=${choices}`),

  report: (wordId: number, reason: ReportReason) =>
    send<void>('POST', '/reports', { word_id: wordId, reason }),

  /** Отзыв, идея или ошибка — админам в Telegram. */
  feedback: (kind: FeedbackKind, text: string, item?: string) =>
    send<void>('POST', '/feedback', { kind, text, item }),

  me: () => request<Me>('/me'),

  /** Перевод выделенного слова; карточку не заводит. */
  lookup: (text: string, signal?: AbortSignal) =>
    request<Lookup>(`/lookup?text=${encodeURIComponent(text)}`, { signal }),
  saveWord: (wordId: number) => send<void>('POST', `/words/${wordId}/card`),

  grammar: {
    content: () => request<GrammarContent>('/grammar/content'),
    progress: () => request<GrammarProgress>('/grammar/progress'),
    verbs: () => request<DrillVerb[]>('/grammar/verbs'),
    attempt: (attempt: GrammarAttempt) => send<void>('POST', '/grammar/attempts', attempt),
    recheck: (body: { item: string; slot: number; answer: string; key: string[] }) =>
      send<RecheckOut>('POST', '/grammar/recheck', body),
    import: (items: Record<string, unknown>) => send<{ imported: number }>('POST', '/grammar/import', { items }),
    pdf: (exercises: PdfExercise[]) => send<void>('POST', '/grammar/pdf', { exercises }),
    /** Рассказ пишется дольше 60 с, которые держит прокси, — поэтому запуск и опрос. */
    story: async (setup: { topics: string[]; level: StoryLevel; theme: string; mine: boolean }) => {
      const { job } = await send<{ job: string }>('POST', '/grammar/story', setup);
      for (;;) {
        await new Promise((resolve) => setTimeout(resolve, 3000));
        const story = await request<StorySentence[] | null>(`/grammar/story/${job}`);
        if (story) return story;
      }
    },
    /** Разбор приходит строками по мере ответа ИИ: onPart получает его всё полнее. */
    checkTranslation: async (
      body: { ru: string; topic: string; en: string; answer: string },
      onPart: (verdict: TranslationVerdict) => void,
    ) => {
      const response = await call('/grammar/story/check', { method: 'POST', body: JSON.stringify(body) });
      const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
      let verdict: TranslationVerdict = { ok: false, mistakes: [], tip: '' };
      let text = '';
      for (;;) {
        const { done, value } = await reader.read();
        if (done) return verdict;
        const lines = (text + value).split('\n');
        text = lines.pop()!;
        for (const line of lines) {
          const part = JSON.parse(line) as { ok?: boolean; mistake?: TranslationVerdict['mistakes'][number]; tip?: string; error?: string };
          if (part.error) throw new Error(part.error);
          if (part.ok !== undefined) verdict = { ...verdict, ok: part.ok };
          if (part.mistake) verdict = { ...verdict, mistakes: [...verdict.mistakes, part.mistake] };
          if (part.tip) verdict = { ...verdict, tip: part.tip };
          onPart(verdict);
        }
      }
    },
  },

  teacher: {
    students: () => request<Student[]>('/teacher/students'),
    student: (userId: number) => request<StudentDetail>(`/teacher/students/${userId}`),
    accept: (mistakeId: number) => send<void>('POST', `/teacher/mistakes/${mistakeId}/accept`),
    common: () => request<CommonMistake[]>('/teacher/mistakes/common'),
    classes: () => request<SchoolClass[]>('/teacher/classes'),
    createClass: (name: string) => send<SchoolClass>('POST', '/teacher/classes', { name }),
    tests: () => request<TestRow[]>('/teacher/tests'),
    test: (id: number) => request<TestReport>(`/teacher/tests/${id}`),
    preview: (text: string, signal?: AbortSignal) =>
      request<TestPreview>('/teacher/tests/preview', { method: 'POST', body: JSON.stringify({ text }), signal }),
    /** ИИ думает дольше минуты, а прокси рвёт запрос на 60 с — поэтому запуск и опрос. */
    convert: async (source: { text?: string; docx?: string }) => {
      const { job } = await send<{ job: string }>('POST', '/teacher/tests/convert', source);
      for (;;) {
        await new Promise((resolve) => setTimeout(resolve, 3000));
        const lines = await request<ConvertedLine[] | null>(`/teacher/tests/convert/${job}`);
        if (lines) return lines;
      }
    },
    createTest: (test: { title: string; class_id: number; due: string; text: string }) =>
      send<{ id: number; sent: number }>('POST', '/teacher/tests', test),
    /** Контрольная на уроке: время пошло сразу. */
    startLesson: (test: { title: string; class_id: number; minutes: number; text: string }) =>
      send<{ id: number; sent: number }>('POST', '/teacher/tests/live', test),
    finishTest: (id: number) => send<void>('POST', `/teacher/tests/${id}/finish`),
    acceptAnswer: (testId: number, gap: number, answer: string) =>
      send<void>('POST', `/teacher/tests/${testId}/accept`, { gap, answer }),
    deleteTest: (id: number) => send<void>('DELETE', `/teacher/tests/${id}`),
  },

  tests: {
    list: () => request<StudentTest[]>('/tests'),
    get: (id: number) => request<StudentTest>(`/tests/${id}`),
    submit: (id: number, answers: string[]) => send<void>('POST', `/tests/${id}/submit`, { answers }),
  },

  admin: {
    summary: () => request<AdminSummary>('/admin/summary'),
    reports: () => request<ReportedWord[]>('/admin/reports'),
    dismiss: (wordId: number) => send<void>('POST', `/admin/reports/${wordId}/dismiss`),
    words: (query: string) => request<AdminWord[]>(`/admin/words?q=${encodeURIComponent(query)}`),
    save: (wordId: number, edit: WordEdit) => send<AdminWord>('PUT', `/admin/words/${wordId}`, edit),
  },
};
