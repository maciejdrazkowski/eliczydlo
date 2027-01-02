"""Usługa walut: kurs operacji, wycena pozycji walutowych na dzień bilansowy, cofnięcie i obroty wyceny w wyniku.

Wycena zapisuje dekret na dzień bilansowy, dekret odwrotny na pierwszy dzień następnego roku i wiersz
`wycena_zobowiazania` w jednej transakcji. Pozycja bez skutku dostaje wiersz bez dekretów.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ksiegi import baza_rozrachunki, baza_waluty
from eliczydlo.moduly.ksiegi.dane_dekret import (
    PozycjaDekretu,
    RodzajDowodu,
    StornujDekret,
    Strona,
    ZapiszDekret,
)
from eliczydlo.moduly.ksiegi.dane_okres import OkresObrotowy
from eliczydlo.moduly.ksiegi.dane_rozrachunki import OtwartyRozrachunek
from eliczydlo.moduly.ksiegi.dane_waluty import (
    CofnijWycene,
    DaneKursuOperacji,
    DaneWyceny,
    PytanieKursuOperacji,
    RodzajOperacjiWalutowej,
    StronaBilansu,
    WycenaWWyniku,
    WycenWaluty,
    WynikWycenyWalut,
)
from eliczydlo.moduly.ksiegi.reguly_waluty import WYBOR_KURS_OPERACJI, WYBOR_WYCENY
from eliczydlo.moduly.ksiegi.usluga_dekret import stornuj_dekret_w_transakcji, zapisz_dekret_w_transakcji
from eliczydlo.moduly.ksiegi.usluga_okres import okres_obrotowy, okresy_obrotowe, wymagaj_ksiag
from eliczydlo.moduly.ksiegi.usluga_rozrachunki import otwarte_rozrachunki
from eliczydlo.moduly.rdzen.usluga import kurs_nbp
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.zapis import cofnij, dodaj_zapis
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze, z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_po, dzien_przed
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = (
    "ksiegi.brak_nastepnego_okresu",
    "ksiegi.wycena_istnieje",
    "ksiegi.inwestycja_dlugoterminowa",
    "ksiegi.wycena_brak",
    "ksiegi.powod_cofniecia",
)

_WALUTA_PLN = "PLN"
# Syntetyka 030 planu wzorcowego i jej analityka to inwestycje długoterminowe, które art. 35 ust. 2 i 4 wycenia inaczej.
_SYNTETYKA_INWESTYCJI = "030"


@dataclass(frozen=True, slots=True)
class _Pozycja:
    # Pozycja wyceny: konto z planu, rozrachunek albo konto rachunku, kwota w walucie i wartość księgowa w złotych.
    numer_konta: str
    rozrachunek_id: int | None
    konto_wiersza: str | None
    waluta: str
    kwota_waluty: Decimal
    strona: StronaBilansu
    wartosc_ksiegowa: Decimal


@dataclass(frozen=True, slots=True)
class _Wycena:
    # Pozycja po liczeniu: kurs NBP i wynik reguły, zanim cokolwiek zostanie zapisane.
    poz: _Pozycja
    kurs_sredni: Decimal
    data_kursu: date
    tabela: str
    bilansowa: Decimal
    skutek: Decimal
    przychod: Decimal
    koszt: Decimal


def kurs_operacji(k: Kontekst, p: PytanieKursuOperacji) -> Obliczenie:
    kurs_sredni, data_kursu = _kurs_sredni(k, p)
    dane = DaneKursuOperacji(
        rodzaj=p.rodzaj,
        dzien_operacji=p.dzien_operacji,
        kwota_waluty=p.kwota_waluty,
        kurs_zastosowany=p.kurs_zastosowany,
        kurs_sredni=kurs_sredni,
        data_kursu=data_kursu,
    )
    return policz(
        WYBOR_KURS_OPERACJI,
        dane,
        cechy=k.firma.na_dzien(p.dzien_operacji),
        na_dzien=p.dzien_operacji,
        przepisy=k.przepisy,
    )


def _kurs_sredni(k: Kontekst, p: PytanieKursuOperacji) -> tuple[Decimal | None, date | None]:
    # Średni kurs NBP bierze się tylko tam, gdzie operacja go używa. Kupno i sprzedaż walut nie ma go wcale.
    potrzebny = p.rodzaj is RodzajOperacjiWalutowej.POZOSTALA or (
        p.rodzaj is RodzajOperacjiWalutowej.ZAPLATA and p.kurs_zastosowany is None
    )
    if not potrzebny:
        return None, None
    kurs = kurs_nbp(k, p.waluta, dzien_przed(p.dzien_operacji))
    return kurs.kurs, kurs.data


def wycen_waluty(k: Kontekst, p: WycenWaluty) -> WynikWycenyWalut:
    with transakcja(k.conn):
        return _wycen_w_transakcji(k, p)


def _wycen_w_transakcji(k: Kontekst, p: WycenWaluty) -> WynikWycenyWalut:
    okres = okres_obrotowy(k, p.okres_obrotowy_id)
    dzien = okres.okres.do
    wymagaj_ksiag(k, dzien)
    # Następny rok musi istnieć przed jakimkolwiek zapisem, bo dekret odwrotny idzie na jego pierwszy dzień.
    nastepny = _nastepny_okres(k, dzien)
    pozycje = _pozycje(k, p, dzien)
    for poz in pozycje:
        if baza_waluty.czynna(k.conn, poz.rozrachunek_id, poz.konto_wiersza, dzien):
            raise Odmowa(
                kod="ksiegi.wycena_istnieje",
                komunikat="Te pozycje są już wycenione.",
                co_dalej="Najpierw cofnij wycenę.",
                pole="rachunki",
                przepisy=(),
            )
    # Najpierw liczy się wszystkie pozycje, a dopiero potem zapisuje, żeby odmowa nie zostawiła części zapisów.
    wyceny = tuple(_wylicz(k, poz, dzien) for poz in pozycje)
    wynik_przychody = Decimal("0")
    wynik_koszty = Decimal("0")
    bez_roznicy = 0
    for wycena in wyceny:
        wycena_id: int | None = None
        odwrocenie_id: int | None = None
        if wycena.skutek != 0:
            wycena_id, odwrocenie_id = _dekrety(k, p, wycena.poz, wycena.skutek, dzien, nastepny.okres.od)
        else:
            bez_roznicy += 1
        wynik_przychody += wycena.przychod
        wynik_koszty += wycena.koszt
        naglowek: dict[str, int | str | None] = {
            "rozrachunek_id": wycena.poz.rozrachunek_id,
            "konto": wycena.poz.konto_wiersza,
            "dzien": dzien.isoformat(),
            "waluta": wycena.poz.waluta,
            "kwota_wal": str(wycena.poz.kwota_waluty),
            "kurs": str(wycena.kurs_sredni),
            "tabela_nbp": wycena.tabela,
            "data_kursu": wycena.data_kursu.isoformat(),
            "wartosc_ksiegowa_gr": na_grosze(wycena.poz.wartosc_ksiegowa),
            "wartosc_bilansowa_gr": na_grosze(wycena.bilansowa),
            "skutek_gr": na_grosze(wycena.skutek),
            "dekret_wyceny_id": wycena_id,
            "dekret_odwrocenia_id": odwrocenie_id,
        }
        wiersz_id = dodaj_zapis(k.conn, "wycena_zobowiazania", naglowek, teraz=k.zegar.teraz())
        dziennik.zapisz(k, "ksiegi.waluty_wycen", "wycena_zobowiazania", wiersz_id, None, p)
    return WynikWycenyWalut(
        wycenione=len(wyceny),
        bez_roznicy=bez_roznicy,
        przychody=wynik_przychody,
        koszty=wynik_koszty,
    )


def _wylicz(k: Kontekst, poz: _Pozycja, dzien: date) -> _Wycena:
    kurs = kurs_nbp(k, poz.waluta, dzien)
    dane = DaneWyceny(
        strona=poz.strona,
        kwota_waluty=poz.kwota_waluty,
        kurs_sredni=kurs.kurs,
        data_kursu=kurs.data,
        wartosc_ksiegowa=poz.wartosc_ksiegowa,
    )
    obliczenie = policz(WYBOR_WYCENY, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)
    return _Wycena(
        poz=poz,
        kurs_sredni=kurs.kurs,
        data_kursu=kurs.data,
        tabela=kurs.tabela,
        bilansowa=obliczenie.kwota("wartosc_bilansowa").wartosc,
        skutek=obliczenie.kwota("skutek").wartosc,
        przychod=obliczenie.kwota("przychod_finansowy").wartosc,
        koszt=obliczenie.kwota("koszt_finansowy").wartosc,
    )


def _pozycje(k: Kontekst, p: WycenWaluty, dzien: date) -> tuple[_Pozycja, ...]:
    # Rozrachunek WN to należność (aktywa), MA to zobowiązanie (pasywa). Rachunek walutowy to aktywa, a wartość
    # księgowa to saldo konta na dzień, w złotych.
    for i, rach in enumerate(p.rachunki):
        if _inwestycja(rach.konto):
            raise Odmowa(
                kod="ksiegi.inwestycja_dlugoterminowa",
                komunikat="Inwestycje długoterminowe wycenia się inaczej.",
                co_dalej="Usuń to konto z listy.",
                pole=f"rachunki.{i}.konto",
                przepisy=(),
            )
    rozrachunki = tuple(
        _z_rozrachunku(o) for o in otwarte_rozrachunki(k, dzien) if o.waluta != _WALUTA_PLN
    )
    salda = {numer: gr for numer, gr in baza_rozrachunki.saldo_kont_do(k.conn, dzien)}
    rachunki = tuple(
        _Pozycja(
            numer_konta=rach.konto,
            rozrachunek_id=None,
            konto_wiersza=rach.konto,
            waluta=rach.waluta,
            kwota_waluty=rach.kwota_waluty,
            strona=StronaBilansu.AKTYWO,
            wartosc_ksiegowa=z_groszy(salda.get(rach.konto, 0)),
        )
        for rach in p.rachunki
    )
    return (*rozrachunki, *rachunki)


def _inwestycja(numer: str) -> bool:
    return numer == _SYNTETYKA_INWESTYCJI or numer.startswith(f"{_SYNTETYKA_INWESTYCJI}.")


def _z_rozrachunku(o: OtwartyRozrachunek) -> _Pozycja:
    # Rozrachunek w walucie obcej zawsze ma kwotę w walucie, brak jej to błąd danych, a nie pozycja do pominięcia.
    if o.kwota_waluty is None:
        raise ValueError(f"Rozrachunek {o.id} w walucie {o.waluta} nie ma kwoty w walucie.")
    return _Pozycja(
        numer_konta=o.konto,
        rozrachunek_id=o.id,
        konto_wiersza=None,
        waluta=o.waluta,
        kwota_waluty=o.kwota_waluty,
        strona=StronaBilansu.AKTYWO if o.strona is Strona.WN else StronaBilansu.PASYWO,
        wartosc_ksiegowa=o.kwota,
    )


def _dekrety(
    k: Kontekst, p: WycenWaluty, poz: _Pozycja, skutek: Decimal, dzien: date, poczatek_nastepnego: date
) -> tuple[int, int]:
    # Zysk zwiększa konto pozycji i idzie na przychody, strata idzie z kosztów na konto pozycji.
    kwota = abs(skutek)
    if skutek > 0:
        wn, ma = poz.numer_konta, p.konto_przychodow
    else:
        wn, ma = p.konto_kosztow, poz.numer_konta
    wycena = zapisz_dekret_w_transakcji(
        k,
        ZapiszDekret(
            data_operacji=dzien,
            data_ujecia=dzien,
            rodzaj_dowodu=RodzajDowodu.WEWNETRZNY,
            numer_dowodu=f"WYCENA {dzien:%d.%m.%Y}",
            data_dowodu=None,
            opis=f"Wycena pozycji w walucie {poz.waluta} na dzień bilansowy",
            osoba_odpowiedzialna=k.wykonawca.osoba,
            pozycje=(
                PozycjaDekretu(konto=wn, strona=Strona.WN, kwota=kwota),
                PozycjaDekretu(konto=ma, strona=Strona.MA, kwota=kwota),
            ),
        ),
    )
    odwrocenie = zapisz_dekret_w_transakcji(
        k,
        ZapiszDekret(
            data_operacji=poczatek_nastepnego,
            data_ujecia=poczatek_nastepnego,
            rodzaj_dowodu=RodzajDowodu.WEWNETRZNY,
            numer_dowodu=f"ODWROCENIE {poczatek_nastepnego:%d.%m.%Y}",
            data_dowodu=None,
            opis=f"Odwrócenie wyceny pozycji w walucie {poz.waluta} z dnia bilansowego",
            osoba_odpowiedzialna=k.wykonawca.osoba,
            pozycje=(
                PozycjaDekretu(konto=ma, strona=Strona.WN, kwota=kwota),
                PozycjaDekretu(konto=wn, strona=Strona.MA, kwota=kwota),
            ),
        ),
    )
    return wycena.id, odwrocenie.id


def _nastepny_okres(k: Kontekst, dzien: date) -> OkresObrotowy:
    poczatek = dzien_po(dzien)
    for okres in okresy_obrotowe(k):
        if okres.okres.od == poczatek:
            return okres
    raise Odmowa(
        kod="ksiegi.brak_nastepnego_okresu",
        komunikat="Nie ma jeszcze następnego roku obrotowego.",
        co_dalej="Dodaj go i wyceń ponownie.",
        pole="okres_obrotowy_id",
        przepisy=(),
    )


def cofnij_wycene(k: Kontekst, p: CofnijWycene) -> None:
    with transakcja(k.conn):
        _cofnij_w_transakcji(k, p)


def _cofnij_w_transakcji(k: Kontekst, p: CofnijWycene) -> None:
    powod = p.powod.strip()
    if not powod:
        raise Odmowa(
            kod="ksiegi.powod_cofniecia",
            komunikat="Cofnięcie wyceny wymaga powodu.",
            co_dalej="Wpisz powód cofnięcia.",
            pole="powod",
            przepisy=(),
        )
    wiersz = baza_waluty.wycena(k.conn, p.wycena_id)
    if wiersz is None or baza_waluty.cofnieta(k.conn, p.wycena_id):
        raise Odmowa(
            kod="ksiegi.wycena_brak",
            komunikat="Nie ma takiej czynnej wyceny.",
            co_dalej="Wybierz wycenę z listy.",
            pole="wycena_id",
            przepisy=(),
        )
    # Oba dekrety stornuje się datami ich ujęcia, więc storno trafia w ten sam okres co dekret.
    for dekret_id in (wiersz.dekret_wyceny_id, wiersz.dekret_odwrocenia_id):
        if dekret_id is not None:
            stornuj_dekret_w_transakcji(
                k,
                StornujDekret(
                    dekret_id=dekret_id,
                    data_ujecia=baza_waluty.data_ujecia(k.conn, dekret_id),
                    powod=powod,
                ),
            )
    cofnij(k.conn, "wycena_zobowiazania", wiersz.id, powod=powod, teraz=k.zegar.teraz())
    dziennik.zapisz(k, "ksiegi.waluty_wycene_cofnij", "wycena_zobowiazania", wiersz.id, wiersz, None)


def wycena_w_wyniku(k: Kontekst, okres: Okres) -> WycenaWWyniku:
    # Obroty z dekretów wyceny i odwrócenia o dacie ujęcia w roku, razem ze stornami. Brak wycen daje zera.
    # Liczy się w groszach, a złote wychodzą dopiero na końcu.
    przychody: dict[str, int] = {"wycena": 0, "odwrocenie": 0}
    koszty: dict[str, int] = {"wycena": 0, "odwrocenie": 0}
    for rola, typ_salda, strona, kwota_gr in baza_waluty.obroty_wyniku(k.conn, okres.od, okres.do):
        # Wn dodatnio, Ma ujemnie. Konto z saldem Ma to przychód, a pozostałe konta wynikowe to koszty.
        wn = kwota_gr if strona == "WN" else -kwota_gr
        if typ_salda == "MA":
            przychody[rola] -= wn
        else:
            koszty[rola] += wn
    return WycenaWWyniku(
        wycena_przychody=z_groszy(przychody["wycena"]),
        wycena_koszty=z_groszy(koszty["wycena"]),
        odwrocenie_przychody=z_groszy(przychody["odwrocenie"]),
        odwrocenie_koszty=z_groszy(koszty["odwrocenie"]),
    )
