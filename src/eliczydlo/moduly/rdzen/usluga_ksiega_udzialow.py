"""Usługa księgi udziałów: wspólnicy, objęcie, zbycie, cofnięcie ruchu i lista wspólników.

Zapisy idą w transakcji razem z dziennikiem. Odczyty nic nie zapisują. Udziały wspólnika to suma jego czynnych
ruchów, a cofnięty ruch zostaje w historii.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import baza_ksiega_udzialow as baza
from eliczydlo.moduly.rdzen import usluga_firma, usluga_kapital, usluga_obciazenia, usluga_osoby, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_kapital import DaneKapitalu, PakietUdzialow
from eliczydlo.moduly.rdzen.dane_ksiega_udzialow import (
    CofnijRuch,
    DaneZbycia,
    DodajUdzialowca,
    ListaWspolnikow,
    ObejmijUdzialy,
    PokazWspolnikow,
    PowiazUdzialowca,
    RodzajRuchu,
    StanUdzialow,
    WierszWspolnikow,
    WycofajUdzialowca,
    ZbyjUdzialy,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import NoweZdarzenie, RodzajZdarzenia
from eliczydlo.moduly.rdzen.reguly_kapital import OD, W_STRUKTURA_KAPITALU
from eliczydlo.moduly.rdzen.reguly_ksiega_udzialow import W_ZBYCIE
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.baza.obliczenie import zapisz_obliczenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.udzialowiec_nie_ma",
    "rdzen.udzialowiec_bez_osoby",
    "rdzen.udzialowiec_nie_osoba",
    "rdzen.udzialowiec_ma_ruchy",
    "rdzen.brak_zawiadomienia_spolki",
    "rdzen.zbycie_sobie",
    "rdzen.ruch_nie_ma",
    "rdzen.ruch_ze_zmiany_kapitalu",
    "rdzen.ruch_ma_nastepstwa",
)

_DODANIE = "rdzen.udzialowiec_dodaj"
_POWIAZANIE = "rdzen.udzialowiec_powiaz"
_WYCOFANIE = "rdzen.udzialowiec_wycofaj"
_OBJECIE = "rdzen.udzialy_obejmij"
_ZBYCIE = "rdzen.udzialy_zbyj"
_COFNIECIE = "rdzen.udzialy_cofnij"
_SPOLKA = "rdzen.udzialowiec_spolka"

_REGULA_STRUKTURY = "rdzen.struktura_kapitalu"
_REGULA_ZBYCIA = "rdzen.zbycie_udzialu"
_UWAGA_DAWNE_OBJECIE = "Warunków dla tak dawnego objęcia program nie sprawdził."


def dodaj_udzialowca(k: Kontekst, p: DodajUdzialowca) -> int:
    if p.osoba_id is not None:
        _sprawdz_osobe(k, p.osoba_fizyczna, p.osoba_id)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, _DODANIE)
        udzialowiec_id = baza.wstaw_udzialowca(
            k.conn,
            k.zegar.teraz(),
            nazwa=p.nazwa,
            osoba_fizyczna=p.osoba_fizyczna,
            osoba_id=p.osoba_id,
            adres=p.adres,
            to_spolka=False,
        )
        dziennik.zapisz(k, _DODANIE, baza.TABELA_UDZIALOWCA, udzialowiec_id, None, p)
    return udzialowiec_id


def powiaz_udzialowca(k: Kontekst, p: PowiazUdzialowca) -> None:
    wiersz = _czynny_udzialowiec(k, p.udzialowiec_id)
    _sprawdz_osobe(k, wiersz.osoba_fizyczna, p.osoba_id)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, _POWIAZANIE)
        baza.ustaw_osobe(k.conn, p.udzialowiec_id, p.osoba_id)
        dziennik.zapisz(
            k,
            _POWIAZANIE,
            baza.TABELA_UDZIALOWCA,
            p.udzialowiec_id,
            wiersz,
            replace(wiersz, osoba_id=p.osoba_id),
        )


def wycofaj_udzialowca(k: Kontekst, p: WycofajUdzialowca) -> None:
    wiersz = _czynny_udzialowiec(k, p.id)
    if baza.ma_ruchy(k.conn, p.id):
        raise Odmowa(
            "rdzen.udzialowiec_ma_ruchy",
            "Ten wspólnik ma zapisane udziały.",
            "Najpierw cofnij wpisy udziałów.",
            pole="id",
        )
    with _zapis(k):
        wymagaj_aktywnej(k.conn, _WYCOFANIE)
        baza.ustaw_wycofanie(k.conn, p.id, k.zegar.teraz())
        dziennik.zapisz(k, _WYCOFANIE, baza.TABELA_UDZIALOWCA, p.id, wiersz, None, powod=p.powod)


def osoba_udzialowca(k: Kontekst, udzialowiec_id: int) -> int:
    wiersz = _udzialowiec(k, udzialowiec_id)
    if not wiersz.osoba_fizyczna:
        raise Odmowa(
            "rdzen.udzialowiec_nie_osoba",
            "Ten wspólnik nie jest osobą fizyczną.",
            "Wypłatę dla spółki zapisz w podatku u źródła.",
            pole="udzialowiec_id",
        )
    if wiersz.osoba_id is None:
        raise Odmowa(
            "rdzen.udzialowiec_bez_osoby",
            "Ten wspólnik nie jest połączony z kartoteką osób.",
            "Wybierz osobę przy wspólniku.",
            pole="udzialowiec_id",
        )
    return wiersz.osoba_id


def udzialowiec_spolka(k: Kontekst) -> int:
    """Wiersz spółki jako wspólnika. Gdy go nie ma, zakłada go z nazwą firmy."""
    istniejacy = baza.spolka_wlasna(k.conn)
    if istniejacy is not None:
        return istniejacy
    nazwa = usluga_firma.dane_firmy(k, k.zegar.dzis()).nazwa
    with _zapis(k):
        wymagaj_aktywnej(k.conn, _SPOLKA)
        udzialowiec_id = baza.wstaw_udzialowca(
            k.conn, k.zegar.teraz(), nazwa=nazwa, osoba_fizyczna=False, osoba_id=None, adres=None, to_spolka=True
        )
        wiersz = baza.udzialowiec(k.conn, udzialowiec_id)
        dziennik.zapisz(k, _SPOLKA, baza.TABELA_UDZIALOWCA, udzialowiec_id, None, wiersz)
    return udzialowiec_id


def udzialy_na_dzien(k: Kontekst, dzien: date) -> tuple[StanUdzialow, ...]:
    """Udziały według wspólnika i cech udziału na dzień. Ruch liczy się od dnia skutecznego, a zera się pomija."""
    liczby: dict[tuple[int, int, int, str, bool], int] = {}
    for ruch in baza.czynne_ruchy(k.conn):
        if ruch.dzien_skuteczny > dzien:
            continue
        klucz = (
            ruch.udzialowiec_id,
            ruch.wartosc_nominalna_gr,
            ruch.glosow_na_udzial,
            ruch.mnoznik_dywidendy,
            ruch.uprzywilejowanie_likwidacja,
        )
        liczby[klucz] = liczby.get(klucz, 0) + ruch.liczba
    stany: list[StanUdzialow] = []
    for (udzialowiec_id, nominal_gr, glosy, mnoznik, likwidacja), liczba in liczby.items():
        if liczba == 0:
            continue
        wspolnik = _udzialowiec(k, udzialowiec_id)
        mnoznik_dywidendy = Decimal(mnoznik)
        stany.append(
            StanUdzialow(
                udzialowiec_id=udzialowiec_id,
                osoba_id=wspolnik.osoba_id,
                nazwa=wspolnik.nazwa,
                osoba_fizyczna=wspolnik.osoba_fizyczna,
                liczba=liczba,
                wartosc_nominalna=z_groszy(nominal_gr),
                uprzywilejowanie_glos=glosy > 1,
                uprzywilejowanie_dywidenda=mnoznik_dywidendy > 1,
                uprzywilejowanie_likwidacja=likwidacja,
                glosow_na_udzial=glosy,
                mnoznik_dywidendy=mnoznik_dywidendy,
                to_spolka=wspolnik.to_spolka,
            )
        )
    stany.sort(key=lambda stan: (stan.udzialowiec_id, stan.wartosc_nominalna, stan.glosow_na_udzial))
    return tuple(stany)


def obejmij_udzialy(k: Kontekst, p: ObejmijUdzialy) -> tuple[str, ...]:
    """Zapisuje objęcie. Od dnia początku reguły kapitał i struktura są sprawdzane, przed nią zapisuje się z uwagą."""
    for pozycja in p.pozycje:
        _czynny_udzialowiec(k, pozycja.udzialowiec_id)
    uwagi: tuple[str, ...] = ()
    obliczenie: Obliczenie | None = None
    if p.dzien < OD:
        uwagi = (_UWAGA_DAWNE_OBJECIE,)
    else:
        obliczenie = _struktura_kapitalu(k, p)
    teraz = k.zegar.teraz()
    with _zapis(k):
        wymagaj_aktywnej(k.conn, _OBJECIE)
        obliczenie_id = (
            None
            if obliczenie is None
            else zapisz_obliczenie(
                k.conn, obliczenie, rodzaj=_REGULA_STRUKTURY, okres=Okres(p.dzien, p.dzien), teraz=teraz
            )
        )
        for pozycja in p.pozycje:
            ruch_id = baza.wstaw_ruch(
                k.conn,
                teraz,
                udzialowiec_id=pozycja.udzialowiec_id,
                rodzaj=RodzajRuchu.OBJECIE.value,
                dzien_czynnosci=k.zegar.dzis(),
                dzien_skuteczny=p.dzien,
                liczba=pozycja.liczba,
                wartosc_nominalna=pozycja.wartosc_nominalna,
                glosow_na_udzial=pozycja.glosow_na_udzial,
                mnoznik_dywidendy=pozycja.mnoznik_dywidendy,
                uprzywilejowanie_likwidacja=pozycja.uprzywilejowanie_likwidacja,
                zdarzenie_id=None,
                obliczenie_id=obliczenie_id,
            )
            dziennik.zapisz(k, _OBJECIE, baza.TABELA_RUCHU, ruch_id, None, pozycja)
    return uwagi


def zbyj_udzialy(k: Kontekst, p: ZbyjUdzialy) -> None:
    """Zapisuje zbycie jako dwa ruchy i zdarzenie. Bez skutecznego zawiadomienia nic nie zapisuje."""
    if p.zbywca_id == p.nabywca_id:
        raise Odmowa(
            "rdzen.zbycie_sobie",
            "Zbywca i nabywca to ta sama osoba.",
            "Wybierz innego nabywcę.",
            pole="nabywca_id",
        )
    _czynny_udzialowiec(k, p.zbywca_id)
    _czynny_udzialowiec(k, p.nabywca_id)
    dzien_posiadania = p.dzien_zawiadomienia if p.dzien_zawiadomienia is not None else p.dzien_umowy
    obliczenie = policz(
        W_ZBYCIE,
        DaneZbycia(
            forma=p.forma,
            umowa_z_wzorca=usluga_kapital.umowa_z_wzorca(k),
            dzien_umowy=p.dzien_umowy,
            dzien_zawiadomienia=p.dzien_zawiadomienia,
            dowod=p.dowod,
            liczba=p.liczba,
            posiadane=_liczba_na_dzien(k, p.zbywca_id, dzien_posiadania),
        ),
        cechy=k.firma.na_dzien(p.dzien_umowy),
        na_dzien=p.dzien_umowy,
        przepisy=k.przepisy,
    )
    if not _prawda(obliczenie, "skuteczne_wobec_spolki"):
        raise Odmowa(
            "rdzen.brak_zawiadomienia_spolki",
            "Spółka nie dostała jeszcze zawiadomienia z dowodem zbycia.",
            "Wpisz dzień zawiadomienia, gdy je dostanie.",
            pole="dzien_zawiadomienia",
        )
    skuteczne_od = _data(obliczenie, "skuteczne_od")
    teraz = k.zegar.teraz()
    with _zapis(k):
        wymagaj_aktywnej(k.conn, _ZBYCIE)
        zdarzenie_id = usluga_zlozenia.zapisz_zdarzenie(
            k, NoweZdarzenie(RodzajZdarzenia.ZBYCIE_UDZIALOW, data=skuteczne_od)
        )
        obliczenie_id = zapisz_obliczenie(
            k.conn, obliczenie, rodzaj=_REGULA_ZBYCIA, okres=Okres(p.dzien_umowy, p.dzien_umowy), teraz=teraz
        )
        ruchy = (
            (p.zbywca_id, RodzajRuchu.ZBYCIE, -p.liczba),
            (p.nabywca_id, RodzajRuchu.NABYCIE, p.liczba),
        )
        for udzialowiec_id, rodzaj, liczba in ruchy:
            ruch_id = baza.wstaw_ruch(
                k.conn,
                teraz,
                udzialowiec_id=udzialowiec_id,
                rodzaj=rodzaj.value,
                dzien_czynnosci=k.zegar.dzis(),
                dzien_skuteczny=skuteczne_od,
                liczba=liczba,
                wartosc_nominalna=p.wartosc_nominalna,
                glosow_na_udzial=p.glosow_na_udzial,
                mnoznik_dywidendy=p.mnoznik_dywidendy,
                uprzywilejowanie_likwidacja=p.uprzywilejowanie_likwidacja,
                zdarzenie_id=zdarzenie_id,
                obliczenie_id=obliczenie_id,
            )
            dziennik.zapisz(k, _ZBYCIE, baza.TABELA_RUCHU, ruch_id, None, p)


def cofnij_ruch(k: Kontekst, p: CofnijRuch) -> None:
    """Cofa ruch razem z całym zapisem, któremu należy, oraz jego zdarzenie."""
    ruch = baza.czynny_ruch(k.conn, p.ruch_id)
    if ruch is None:
        raise Odmowa(
            "rdzen.ruch_nie_ma",
            "Nie ma czynnego ruchu udziałów o tym numerze.",
            "Wybierz ruch z listy.",
            pole="ruch_id",
        )
    grupa = (ruch,) if ruch.obliczenie_id is None else baza.ruchy_obliczenia(k.conn, ruch.obliczenie_id)
    if any(wpis.zmiana_id is not None for wpis in grupa):
        raise Odmowa(
            "rdzen.ruch_ze_zmiany_kapitalu",
            "Ten ruch pochodzi ze zmiany kapitału.",
            "Wycofaj zmianę kapitału.",
            pole="ruch_id",
        )
    _sprawdz_nastepstwa(k, grupa)
    zdarzenia: list[int] = []
    for wpis in grupa:
        if wpis.zdarzenie_id is not None and wpis.zdarzenie_id not in zdarzenia:
            zdarzenia.append(wpis.zdarzenie_id)
    teraz = k.zegar.teraz()
    with _zapis(k):
        wymagaj_aktywnej(k.conn, _COFNIECIE)
        for wpis in grupa:
            cofniecie_id = baza.cofnij_ruch(k.conn, teraz, wpis.id, p.powod)
            dziennik.zapisz(k, _COFNIECIE, baza.TABELA_RUCHU, cofniecie_id, wpis, None, powod=p.powod)
        for zdarzenie_id in zdarzenia:
            usluga_zlozenia.cofnij_zdarzenie(k, zdarzenie_id, p.powod)


def lista_wspolnikow(k: Kontekst, p: PokazWspolnikow) -> ListaWspolnikow:
    """Wspólnicy z udziałami na dzień. Uwaga mówi, gdy udziały nie zgadzają się z kapitałem."""
    stany = udzialy_na_dzien(k, p.dzien)
    wiersze: list[WierszWspolnikow] = []
    for udzialowiec_id in sorted({stan.udzialowiec_id for stan in stany}):
        czesci = [stan for stan in stany if stan.udzialowiec_id == udzialowiec_id]
        wiersze.append(
            WierszWspolnikow(
                id=udzialowiec_id,
                nazwa=czesci[0].nazwa,
                liczba=sum(stan.liczba for stan in czesci),
                wartosc_nominalna=czesci[0].wartosc_nominalna,
                razem=sum((stan.liczba * stan.wartosc_nominalna for stan in czesci), Decimal(0)),
                glosy=sum(stan.liczba * stan.glosow_na_udzial for stan in czesci),
            )
        )
    try:
        kapital: Decimal | None = usluga_kapital.kapital_zakladowy(k, p.dzien)
    except Odmowa as blad:
        if blad.kod != "rdzen.brak_kapitalu":
            raise
        kapital = None
    uwagi: list[str] = []
    if kapital is None:
        uwagi.append("Nie ma zapisanego kapitału zakładowego.")
    else:
        razem = sum((wiersz.razem for wiersz in wiersze), Decimal(0))
        suma = razem + usluga_kapital.umorzone_z_zysku(k, p.dzien)
        if suma != kapital:
            uwagi.append(
                f"Udziały razem mają {kwota_tekst(suma)} zł, a kapitał {kwota_tekst(kapital)} zł."
            )
    obciazenia = tuple(
        usluga_obciazenia.zdanie_obciazenia(stan)
        for stan in usluga_obciazenia.obciazenia_na_dzien(k, p.dzien)
    )
    return ListaWspolnikow(
        wiersze=tuple(wiersze), uwagi=tuple(uwagi), kapital=kapital, obciazenia=obciazenia
    )


def _struktura_kapitalu(k: Kontekst, p: ObejmijUdzialy) -> Obliczenie:
    # Pakiety dotychczasowe wchodzą po nominale, bo pierwotna cena udziału to jego nominał.
    pakiety = tuple(
        PakietUdzialow(
            liczba=stan.liczba,
            wartosc_nominalna=stan.wartosc_nominalna,
            cena_objecia=stan.wartosc_nominalna,
            glosow_na_udzial=stan.glosow_na_udzial,
        )
        for stan in udzialy_na_dzien(k, p.dzien)
    ) + tuple(
        PakietUdzialow(
            liczba=pozycja.liczba,
            wartosc_nominalna=pozycja.wartosc_nominalna,
            cena_objecia=pozycja.cena_objecia,
            glosow_na_udzial=pozycja.glosow_na_udzial,
        )
        for pozycja in p.pozycje
    )
    dane = DaneKapitalu(
        kapital=usluga_kapital.kapital_zakladowy(k, p.dzien),
        pakiety=pakiety,
        umorzone_z_zysku=usluga_kapital.umorzone_z_zysku(k, p.dzien),
        jeden_udzial_na_wspolnika=p.jeden_udzial_na_wspolnika,
    )
    return policz(
        W_STRUKTURA_KAPITALU,
        dane,
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )


def _sprawdz_nastepstwa(k: Kontekst, grupa: tuple[baza.RuchWiersz, ...]) -> None:
    # Bez cofanej grupy stan każdego dnia nie może spaść poniżej zera, bo to przeczyłoby kolejnym zbyciom.
    wycofywane = {wpis.id for wpis in grupa}
    for udzialowiec_id in sorted({wpis.udzialowiec_id for wpis in grupa}):
        po_dniach: dict[date, int] = {}
        for ruch in baza.czynne_ruchy(k.conn):
            if ruch.udzialowiec_id == udzialowiec_id and ruch.id not in wycofywane:
                po_dniach[ruch.dzien_skuteczny] = po_dniach.get(ruch.dzien_skuteczny, 0) + ruch.liczba
        stan = 0
        for dzien in sorted(po_dniach):
            stan += po_dniach[dzien]
            if stan < 0:
                raise Odmowa(
                    "rdzen.ruch_ma_nastepstwa",
                    "Po tym wpisie udziały zmieniały się dalej.",
                    "Najpierw cofnij późniejsze wpisy.",
                    pole="ruch_id",
                )


def _liczba_na_dzien(k: Kontekst, udzialowiec_id: int, dzien: date) -> int:
    return sum(stan.liczba for stan in udzialy_na_dzien(k, dzien) if stan.udzialowiec_id == udzialowiec_id)


def _sprawdz_osobe(k: Kontekst, osoba_fizyczna: bool, osoba_id: int) -> None:
    if not osoba_fizyczna:
        raise Odmowa(
            "rdzen.udzialowiec_nie_osoba",
            "Ten wspólnik nie jest osobą fizyczną.",
            "Wybierz wspólnika, który jest osobą fizyczną.",
            pole="osoba_id",
        )
    usluga_osoby.osoba(k, osoba_id)


def _udzialowiec(k: Kontekst, udzialowiec_id: int) -> baza.UdzialowiecWiersz:
    wiersz = baza.udzialowiec(k.conn, udzialowiec_id)
    if wiersz is None:
        raise Odmowa(
            "rdzen.udzialowiec_nie_ma",
            "Nie ma wspólnika o tym numerze.",
            "Wybierz wspólnika z listy.",
            pole="udzialowiec_id",
        )
    return wiersz


def _czynny_udzialowiec(k: Kontekst, udzialowiec_id: int) -> baza.UdzialowiecWiersz:
    wiersz = _udzialowiec(k, udzialowiec_id)
    if wiersz.wycofany:
        raise Odmowa(
            "rdzen.udzialowiec_nie_ma",
            "Nie ma czynnego wspólnika o tym numerze.",
            "Wybierz wspólnika z listy.",
            pole="udzialowiec_id",
        )
    return wiersz


def _prawda(obliczenie: Obliczenie, klucz: str) -> bool:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, bool):
        raise ValueError(f"Ustalenie {klucz} ma wartość, która nie jest logiczna.")
    return wartosc


def _data(obliczenie: Obliczenie, klucz: str) -> date:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, date):
        raise ValueError(f"Ustalenie {klucz} ma wartość, która nie jest datą.")
    return wartosc


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Odmowa wyzwalacza bazy wraca jako `Odmowa`."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad
