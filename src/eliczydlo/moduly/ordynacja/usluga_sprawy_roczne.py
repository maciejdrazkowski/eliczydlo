"""Sprawy roczne z wszystkich źródeł. Odmowa albo błąd jednego źródła nie zatrzymuje pozostałych."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date

from eliczydlo.moduly.ordynacja.dane_sprawy_roczne import (
    GrupaRoczna,
    NieSprawdzonyModul,
    PokazSprawyRoczne,
    SprawaRoczna,
    WierszRoczny,
    WynikSprawRocznych,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy

_LOG = logging.getLogger(__name__)

# Kolejność z tej krotki to kolejność odpytywania źródeł. Na liście są tylko moduły z własną usługą
# `sprawy_roczne`: brakujący import jednego źródła zrywa odpytywanie wszystkich pozostałych.
ZRODLA_ROCZNE: tuple[str, ...] = ()

KOD_ROK_PRZED_FIRMA = "ordynacja.rok_przed_firma"
KOD_ROK_PRZYSZLY = "ordynacja.rok_przyszly"
KOD_MODUL_BLAD = "ordynacja.modul_blad"

# Kody tego pliku. Kod błędu źródła jest w rejestrze terminów, więc tu się go nie powtarza.
KODY_ODMOW: tuple[str, ...] = (KOD_ROK_PRZED_FIRMA, KOD_ROK_PRZYSZLY)

type ZrodloRoczne = Callable[[Kontekst, int], tuple[SprawaRoczna, ...]]

_KOLEJNOSC_GRUP: dict[GrupaRoczna, int] = {grupa: indeks for indeks, grupa in enumerate(GrupaRoczna)}


def _zrodlo(modul: str) -> ZrodloRoczne:
    # Import w każdej gałęzi: moduł tematyczny może przez ordynację dojść do tej usługi, a import na górze zamknąłby pętlę.
    match modul:
        case "ksiegi":
            from eliczydlo.moduly.ksiegi.usluga_sprawy_roczne import sprawy_roczne as sprawy_ksiegi

            return sprawy_ksiegi
        case "kpir":
            from eliczydlo.moduly.kpir.usluga_sprawy_roczne import sprawy_roczne as sprawy_kpir

            return sprawy_kpir
        case "ryczalt":
            from eliczydlo.moduly.ryczalt.usluga_sprawy_roczne import sprawy_roczne as sprawy_ryczalt

            return sprawy_ryczalt
        case "pit":
            from eliczydlo.moduly.pit.usluga_sprawy_roczne import sprawy_roczne as sprawy_pit

            return sprawy_pit
        case "cit":
            from eliczydlo.moduly.cit.usluga_sprawy_roczne import sprawy_roczne as sprawy_cit

            return sprawy_cit
        case "place":
            from eliczydlo.moduly.place.usluga_sprawy_roczne import sprawy_roczne as sprawy_place

            return sprawy_place
        case _:
            raise RuntimeError(f"Nieznane źródło spraw rocznych: {modul}")


def _sprawdz_rok(k: Kontekst, rok: int, dzis: date) -> None:
    poczatek_firmy = min(okres.okno.od for okres in k.firma.okresy)
    if rok < poczatek_firmy.year:
        raise Odmowa(
            KOD_ROK_PRZED_FIRMA,
            f"Firma w {rok} jeszcze nie działała.",
            "Wybierz późniejszy rok.",
            pole="rok",
        )
    if rok > dzis.year:
        raise Odmowa(
            KOD_ROK_PRZYSZLY,
            f"Rok {rok} jeszcze się nie zaczął.",
            "Wybierz bieżący albo zakończony rok.",
            pole="rok",
        )


def _spolka_cywilna(k: Kontekst, rok: int) -> bool:
    # Wystarczy, że firma była spółką cywilną choć część roku, bo jej zeznania rozlicza się osobno.
    poczatek, koniec = date(rok, 1, 1), date(rok, 12, 31)
    return any(
        okres.cechy.forma is Forma.SPOLKA_CYWILNA
        and okres.okno.od <= koniec
        and (okres.okno.do is None or okres.okno.do >= poczatek)
        for okres in k.firma.okresy
    )


def _klucz_sortowania(sprawa: SprawaRoczna) -> tuple[int, bool, date, str]:
    # Sprawa bez terminu idzie na koniec swojej grupy, a z terminem rośnie według dnia.
    dzien = sprawa.termin.dzien if sprawa.termin is not None else date.max
    return (_KOLEJNOSC_GRUP[sprawa.grupa], sprawa.termin is None, dzien, sprawa.nazwa)


def _adres(operacja: str) -> str:
    if not operacja:
        return ""
    modul, _, nazwa = operacja.partition(".")
    if not modul or not nazwa:
        raise ValueError(f"Klucz operacji sprawy nie ma postaci modul.nazwa: {operacja!r}")
    return f"/op/{modul}/{nazwa}"


def _wiersz(id_: int, sprawa: SprawaRoczna) -> WierszRoczny:
    return WierszRoczny(
        id=id_,
        sprawa=sprawa,
        nazwa=sprawa.nazwa,
        stan=sprawa.stan,
        termin=None if sprawa.termin is None else sprawa.termin.dzien,
        braki=" ".join(odmowa.komunikat for odmowa in sprawa.braki),
        adres=_adres(sprawa.operacja),
        dopisek="Tego nie da się cofnąć." if sprawa.nieodwracalna else "",
    )


def sprawy_roczne(k: Kontekst, p: PokazSprawyRoczne) -> WynikSprawRocznych:
    dzis = k.zegar.dzis()
    _sprawdz_rok(k, p.rok, dzis)

    sprawy: list[SprawaRoczna] = []
    niesprawdzone: list[NieSprawdzonyModul] = []
    for modul in ZRODLA_ROCZNE:
        zrodlo = _zrodlo(modul)
        try:
            sprawy.extend(zrodlo(k, p.rok))
        except Odmowa as odmowa:
            niesprawdzone.append(
                NieSprawdzonyModul(id=len(niesprawdzone) + 1, modul=modul, powod=odmowa.opis())
            )
        except Exception:
            # Treść wyjątku zostaje w logu. Użytkownik dostaje kod, bo wyjątek może nieść dane firmy.
            _LOG.exception("Sprawy roczne: moduł %s zawiódł", modul)
            powod = OpisOdmowy(
                kod=KOD_MODUL_BLAD,
                komunikat="Program nie sprawdził tych spraw.",
                co_dalej="Spróbuj ponownie. Jeśli błąd wraca, zgłoś go.",
                pole=None,
                przepisy=(),
            )
            niesprawdzone.append(NieSprawdzonyModul(id=len(niesprawdzone) + 1, modul=modul, powod=powod))

    wiersze = tuple(_wiersz(id_, sprawa) for id_, sprawa in enumerate(sorted(sprawy, key=_klucz_sortowania), start=1))

    uwagi: list[str] = []
    if p.rok == dzis.year:
        uwagi.append(f"Rok {p.rok} jeszcze trwa. Pełna lista będzie po jego zakończeniu.")
    if _spolka_cywilna(k, p.rok):
        uwagi.append("Zeznania wspólników rozlicza się osobno.")
    if niesprawdzone:
        uwagi.append("Lista może być niepełna.")
    return WynikSprawRocznych(wiersze=wiersze, niesprawdzone=tuple(niesprawdzone), uwagi=tuple(uwagi))
