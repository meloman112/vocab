"""Весь SQL проекта. Наружу отдаёт asyncpg.Record — плоские строки без логики."""

import json
from datetime import timedelta
from typing import Any

import asyncpg

# Карточка = личное расписание + общее содержимое слова. Список колонок
# явный, чтобы select * не начал утекать в ответ API с новой колонкой.
CARD_SELECT = """
    select c.id, w.id as word_id, w.lemma as word, w.translation, w.ipa, w.pos, w.forms,
           w.irregular, w.examples, w.zipf, w.level, w.deck, w.topic, w.contrast,
           (select count(*) from cards l where l.word_id = w.id) as learners,
           exists (select 1 from words o where o.lemma = w.lemma and o.id <> w.id) as homonym,
           c.state, c.step, c.stability, c.difficulty, c.due, c.last_review, c.note,
           (select count(*) from reviews r where r.card_id = c.id and r.rating = 1) as lapses
    from cards c join words w on w.id = c.word_id
"""

# Неправильные глаголы — набор без поля deck: у слова один набор, а 134
# из них уже в «B1 3000 words». Поэтому набор задан условием, а не меткой.
IRREGULAR_DECK = "Неправильные глаголы"
IRREGULAR_VERB = "w.irregular and w.pos = 'verb' and w.forms like '% · % · %'"

WORD_COLUMNS = "id, lemma, translation, ipa, pos, forms, irregular, examples, zipf, level, banned, contrast"

# 10 очков за каждое повторение, как в Duolingo — за урок.
XP_PER_REVIEW = 10

# «Сегодня» у каждого своё: пояс пользователя, а пока мини-апп его не
# прислал — общий. $1 — пользователь, $2 — общий пояс.
USER_TZ = "(select coalesce(tz, $2) from users where id = $1)"

# Серия после сегодняшнего повторения: сегодня уже было — та же, вчера
# было — +1, иначе начинается заново. $2 — общий часовой пояс.
NEW_STREAK = """
    case when last_day = (now() at time zone coalesce(tz, $2))::date then streak
         when last_day = (now() at time zone coalesce(tz, $2))::date - 1 then streak + 1
         else 1 end
"""

# Показываемая серия: пропущенный день обнуляет её сразу, не дожидаясь
# следующего повторения, которое обнулит её в базе.
LIVE_STREAK = """
    case when u.last_day >= (now() at time zone coalesce(u.tz, $1))::date - 1 then u.streak else 0 end
"""

# Заблокированное слово пропадает из всех личных очередей и счётчиков.
USER_CARDS = "cards c join words w on w.id = c.word_id where c.user_id = $1 and not w.banned"


def normalize_word(word: str) -> str:
    """Схлопывает пробелы и регистр: «Resilient» и «resilient» — одно слово."""
    return " ".join(word.split()).lower()


async def init_connection(conn: asyncpg.Connection) -> None:
    # Без кодека asyncpg отдаёт jsonb строкой, и examples уехали бы
    # в ответ API экранированным текстом.
    await conn.set_type_codec(
        "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
    )


async def ensure_user(
    conn: asyncpg.Connection, tg_id: int, name: str | None, tz: str | None = None
) -> int:
    # do update вместо do nothing: do nothing ничего не возвращает,
    # и на существующем пользователе пришлось бы делать второй запрос.
    # Имя и пояс знает только мини-апп; запрос от бота (None) их не стирает.
    return await conn.fetchval(
        "insert into users (tg_id, name, tz) values ($1, $2, $3)"
        " on conflict (tg_id) do update set name = coalesce(excluded.name, users.name),"
        " tz = coalesce(excluded.tz, users.tz)"
        " returning id",
        tg_id,
        name,
        tz,
    )


async def spend_llm(conn: asyncpg.Connection, user_id: int, tz: str) -> int:
    """Учитывает запрос к ИИ и возвращает, сколько их сегодня с этим."""
    return await conn.fetchval(
        "update users set"
        " llm_used = case when llm_day = (now() at time zone coalesce(tz, $2))::date"
        "                 then llm_used + 1 else 1 end,"
        " llm_day = (now() at time zone coalesce(tz, $2))::date"
        " where id = $1 returning llm_used",
        user_id,
        tz,
    )


async def get_word(conn: asyncpg.Connection, lemma: str) -> asyncpg.Record | None:
    """Основное значение леммы: то, что попало в словарь первым."""
    senses = await get_senses(conn, lemma)
    return senses[0] if senses else None


async def get_senses(conn: asyncpg.Connection, lemma: str) -> list[asyncpg.Record]:
    """Все части речи леммы: book — noun «книга» и verb «бронировать».
    Порядок по id: основное значение первым."""
    return await conn.fetch(
        f"select {WORD_COLUMNS} from words where lemma = $1 order by id", lemma
    )


async def save_word(
    conn: asyncpg.Connection, lemma: str, zipf: float, fields: dict[str, Any]
) -> asyncpg.Record:
    # do update: двое прислали одно новое слово одновременно — оба ответа
    # модели годятся, побеждает последний, а ошибки ни у кого нет.
    return await conn.fetchrow(
        f"insert into words (lemma, zipf, translation, ipa, pos, forms, irregular, examples, level)"
        f" values ($1, $2, $3, $4, $5, $6, $7, $8, $9)"
        f" on conflict (lemma, pos) do update set"
        f"  translation = excluded.translation, ipa = excluded.ipa,"
        f"  forms = excluded.forms, irregular = excluded.irregular,"
        f"  examples = excluded.examples, level = excluded.level"
        f" returning {WORD_COLUMNS}",
        lemma,
        zipf,
        fields["translation"],
        fields["ipa"],
        fields["pos"],
        fields["forms"],
        fields["irregular"],
        fields["examples"],
        fields["level"],
    )


async def top_words(
    conn: asyncpg.Connection, user_id: int, limit: int
) -> list[asyncpg.Record]:
    """Рейтинг общего словаря — тот же порядок, что у выдачи новых слов."""
    return await conn.fetch(
        """
        select w.lemma as word, w.translation, w.zipf, w.level,
               count(c.id) as learners,
               bool_or(c.user_id = $1) is true as mine
        from words w left join cards c on c.word_id = w.id
        where not w.banned
        group by w.id
        order by learners desc, w.zipf desc, w.id
        limit $2
        """,
        user_id,
        limit,
    )


async def words_without_zipf(conn: asyncpg.Connection) -> list[str]:
    # Фразы без оценки здесь не исправить — их частоту знает только модель.
    rows = await conn.fetch(
        "select distinct lemma from words where zipf = 0 and lemma not like '% %'"
    )
    return [r["lemma"] for r in rows]


async def set_zipf(conn: asyncpg.Connection, lemma: str, zipf: float) -> None:
    await conn.execute("update words set zipf = $2 where lemma = $1", lemma, zipf)


async def ban_word(conn: asyncpg.Connection, lemma: str) -> bool:
    # Все части речи леммы разом: у book их может быть две, и тогда тег
    # «UPDATE 2» — тоже успех.
    tag = await conn.execute("update words set banned = true where lemma = $1", lemma)
    await conn.execute(
        "update reports set resolved_at = now() where resolved_at is null"
        " and word_id in (select id from words where lemma = $1)",
        lemma,
    )
    return tag != "UPDATE 0"


async def learners(conn: asyncpg.Connection, word_id: int) -> int:
    return await conn.fetchval("select count(*) from cards where word_id = $1", word_id)


async def add_card(conn: asyncpg.Connection, user_id: int, word_id: int) -> bool:
    """Заводит карточку. False — слово у пользователя уже было."""
    card_id = await conn.fetchval(
        "insert into cards (user_id, word_id) values ($1, $2)"
        " on conflict (user_id, word_id) do nothing returning id",
        user_id,
        word_id,
    )
    return card_id is not None


async def has_card(conn: asyncpg.Connection, user_id: int, word_id: int) -> bool:
    return await conn.fetchval(
        "select exists(select 1 from cards where user_id = $1 and word_id = $2)",
        user_id,
        word_id,
    )


async def word_exists(conn: asyncpg.Connection, word_id: int) -> bool:
    return await conn.fetchval(
        "select exists(select 1 from words where id = $1 and not banned)", word_id
    )


async def discover(
    conn: asyncpg.Connection, user_id: int, limit: int, deck: str | None = None
) -> list[asyncpg.Record]:
    """Берёт из общего словаря слова, которых у пользователя нет, и сразу
    заводит на них карточки: сначала наборы учителя в порядке файла
    (B1 3000 words, потом глаголы с предлогами), затем знаменательные,
    среди них — уровень A1 раньше A2, внутри уровня — те, что учат больше
    людей, потом самые частые в языке.

    Пока пользователей мало, популярность у всех одинаковая и порядок
    фактически задаёт частота. С deck — только из этого набора.
    """
    ids = await conn.fetch(
        f"""
        insert into cards (user_id, word_id)
        select $1, w.id from words w
        where not w.banned
          and not exists (select 1 from cards c where c.user_id = $1 and c.word_id = w.id)
          and ($3::text is null or w.deck = $3 or ($3 = $4 and {IRREGULAR_VERB}))
        -- Неправильные глаголы — по частоте: be, have, do раньше forsake.
        -- Служебные слова в конец: the, of, you знает любой начинающий, и
        -- первая же выдача из них отбила бы желание продолжать.
        order by case when $3 = $4 then w.zipf end desc nulls last,
                 w.deck_order nulls last,
                 w.pos in ('determiner', 'preposition', 'pronoun', 'conjunction',
                           'modal', 'interjection', 'numeral', 'article', 'particle'),
                 w.level nulls last,
                 (select count(*) from cards c where c.word_id = w.id) desc,
                 w.zipf desc, w.id
        limit $2
        on conflict do nothing
        returning id
        """,
        user_id,
        limit,
        deck,
        IRREGULAR_DECK,
    )
    # array_position сохраняет порядок выборки выше: популярные слова первыми.
    return await conn.fetch(
        f"{CARD_SELECT} where c.id = any($1::bigint[]) order by array_position($1::bigint[], c.id)",
        [r["id"] for r in ids],
    )


async def new_today(conn: asyncpg.Connection, user_id: int, tz: str) -> int:
    """Сколько слов сегодня пришло в карточки: и своих, и из словаря."""
    return await conn.fetchval(
        "select count(*) from cards where user_id = $1"
        f" and (created_at at time zone {USER_TZ})::date = (now() at time zone {USER_TZ})::date",
        user_id, tz,
    )


async def set_note(conn: asyncpg.Connection, user_id: int, card_id: int, note: str | None) -> bool:
    result = await conn.execute(
        "update cards set note = $3 where id = $1 and user_id = $2", card_id, user_id, note
    )
    return result != "UPDATE 0"


async def get_card(
    conn: asyncpg.Connection, user_id: int, card_id: int
) -> asyncpg.Record | None:
    # user_id в условии, а не только в проверке после выборки: иначе чужая
    # карточка утекала бы уже самим фактом ответа 200.
    return await conn.fetchrow(
        f"{CARD_SELECT} where c.id = $1 and c.user_id = $2", card_id, user_id
    )


async def queue(
    conn: asyncpg.Connection, user_id: int, limit: int
) -> list[asyncpg.Record]:
    return await conn.fetch(
        f"{CARD_SELECT} where c.user_id = $1 and not w.banned and c.known_at is null"
        f" and c.due <= now() order by c.due limit $2",
        user_id,
        limit,
    )


async def apply_review(
    conn: asyncpg.Connection,
    user_id: int,
    card_id: int,
    rating: int,
    mode: str | None,
    fsrs: dict[str, Any],
    tz: str,
) -> None:
    """Пишет оценку и новое расписание одной транзакцией.

    Порядок важен: без транзакции падение между UPDATE и INSERT дало бы
    сдвинутое расписание без записи в истории, и Optimizer позже обучался
    бы на неполных данных.
    """
    async with conn.transaction():
        await conn.execute(
            "update cards set state = $2, step = $3, stability = $4,"
            " difficulty = $5, due = $6, last_review = $7 where id = $1",
            card_id,
            fsrs["state"],
            fsrs["step"],
            fsrs["stability"],
            fsrs["difficulty"],
            fsrs["due"],
            fsrs["last_review"],
        )
        await conn.execute(
            "insert into reviews (card_id, rating, mode) values ($1, $2, $3)", card_id, rating, mode
        )
        await touch_streak(conn, user_id, tz)


async def set_known(conn: asyncpg.Connection, user_id: int, card_id: int, known: bool) -> bool:
    """Ставит или снимает «знаю». False — карточки нет или она чужая."""
    result = await conn.execute(
        "update cards set known_at = case when $3 then now() end"
        " where id = $1 and user_id = $2",
        card_id,
        user_id,
        known,
    )
    return result != "UPDATE 0"


async def touch_streak(conn: asyncpg.Connection, user_id: int, tz: str) -> None:
    """Сегодня было занятие: повторение слова или задание тетради."""
    await conn.execute(
        f"update users set streak = {NEW_STREAK},"
        f" best_streak = greatest(best_streak, {NEW_STREAK}),"
        f" last_day = (now() at time zone coalesce(tz, $2))::date"
        f" where id = $1",
        user_id,
        tz,
    )


async def stats(conn: asyncpg.Connection, user_id: int, tz: str) -> asyncpg.Record:
    """Сводка одним запросом.

    «Выучено» — карточки в состоянии Review (state = 2): из обучения они
    вышли, шаги пройдены. Плюс отмеченные «знаю»: их не повторяют вовсе. Порог по stability сюда не годится — он зависит
    от параметров FSRS и менялся бы при их дообучении.
    """
    return await conn.fetchrow(
        f"""
        select
          count(*)                                   as total,
          count(*) filter (where c.state = 2 or c.known_at is not null) as learned,
          count(*) filter (where c.known_at is null and c.due <= now()) as due_now,
          count(*) filter (
            where c.known_at is null
              and c.due < (date_trunc('day', now() at time zone {USER_TZ}) + interval '1 day')
                          at time zone {USER_TZ}
          )                                          as due_today
        from {USER_CARDS}
        """,
        user_id,
        tz,
    )


LEARNED = "count(c.id) filter (where c.state = 2 or c.known_at is not null)"


async def deck_progress(conn: asyncpg.Connection, user_id: int) -> list[asyncpg.Record]:
    """Сколько слов каждого набора выучено: Review или «знаю», как в stats."""
    return await conn.fetch(
        f"""
        select deck, total, learned from (
          select w.deck, count(*) as total, {LEARNED} as learned, min(w.deck_order) as position
          from words w
          left join cards c on c.word_id = w.id and c.user_id = $1
          where w.deck is not null and not w.banned
          group by w.deck
          union all
          select $2::text, count(*), {LEARNED}, null
          from words w
          left join cards c on c.word_id = w.id and c.user_id = $1
          where {IRREGULAR_VERB} and not w.banned
        ) decks
        order by position nulls last
        """,
        user_id,
        IRREGULAR_DECK,
    )


async def forecast(
    conn: asyncpg.Connection, user_id: int, tz: str, days: int
) -> list[asyncpg.Record]:
    """Сколько карточек придёт на повторение в каждый из следующих days дней.

    generate_series, а не группировка по факту: дни без повторений обязаны
    попасть в ответ нулями, иначе график на фронте съедет.
    """
    return await conn.fetch(
        f"""
        with days as (
          select generate_series(
            date_trunc('day', now() at time zone {USER_TZ}),
            date_trunc('day', now() at time zone {USER_TZ}) + make_interval(days => $3 - 1),
            interval '1 day'
          )::date as day
        ),
        due as (
          select (c.due at time zone {USER_TZ})::date as day from {USER_CARDS} and c.known_at is null
        )
        select days.day, count(due.day) as count
        from days left join due on due.day = days.day
        group by days.day
        order by days.day
        """,
        user_id,
        tz,
        days,
    )


async def streak(conn: asyncpg.Connection, user_id: int, tz: str) -> asyncpg.Record:
    return await conn.fetchrow(
        f"select {LIVE_STREAK} as streak, u.best_streak from users u where u.id = $2",
        tz,
        user_id,
    )


async def in_class(conn: asyncpg.Connection, user_id: int) -> bool:
    """Состоит в классе или ведёт его: есть с кем соревноваться в рейтинге класса."""
    return await conn.fetchval(
        "select exists (select 1 from classes where teacher_id = $1)"
        " or exists (select 1 from class_members where user_id = $1)",
        user_id,
    )


async def leaderboard(
    conn: asyncpg.Connection, tz: str, classmate_of: int | None = None
) -> list[asyncpg.Record]:
    """XP за текущую неделю с понедельника — у всех, кто на ней занимался.
    classmate_of — только он сам, его одноклассники и учителя его классов.

    Неделя, а не всё время: иначе первые пользователи навсегда заняли бы
    верх, и новичку не за что было бы бороться. Граница недели общая для
    всех — по общему поясу, а серия у каждого по своему.
    """
    # Решённое задание тетради стоит столько же, сколько повторение слова:
    # иначе ученики, которые только делают грамматику, в рейтинг не попали бы.
    return await conn.fetch(
        f"""
        with week as (select date_trunc('week', now() at time zone $1) at time zone $1 as start),
        activity as (
          select c.user_id from reviews r join cards c on c.id = r.card_id, week
          where r.reviewed_at >= week.start
          union all
          select g.user_id from grammar_results g, week where g.updated_at >= week.start
        ),
        mine as (
          select c.id, c.teacher_id from classes c
          where c.teacher_id = $2 or exists (
            select 1 from class_members m where m.class_id = c.id and m.user_id = $2)
        ),
        peers as (
          select teacher_id as user_id from mine
          union select m.user_id from class_members m join mine on mine.id = m.class_id
          union select $2
        )
        select u.id as user_id, coalesce(u.name, 'Без имени') as name,
               count(*) * {XP_PER_REVIEW} as xp,
               {LIVE_STREAK} as streak,
               rank() over (order by count(*) desc) as place
        from activity a
        join users u on u.id = a.user_id
        where $2::bigint is null or u.id in (select user_id from peers)
        group by u.id
        order by place, u.id
        """,
        tz,
        classmate_of,
    )


async def reminder_targets(conn: asyncpg.Connection, tz: str) -> list[asyncpg.Record]:
    """Кому может понадобиться напоминание: у кого есть слова и кто сегодня
    ещё не занимался. Что именно сказать (или промолчать), решает бот.

    gap — сколько дней назад было последнее повторение; null — не было ни разу.
    tz — пояс пользователя: по нему API решает, чей сейчас час напоминания.
    """
    return await conn.fetch(
        """
        select u.tg_id, u.streak, coalesce(u.tz, $1) as tz,
               (now() at time zone coalesce(u.tz, $1))::date - u.last_day as gap,
               count(c.id) filter (
                 where c.due <= now() and not w.banned and c.known_at is null
               ) as due
        from users u
        join cards c on c.user_id = u.id
        join words w on w.id = c.word_id
        where u.last_day is null or u.last_day < (now() at time zone coalesce(u.tz, $1))::date
        group by u.id
        """,
        tz,
    )


async def word_of_day_users(conn: asyncpg.Connection, tz: str) -> list[asyncpg.Record]:
    """Кому слово дня: решал тетрадь и не выключил рассылку. items — решённые задания."""
    return await conn.fetch(
        "select u.id as user_id, u.tg_id, coalesce(u.tz, $1) as tz, array_agg(r.item) as items"
        " from users u join grammar_results r on r.user_id = u.id"
        " where u.word_of_day group by u.id",
        tz,
    )


async def word_to_learn(conn: asyncpg.Connection, user_id: int, lemmas: list[str]) -> asyncpg.Record | None:
    """Самое редкое из слов предложения, которого у человека ещё нет. Частые
    (the, is) и совсем редкие (имена, мусор) не подходят."""
    return await conn.fetchrow(
        "select w.id, w.lemma, w.translation, w.ipa from words w"
        " where w.lemma = any($2) and not w.banned and w.zipf between 2.5 and 5.5"
        "  and not exists (select 1 from cards c where c.user_id = $1 and c.word_id = w.id)"
        " order by w.zipf limit 1",
        user_id, lemmas,
    )


async def stop_word_of_day(conn: asyncpg.Connection, tg_id: int) -> None:
    await conn.execute("update users set word_of_day = false where tg_id = $1", tg_id)


async def warmup_targets(conn: asyncpg.Connection, tz: str) -> list[asyncpg.Record]:
    """У кого есть слова, которые пора повторить, — им разминка в чате."""
    return await conn.fetch(
        """
        select u.tg_id, coalesce(u.tz, $1) as tz, count(*) as due
        from users u
        join cards c on c.user_id = u.id
        join words w on w.id = c.word_id
        where c.due <= now() and not w.banned and c.known_at is null
        group by u.id
        """,
        tz,
    )


async def drill_verbs(conn: asyncpg.Connection, user_id: int, limit: int) -> list[asyncpg.Record]:
    """Глаголы для тренировки форм: сначала те, что ученик учит, свежие первыми,
    потом самые частые в языке — чтобы тренировка была и у новичка без карточек.
    Фразовые («go on») не берём: движок строит формы одного слова."""
    return await conn.fetch(
        """
        select w.lemma, w.irregular from words w
        left join cards c on c.word_id = w.id and c.user_id = $1
        where w.pos = 'verb' and not w.banned and w.lemma !~ '[^a-z]'
        order by c.id is null, c.last_review desc nulls last, w.zipf desc
        limit $2
        """,
        user_id, limit,
    )


async def learning_words(conn: asyncpg.Connection, user_id: int, limit: int) -> list[str]:
    """Случайные слова, которые ученик сейчас учит: их вплетают в рассказ для перевода."""
    rows = await conn.fetch(
        """
        select w.lemma from cards c join words w on w.id = c.word_id
        where c.user_id = $1 and c.known_at is null and not w.banned
        order by random() limit $2
        """,
        user_id, limit,
    )
    return [r["lemma"] for r in rows]


async def frequent_verbs(conn: asyncpg.Connection, limit: int) -> list[asyncpg.Record]:
    """Случайные из 80 самых частых неправильных глаголов: go и take, а не forsake."""
    return await conn.fetch(
        f"""
        select word, forms from (
          select w.lemma as word, w.forms from words w
          where not w.banned and {IRREGULAR_VERB}
          order by w.zipf desc limit 80
        ) top order by random() limit $1
        """,
        limit,
    )


async def verbs_best(conn: asyncpg.Connection, user_id: int, score: int | None = None) -> int:
    """Рекорд игры; со score — сначала обновить, если побит."""
    if score is None:
        return await conn.fetchval("select verbs_best from users where id = $1", user_id)
    return await conn.fetchval(
        "update users set verbs_best = greatest(verbs_best, $2) where id = $1 returning verbs_best",
        user_id, score,
    )


async def search(
    conn: asyncpg.Connection, user_id: int, query: str, limit: int
) -> list[asyncpg.Record]:
    return await conn.fetch(
        f"select c.id, w.lemma as word, w.translation, c.due from {USER_CARDS}"
        f" and w.lemma like $2 order by w.lemma limit $3",
        user_id,
        f"%{normalize_word(query)}%",
        limit,
    )


async def weak_cards(
    conn: asyncpg.Connection, user_id: int, limit: int
) -> list[asyncpg.Record]:
    """Карточки с наибольшим числом провалов (rating = 1, Again)."""
    return await conn.fetch(
        "select c.id, w.lemma as word, w.translation, w.examples, count(*) as lapses"
        " from cards c"
        " join words w on w.id = c.word_id"
        " join reviews r on r.card_id = c.id and r.rating = 1"
        " where c.user_id = $1 and not w.banned"
        " group by c.id, w.lemma, w.translation, w.examples"
        " order by lapses desc, w.lemma limit $2",
        user_id,
        limit,
    )


# Для тестов годятся только слова, которые уже видели: угадывать перевод
# слова, которого не знаешь, — не проверка, а лотерея. Исключение —
# неправильные глаголы: формы учат таблицей, их можно спрашивать сразу.
QUIZ_FILTERS = {
    "any": "c.last_review is not null",
    "irregular": IRREGULAR_VERB,
}


async def quiz_cards(
    conn: asyncpg.Connection, user_id: int, mode: str, limit: int
) -> list[asyncpg.Record]:
    """Сначала то, что пора повторять, потом то, что подойдёт раньше всего:
    тест засчитывается как повторение, и раньше срока FSRS это учитывает."""
    return await conn.fetch(
        f"{CARD_SELECT} where c.user_id = $1 and not w.banned and c.known_at is null"
        f" and {QUIZ_FILTERS[mode]} order by c.due limit $2",
        user_id,
        limit,
    )


async def learn_cards(
    conn: asyncpg.Connection, user_id: int, limit: int, new: int
) -> list[asyncpg.Record]:
    """Тренировка: пора повторить — вперемешку, но с местом под new ещё не
    виденных. Когда должников больше, чем мест, по порядку срока выходили бы
    одни и те же слова, добавленные пачкой, а до новых очередь не доходила.
    Не хватило — добираются те, что подойдут раньше всего."""
    base = f"{CARD_SELECT} where c.user_id = $1 and not w.banned and c.known_at is null"
    due = await conn.fetch(
        f"{base} and c.last_review is not null and c.due <= now() order by random() limit $2",
        user_id, max(0, limit - new),
    )
    fresh = await conn.fetch(
        f"{base} and c.last_review is null order by random() limit $2", user_id, limit - len(due),
    )
    soon = await conn.fetch(
        f"{base} and c.last_review is not null and c.due > now() order by c.due limit $2",
        user_id, limit - len(due) - len(fresh),
    )
    return [*due, *fresh, *soon]


async def distractors(conn: asyncpg.Connection, limit: int) -> list[asyncpg.Record]:
    """Случайные слова общего словаря — неправильные варианты ответа. Свои
    слова не исключаются: путать знакомые между собой — лучшая проверка,
    а сам ответ quiz.choices отсеивает."""
    return await conn.fetch(
        "select lemma, translation, pos from words where not banned order by random() limit $1",
        limit,
    )


async def report(
    conn: asyncpg.Connection, user_id: int, word_id: int, reason: str, comment: str | None
) -> bool:
    """Жалоба на слово. False — такого слова нет."""
    if not await conn.fetchval("select exists (select 1 from words where id = $1)", word_id):
        return False
    await conn.execute(
        "insert into reports (word_id, user_id, reason, comment) values ($1, $2, $3, $4)"
        " on conflict (word_id, user_id) where resolved_at is null"
        " do update set reason = excluded.reason, comment = excluded.comment,"
        "  created_at = now()",
        word_id,
        user_id,
        reason,
        comment,
    )
    return True


async def add_feedback(
    conn: asyncpg.Connection, user_id: int, kind: str, text: str, item: str | None
) -> int:
    return await conn.fetchval(
        "insert into feedback (user_id, kind, text, item) values ($1, $2, $3, $4) returning id",
        user_id, kind, text, item,
    )


async def set_feedback_draft(conn: asyncpg.Connection, feedback_id: int, draft: str) -> None:
    await conn.execute("update feedback set draft = $2 where id = $1", feedback_id, draft)


async def open_feedback(conn: asyncpg.Connection, feedback_id: int) -> asyncpg.Record | None:
    """Неотвеченное сообщение с адресатом ответа. None — нет такого или уже закрыто."""
    return await conn.fetchrow(
        "select f.text, f.draft, u.tg_id from feedback f join users u on u.id = f.user_id"
        " where f.id = $1 and f.status = 'new'",
        feedback_id,
    )


async def close_feedback(
    conn: asyncpg.Connection, feedback_id: int, status: str, answer: str | None
) -> None:
    await conn.execute(
        "update feedback set status = $2, answer = $3, closed_at = now() where id = $1",
        feedback_id, status, answer,
    )


async def open_reports(conn: asyncpg.Connection) -> list[asyncpg.Record]:
    """Слова с открытыми жалобами: самые обсуждаемые первыми."""
    return await conn.fetch(
        f"""
        select {", ".join("w." + c for c in WORD_COLUMNS.split(", "))},
               count(*) as reports,
               array_agg(distinct r.reason) as reasons,
               array_remove(array_agg(r.comment order by r.created_at desc), null) as comments,
               max(r.created_at) as last_at
        from reports r join words w on w.id = r.word_id
        where r.resolved_at is null
        group by w.id
        order by reports desc, last_at desc
        """
    )


async def resolve_reports(conn: asyncpg.Connection, word_id: int) -> None:
    await conn.execute(
        "update reports set resolved_at = now() where word_id = $1 and resolved_at is null",
        word_id,
    )


async def admin_words(conn: asyncpg.Connection, query: str, limit: int) -> list[asyncpg.Record]:
    """Поиск по всему словарю, вместе с заблокированными. Совпадение
    с начала слова выше, чем в середине."""
    return await conn.fetch(
        f"select {WORD_COLUMNS} from words where lemma like $1"
        f" order by lemma not like $2, lemma, id limit $3",
        f"%{query}%",
        f"{query}%",
        limit,
    )


async def update_word(
    conn: asyncpg.Connection, word_id: int, fields: dict[str, Any]
) -> asyncpg.Record | None:
    """Правка слова админом. Любое решение по слову закрывает жалобы на него:
    и исправление, и блокировка — это ответ на них."""
    async with conn.transaction():
        row = await conn.fetchrow(
            f"update words set translation = $2, ipa = $3, forms = $4, irregular = $5,"
            f" examples = $6, level = $7, banned = $8 where id = $1"
            f" returning {WORD_COLUMNS}",
            word_id,
            fields["translation"],
            fields["ipa"],
            fields["forms"],
            fields["irregular"],
            fields["examples"],
            fields["level"],
            fields["banned"],
        )
        if row is not None:
            await resolve_reports(conn, word_id)
    return row


async def admin_summary(conn: asyncpg.Connection) -> asyncpg.Record:
    return await conn.fetchrow(
        """
        select
          (select count(*) from users)                                  as users,
          (select count(distinct c.user_id) from reviews r join cards c on c.id = r.card_id
            where r.reviewed_at > now() - interval '7 days')            as active_week,
          (select count(*) from words where not banned)                 as words,
          (select count(*) from words where banned)                     as banned,
          (select count(distinct word_id) from reports where resolved_at is null) as open_reports
        """
    )


# --- тетрадь ------------------------------------------------------------------


async def grammar_results(conn: asyncpg.Connection, user_id: int) -> list[asyncpg.Record]:
    return await conn.fetch(
        "select item, clean, was_wrong, answers from grammar_results where user_id = $1",
        user_id,
    )


async def grammar_accepted(conn: asyncpg.Connection, user_id: int) -> list[asyncpg.Record]:
    """Засчитанные ответы: движок мини-аппа принимает их наравне с ключом.
    Общие — всем, ответы учителя — ему самому и ученикам его классов."""
    return await conn.fetch(
        """
        select distinct item, slot, answer from grammar_accepted
        where teacher_id is null or teacher_id = $1 or teacher_id in (
          select c.teacher_id from class_members m join classes c on c.id = m.class_id
          where m.user_id = $1
        )
        """,
        user_id,
    )


# Ключ строки — уникальный индекс из миграции 016, а не primary key.
ACCEPTED_TWICE = "on conflict (item, slot, answer, coalesce(teacher_id, 0)) do nothing"


async def accept_answer(
    conn: asyncpg.Connection, item: str, slot: int, answer: str, student_id: int | None
) -> None:
    """Ответ засчитал ИИ: added_by пуст, учитель отличит его от своих.
    student_id пуст — ответ общий; иначе он виден ученику и классам его учителей."""
    await conn.execute(
        f"""
        insert into grammar_accepted (item, slot, answer, teacher_id)
        select $1, $2, $3, scope from (
          select $4::bigint as scope
          union
          select c.teacher_id from class_members m join classes c on c.id = m.class_id
          where m.user_id = $4
        ) scopes
        {ACCEPTED_TWICE}
        """,
        item, slot, answer, student_id,
    )


async def save_grammar_attempt(
    conn: asyncpg.Connection,
    user_id: int,
    item: str,
    clean: bool,
    answers: list[str],
    mistakes: list[tuple[int, str, str]],
    tz: str,
) -> None:
    """Итог задания, его ошибки и серия — одной транзакцией: ошибки без
    итога учитель увидел бы у задания, которого ученик будто не решал."""
    async with conn.transaction():
        await conn.execute(
            """
            insert into grammar_results (user_id, item, clean, was_wrong, answers)
            values ($1, $2, $3, not $3, $4)
            on conflict (user_id, item) do update set
              clean = excluded.clean,
              was_wrong = grammar_results.was_wrong or excluded.was_wrong,
              answers = excluded.answers,
              updated_at = now()
            """,
            user_id, item, clean, answers,
        )
        if mistakes:
            await conn.executemany(
                "insert into grammar_mistakes (user_id, item, slot, answer, why)"
                " values ($1, $2, $3, $4, $5)",
                [(user_id, item, slot, answer, why) for slot, answer, why in mistakes],
            )
        await touch_streak(conn, user_id, tz)


async def first_wrong_attempts(
    conn: asyncpg.Connection, user_id: int, items: list[str]
) -> list[asyncpg.Record]:
    """Первая незасчитанная ошибка на каждый пропуск: по ней учитель видит,
    где ученик споткнулся, даже если потом он ответил верно."""
    return await conn.fetch(
        "select distinct on (item, slot) item, slot, answer, why from grammar_mistakes"
        " where user_id = $1 and item = any($2) and accepted_by is null"
        " order by item, slot, created_at, id",
        user_id, items,
    )


async def import_grammar(
    conn: asyncpg.Connection, user_id: int, rows: list[tuple[str, bool, bool, list[str]]]
) -> int:
    """Перенос из CloudStorage. Уже решённое в базе не перетирается:
    база новее любого локального хранилища."""
    if not rows:
        return 0
    # Ответы идут JSON-строками: список списков asyncpg передал бы как
    # двумерный массив, и unnest разложил бы его не по заданиям.
    result = await conn.fetch(
        """
        insert into grammar_results (user_id, item, clean, was_wrong, answers)
        select $1, r.item, r.clean, r.was_wrong, r.answers::jsonb
        from unnest($2::text[], $3::bool[], $4::bool[], $5::text[])
             as r(item, clean, was_wrong, answers)
        on conflict (user_id, item) do nothing
        returning item
        """,
        user_id,
        [r[0] for r in rows],
        [r[1] for r in rows],
        [r[2] for r in rows],
        [json.dumps(r[3], ensure_ascii=False) for r in rows],
    )
    return len(result)


async def is_teacher(conn: asyncpg.Connection, user_id: int) -> bool:
    return bool(await conn.fetchval("select is_teacher from users where id = $1", user_id))


async def teachers(conn: asyncpg.Connection) -> list[asyncpg.Record]:
    return await conn.fetch(
        "select id as user_id, tg_id, coalesce(name, 'Без имени') as name"
        " from users where is_teacher order by name"
    )


async def remove_teacher(conn: asyncpg.Connection, user_id: int) -> bool:
    status = await conn.execute(
        "update users set is_teacher = false where id = $1 and is_teacher", user_id
    )
    return status != "UPDATE 0"


def _taught(user: str, param: int) -> str:
    """Условие «{user} — ученик учителя ${param}», то есть участник его класса.
    Параметр пуст — смотрит админ, и условие пропускает всех."""
    return (f"(${param}::bigint is null or {user} in (select m.user_id from class_members m"
            f" join classes c on c.id = m.class_id where c.teacher_id = ${param}))")


async def teaches(conn: asyncpg.Connection, teacher_id: int | None, user_id: int) -> bool:
    return await conn.fetchval(f"select {_taught('$2::bigint', 1)}", teacher_id, user_id)


async def students(conn: asyncpg.Connection, teacher_id: int | None) -> list[asyncpg.Record]:
    """Ученики учителя, делавшие тетрадь, со сводкой. Неразобранные ошибки — те,
    что учитель ещё не засчитал, — вверху: с них учитель и начинает."""
    return await conn.fetch(
        f"""
        with r as (
          select user_id, count(*) as done,
                 count(*) filter (where clean and not was_wrong) as first_try,
                 count(*) filter (where not clean) as wrong_now,
                 max(updated_at) as last_at
          from grammar_results group by user_id
        ),
        m as (
          select user_id, count(*) as mistakes,
                 count(*) filter (where created_at > now() - interval '7 days') as mistakes_week
          from grammar_mistakes where accepted_by is null group by user_id
        )
        select u.id as user_id, coalesce(u.name, 'Без имени') as name,
               coalesce(r.done, 0) as done, coalesce(r.first_try, 0) as first_try,
               coalesce(r.wrong_now, 0) as wrong_now,
               coalesce(m.mistakes, 0) as mistakes, coalesce(m.mistakes_week, 0) as mistakes_week,
               r.last_at
        from r join users u on u.id = r.user_id
        left join m on m.user_id = r.user_id
        where {_taught('u.id', 1)}
        order by r.last_at desc nulls last
        """,
        teacher_id,
    )


async def student(conn: asyncpg.Connection, user_id: int) -> asyncpg.Record | None:
    return await conn.fetchrow(
        "select id as user_id, coalesce(name, 'Без имени') as name from users where id = $1",
        user_id,
    )


async def student_results(conn: asyncpg.Connection, user_id: int) -> list[asyncpg.Record]:
    return await conn.fetch(
        "select item, clean, was_wrong, answers, updated_at from grammar_results"
        " where user_id = $1 order by updated_at desc",
        user_id,
    )


async def student_mistakes(conn: asyncpg.Connection, user_id: int) -> list[asyncpg.Record]:
    return await conn.fetch(
        "select id, item, slot, answer, why, created_at, accepted_by is not null as accepted"
        " from grammar_mistakes where user_id = $1 order by created_at desc limit 500",
        user_id,
    )


async def accept_mistake(
    conn: asyncpg.Connection, mistake_id: int, teacher_id: int, scope: int | None
) -> asyncpg.Record | None:
    """Ответ ученика верный, ключ его не знал. scope — у чьих учеников ответ
    становится принятым: у учеников учителя или, если пуст (засчитал админ),
    у всех. У них же задание перестаёт считаться ошибкой, если неразобранных
    ошибок в нём больше нет. None — ошибки нет или ученик чужой."""
    async with conn.transaction():
        row = await conn.fetchrow(
            f"update grammar_mistakes set accepted_by = $2 where id = $1 and {_taught('user_id', 3)}"
            " returning user_id, item, slot, answer",
            mistake_id, teacher_id, scope,
        )
        if row is None:
            return None
        await conn.execute(
            "insert into grammar_accepted (item, slot, answer, added_by, teacher_id)"
            f" values ($1, $2, $3, $4, $5) {ACCEPTED_TWICE}",
            row["item"], row["slot"], row["answer"].strip(), teacher_id, scope,
        )
        # Та же ошибка у других учеников тоже засчитывается: ответ теперь верный.
        await conn.execute(
            "update grammar_mistakes set accepted_by = $4"
            " where item = $1 and slot = $2 and lower(trim(answer)) = lower(trim($3))"
            f" and accepted_by is null and {_taught('user_id', 5)}",
            row["item"], row["slot"], row["answer"], teacher_id, scope,
        )
        await conn.execute(
            f"""
            update grammar_results g set clean = true
            where g.item = $1 and not g.clean and {_taught('g.user_id', 2)} and not exists (
              select 1 from grammar_mistakes m
              where m.user_id = g.user_id and m.item = g.item and m.accepted_by is null
            )
            """,
            row["item"], scope,
        )
    return row


async def common_mistakes(
    conn: asyncpg.Connection, limit: int, teacher_id: int | None
) -> list[asyncpg.Record]:
    """Где ошибаются чаще всего — по числу учеников, а не попыток: один
    упрямый ученик не должен заслонять задание, на котором сыплется класс."""
    return await conn.fetch(
        f"""
        select item, count(distinct user_id) as students, count(*) as attempts,
               (array_agg(answer order by created_at desc))[1:5] as answers
        from grammar_mistakes where accepted_by is null and {_taught('user_id', 2)}
        group by item
        order by students desc, attempts desc
        limit $1
        """,
        limit, teacher_id,
    )


async def digest(conn: asyncpg.Connection, teacher_id: int) -> dict:
    """Сводка тетради за неделю для учителя: кто из его учеников занимался, на чём
    ошибается и какие задания не даются сразу нескольким."""
    students = await conn.fetch(
        f"""
        with r as (
          select user_id, count(*) as done,
                 count(*) filter (where clean and not was_wrong) as first_try
          from grammar_results where updated_at > now() - interval '7 days'
          group by user_id
        ),
        kinds as (
          select user_id, split_part(why, '.', 1) as kind, count(*) as n
          from grammar_mistakes
          where accepted_by is null and why <> '' and created_at > now() - interval '7 days'
          group by user_id, kind
        ),
        top as (select distinct on (user_id) * from kinds order by user_id, n desc, kind)
        select coalesce(u.name, 'Без имени') as name, r.done, r.first_try,
               top.kind as top_mistake, top.n as top_count
        from r join users u on u.id = r.user_id
        left join top on top.user_id = r.user_id
        where {_taught('u.id', 1)}
        order by r.done desc, name
        """,
        teacher_id,
    )
    hard_items = await conn.fetch(
        f"""
        select item, count(distinct user_id) as students
        from grammar_mistakes
        where accepted_by is null and created_at > now() - interval '7 days'
          and {_taught('user_id', 1)}
        group by item
        having count(distinct user_id) >= 2
        order by students desc, item
        limit 3
        """,
        teacher_id,
    )
    return {"students": students, "hard_items": hard_items}


async def grammar_summary(conn: asyncpg.Connection, user_id: int) -> asyncpg.Record:
    return await conn.fetchrow(
        "select count(*) as done, count(*) filter (where not clean) as wrong_now"
        " from grammar_results where user_id = $1",
        user_id,
    )


# --- классы и тесты учителя ------------------------------------------------------

# Срок прошёл. Контрольная на уроке — по времени ends_at, домашний тест: последний
# день сдачи — due включительно. {tz} — часовой пояс.
TEST_CLOSED = (
    "(case when t.ends_at is not null then now() >= t.ends_at"
    " else (now() at time zone {tz})::date > t.due end)"
)


async def create_class(
    conn: asyncpg.Connection, teacher_id: int, name: str, code: str
) -> asyncpg.Record:
    """Кто создал класс, тот учитель: назначать его некому."""
    async with conn.transaction():
        await conn.execute("update users set is_teacher = true where id = $1", teacher_id)
        return await conn.fetchrow(
            "insert into classes (teacher_id, name, code) values ($1, $2, $3)"
            " returning id, name, code, 0::bigint as members",
            teacher_id, name, code,
        )


async def teacher_classes(conn: asyncpg.Connection, teacher_id: int) -> list[asyncpg.Record]:
    return await conn.fetch(
        "select c.id, c.name, c.code, c.chat_id,"
        " (select count(*) from class_members m where m.class_id = c.id) as members"
        " from classes c where c.teacher_id = $1 order by c.created_at",
        teacher_id,
    )


async def join_class(conn: asyncpg.Connection, code: str, user_id: int) -> asyncpg.Record | None:
    """Ученик открыл ссылку класса. None — ссылки нет. Повторный заход
    ничего не меняет, joined = false."""
    async with conn.transaction():
        cls = await conn.fetchrow(
            "select c.id, c.name, coalesce(u.name, 'учитель') as teacher, u.tg_id as teacher_tg_id"
            " from classes c join users u on u.id = c.teacher_id where c.code = $1",
            code,
        )
        if cls is None:
            return None
        status = await conn.execute(
            "insert into class_members (class_id, user_id) values ($1, $2) on conflict do nothing",
            cls["id"], user_id,
        )
    return {**dict(cls), "joined": status == "INSERT 0 1"}


async def owns_class(conn: asyncpg.Connection, class_id: int, teacher_id: int) -> bool:
    return bool(await conn.fetchval(
        "select exists (select 1 from classes where id = $1 and teacher_id = $2)",
        class_id, teacher_id,
    ))


async def create_test(
    conn: asyncpg.Connection, class_id: int, title: str, questions: list, due: Any,
    ends_at: Any = None,
) -> int:
    return await conn.fetchval(
        "insert into tests (class_id, title, questions, due, ends_at) values ($1, $2, $3, $4, $5)"
        " returning id",
        class_id, title, questions, due, ends_at,
    )


async def class_chat_id(conn: asyncpg.Connection, class_id: int) -> int | None:
    return await conn.fetchval("select chat_id from classes where id = $1", class_id)


async def finish_test(conn: asyncpg.Connection, test_id: int) -> None:
    """Контрольную закончили раньше времени. Уже закончившуюся не трогаем."""
    await conn.execute("update tests set ends_at = now() where id = $1 and ends_at > now()", test_id)


async def claim_summaries(conn: asyncpg.Connection, grace: timedelta) -> list[asyncpg.Record]:
    """Закончившиеся контрольные, о которых группе ещё не писали; помечает их.
    Ждём grace: сдача автоотправкой приходит чуть позже конца времени."""
    return await conn.fetch(
        "update tests t set summarized_at = now() from classes c"
        " where c.id = t.class_id and c.chat_id is not null and t.summarized_at is null"
        " and t.ends_at + $1::interval <= now()"
        " returning t.id, t.title, t.questions, c.chat_id",
        grace,
    )


async def class_member_tg_ids(conn: asyncpg.Connection, class_id: int) -> list[int]:
    rows = await conn.fetch(
        "select u.tg_id from class_members m join users u on u.id = m.user_id where m.class_id = $1",
        class_id,
    )
    return [r["tg_id"] for r in rows]


async def teacher_tests(conn: asyncpg.Connection, teacher_id: int, tz: str) -> list[asyncpg.Record]:
    return await conn.fetch(
        f"""
        select t.id, t.title, t.due, t.ends_at, c.name as class_name, {TEST_CLOSED.format(tz='$2')} as closed,
               (select count(*) from class_members m where m.class_id = c.id) as members,
               (select count(*) from test_submissions s where s.test_id = t.id) as submitted
        from tests t join classes c on c.id = t.class_id
        where c.teacher_id = $1
        order by t.created_at desc
        """,
        teacher_id, tz,
    )


async def teacher_test(
    conn: asyncpg.Connection, test_id: int, teacher_id: int, tz: str
) -> asyncpg.Record | None:
    return await conn.fetchrow(
        f"select t.id, t.title, t.due, t.ends_at, t.questions, c.name as class_name,"
        f" {TEST_CLOSED.format(tz='$3')} as closed"
        " from tests t join classes c on c.id = t.class_id where t.id = $1 and c.teacher_id = $2",
        test_id, teacher_id, tz,
    )


async def test_results(conn: asyncpg.Connection, test_id: int) -> list[asyncpg.Record]:
    """Весь класс: сдавшие с ответами и не сдавшие (answers = null)."""
    return await conn.fetch(
        """
        select u.id as user_id, coalesce(u.name, 'Без имени') as name, s.answers, s.submitted_at
        from tests t
        join class_members m on m.class_id = t.class_id
        join users u on u.id = m.user_id
        left join test_submissions s on s.test_id = t.id and s.user_id = m.user_id
        where t.id = $1
        order by s.submitted_at is null, u.name
        """,
        test_id,
    )


async def test_accepted(conn: asyncpg.Connection, test_id: int) -> dict[int, set[str]]:
    rows = await conn.fetch("select gap, answer from test_accepted where test_id = $1", test_id)
    accepted: dict[int, set[str]] = {}
    for r in rows:
        accepted.setdefault(r["gap"], set()).add(r["answer"])
    return accepted


async def accept_test_answer(conn: asyncpg.Connection, test_id: int, gap: int, answer: str) -> None:
    await conn.execute(
        "insert into test_accepted (test_id, gap, answer) values ($1, $2, $3) on conflict do nothing",
        test_id, gap, answer,
    )


async def delete_test(conn: asyncpg.Connection, test_id: int, teacher_id: int) -> bool:
    status = await conn.execute(
        "delete from tests t using classes c"
        " where t.id = $1 and c.id = t.class_id and c.teacher_id = $2",
        test_id, teacher_id,
    )
    return status != "DELETE 0"


STUDENT_TEST = """
    select t.id, t.title, t.due, t.ends_at, t.questions, coalesce(u.name, 'учитель') as teacher,
           {closed} as closed, s.answers, s.submitted_at
    from tests t
    join class_members m on m.class_id = t.class_id and m.user_id = $1
    join classes c on c.id = t.class_id
    join users u on u.id = c.teacher_id
    left join test_submissions s on s.test_id = t.id and s.user_id = $1
"""


async def student_tests(conn: asyncpg.Connection, user_id: int, tz: str) -> list[asyncpg.Record]:
    return await conn.fetch(
        STUDENT_TEST.format(closed=TEST_CLOSED.format(tz="$2")) + " order by t.due desc, t.id desc",
        user_id, tz,
    )


async def student_test(
    conn: asyncpg.Connection, test_id: int, user_id: int, tz: str
) -> asyncpg.Record | None:
    return await conn.fetchrow(
        STUDENT_TEST.format(closed=TEST_CLOSED.format(tz="$2")) + " where t.id = $3",
        user_id, tz, test_id,
    )


async def submit_test(conn: asyncpg.Connection, test_id: int, user_id: int, answers: list[str]) -> bool:
    """False — уже сдано: попытка одна."""
    status = await conn.execute(
        "insert into test_submissions (test_id, user_id, answers) values ($1, $2, $3)"
        " on conflict do nothing",
        test_id, user_id, answers,
    )
    return status == "INSERT 0 1"


async def test_reminders(conn: asyncpg.Connection, tz: str) -> list[asyncpg.Record]:
    """Кто не сдал тест, срок которого — завтра."""
    return await conn.fetch(
        """
        select u.tg_id, t.id as test_id, t.title, t.due
        from tests t
        join class_members m on m.class_id = t.class_id
        join users u on u.id = m.user_id
        where t.due = (now() at time zone $1)::date + 1
          and not exists (select 1 from test_submissions s where s.test_id = t.id and s.user_id = m.user_id)
        """,
        tz,
    )


# --- класс в группе Telegram -----------------------------------------------------


async def bind_chat(conn: asyncpg.Connection, class_id: int, chat_id: int) -> None:
    """Чат принадлежит одному классу: прежняя привязка снимается."""
    async with conn.transaction():
        await conn.execute("update classes set chat_id = null where chat_id = $1", chat_id)
        await conn.execute("update classes set chat_id = $2 where id = $1", class_id, chat_id)


async def chat_class(conn: asyncpg.Connection, chat_id: int, user_id: int) -> asyncpg.Record | None:
    """Класс группы и роль пользователя в нём."""
    return await conn.fetchrow(
        "select c.id, c.name, c.teacher_id,"
        " coalesce((select m.assistant from class_members m"
        "           where m.class_id = c.id and m.user_id = $2), false) as assistant"
        " from classes c where c.chat_id = $1",
        chat_id, user_id,
    )


async def join_chat_class(conn: asyncpg.Connection, class_id: int, user_id: int) -> bool:
    status = await conn.execute(
        "insert into class_members (class_id, user_id) values ($1, $2) on conflict do nothing",
        class_id, user_id,
    )
    return status == "INSERT 0 1"


async def toggle_assistant(conn: asyncpg.Connection, class_id: int, user_id: int) -> bool:
    """Нового участника делает помощником, а у помощника роль снимает."""
    return await conn.fetchval(
        "insert into class_members (class_id, user_id, assistant) values ($1, $2, true)"
        " on conflict (class_id, user_id) do update set assistant = not class_members.assistant"
        " returning assistant",
        class_id, user_id,
    )


async def set_homework(conn: asyncpg.Connection, class_id: int, exercises: list[int], user_id: int) -> None:
    await conn.execute(
        "insert into homework (class_id, exercises, set_by) values ($1, $2, $3)"
        " on conflict (class_id) do update set exercises = $2, set_by = $3, created_at = now()",
        class_id, exercises, user_id,
    )


async def homework(conn: asyncpg.Connection, class_id: int) -> list[int] | None:
    return await conn.fetchval("select exercises from homework where class_id = $1", class_id)


async def homework_report(conn: asyncpg.Connection, class_id: int, exercises: list[int]) -> dict:
    """Кто сколько сделал из домашки. Правила те же, что в digest: ошибки
    неразобранные, вид ошибки — текст `why` до первой точки."""
    students = await conn.fetch(
        """
        with r as (
          select user_id, count(*) as done,
                 count(*) filter (where clean and not was_wrong) as first_try
          from grammar_results
          where split_part(item, '-', 1)::int = any($2::int[])
          group by user_id
        ),
        kinds as (
          select user_id, split_part(why, '.', 1) as kind, count(*) as n
          from grammar_mistakes
          where accepted_by is null and why <> '' and split_part(item, '-', 1)::int = any($2::int[])
          group by user_id, kind
        ),
        top as (select distinct on (user_id) * from kinds order by user_id, n desc, kind)
        select coalesce(u.name, 'Без имени') as name, coalesce(r.done, 0) as done,
               coalesce(r.first_try, 0) as first_try, top.kind as top_mistake, top.n as top_count
        from class_members m
        join classes c on c.id = m.class_id
        join users u on u.id = m.user_id
        left join r on r.user_id = m.user_id
        left join top on top.user_id = m.user_id
        where m.class_id = $1 and m.user_id <> c.teacher_id
        order by name
        """,
        class_id, exercises,
    )
    hard_items = await conn.fetch(
        """
        select k.item, count(distinct k.user_id) as students
        from grammar_mistakes k
        join class_members m on m.user_id = k.user_id and m.class_id = $1
        join classes c on c.id = m.class_id
        where k.accepted_by is null and k.user_id <> c.teacher_id
          and split_part(k.item, '-', 1)::int = any($2::int[])
        group by k.item
        having count(distinct k.user_id) >= 2
        order by students desc, k.item
        limit 5
        """,
        class_id, exercises,
    )
    return {"students": [dict(s) for s in students], "hard_items": [dict(i) for i in hard_items]}
