# ДЗ3. Витрины по курсам валют ЦБ РФ + дашборд

## 1. Задача и связь с ДЗ2
Из слоя DDS с курсами ЦБ строятся две витрины и дашборд в Superset.
Повторная разработка Extract/Load не требуется: берётся воспроизводимая выборка собственного DDS.
- **Реальные курсы:** `REAL_DATA=1 bash scripts/run_all.sh` скачивает их с cbr.ru (`scripts/fetch_cbr_rates.py`).
- **По умолчанию** используется синтетическая выборка (`scripts/generate_fx_sample.py`, seed=42), чтобы проект запускался без сети. 

## 2. Проектирование
**Потребитель:** аналитик или казначей компании с валютными расчётами.
**Вопросы:** (1) как менялся курс валюты по дням; (2) что происходит с каждой валютой сейчас: изменение за 7/30 дней, с начала года, за год;
(3) где курс находится внутри своего диапазона 52 недель и насколько он волатилен.

| Таблица | Зерно | Ключ |
|---|---|---|
| `mart.fx_daily` | день × валюта | `(rate_date, currency_code)` |
| `mart.fx_scorecard` | валюта (состояние на её последнюю дату) | `currency_code` |

**Обозначения.** $c$ — валюта, $d$ — дата курса, $D_c$ — множество дат валюты $c$, для которых есть курс.
$\text{prev}(d)$ — предыдущая **имеющаяся** дата в $D_c$ (дни без курса в ряд не достраиваются).
$T_c = \max D_c$ — последняя дата валюты. $B_c(t)$ — курс на последнюю имеющуюся дату, не позже $t$.

**Фильтры включения:** в расчёт попадают только записи, где $\text{value} > 0$ и $\text{nominal} > 0$.
Если для показателя не хватает истории, он равен `NULL` (не 0).

### Показатели `fx_daily` (день × валюта)

- Курс, руб. за 1 ед. валюты:
  $$\text{rate\_rub}_{c,d} = \frac{\text{value}_{c,d}}{\text{nominal}_{c}}$$
- Предыдущий курс, руб.:
  $$\text{prev\_rate\_rub}_{c,d} = \text{rate\_rub}_{c,\ \text{prev}(d)}$$
- Изменение, руб.:
  $$\text{change\_abs}_{c,d} = \text{rate\_rub}_{c,d} - \text{prev\_rate\_rub}_{c,d}$$
- Изменение, %:
  $$\text{change\_pct}_{c,d} = \left(\frac{\text{rate\_rub}_{c,d}}{\text{prev\_rate\_rub}_{c,d}} - 1\right) \cdot 100$$
- Скользящее среднее за 7 дат, руб. (`NULL`, пока дат меньше 7):
  $$\text{ma7\_rub}_{c,d} = \frac{1}{7}\sum_{k=0}^{6} \text{rate\_rub}_{c,\ d_{-k}}$$
  где $d_{-k}$ — $k$-я дата назад в ряду $D_c$, $d_{-0} = d$.

### Показатели `fx_scorecard` (одна строка на валюту, состояние на $T_c$)

- Последний курс, руб.:
  $$\text{last\_rate\_rub}_c = \text{rate\_rub}_{c,T_c}$$
- Изменение за $N$ дней, % ($N = 7$ и $N = 30$):
  $$\text{chg\_}N\text{d\_pct}_c = \left(\frac{\text{last\_rate\_rub}_c}{B_c(T_c - N)} - 1\right) \cdot 100$$
- Изменение за год, %:
  $$\text{chg\_1y\_pct}_c = \left(\frac{\text{last\_rate\_rub}_c}{B_c(T_c - 365)} - 1\right) \cdot 100$$
- Изменение с начала года, %. База — последний курс прошлого года, $Y$ — год даты $T_c$:
  $$\text{chg\_ytd\_pct}_c = \left(\frac{\text{last\_rate\_rub}_c}{B_c(31.12.\,(Y-1))} - 1\right) \cdot 100$$
- Экстремумы за 52 недели, руб. Окно $W = [\,T_c - 364,\ T_c\,]$:
  $$\text{min\_52w\_rub}_c = \min_{d \in W} \text{rate\_rub}_{c,d}, \qquad \text{max\_52w\_rub}_c = \max_{d \in W} \text{rate\_rub}_{c,d}$$
- Положение в диапазоне 52 недель, % (`NULL`, если $\max = \min$):
  $$\text{pos\_in\_range\_pct}_c = \frac{\text{last} - \text{min}}{\text{max} - \text{min}} \cdot 100$$
- Число наблюдений за 30 дней, шт. Окно $V = (\,T_c - 30,\ T_c\,]$:
  $$\text{obs\_30d}_c = n = \left|\{\, d \in D_c : d \in V \,\}\right|$$
- Волатильность за 30 календарных дней, п.п. (выборочное стандартное отклонение дневных изменений):
  $$\text{volatility\_30d\_pct}_c = \sqrt{\frac{1}{n-1}\sum_{d \in V}\left(\text{change\_pct}_{c,d} - \overline{\text{change\_pct}}_c\right)^2}$$

### Семантика агрегации
- Курсы **не суммируются**: допустимы только $\text{AVG}$, $\text{MIN}$, $\text{MAX}$ и «последнее значение».
- Проценты **не усредняются**. Изменение за любой период считается заново от первого и последнего курса:
  $$\text{chg}_{[d_1,\,d_2]} = \left(\frac{\text{rate\_rub}_{d_2}}{\text{rate\_rub}_{d_1}} - 1\right) \cdot 100 \;\neq\; \overline{\text{change\_pct}}$$
- Разные валюты **не складываются** и не усредняются между собой.

### Номинал
У JPY и KZT номинал равен 100, поэтому курс всегда приводится к одной единице (формула `rate_rub` выше).
Номиналы записей истории приводятся к текущему номиналу $N_c$ валюты в загрузчике:
$$\text{value}' = \text{value}_{\text{запись}} \cdot \frac{N_c}{\text{nominal}_{\text{запись}}}$$

### Физическое представление и обновление
- **Таблицы, а не view:** оконные функции и выборки на лету не пересчитываются при каждом открытии дашборда.
- **Обновление:** полный пересчёт `TRUNCATE + INSERT`, повтор на том же входе идемпотентен.
- **Пропуски дат:** в реальных данных ЦБ на выходные бывают пропуски. Ряд не достраивается, изменения считаются от последней имеющейся даты, то есть от $\text{prev}(d)$ и $B_c(t)$.

## 3. Путь данных
```
data/sample/
    dim_currency.csv
    fact_rate.csv
          |
          v
    DDS
    ├── dim_currency
    └── fact_rate
          |
          | 10_build_fx_daily.sql
          v
    MART
    └── fx_daily
          |
          | 20_build_fx_scorecard.sql
          v
    MART
    └── fx_scorecard
          |
          v
    Apache Superset
```

#Результат запроса# 
![alt text](image.png)

## Способ обновления данных

Загрузка и обновление строк витрины реализованы в скрипте `10_build_fx_daily.sql` по стратегии полной перезаписи (**Full Refresh** / **Truncate-and-Load**).

### Этапы выполнения скрипта

1. **Инициализация объектов**
   ```sql
   CREATE SCHEMA IF NOT EXISTS mart;
   CREATE TABLE IF NOT EXISTS mart.fx_daily (...);
   ```
   Гарантирует наличие целевой схемы `mart` и таблицы `mart.fx_daily` перед началом загрузки.

2. **Очистка актуального состояния**
   ```sql
   TRUNCATE TABLE mart.fx_daily;
   ```
   Полностью очищает таблицу от данных предыдущего расчёта.

3. **Расчёт и вставка данных**
   ```sql
   INSERT INTO mart.fx_daily
   WITH ...
   SELECT ...
   FROM dds_fx...;
   ```
   Выполняет актуальный расчёт показателей на основе слоя `dds_fx` и загружает свежие данные в витрину.

**Загрузка и обновление строк в 10_build_fx_daily.sql**

![alt text](image-1.png)

![alt text](image-2.png)

![alt text](image-3.png)

## 4. Запуск
Зависимости: Docker + Compose, Python 3.10+.
```bash
cp .env.example .env        # задайте пароли; если порт 5432 занят - POSTGRES_PORT=5433
               # синтетика;  REAL_DATA=1 bash scripts/run_all.sh  - реальные курсы
```
Скрипт: поднимает БД, готовит CSV, создаёт DDS, загружает, строит `fx_daily` и `fx_scorecard` (дважды: проверка повтора), показывает результат, запускает pytest.
Подтверждения: `docs/build_output.log`, `docs/pytest_output.log`.

## 5. Проверки (`tests/`, 7 тестов)
Ключ и обязательные поля; курс приведён к единице валюты (сверка с DDS); изменения 7/30 дней/YTD, экстремумы 52 недель и волатильность пересчитываются
на Python независимо от витрины; идемпотентность; нулевой курс игнорируется, новый корректный курс меняет дату и значение; офлайн-тест разбора XML ЦБ.
Сверка BI: значение KPI «Последний курс USD» при фильтре `currency_code = USD` сравните с
`SELECT last_rate_rub FROM mart.fx_scorecard WHERE currency_code='USD'` и с `rate_rub` на `max(rate_date)` из `mart.fx_daily`.

## 6. BI (Superset)
```bash
bash scripts/setup_superset.sh            # build, db upgrade, create-admin, init, подключение к БД (через docker compose exec)
python3 scripts/superset_add_datasets.py  # datasets mart.fx_scorecard и mart.fx_daily через REST API
```
http://localhost:8088, логин `admin`, пароль из `SUPERSET_ADMIN_PASSWORD`. Карточки (SQL в `sql/50_bi_queries.sql`):
Big Number «Последний курс, руб.» (фильтр валюты); Bar «Изменение с начала года, %» по валютам; Line «Курс и MA7, руб.» по дням (`fx_daily`);
Table «Сводка по валютам» (`fx_scorecard`). Фильтры дашборда: валюта (`currency_code`), период (`rate_date`, только для `fx_daily`).
Заполните по факту проверки:
