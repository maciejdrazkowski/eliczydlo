"""Operacje inwentaryzacji: plan, zapis spisu, rozliczenie różnicy i storno spisu.

Żadnych reguł ani SQL tutaj. Formularz zbiera pola, a usługa je sprawdza i zapisuje.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_dekret import Strona
from eliczydlo.moduly.ksiegi.dane_inwentaryzacja import (
    PlanInwentaryzacji,
    WierszPlanu,
    PowodInwentaryzacji,
    RodzajSkladnika,
    RozliczRoznice,
    StornujInwentaryzacje,
    ListaPlanu,
    WynikInwentaryzacji,
    WynikRozliczenia,
    ZapiszInwentaryzacje,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    KolumnaWyniku,
    KrokPotwierdzenia,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_NAZWY_RODZAJU = (
    (RodzajSkladnika.GOTOWKA, "Gotówka"),
    (RodzajSkladnika.PAPIERY_MATERIALNE, "Papiery materialne"),
    (RodzajSkladnika.ZAPASY, "Zapasy"),
    (RodzajSkladnika.ZAPASY_STRZEZONE, "Zapasy w strzeżonym terenie"),
    (RodzajSkladnika.SRODKI_TRWALE, "Środki trwałe"),
    (RodzajSkladnika.SRODKI_TRWALE_STRZEZONE, "Środki trwałe w strzeżonym terenie"),
    (RodzajSkladnika.NIERUCHOMOSC, "Nieruchomość"),
    (RodzajSkladnika.NIERUCHOMOSC_INWESTYCYJNA, "Nieruchomość inwestycyjna"),
    (RodzajSkladnika.MASZYNY_W_BUDOWIE, "Maszyny w budowie poza terenem strzeżonym"),
    (RodzajSkladnika.RACHUNEK_BANKOWY, "Rachunek bankowy"),
    (RodzajSkladnika.NALEZNOSC, "Należność"),
    (RodzajSkladnika.POZYCZKA_UDZIELONA, "Pożyczka udzielona"),
    (RodzajSkladnika.POWIERZONE_KONTRAHENTOM, "Składnik powierzony kontrahentom"),
    (RodzajSkladnika.GRUNT_LUB_PRAWO, "Grunt albo prawo"),
    (RodzajSkladnika.SRODEK_TRUDNO_DOSTEPNY, "Środek trudno dostępny"),
    (RodzajSkladnika.NALEZNOSC_SPORNA, "Należność sporna"),
    (RodzajSkladnika.ROZRACHUNEK_Z_OSOBA_BEZ_KSIAG, "Rozrachunek z osobą bez ksiąg"),
    (RodzajSkladnika.PUBLICZNOPRAWNE, "Rozrachunek publicznoprawny"),
    (RodzajSkladnika.POZOSTALE, "Pozostałe składniki"),
)

_NAZWY_POWODU = (
    (PowodInwentaryzacji.KONIEC_ROKU, "Koniec roku obrotowego"),
    (PowodInwentaryzacji.ZAKONCZENIE_DZIALALNOSCI, "Zakończenie działalności"),
    (PowodInwentaryzacji.LIKWIDACJA, "Otwarcie likwidacji"),
    (PowodInwentaryzacji.UPADLOSC, "Ogłoszenie upadłości"),
)

_NAZWY_STRONY = ((Strona.WN, "Wn"), (Strona.MA, "Ma"))

_EKRAN = "/ksiegi/inwentaryzacja"

_POZYCJE_SPISU = (
    PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj składnika", nazwy=_NAZWY_RODZAJU),
    PoleWejscia(nazwa="opis", etykieta="Opis składnika"),
    PoleWejscia(nazwa="konto", etykieta="Numer konta"),
    PoleWejscia(nazwa="strona", etykieta="Strona salda", nazwy=_NAZWY_STRONY),
    PoleWejscia(nazwa="data_spisu", etykieta="Data spisu"),
    PoleWejscia(nazwa="stan_stwierdzony", etykieta="Stan stwierdzony w spisie, zł"),
    PoleWejscia(nazwa="zwiekszenia", etykieta="Przychody od spisu do dnia ustalenia, zł"),
    PoleWejscia(nazwa="zmniejszenia", etykieta="Rozchody od spisu do dnia ustalenia, zł"),
    PoleWejscia(
        nazwa="wylaczone_z_okna",
        etykieta="Składnik wyłączony z okna spisu (materiały i produkty w toku)",
    ),
    PoleWejscia(nazwa="wyjasnienie", etykieta="Wyjaśnienie różnicy", nieobowiazkowe=True),
)

_POLA_ZAPISU = (
    PoleWejscia(nazwa="okres_obrotowy_id", etykieta="Rok obrotowy"),
    PoleWejscia(nazwa="powod", etykieta="Powód spisu", nazwy=_NAZWY_POWODU),
    PoleWejscia(
        nazwa="data_zdarzenia",
        etykieta="Dzień zdarzenia, przy końcu roku koniec roku obrotowego",
        nieobowiazkowe=True,
    ),
    PoleWejscia(nazwa="osoba", etykieta="Osoba odpowiedzialna za spis"),
    PoleWejscia(nazwa="metoda_podstawowa_niemozliwa", etykieta="Metody podstawowej nie da się zastosować"),
    PoleWejscia(nazwa="pozycje", etykieta="Pozycje spisu", pozycje=_POZYCJE_SPISU),
)

_DANE_SPISU = (
    KolumnaWyniku(nazwa="liczba_pozycji", naglowek="Pozycje"),
    KolumnaWyniku(nazwa="liczba_roznic", naglowek="Z różnicą"),
)


def _zdanie_zapisu(w: WynikInwentaryzacji) -> str:
    return f"Zapisano inwentaryzację nr {w.id}: pozycji {w.liczba_pozycji}, z różnicą {w.liczba_roznic}."


def _zdanie_rozliczenia(w: WynikRozliczenia) -> str:
    return f"Rozliczono różnicę w pozycji {w.pozycja_id} dekretem nr {w.dekret_id}."


def _zdanie_storna(_: int) -> str:
    return "Wystornowano inwentaryzację."


def _pytanie_storna(w: WynikInwentaryzacji) -> str:
    return f"Wystornować spis z {w.liczba_pozycji} pozycjami, z czego {w.liczba_roznic} z różnicą?"


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaInwentaryzacji = (
    Operacja[PlanInwentaryzacji, ListaPlanu, WierszPlanu, Never]
    | Operacja[ZapiszInwentaryzacje, WynikInwentaryzacji, Never, Never]
    | Operacja[RozliczRoznice, WynikRozliczenia, Never, Never]
    | Operacja[StornujInwentaryzacje, int, Never, WynikInwentaryzacji]
)

OPERACJE: tuple[OperacjaInwentaryzacji, ...] = (
    Operacja(
        klucz="ksiegi.inwentaryzacja_plan",
        nazwa="Plan inwentaryzacji",
        opis="Które składniki spisuje się na koniec roku, jaką metodą i w jakim oknie. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=PlanInwentaryzacji,
        wykonaj=usluga.plan_inwentaryzacji,
        pola=(PoleWejscia(nazwa="okres_obrotowy_id", etykieta="Rok obrotowy"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="rodzaj", naglowek="Składnik", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="metoda", naglowek="Metoda"),
                KolumnaWyniku(nazwa="wymagana", naglowek="Wymagana"),
                KolumnaWyniku(nazwa="rozpocznij_od", naglowek="Od"),
                KolumnaWyniku(nazwa="zakoncz_do", naglowek="Do"),
                KolumnaWyniku(nazwa="poprzednia", naglowek="Poprzednia inwentaryzacja"),
            ),
            pusto="Nie ma składników do spisu w tym roku.",
        ),
    ),
    Operacja(
        klucz="ksiegi.inwentaryzacja_zapisz",
        nazwa="Zapisz inwentaryzację",
        opis="Spis z pozycjami. Różnica liczy się na dzień ustalenia stanu, a zapis nic nie księguje",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszInwentaryzacje,
        wykonaj=usluga.zapisz_inwentaryzacje,
        pola=_POLA_ZAPISU,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Spis cofa się stornem inwentaryzacji.",
        cofa_operacja=CofaOperacja(
            operacja="ksiegi.inwentaryzacja_stornuj",
            pole_polecenia="inwentaryzacja_id",
            pole_wyniku="id",
        ),
        ekran=_EKRAN,
    ),
    Operacja(
        klucz="ksiegi.inwentaryzacja_rozlicz",
        nazwa="Rozlicz różnicę inwentaryzacyjną",
        opis="Księguje różnicę z pozycji spisu dekretem na konto rozliczenia. Jedna różnica, jeden dekret",
        skutek=Skutek.ZAPIS,
        polecenie=RozliczRoznice,
        wykonaj=usluga.rozlicz_roznice,
        pola=(
            PoleWejscia(nazwa="pozycja_id", etykieta="Pozycja spisu"),
            PoleWejscia(nazwa="konto_rozliczenia", etykieta="Konto rozliczenia różnicy"),
            PoleWejscia(nazwa="wyjasnienie", etykieta="Wyjaśnienie różnicy"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_rozliczenia),
        cofniecie="Zapis w księgach poprawisz stornem dekretu.",
    ),
    Operacja(
        klucz="ksiegi.inwentaryzacja_stornuj",
        nazwa="Wystornuj inwentaryzację",
        opis="Odwraca spis przeciwnymi kwotami. Wolno tylko, gdy różnice z tego spisu nie są zaksięgowane",
        skutek=Skutek.ZAPIS,
        polecenie=StornujInwentaryzacje,
        wykonaj=usluga.stornuj_inwentaryzacje,
        pola=(
            PoleWejscia(nazwa="inwentaryzacja_id", etykieta="Spis do storna"),
            PoleWejscia(nazwa="powod", etykieta="Powód storna"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_storna),
        cofniecie="Zapisz inwentaryzację ponownie.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_stornuj_inwentaryzacje,
            pytanie=_pytanie_storna,
            dane=_DANE_SPISU,
            przycisk="Wystornuj spis",
        ),
    ),
)
