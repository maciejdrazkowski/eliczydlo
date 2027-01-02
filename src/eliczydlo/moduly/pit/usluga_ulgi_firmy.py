"""Usługa zgłoszeń ulg firmy: podatnik roku, kontrola pól, zapis i cofnięcie zgłoszenia."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import assert_never
from zoneinfo import ZoneInfo

from eliczydlo.moduly.pit import baza
from eliczydlo.moduly.pit.dane_ulgi import Ulga
from eliczydlo.moduly.pit.dane_ulgi_firmy import (
    CelAsi,
    CofnijZgloszenie,
    ListaZgloszen,
    NabycieAsi,
    PodatnikUlgi,
    PokazZgloszenia,
    PozycjaDoliczeniaTermo,
    RodzajUlgi,
    RodzajZabytku,
    RodzajZgloszenia,
    TytulTerminala,
    WczesniejszeUlgi,
    WierszListyZgloszen,
    WydatekTermo,
    WydatekZabytek,
    ZapisaneZgloszenie,
    Zgloszenie,
    ZgloszenieAsi,
    ZgloszenieDoliczeniaTermo,
    ZgloszenieDoliczeniaZabytki,
    ZgloszenieEkspansja,
    ZgloszenieTermo,
    ZgloszeniePrototyp,
    ZgloszenieRobotyzacja,
    ZgloszenieSponsoring,
    ZgloszenieTerminal,
    ZgloszenieWot,
    ZgloszenieWzrostu,
    ZgloszenieZabytki,
    ZgloszenieZbyciaAsi,
    ZgloszenieZbyciaRobota,
    ZwrotZabytku,
    rodzaj_i_ulga,
)
from eliczydlo.moduly.pit.podstawy import ULGA_NIE_DLA_SPOLKI, ULGA_WYMAGA_WSPOLNIKA
from eliczydlo.moduly.pit.reguly_ulgi_asi_terminal import DOLICZENIE_ASI, ULGA_ASI, ULGA_TERMINAL
from eliczydlo.moduly.pit.reguly_ulgi_domy import (
    DOLICZENIE_TERMOMODERNIZACJA,
    DOLICZENIE_ZABYTKI,
    ULGA_TERMOMODERNIZACJA,
    ULGA_ZABYTKI,
)
from eliczydlo.moduly.pit.reguly_ulgi_firmy import ULGA_PROTOTYP
from eliczydlo.moduly.pit.reguly_ulgi_przychody import (
    DOLICZENIE_ZWIEKSZENIE_PRZYCHODOW,
    ULGA_SPONSORING,
    ULGA_ZWIEKSZENIE_PRZYCHODOW,
)
from eliczydlo.moduly.pit.reguly_ulgi_wot_roboty import DOLICZENIE_ROBOTYZACJA, ULGA_ROBOTYZACJA, ULGA_WOT
from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zlozenia
from eliczydlo.moduly.rdzen.numery import sprawdz_pesel
from eliczydlo.moduly.rdzen.usluga import dzien_zaprzestania
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kodek import do_json, z_json
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.wybor import Stan, Wybor

# Odmowy zapisu i cofania, każda jako trójka kod, komunikat, co dalej.
_KWOTA_UJEMNA = (
    "pit.ulga_kwota_ujemna",
    "Kwota nie może być ujemna.",
    "Wpisz kwotę od zera w górę.",
)
_KOSZTY_ZA_MALE = (
    "pit.ulga_koszty_za_male",
    "Wyłączenia są większe niż koszty.",
    "Popraw koszty albo wyłączenia.",
)
_UZYTA_POZNIEJ = (
    "pit.ulga_uzyta_pozniej",
    "Reszta tej ulgi jest już w późniejszym zeznaniu.",
    "Najpierw cofnij rozliczenie ulg z późniejszego roku.",
)
_ZMIANA_UDZIALU = (
    "pit.ulga_zmiana_udzialu",
    "W tym roku zmienił się udział w spółce.",
    "Wpisz udział, którym liczyć koszty. Gdy wpisujesz już swoją część, podaj 1/1.",
)
_ZLY_UDZIAL = (
    "pit.ulga_zly_udzial",
    "Udział jest wpisany błędnie.",
    "Podaj licznik i mianownik, na przykład 1 i 4.",
)
_BRAK_DZIALALNOSCI = (
    "pit.ulga_brak_dzialalnosci",
    "W tym roku firma nie prowadziła działalności.",
    "Wpisz ulgę za rok, w którym działalność trwała.",
)
_BRAK_WSPOLNIKA = (
    "firma.brak_wspolnika",
    "Wybrany wspólnik nie ma udziału w tym roku.",
    "Wybierz wspólnika, którego okres obejmuje ten rok.",
)
_BRAK_ZGLOSZENIA = (
    "pit.ulga_zgloszenie_brak",
    "Tego zgłoszenia nie ma albo już je cofnięto.",
    "Wybierz zgłoszenie z listy.",
)
_POWTORZONY_ROK = (
    "pit.termo_powtorzony_rok",
    "Dwa wiersze mają ten sam rok pierwszego wydatku.",
    "Połącz je w jeden.",
)
_ZLY_DZIEN_ROKU = (
    "pit.termo_zly_dzien_roku",
    "To musi być 31 grudnia roku pierwszego wydatku.",
    "Popraw datę.",
)
_BRAK_DNIA = (
    "pit.termo_brak_dnia",
    "Brakuje dnia zakończenia prac.",
    "Wpisz dzień albo zaznacz, że prace trwają.",
)
_BRAK_HISTORII = (
    "pit.ulga_brak_historii",
    "Nie ma wpisanych ulg z wcześniejszych lat.",
    "Wpisz je na ekranie „Ulgi z wcześniejszych lat”.",
)
_BRAK_POZWOLENIA = (
    "pit.zabytek_brak_pozwolenia",
    "Zaznacz, czy było pozwolenie konserwatora.",
    "Uzupełnij odpowiedź.",
)
_ASI_BRAK_UDZIALU = (
    "pit.asi_brak_udzialu",
    "Podaj udział ASI w tej spółce.",
    "Wpisz ułamek, na przykład 0,05.",
)
_ASI_ZA_DUZO = (
    "pit.asi_za_duzo",
    "Zbyte udziały mają większe odliczenie, niż zapisano.",
    "Popraw kwoty albo wpisz ulgi z wcześniejszych lat.",
)
_TERMINAL_BRAK_DNIA = (
    "pit.terminal_brak_dnia",
    "Podaj dzień rozpoczęcia albo zakończenia programu.",
    "Uzupełnij datę.",
)
_TERMINAL_BRAK_OKRESOW = (
    "pit.terminal_brak_okresow",
    "Podaj liczbę miesięcy albo kwartałów ze zwrotem.",
    "Policzysz je z rozliczeń VAT.",
)
_TERMINAL_BRAK_ROZLICZENIA = (
    "pit.terminal_brak_rozliczenia",
    "Podaj, czy VAT rozliczasz miesięcznie, czy kwartalnie.",
    "Wybierz rozliczenie z listy.",
)
# Ekspansja odlicza koszty tylko z lat do 2026 r., a od 2027 r. zostają same reszty (art. 6 ust. 1 DU/2026/1541).
_EKSPANSJA_OSTATNI_ROK = 2026
_EKSPANSJA_UCHYLONA = (
    "pit.ekspansja_uchylona",
    "Od 2027 roku nie ma ulgi na zwiększenie przychodów.",
    "Odliczysz tylko resztę z lat do 2026.",
)
# Reguły pozostałych ulg dochodzą w kolejnych krokach, więc ich zgłoszenia na razie odmawiają.
_BEZ_REGULY = (
    "pit.ulga_bez_reguly",
    "Ta ulga nie jest jeszcze obsługiwana w tym programie.",
    "Zgłoś ją, gdy jej reguła zostanie wdrożona.",
)

_ZLY_PESEL = (
    "pit.wot_zly_pesel",
    "Numer PESEL jest błędny.",
    "Przepisz numer z umowy o pracę.",
)
_ROBOTYZACJA_BEZ_WYLACZEN = (
    "pit.robotyzacja_bez_wylaczen",
    "Od 2027 roku nie ma tych wyłączeń.",
    "Wpisz 0.",
)

# Zeznania roku, po których zmiana ulgi wymaga zapisania zeznania od nowa.
_RODZAJE_ZEZNANIA = ("PIT-36", "PIT-36L", "PIT-28")
_ZEZNANIE_ZAPISANE = (
    "Zeznanie za ten rok jest już zapisane. Zapisz je ponownie, żeby uwzględnić zmianę.",
)

KODY_ODMOW: tuple[str, ...] = (
    "pit.ulga_kwota_ujemna",
    "pit.ulga_koszty_za_male",
    "pit.ulga_uzyta_pozniej",
    "pit.ulga_zmiana_udzialu",
    "pit.ulga_zly_udzial",
    "pit.ulga_brak_dzialalnosci",
    "pit.ulga_zgloszenie_brak",
    "pit.ulga_bez_reguly",
    "pit.ulga_wymaga_wspolnika",
    "pit.ulga_nie_dla_spolki",
    "pit.termo_powtorzony_rok",
    "pit.termo_zly_dzien_roku",
    "pit.termo_brak_dnia",
    "pit.ulga_brak_historii",
    "pit.zabytek_brak_pozwolenia",
    "pit.asi_brak_udzialu",
    "pit.asi_za_duzo",
    "pit.terminal_brak_dnia",
    "pit.terminal_brak_okresow",
    "pit.terminal_brak_rozliczenia",
    "pit.wot_zly_pesel",
    "pit.robotyzacja_bez_wylaczen",
    "pit.ekspansja_uchylona",
)


def _koniec_dzialalnosci(k: Kontekst, rok: int) -> date:
    # Cechy bierze się z 31 grudnia albo z dnia zaprzestania, jeśli firmę zamknięto w roku.
    koniec = date(rok, 12, 31)
    zaprzestanie = dzien_zaprzestania(k)
    if zaprzestanie is None or zaprzestanie >= koniec:
        return koniec
    if zaprzestanie < date(rok, 1, 1):
        raise Odmowa(*_BRAK_DZIALALNOSCI, pole="rok")
    return zaprzestanie


def podatnik_ulgi(k: Kontekst, rok: int, wspolnik_id: str | None) -> PodatnikUlgi:
    """Kto w roku zgłasza ulgę, jakie ma cechy i jakie udziały w roku."""
    koniec = _koniec_dzialalnosci(k, rok)
    cechy = k.firma.na_dzien(koniec)
    match cechy.forma:
        case Forma.JDG:
            return PodatnikUlgi(None, cechy, ((1, 1),))
        case Forma.SPOLKA_CYWILNA:
            return _podatnik_spolki_cywilnej(k, rok, koniec, wspolnik_id)
        case Forma.SPOLKA_ZOO:
            raise Odmowa(*ULGA_NIE_DLA_SPOLKI)
        case _:
            assert_never(cechy.forma)


def _podatnik_spolki_cywilnej(k: Kontekst, rok: int, koniec: date, wspolnik_id: str | None) -> PodatnikUlgi:
    if wspolnik_id is None:
        raise Odmowa(*ULGA_WYMAGA_WSPOLNIKA, pole="wspolnik_id")
    osoba_id = usluga_osoby.osoba_wspolnika(k, wspolnik_id)
    if osoba_id is None:
        raise Odmowa(*_BRAK_WSPOLNIKA, pole="wspolnik_id")
    poczatek = date(rok, 1, 1)
    okna: list[tuple[str, date, int, int]] = []
    for wiersz in usluga_osoby.okna_osoby(k, osoba_id, rok):
        # Okno wspólnika przycina się do roku i do końca działalności, bo poza nią udziału nie ma.
        od = max(wiersz.od, poczatek)
        do = koniec if wiersz.do is None else min(wiersz.do, koniec)
        if od > do:
            continue
        okna.append((wiersz.id, do, wiersz.licznik, wiersz.mianownik))
    if not okna:
        raise Odmowa(*_BRAK_WSPOLNIKA, pole="wspolnik_id")
    ostatni_id, ostatni_dzien, _, _ = okna[-1]
    cechy = k.firma.cechy_wspolnika(ostatni_id, ostatni_dzien)
    return PodatnikUlgi(osoba_id, cechy, tuple((licznik, mianownik) for _, _, licznik, mianownik in okna))


def _udzial(podatnik: PodatnikUlgi, licznik: int | None, mianownik: int | None) -> tuple[int, int]:
    """Udział, którym liczy się koszty. Pusty udział bierze się z roku, a zmiany w roku wymagają wpisu."""
    if licznik is None and mianownik is None:
        if len(set(podatnik.udzialy)) != 1:
            raise Odmowa(*_ZMIANA_UDZIALU, pole="udzial_licznik")
        return podatnik.udzialy[0]
    # Udział mniejszy od jedności to licznik albo mianownik poniżej 1, a ułamek większy od 1 nie istnieje.
    if licznik is None or mianownik is None or licznik < 1 or mianownik < 1 or licznik > mianownik:
        raise Odmowa(*_ZLY_UDZIAL, pole="udzial_licznik")
    return licznik, mianownik


def _kontroluj_prototyp(z: ZgloszeniePrototyp, podatnik: PodatnikUlgi) -> None:
    kwoty = (
        ("koszty_produkcji", z.koszty_produkcji),
        ("koszty_wprowadzenia", z.koszty_wprowadzenia),
        ("zwrocone_lub_odliczone", z.zwrocone_lub_odliczone),
        ("w_dochodzie_zwolnionym", z.w_dochodzie_zwolnionym),
    )
    for pole, kwota in kwoty:
        if kwota < 0:
            raise Odmowa(*_KWOTA_UJEMNA, pole=pole)
    if z.zwrocone_lub_odliczone + z.w_dochodzie_zwolnionym > z.koszty_produkcji + z.koszty_wprowadzenia:
        raise Odmowa(*_KOSZTY_ZA_MALE, pole="zwrocone_lub_odliczone")
    _udzial(podatnik, z.udzial_licznik, z.udzial_mianownik)


def _sprawdz_dostepnosc[D](wybor: Wybor[D], podatnik: PodatnikUlgi, dzien: date) -> None:
    # Odmowę z tabeli wyboru pokazuje się już przy zgłoszeniu, żeby nie zapisać ulgi, której nie ma.
    dostepnosc = wybor.dostepnosc(podatnik.cechy, dzien)
    if dostepnosc.stan is Stan.LICZY:
        return
    odmowa = dostepnosc.odmowa
    if odmowa is None:
        raise ValueError(f"Tabela {wybor.klucz} nie liczy i nie podaje odmowy.")
    raise Odmowa(odmowa.kod, odmowa.komunikat, odmowa.co_dalej, przepisy=odmowa.przepisy)


def _kontroluj_rok_pierwszego(lata: set[date], koniec: date, i: int) -> None:
    # Jeden wiersz na rok pierwszego wydatku, a przedsięwzięcie kończy się zawsze 31 grudnia tego roku.
    pole = f"pozycje.{i}.koniec_roku_pierwszego_wydatku"
    if (koniec.month, koniec.day) != (12, 31):
        raise Odmowa(*_ZLY_DZIEN_ROKU, pole=pole)
    if koniec in lata:
        raise Odmowa(*_POWTORZONY_ROK, pole=pole)
    lata.add(koniec)


def _kontroluj_termo(pozycje: tuple[WydatekTermo, ...]) -> None:
    lata: set[date] = set()
    for i, pozycja in enumerate(pozycje):
        kwoty = (
            ("wydatki", pozycja.wydatki),
            ("vat_odliczony", pozycja.vat_odliczony),
            ("dofinansowanie_i_zwroty", pozycja.dofinansowanie_i_zwroty),
            ("ujete_gdzie_indziej", pozycja.ujete_gdzie_indziej),
        )
        for pole, kwota in kwoty:
            if kwota < 0:
                raise Odmowa(*_KWOTA_UJEMNA, pole=f"pozycje.{i}.{pole}")
        if pozycja.vat_odliczony + pozycja.dofinansowanie_i_zwroty + pozycja.ujete_gdzie_indziej > pozycja.wydatki:
            raise Odmowa(*_KOSZTY_ZA_MALE, pole=f"pozycje.{i}.wydatki")
        _kontroluj_rok_pierwszego(lata, pozycja.koniec_roku_pierwszego_wydatku, i)


def _kontroluj_doliczenie_termo(pozycje: tuple[PozycjaDoliczeniaTermo, ...]) -> None:
    lata: set[date] = set()
    for i, pozycja in enumerate(pozycje):
        for pole, kwota in (
            ("zwrot_w_roku", pozycja.zwrot_w_roku),
            ("doliczono_poza_programem", pozycja.doliczono_poza_programem),
        ):
            if kwota < 0:
                raise Odmowa(*_KWOTA_UJEMNA, pole=f"pozycje.{i}.{pole}")
        # Bez dnia zakończenia program musi wiedzieć, że prace trwają, inaczej nie ustali, czy były w terminie.
        if not pozycja.prace_trwaja and pozycja.dzien_zakonczenia is None:
            raise Odmowa(*_BRAK_DNIA, pole=f"pozycje.{i}.dzien_zakonczenia")
        _kontroluj_rok_pierwszego(lata, pozycja.koniec_roku_pierwszego_wydatku, i)


def _kontroluj_zabytki(pozycje: tuple[WydatekZabytek, ...]) -> None:
    for i, pozycja in enumerate(pozycje):
        kwoty = (
            ("wydatki", pozycja.wydatki),
            ("vat_odliczony", pozycja.vat_odliczony),
            ("wylaczone", pozycja.wylaczone),
        )
        for pole, kwota in kwoty:
            if kwota < 0:
                raise Odmowa(*_KWOTA_UJEMNA, pole=f"pozycje.{i}.{pole}")
        if pozycja.vat_odliczony + pozycja.wylaczone > pozycja.wydatki:
            raise Odmowa(*_KOSZTY_ZA_MALE, pole=f"pozycje.{i}.wydatki")
        if pozycja.rodzaj is RodzajZabytku.PRACE and pozycja.pozwolenie is None:
            raise Odmowa(*_BRAK_POZWOLENIA, pole=f"pozycje.{i}.pozwolenie")


def _kontroluj_doliczenie_zabytki(pozycje: tuple[ZwrotZabytku, ...]) -> None:
    for i, pozycja in enumerate(pozycje):
        for pole, kwota in (
            ("zwrot_wydatkow", pozycja.zwrot_wydatkow),
            ("doliczono_poza_programem", pozycja.doliczono_poza_programem),
        ):
            if kwota < 0:
                raise Odmowa(*_KWOTA_UJEMNA, pole=f"pozycje.{i}.{pole}")


def _kontroluj_asi(pozycje: tuple[NabycieAsi, ...]) -> None:
    for i, pozycja in enumerate(pozycje):
        if pozycja.wydatki < 0:
            raise Odmowa(*_KWOTA_UJEMNA, pole=f"pozycje.{i}.wydatki")
        if pozycja.cel is CelAsi.SPOLKA_KAPITALOWA and pozycja.udzial_asi is None:
            raise Odmowa(*_ASI_BRAK_UDZIALU, pole=f"pozycje.{i}.udzial_asi")


def _kontroluj_zbycie_asi(k: Kontekst, z: ZgloszenieZbyciaAsi, osoba_id: int | None) -> None:
    for i, pozycja in enumerate(z.pozycje):
        if pozycja.odliczono_na_zbyte < 0:
            raise Odmowa(*_KWOTA_UJEMNA, pole=f"pozycje.{i}.odliczono_na_zbyte")
    # Zbyte udziały nie mogą mieć większego odliczenia niż zapisano, więc sumuje się je po roku nabycia:
    # z czynnych zgłoszeń i z tego zgłoszenia.
    zbyte: dict[int, Decimal] = {}
    zapisane = (
        pozycja
        for wiersz in baza.czynne_zgloszenia(k.conn, RodzajZgloszenia.DOLICZENIE.value, Ulga.ASI.value, osoba_id)
        for pozycja in z_json(ZgloszenieZbyciaAsi, wiersz.tresc).pozycje
    )
    for pozycja in (*zapisane, *z.pozycje):
        rok = pozycja.dzien_nabycia.year
        zbyte[rok] = zbyte.get(rok, Decimal(0)) + pozycja.odliczono_na_zbyte
    for rok, suma in zbyte.items():
        odliczone = z_groszy(baza.suma_odliczen_ulgi_roku_gr(k.conn, Ulga.ASI.value, rok, osoba_id))
        if suma > odliczone:
            raise Odmowa(*_ASI_ZA_DUZO, pole="pozycje")


def _kontroluj_terminal(z: ZgloszenieTerminal, podatnik: PodatnikUlgi) -> None:
    if z.wydatki < 0:
        raise Odmowa(*_KWOTA_UJEMNA, pole="wydatki")
    if z.tytul is TytulTerminala.ZWROT_VAT:
        if z.okresy_zwrotu is None:
            raise Odmowa(*_TERMINAL_BRAK_OKRESOW, pole="okresy_zwrotu")
        if z.rozliczenie_vat is None:
            raise Odmowa(*_TERMINAL_BRAK_ROZLICZENIA, pole="rozliczenie_vat")
    elif z.dzien_poczatku is None:
        raise Odmowa(*_TERMINAL_BRAK_DNIA, pole="dzien_poczatku")
    _udzial(podatnik, z.udzial_licznik, z.udzial_mianownik)


def _kontroluj_wot(z: ZgloszenieWot, podatnik: PodatnikUlgi) -> None:
    for numer, zolnierz in enumerate(z.pozycje):
        if not sprawdz_pesel(zolnierz.pesel):
            raise Odmowa(*_ZLY_PESEL, pole=f"pozycje.{numer}.pesel")
    _udzial(podatnik, z.udzial_licznik, z.udzial_mianownik)


def _kontroluj_robotyzacje(z: ZgloszenieRobotyzacja, podatnik: PodatnikUlgi) -> None:
    kwoty = (
        ("koszty", z.koszty),
        ("koszty_wylaczone", z.koszty_wylaczone),
        ("zwrocone_lub_odliczone", z.zwrocone_lub_odliczone),
        ("w_dochodzie_zwolnionym", z.w_dochodzie_zwolnionym),
    )
    for pole, kwota in kwoty:
        if kwota < 0:
            raise Odmowa(*_KWOTA_UJEMNA, pole=pole)
    if z.rok >= 2027 and z.koszty_wylaczone != 0:
        raise Odmowa(*_ROBOTYZACJA_BEZ_WYLACZEN, pole="koszty_wylaczone")
    if z.koszty_wylaczone + z.zwrocone_lub_odliczone + z.w_dochodzie_zwolnionym > z.koszty:
        raise Odmowa(*_KOSZTY_ZA_MALE, pole="zwrocone_lub_odliczone")
    _udzial(podatnik, z.udzial_licznik, z.udzial_mianownik)


def _kontroluj_zbycie_robota(z: ZgloszenieZbyciaRobota) -> None:
    for numer, pozycja in enumerate(z.pozycje):
        if pozycja.odliczono_od_skladnika < 0:
            raise Odmowa(*_KWOTA_UJEMNA, pole=f"pozycje.{numer}.odliczono_od_skladnika")


def _kontroluj_ekspansji(z: ZgloszenieEkspansja, podatnik: PodatnikUlgi) -> None:
    if z.rok > _EKSPANSJA_OSTATNI_ROK:
        raise Odmowa(*_EKSPANSJA_UCHYLONA, pole="rok")
    kwoty = (
        ("koszty", z.koszty),
        ("zwrocone_lub_odliczone", z.zwrocone_lub_odliczone),
        ("w_dochodzie_zwolnionym", z.w_dochodzie_zwolnionym),
    )
    for pole, kwota in kwoty:
        if kwota < 0:
            raise Odmowa(*_KWOTA_UJEMNA, pole=pole)
    if z.zwrocone_lub_odliczone + z.w_dochodzie_zwolnionym > z.koszty:
        raise Odmowa(*_KOSZTY_ZA_MALE, pole="zwrocone_lub_odliczone")
    _udzial(podatnik, z.udzial_licznik, z.udzial_mianownik)


def _kontroluj_wzrostu(z: ZgloszenieWzrostu) -> None:
    kwoty = (
        ("przychody_bazowe", z.przychody_bazowe),
        ("przychody_rok_pierwszy", z.przychody_rok_pierwszy),
        ("przychody_rok_drugi", z.przychody_rok_drugi),
    )
    for pole, kwota in kwoty:
        if kwota < 0:
            raise Odmowa(*_KWOTA_UJEMNA, pole=pole)


def _kontroluj_sponsoringu(z: ZgloszenieSponsoring, podatnik: PodatnikUlgi) -> None:
    for i, pozycja in enumerate(z.pozycje):
        if pozycja.kwota < 0:
            raise Odmowa(*_KWOTA_UJEMNA, pole=f"pozycje.{i}.kwota")
        if pozycja.zwrocone_lub_odliczone < 0:
            raise Odmowa(*_KWOTA_UJEMNA, pole=f"pozycje.{i}.zwrocone_lub_odliczone")
        if pozycja.zwrocone_lub_odliczone > pozycja.kwota:
            raise Odmowa(*_KOSZTY_ZA_MALE, pole=f"pozycje.{i}.zwrocone_lub_odliczone")
    _udzial(podatnik, z.udzial_licznik, z.udzial_mianownik)


def _kontroluj(k: Kontekst, z: Zgloszenie, podatnik: PodatnikUlgi) -> None:
    match z:
        case ZgloszeniePrototyp():
            _sprawdz_dostepnosc(ULGA_PROTOTYP, podatnik, date(z.rok, 12, 31))
            _kontroluj_prototyp(z, podatnik)
        case ZgloszenieTermo():
            _sprawdz_dostepnosc(ULGA_TERMOMODERNIZACJA, podatnik, date(z.rok, 12, 31))
            _kontroluj_termo(z.pozycje)
            if z.wczesniejsze is WczesniejszeUlgi.WPISANE and not baza.czynna_kwota_ulgi_przed(
                k.conn, Ulga.TERMOMODERNIZACJA.value, z.rok, podatnik.osoba_id
            ):
                raise Odmowa(*_BRAK_HISTORII, pole="wczesniejsze")
        case ZgloszenieDoliczeniaTermo():
            _sprawdz_dostepnosc(DOLICZENIE_TERMOMODERNIZACJA, podatnik, date(z.rok, 12, 31))
            _kontroluj_doliczenie_termo(z.pozycje)
            if z.wczesniejsze is WczesniejszeUlgi.WPISANE and not baza.czynna_kwota_ulgi_przed(
                k.conn, Ulga.TERMOMODERNIZACJA.value, z.rok, podatnik.osoba_id
            ):
                raise Odmowa(*_BRAK_HISTORII, pole="wczesniejsze")
        case ZgloszenieZabytki():
            _sprawdz_dostepnosc(ULGA_ZABYTKI, podatnik, date(z.rok, 12, 31))
            _kontroluj_zabytki(z.pozycje)
        case ZgloszenieDoliczeniaZabytki():
            _sprawdz_dostepnosc(DOLICZENIE_ZABYTKI, podatnik, date(z.rok, 12, 31))
            _kontroluj_doliczenie_zabytki(z.pozycje)
            if z.wczesniejsze is WczesniejszeUlgi.WPISANE and not baza.czynna_kwota_ulgi_przed(
                k.conn, Ulga.ZABYTKI.value, z.rok, podatnik.osoba_id
            ):
                raise Odmowa(*_BRAK_HISTORII, pole="wczesniejsze")
        case ZgloszenieAsi():
            _sprawdz_dostepnosc(ULGA_ASI, podatnik, date(z.rok, 12, 31))
            _kontroluj_asi(z.pozycje)
        case ZgloszenieZbyciaAsi():
            _sprawdz_dostepnosc(DOLICZENIE_ASI, podatnik, date(z.rok, 12, 31))
            if z.wczesniejsze is WczesniejszeUlgi.WPISANE and not baza.czynna_kwota_ulgi_przed(
                k.conn, Ulga.ASI.value, z.rok, podatnik.osoba_id
            ):
                raise Odmowa(*_BRAK_HISTORII, pole="wczesniejsze")
            _kontroluj_zbycie_asi(k, z, podatnik.osoba_id)
        case ZgloszenieTerminal():
            _sprawdz_dostepnosc(ULGA_TERMINAL, podatnik, date(z.rok, 12, 31))
            _kontroluj_terminal(z, podatnik)
        case ZgloszenieWot():
            _sprawdz_dostepnosc(ULGA_WOT, podatnik, date(z.rok, 12, 31))
            _kontroluj_wot(z, podatnik)
        case ZgloszenieRobotyzacja():
            _sprawdz_dostepnosc(ULGA_ROBOTYZACJA, podatnik, date(z.rok, 12, 31))
            _kontroluj_robotyzacje(z, podatnik)
        case ZgloszenieZbyciaRobota():
            _sprawdz_dostepnosc(DOLICZENIE_ROBOTYZACJA, podatnik, date(z.rok, 12, 31))
            _kontroluj_zbycie_robota(z)
        case ZgloszenieEkspansja():
            _sprawdz_dostepnosc(ULGA_ZWIEKSZENIE_PRZYCHODOW, podatnik, date(z.rok, 12, 31))
            _kontroluj_ekspansji(z, podatnik)
        case ZgloszenieWzrostu():
            _sprawdz_dostepnosc(DOLICZENIE_ZWIEKSZENIE_PRZYCHODOW, podatnik, date(z.rok, 12, 31))
            _kontroluj_wzrostu(z)
            if z.wczesniejsze is WczesniejszeUlgi.WPISANE and not baza.czynna_kwota_ulgi_przed(
                k.conn, Ulga.ZWIEKSZENIE_PRZYCHODOW.value, z.rok, podatnik.osoba_id
            ):
                raise Odmowa(*_BRAK_HISTORII, pole="wczesniejsze")
        case ZgloszenieSponsoring():
            _sprawdz_dostepnosc(ULGA_SPONSORING, podatnik, date(z.rok, 12, 31))
            _kontroluj_sponsoringu(z, podatnik)
        case _:
            raise Odmowa(*_BEZ_REGULY)


def _zeznanie_zapisane(k: Kontekst, rok: int, osoba_id: int | None) -> bool:
    # Zapisane zeznanie trzyma stare kwoty, więc użytkownik musi je zapisać ponownie po zmianie zgłoszenia.
    okres = Okres.rok(rok)
    return any(usluga_zlozenia.deklaracje(k, rodzaj, okres, osoba_id) for rodzaj in _RODZAJE_ZEZNANIA)


def _dzien_wpisu(utworzono: str) -> date:
    # Zapis jest w UTC, a lista pokazuje dzień w Polsce, bo tak go liczy się w urzędzie.
    return datetime.fromisoformat(utworzono).astimezone(ZoneInfo("Europe/Warsaw")).date()


def pokaz_zgloszenia(k: Kontekst, p: PokazZgloszenia) -> ListaZgloszen:
    """Czynne zgłoszenia ulg i doliczeń za rok, wszystkich osób."""
    nazwy: dict[int, str] = {}
    wiersze: list[WierszListyZgloszen] = []
    for w in baza.zgloszenia_roku(k.conn, p.rok):
        wspolnik: str | None = None
        if w.osoba_id is not None:
            if w.osoba_id not in nazwy:
                osoba = usluga_osoby.osoba(k, w.osoba_id)
                nazwy[w.osoba_id] = f"{osoba.imie} {osoba.nazwisko}"
            wspolnik = nazwy[w.osoba_id]
        wiersze.append(
            WierszListyZgloszen(
                id=w.id,
                rok=p.rok,
                ulga=RodzajUlgi(w.ulga),
                rodzaj=RodzajZgloszenia(w.rodzaj),
                wspolnik=wspolnik,
                dzien_wpisu=_dzien_wpisu(w.utworzono),
            )
        )
    return ListaZgloszen(wiersze=tuple(wiersze), uwagi=())


def zglos_ulge(k: Kontekst, z: Zgloszenie) -> ZapisaneZgloszenie:
    """Zapisuje zgłoszenie ulgi albo doliczenia. Zgłoszenie nic nie odlicza, odliczenie liczy zapis do zeznania."""
    rodzaj, ulga = rodzaj_i_ulga(z)
    podatnik = podatnik_ulgi(k, z.rok, z.wspolnik_id)
    _kontroluj(k, z, podatnik)
    if baza.uzyto_pozniej(k.conn, ulga.value, z.rok, podatnik.osoba_id):
        raise Odmowa(*_UZYTA_POZNIEJ, pole="rok")
    uwagi = _ZEZNANIE_ZAPISANE if _zeznanie_zapisane(k, z.rok, podatnik.osoba_id) else ()
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "pit.zglos_ulge")
        try:
            zgloszenie_id = baza.dodaj_zgloszenie(
                k.conn,
                rodzaj=rodzaj.value,
                ulga=ulga.value,
                rok=z.rok,
                osoba_id=podatnik.osoba_id,
                tresc=do_json(z),
                teraz=teraz,
            )
        except sqlite3.IntegrityError as blad:
            # Wyzwalacz czynnego zgłoszenia zwraca odmowę, a inny błąd bazy zostaje błędem programu.
            odmowa = jako_odmowa(blad)
            if odmowa is None:
                raise
            raise odmowa from blad
        dziennik.zapisz(
            k, "pit.ulga_zgloszenie_zapisz", "ulga_zgloszenie", zgloszenie_id, None,
            baza.wczytaj_zgloszenie(k.conn, zgloszenie_id),
        )
    return ZapisaneZgloszenie(zgloszenie_id, "Zgłoszenie zapisano.", uwagi)


def cofnij_zgloszenie(k: Kontekst, c: CofnijZgloszenie) -> ZapisaneZgloszenie:
    if not baza.zgloszenie_czynne(k.conn, c.id):
        raise Odmowa(*_BRAK_ZGLOSZENIA, pole="id")
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "pit.cofnij_zgloszenie_ulgi")
        cofniecie_id = baza.cofnij_zgloszenie(k.conn, c.id, c.powod, teraz)
        dziennik.zapisz(
            k, "pit.ulga_zgloszenie_cofnij", "ulga_zgloszenie", cofniecie_id, None,
            baza.wczytaj_zgloszenie(k.conn, cofniecie_id), powod=c.powod,
        )
    return ZapisaneZgloszenie(cofniecie_id, "Cofnięto zgłoszenie.", ())


class StanTermo(Enum):
    W_TOKU = "w_toku"
    W_TERMINIE = "w_terminie"
    PO_TERMINIE = "po_terminie"
    BRAK_ODPOWIEDZI = "brak_odpowiedzi"


def stan_termo(k: Kontekst, koniec_roku_pierwszego_wydatku: date, rok: int, osoba_id: int | None) -> StanTermo:
    """Czy przedsięwzięcie termomodernizacyjne skończyło się w terminie, liczone przy zeznaniu za `rok`."""
    koniec = koniec_roku_pierwszego_wydatku
    # Liczba lat bierze się z roku zeznania, bo tak obowiązuje ulga, którą się odlicza.
    lata = k.przepisy.wartosc("pit.termo_lata_zakonczenia", date(rok, 12, 31)).wartosc
    termin = date(koniec.year + int(lata), 12, 31)
    if rok < termin.year:
        return StanTermo.W_TOKU
    # Odpowiedź daje doliczenie z roku terminu, a brak pozycji dla tego przedsięwzięcia znaczy, że odpowiedzi nie ma.
    zgloszenie = baza.czynne_zgloszenie(
        k.conn, RodzajZgloszenia.DOLICZENIE.value, Ulga.TERMOMODERNIZACJA.value, termin.year, osoba_id
    )
    if zgloszenie is not None:
        for pozycja in z_json(ZgloszenieDoliczeniaTermo, zgloszenie.tresc).pozycje:
            if pozycja.koniec_roku_pierwszego_wydatku == koniec:
                zakonczenie = pozycja.dzien_zakonczenia
                if zakonczenie is not None and zakonczenie <= termin:
                    return StanTermo.W_TERMINIE
                return StanTermo.PO_TERMINIE
    # Termin sprzed pierwszego dnia reguły: przedsięwzięcia zakończone w terminie wpisuje użytkownik, więc brak wpisu znaczy, że zakończyło się w terminie.
    if termin < ULGA_TERMOMODERNIZACJA.od:
        return StanTermo.W_TERMINIE
    return StanTermo.BRAK_ODPOWIEDZI

