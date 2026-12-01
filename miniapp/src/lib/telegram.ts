import { useEffect, useSyncExternalStore } from 'react';

/**
 * Тонкая типизированная обёртка над window.Telegram.WebApp.
 *
 * Пакет @telegram-apps/sdk сюда не берём: из всего SDK нужны initData,
 * haptic и тема, а официальный telegram-web-app.js уже подключён клиентом
 * и всегда соответствует версии приложения.
 */

type ImpactStyle = 'light' | 'medium' | 'heavy' | 'rigid' | 'soft';
type NotificationType = 'error' | 'success' | 'warning';

interface HapticFeedback {
  impactOccurred(style: ImpactStyle): void;
  notificationOccurred(type: NotificationType): void;
}

interface BackButton {
  show(): void;
  hide(): void;
  onClick(callback: () => void): void;
  offClick(callback: () => void): void;
}

interface CloudStorage {
  getKeys(callback: (error: string | null, keys?: string[]) => void): void;
  getItems(keys: string[], callback: (error: string | null, values?: Record<string, string>) => void): void;
  setItem(key: string, value: string, callback?: (error: string | null) => void): void;
}

interface TelegramWebApp {
  initData: string;
  BackButton: BackButton;
  colorScheme: 'light' | 'dark';
  platform: string;
  HapticFeedback: HapticFeedback;
  CloudStorage?: CloudStorage;
  initDataUnsafe?: { start_param?: string };
  ready(): void;
  expand(): void;
  requestFullscreen?(): void;
  isVersionAtLeast(version: string): boolean;
  openTelegramLink(url: string): void;
  disableVerticalSwipes?(): void;
  enableVerticalSwipes?(): void;
  onEvent(event: 'themeChanged', callback: () => void): void;
  offEvent(event: 'themeChanged', callback: () => void): void;
  setHeaderColor(color: string): void;
  setBackgroundColor(color: string): void;
  setBottomBarColor?(color: string): void;
}

declare global {
  interface Window {
    Telegram?: { WebApp: TelegramWebApp };
  }
}

const webApp = window.Telegram?.WebApp;

/** Пусто, когда страница открыта в обычном браузере, — API ответит 401. */
export const initData = webApp?.initData ?? '';

/**
 * API лежит каталогом выше мини-аппа: /app/ → /, /vocab/app/ → /vocab/.
 * Абсолютный путь от корня за общим шлюзом ушёл бы чужому сервису.
 */
const apiRoot = new URL('..', window.location.href);

export function apiUrl(path: string): string {
  return new URL(path.slice(1), apiRoot).toString();
}

type Scheme = 'light' | 'dark';

/** Цвет страницы в styles.css (--page): шапка и низ клиента сливаются с ней. */
const PAGE: Record<Scheme, string> = { light: '#f6f1e7', dark: '#0d1326' };

function scheme(): Scheme {
  return webApp?.colorScheme ?? 'light';
}

/** Своя палитра вместо цветов Telegram, светлая или тёмная — как тема клиента. */
function applyTheme(): void {
  document.body.dataset.theme = scheme();
  if (!webApp?.isVersionAtLeast('6.9')) return;
  webApp.setHeaderColor(PAGE[scheme()]);
  webApp.setBackgroundColor(PAGE[scheme()]);
  if (webApp.isVersionAtLeast('7.10')) webApp.setBottomBarColor?.(PAGE[scheme()]);
}

function onTheme(callback: () => void): () => void {
  webApp?.onEvent('themeChanged', callback);
  return () => webApp?.offEvent('themeChanged', callback);
}

/** Тема клиента сейчас: пользователь может переключить её, не закрывая мини-апп. */
export function useAppearance(): Scheme {
  return useSyncExternalStore(onTheme, scheme);
}

/** telegram-ui различает всего два оформления; всё, кроме Apple, — base. */
export const platform: 'base' | 'ios' =
  webApp?.platform === 'ios' || webApp?.platform === 'macos' ? 'ios' : 'base';

export function initTelegram(): void {
  applyTheme();
  onTheme(applyTheme);
  webApp?.ready();
  webApp?.expand();
  // На весь экран — только на телефоне: Telegram Desktop под Linux так окно
  // не разворачивает, а мигает заголовком и просвечивает соседними окнами.
  const phone = webApp?.platform === 'android' || webApp?.platform === 'ios';
  if (phone && webApp?.isVersionAtLeast('8.0')) webApp.requestFullscreen?.();
}

const query = new URLSearchParams(window.location.search);

// Кнопки в группах открывают мини-апп ссылкой ?startapp=: web_app там не работает.
// Параметр приходит как start_param: grammar, tests или test_<id>.
const startParam = webApp?.initDataUnsafe?.start_param ?? '';
const paramTest = startParam.match(/^test_(\d+)$/);

/** Экран, на который открыли мини-апп: кнопки бота добавляют ?screen=grammar. */
export const startScreen = query.get('screen') ?? (paramTest ? 'test' : startParam || null);

/** Тест из сообщения бота: ?screen=test&id=7. */
export const startTestId = Number(query.get('id') ?? paramTest?.[1]) || null;

/** Окно «Переслать» Telegram: учитель отправляет ссылку класса в чат. */
/** t.me-ссылка внутри Telegram; вне его (отладка в браузере) — новой вкладкой. */
export function openTelegram(url: string): void {
  if (webApp) return webApp.openTelegramLink(url);
  window.open(url, '_blank');
}

export function shareLink(url: string, text: string): void {
  const share = `https://t.me/share/url?url=${encodeURIComponent(url)}&text=${encodeURIComponent(text)}`;
  webApp?.openTelegramLink(share);
}

/**
 * Пока на экране упражнение с плитками, вертикальный свайп не должен
 * сворачивать мини-апп: иначе перетаскивание плитки закрывает приложение.
 */
export function useNoVerticalSwipes(active: boolean): void {
  useEffect(() => {
    if (!active || !webApp?.isVersionAtLeast('7.7')) return;
    webApp.disableVerticalSwipes?.();
    return () => webApp.enableVerticalSwipes?.();
  }, [active]);
}

/**
 * Прежняя тетрадь хранила прогресс в CloudStorage бота: ключи ex4, ex5…
 * Читаем их один раз, чтобы перенести в базу. Пусто — вне Telegram,
 * старый клиент или переносить нечего.
 */
export async function readLegacyProgress(): Promise<Record<string, unknown>> {
  const cloud = webApp?.isVersionAtLeast('6.9') ? webApp.CloudStorage : undefined;
  if (!cloud) return {};
  const keys = await withTimeout(new Promise<string[]>((ok, fail) =>
    cloud.getKeys((err, list) => (err ? fail(new Error(err)) : ok(list ?? []))),
  ));
  const exKeys = keys.filter((k) => /^ex\d+$/.test(k));
  if (!exKeys.length || keys.includes(IMPORTED_KEY)) return {};
  const values = await withTimeout(new Promise<Record<string, string>>((ok, fail) =>
    cloud.getItems(exKeys, (err, v) => (err ? fail(new Error(err)) : ok(v ?? {}))),
  ));
  const items: Record<string, unknown> = {};
  for (const raw of Object.values(values)) {
    try {
      Object.assign(items, JSON.parse(raw || '{}'));
    } catch {
      // Битое значение одного упражнения не должно мешать перенести остальные.
    }
  }
  return items;
}

const IMPORTED_KEY = 'imported';

/**
 * Клиент, который не умеет CloudStorage, просто не зовёт колбэк — и
 * тетрадь вечно крутила бы спиннер. Ждём ответа не дольше трёх секунд.
 */
function withTimeout<T>(promise: Promise<T>, ms = 3000): Promise<T> {
  return Promise.race([
    promise,
    new Promise<T>((_, fail) => setTimeout(() => fail(new Error('CloudStorage не ответил')), ms)),
  ]);
}

/**
 * Отметка «перенесено». Сами данные не стираются — это единственная копия
 * на случай, если перенос пошёл не так; отметка лишь не даёт слать их снова.
 */
export function markLegacyImported(): void {
  const cloud = webApp?.isVersionAtLeast('6.9') ? webApp.CloudStorage : undefined;
  cloud?.setItem(IMPORTED_KEY, new Date().toISOString());
}

export function impact(style: ImpactStyle): void {
  webApp?.HapticFeedback.impactOccurred(style);
}

export function notify(type: NotificationType): void {
  webApp?.HapticFeedback.notificationOccurred(type);
}

let backHandlers = 0;
const backListeners = new Set<() => void>();

function countBack(delta: number): void {
  backHandlers += delta;
  backListeners.forEach((listener) => listener());
}

function subscribeBack(listener: () => void): () => void {
  backListeners.add(listener);
  return () => backListeners.delete(listener);
}

/** Системная «Назад» в шапке Telegram. Без обработчика кнопка скрыта. */
export function useBackButton(onBack: (() => void) | null): void {
  useEffect(() => {
    if (!onBack) return;
    const button = webApp?.BackButton;
    countBack(1);
    button?.show();
    button?.onClick(onBack);
    return () => {
      button?.offClick(onBack);
      button?.hide();
      countBack(-1);
    };
  }, [onBack]);
}

/**
 * Есть ли сейчас «Назад». Её нет только на корне вкладки — там и живёт
 * панель вкладок; внутри упражнения, теста или карточек панель прячется.
 */
export function useHasBack(): boolean {
  return useSyncExternalStore(subscribeBack, () => backHandlers > 0);
}
