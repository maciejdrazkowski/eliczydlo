"""Usługa podatków lokalnych: wpis za rok w gminie, raty, zapłaty, koniec obowiązku i zobowiązania.

Zapis otwiera transakcję, sprawdza dane, zapisuje wpis i raty, a potem dopisuje do dziennika w tej samej
transakcji. Gminy porównuje się kluczem `klucz_gminy`, więc wielkość liter i spacje nie tworzą dwóch wpisów.
Zapłatę raty liczy `ordynacja.usluga.stan_dlugu`, bo spóźniona wpłata dzieli się na należność i odsetki.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.ordynacja import usluga as ordynacja_usluga
from eliczydlo.moduly.ordynacja.dane_decyzja import NosicielRat, NowaRata, Rata
from eliczydlo.moduly.ordynacja.dane_zaliczenie import StanDlugu, WplataNaDlug
from eliczydlo.moduly.ordynacja.usluga_decyzja import cofnij_raty_w_transakcji, zapisz_raty_w_transakcji
from eliczydlo.moduly.rdzen import baza_podatek_lokalny, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_podatek_lokalny import (
    BrakLokalnego,
    CofnijKoniecLokalnego,
    CofnijZaplateLokalna,
    DokumentLokalny,
    ListaLokalnych,
    PodatekLokalny,
    PokazLokalne,
    PoprawPodatekLokalny,
    RataPodatku,
    WierszLokalny,
    WpisLokalny,
    WynikLokalny,
    ZakonczPodatekLokalny,
    ZapiszPodatekLokalny,
    ZaplacRateLokalna,
    WycofajPodatekLokalny,
)
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata, Oswiadczenie, Wplata
from eliczydlo.moduly.rdzen.podstawy import PL_6_7, PL_6_9_3
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Podstawa, Termin
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.lokalny_juz_jest",
    "rdzen.lokalny_rok",
    "rdzen.lokalny_brak_rat",
    "rdzen.lokalny_termin",
    "rdzen.lokalny_suma",
    "rdzen.lokalny_kwota",
    "rdzen.lokalny_zaplacony",
    "rdzen.lokalnego_nie_ma",
    "rdzen.raty_nie_ma",
)

UWAGA_DT1 = "Podatek od pojazdów wymaga deklaracji DT-1."
_RODZAJ_KONCA = "rdzen.podatek_lokalny_koniec"
_KLUCZ_RATY = "rdzen.podatek_lokalny_rata"
_PRZEDROSTEK_ZAPLATY = "podatek_lokalny:"
_POWOD_POPRAWY = "Poprawiono wpis podatku lokalnego."


def klucz_gminy(gmina: str | None) -> str:
    # Pojedyncze spacje i wielkość liter bez znaczenia, a brak gminy to pusty klucz.
    if gmina is None:
        return ""
    return " ".join(gmina.split()).casefold()


def wybory_gmin(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    # Gminy z czynnych wpisów, bez powtórek według klucza; wpis bez gminy dostaje wyraźną etykietę.
    gminy: dict[str, str] = {}
    for wpis in baza_podatek_lokalny.czynne(k.conn):
        klucz = klucz_gminy(wpis.gmina)
        gminy.setdefault(klucz, wpis.gmina or "")
    return tuple((gmina, gmina if gmina else "Bez gminy") for gmina in gminy.values())


def zapisz(k: Kontekst, p: ZapiszPodatekLokalny) -> WynikLokalny:
    _sprawdz_rok(p.rok)
    gmina = _sprawdz_gmine(p.gmina)
    kwota_gr = _kwota_gr(p.kwota)
    nowe_raty = _raty_zapisu(p.rok, p.kwota, p.raty)
    klucz = klucz_gminy(gmina)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.podatek_lokalny_zapisz")
        if _czynny_wpis(k, p.podatek, p.rok, klucz) is not None:
            raise Odmowa(
                kod="rdzen.lokalny_juz_jest",
                komunikat="Podatek za ten rok w tej gminie jest już wpisany.",
                co_dalej="Popraw istniejący wpis.",
                pole="gmina",
            )
        wpis_id = baza_podatek_lokalny.wstaw(k.conn, k.zegar.teraz(), p.podatek, p.rok, p.dokument, gmina, kwota_gr)
        zapisz_raty_w_transakcji(k, NosicielRat.PODATEK_LOKALNY, wpis_id, nowe_raty)
        dziennik.zapisz(
            k,
            "rdzen.podatek_lokalny_zapisz",
            "podatek_lokalny",
            wpis_id,
            None,
            WpisLokalny(wpis_id, p.podatek, p.rok, p.dokument, gmina, p.kwota),
        )
    return WynikLokalny(wpis_id, _uwagi(p.podatek, p.dokument))


def popraw(k: Kontekst, p: PoprawPodatekLokalny) -> WynikLokalny:
    gmina = _sprawdz_gmine(p.gmina)
    kwota_gr = _kwota_gr(p.kwota)
    klucz = klucz_gminy(gmina)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.podatek_lokalny_popraw")
        przed = _czynny_po_id(k, p.id)
        _sprawdz_niezaplacony(k, p.id)
        nowe_raty = _raty_zapisu(przed.rok, p.kwota, p.raty)
        inny = _czynny_wpis(k, przed.podatek, przed.rok, klucz)
        if inny is not None and inny.id != p.id:
            raise Odmowa(
                kod="rdzen.lokalny_juz_jest",
                komunikat="Podatek za ten rok w tej gminie jest już wpisany.",
                co_dalej="Popraw istniejący wpis.",
                pole="gmina",
            )
        cofnij_raty_w_transakcji(k, NosicielRat.PODATEK_LOKALNY, p.id, _POWOD_POPRAWY)
        baza_podatek_lokalny.popraw(k.conn, p.id, p.dokument, gmina, kwota_gr)
        zapisz_raty_w_transakcji(k, NosicielRat.PODATEK_LOKALNY, p.id, nowe_raty)
        dziennik.zapisz(
            k,
            "rdzen.podatek_lokalny_popraw",
            "podatek_lokalny",
            p.id,
            przed,
            WpisLokalny(p.id, przed.podatek, przed.rok, p.dokument, gmina, p.kwota),
        )
    return WynikLokalny(p.id, _uwagi(przed.podatek, p.dokument))


def wycofaj(k: Kontekst, p: WycofajPodatekLokalny) -> WynikLokalny:
    powod = _sprawdz_powod(p.powod)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.podatek_lokalny_wycofaj")
        przed = _czynny_po_id(k, p.id)
        _sprawdz_niezaplacony(k, p.id)
        cofnij_raty_w_transakcji(k, NosicielRat.PODATEK_LOKALNY, p.id, powod)
        baza_podatek_lokalny.wycofaj(k.conn, p.id, k.zegar.teraz())
        dziennik.zapisz(k, "rdzen.podatek_lokalny_wycofaj", "podatek_lokalny", p.id, przed, None, powod=powod)
    return WynikLokalny(p.id)


def zakoncz(k: Kontekst, p: ZakonczPodatekLokalny) -> WynikLokalny:
    klucz = klucz_gminy(p.gmina)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.podatek_lokalny_zakoncz")
        if not any(w.podatek is p.podatek and klucz_gminy(w.gmina) == klucz for w in baza_podatek_lokalny.czynne(k.conn)):
            raise Odmowa(
                kod="rdzen.lokalnego_nie_ma",
                komunikat="Nie ma takiego czynnego wpisu.",
                co_dalej="Wybierz wpis z listy.",
                pole="gmina",
            )
        okres = Okres(p.ostatni_dzien, date(p.ostatni_dzien.year, 12, 31))
        oswiadczenie_id = usluga_zapisy.zapisz_oswiadczenie(
            k, _RODZAJ_KONCA, f"{p.podatek.value}:{klucz}", okres, "koniec", None
        )
    return WynikLokalny(oswiadczenie_id)


def cofnij_koniec(k: Kontekst, p: CofnijKoniecLokalnego) -> WynikLokalny:
    powod = _sprawdz_powod(p.powod)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.podatek_lokalny_koniec_cofnij")
        if not any(o.id == p.oswiadczenie_id for o in _oswiadczenia_konca(k, date.max)):
            raise Odmowa(
                kod="rdzen.lokalnego_nie_ma",
                komunikat="Nie ma takiego czynnego wpisu.",
                co_dalej="Wybierz wpis z listy.",
                pole="id",
            )
        usluga_zapisy.cofnij_oswiadczenie(k, p.oswiadczenie_id, powod)
    return WynikLokalny(p.oswiadczenie_id)


def braki(k: Kontekst, rok: int) -> tuple[BrakLokalnego, ...]:
    # Rok podaje wołający. Para (podatek, gmina) bez wpisu za ten rok przypomina o nim, gdy jest wpis wcześniejszy.
    wpisy = baza_podatek_lokalny.czynne(k.conn)
    konce = _oswiadczenia_konca(k, date(rok - 1, 12, 31))
    pary: dict[tuple[PodatekLokalny, str], list[WpisLokalny]] = {}
    for wpis in wpisy:
        pary.setdefault((wpis.podatek, klucz_gminy(wpis.gmina)), []).append(wpis)
    wynik: list[BrakLokalnego] = []
    for (podatek, klucz), grupa in pary.items():
        if not any(w.rok < rok for w in grupa):
            continue
        # Wpis bez gminy znika po każdym czynnym wpisie tego podatku za rok, nie tylko po własnym.
        if klucz == "":
            if any(w.podatek is podatek and w.rok == rok for w in wpisy):
                continue
        elif any(w.rok == rok for w in grupa):
            continue
        ostatni = max(w.rok for w in grupa)
        kod = f"{podatek.value}:{klucz}"
        if any(o.kod == kod and ostatni <= o.od.year < rok for o in konce):
            continue
        gmina = None if klucz == "" else max(grupa, key=lambda w: (w.rok, w.id)).gmina
        wynik.append(BrakLokalnego(podatek, gmina, rok))
    return tuple(wynik)


def zaplac_rate(k: Kontekst, p: ZaplacRateLokalna) -> WynikLokalny:
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.podatek_lokalny_zaplac")
        wpis = _czynny_po_id(k, p.podatek_lokalny_id)
        rata = _rata_o_numerze(k, wpis.id, p.nr_raty)
        wplata_id = usluga_zapisy.zapisz_wplate(
            k,
            NowaWplata(
                rodzaj=_rodzaj_raty(wpis.id, rata.nr),
                data=p.data,
                okres=f"{rata.termin:%Y-%m}",
                kwota=p.kwota,
            ),
        )
    return WynikLokalny(wplata_id)


def cofnij_zaplate(k: Kontekst, p: CofnijZaplateLokalna) -> WynikLokalny:
    wplata = usluga_zapisy.wplata(k, p.wplata_id)
    if wplata is None or not wplata.rodzaj.startswith(_PRZEDROSTEK_ZAPLATY):
        raise Odmowa(
            kod="rdzen.wpisu_nie_ma",
            komunikat="Nie ma czynnego wpisu o tym numerze.",
            co_dalej="Wybierz wpis z listy.",
            pole="wplata_id",
        )
    return WynikLokalny(usluga_zapisy.cofnij_wplate(k, p.wplata_id, p.powod))


def podatki_lokalne(k: Kontekst, polecenie: PokazLokalne) -> ListaLokalnych:
    wiersze = tuple(
        WierszLokalny(
            id=wpis.id,
            podatek=wpis.podatek,
            rok=wpis.rok,
            dokument=wpis.dokument,
            gmina=wpis.gmina,
            kwota=wpis.kwota,
            zaplacono=_zaplacono(k, wpis.id),
        )
        for wpis in baza_podatek_lokalny.czynne(k.conn)
        if wpis.rok == polecenie.rok
    )
    return ListaLokalnych(wiersze=wiersze, uwagi=())


def zobowiazania_raty_lokalne(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    # Zobowiązanie liczy się na dziś, a wpłaty nie mogą być z przyszłości, więc dziś obejmuje wszystkie.
    dzis = k.zegar.dzis()
    wynik: list[Zobowiazanie] = []
    for wpis in baza_podatek_lokalny.czynne(k.conn):
        for rata in ordynacja_usluga.raty(k, NosicielRat.PODATEK_LOKALNY, wpis.id):
            if not okres.od <= rata.termin <= okres.do:
                continue
            wplaty = _wplaty_raty(k, wpis.id, rata)
            wynik.append(
                Zobowiazanie(
                    klucz=_KLUCZ_RATY,
                    nazwa=f"{_nazwa_podatku(wpis.podatek)} {wpis.rok}, rata {rata.nr}",
                    kwota=rata.kwota,
                    termin=Termin(
                        klucz=_KLUCZ_RATY,
                        nazwa="Termin raty podatku lokalnego",
                        najwczesniej=None,
                        dzien_ustawowy=rata.termin_podany,
                        dzien=rata.termin,
                        podstawy=_podstawy_terminu(wpis),
                    ),
                    encja="podatek_lokalny",
                    encja_id=f"{wpis.id}:{rata.nr}",
                    zostalo=_stan(k, rata, wplaty, dzis).pozostalo,
                    zalatwiono=_zalatwiono(k, rata, wplaty),
                )
            )
    return tuple(wynik)


def _sprawdz_rok(rok: int) -> None:
    if not 2000 <= rok <= 2100:
        raise Odmowa(
            kod="rdzen.lokalny_rok",
            komunikat="Rok musi być od 2000 do 2100.",
            co_dalej="Popraw rok.",
            pole="rok",
        )


def _sprawdz_gmine(gmina: str) -> str:
    zapis = " ".join(gmina.split())
    if not zapis:
        raise Odmowa(kod="rdzen.pusta_wartosc", komunikat="Wpisz wartość.", co_dalej="Uzupełnij pole.", pole="gmina")
    return zapis


def _grosze(kwota: Decimal, pole: str) -> int:
    # Ułamek grosza to odmowa, bo zaokrąglenie zmieniłoby kwotę z dokumentu po cichu.
    if kwota.scaleb(2) != kwota.scaleb(2).to_integral_value():
        raise Odmowa(
            kod="rdzen.kwota_grosze",
            komunikat="Kwota ma ułamek grosza.",
            co_dalej="Podaj najwyżej dwa miejsca po przecinku.",
            pole=pole,
        )
    return na_grosze(kwota)


def _kwota_gr(kwota: Decimal) -> int:
    grosze = _grosze(kwota, "kwota")
    if grosze <= 0:
        raise Odmowa(
            kod="rdzen.lokalny_kwota",
            komunikat="Kwota podatku musi być większa od zera.",
            co_dalej="Popraw kwotę.",
            pole="kwota",
        )
    return grosze


def _raty_zapisu(rok: int, kwota: Decimal, raty: tuple[RataPodatku, ...]) -> tuple[NowaRata, ...]:
    if not raty:
        raise Odmowa(
            kod="rdzen.lokalny_brak_rat",
            komunikat="Podaj co najmniej jedną ratę.",
            co_dalej="Przepisz raty z dokumentu.",
            pole="raty",
        )
    for numer, rata in enumerate(raty, start=1):
        _grosze(rata.kwota, f"raty.{numer}.kwota")
        if rata.termin.year != rok:
            raise Odmowa(
                kod="rdzen.lokalny_termin",
                komunikat="Termin raty jest poza rokiem podatku.",
                co_dalej="Popraw termin albo rok.",
                pole=f"raty.{numer}.termin",
            )
    if sum((rata.kwota for rata in raty), Decimal(0)) != kwota:
        raise Odmowa(
            kod="rdzen.lokalny_suma",
            komunikat="Suma rat różni się od kwoty podatku.",
            co_dalej="Popraw raty albo kwotę.",
            pole="kwota",
        )
    # Numer raty idzie według terminu, nie według kolejności w formularzu.
    posortowane = sorted(raty, key=lambda rata: rata.termin)
    return tuple(NowaRata(nr, rata.termin, rata.kwota) for nr, rata in enumerate(posortowane, start=1))


def _czynny_wpis(k: Kontekst, podatek: PodatekLokalny, rok: int, klucz: str) -> WpisLokalny | None:
    return next(
        (
            w
            for w in baza_podatek_lokalny.czynne(k.conn)
            if w.podatek is podatek and w.rok == rok and klucz_gminy(w.gmina) == klucz
        ),
        None,
    )


def _czynny_po_id(k: Kontekst, wpis_id: int) -> WpisLokalny:
    wpis = baza_podatek_lokalny.czynny(k.conn, wpis_id)
    if wpis is None:
        raise Odmowa(
            kod="rdzen.lokalnego_nie_ma",
            komunikat="Nie ma takiego czynnego wpisu.",
            co_dalej="Wybierz wpis z listy.",
            pole="id",
        )
    return wpis


def _rata_o_numerze(k: Kontekst, wpis_id: int, nr: int) -> Rata:
    for rata in ordynacja_usluga.raty(k, NosicielRat.PODATEK_LOKALNY, wpis_id):
        if rata.nr == nr:
            return rata
    raise Odmowa(
        kod="rdzen.raty_nie_ma",
        komunikat="Nie ma raty o tym numerze.",
        co_dalej="Wybierz ratę z listy.",
        pole="nr_raty",
    )


def _rodzaj_raty(wpis_id: int, nr: int) -> str:
    return f"{_PRZEDROSTEK_ZAPLATY}{wpis_id}:{nr}"


def _wplaty_raty(k: Kontekst, wpis_id: int, rata: Rata) -> tuple[Wplata, ...]:
    # Zapłata ma okres miesiąca terminu raty, więc rok wpłaty to rok raty.
    return usluga_zapisy.wplaty(k, _rodzaj_raty(wpis_id, rata.nr), rata.termin.year)


def _zaplacono(k: Kontekst, wpis_id: int) -> Decimal:
    return sum(
        (
            wplata.kwota
            for rata in ordynacja_usluga.raty(k, NosicielRat.PODATEK_LOKALNY, wpis_id)
            for wplata in _wplaty_raty(k, wpis_id, rata)
        ),
        Decimal(0),
    )


def _sprawdz_niezaplacony(k: Kontekst, wpis_id: int) -> None:
    if _zaplacono(k, wpis_id) != 0:
        raise Odmowa(
            kod="rdzen.lokalny_zaplacony",
            komunikat="Wpis ma zapisane zapłaty.",
            co_dalej="Najpierw cofnij zapłaty.",
            pole="id",
        )


def _stan(k: Kontekst, rata: Rata, wplaty: tuple[Wplata, ...], na: date) -> StanDlugu:
    # Wpłaty po dniu `na` nie są jeszcze w stanie na ten dzień.
    do_dnia = tuple(WplataNaDlug(dzien=w.data, kwota=w.kwota) for w in wplaty if w.data <= na)
    return ordynacja_usluga.stan_dlugu(k, rata.kwota, rata.termin, do_dnia, na)


def _zalatwiono(k: Kontekst, rata: Rata, wplaty: tuple[Wplata, ...]) -> date | None:
    # Dzień pierwszej wpłaty, po której zostało długu wynosi zero. Odsetki z art. 55 § 2 wchodzą w ten rachunek.
    for dzien in sorted({w.data for w in wplaty}):
        if _stan(k, rata, wplaty, dzien).pozostalo == 0:
            return dzien
    return None


def _oswiadczenia_konca(k: Kontekst, do: date) -> tuple[Oswiadczenie, ...]:
    return usluga_zapisy.oswiadczenia(k, _RODZAJ_KONCA, Okres(date.min, do))


def _nazwa_podatku(podatek: PodatekLokalny) -> str:
    match podatek:
        case PodatekLokalny.NIERUCHOMOSCI:
            return "Podatek od nieruchomości"
        case PodatekLokalny.SRODKI_TRANSPORTOWE:
            return "Podatek od środków transportowych"
        case _ as nieznany:
            assert_never(nieznany)


def _podstawy_terminu(wpis: WpisLokalny) -> tuple[Podstawa, ...]:
    # Raty nieruchomości z decyzji idą w terminach ust. 7, a z deklaracji w terminie ust. 9 pkt 3.
    # Terminu podatku od środków transportowych nie sprawdzono w tekście ustawy, więc podstawy nie podaję.
    if wpis.podatek is PodatekLokalny.SRODKI_TRANSPORTOWE:
        return ()
    if wpis.dokument is DokumentLokalny.DECYZJA:
        return (PL_6_7,)
    return (PL_6_9_3,)


def _uwagi(podatek: PodatekLokalny, dokument: DokumentLokalny) -> tuple[str, ...]:
    if podatek is PodatekLokalny.SRODKI_TRANSPORTOWE and dokument is DokumentLokalny.DECYZJA:
        return (UWAGA_DT1,)
    return ()


def _sprawdz_powod(powod: str) -> str:
    if not powod.strip():
        raise Odmowa(kod="rdzen.powod_pusty", komunikat="Wpisz powód cofnięcia.", co_dalej="Uzupełnij pole.", pole="powod")
    return powod


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Odmowa bazy wraca jako `Odmowa`, a nie jako surowy błąd SQLite."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad
