"""NIP: sprawdzenie cyfry kontrolnej dla numeru wpisanego przez użytkownika.

Moduł stoi w silniku, bo nowy program nie importuje `eliczydlo.core`. Wejście, które przyjmuje NIP firmy,
samo odrzuca zły kształt i zły numer, a odczyt istniejącej firmy tej funkcji nie używa.
"""

from __future__ import annotations

_WAGI_NIP = (6, 5, 7, 2, 3, 4, 5, 6, 7)


def suma_kontrolna_ok(nip: str) -> bool:
    """Czy dziesięć cyfr NIP przechodzi sumę kontrolną.

    Reszta z sumy iloczynów cyfr i wag przez 11 musi być równa dziesiątej cyfrze. Reszta 10 nie ma
    cyfry, która by ją spełniała, więc taki NIP jest zły zawsze. Numer z samych zer odpada, choć suma
    zer daje resztę 0 i zgodną cyfrę kontrolną 0.
    """
    if len(nip) != 10 or not nip.isascii() or not nip.isdigit():
        return False
    # Ten numer nie identyfikuje żadnej firmy. Same zera dają resztę 0, więc bez tej gałęzi przeszedłby sumę kontrolną.
    if nip == "0000000000":
        return False
    reszta = sum(int(cyfra) * waga for cyfra, waga in zip(nip, _WAGI_NIP)) % 11
    return reszta != 10 and reszta == int(nip[9])
