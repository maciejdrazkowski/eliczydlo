"""Plik JPK_EWP za rok: obowiązek, cel, wiersze ewidencji, budowa XML ze schematu 1-0 i wydanie deklaracji.

Podgląd i przygotowanie liczą to samo. Podgląd niczego nie zapisuje, więc nie zawiera bieżącego czasu z pliku.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import cache
from pathlib import Path
from xml.sax.saxutils import escape

import xmlschema

from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.moduly.rdzen.dane_firma import DanePodatnika
from eliczydlo.moduly.rdzen.dane_zlozenia import WydanieDeklaracji
from eliczydlo.moduly.rdzen.usluga_firma import dane_podatnika
from eliczydlo.moduly.rdzen.usluga_zlozenia import deklaracje, wydaj_deklaracje
from eliczydlo.moduly.ryczalt.dane_jpk_ewp import (
    CelJpk,
    DaneJpkEwp,
    MiejsceUrzedu,
    PodgladJpkEwp,
    PrzygotujJpkEwp,
    WierszEwp,
    WydanyJpkEwp,
)
from eliczydlo.moduly.ryczalt.dane_odczyt import Ewidencja, PokazEwidencje
from eliczydlo.moduly.ryczalt.podstawy import JPK_STAWKI, odmowa_miesiace_otwarte
from eliczydlo.moduly.ryczalt.reguly_jpk_ewp import JPK_EWP
from eliczydlo.moduly.ryczalt.usluga_odczyt import ewidencja
from eliczydlo.moduly.ryczalt.usluga_zamkniecie import miesiace_otwarte
from eliczydlo.moduly.vat.usluga_okres import jpk_v7m_w_roku
from eliczydlo.silnik.firma import Cechy, Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Dostepnosc

PRZESTRZEN_NAZW = "http://jpk.mf.gov.pl/wzor/2024/10/30/10301/"
# Dzieci OsobaFizyczna pochodzą z typu w StrukturyDanych, więc schemat chce je w tej przestrzeni.
PRZESTRZEN_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/DefinicjeTypy/"
NAZWA_SCHEMATU = "JPK_EWP (4) 1-0"
SCHEMAT = Path(__file__).resolve().parent / "schematy" / "JPK_EWP(4)_schemat.xsd"
MAX_NUMER_DOWODU = 256
# Kwota w polu TKwotowy ma 18 cyfr, z czego 2 po przecinku.
MAX_KWOTA = Decimal("9999999999999999.99")
GROSZ = Decimal("0.01")
POWOD_PO_NIEZLOZENIU = "Nowe wydanie przed złożeniem"
NAZWA_DEKLARACJI = "JPK_EWP"


@dataclass(frozen=True, slots=True)
class _Przygotowanie:
    cel: CelJpk
    koryguje_id: int | None
    powod: str | None
    obliczenie: Obliczenie
    urzad: MiejsceUrzedu
    termin: date | None
    wiersze: tuple[WierszEwp, ...]
    suma: Decimal
    uwagi: tuple[str, ...]


def dostepnosc_jpk_ewp(k: Kontekst, dzien: date) -> Dostepnosc:
    return JPK_EWP.dostepnosc(k.firma.na_dzien(dzien), dzien)


def _rok(okres: Okres) -> Okres:
    # Plik obejmuje cały rok kalendarzowy, a reguła okresu i termin liczą się od końca roku.
    if okres != Okres.rok(okres.od.year):
        raise Odmowa(
            "ryczalt.jpk_okres_nie_rok",
            "JPK_EWP obejmuje cały rok kalendarzowy.",
            "Wybierz cały rok.",
            pole="okres",
        )
    return okres


def _dane(k: Kontekst, p: PrzygotujJpkEwp, cechy: Cechy) -> DaneJpkEwp:
    spolka = cechy.forma is not Forma.JDG
    return DaneJpkEwp(
        rok=p.okres,
        vat_miesieczny=jpk_v7m_w_roku(k, p.okres.od.year),
        miejsca=p.miejsca if spolka else None,
        miejsce_ustalone=p.miejsce_ustalone if spolka else None,
    )


def _kod_stawki(stawka: Decimal) -> str:
    # Kod z tabeli bez wykładnika, bo `str` zapisałby 10 jako 1E+1.
    return format((stawka * 100).normalize(), "f")


def _kwota(kwota: Decimal) -> str:
    return f"{kwota.quantize(GROSZ):f}"


def _wiersze(ew: Ewidencja, kody: frozenset[str]) -> tuple[WierszEwp, ...]:
    wiersze: list[WierszEwp] = []
    for wpis in ew.wiersze:
        # Najem prywatny nie jest działalnością i do pliku nie wchodzi.
        if wpis.lp is None:
            continue
        if not wpis.czesci:
            uwaga = wpis.uwagi if wpis.uwagi else "brak uwagi w ewidencji"
            raise Odmowa(
                "ryczalt.jpk_brak_stawki",
                f"Wpis {wpis.numer_dowodu} nie ma ustalonej stawki: {uwaga}",
                "Popraw wpis w ewidencji.",
            )
        if len(wpis.numer_dowodu) > MAX_NUMER_DOWODU:
            raise Odmowa(
                "ryczalt.jpk_numer_dowodu",
                "Numer dowodu ma więcej niż 256 znaków.",
                "Skróć numer dowodu korektą wpisu.",
            )
        # Każda część wpisu to osobny wiersz pliku, więc numer Lp. rośnie po częściach.
        for czesc in wpis.czesci:
            if _kod_stawki(czesc.stawka) not in kody:
                raise Odmowa(
                    "ryczalt.jpk_stawka",
                    "Wpis ma stawkę, której nie ma we wzorze ewidencji.",
                    "Popraw stawkę wpisu.",
                    przepisy=(JPK_STAWKI,),
                )
            if abs(czesc.kwota) > MAX_KWOTA:
                raise Odmowa("ryczalt.jpk_kwota", "Kwota nie mieści się w polu wzoru.", "Sprawdź kwotę wpisu.")
            wiersze.append(
                WierszEwp(
                    lp=len(wiersze) + 1,
                    data_wpisu=wpis.data_wpisu,
                    data_uzyskania=wpis.data_uzyskania,
                    numer_dowodu=wpis.numer_dowodu,
                    nr_ksef=wpis.nr_ksef,
                    kraj=wpis.kontrahent_kraj,
                    identyfikator=wpis.kontrahent_numer,
                    kwota=czesc.kwota,
                    stawka=czesc.stawka,
                )
            )
    return tuple(wiersze)


def _przygotuj(k: Kontekst, p: PrzygotujJpkEwp) -> _Przygotowanie:
    okres = _rok(p.okres)
    cechy = k.firma.na_dzien(okres.do)
    obliczenie = policz(JPK_EWP, _dane(k, p, cechy), cechy=cechy, na_dzien=okres.do, przepisy=k.przepisy)
    obowiazek = bool(obliczenie.ustalenie("obowiazek").wartosc)
    urzad = MiejsceUrzedu[str(obliczenie.ustalenie("urzad_jpk").wartosc)]
    termin = obliczenie.termin("ryczalt.termin_jpk_ewp")

    if p.cel is not CelJpk.NA_ZADANIE:
        # Plik za rok wysyła się po jego zakończeniu, gdy wszystkie miesiące są już zamknięte.
        if k.zegar.dzis() <= okres.do:
            raise Odmowa(
                "ryczalt.jpk_rok_trwa",
                "Ewidencję za rok przesyła się po jego zakończeniu.",
                "Wybierz zakończony rok albo cel „na żądanie”.",
                pole="okres",
            )
        otwarte = miesiace_otwarte(k, okres.od.year)
        if otwarte:
            raise odmowa_miesiace_otwarte(otwarte)
        if not obowiazek:
            raise Odmowa(
                "ryczalt.jpk_bez_obowiazku",
                "Za ten rok nie ma obowiązku przesłania ewidencji.",
                "Wybierz cel „na żądanie”.",
                pole="cel",
            )

    # Po złożeniu każdy kolejny plik jest korektą, a nowe wydanie zastępuje tylko wersję, której nie złożono.
    wersje = deklaracje(k, NAZWA_DEKLARACJI, okres, None)
    ostatnia = wersje[-1] if wersje else None
    zlozona = any(wersja.zlozono is not None for wersja in wersje)
    koryguje_id: int | None = None
    powod: str | None = None
    if p.cel is CelJpk.NA_ZADANIE:
        cel = CelJpk.NA_ZADANIE
    elif zlozona:
        cel = CelJpk.KOREKTA
        if not p.powod_korekty:
            raise Odmowa(
                "ryczalt.jpk_powod_korekty",
                "Korekta musi mieć powód.",
                "Wpisz, co się zmieniło.",
                pole="powod_korekty",
            )
        powod = p.powod_korekty
        koryguje_id = ostatnia.id if ostatnia is not None else None
    else:
        if p.cel is CelJpk.KOREKTA:
            raise Odmowa(
                "ryczalt.jpk_brak_pierwszego",
                "Nie ma złożonego pliku, który można skorygować.",
                "Najpierw złóż pierwszy plik.",
                pole="cel",
            )
        cel = CelJpk.PIERWSZE
        if ostatnia is not None:
            koryguje_id = ostatnia.id
            powod = POWOD_PO_NIEZLOZENIU

    ew = ewidencja(k, PokazEwidencje(okres))
    if not any(wpis.lp is not None for wpis in ew.wiersze):
        raise Odmowa(
            "ryczalt.jpk_brak_wpisow",
            "W tym okresie nie ma wpisów, więc nie ma czego przesłać.",
            "Wybierz okres z wpisami.",
            pole="okres",
        )
    tabela = k.przepisy.tabela("ryczalt.jpk_ewp_stawki", okres.do)
    wiersze = _wiersze(ew, frozenset(wiersz.kod for wiersz in tabela.wiersze))
    suma = sum((wiersz.kwota for wiersz in wiersze), Decimal(0))
    # Suma wierszy pliku musi być równa sumie ewidencji. Rozjazd to błąd programu, nie odmowa.
    if suma != ew.suma:
        raise ValueError("Suma wierszy JPK_EWP różni się od sumy ewidencji.")
    return _Przygotowanie(
        cel=cel,
        koryguje_id=koryguje_id,
        powod=powod,
        obliczenie=obliczenie,
        urzad=urzad,
        termin=termin.dzien if termin is not None else None,
        wiersze=wiersze,
        suma=suma,
        uwagi=ew.uwagi,
    )


def _el(nazwa: str, tekst: str) -> str:
    return f"<{nazwa}>{escape(tekst)}</{nazwa}>"


def _czas_utc(teraz: datetime) -> str:
    return teraz.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S") + "Z"


def _podmiot(podatnik: DanePodatnika, email: str | None) -> list[str]:
    # Schemat wymaga atrybutu rola="Podatnik" i przyjmuje jedną z dwóch osób. Zamknięcie Podmiot1 dopisuje buduj_jpk_ewp po Kasowy_PIT.
    linie = ['<Podmiot1 rola="Podatnik">']
    if podatnik.osoba_fizyczna:
        if podatnik.imie is None or podatnik.nazwisko is None or podatnik.data_urodzenia is None:
            raise Odmowa(
                "ryczalt.jpk_brak_danych_podmiotu",
                "Plik wymaga imienia, nazwiska i daty urodzenia podatnika.",
                "Uzupełnij dane właściciela firmy.",
            )
        linie += [
            "<OsobaFizyczna>",
            _el("etd:NIP", podatnik.nip),
            _el("etd:ImiePierwsze", podatnik.imie),
            _el("etd:Nazwisko", podatnik.nazwisko),
            _el("etd:DataUrodzenia", podatnik.data_urodzenia.isoformat()),
        ]
        znacznik = "OsobaFizyczna"
    else:
        linie += ["<OsobaNiefizyczna>", _el("NIP", podatnik.nip), _el("PelnaNazwa", podatnik.nazwa)]
        znacznik = "OsobaNiefizyczna"
    if email:
        linie.append(_el("Email", email))
    linie.append(f"</{znacznik}>")
    return linie


def buduj_jpk_ewp(
    okres: Okres,
    cel: CelJpk,
    kasowy_pit: bool,
    kod_urzedu: str,
    email: str | None,
    podatnik: DanePodatnika,
    wiersze: tuple[WierszEwp, ...],
    teraz: datetime,
) -> bytes:
    suma = sum((wiersz.kwota for wiersz in wiersze), Decimal(0))
    linie = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<JPK xmlns="{PRZESTRZEN_NAZW}" xmlns:etd="{PRZESTRZEN_ETD}">',
        "<Naglowek>",
        '<KodFormularza kodSystemowy="JPK_EWP (4)" wersjaSchemy="1-0">JPK_EWP</KodFormularza>',
        "<WariantFormularza>4</WariantFormularza>",
        _el("CelZlozenia", str(cel.value)),
        _el("DataWytworzeniaJPK", _czas_utc(teraz)),
        _el("DataOd", okres.od.isoformat()),
        _el("DataDo", okres.do.isoformat()),
        _el("KodUrzedu", kod_urzedu),
        "</Naglowek>",
        *_podmiot(podatnik, email),
    ]
    if kasowy_pit:
        linie.append(_el("Kasowy_PIT", "1"))
    linie.append("</Podmiot1>")
    for wiersz in wiersze:
        linie.append("<EWPWiersz>")
        linie.append(_el("K_1", str(wiersz.lp)))
        linie.append(_el("K_2", wiersz.data_wpisu.isoformat()))
        linie.append(_el("K_3", wiersz.data_uzyskania.isoformat()))
        linie.append(_el("K_4", wiersz.numer_dowodu))
        if wiersz.nr_ksef is not None:
            linie.append(_el("K_5", wiersz.nr_ksef))
        if wiersz.kraj is not None:
            linie.append(_el("K_6", wiersz.kraj))
        if wiersz.identyfikator is not None:
            linie.append(_el("K_7", wiersz.identyfikator))
        linie.append(_el("K_8", _kwota(wiersz.kwota)))
        linie.append(_el("K_9", _kod_stawki(wiersz.stawka)))
        linie.append("</EWPWiersz>")
    linie += [
        "<EWPCtrl>",
        _el("LiczbaWierszy", str(len(wiersze))),
        _el("SumaPrzychodow", _kwota(suma)),
        "</EWPCtrl>",
        "</JPK>",
    ]
    return ("\n".join(linie) + "\n").encode("utf-8")


@cache
def _walidator(sciezka: Path) -> WalidatorXSD:
    return WalidatorXSD(sciezka)


def _sprawdz_schemat(xml: bytes) -> None:
    # Plik, którego schemat się nie wczytuje albo nie przechodzi, nie może trafić na dysk.
    try:
        wynik = _walidator(SCHEMAT).waliduj(xml)
    except xmlschema.XMLSchemaException as blad:
        raise Odmowa(
            "ryczalt.jpk_niezgodny",
            "Plik nie przechodzi schematu Ministerstwa Finansów i nie został zapisany.",
            "Zgłoś błąd programu.",
        ) from blad
    if not wynik.ok:
        raise Odmowa(
            "ryczalt.jpk_niezgodny",
            "Plik nie przechodzi schematu Ministerstwa Finansów i nie został zapisany.",
            "Zgłoś błąd programu.",
        )


def podglad_jpk_ewp_przygotuj(k: Kontekst, p: PrzygotujJpkEwp) -> PodgladJpkEwp:
    pr = _przygotuj(k, p)
    return PodgladJpkEwp(
        okres=p.okres,
        cel=pr.cel,
        wiersze=len(pr.wiersze),
        suma=pr.suma,
        urzad=pr.urzad,
        termin=pr.termin,
        uwagi=pr.uwagi,
    )


def jpk_ewp_przygotuj(k: Kontekst, p: PrzygotujJpkEwp) -> WydanyJpkEwp:
    # Wszystko, co może odmówić, dzieje się przed zapisem. `wydaj_deklaracje` ma własną transakcję.
    pr = _przygotuj(k, p)
    podatnik = dane_podatnika(k, p.okres.do)
    xml = buduj_jpk_ewp(
        p.okres,
        pr.cel,
        p.kasowy_pit,
        p.kod_urzedu,
        p.email,
        podatnik,
        pr.wiersze,
        k.zegar.teraz(),
    )
    _sprawdz_schemat(xml)
    nazwa = f"JPK_EWP_{p.okres.od.year}_{pr.cel.value}.xml"
    id_deklaracji = wydaj_deklaracje(
        k,
        WydanieDeklaracji(
            rodzaj=NAZWA_DEKLARACJI,
            okres=p.okres,
            osoba_id=None,
            schemat=NAZWA_SCHEMATU,
            nazwa_pliku=nazwa,
            tresc=xml,
            obliczenie=pr.obliczenie,
            koryguje_id=pr.koryguje_id,
            powod_korekty=pr.powod,
            obliczenie_id=None,
        ),
    )
    wydana = next((wersja for wersja in deklaracje(k, NAZWA_DEKLARACJI, p.okres, None) if wersja.id == id_deklaracji), None)
    if wydana is None or wydana.plik_id is None:
        raise ValueError("Wydana deklaracja JPK_EWP nie ma pliku.")
    return WydanyJpkEwp(
        deklaracja_id=id_deklaracji,
        plik_id=wydana.plik_id,
        nazwa=nazwa,
        sha256=hashlib.sha256(xml).hexdigest(),
        wiersze=len(pr.wiersze),
        suma=pr.suma,
        uwagi=pr.uwagi,
    )
