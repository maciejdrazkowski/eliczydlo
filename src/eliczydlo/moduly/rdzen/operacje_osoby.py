"""Operacje osób, składu wspólników i numeru REGON: pokazanie, zapis, wycofanie i sprawdzenie."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_osoby, usluga_regon
from eliczydlo.moduly.rdzen.dane_osoby import (
    ListaOsob,
    ListaWspolnikow,
    PokazOsoby,
    PokazWspolnikow,
    PrzywrocOsobe,
    Rola,
    UstawWspolnikow,
    WycofajOsobe,
    ZapiszOsobe,
)
from eliczydlo.moduly.rdzen.dane_regon import RodzajRegon, SprawdzRegon
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.slad import Obliczenie

# Nazwy muszą objąć wszystkie wartości wyliczenia, bo deklaracja operacji tego wymaga.
# Formy niemożliwe dla wspólnika odrzuca usługa kodem `firma.wspolnik_nieobslugiwany`.
_NAZWY_OPODATKOWANIA: tuple[tuple[Opodatkowanie, str], ...] = (
    (Opodatkowanie.SKALA, "Skala podatkowa"),
    (Opodatkowanie.LINIOWY, "Podatek liniowy"),
    (Opodatkowanie.RYCZALT, "Ryczałt"),
    (Opodatkowanie.CIT, "CIT"),
    (Opodatkowanie.CIT_ESTONSKI, "CIT estoński"),
    (Opodatkowanie.U_WSPOLNIKOW, "U wspólników"),
)

_NAZWY_ROL: tuple[tuple[Rola, str], ...] = (
    (Rola.WLASCICIEL, "Właściciel"),
    (Rola.OSOBA_WSPOLPRACUJACA, "Osoba współpracująca"),
    (Rola.PRACOWNIK, "Pracownik"),
    (Rola.WSPOLNIK, "Wspólnik"),
)


_POLA_ADRESU: tuple[PoleWejscia, ...] = tuple(
    PoleWejscia(nazwa, etykieta, nieobowiazkowe=True)
    for nazwa, etykieta in (
        ("wojewodztwo", "Województwo"),
        ("powiat", "Powiat"),
        ("gmina", "Gmina"),
        ("miejscowosc", "Miejscowość"),
        ("ulica", "Ulica"),
        ("nr_domu", "Numer domu"),
        ("nr_lokalu", "Numer lokalu"),
        ("kod_pocztowy", "Kod pocztowy"),
    )
)


def _pokaz_osoby(k: Kontekst, polecenie: PokazOsoby) -> ListaOsob:
    return ListaOsob(wiersze=usluga_osoby.osoby(k, polecenie.rola), uwagi=())


def _pokaz_wspolnikow(k: Kontekst, polecenie: PokazWspolnikow) -> ListaWspolnikow:
    return ListaWspolnikow(wiersze=usluga_osoby.wspolnicy(k, polecenie.dzien), uwagi=())


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaOsob = (
    Operacja[PokazOsoby, ListaOsob, Never, Never]
    | Operacja[ZapiszOsobe, int, Never, Never]
    | Operacja[WycofajOsobe, None, Never, Never]
    | Operacja[PrzywrocOsobe, None, Never, Never]
    | Operacja[PokazWspolnikow, ListaWspolnikow, Never, Never]
    | Operacja[UstawWspolnikow, None, Never, Never]
    | Operacja[SprawdzRegon, Obliczenie, Never, Never]
)

OPERACJE_OSOB: tuple[OperacjaOsob, ...] = (
    Operacja(
        klucz="rdzen.osoby",
        nazwa="Osoby firmy",
        opis="Właściciel, osoby współpracujące, pracownicy i wspólnicy zapisani w kartotece.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazOsoby,
        wykonaj=_pokaz_osoby,
        pola=(PoleWejscia("rola", "Rola", nieobowiazkowe=True, nazwy=_NAZWY_ROL),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("imie", "Imię"),
                KolumnaWyniku("nazwisko", "Nazwisko"),
                KolumnaWyniku("rola", "Rola"),
                KolumnaWyniku("pesel", "PESEL"),
                KolumnaWyniku("nip", "NIP"),
            ),
            pusto="Nie ma jeszcze osób.",
            czynnosci=(),
        ),
        menu=Menu("Firma", 25),
    ),
    Operacja(
        klucz="rdzen.osoba_zapisz",
        nazwa="Zapisz osobę",
        opis="Dodaje osobę albo zmienia dane osoby w kartotece.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszOsobe,
        wykonaj=usluga_osoby.zapisz_osobe,
        pola=(
            PoleWejscia("id", "Numer osoby", nieobowiazkowe=True),
            PoleWejscia("imie", "Imię"),
            PoleWejscia("nazwisko", "Nazwisko"),
            PoleWejscia("pesel", "PESEL", nieobowiazkowe=True),
            PoleWejscia("data_urodzenia", "Data urodzenia", nieobowiazkowe=True),
            PoleWejscia("kobieta", "Kobieta", nieobowiazkowe=True),
            PoleWejscia("nip", "NIP", nieobowiazkowe=True),
            PoleWejscia("rola", "Rola", nazwy=_NAZWY_ROL),
            PoleWejscia("kod_urzedu_skarbowego", "Urząd skarbowy", nieobowiazkowe=True),
            PoleWejscia("adres", "Adres", pozycje=_POLA_ADRESU),
            PoleWejscia("kraj_zamieszkania", "Kraj zamieszkania", nieobowiazkowe=True),
            PoleWejscia(
                "adres_zagraniczny",
                "Adres zagraniczny",
                nieobowiazkowe=True,
                pozycje=(
                    PoleWejscia("miejscowosc", "Miejscowość", nieobowiazkowe=True),
                    PoleWejscia("kod", "Kod", nieobowiazkowe=True),
                    PoleWejscia("ulica", "Ulica", nieobowiazkowe=True),
                    PoleWejscia("numer", "Numer", nieobowiazkowe=True),
                ),
            ),
            PoleWejscia("nr_zagraniczny", "Numer zagraniczny", nieobowiazkowe=True),
            PoleWejscia("kraj_wydania_numeru", "Kraj wydania numeru", nieobowiazkowe=True),
            PoleWejscia("usun_nieobowiazkowe", "Wyczyść puste pola nieobowiązkowe", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=lambda _id: "Dane osoby zostały zapisane."),
        cofniecie="Zapisz poprzednie dane.",
        menu=None,
        ekran="/firma/osoby/wpis",
    ),
    Operacja(
        klucz="rdzen.osoba_wycofaj",
        nazwa="Wycofaj osobę",
        opis="Wycofuje osobę z kartoteki. Zapis zostaje, a osoba nie jest brana pod uwagę w nowych wpisach.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajOsobe,
        wykonaj=usluga_osoby.wycofaj_osobe,
        pola=(PoleWejscia("osoba_id", "Numer osoby"),),
        wynik=WynikKarta(zdanie=lambda _nic: "Osoba została wycofana."),
        cofniecie="Przywróć osobę.",
    ),
    Operacja(
        klucz="rdzen.osoba_przywroc",
        nazwa="Przywróć osobę",
        opis="Przywraca osobę wycofaną z kartoteki.",
        skutek=Skutek.ZAPIS,
        polecenie=PrzywrocOsobe,
        wykonaj=usluga_osoby.przywroc_osobe,
        pola=(PoleWejscia("osoba_id", "Numer osoby"),),
        wynik=WynikKarta(zdanie=lambda _nic: "Osoba została przywrócona."),
        cofniecie="Wycofaj osobę.",
    ),
    Operacja(
        klucz="rdzen.wspolnicy",
        nazwa="Wspólnicy",
        opis="Skład wspólników spółki cywilnej i udziały na wybrany dzień.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazWspolnikow,
        wykonaj=_pokaz_wspolnikow,
        pola=(PoleWejscia("dzien", "Dzień"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("nazwa", "Wspólnik"),
                KolumnaWyniku("licznik", "Licznik udziału"),
                KolumnaWyniku("mianownik", "Mianownik udziału"),
                KolumnaWyniku("od", "Od"),
                KolumnaWyniku("do", "Do"),
            ),
            pusto="Nie ma wspólników na ten dzień.",
            czynnosci=(),
        ),
        menu=Menu("Firma", 20),
        dostepnosc=usluga_osoby.dostepnosc_spolki_cywilnej,
        dzien=lambda polecenie: polecenie.dzien,
    ),
    Operacja(
        klucz="rdzen.wspolnik_zapisz",
        nazwa="Zapisz wspólników",
        opis="Zapisuje cały skład wspólników spółki cywilnej od wybranego dnia.",
        skutek=Skutek.ZAPIS,
        polecenie=UstawWspolnikow,
        wykonaj=usluga_osoby.ustaw_wspolnikow,
        pola=(
            PoleWejscia("od", "Od dnia"),
            PoleWejscia(
                "wspolnicy",
                "Wspólnicy",
                pozycje=(
                    PoleWejscia("osoba_id", "Numer osoby"),
                    PoleWejscia("licznik", "Licznik udziału"),
                    PoleWejscia("mianownik", "Mianownik udziału"),
                    PoleWejscia("forma", "Opodatkowanie", nazwy=_NAZWY_OPODATKOWANIA),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=lambda _nic: "Skład wspólników został zapisany."),
        cofniecie="Zapisz poprzedni skład od tego samego dnia.",
        dostepnosc=usluga_osoby.dostepnosc_spolki_cywilnej,
        dzien=lambda polecenie: polecenie.od,
        ekran="/firma/wspolnicy",
    ),
    Operacja(
        klucz="rdzen.regon_sprawdz",
        nazwa="Sprawdź REGON",
        opis="Sprawdza długość i znaki numeru REGON. Cyfry kontrolnej program nie liczy.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzRegon,
        wykonaj=usluga_regon.sprawdz_regon,
        pola=(
            PoleWejscia("numer", "Numer REGON"),
            PoleWejscia(
                "rodzaj",
                "Rodzaj numeru",
                nazwy=((RodzajRegon.PODMIOT, "Podmiot"), (RodzajRegon.JEDNOSTKA_LOKALNA, "Jednostka lokalna")),
            ),
            PoleWejscia("dzien", "Dzień"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Długość i znaki numeru są zgodne z przepisami."),
    ),
)
