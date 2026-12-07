import type { Gap, Question } from '../../api/types';

interface Props {
  question: Question;
  /** Номер первого пропуска вопроса среди всех пропусков теста. */
  first: number;
  /** Ответы по всем пропускам теста. */
  values?: string[];
  onChange?: (gap: number, value: string) => void;
  marks?: boolean[] | null;
}

export const isGap = (p: string | Gap): p is Gap => typeof p !== 'string';

/** Сколько пропусков в каждом вопросе до него: ответы лежат одним списком. */
export function firstGaps(questions: Question[]): number[] {
  let n = 0;
  return questions.map((q) => {
    const first = n;
    n += q.parts.filter(isGap).length;
    return first;
  });
}

/** Задание показывается над первым вопросом, с которого оно началось. */
export const taskStarts = (questions: Question[], i: number) =>
  Boolean(questions[i]!.task) && questions[i]!.task !== questions[i - 1]?.task;

/**
 * Предложение с пропусками. С onChange — поля ввода (варианты — кнопками,
 * развёрнутый ответ — полем на несколько строк), с marks — ответы ученика
 * зелёным и красным, с ключом над ошибкой. С values — ответы без отметок,
 * без всего — ключ.
 */
export function QuestionText({ question, first, values, onChange, marks }: Props) {
  let gap = first - 1;
  return (
    <>
      {question.parts.map((p, i) => {
        if (!isGap(p)) return <span key={i}>{p}</span>;
        gap += 1;
        const g = gap;
        const slot = `g-slot${p.long ? ' wide' : ''}`;
        if (onChange) return <span key={i} className={slot}><Field gap={p} value={values?.[g] ?? ''} onChange={(v) => onChange(g, v)} /></span>;
        const label = p.options ? p.options.join(' / ') : p.hint;
        const hint = label && <span className="g-verb">({label})</span>;
        const key = p.answers?.[0] ?? '';
        const given = values?.[g] || '—';
        if (!marks) return <span key={i} className={slot}><span className="g-filled">{values ? given : key}</span>{hint}</span>;
        return (
          <span key={i} className={`${slot}${marks[g] ? '' : ' bad'}`}>
            {marks[g] ? <span className="g-filled">{given}</span> : <><s className="g-wrong">{given}</s><span className="g-ans">{key}</span></>}
            {hint}
          </span>
        );
      })}
    </>
  );
}

function Field({ gap, value, onChange }: { gap: Gap; value: string; onChange: (value: string) => void }) {
  if (gap.options) {
    return (
      <>
        <span className="g-filled">{value || '___'}</span>
        <span className="t-opts">
          {gap.options.map((o) => (
            <button key={o} type="button" className={`t-opt${value === o ? ' on' : ''}`} onClick={() => onChange(o)}>{o}</button>
          ))}
        </span>
      </>
    );
  }
  const common = {
    value, autoCapitalize: 'off', autoComplete: 'off', autoCorrect: 'off', spellCheck: false,
    'aria-label': gap.hint || 'ответ',
  } as const;
  if (gap.long) return <textarea rows={2} placeholder="Ответ целиком" {...common} onChange={(e) => onChange(e.target.value)} />;
  return (
    <>
      <input {...common} onChange={(e) => onChange(e.target.value)} />
      {gap.hint && <span className="g-verb">({gap.hint})</span>}
    </>
  );
}
