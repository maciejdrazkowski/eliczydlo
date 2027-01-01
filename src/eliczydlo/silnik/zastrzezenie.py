"""Stałe zastrzeżenie pod wynikiem, który pokazuje warianty postępowania.

Jeden szablon dla ekranów, wydruków i wyniku CLI. Stan prawny podaje data
obliczenia, a nie dzisiejszy dzień, bo wynik jest dobry tylko dla przepisów
obowiązujących na tę datę.
"""

from __future__ import annotations

from datetime import date


def tekst_zastrzezenia(stan_prawny: date) -> str:
    return (
        "To nie jest porada podatkowa, prawna ani inwestycyjna. "
        f"Stan prawny jest na {stan_prawny.strftime('%d.%m.%Y')}. "
        "Decyzję podejmuje użytkownik."
    )
