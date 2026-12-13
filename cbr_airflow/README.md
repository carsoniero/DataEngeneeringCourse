# Курсы ЦБ РФ
# инкрементальная загрузка c помощью Airflow + dbt + SCD2

1. Реализован работающий DAG находится в папке cbr_rates_incremental 

2. Пайплайн состоит из нескольких слоев RAW → CLEAN → (dbt) STG → DWH. Преобразования и история с помощью dbt.


| Слой | Где | Назначение | Гранулярность | Ключ | Обновление |
|---|---|---|---|---|---|
| **RAW** | `cbr_raw.daily_json` | Принятые версии исходных пакетов как есть (JSONB) | версия пакета за дату | `raw_id`, уникально `(date_req, payload_hash)` | только добавление (append-only), `ON CONFLICT DO NOTHING` |
| **CLEAN** | `cbr.valute_course` | Актуальный типизированный срез | валюта × дата | уникальный индекс `(date_req, char_code)` | инкрементальный upsert и удаление пропавших |
| **META** | `cbr_meta.load_state`, `cbr_meta.load_log` | Граница загрузки и журнал запусков | пайплайн / запуск | `pipeline` / `run_id` | upsert после успешной проверки |
| **STG** | `cbr_stg.stg_valute_course` (dbt, view) | Обёртка над CLEAN: курс за единицу, момент изменения | как CLEAN | как CLEAN | всегда актуальна |
| **DWH** | `cbr_dwh.dim_currency_scd2`, `fct_currency_rate_daily`, `rate_enriched` (dbt) | История валют и факт курсов | см. раздел 5 | см. раздел 5 | см. раздел 5 |

Схема движения данных:

```
файлы батча / архив ЦБ ──▶ RAW ──▶ CLEAN ──▶ STG ──▶ dim_currency_scd2 (SCD2)
 (fetch_item[×N])      load_raw  apply_clean  (dbt)  ├▶ fct_currency_rate_daily (incremental)
                                                      └▶ rate_enriched (view: факт + версия справочника)
```

3. apply_pending() извлекает данные из источника, дальше весь пайплайн: 
![alt text](image.png)

4.1. Ключ записи (date_req, char_code)

4.2. Граница отбора
У тебя используется watermark и lookback period.

Например:
- watermark = 2024-05-21;
- lookback = 7 дней;
- при следующем запуске повторно проверяется период с учётом последних семи дней.
Это позволяет обнаружить не только новые даты, но и исправления ранее опубликованных курсов.
4.3. Хранение прогресса - механизм save_progress и read_watermark в sbr_etl.

4.
- load_raw — загрузка исходных данных;
- plan_changes — определение изменений;
- apply_clean — применение изменений к CLEAN;
- verify_clean — проверка результата.
В частности, изменения могут приводить к вставке, обновлению или удалению записей.
```
cbr_airflow/
├── docker-compose.yml, Dockerfile   # Airflow + dbt + два Postgres
├── .env.example                     # шаблон настроек (секреты не в git)
├── dags/                            # DAG, логика загрузки, SQL слоёв RAW/CLEAN/META
├── dbt/                             # модели STG/DWH, SCD2, тесты
├── data/batches/batch_{1,2,3}/      # фиксированные входные пакеты
├── sql/check_layers.sql             # чтение слоёв и проверки
├── scripts/demo.sh                  # 5 запусков подряд + проверки
├── tests/test_cbr_etl.py            # pytest
└── docs/evidence/                   # граф DAG, логи, результаты проверок
```

5.1 Проверка идемпотентности

Для проверки повторного запуска DAG использовались три фиксированных входных пакета: `batch_1`

Пакет запускался повторно на тех же входных данных.

### Результаты

| Батч | Запуск | Обработано неизменённых версий | Новых версий | RAW inserted | CLEAN inserted | CLEAN updated | CLEAN deleted |
|---|---:|---:|---:|---:|---:|---:|---:|
| batch_1 | 1 | 0 | 3 | 3 | 15 | 0 | 0 |
| batch_1 | 2 | 3 | 0 | 0 | 0 | 0 | 0 |

6. Таблицы SCD2, можно запустить локально

![alt text](<Screenshot from 2026-12-13 12-49-13-1.png>)




**Успешный сценарий**

На корректных данных проверка `verify_clean` завершилась успешно:

[
    {
        "clean_deleted": 0,
        "clean_inserted": 0,
        "clean_updated": 0,
        "dates_applied": 0
    }
]

Статус задачи Airflow: `success`.

![alt text](<Screenshot from 2026-12-12 18-03-28-1.png>)

**Сценарий с намеренным нарушением**
'''bash
docker compose exec airflow-scheduler python3 /opt/airflow/breaking.py restore

![alt text](image-1.png)

![alt text](image-3.png)

Для проверки обнаружения ошибок было намеренно изменено значение записи в CLEAN, чтобы оно перестало соответствовать последней версии RAW.

Проверка `MISMATCH_SQL` обнаружила расхождение. Функция `verify_consistency()` выбросила `CbrDataError`, после чего задача `verify_clean` завершилась со статусом `failed`.

Последующие задачи сохранения прогресса и dbt не выполняются успешно при провале проверки.



### 7.4. Обработка некорректных данных

Отдельный карантин для плохих записей не используется. При обнаружении критического нарушения пайплайн завершается ошибкой. Информация о нарушении передаётся в исключение и сохраняется в логах Airflow.

Проверка качества выполняется до фиксации watermark и журнала успешного запуска, поэтому некорректные данные не отмечаются как успешно обработанные.

8. dtb dwh,dbt staging - есть реализация макроса в dbt/macros

## 1. Как запустить

Нужны Docker и Docker Compose v2.

```bash
nano .env
```


Откройте `.env` и замените в нем значения: пароли, `AIRFLOW_FERNET_KEY` и `AIRFLOW_WEBSERVER_SECRET_KEY`,необходимо сгенерировать (команды генерации написаны в самом файле). На Linux укажите `AIRFLOW_UID=$(id -u)`.

```bash
mkdir -p logs
docker compose up -d --build     # первый раз собирается образ с dbt
docker compose ps                # дождитесь, пока airflow-webserver станет healthy
```

Интерфейс Airflow: http://localhost:8080, логин и пароль из `.env` (`AIRFLOW_ADMIN_USER`, `AIRFLOW_ADMIN_PASSWORD`).

**Вариант А. Автоматическая демонстрация (пять запусков c проверкой после каждого):**
```bash
chmod +x scripts/demo.sh
```
```
scripts/demo.sh
```

**Вариант Б. Вручную через 
интерфейс:** включите DAG `cbr_rates_incremental`, нажмите *Trigger DAG w/ config* и укажите `{"batch_id": "batch_1"}`. После чего повторите с  batch_2, снова повторите batch_2`, `затем batch_3`.

**Вариант В. Из командной строки:**

```bash
docker compose exec airflow-scheduler airflow dags test cbr_rates_incremental --conf '{"batch_id": "batch_1"}'
```

`dags test` выполняет весь DAG синхронно и показывает логи в терминале.

**Прочитать результат:**

```bash
docker compose exec -T warehouse-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < sql/check_layers.sql   # все слои сразу
docker compose exec warehouse-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'                            # интерактивно
```

**Остановить:** `docker compose down` (данные остаются в томах)

```bash
# Намеренно испортить данные: курс USD за 2024-05-13 в CLEAN увеличивается на 100
docker compose exec airflow-scheduler python3 /opt/airflow/breaking.py break

# Вернуть значение из последней версии RAW
docker compose exec airflow-scheduler python3 /opt/airflow/breaking.py restore
```



