import { Badge, Button, Caption, Cell, List, Section, Text, Title } from '@telegram-apps/telegram-ui';
import { useState } from 'react';

import { deadline } from '../tests/TestsScreen';
import { Welcome, welcomeSeen } from '../welcome/Welcome';
import type { Summary } from './useSummary';

interface Props {
  summary: Summary;
  onTest: (id: number) => void;
  onClass: () => void;
  onCards: () => void;
  onGrammar: () => void;
  /** Тетрадь сразу на первой теме — для первых шагов. */
  onFirstTopic: () => void;
  onLeaderboard: () => void;
  onAdmin: () => void;
  onAbout: () => void;
}

/** «Что делать сейчас»: одна кнопка на самое срочное и короткий список остального. */
export function TodayScreen({ summary, onTest, onClass, onCards, onGrammar, onFirstTopic, onLeaderboard, onAdmin, onAbout }: Props) {
  const { stats, me, tests, board, reports, error } = summary;
  const todo = tests?.filter((t) => !t.submitted_at && !t.closed) ?? [];
  const test = todo[0];
  const due = stats?.due_now ?? 0;
  const wrong = me?.grammar_wrong ?? 0;
  // Пока тесты и слова не пришли, кнопка не знает, что срочнее.
  const ready = error !== '' || (stats !== null && tests !== null);
  const isNew = stats?.best_streak === 0 && due === 0 && me?.grammar_done === 0 && !test;
  const [welcome, setWelcome] = useState(() => !welcomeSeen());

  const next = test
    ? { hint: `Тест «${test.title}» · ${deadline(test)}`, go: () => onTest(test.id) }
    : due > 0
      ? { hint: `Слова ждут повторения: ${due}`, go: onCards }
      : { hint: 'Тетрадь: следующее упражнение', go: onGrammar };

  return (
    <div className="screen screen--list">
      <header className="tab-head">
        <Title level="1" weight="1">Сегодня</Title>
        {stats && !isNew && (
          <Text className="hint">
            🔥 {stats.streak} дн. подряд{board?.me ? ` · ${board.me.xp} XP за неделю · ${board.me.place} место` : ''}
          </Text>
        )}
        {/* Новичку вместо одной кнопки — «Первые шаги» ниже. */}
        {!isNew && (
          <Button size="l" stretched loading={!ready} onClick={next.go}>
            Продолжить
          </Button>
        )}
        {ready && !isNew && <Caption className="hint tab-head__next">{next.hint}</Caption>}
        {error && <Caption className="error">Не всё загрузилось: {error}</Caption>}
      </header>

      {isNew && welcome && <Welcome onDone={() => setWelcome(false)} />}

      <List>
        {stats && me && <FirstSteps words={stats.total} grammar={me.grammar_done} streak={stats.best_streak}
          onCards={onCards} onGrammar={onFirstTopic} />}

        {(todo.length > 1 || (test && due > 0) || wrong > 0) && (
          <Section header="Ещё на сегодня">
            {todo.length > 1 && (
              <Cell before={<Icon>📝</Icon>} after={<Badge type="number" mode="critical">{todo.length}</Badge>} onClick={onClass}>
                Тесты от учителя
              </Cell>
            )}
            {test && due > 0 && (
              <Cell before={<Icon>🧠</Icon>} after={<Badge type="number">{due}</Badge>} onClick={onCards}>
                Повторить слова
              </Cell>
            )}
            {wrong > 0 && (
              <Cell before={<Icon>📒</Icon>} after={<Badge type="number" mode="critical">{wrong}</Badge>} onClick={onGrammar}>
                Ошибки в тетради
              </Cell>
            )}
          </Section>
        )}

        <Section>
          <Cell before={<Icon>🏆</Icon>} onClick={onLeaderboard}>
            Рейтинг недели
          </Cell>
          {reports !== null && (
            <Cell
              before={<Icon>🛠</Icon>}
              after={reports > 0 ? <Badge type="number" mode="critical">{reports}</Badge> : undefined}
              onClick={onAdmin}
            >
              Админка
            </Cell>
          )}
          <Cell before={<Icon>💬</Icon>} subtitle="Автор материалов, отзыв, идея" onClick={onAbout}>
            О приложении
          </Cell>
        </Section>
      </List>
    </div>
  );
}

interface StepsProps {
  words: number;
  grammar: number;
  streak: number;
  onCards: () => void;
  onGrammar: () => void;
}

/** Лёгкий старт: три шага, чтобы новичок сразу что-то сделал. Сделал все —
 * или давно занимается (серия от 3 дней) — список не нужен. */
function FirstSteps({ words, grammar, streak, onCards, onGrammar }: StepsProps) {
  const steps = [
    { done: words > 0, icon: '🧠', title: 'Первые 10 слов', subtitle: 'Карточки из словаря: помню или нет', go: onCards },
    { done: grammar > 0, icon: '📒', title: 'Первое упражнение', subtitle: 'Present Simple: правило и задания', go: onGrammar },
    { done: streak >= 2, icon: '🔥', title: 'Повторить завтра', subtitle: 'Бот напомнит — так слова и запоминаются', go: onCards },
  ];
  if (streak >= 3 || steps.every((s) => s.done)) return null;
  return (
    <Section header="Первые шаги">
      {steps.map((s) => (
        <Cell key={s.title} className={s.done ? 'first-step--done' : undefined} before={<Icon>{s.icon}</Icon>}
          subtitle={s.subtitle} multiline after={s.done ? <span className="first-step__check">✓</span> : undefined}
          onClick={s.done ? undefined : s.go}>
          {s.title}
        </Cell>
      ))}
    </Section>
  );
}

function Icon({ children }: { children: string }) {
  return <Text className="icon">{children}</Text>;
}
