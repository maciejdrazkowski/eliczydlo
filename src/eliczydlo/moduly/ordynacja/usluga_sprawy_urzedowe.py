"""Wspólna lista spraw urzędowych z sześciu źródeł. Odmowa albo błąd jednego źródła nie zatrzymuje pozostałych."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date

from eliczydlo.moduly.ordynacja import (
    usluga_decyzja,
    usluga_interpretacja,
    usluga_kontrola_kas,
    usluga_mdr,
    usluga_pelnomocnictwo,
    usluga_pisma,
    usluga_postepowania,
)
from eliczydlo.moduly.ordynacja.dane_decyzja import DecyzjaNaLiscie
from eliczydlo.moduly.ordynacja.dane_interpretacja import InterpretacjaNaLiscie
from eliczydlo.moduly.ordynacja.dane_mdr import RodzajMdr, StanMdr
from eliczydlo.moduly.ordynacja.dane_pelnomocnictwo import Pelnomocnictwo
from eliczydlo.moduly.ordynacja.dane_pisma import StanPisma
from eliczydlo.moduly.ordynacja.dane_postepowania import PokazPostepowania, Postepowanie, RodzajPostepowania
from eliczydlo.moduly.ordynacja.dane_sprawy_urzedowe import (
    CzynnoscSprawy,
    NieSprawdzonyRodzaj,
    PokazSprawyUrzedowe,
    RodzajSprawy,
    SprawaUrzedowa,
    StanSprawy,
    LiczbaRodzaju,
    WynikSprawUrzedowych,
)
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres

_LOG = logging.getLogger(__name__)

KOD_MODUL_BLAD = "ordynacja.modul_blad"
_POWOD_BLEDU = OpisOdmowy(
    kod=KOD_MODUL_BLAD,
    komunikat="Program nie sprawdził tych spraw.",
    co_dalej="Spróbuj ponownie. Jeśli błąd wraca, zgłoś go.",
    pole=None,
    przepisy=(),
)

# Powody blokad są podpowiedzią na liście. Operacja sprawdza warunek jeszcze raz przy zapisie.
_ZAKONCZONA = "Ta sprawa jest już zakończona."
_TRWA = "Ta sprawa jeszcze trwa."
_ODBIOR_ZAPISANY = "Dzień odbioru jest już zapisany."
_TYLKO_UNIKANIE = "To dotyczy tylko postępowania o unikanie opodatkowania."
_RATA_ZAPLACONA = "Z tej decyzji zapłacono już ratę."
_PRZEKAZANA = "Ta informacja jest już przekazana."
_NIE_PRZEKAZANA = "Ta informacja nie jest jeszcze przekazana."

_OPIS_RODZAJU_MDR: dict[RodzajMdr, str] = {
    RodzajMdr.SCHEMAT: "Schemat podatkowy",
    RodzajMdr.STOSOWANIE: "Stosowanie schematu",
}
_KOLEJNOSC_RODZAJOW: dict[RodzajSprawy, int] = {rodzaj: indeks for indeks, rodzaj in enumerate(RodzajSprawy)}


@dataclass(frozen=True, slots=True)
class _Zebrane:
    sprawy: tuple[SprawaUrzedowa, ...]
    uwagi: tuple[str, ...] = ()


def _data(dzien: date) -> str:
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _okres_tekst(okres: Okres) -> str:
    if okres == Okres.rok(okres.od.year):
        return f"rok {okres.od.year}"
    return f"od {_data(okres.od)} do {_data(okres.do)}"


def _stan(
    otwarta: bool,
    termin: date | None,
    dzis: date,
    *,
    do_uzupelnienia: bool = False,
    moze_po_terminie: bool = True,
) -> StanSprawy:
    # Kolejność jak w opisie: sprawa zamknięta nie dostaje ostrzeżeń, a pismo bez dnia doręczenia nie jest jeszcze po terminie.
    if not otwarta:
        return StanSprawy.ZAKONCZONA
    if do_uzupelnienia:
        return StanSprawy.DO_UZUPELNIENIA
    if moze_po_terminie and termin is not None and termin < dzis:
        return StanSprawy.PO_TERMINIE
    return StanSprawy.OTWARTA


def _klucz(sprawa: SprawaUrzedowa) -> tuple[bool, bool, date, int, int]:
    # Otwarte idą przed zakończonymi, z terminem rosnąco, a bez terminu na końcu swojej grupy.
    return (
        not sprawa.otwarta,
        sprawa.termin is None,
        sprawa.termin or date.max,
        _KOLEJNOSC_RODZAJOW[sprawa.rodzaj],
        sprawa.wpis_id,
    )


def _liczba(rodzaj: RodzajSprawy, sprawy: tuple[SprawaUrzedowa, ...]) -> LiczbaRodzaju:
    dla_rodzaju = tuple(sprawa for sprawa in sprawy if sprawa.rodzaj is rodzaj)
    return LiczbaRodzaju(
        rodzaj=rodzaj,
        otwarte=sum(1 for sprawa in dla_rodzaju if sprawa.otwarta),
        wszystkie=len(dla_rodzaju),
    )


def _pisma(k: Kontekst, dzis: date) -> _Zebrane:
    return _Zebrane(tuple(_z_pisma(pismo, dzis) for pismo in usluga_pisma.pisma(k)))


def _z_pisma(pismo: StanPisma, dzis: date) -> SprawaUrzedowa:
    otwarta = pismo.odpowiedziano is None and pismo.zalatwiono is None
    zamknieta = "" if otwarta else _ZAKONCZONA
    return SprawaUrzedowa(
        id=0,
        rodzaj=RodzajSprawy.PISMO,
        wpis_id=pismo.id,
        organ=pismo.organ,
        znak=pismo.znak,
        opis="Odpowiedz na pismo" if pismo.odpowiedz_do is not None else "Pismo bez terminu odpowiedzi",
        stan=_stan(otwarta, pismo.odpowiedz_do, dzis, do_uzupelnienia=pismo.doreczono is None),
        termin=pismo.odpowiedz_do,
        otwarta=otwarta,
        czynnosci=(
            CzynnoscSprawy(
                "ordynacja.pismo_odbierz",
                "Dzień odbioru",
                "pismo_id",
                _ODBIOR_ZAPISANY if pismo.doreczono is not None else "",
            ),
            CzynnoscSprawy("ordynacja.pismo_odpowiedz", "Odpowiedz", "pismo_id", zamknieta),
            CzynnoscSprawy("ordynacja.pismo_zalatw", "Załatw bez odpowiedzi", "pismo_id", zamknieta),
            CzynnoscSprawy("ordynacja.pismo_wycofaj", "Wycofaj", "id", ""),
        ),
    )


def _postepowania(k: Kontekst, dzis: date) -> _Zebrane:
    lista = usluga_postepowania.lista_postepowan(k, PokazPostepowania())
    return _Zebrane(tuple(_z_postepowania(k, wpis, dzis) for wpis in lista.wiersze), lista.uwagi)


def _z_postepowania(k: Kontekst, wpis: Postepowanie, dzis: date) -> SprawaUrzedowa:
    otwarta = wpis.zakonczono is None
    czynnosci = [
        CzynnoscSprawy(
            "ordynacja.postepowanie_zakoncz",
            "Zakończ",
            "postepowanie_id",
            "" if otwarta else _ZAKONCZONA,
        ),
        CzynnoscSprawy("ordynacja.postepowanie_wznow", "Wznów", "postepowanie_id", _TRWA if otwarta else ""),
        CzynnoscSprawy(
            "ordynacja.postepowanie_doreczenie",
            "Zapisz doręczenie zawiadomienia",
            "postepowanie_id",
            "" if wpis.rodzaj is RodzajPostepowania.UNIKANIE else _TYLKO_UNIKANIE,
        ),
        CzynnoscSprawy("ordynacja.postepowanie_wycofaj", "Wycofaj", "postepowanie_id", ""),
    ]
    # Kontrola celno-skarbowa nie jest na tej liście, więc przy tym samym podatku i okresie wiersz tylko odsyła do niej.
    if usluga_kontrola_kas.kontrole_kas(k, wpis.podatek, wpis.okres):
        czynnosci.append(CzynnoscSprawy("ordynacja.kontrole_kas", "Kontrola celno-skarbowa", "", ""))
    return SprawaUrzedowa(
        id=0,
        rodzaj=RodzajSprawy.KONTROLA,
        wpis_id=wpis.id,
        organ=wpis.organ,
        znak="",
        opis=(
            f"{usluga_postepowania.nazwa_rodzaju(wpis.rodzaj)}, {wpis.podatek.value}, {_okres_tekst(wpis.okres)}"
        ),
        stan=_stan(otwarta, None, dzis),
        termin=None,
        otwarta=otwarta,
        czynnosci=tuple(czynnosci),
    )


def _decyzje(k: Kontekst, dzis: date) -> _Zebrane:
    wynik = usluga_decyzja.decyzje(k)
    return _Zebrane(tuple(_z_decyzji(decyzja, dzis) for decyzja in wynik.wiersze), wynik.uwagi)


def _z_decyzji(decyzja: DecyzjaNaLiscie, dzis: date) -> SprawaUrzedowa:
    otwarta = decyzja.nastepna_rata is not None
    return SprawaUrzedowa(
        id=0,
        rodzaj=RodzajSprawy.DECYZJA,
        wpis_id=decyzja.id,
        # Składki płaci ZUS, a reszta podatków idzie do urzędu skarbowego.
        organ="ZUS" if decyzja.rodzaj is RodzajUlgi.SKLADKA else "Urząd skarbowy",
        znak="",
        opis=f"Raty: zapłacono {kwota_tekst(decyzja.zaplacono)} z {kwota_tekst(decyzja.kwota)}",
        stan=_stan(otwarta, decyzja.nastepna_rata, dzis),
        termin=decyzja.nastepna_rata,
        otwarta=otwarta,
        czynnosci=(
            CzynnoscSprawy("ordynacja.decyzje", "Pokaż decyzje", "", ""),
            CzynnoscSprawy(
                "ordynacja.decyzja_wycofaj",
                "Wycofaj decyzję",
                "decyzja_id",
                _RATA_ZAPLACONA if decyzja.zaplacono > 0 else "",
            ),
        ),
    )


def _interpretacje(k: Kontekst, dzis: date) -> _Zebrane:
    return _Zebrane(tuple(_z_interpretacji(wniosek, dzis) for wniosek in usluga_interpretacja.interpretacje(k)))


def _z_interpretacji(wniosek: InterpretacjaNaLiscie, dzis: date) -> SprawaUrzedowa:
    # Termin wydania liczy się tylko przy wniosku, na który organ jeszcze nie wydał odpowiedzi.
    termin = wniosek.wydac_do if wniosek.wydano is None else None
    zamknieta = "" if wniosek.otwarta else _ZAKONCZONA
    return SprawaUrzedowa(
        id=0,
        rodzaj=RodzajSprawy.INTERPRETACJA,
        wpis_id=wniosek.id,
        organ="",
        znak=wniosek.znak,
        opis=wniosek.zakres,
        stan=_stan(wniosek.otwarta, termin, dzis),
        termin=termin,
        otwarta=wniosek.otwarta,
        czynnosci=(
            CzynnoscSprawy("ordynacja.interpretacja_uzupelnij", "Uzupełnij", "id", zamknieta),
            CzynnoscSprawy("ordynacja.interpretacja_zamknij", "Zamknij bez wydania", "id", zamknieta),
            CzynnoscSprawy("ordynacja.interpretacja_wycofaj", "Wycofaj", "id", ""),
        ),
    )


def _schematy(k: Kontekst, dzis: date) -> _Zebrane:
    return _Zebrane(tuple(_z_schematu(schemat, dzis) for schemat in usluga_mdr.mdr(k)))


def _z_schematu(schemat: StanMdr, dzis: date) -> SprawaUrzedowa:
    otwarta = schemat.przekazano is None
    termin = schemat.przekaz_do if otwarta else None
    przekazano = not otwarta
    opis = _OPIS_RODZAJU_MDR[schemat.rodzaj]
    if schemat.nsp is not None:
        opis = f"{opis}, NSP {schemat.nsp}"
    return SprawaUrzedowa(
        id=0,
        rodzaj=RodzajSprawy.SCHEMAT,
        wpis_id=schemat.id,
        organ="",
        znak="",
        opis=opis,
        stan=_stan(otwarta, termin, dzis),
        termin=termin,
        otwarta=otwarta,
        czynnosci=(
            CzynnoscSprawy("ordynacja.mdr_przekazano", "Zapisz dzień przekazania", "id", _PRZEKAZANA if przekazano else ""),
            CzynnoscSprawy(
                "ordynacja.mdr_potwierdzenie",
                "Zapisz potwierdzenie",
                "id",
                "" if przekazano else _NIE_PRZEKAZANA,
            ),
            CzynnoscSprawy(
                "ordynacja.mdr_popraw",
                "Popraw przekazaną informację",
                "id",
                "" if przekazano else _NIE_PRZEKAZANA,
            ),
            CzynnoscSprawy("ordynacja.mdr_wycofaj", "Wycofaj", "id", _PRZEKAZANA if przekazano else ""),
        ),
    )


def _pelnomocnictwa(k: Kontekst, dzis: date) -> _Zebrane:
    return _Zebrane(tuple(_z_pelnomocnictwa(pelnomocnictwo, dzis) for pelnomocnictwo in usluga_pelnomocnictwo.pelnomocnictwa(k, dzis)))


def _z_pelnomocnictwa(pelnomocnictwo: Pelnomocnictwo, dzis: date) -> SprawaUrzedowa:
    # Źródło oddaje tylko pełnomocnictwa czynne w tym dniu, więc każde jest otwarte i nie wpada w stan po terminie.
    return SprawaUrzedowa(
        id=0,
        rodzaj=RodzajSprawy.PELNOMOCNICTWO,
        wpis_id=pelnomocnictwo.id,
        organ="",
        znak="",
        opis=f"{pelnomocnictwo.pelnomocnik}, {pelnomocnictwo.zakres}",
        stan=_stan(True, pelnomocnictwo.skutek_do, dzis, moze_po_terminie=False),
        termin=pelnomocnictwo.skutek_do,
        otwarta=True,
        czynnosci=(
            CzynnoscSprawy("ordynacja.pelnomocnictwo_zakoncz", "Zakończ", "id", ""),
            CzynnoscSprawy("ordynacja.pelnomocnictwo_wycofaj", "Wycofaj", "id", ""),
        ),
    )


def sprawy_urzedowe(k: Kontekst, p: PokazSprawyUrzedowe) -> WynikSprawUrzedowych:
    dzis = k.zegar.dzis()
    # Kolejność jak w tabeli rodzajów; każde źródło woła się tu raz.
    zrodla: tuple[tuple[RodzajSprawy, Callable[[], _Zebrane]], ...] = (
        (RodzajSprawy.PISMO, lambda: _pisma(k, dzis)),
        (RodzajSprawy.KONTROLA, lambda: _postepowania(k, dzis)),
        (RodzajSprawy.DECYZJA, lambda: _decyzje(k, dzis)),
        (RodzajSprawy.INTERPRETACJA, lambda: _interpretacje(k, dzis)),
        (RodzajSprawy.SCHEMAT, lambda: _schematy(k, dzis)),
        (RodzajSprawy.PELNOMOCNICTWO, lambda: _pelnomocnictwa(k, dzis)),
    )

    sprawy: list[SprawaUrzedowa] = []
    uwagi: list[str] = []
    niesprawdzone: list[NieSprawdzonyRodzaj] = []
    for rodzaj, zrodlo in zrodla:
        try:
            zebrane = zrodlo()
        except Odmowa as odmowa:
            niesprawdzone.append(NieSprawdzonyRodzaj(id=len(niesprawdzone) + 1, rodzaj=rodzaj, powod=odmowa.opis()))
        except Exception:
            # Treść wyjątku zostaje w logu. Użytkownik dostaje kod, bo wyjątek może nieść dane firmy.
            _LOG.exception("Sprawy urzędowe: źródło %s zawiodło", rodzaj.name)
            niesprawdzone.append(NieSprawdzonyRodzaj(id=len(niesprawdzone) + 1, rodzaj=rodzaj, powod=_POWOD_BLEDU))
        else:
            sprawy.extend(zebrane.sprawy)
            uwagi.extend(zebrane.uwagi)

    wiersze = tuple(replace(sprawa, id=numer) for numer, sprawa in enumerate(sorted(sprawy, key=_klucz), start=1))
    liczby = tuple(_liczba(rodzaj, wiersze) for rodzaj in RodzajSprawy)
    if niesprawdzone:
        uwagi.append("Lista może być niepełna.")
    return WynikSprawUrzedowych(
        wiersze=wiersze,
        liczby=liczby,
        niesprawdzone=tuple(niesprawdzone),
        uwagi=tuple(uwagi),
    )
