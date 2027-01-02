"""Usługa nieodpłatnych przekazań VAT: zapis, cofnięcie, podglądy i suma prezentów osób.

Przekazanie liczy się przed pierwszym zapisem, więc odmowa reguły nie zostawia śladu w bazie.
Każdy zapis idzie w jednej transakcji, a wpis VAT powstaje przez `usluga_wpis`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.vat import baza_pojazd, baza_wpis
from eliczydlo.moduly.vat import baza_przekazanie as baza
from eliczydlo.moduly.vat import usluga_wpis
from eliczydlo.moduly.vat.dane_przekazanie import (
    CofnijPrzekazanie,
    DanePrzekazania,
    PodgladCofniecia,
    PodgladPrzekazania,
    Prezent,
    PolecenieRoku,
    RodzajPrzekazania,
    SumaOsoby,
    WyborStawki,
    WynikCofniecia,
    WynikPrzekazania,
    ZapiszPrzekazanie,
)
from eliczydlo.moduly.vat.dane_wpis import KwotaPola, NowyWpis, RodzajWpisu, WycofajWpis
from eliczydlo.moduly.vat.reguly_przekazanie import WYBOR_PRZEKAZANIE
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

# Pola ewidencji podstawy i podatku dla stawki: 23 % to K_19 i K_20, 8 % to K_17 i K_18, 5 % to K_15 i K_16.
_POLA_STAWKI: dict[WyborStawki, tuple[str, str]] = {
    WyborStawki.PODSTAWOWA: ("K_19", "K_20"),
    WyborStawki.OBNIZONA: ("K_17", "K_18"),
    WyborStawki.OBNIZONA_DRUGA: ("K_15", "K_16"),
}
_PREZENT = RodzajPrzekazania.PREZENT
_ODMOWA_WSKAZANIA = "vat.przekazanie_wskazanie"


@dataclass(frozen=True, slots=True)
class _Plan:
    # Wszystko, co zapis zrobi, policzone przed zmianą bazy. Podgląd pokazuje ten sam plan.
    obliczenie: Obliczenie
    # Osoba z ewidencji prezentów, gdy przekazanie jest prezentem na cele firmowe.
    osoba: str | None
    # Wcześniejsze prezenty tej osoby bez wpisu VAT, które po zapisie podlegają opodatkowaniu, z ich obliczeniem.
    poprawki: tuple[tuple[Prezent, Obliczenie], ...]


def _brak_wskazania() -> Odmowa:
    return Odmowa(
        _ODMOWA_WSKAZANIA,
        "Nie wiadomo, które przekazanie cofnąć.",
        "Wskaż jeden prezent albo jeden wpis VAT.",
        pole="wpis_id",
    )


def _brak_prezentu() -> Odmowa:
    return Odmowa(
        _ODMOWA_WSKAZANIA,
        "Nie ma czynnego prezentu o tym numerze.",
        "Odśwież listę prezentów.",
        pole="prezent_id",
    )


def _policz(k: Kontekst, d: DanePrzekazania, dzien: date) -> Obliczenie:
    return policz(WYBOR_PRZEKAZANIE, d, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _opodatkowane(o: Obliczenie) -> bool:
    return bool(o.ustalenie("opodatkowane").wartosc)


def _dane_prezentu(p: Prezent, suma: Decimal) -> DanePrzekazania:
    # Prezent z ewidencji zawsze ma cel firmowy i osobę, a jego cena jednostkowa nie jest potrzebna.
    return DanePrzekazania(
        rodzaj=_PREZENT,
        cel_firmowy=True,
        prawo_do_odliczenia=p.prawo_do_odliczenia,
        podstawa=p.wartosc,
        stawka=p.stawka,
        w_ewidencji_osob=True,
        suma_roku_osoby=suma,
        cena_jednostkowa=None,
        probka_spelnia_warunki=None,
        pojazd_50=False,
    )


def _osoba(z: ZapiszPrzekazanie) -> str | None:
    # Prezent trafia do ewidencji tylko na cele firmowe i z niepustą osobą.
    if z.rodzaj is not _PREZENT or not z.cel_firmowy or z.osoba is None:
        return None
    osoba = z.osoba.strip()
    return osoba or None


def _plan(k: Kontekst, z: ZapiszPrzekazanie) -> _Plan:
    osoba = _osoba(z)
    suma = None if osoba is None else baza.suma_osoby(k.conn, osoba, z.dzien.year) + z.wartosc
    dane = DanePrzekazania(
        rodzaj=z.rodzaj,
        cel_firmowy=z.cel_firmowy,
        prawo_do_odliczenia=z.prawo_do_odliczenia,
        podstawa=z.wartosc,
        stawka=z.stawka,
        w_ewidencji_osob=osoba is not None,
        suma_roku_osoby=suma,
        cena_jednostkowa=z.cena_jednostkowa,
        probka_spelnia_warunki=z.probka_spelnia_warunki,
        pojazd_50=z.pojazd_50,
    )
    obliczenie = _policz(k, dane, z.dzien)
    poprawki: list[tuple[Prezent, Obliczenie]] = []
    if osoba is not None and suma is not None:
        # Suma z tym prezentem może przekroczyć limit, więc wcześniejsze prezenty z prawem do odliczenia
        # dostają wpis, gdy reguła po tej sumie je opodatkowuje. Prezent z wpisem dostaje drugi tylko przy cofnięciu.
        for p in baza.czynne(k.conn, osoba, z.dzien.year):
            if not p.prawo_do_odliczenia or p.vat_wpis_id is not None:
                continue
            o = _policz(k, _dane_prezentu(p, suma), p.dzien)
            if _opodatkowane(o):
                poprawki.append((p, o))
    return _Plan(obliczenie, osoba, tuple(poprawki))


def _uwagi(k: Kontekst, dnie: tuple[date, ...]) -> tuple[str, ...]:
    # Miesiąc z przyjętym JPK nie zmienia się sam, więc zmiana w nim dostaje zdanie o korekcie.
    uwagi: list[str] = []
    for rok, miesiac in sorted({(d.year, d.month) for d in dnie}):
        if baza_pojazd.przeslanie_jpk(k.conn, Okres.miesiac(rok, miesiac)) is not None:
            uwagi.append(f"Miesiąc {miesiac:02d}.{rok} jest już złożony w JPK. Wymaga korekty JPK.")
    return tuple(uwagi)


def _opis_wpisu(kto: str, o: Obliczenie) -> str:
    podstawa = wartosc_tekst(o.kwota("podstawa").wartosc, Jednostka.ZL)
    podatek = wartosc_tekst(o.kwota("podatek").wartosc, Jednostka.ZL)
    return f"{kto}: podstawa {podstawa}, VAT {podatek}"


def _dowod(k: Kontekst, prezent_id: int | None) -> str:
    if prezent_id is not None:
        return f"PREZENT-{prezent_id}"
    if k.id_polecenia is None:
        raise ValueError("Przekazanie bez prezentu wymaga numeru polecenia: błąd programu.")
    return f"PRZEKAZANIE-{k.id_polecenia}"


def _wpis(k: Kontekst, dowod: str, dzien: date, stawka: WyborStawki, o: Obliczenie) -> int:
    pole_podstawy, pole_podatku = _POLA_STAWKI[stawka]
    kwoty = (
        KwotaPola(pole_podstawy, o.kwota("podstawa").wartosc),
        KwotaPola(pole_podatku, o.kwota("podatek").wartosc),
    )
    zapisany = usluga_wpis.dodaj_wpis(
        k,
        NowyWpis(
            rodzaj=RodzajWpisu.WEWNETRZNY,
            okres=Okres.miesiac(dzien.year, dzien.month),
            dowod=dowod,
            data_wystawienia=dzien,
            data_sprzedazy=None,
            data_obowiazku=dzien,
            data_wplywu=None,
            nr_ksef=None,
            off=False,
            bfk=False,
            typ_dokumentu=None,
            faktura_sprzedazy_id=None,
            faktura_zakupu_id=None,
            kraj=None,
            nr_kontrahenta=None,
            nazwa_kontrahenta=None,
            waluta="PLN",
            kwota_wal=None,
            kurs=None,
            tabela_nbp=None,
            stawka=o.kwota("stawka").wartosc,
            wartosc=None,
            ilosc=None,
            opis=None,
            prawo_do_odliczenia=None,
            proporcja=None,
            srodek_trwaly=None,
            podatek_dokumentu=None,
            udzial_pojazdu=None,
            kasowa=False,
            nabywca_czynny=None,
            tp=False,
            powod_braku_vat=None,
            data_powrotu=None,
            call_off_id=None,
            wylaczenie_id=None,
            kwoty=kwoty,
            oznaczenia=("WEW",),
        ),
    )
    return zapisany.id


def podglad_zapisu(k: Kontekst, z: ZapiszPrzekazanie) -> PodgladPrzekazania:
    # Podgląd liczy ten sam plan co zapis i nic nie zapisuje.
    plan = _plan(k, z)
    wpisy: list[str] = []
    dnie: list[date] = []
    if _opodatkowane(plan.obliczenie):
        wpisy.append(_opis_wpisu("przekazanie", plan.obliczenie))
        dnie.append(z.dzien)
    for p, o in plan.poprawki:
        wpisy.append(_opis_wpisu(f"prezent z {p.dzien:%d.%m.%Y}", o))
        dnie.append(p.dzien)
    return PodgladPrzekazania(
        podstawa=plan.obliczenie.kwota("podstawa").wartosc,
        podatek=plan.obliczenie.kwota("podatek").wartosc,
        wpisy="; ".join(wpisy) if wpisy else "Bez wpisu VAT.",
        uwagi=" ".join(_uwagi(k, tuple(dnie))),
    )


def zapisz_przekazanie(k: Kontekst, z: ZapiszPrzekazanie) -> WynikPrzekazania:
    plan = _plan(k, z)
    with transakcja(k.conn):
        prezent_id: int | None = None
        if plan.osoba is not None:
            prezent_id = baza.dodaj(
                k.conn,
                plan.osoba,
                z.dzien,
                z.opis,
                z.wartosc,
                z.stawka,
                z.prawo_do_odliczenia is True,
                k.zegar.teraz(),
            )
            dziennik.zapisz(k, "vat.przekazanie_dodaj", "vat_prezent", prezent_id, None, z)
        wpis_id: int | None = None
        if _opodatkowane(plan.obliczenie):
            wpis_id = _wpis(k, _dowod(k, prezent_id), z.dzien, z.stawka, plan.obliczenie)
            if prezent_id is not None:
                baza.dopnij(k.conn, prezent_id, wpis_id)
        for p, o in plan.poprawki:
            baza.dopnij(k.conn, p.id, _wpis(k, f"PREZENT-{p.id}", p.dzien, p.stawka, o))
    return WynikPrzekazania(
        prezent_id=prezent_id,
        wpis_id=wpis_id,
        obliczenie=plan.obliczenie,
        do_poprawy=tuple(p.id for p, _ in plan.poprawki),
    )


def _sprawdz_wskazanie(k: Kontekst, p: CofnijPrzekazanie) -> None:
    # Dokładnie jedno z dwóch pól, a wpis prezentu cofa się przez prezent.
    if (p.prezent_id is None) == (p.wpis_id is None):
        raise _brak_wskazania()
    if p.wpis_id is not None and baza.prezent_z_wpisem(k.conn, p.wpis_id) is not None:
        raise Odmowa(
            "vat.przekazanie_to_prezent",
            "Ten wpis należy do prezentu z ewidencji osób.",
            "Cofnij prezent na liście prezentów.",
            pole="wpis_id",
        )


def _zdejmij_vat(k: Kontekst, osoba: str, rok: int, powod: str) -> tuple[tuple[int, ...], list[date]]:
    # Suma roku liczy się po cofnięciu, więc reguła sama decyduje, które prezenty tracą opodatkowanie.
    # Storno wpisu VAT i storno prezentu z nowym wierszem bez wpisu nie zmieniają sumy roku.
    suma = baza.suma_osoby(k.conn, osoba, rok)
    zdjete: list[int] = []
    dnie: list[date] = []
    for p in baza.czynne(k.conn, osoba, rok):
        if p.vat_wpis_id is None or _opodatkowane(_policz(k, _dane_prezentu(p, suma), p.dzien)):
            continue
        usluga_wpis.stornuj_wpis(k, p.vat_wpis_id, powod)
        baza.storno(k.conn, p.id, powod, k.zegar.teraz())
        baza.poprawka(k.conn, p.id, powod, k.zegar.teraz())
        dziennik.zapisz(k, "vat.przekazanie_zdejmij_vat", "vat_prezent", p.id, None, None, powod=powod)
        zdjete.append(p.id)
        dnie.append(p.dzien)
    return tuple(zdjete), dnie


def _cofnij_prezent(k: Kontekst, prezent_id: int, powod: str) -> WynikCofniecia:
    prezent = baza.prezent(k.conn, prezent_id)
    if prezent is None:
        raise _brak_prezentu()
    dnie: list[date] = []
    with transakcja(k.conn):
        if prezent.vat_wpis_id is not None:
            usluga_wpis.stornuj_wpis(k, prezent.vat_wpis_id, powod)
            dnie.append(prezent.dzien)
        baza.storno(k.conn, prezent.id, powod, k.zegar.teraz())
        zdjete, dnie_zdjete = _zdejmij_vat(k, prezent.osoba, prezent.dzien.year, powod)
        dnie.extend(dnie_zdjete)
        wynik = WynikCofniecia(zdjeto_vat=zdjete, uwagi=_uwagi(k, tuple(dnie)))
        dziennik.zapisz(k, "vat.przekazanie_cofnij", "vat_prezent", prezent.id, None, wynik, powod=powod)
    return wynik


def cofnij_przekazanie(k: Kontekst, p: CofnijPrzekazanie) -> WynikCofniecia:
    _sprawdz_wskazanie(k, p)
    if p.prezent_id is not None:
        return _cofnij_prezent(k, p.prezent_id, p.powod)
    if p.wpis_id is None:
        raise _brak_wskazania()
    with transakcja(k.conn):
        zapisany = usluga_wpis.stornuj_wpis(k, p.wpis_id, p.powod)
        wynik = WynikCofniecia(zdjeto_vat=(), uwagi=_uwagi(k, (zapisany.okres.od,)))
    return wynik


def podglad_cofniecia(k: Kontekst, p: CofnijPrzekazanie) -> PodgladCofniecia:
    _sprawdz_wskazanie(k, p)
    if p.prezent_id is None:
        if p.wpis_id is None:
            raise _brak_wskazania()
        wpis = usluga_wpis.podglad_wycofaj_wpis(k, WycofajWpis(wpis_id=p.wpis_id, powod=p.powod))
        okres = baza_wpis.zapisany(k.conn, p.wpis_id).okres
        return PodgladCofniecia(
            skutki=f"Wpis {wpis.dowod} z {wpis.okres} zostanie wystornowany.",
            uwagi=" ".join(_uwagi(k, (okres.od,))),
        )
    prezent = baza.prezent(k.conn, p.prezent_id)
    if prezent is None:
        raise _brak_prezentu()
    # Po cofnięciu suma roku to suma bieżąca bez tego prezentu, tak jak po zapisie storna.
    suma_po = baza.suma_osoby(k.conn, prezent.osoba, prezent.dzien.year) - prezent.wartosc
    skutki = [f"Prezent {prezent.osoba} z {prezent.dzien:%d.%m.%Y} zostanie cofnięty."]
    dnie: list[date] = []
    if prezent.vat_wpis_id is not None:
        skutki.append("Wpis VAT tego prezentu zostanie wystornowany.")
        dnie.append(prezent.dzien)
    for inny in baza.czynne(k.conn, prezent.osoba, prezent.dzien.year):
        if inny.id == prezent.id or inny.vat_wpis_id is None:
            continue
        if not _opodatkowane(_policz(k, _dane_prezentu(inny, suma_po), inny.dzien)):
            skutki.append(
                f"Prezent z {inny.dzien:%d.%m.%Y} odzyska zwolnienie, a jego wpis VAT zostanie wystornowany."
            )
            dnie.append(inny.dzien)
    return PodgladCofniecia(skutki=" ".join(skutki), uwagi=" ".join(_uwagi(k, tuple(dnie))))


def prezenty(k: Kontekst, p: PolecenieRoku) -> tuple[SumaOsoby, ...]:
    sumy: dict[str, list[Decimal]] = {}
    for prezent in baza.czynne_roku(k.conn, p.rok):
        sumy.setdefault(prezent.osoba, []).append(prezent.wartosc)
    return tuple(
        SumaOsoby(osoba=osoba, suma_roku=sum(wartosci, Decimal(0)), liczba=len(wartosci))
        for osoba, wartosci in sorted(sumy.items())
    )
