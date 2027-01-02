"""Pliki miesiąca: numery plików z deklaracji, UPO i dokumentów w okresie, czytane z dysku z kontrolą skrótu.

Bajty idą przez `sciezka_pliku`, więc zamiana korzenia i kontrola katalogu plików firmy działają tak samo jak przy
pobieraniu pojedynczego pliku. Funkcje niczego nie zapisują.
"""

from __future__ import annotations

import hashlib

from eliczydlo.moduly.rdzen import baza_pliki_okresu
from eliczydlo.moduly.rdzen.usluga_pliki import sciezka_pliku
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik

KODY_ODMOW: tuple[str, ...] = ("rdzen.plik_zmieniony",)


def pliki_okresu(k: Kontekst, okres: Okres) -> tuple[Plik, ...]:
    """Pliki zatwierdzonych deklaracji, przyjętych UPO i dokumentów z datą w okresie.

    Kolejność to deklaracje, UPO, dokumenty, a w każdej grupie numery wierszy. Ten sam plik wchodzi raz.
    """
    numery = (
        *baza_pliki_okresu.deklaracje_plik_ids(k.conn, okres.od, okres.do),
        *baza_pliki_okresu.upo_plik_ids(k.conn, okres.od, okres.do),
        *baza_pliki_okresu.dokumenty_plik_ids(k.conn, okres.od, okres.do),
    )
    return pliki_po_id(k, numery)


def pliki_po_id(k: Kontekst, ids: tuple[int, ...]) -> tuple[Plik, ...]:
    """Pliki o podanych numerach w kolejności pierwszego wystąpienia. Powtórzone numery są pomijane.

    Treść każdego pliku z wierszem ze skrótem jest porównywana z tym skrótem. Wiersz bez skrótu pochodzi ze starego
    programu, więc nie ma do czego porównać i plik przechodzi.
    """
    return tuple(_plik(k, plik_id) for plik_id in dict.fromkeys(ids))


def _plik(k: Kontekst, plik_id: int) -> Plik:
    wiersz = baza_pliki_okresu.plik_do_odczytu(k.conn, plik_id)
    if wiersz is None:
        raise ValueError(f"Plik {plik_id} nie ma wiersza, a klucz obcy na niego wskazuje: błąd programu.")
    nazwa, typ_mime, sha256 = wiersz
    # Brak pliku na dysku zgłasza `sciezka_pliku` z kodem `rdzen.plik_brak_na_dysku`.
    tresc = sciezka_pliku(k, plik_id).read_bytes()
    if sha256 is not None and hashlib.sha256(tresc).hexdigest() != sha256:
        raise _zmieniony(nazwa)
    return Plik(nazwa=nazwa, typ_mime=typ_mime, tresc=tresc)


def _zmieniony(nazwa: str) -> Odmowa:
    return Odmowa(
        kod="rdzen.plik_zmieniony",
        komunikat=f"Plik {nazwa} zmienił się po zapisaniu.",
        co_dalej="Przywróć go z kopii.",
    )
