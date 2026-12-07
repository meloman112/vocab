import { Button, Caption, Cell, Input, List, Placeholder, Section, SegmentedControl, Select, Spinner, Textarea } from '@telegram-apps/telegram-ui';
import { useEffect, useState } from 'react';

import { api } from '../../api/client';
import type { Question, SchoolClass } from '../../api/types';
import { notify } from '../../lib/telegram';
import { firstGaps, QuestionText, taskStarts } from './QuestionText';
import { dayMonth } from './TestsScreen';

type Mode = 'home' | 'lesson';

const DUE_PRESETS = [
  { days: 0, label: 'Сегодня' },
  { days: 1, label: 'Завтра' },
  { days: 3, label: '3 дня' },
  { days: 7, label: 'Неделя' },
];
const MINUTES = [10, 15, 20, 30, 45];

function inDays(n: number): string {
  const d = new Date(Date.now() + n * 86_400_000);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

/** Тест собирает ИИ: из готовой контрольной или по просьбе учителя, и правит по замечаниям. */
export function TestEditor({ onSent }: { onSent: () => void }) {
  const [classes, setClasses] = useState<SchoolClass[] | null>(null);
  const [title, setTitle] = useState('');
  const [classId, setClassId] = useState(0);
  const [mode, setMode] = useState<Mode>('home');
  const [due, setDue] = useState(inDays(3));
  const [minutes, setMinutes] = useState(20);
  const [questions, setQuestions] = useState<Question[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [sent, setSent] = useState<number | null>(null);

  useEffect(() => {
    api.teacher.classes().then((list) => {
      setClasses(list);
      setClassId(list[0]?.id ?? 0);
    }, (e: Error) => setError(e.message));
  }, []);

  async function send() {
    setBusy(true);
    setError('');
    try {
      const base = { title: title.trim(), class_id: classId, questions };
      const result = mode === 'home'
        ? await api.teacher.createTest({ ...base, due })
        : await api.teacher.startLesson({ ...base, minutes });
      notify('success');
      setSent(result.sent);
    } catch (e) {
      notify('error');
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!classes) {
    return error
      ? <Placeholder className="screen" header="Не открылось" description={error} />
      : <div className="screen screen--center"><Spinner size="l" /></div>;
  }
  if (!classes.length) {
    return <Placeholder className="screen" header="Сначала класс" description="Создай класс и раздай ученикам ссылку — тест уходит классу." />;
  }
  if (sent !== null) {
    return (
      <Placeholder className="screen" header={mode === 'home' ? `Отправлено: ${sent}` : `Контрольная идёт: ${minutes} мин`}
        description={mode === 'home'
          ? 'Бот написал ученикам класса. За день до срока не сдавшим придёт напоминание.'
          : 'Ученикам пришла кнопка «Открыть тест». Когда время выйдет, ответы сдадутся сами. Закончить раньше — в отчёте теста.'}
        action={<Button size="l" onClick={onSent}>К тестам</Button>} />
    );
  }

  const ready = title.trim() && questions.length > 0;
  const firsts = firstGaps(questions);
  return (
    <div className="screen screen--list">
      <List>
        <Section header="Название">
          <Input value={title} placeholder="Контрольная: времена" onChange={(e) => setTitle(e.target.value)} />
        </Section>
        <Section header="Класс">
          <Select value={classId} onChange={(e) => setClassId(Number(e.target.value))}>
            {classes.map((c) => <option key={c.id} value={c.id}>{c.name} ({c.members})</option>)}
          </Select>
        </Section>

        <Section header="Как сдают" footer={mode === 'home'
          ? 'Домашний: ученик решает, когда удобно, до конца выбранного дня. Ответы и балл откроются после срока.'
          : 'На уроке: время пошло сразу после «Начать». У каждого ученика на экране таймер; когда время выйдет, ответы сдадутся сами.'}>
          <SegmentedControl>
            <SegmentedControl.Item selected={mode === 'home'} onClick={() => setMode('home')}>🏠 Домашний</SegmentedControl.Item>
            <SegmentedControl.Item selected={mode === 'lesson'} onClick={() => setMode('lesson')}>⏱ На уроке</SegmentedControl.Item>
          </SegmentedControl>
          {mode === 'home' ? (
            <div className="t-format">
              <span>Сдать до:</span>
              <div className="t-chips">
                {DUE_PRESETS.map((p) => (
                  <Chip key={p.days} on={due === inDays(p.days)} onClick={() => setDue(inDays(p.days))}>{p.label}</Chip>
                ))}
              </div>
              <Input type="date" value={due} min={inDays(0)} onChange={(e) => setDue(e.target.value)} />
            </div>
          ) : (
            <div className="t-format">
              <span>Время на тест:</span>
              <div className="t-chips">
                {MINUTES.map((m) => <Chip key={m} on={minutes === m} onClick={() => setMinutes(m)}>{`${m} мин`}</Chip>)}
              </div>
            </div>
          )}
        </Section>

        <AiBuilder questions={questions} onQuestions={setQuestions} />

        {questions.length > 0 && (
          <Section header={`Так увидит ученик · вопросов: ${questions.length}`}
            footer="Ответы из ключа — зелёным. Ответ ученика, которого нет в ключе, после сдачи проверит ИИ; «Засчитать» в отчёте — за тобой.">
            <div className="g-sheet t-preview">
              {questions.map((q, i) => (
                <div key={i}>
                  {taskStarts(questions, i) && <div className="t-task">{q.task}</div>}
                  <div className="g-sent t-row">
                    <span><span className="g-num">{i + 1}.</span><QuestionText question={q} first={firsts[i]!} /></span>
                    <button type="button" className="t-del" aria-label="Убрать вопрос"
                      onClick={() => setQuestions(questions.filter((_, j) => j !== i))}>✕</button>
                  </div>
                  {q.note && <div className="t-note">⚠️ {q.note}</div>}
                </div>
              ))}
            </div>
          </Section>
        )}
      </List>
      {error && <Cell multiline className="error">{error}</Cell>}
      <div className="bottom">
        <Button size="l" stretched disabled={!ready || busy} loading={busy} onClick={send}>
          {mode === 'home' ? `Отправить · до ${dayMonth(due)}` : `Начать сейчас · ${minutes} мин`}
        </Button>
      </div>
    </div>
  );
}

function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: string }) {
  return <Button size="s" mode={on ? 'filled' : 'bezeled'} onClick={onClick}>{children}</Button>;
}

interface Source {
  name: string;
  docx: string;
}

async function base64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = '';
  for (const b of bytes) binary += String.fromCharCode(b);
  return btoa(binary);
}

/** Одно поле для ИИ: готовая контрольная, просьба составить или что поправить в собранном. */
function AiBuilder({ questions, onQuestions }: { questions: Question[]; onQuestions: (q: Question[]) => void }) {
  const [ask, setAsk] = useState('');
  const [file, setFile] = useState<Source | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [skipped, setSkipped] = useState<string[]>([]);
  const editing = questions.length > 0;

  async function run() {
    setBusy(true);
    setError('');
    try {
      const result = await api.teacher.convert({ text: ask, docx: file?.docx ?? '', questions });
      if (!result.questions.length) throw new Error('ИИ не нашёл заданий. Напиши, какой тест нужен, или пришли другой файл.');
      onQuestions(result.questions);
      setSkipped(result.skipped);
      setAsk('');
      setFile(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function pick(picked: File | undefined) {
    if (!picked) return;
    if (picked.name.toLowerCase().endsWith('.docx')) return setFile({ name: picked.name, docx: await base64(picked) });
    setAsk(await picked.text());
  }

  return (
    <Section header={editing ? 'Поправить с ИИ' : 'Задания'}
      footer={editing
        ? 'Напиши, что изменить: «в 5-м ответ were», «добавь 5 вопросов на перевод», «убери варианты в 3-м задании». ИИ вернёт тест целиком.'
        : 'Вставь контрольную, выбери файл Word / .txt или напиши, какой тест нужен. ИИ сам поймёт вид заданий: пропуски, выбор варианта, перевод, исправить ошибку, перефразировать. Большая контрольная собирается несколько минут — не закрывай приложение.'}>
      <Textarea rows={4} value={ask} onChange={(e) => setAsk(e.target.value)}
        placeholder={editing ? 'В 5-м вопросе ответ were, а не was' : '15 вопросов на Past Simple и Present Perfect, B1, разные виды заданий'} />
      <div className="t-format">
        {file ? (
          <span className="t-row">📄 {file.name}<button type="button" className="t-del" aria-label="Убрать файл" onClick={() => setFile(null)}>✕</button></span>
        ) : (
          <label className="t-file">
            Выбрать файл Word или .txt
            <input type="file" accept=".docx,.txt" hidden disabled={busy}
              onChange={(e) => { void pick(e.target.files?.[0]); e.target.value = ''; }} />
          </label>
        )}
        <Button size="m" mode="bezeled" disabled={(!ask.trim() && !file) || busy} loading={busy} onClick={run}>
          {editing ? 'Поправить' : 'Собрать тест'}
        </Button>
        {editing && !busy && <Button size="s" mode="plain" onClick={() => onQuestions([])}>Начать заново</Button>}
        {busy && <Caption className="hint">ИИ собирает тест…</Caption>}
        {error && <span className="t-err">{error}</span>}
        {skipped.map((s) => <span key={s} className="t-err">Пропущено: {s}</span>)}
      </div>
    </Section>
  );
}
