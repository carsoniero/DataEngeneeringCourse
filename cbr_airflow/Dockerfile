# Airflow + dbt. dbt ставится в отдельный venv: так его зависимости не конфликтуют с зависимостями Airflow.
FROM apache/airflow:2.10.5
USER airflow
RUN python -m venv /opt/airflow/dbt-venv \
 && /opt/airflow/dbt-venv/bin/pip install --no-cache-dir "dbt-core>=1.9,<1.10" "dbt-postgres>=1.9,<1.10"
