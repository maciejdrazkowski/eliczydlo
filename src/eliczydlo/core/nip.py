"""NIP: oczyszczenie zapisu i suma kontrolna. Jedno miejsce dla KPiR i podatków.

Program nie zgaduje brakującej cyfry ani nie poprawia cudzego numeru: NIP z błędną sumą
kontrolną jest odrzucany, a nie zapisywany.
"""

from __future__ import annotations

_WAGI_NIP = (6, 5, 7, 2, 3, 4, 5, 6, 7)


def oczysc(nip: str) -> str:
    """Zapis NIP bez spacji i kresek. Pusty napis zostaje pusty (brak kontrahenta)."""
    return nip.replace("-", "").replace(" ", "").strip()


def suma_kontrolna_ok(nip: str) -> bool:
    """Czy dziesięć cyfr NIP przechodzi sumę kontrolną (wagi 6,5,7,2,3,4,5,6,7; reszta z mod 11)."""
    if len(nip) != 10 or not nip.isascii() or not nip.isdigit():
        return False
    reszta = sum(int(c) * w for c, w in zip(nip, _WAGI_NIP)) % 11
    return reszta != 10 and reszta == int(nip[9])
