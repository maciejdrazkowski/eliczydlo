"""Szukanie wpisu, do kt\u00f3rego przypina si\u0119 dokument. Ka\u017cdy cel czyta sw\u00f3j modu\u0142, a rdzen sam czyta wp\u0142aty i umowy.

Faktury i wyci\u0105g oddaj\u0105 w\u0142asne wyniki z tym samym kszta\u0142tem `TrafienieWpisu`, wi\u0119c kolejno\u015b\u0107 i obcinanie do
`limit` robi modu\u0142 w\u0142a\u015bciciela. Dla wp\u0142at i um\u00f3w kolejno\u015b\u0107 liczy si\u0119 tu, wed\u0142ug tych samych kryteri\u00f3w.
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.bank import usluga_odczyt as bank_odczyt
from eliczydlo.moduly.faktury import usluga_odczyt as faktury_odczyt
from eliczydlo.moduly.rdzen import baza_dokumenty, baza_zapisy
from eliczydlo.moduly.rdzen.dane_dokumenty import (
    CelDokumentu,
    ListaTrafien,
    SzukajWpisu,
    TrafienieWpisu,
    WierszTrafienia,
)
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajZapisu
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.szukaj_puste",
    "rdzen.cel_niedostepny",
)


def wpis_szukaj(k: Kontekst, p: SzukajWpisu) -> ListaTrafien:
    trafienia = szukaj_wpisu(k, p)
    wiersze = tuple(WierszTrafienia(id=t.wiersz_id, trafienie=t) for t in trafienia)
    # Pełna lista mogła być dłuższa, więc przy pełnym limicie mówimy, jak ją zawęzić.
    uwagi = (
        (f"Pokazuj\u0119 pierwsze {p.limit}. Doprecyzuj numer, kwot\u0119 albo dat\u0119.",)
        if len(wiersze) >= p.limit
        else ()
    )
    return ListaTrafien(wiersze=wiersze, uwagi=uwagi)


def szukaj_wpisu(k: Kontekst, p: SzukajWpisu) -> tuple[TrafienieWpisu, ...]:
    tekst = _tekst(p.tekst)
    if tekst is None and p.kwota is None and p.dzien is None:
        raise Odmowa(
            kod="rdzen.szukaj_puste",
            komunikat="Podaj numer, kwotę albo datę.",
            co_dalej="Uzupełnij jedno z pól.",
            pole="tekst",
        )
    q = dataclasses.replace(p, tekst=tekst)
    match q.cel:
        case CelDokumentu.FAKTURA_SPRZEDAZY | CelDokumentu.FAKTURA_ZAKUPU:
            return faktury_odczyt.wpisy_do_dokumentu(k, q)
        case CelDokumentu.WYCIAG:
            return bank_odczyt.wpisy_do_dokumentu(k, q)
        case CelDokumentu.SRODEK_TRWALY:
            raise _cel_niedostepny(q.cel)
        case CelDokumentu.WPLATA | CelDokumentu.UMOWA:
            wszystkie = _wiersze_rdzenia(k, q.cel)
            return tuple(sorted(wszystkie, key=lambda t: _klucz(q, t))[: q.limit])
        case _ as nieznany:
            assert_never(nieznany)


def wpis_dokumentu(k: Kontekst, cel: CelDokumentu, wiersz_id: int) -> TrafienieWpisu | None:
    """Ten sam wpis co w wyszukiwaniu. Brak wpisu to `None`."""
    match cel:
        case CelDokumentu.FAKTURA_SPRZEDAZY | CelDokumentu.FAKTURA_ZAKUPU:
            return faktury_odczyt.wpis_dokumentu(k, cel, wiersz_id)
        case CelDokumentu.WYCIAG:
            return bank_odczyt.wpis_dokumentu(k, cel, wiersz_id)
        case CelDokumentu.SRODEK_TRWALY:
            raise _cel_niedostepny(cel)
        case CelDokumentu.WPLATA | CelDokumentu.UMOWA:
            return next((t for t in _wiersze_rdzenia(k, cel) if t.wiersz_id == wiersz_id), None)
        case _ as nieznany:
            assert_never(nieznany)


def _wiersze_rdzenia(k: Kontekst, cel: CelDokumentu) -> tuple[TrafienieWpisu, ...]:
    if cel is CelDokumentu.UMOWA:
        return tuple(
            TrafienieWpisu(
                cel=CelDokumentu.UMOWA,
                wiersz_id=umowa_id,
                numer=numer or "",
                opis=nazwa,
                dzien=None,
                kwota=None,
                zaksiegowany=False,
            )
            for umowa_id, nazwa, numer in baza_dokumenty.umowy_czynne(k.conn)
        )
    # Storno i wpis skorygowany przez storno nie są czynnymi wpłatami, tak jak w zapisach rdzenia.
    wiersze = baza_zapisy.wplaty_wiersze(k.conn)
    stornowane = {w.koryguje_id for w in wiersze if w.rodzaj_zapisu is RodzajZapisu.STORNO}
    return tuple(
        TrafienieWpisu(
            cel=CelDokumentu.WPLATA,
            wiersz_id=w.id,
            numer="",
            opis=f"Wpłata: {w.rodzaj}, okres {w.okres}",
            dzien=w.data,
            kwota=abs(w.kwota),
            zaksiegowany=False,
        )
        for w in wiersze
        if w.rodzaj_zapisu is not RodzajZapisu.STORNO and w.id not in stornowane
    )


def _klucz(p: SzukajWpisu, t: TrafienieWpisu) -> tuple[int, int, int, Decimal, int, int]:
    # Kolejność jak w wyciągu: numer równy tekstowi, numer zawiera tekst, różnica kwoty, różnica dni, id.
    tekst = p.tekst
    numer_rowny = 0 if tekst is None or t.numer == tekst else 1
    zawiera = 0 if tekst is None or any(tekst in pole for pole in (t.numer, t.opis)) else 1
    if p.kwota is None or t.kwota is None:
        brak_kwoty, roznica_kwoty = 1, Decimal(0)
    else:
        brak_kwoty, roznica_kwoty = 0, abs(t.kwota - p.kwota)
    roznica_dni = 0
    if p.dzien is not None and t.dzien is not None:
        roznica_dni = abs((t.dzien - p.dzien).days)
    return numer_rowny, zawiera, brak_kwoty, roznica_kwoty, roznica_dni, t.wiersz_id


def _tekst(tekst: str | None) -> str | None:
    if tekst is None or not tekst.strip():
        return None
    return tekst.strip()


def _cel_niedostepny(cel: CelDokumentu) -> Odmowa:
    return Odmowa(
        kod="rdzen.cel_niedostepny",
        komunikat="Do tego rodzaju wpisu nie da się jeszcze przypiąć skanu.",
        co_dalej="Zostaw dokument bez wpisu.",
        pole="cel",
    )
