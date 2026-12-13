
import sys
import argparse

sys.path.insert(0, "/opt/airflow/dags")

from cbr_etl import db_connection


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["break", "restore"])
    action = parser.parse_args().action

    with db_connection() as conn, conn.cursor() as cur:

        if action == "break":
            cur.execute("""
                UPDATE cbr.valute_course
                SET value = value + 100
                WHERE date_req = DATE '2024-05-13'
                  AND char_code = 'USD'
            """)
            print("Намеренно изменено строк:", cur.rowcount)

        elif action == "restore":
            cur.execute("""
                UPDATE cbr.valute_course AS c
                SET value = (
                    SELECT (r.payload #>> '{Valute,USD,Value}')::numeric
                    FROM cbr_raw.daily_json AS r
                    WHERE r.date_req = c.date_req
                    ORDER BY r.raw_id DESC
                    LIMIT 1
                )
                WHERE c.date_req = DATE '2024-05-13'
                  AND c.char_code = 'USD'
            """)
            print("Восстановлено строк:", cur.rowcount)


if __name__ == "__main__":
    main()
