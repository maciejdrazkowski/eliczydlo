"""Tytuł przelewu za kilka faktur zakupu z KSeF (art. 108g ust. 1 ustawy o VAT).

Jeden przelew za kilka faktur ustrukturyzowanych niesie w tytule numer KSeF każdej faktury
albo identyfikator zbiorczy nadany przez KSeF. Identyfikator wolno użyć tylko wtedy, gdy
obejmuje dokładnie te faktury, które płacimy, bo inaczej tytuł opisywałby płatność, której
nie ma. Gdy identyfikatora nie ma w bazie, tytuł niesie numery KSeF wszystkich faktur,
a zdanie mówi, skąd wziąć identyfikator.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from eliczydlo.bledy import NieprawidloweDaneError

_POLECENIE_POBRANIA = "ksef pull"


@dataclass(frozen=True)
class TytulZbiorczy:
    #: Pusty, gdy numery KSeF nie mieszczą się w polu tytułu; `zdanie` mówi wtedy, co zrobić.
    tytul: str
    #: Identyfikator zbiorczy z KSeF, gdy obejmuje dokładnie te faktury. `None`, gdy
    #: tytuł niesie numery KSeF.
    identyfikator: str | None
    #: Zdanie dla człowieka: co trafiło do tytułu i co zrobić, żeby był identyfikator.
    zdanie: str


#: Pole tytułu przelewu krajowego: 4 wiersze po 35 znaków.
_TYTUL_MAKS_ZNAKOW = 140


def tytul_za_faktury(conn: sqlite3.Connection, nr_ksef: Sequence[str]) -> TytulZbiorczy:
    """Tytuł jednego przelewu za `nr_ksef` faktur jednego dostawcy.

    Odmowa (`NieprawidloweDaneError`), gdy faktur jest mniej niż dwie, brakuje którejś w
    bazie albo faktury pochodzą od różnych dostawców. Taki przelew to inna płatność i
    program nie zgaduje, do której faktury ma należeć."""
    numery = sorted(set(nr_ksef))
    if len(numery) < 2:
        raise NieprawidloweDaneError(
            "Przelew zbiorczy dotyczy co najmniej dwóch faktur.", kod="bank.zbiorczy_za_malo_faktur"
        )
    znaki = ", ".join("?" for _ in numery)
    wiersze = conn.execute(
        f"SELECT nr_ksef, sprzedawca_nip FROM faktura_zakupu WHERE nr_ksef IN ({znaki})", numery
    ).fetchall()
    znalezione = {w[0] for w in wiersze}
    brakujace = [n for n in numery if n not in znalezione]
    if brakujace:
        raise NieprawidloweDaneError(
            f"Faktur KSeF {', '.join(brakujace)} nie ma w bazie, więc nie wiadomo, od kogo są.",
            kod="bank.zbiorczy_brak_faktury",
        )
    dostawcy = {w[1] for w in wiersze}
    if len(dostawcy) != 1 or None in dostawcy:
        raise NieprawidloweDaneError(
            "Przelew zbiorczy obejmuje faktury jednego dostawcy. Faktury od różnych dostawców "
            "płać osobnymi przelewami.",
            kod="bank.zbiorczy_rozni_dostawcy",
        )

    kandydaci = [
        w[0]
        for w in conn.execute(
            f"""
            SELECT identyfikator FROM ksef_identyfikator_zbiorczy
             WHERE nr_ksef IN ({znaki})
             GROUP BY identyfikator
            HAVING COUNT(DISTINCT nr_ksef) = ?
             ORDER BY identyfikator
            """,
            [*numery, len(numery)],
        ).fetchall()
    ]
    wiekszy: str | None = None
    for identyfikator in kandydaci:
        czlonkowie = sorted(
            w[0]
            for w in conn.execute(
                "SELECT nr_ksef FROM ksef_identyfikator_zbiorczy WHERE identyfikator = ?",
                (identyfikator,),
            ).fetchall()
        )
        if czlonkowie == numery:
            return TytulZbiorczy(
                tytul=f"Identyfikator zbiorczy KSeF {identyfikator}",
                identyfikator=identyfikator,
                zdanie=(
                    f"Identyfikator zbiorczy {identyfikator} obejmuje dokładnie te "
                    f"{len(numery)} faktury."
                ),
            )
        wiekszy = identyfikator

    tytul = "Za faktury KSeF: " + "; ".join(numery)
    if len(tytul) > _TYTUL_MAKS_ZNAKOW:
        return TytulZbiorczy(
            tytul="",
            identyfikator=None,
            zdanie=(
                f"Numery KSeF {len(numery)} faktur nie mieszczą się w tytule przelewu ({_TYTUL_MAKS_ZNAKOW} znaków). "
                "Zapłać najwyżej trzy faktury jednym przelewem albo wygeneruj dla wszystkich identyfikator zbiorczy "
                "poleceniem `ksef identyfikator-zbiorczy`."
            ),
        )
    if wiekszy is not None:
        zdanie = (
            f"Identyfikator zbiorczy {wiekszy} obejmuje inne faktury niż płacone, więc tytuł niesie "
            "numery KSeF. Przelew za te faktury wymaga identyfikatora obejmującego dokładnie je."
        )
    else:
        zdanie = (
            "Identyfikatora zbiorczego dla tych faktur nie ma w bazie, więc tytuł niesie numery KSeF. "
            f"Jeśli dostawca identyfikator już wygenerował, pobierze go polecenie `{_POLECENIE_POBRANIA}`; "
            "inaczej wygeneruj go poleceniem `ksef identyfikator-zbiorczy`."
        )
    return TytulZbiorczy(tytul=tytul, identyfikator=None, zdanie=zdanie)
