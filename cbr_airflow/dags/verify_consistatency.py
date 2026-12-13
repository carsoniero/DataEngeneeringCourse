from cbr_etl import verify_consistency

try:
    result = verify_consistency()
    print("ПРОВЕРКА ПРОЙДЕНА:", result)
except Exception as e:
    print("НАРУШЕНИЕ ОБНАРУЖЕНО:", type(e).__name__, e)
    raise