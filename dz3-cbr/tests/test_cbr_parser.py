"""Офлайн-тест разбора XML ЦБ (windows-1251, десятичная запятая, номинал). Сеть не нужна."""
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fetch_cbr_rates as f  # noqa: E402

DAILY = ('<?xml version="1.0" encoding="windows-1251"?><ValCurs Date="12.12.2026" name="Foreign Currency Market">'
         '<Valute ID="R01235"><NumCode>840</NumCode><CharCode>USD</CharCode><Nominal>1</Nominal>'
         '<Name>Доллар США</Name><Value>98,9551</Value></Valute>'
         '<Valute ID="R01820"><NumCode>392</NumCode><CharCode>JPY</CharCode><Nominal>100</Nominal>'
         '<Name>Японских иен</Name><Value>67,5962</Value></Valute></ValCurs>').encode("windows-1251")
DYN = ('<?xml version="1.0" encoding="windows-1251"?><ValCurs ID="R01820" DateRange1="01.12.2026" DateRange2="02.12.2026">'
       '<Record Date="01.12.2026" Id="R01820"><Nominal>100</Nominal><Value>67,1000</Value></Record>'
       '<Record Date="02.12.2026" Id="R01820"><Nominal>10</Nominal><Value>6,7500</Value></Record></ValCurs>').encode("windows-1251")


def test_daily_reference():
    ref = f.parse_daily(DAILY)
    assert ref["JPY"] == ("R01820", "Японских иен", 100)
    assert ref["USD"][2] == 1


def test_dynamic_decimal_comma_and_dates():
    recs = f.parse_dynamic(DYN)
    assert recs[0][0].isoformat() == "2026-12-01" and recs[0][2] == Decimal("67.1000")
    assert recs[1][1] == 10  # номинал записи отличается от текущего - приводится в main()
