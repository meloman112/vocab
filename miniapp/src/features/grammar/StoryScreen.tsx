import { Button, Caption, Placeholder, Spinner, Text, Title } from '@telegram-apps/telegram-ui';
import { useEffect, useState } from 'react';

import { api } from '../../api/client';
import type { Gloss, StoryLevel, StorySentence, TranslationVerdict } from '../../api/types';
import { notify } from '../../lib/telegram';
import { norm } from './engine';
import './story.css';

const TOPICS = [
  'Present Simple', 'Present Continuous', 'to be', 'State verbs', 'Future Simple',
  'Time clauses (when, if, as soon as)', 'Past Simple', 'Past Continuous', 'Present Perfect',
  'Present Perfect Continuous', 'Past Perfect', 'Passive Voice', 'Conditionals', 'Modal verbs',
  'Gerund & Infinitive', 'Relative clauses',
];
const THEMES = ['любая', 'путешествия', 'работа', 'учёба', 'семья и друзья', 'еда', 'город', 'здоровье', 'покупки', 'спорт'];
const LEVELS: StoryLevel[] = ['A2', 'B1', 'B2'];
const SETUP_KEY = 'story-setup';

interface Setup {
  topics: string[];
  level: StoryLevel;
  theme: string;
  mine: boolean;
}

const DEFAULT_SETUP: Setup = { topics: TOPICS.slice(0, 2), level: 'B1', theme: 'любая', mine: true };

function loadSetup(): Setup {
  const saved = JSON.parse(localStorage.getItem(SETUP_KEY) ?? 'null') as Partial<Setup> | null;
  return { ...DEFAULT_SETUP, ...saved };
}

interface Answer {
  text: string;
  verdict: TranslationVerdict;
}

type Phase =
  | { name: 'setup'; error?: string }
  | { name: 'loading' }
  | { name: 'run'; story: StorySentence[] };

/** Перевод с русского: ИИ пишет мини-рассказ на выбранные темы, ученик переводит по предложению, ИИ разбирает как учитель. */
export function StoryScreen({ onHome, toast }: { onHome: () => void; toast: (text: string) => void }) {
  const [setup, setSetup] = useState(loadSetup);
  const [phase, setPhase] = useState<Phase>({ name: 'setup' });

  async function start() {
    localStorage.setItem(SETUP_KEY, JSON.stringify(setup));
    setPhase({ name: 'loading' });
    try {
      const theme = setup.theme === 'любая' ? 'любая повседневная' : setup.theme;
      setPhase({ name: 'run', story: await api.grammar.story({ ...setup, theme }) });
    } catch (e) {
      setPhase({ name: 'setup', error: (e as Error).message });
    }
  }

  switch (phase.name) {
    case 'loading':
      return (
        <Placeholder className="screen" header="ИИ пишет рассказ…" description="Обычно это 15–30 секунд">
          <Spinner size="l" />
        </Placeholder>
      );
    case 'run':
      return <Run key={phase.story[0]!.ru} story={phase.story} toast={toast}
        onAgain={start} onSetup={() => setPhase({ name: 'setup' })} onHome={onHome} />;
    case 'setup':
      return <SetupView setup={setup} error={phase.error} onChange={setSetup} onStart={start} />;
  }
}

function SetupView({ setup, error, onChange, onStart }: {
  setup: Setup;
  error?: string;
  onChange: (setup: Setup) => void;
  onStart: () => void;
}) {
  const toggle = (topic: string) => onChange({
    ...setup,
    topics: setup.topics.includes(topic) ? setup.topics.filter((t) => t !== topic) : [...setup.topics, topic],
  });
  const tooMany = setup.topics.length > 6;

  return (
    <div className="screen st-setup">
      <header className="g-head">
        <Caption className="g-eyebrow">Перевод с русского</Caption>
        <Title level="1" weight="1" className="g-title">Рассказ для перевода</Title>
        <Text className="hint">ИИ напишет 8 предложений на выбранные темы. Переводишь по одному, он разбирает ошибки.</Text>
      </header>

      <h3>Темы</h3>
      <div className="st-chips">
        {TOPICS.map((t) => (
          <button key={t} type="button" className={setup.topics.includes(t) ? 'on' : ''} onClick={() => toggle(t)}>{t}</button>
        ))}
      </div>
      {tooMany && <p className="st-note">Больше шести тем в восьми предложениях не уместятся.</p>}

      <h3>Уровень</h3>
      <div className="st-chips">
        {LEVELS.map((l) => (
          <button key={l} type="button" className={setup.level === l ? 'on' : ''} onClick={() => onChange({ ...setup, level: l })}>{l}</button>
        ))}
      </div>

      <h3>О чём</h3>
      <div className="st-chips">
        {THEMES.map((t) => (
          <button key={t} type="button" className={setup.theme === t ? 'on' : ''} onClick={() => onChange({ ...setup, theme: t })}>{t}</button>
        ))}
      </div>

      <label className="st-mine">
        <input type="checkbox" checked={setup.mine} onChange={(e) => onChange({ ...setup, mine: e.target.checked })} />
        Вставить слова, которые я учу
      </label>

      {error && <p className="st-note bad">{error}</p>}
      <div className="g-bottom">
        <Button size="l" stretched disabled={!setup.topics.length || tooMany} onClick={onStart}>Начать</Button>
      </div>
    </div>
  );
}

function Run({ story, toast, onAgain, onSetup, onHome }: {
  story: StorySentence[];
  toast: (text: string) => void;
  onAgain: () => void;
  onSetup: () => void;
  onHome: () => void;
}) {
  const [n, setN] = useState(0);
  const [answers, setAnswers] = useState<Answer[]>([]);
  const [text, setText] = useState('');
  // Разбор, пока ИИ его ещё пишет.
  const [checking, setChecking] = useState(false);
  const [live, setLive] = useState<TranslationVerdict | null>(null);
  const [error, setError] = useState('');
  const done = n === story.length;

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [n]);

  if (done) return <Results story={story} answers={answers} onAgain={onAgain} onSetup={onSetup} onHome={onHome} />;

  const s = story[n]!;
  const answer = answers[n];
  const verdict = answer?.verdict ?? live;

  async function check() {
    const typed = text.trim();
    setError('');
    // Совпало с образцом — ИИ не нужен.
    if (norm(typed, false) === norm(s.en, false)) {
      notify('success');
      setAnswers([...answers, { text: typed, verdict: { ok: true, mistakes: [], tip: '' } }]);
      return;
    }
    let first = true;
    setChecking(true);
    try {
      const verdict = await api.grammar.checkTranslation({ ru: s.ru, topic: s.topic, en: s.en, answer: typed }, (part) => {
        if (first) notify(part.ok ? 'success' : 'error');
        first = false;
        setLive(part);
      });
      setAnswers([...answers, { text: typed, verdict }]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setChecking(false);
      setLive(null);
    }
  }

  function next() {
    setText('');
    setN(n + 1);
  }

  return (
    <div className="screen st-run">
      <header className="st-top">
        <Caption className="g-eyebrow">Перевод · {n + 1} / {story.length}</Caption>
        <div className="g-bar" aria-hidden><i style={{ width: `${(answers.length / story.length) * 100}%` }} /></div>
      </header>

      <section className="g-sheet">
        {n > 0 && <p className="st-prev">{story[n - 1]!.ru}</p>}
        <p className="st-ru">{s.ru}</p>
        {s.words.length > 0 && (
          <ul className="st-gloss">
            {s.words.map((w) => <GlossItem key={w.ru} gloss={w} toast={toast} />)}
          </ul>
        )}
        <textarea key={n} className="st-input" value={answer ? answer.text : text} readOnly={!!answer || checking}
          placeholder="Перевод на английский" rows={3} autoFocus
          autoCapitalize="sentences" autoCorrect="off" autoComplete="off" spellCheck={false}
          onChange={(e) => setText(e.target.value)} />
        {verdict && <VerdictView verdict={verdict} text={answer?.text ?? text} en={s.en} topic={s.topic} writing={!answer} />}
        {error && <p className="st-note bad">{error}</p>}
      </section>

      <div className="g-bottom">
        {answer ? (
          <Button size="l" stretched className="g-go" onClick={next}>{n + 1 === story.length ? 'Итоги' : 'Дальше →'}</Button>
        ) : (
          <Button size="l" stretched loading={checking} disabled={!text.trim()} onClick={check}>Проверить</Button>
        )}
      </div>
    </div>
  );
}

/** Слово из подсказки — одним касанием в мои слова, через тот же перевод, что у выделения. */
function GlossItem({ gloss, toast }: { gloss: Gloss; toast: (text: string) => void }) {
  const [state, setState] = useState<'idle' | 'saving' | 'saved'>('idle');

  async function save() {
    setState('saving');
    try {
      const found = await api.lookup(gloss.en);
      if (found.kind !== 'word') throw new Error(`«${gloss.en}» в словарь целиком не добавить`);
      if (!found.saved) await api.saveWord(found.id);
      setState('saved');
      toast(`«${found.lemma}» — в моих словах`);
    } catch (e) {
      setState('idle');
      toast((e as Error).message);
    }
  }

  return (
    <li>
      <span>{gloss.ru}</span> — <b className="tr-tap">{gloss.en}</b>
      <button type="button" disabled={state !== 'idle'} onClick={save} aria-label="В мои слова">
        {state === 'saved' ? '✓' : state === 'saving' ? '…' : '+'}
      </button>
    </li>
  );
}

function VerdictView({ verdict, text, en, topic, writing }: {
  verdict: TranslationVerdict;
  text: string;
  en: string;
  topic: string;
  writing: boolean;
}) {
  return (
    <div className={`st-verdict ${verdict.ok ? 'ok' : 'bad'}`}>
      <p className="st-head">{verdict.ok ? '✓ Верно' : '✗ Есть ошибки'}<small>{topic}</small></p>
      {verdict.mistakes.map((m, i) => (
        <p key={i} className="st-mistake">
          <s>{m.wrong}</s> → <b className="tr-tap">{m.right}</b>
          <span>{m.why}</span>
        </p>
      ))}
      {verdict.tip && <p className="st-tip">{verdict.tip}</p>}
      {writing ? <Spinner size="s" /> : norm(text, false) !== norm(en, false) && (
        <p className="st-line tr-tap"><small>{verdict.ok ? 'Можно и так' : 'Как надо'}</small>{en}</p>
      )}
    </div>
  );
}

function Results({ story, answers, onAgain, onSetup, onHome }: {
  story: StorySentence[];
  answers: Answer[];
  onAgain: () => void;
  onSetup: () => void;
  onHome: () => void;
}) {
  const right = answers.filter((a) => a.verdict.ok).length;
  const topics = new Map<string, { ok: number; total: number }>();
  story.forEach((s, i) => {
    const t = topics.get(s.topic) ?? { ok: 0, total: 0 };
    topics.set(s.topic, { ok: t.ok + (answers[i]!.verdict.ok ? 1 : 0), total: t.total + 1 });
  });

  return (
    <div className="screen g-summary">
      <div className="g-result">
        <div className="g-big">{right}/{story.length}</div>
        <Caption className="hint">предложений без ошибок</Caption>
      </div>
      <ul className="st-topics">
        {[...topics].map(([topic, t]) => (
          <li key={topic} className={t.ok < t.total ? 'weak' : ''}>{topic}<b>{t.ok}/{t.total}</b></li>
        ))}
      </ul>
      <div className="st-story">
        {story.map((s, i) => (
          <p key={i} className={answers[i]!.verdict.ok ? '' : 'bad'}>
            {s.ru}
            <span className="tr-tap">{answers[i]!.verdict.ok ? answers[i]!.text : s.en}</span>
          </p>
        ))}
      </div>
      <div className="actions g-actions">
        <Button size="l" stretched onClick={onAgain}>Новый рассказ</Button>
        <Button size="l" mode="bezeled" stretched onClick={onSetup}>Другие темы</Button>
        <Button size="l" mode="plain" stretched onClick={onHome}>К тетради</Button>
      </div>
    </div>
  );
}
