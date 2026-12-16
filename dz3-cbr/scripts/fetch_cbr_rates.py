#!/usr/bin/env python3
"""Загрузка РЕАЛЬНЫХ курсов ЦБ РФ в data/sample/*.csv (формат тот же, что у генератора).
  python3 scripts/fetch_cbr_rates.py --from 2024-01-01 --codes USD,EUR,CNY,JPY,KZT
Источник: https://www.cbr.ru/scripts/XML_daily.asp (справочник) и XML_dynamic.asp (история по валюте).
Только стандартная библиотека. Номинал приводится к текущему номиналу валюты, чтобы ряд был сопоставим.
"""
import argparse
import csv
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "sample"
BASE = "https://www.cbr.ru/scripts"


def http_get(url, retries=3):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (dz3-cbr)"})
    for i in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except Exception:
            if i == retries - 1:
                raise
            time.sleep(2 * (i + 1))


def num(s):
    return Decimal(s.strip().replace(",", ".").replace("\xa0", ""))


def parse_daily(xml_bytes):
    """-> {CharCode: (cbr_id, name, nominal)}"""
    root = ET.fromstring(xml_bytes)
    return {v.findtext("CharCode"): (v.get("ID"), v.findtext("Name"), int(v.findtext("Nominal")))
            for v in root.iter("Valute")}


def parse_dynamic(xml_bytes):
    """-> [(date, nominal, value)]; Value хранится с запятой."""
    root = ET.fromstring(xml_bytes)
    return [(datetime.strptime(r.get("Date"), "%d.%m.%Y").date(), int(r.findtext("Nominal")), num(r.findtext("Value")))
            for r in root.iter("Record")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="d_from", default="2024-01-01")
    ap.add_argument("--to", dest="d_to", default=date.today().isoformat())
    ap.add_argument("--codes", default="USD,EUR,CNY,JPY,KZT")
    a = ap.parse_args()
    d1, d2 = date.fromisoformat(a.d_from), date.fromisoformat(a.d_to)

    ref = parse_daily(http_get(f"{BASE}/XML_daily.asp"))
    codes = [c.strip().upper() for c in a.codes.split(",")]
    missing = [c for c in codes if c not in ref]
    if missing:
        raise SystemExit(f"нет в справочнике ЦБ: {missing}")

    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "dim_currency.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["currency_code", "cbr_id", "currency_name", "nominal"])
        for c in codes:
            w.writerow([c, ref[c][0], ref[c][1], ref[c][2]])

    n = 0
    with open(OUT / "fact_rate.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["rate_date", "currency_code", "value"])
        for c in codes:
            cbr_id, _, dim_nom = ref[c]
            q = urllib.parse.urlencode({"date_req1": d1.strftime("%d/%m/%Y"), "date_req2": d2.strftime("%d/%m/%Y"),
                                        "VAL_NM_RQ": cbr_id})
            for d, nom, val in parse_dynamic(http_get(f"{BASE}/XML_dynamic.asp?{q}")):
                v = (val * dim_nom / nom).quantize(Decimal("0.0001"), ROUND_HALF_UP)
                w.writerow([d.isoformat(), c, v]); n += 1
            print(f"{c}: загружено")
    print(f"rates={n} -> {OUT}")


if __name__ == "__main__":
    main()
