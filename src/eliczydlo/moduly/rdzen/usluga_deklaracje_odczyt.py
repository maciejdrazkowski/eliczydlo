"""Odczyty deklaracji: kwoty z obliczenia i treść zapisanego pliku. Nic nie zapisuje.

SQL idzie przez `baza_zlozenia`. Plik czyta się z katalogu plików firmy, a skrót sprawdza się przy każdym odczycie.
"""

from __future__ import annotations

import hashlib

from eliczydlo.moduly.rdzen import baza_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import Deklaracja
from eliczydlo.silnik.baza.obliczenie import KwotaZapisana, kwoty_obliczenia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa

KODY_ODMOW: tuple[str, ...] = ("rdzen.plik_uszkodzony",)


def deklaracja_albo_odmowa(k: Kontekst, deklaracja_id: int) -> Deklaracja:
    wynik = baza_zlozenia.deklaracja(k.conn, deklaracja_id)
    if wynik is None:
        raise Odmowa(
            kod="rdzen.deklaracji_nie_ma",
            komunikat="Nie ma takiej deklaracji.",
            co_dalej="Wybierz ją z listy.",
            pole="deklaracja_id",
        )
    return wynik


def kwoty_deklaracji(k: Kontekst, deklaracja_id: int) -> tuple[KwotaZapisana, ...]:
    deklaracja = deklaracja_albo_odmowa(k, deklaracja_id)
    # Deklaracja przeniesiona ze starego programu może nie mieć obliczenia, wtedy nie ma czego pokazać.
    if deklaracja.obliczenie_id is None:
        return ()
    return kwoty_obliczenia(k.conn, deklaracja.obliczenie_id)


def tresc_pliku(k: Kontekst, plik_id: int) -> bytes | None:
    wiersz = baza_zlozenia.plik_po_id(k.conn, plik_id)
    if wiersz is None:
        return None
    klucz, sha256 = wiersz
    sciezka = k.katalog_plikow / klucz
    if not sciezka.is_file():
        return None
    tresc = sciezka.read_bytes()
    if hashlib.sha256(tresc).hexdigest() != sha256:
        raise Odmowa(
            kod="rdzen.plik_uszkodzony",
            komunikat="Zapisany plik zmienił się na dysku.",
            co_dalej="Odtwórz pliki z kopii.",
        )
    return tresc
