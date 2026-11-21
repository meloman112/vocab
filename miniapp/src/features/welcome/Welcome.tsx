import { Button, Text, Title } from '@telegram-apps/telegram-ui';
import { useState } from 'react';

import './welcome.css';

const SEEN = 'welcome-seen';

const SLIDES = [
  {
    icon: '👋',
    title: 'Английский по 10 минут в день',
    text: 'Здесь грамматика по тетради Байрама и слова с повторением. Покажу, что где, — это четыре экрана.',
  },
  {
    icon: '📒',
    title: 'Грамматика',
    text: '134 упражнения из Work book: от Present Simple до Participle. Ошибся — объясним, в чём дело. Ответил верно — покажем правило и перевод предложения.',
  },
  {
    icon: '🧠',
    title: 'Слова',
    text: 'Карточки из словаря на 3000 слов: «помню» или «не помню». Слово возвращается, когда его пора повторить, — так оно и запоминается. В тренировках выбираешь перевод, пишешь слово сам, узнаёшь на слух.',
  },
  {
    icon: '👩‍🏫',
    title: 'Класс',
    text: 'Если учишься с учителем: его тесты и рейтинг группы. Без учителя тоже можно — есть общий рейтинг недели.',
  },
  {
    icon: '💡',
    title: 'Подсказки',
    text: 'Не знаешь слово — выдели или тапни его, появится перевод. В чат боту можно прислать любое слово: переведу и добавлю в карточки. Бот присылает разминку и напоминает повторить.',
  },
] as const;

export function welcomeSeen(): boolean {
  return localStorage.getItem(SEEN) !== null;
}

/** Знакомство при первом входе: что за разделы и зачем. Один раз на устройство. */
export function Welcome({ onDone }: { onDone: () => void }) {
  const [at, setAt] = useState(0);
  const slide = SLIDES[at]!;
  const last = at === SLIDES.length - 1;

  const done = () => {
    localStorage.setItem(SEEN, '1');
    onDone();
  };

  return (
    <div className="welcome" role="dialog" aria-label="Знакомство с приложением">
      <button type="button" className="welcome__skip" onClick={done}>Пропустить</button>
      <div className="welcome__body">
        <div className="welcome__icon">{slide.icon}</div>
        <Title level="2" weight="1">{slide.title}</Title>
        <Text className="welcome__text">{slide.text}</Text>
      </div>
      <div className="welcome__dots" aria-hidden>
        {SLIDES.map((s, i) => <i key={s.title} className={i === at ? 'on' : undefined} />)}
      </div>
      <Button className="welcome__go" size="l" stretched onClick={last ? done : () => setAt(at + 1)}>
        {last ? 'Начать' : 'Дальше'}
      </Button>
    </div>
  );
}
