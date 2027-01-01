"""Odmiana rzeczowników przy liczbie w napisach strony."""


def odmiana(liczba: int, jeden: str, kilka: str, wiele: str) -> str:
    """Zwraca liczbę i właściwą formę: `jeden` dla 1, `kilka` dla 2 do 4 bez 12 do 14, reszta `wiele`."""
    n = abs(liczba)
    if n == 1:
        forma = jeden
    elif n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        forma = kilka
    else:
        forma = wiele
    return f"{liczba} {forma}"
