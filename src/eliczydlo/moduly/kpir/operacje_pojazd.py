"""Operacje ewidencji przebiegu pojazdu w KPiR: okna, stany licznika, przejazdy, potwierdzenia i odczyt przebiegu.

Bez reguł i SQL. Każda operacja woła funkcję z `usluga_pojazd`, a ta sama funkcja idzie z CLI i ze strony.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.kpir import usluga_pojazd
from eliczydlo.moduly.kpir.dane_pojazd import (
    CofnijPrzejazd,
    DodajPrzejazd,
    PokazPrzebieg,
    PotwierdzOkres,
    RozpocznijEwidencje,
    WynikPrzebiegu,
    ZakonczEwidencje,
    ZapiszLicznik,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst


def _pokaz(k: Kontekst, p: PokazPrzebieg) -> WynikPrzebiegu:
    return usluga_pojazd.pokaz_przebieg(k, p.pojazd_id, p.okres)


def _zdanie_przebiegu(w: WynikPrzebiegu) -> str:
    kompletna = w.obliczenie.ustalenie("kompletna").wartosc
    if kompletna is True:
        return "Ewidencja przebiegu za ten okres jest kompletna."
    return "Ewidencja przebiegu za ten okres jest niekompletna. Sprawdź wpisy i potwierdzenie."


type OperacjaPojazdu = (
    Operacja[RozpocznijEwidencje, int, Never, Never]
    | Operacja[ZakonczEwidencje, int, Never, Never]
    | Operacja[ZapiszLicznik, int, Never, Never]
    | Operacja[DodajPrzejazd, int, Never, Never]
    | Operacja[CofnijPrzejazd, int, Never, Never]
    | Operacja[PotwierdzOkres, int, Never, Never]
    | Operacja[PokazPrzebieg, WynikPrzebiegu, Never, Never]
)

OPERACJE: tuple[OperacjaPojazdu, ...] = (
    Operacja(
        klucz="kpir.pojazd_rozpocznij",
        nazwa="Rozpocznij ewidencję przebiegu",
        opis="Otwiera ewidencję przebiegu pojazdu od dnia z początkowym stanem licznika.",
        skutek=Skutek.ZAPIS,
        polecenie=RozpocznijEwidencje,
        wykonaj=usluga_pojazd.rozpocznij_ewidencje,
        pola=(
            PoleWejscia("pojazd_id", "Pojazd"),
            PoleWejscia("od", "Ewidencja od"),
            PoleWejscia("stan_km", "Stan licznika na początek"),
        ),
        wynik=WynikKarta(lambda w: f"Ewidencję rozpoczęto jako wpis {w}."),
        cofniecie="Ewidencji nie usuwa się. Zakończ ją i rozpocznij od nowa.",
        dzien=lambda p: p.od,
        dostepnosc=usluga_pojazd.dostepnosc_przebiegu,
    ),
    Operacja(
        klucz="kpir.pojazd_zakoncz",
        nazwa="Zakończ ewidencję przebiegu",
        opis="Zamyka ewidencję pojazdu z dniem i stanem licznika na koniec używania.",
        skutek=Skutek.ZAPIS,
        polecenie=ZakonczEwidencje,
        wykonaj=usluga_pojazd.zakoncz_ewidencje,
        pola=(
            PoleWejscia("pojazd_id", "Pojazd"),
            PoleWejscia("dzien", "Dzień zakończenia"),
            PoleWejscia("stan_km", "Stan licznika na koniec"),
        ),
        wynik=WynikKarta(lambda w: f"Ewidencję zakończono jako wpis {w}."),
        cofniecie="Zakończenia nie cofniesz. Rozpocznij ewidencję od nowa.",
        dzien=lambda p: p.dzien,
        dostepnosc=usluga_pojazd.dostepnosc_przebiegu,
    ),
    Operacja(
        klucz="kpir.pojazd_licznik",
        nazwa="Stan licznika pojazdu",
        opis="Zapisuje stan licznika na koniec okresu rozliczeniowego.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszLicznik,
        wykonaj=usluga_pojazd.zapisz_licznik,
        pola=(
            PoleWejscia("pojazd_id", "Pojazd"),
            PoleWejscia("dzien", "Dzień odczytu"),
            PoleWejscia("stan_km", "Stan licznika"),
        ),
        wynik=WynikKarta(lambda w: f"Stan licznika zapisano jako wpis {w}."),
        cofniecie="Stanu licznika nie zmienisz. Wpisz poprawny odczyt jako nowy.",
        dzien=lambda p: p.dzien,
        dostepnosc=usluga_pojazd.dostepnosc_przebiegu,
    ),
    Operacja(
        klucz="kpir.pojazd_przejazd",
        nazwa="Wpis przejazdu",
        opis="Dopisuje przejazd do ewidencji pojazdu, także udostępnienie z dwoma stanami licznika.",
        skutek=Skutek.ZAPIS,
        polecenie=DodajPrzejazd,
        wykonaj=usluga_pojazd.dodaj_przejazd,
        pola=(
            PoleWejscia("pojazd_id", "Pojazd"),
            PoleWejscia("dzien", "Data wyjazdu"),
            PoleWejscia("cel", "Cel wyjazdu"),
            PoleWejscia("skad", "Skąd"),
            PoleWejscia("dokad", "Dokąd"),
            PoleWejscia("km", "Liczba przejechanych kilometrów"),
            PoleWejscia("osoba", "Osoba kierująca"),
            PoleWejscia("podatnik", "Kierował podatnik"),
            PoleWejscia("udostepnienie", "Pojazd udostępniono innej osobie"),
            PoleWejscia("licznik_wydania", "Licznik przy wydaniu", nieobowiazkowe=True),
            PoleWejscia("licznik_zwrotu", "Licznik przy zwrocie", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(lambda w: f"Przejazd zapisano jako wpis {w}."),
        cofniecie="Przejazd cofnij i wpisz go jeszcze raz.",
        dzien=lambda p: p.dzien,
        dostepnosc=usluga_pojazd.dostepnosc_przebiegu,
    ),
    Operacja(
        klucz="kpir.pojazd_przejazd_cofnij",
        nazwa="Cofnij wpis przejazdu",
        opis="Cofa wpis przejazdu. Numer cofniętego wpisu zostaje w ewidencji, więc powstaje luka w numeracji.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijPrzejazd,
        wykonaj=usluga_pojazd.cofnij_przejazd,
        pola=(
            PoleWejscia("przejazd_id", "Wpis przejazdu"),
            PoleWejscia("powod", "Powód cofnięcia"),
        ),
        wynik=WynikKarta(lambda w: f"Cofnięcie zapisano jako wpis {w}."),
        cofniecie="Cofnięcia nie cofniesz. Wpisz przejazd ponownie.",
    ),
    Operacja(
        klucz="kpir.pojazd_potwierdz",
        nazwa="Potwierdź ewidencję za miesiąc",
        opis="Potwierdza ewidencję pojazdu za miesiąc, potrzebne do kosztów i odliczenia VAT.",
        skutek=Skutek.ZAPIS,
        polecenie=PotwierdzOkres,
        wykonaj=usluga_pojazd.potwierdz_okres,
        pola=(
            PoleWejscia("pojazd_id", "Pojazd"),
            PoleWejscia("okres", "Miesiąc"),
            PoleWejscia("dzien", "Dzień potwierdzenia"),
        ),
        wynik=WynikKarta(lambda w: f"Potwierdzenie zapisano jako wpis {w}."),
        cofniecie="Potwierdzenia nie cofniesz. Zapisz nowe potwierdzenie, jeśli trzeba.",
        dzien=lambda p: p.dzien,
        dostepnosc=usluga_pojazd.dostepnosc_przebiegu,
    ),
    Operacja(
        klucz="kpir.pojazd_przebieg",
        nazwa="Przebieg pojazdu",
        opis="Pokazuje przejazdy, stany licznika i czy ewidencja za okres jest kompletna.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPrzebieg,
        wykonaj=_pokaz,
        pola=(
            PoleWejscia("pojazd_id", "Pojazd"),
            PoleWejscia("okres", "Okres"),
        ),
        wynik=WynikKarta(_zdanie_przebiegu),
        dzien=lambda p: p.okres.do,
        dostepnosc=usluga_pojazd.dostepnosc_przebiegu,
    ),
)
