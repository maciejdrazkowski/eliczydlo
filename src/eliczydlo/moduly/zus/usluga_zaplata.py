"""Odczyty wpłat i złożeń ZUS: rozliczone miesiące i skutek zmiany okresu.

Czyta tylko rdzeń i termin korekty z przepisów. Wpłaty i DRA zapisuje rdzeń, więc ten plik niczego nie zapisuje.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajWplaty
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, StatusZlozenia
from eliczydlo.moduly.rdzen.usluga_osoby import osoba, osoby
from eliczydlo.moduly.rdzen.usluga_zapisy import wplaty
from eliczydlo.moduly.rdzen.usluga_zlozenia import zlozenia
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin

KLUCZ_TERMINU_KOREKTY = "zus.termin_korekty"
UWAGA_KOREKTY = "Za ten miesiąc trzeba złożyć korektę DRA w 7 dni."
RODZAJE_ZUS: tuple[str, ...] = (
    RodzajWplaty.ZUS_SPOLECZNE.value,
    RodzajWplaty.ZUS_ZDROWOTNA.value,
    RodzajWplaty.ZUS_FP_FS.value,
    RodzajWplaty.ZUS_PLATNIKA.value,
    RodzajWplaty.ZUS_BEZ_PODZIALU.value,
)
RODZAJ_DRA = "DRA"


@dataclass(frozen=True, slots=True)
class SkutekZmiany:
    do_korekty: tuple[Okres, ...]
    uwagi: tuple[str, ...]
    termin: Termin | None  # None oznacza, że nic nie trzeba korygować


@dataclass(frozen=True, slots=True)
class _Zakres:
    # `None` w wpłatach to wpłaty firmy, a `None` w `osoby_dra` oznacza DRA każdej osoby.
    osoby_wplat: tuple[int | None, ...]
    osoby_dra: tuple[int | None, ...] | None


def miesiace_rozliczone(k: Kontekst, osoba_id: int, okres: Okres) -> tuple[Okres, ...]:
    return tuple(miesiac for miesiac in okres.miesiace() if _rozliczony(k, osoba_id, miesiac))


def skutek_zmiany(k: Kontekst, osoba_id: int, okres: Okres) -> SkutekZmiany:
    do_korekty = miesiace_rozliczone(k, osoba_id, okres)
    if not do_korekty:
        return SkutekZmiany(do_korekty=(), uwagi=(), termin=None)
    # Termin liczy się od dzisiaj, bo korekta idzie po zmianie, którą użytkownik wpisuje teraz.
    termin = k.przepisy.termin(KLUCZ_TERMINU_KOREKTY, k.zegar.dzis())
    return SkutekZmiany(do_korekty=do_korekty, uwagi=(UWAGA_KOREKTY,), termin=termin)


def _rozliczony(k: Kontekst, osoba_id: int, miesiac: Okres) -> bool:
    zakres = _zakres(k, osoba_id, miesiac)
    okres = _okres_rrrr_mm(miesiac)
    # Storno i zwrot mają kwotę ujemną, więc suma wierszy to kwota faktycznie wpłacona.
    suma = sum(
        (
            wplata.kwota
            for rodzaj in RODZAJE_ZUS
            for osoba_wplat in zakres.osoby_wplat
            for wplata in wplaty(k, rodzaj, miesiac.od.year, osoba_wplat)
            if wplata.okres == okres
        ),
        Decimal(0),
    )
    if suma != 0:
        return True
    return any(
        zlozenie.status is not StatusZlozenia.ODRZUCONE
        and (zakres.osoby_dra is None or zlozenie.osoba_id in zakres.osoby_dra)
        for zlozenie in zlozenia(k, KanalZlozenia.ZUS, RODZAJ_DRA, okres)
    )


def _zakres(k: Kontekst, osoba_id: int, miesiac: Okres) -> _Zakres:
    # Forma firmy może zmienić się w roku, więc sprawdza się ją na ostatni dzień miesiąca.
    forma = k.firma.na_dzien(miesiac.do).forma
    if forma is Forma.JDG:
        # W JDG DRA składa firma, a wpłaty są od osoby i od firmy.
        return _Zakres(osoby_wplat=(osoba_id, None), osoby_dra=(None,))
    if osoba(k, osoba_id).rola is Rola.OSOBA_WSPOLPRACUJACA:
        # Rdzeń nie wie, z którym wspólnikiem ta osoba współpracuje, więc liczą się wszystkie wpłaty i DRA.
        wszystkie = tuple(o.id for o in osoby(k, None))
        return _Zakres(osoby_wplat=(None, *wszystkie), osoby_dra=None)
    # Wspólnik spółki składa DRA i płaci za siebie, więc liczy się tylko jego osoba.
    return _Zakres(osoby_wplat=(osoba_id,), osoby_dra=(osoba_id,))


def _okres_rrrr_mm(miesiac: Okres) -> str:
    return f"{miesiac.od.year:04d}-{miesiac.od.month:02d}"
