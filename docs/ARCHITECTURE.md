# Архитектура 3D Pipeline Manager

Документ описывает внутреннее устройство системы, схему базы данных, матрицу прав доступа и ключевые алгоритмы.

---

## 1. Общая схема взаимодействия

Приложение построено по клиент-серверной архитектуре:

- **Frontend** — одностраничное приложение (SPA) на React 18 + TypeScript (сборка Vite). В режиме разработки и контейнеризации запросы `/api/*` проксируются на FastAPI (`vite.config.ts`).
- **Backend** — REST API на FastAPI с разделением на роутеры (`auth`, `users`, `projects`, `assets`, `notifications`, `analytics`), слой доступа (`access.py`), слой хранения (`storage.py`), уведомления (`notify.py`) и чистый модуль аналитики (`analytics.py`).
- **База данных** — PostgreSQL 16 (в продакшене/Docker) или SQLite (в автотестах). Для универсальности JSON-полей используется `JSON().with_variant(JSONB(), "postgresql")`.
- **Файловое хранилище** — абстракция в `backend/app/storage.py` с единым интерфейсом (`ensure_bucket`, `put`, `get`, `delete`) для локальной директории Docker-тома (`local`) и S3-совместимого MinIO (`s3`).

---

## 2. Модель данных (ER-диаграмма)

```mermaid
erDiagram
    users ||--o{ projects : owns
    users ||--o{ project_members : joins
    projects ||--o{ project_members : has
    projects ||--o{ stages : defines
    projects ||--o{ tasks : contains
    stages ||--o{ tasks : holds
    users ||--o{ tasks : assigned_or_created
    tasks ||--o{ task_dependencies : depends_on
    stages ||--o{ task_dependencies : until_stage
    tasks ||--o{ assets : attaches
    assets ||--o{ asset_versions : versions
    asset_versions ||--o{ pins : annotated_with
    pins ||--o{ pin_replies : discussed_in
    users ||--o{ notifications : receives
    users ||--o{ activity_log : performs

    users {
        int id PK
        string email UK
        string name
        string password_hash
        enum role "admin | art_director | artist | client"
    }
    project_members {
        int id PK
        int project_id FK
        int user_id FK
        string role "art_director | artist | client"
    }
    stages {
        int id PK
        int project_id FK
        string name
        int position
        int wip_limit "nullable"
        bool is_approval
    }
    tasks {
        int id PK
        int project_id FK
        int stage_id FK
        string title
        int assignee_id FK
        int story_points "nullable"
        date due_date "nullable"
        int position
        bool client_visible
        bool allow_download
        bool from_client
        string approval_status "none | pending | approved | changes"
        json approval_versions
        json attrs
    }
    task_dependencies {
        int id PK
        int task_id FK
        int depends_on_id FK
        int until_stage_id FK "nullable"
    }
    asset_versions {
        int id PK
        int asset_id FK
        int version
        string s3_key
        string sha256
        int size_bytes
    }
    pins {
        int id PK
        int asset_version_id FK
        float x
        float y
        float z
        float nx "nullable"
        float ny "nullable"
        float nz "nullable"
        text text
        bool resolved
    }
```

> В `notifications.task_id` внешний ключ намеренно не используется, чтобы сохранять историю уведомлений даже после удаления задачи; при удалении задачи связанные уведомления чистятся явно.

---

## 3. Двухуровневая ролевая модель (RBAC)

1. **Глобальная роль** (`users.role`):
   - `admin` — полный доступ ко всем проектам, управление глобальными ролями пользователей.
   - `art_director` — право создавать новые проекты.
   - `artist` / `client` — обычные пользователи без права создавать проекты.
2. **Роль в проекте** (`project_members.role`): один и тот же человек может быть арт-директором в одном проекте и исполнителем в другом.

| Действие | `admin` | `art_director` | `artist` | `client` |
| --- | :---: | :---: | :---: | :---: |
| Видеть чужой проект | Да | Нет (`404`) | Нет (`404`) | Нет (`404`) |
| Создавать проекты | Да | Да (глобально) | Нет | Нет |
| Редактировать этапы и WIP-лимиты | Да | Да | Нет | Нет |
| Управлять участниками проекта | Да | Да | Нет | Нет |
| Создавать задачи | Да | Да | Да (без назначения и без `client_visible`) | Запрос к студии (`from_client`) |
| Двигать / редактировать задачи | Все | Все | Только свои (создал или назначен) | Нет |
| Обходить блокировку зависимостей | Да | Да | Нет | — |
| Удалять задачи | Да | Да (`confirm=true` при связях) | Нет | Нет |
| Управлять зависимостями | Да | Да | Нет | Нет |
| Загружать `.glb`-модели | Да | Да | Только в свои задачи | Нет |
| Скачивать `.glb`-модели | Любую версию | Любую версию | Любую версию | Только последнюю, если `allow_download=true` |
| Ставить 3D-пины | Да | Да | Нет | Да (на открытых задачах) |
| Отвечать на пины | Да | Да | Да | Да |
| Помечать пины как решённые | Да | Да | Да | Нет |
| Принимать / просить доработку | Нет | Нет | Нет | Да |
| Возвращать задачу с доработки (`/rework`) | Да | Да | Нет | Нет |
| Смотреть аналитику проекта | Да | Да | Нет | Нет |

---

## 4. Процесс согласования заказчиком

```mermaid
sequenceDiagram
    actor Director as Арт-директор
    actor Artist as Исполнитель
    participant API as FastAPI
    actor Client as Заказчик

    Artist->>API: POST /tasks/{id}/assets (загрузка .glb v1)
    Director->>API: POST /tasks/{id}/move (в этап согласования)
    Note over API: approval_status = "pending"<br/>уведомление заказчику
    Client->>API: GET /asset-versions/{v1}/stream
    Client->>API: POST /asset-versions/{v1}/pins (замечание на поверхности)
    Client->>API: POST /tasks/{id}/approval (changes + comment + [v1])
    Note over API: Проверка совпадения версий!<br/>approval_status = "changes"
    Director->>API: POST /tasks/{id}/rework (выбранный этап возврата)
    Note over API: Перенос без проверки WIP-лимита<br/>уведомления исполнителю и заказчику
    Artist->>API: POST /tasks/{id}/assets (загрузка .glb v2)
    Director->>API: POST /tasks/{id}/move (снова в этап согласования)
    Client->>API: POST /tasks/{id}/approval (approve + [v2])
    Note over API: approval_status = "approved"
```

---

## 5. Ключевые алгоритмы и инженерные решения

### 5.1. Защита от циклов в зависимостях

При добавлении связи `task_id → depends_on_id` выполняется рекурсивный SQL-запрос (`UPSTREAM_SQL` в `backend/app/routers/projects.py`):

```sql
WITH RECURSIVE up(id) AS (
    SELECT depends_on_id FROM task_dependencies WHERE task_id = :start
    UNION
    SELECT d.depends_on_id FROM task_dependencies d JOIN up ON d.task_id = up.id
)
SELECT id FROM up
```

Если `task_id` уже достижима из `depends_on_id`, добавление ребра создало бы цикл — API возвращает `409 Conflict`.

### 5.2. Зависимости до конкретного этапа (`until_stage_id`)

Зависимость считается выполненной, если позиция текущего этапа предшественника больше либо равна позиции `until_stage_id` (или последнего этапа, если поле пусто), **и** задача не находится на этапе согласования в статусе `changes`.

### 5.3. Приглушение 3D-меток с обратной стороны модели

При клике по поверхности в `Viewer.tsx` сохраняется не только локальная точка `(x, y, z)`, но и нормаль поверхности `(nx, ny, nz)`. В `useFrame` вычисляется скалярное произведение нормали и вектора к камере; если оно `<= 0.05`, метка получает класс `back` и визуально приглушается, не мешая осмотру передней грани.

### 5.4. Аналитика и поиск узкого места

Модуль `backend/app/analytics.py` реализован в виде чистых функций без обращения к БД (что упрощает тестирование). По событиям `task.create`, `task.update`, `task.move`, `task.rework` восстанавливается временная шкала каждой задачи. Узким местом считается этап (кроме последнего) с наибольшим средним временем пребывания при пороге `>= 0.5` дня (чтобы исключить шум на свежих проектах).

### 5.5. Версионирование и консистентность удаления

- При загрузке новой версии `.glb` сохраняется до `MAX_VERSIONS = 10` последних версий; старые записи и файлы удаляются.
- При удалении задачи сначала проверяются связи (`confirm=true`), затем выполняется транзакция БД, и только после успешного коммита удаляются файлы из хранилища — чтобы ошибка БД не привела к потере файлов.
