import { Button, Caption, LargeTitle, Text } from '@telegram-apps/telegram-ui';
import { useEffect, useRef, useState } from 'react';

import type { QuizCard, Rating } from '../../../api/types';
import { celebrate } from '../../../lib/celebrate';
import { speak } from '../../../lib/speech';
import { shuffle } from '../../../lib/shuffle';
import { notify } from '../../../lib/telegram';
import { POS_HINTS, title } from '../../../lib/word';
import { ALMOST, RIGHT, WRONG } from '../check';
import { Feedback } from '../Feedback';
import type { Result } from '../useQuizSession';

/**
 * Сколько видна зелёная подсветка и салют верного ответа перед следующим
 * вопросом. 700 мс было мало: ответ мелькал, и верность не читалась.
 */
export const ADVANCE_MS = 1200;

interface Props {
  card: QuizCard;
  /** en-ru и listen: переводы; ru-en: слова. */
  direction: 'en-ru' | 'ru-en';
  listen?: boolean;
  onDone: (results: Result[]) => void;
}

export function Choice({ card, direction, listen = false, onDone }: Props) {
  const [picked, setPicked] = useState<string | null>(null);
  const [rating, setRating] = useState<Rating | null>(null);
  // В «На слух» слово можно подсмотреть — тогда это уже не проверка слуха.
  const [revealed, setRevealed] = useState(!listen);
  const timer = useRef<number>();

  const correct = direction === 'en-ru' ? card.translation : card.word;
  // Каждый показ — свои варианты на своих местах: иначе со второго раза
  // запоминается «второй сверху», а не слово. С сервера их бывает с запасом.
  const [options] = useState(() => {
    const all = direction === 'en-ru' ? card.choices_ru : card.choices_en;
    return shuffle([correct, ...shuffle(all.filter((o) => o !== correct)).slice(0, 3)]);
  });

  useEffect(() => {
    if (listen) speak(card.word);
    return () => window.clearTimeout(timer.current);
  }, [card.word, listen]);

  const choose = (option: string, button: HTMLElement) => {
    if (picked !== null) return;
    setPicked(option);
    if (option !== correct) {
      notify('error');
      setRating(WRONG);
      return;
    }
    notify('success');
    celebrate(button);
    const result = listen && revealed ? ALMOST : RIGHT;
    timer.current = window.setTimeout(() => onDone([{ card, rating: result }]), ADVANCE_MS);
  };

  return (
    <>
      <div className="prompt">
        {listen && (
          <Button size="l" mode="bezeled" onClick={() => speak(card.word)}>
            🔊 Ещё раз
          </Button>
        )}
        {revealed && (
          <LargeTitle weight="1" className="prompt__main">
            {direction === 'en-ru' ? title(card) : card.translation}
          </LargeTitle>
        )}
        {listen && !revealed && (
          <button type="button" className="link" onClick={() => setRevealed(true)}>
            Не слышно — показать слово
          </button>
        )}
        {direction === 'en-ru' && revealed && card.ipa && (
          <Caption className="hint">/{card.ipa}/</Caption>
        )}
        {direction === 'ru-en' && POS_HINTS[card.pos] && (
          <Caption className="hint">{POS_HINTS[card.pos]}</Caption>
        )}
      </div>

      <div className="options">
        {options.map((option) => (
          <button
            key={option}
            type="button"
            className={optionClass(option, picked, correct)}
            disabled={picked !== null}
            onClick={(e) => choose(option, e.currentTarget)}
          >
            <Text>
              {picked !== null && option === correct && '✅ '}
              {option}
            </Text>
          </button>
        ))}
      </div>

      {rating === WRONG && (
        <Feedback card={card} rating={WRONG} onNext={() => onDone([{ card, rating: WRONG }])} />
      )}
    </>
  );
}

export function optionClass(option: string, picked: string | null, correct: string): string {
  if (picked === null) return 'option';
  if (option === correct) return 'option option--right';
  if (option === picked) return 'option option--wrong';
  return 'option option--dim';
}
