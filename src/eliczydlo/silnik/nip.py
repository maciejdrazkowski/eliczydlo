"""NIP: sprawdzenie cyfry kontrolnej dla numeru wpisanego przez użytkownika.

Moduł stoi w silniku, bo nowy program nie importuje `eliczydlo.core`. Wejście, które przyjmuje NIP firmy,
samo odrzuca zły kształt i zły numer, a odczyt istniejącej firmy tej funkcji nie używa.
"""

from __future__ import annotations

_WAGI_NIP = (6, 5, 7, 2, 3, 4, 5, 6, 7)


def suma_kontrolna_ok(nip: str) -> bool:
    """Czy dziesięć cyfr NIP przechodzi sumę kontrolną.

    Reszta z sumy iloczynów cyfr i wag przez 11 musi być równa dziesiątej cyfrze. Reszta 10 nie ma
    cyfry, która by ją spełniała, więc taki NIP jest zły zawsze.
    """
    if len(nip) != 10 or not nip.isascii() or not nip.isdigit():
        return False
    reszta = sum(int(cyfra) * waga for cyfra, waga in zip(nip, _WAGI_NIP)) % 11
    return reszta != 10 and reszta == int(nip[9])
