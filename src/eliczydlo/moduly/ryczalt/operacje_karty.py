"""Operacje kart sprawdzających ryczałtu: odczyty z wynikiem karty. Bez reguł, SQL i sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ryczalt import usluga_karty
from eliczydlo.moduly.ryczalt.dane import Punkt
from eliczydlo.moduly.ryczalt.dane_karty import (
    KartaWyniku,
    SprawdzOswiadczenie,
    SprawdzPrawo,
    SprawdzRzetelnosc,
    SprawdzStawkeZastepcza,
    SprawdzUtrate,
    SprawdzWolnyZawod,
    SprawdzZbycie,
    SprawdzZwolnienie,
)
from eliczydlo.moduly.ryczalt.dane_oswiadczenia import RodzajOswiadczenia
from eliczydlo.moduly.ryczalt.dane_prawo import Przyczyna
from eliczydlo.moduly.ryczalt.dane_skladniki import GrupaSkladnika, RodzajSkladnika
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_PUNKTU = (
    (Punkt.P1, "Punkt 1"),
    (Punkt.P1B, "Punkt 1b"),
    (Punkt.P2, "Punkt 2"),
    (Punkt.P2A, "Punkt 2a"),
    (Punkt.P2B, "Punkt 2b"),
    (Punkt.P3, "Punkt 3"),
    (Punkt.P4, "Punkt 4"),
    (Punkt.P5, "Punkt 5"),
    (Punkt.P6, "Punkt 6"),
    (Punkt.P7, "Punkt 7"),
    (Punkt.P8, "Punkt 8"),
    (Punkt.ZBYCIE_PRAW, "Zbycie praw"),
)
_NAZWY_PRZYCZYNY = (
    (Przyczyna.KARTA, "Karta podatkowa"),
    (Przyczyna.ZWOLNIENIE_OKRESOWE, "Zwolnienie okresowe"),
    (Przyczyna.APTEKA, "Apteka"),
    (Przyczyna.WARTOSCI_DEWIZOWE, "Obrót wartościami dewizowymi"),
    (Przyczyna.CZESCI_POJAZDOW, "Części pojazdów"),
    (Przyczyna.AKCYZA, "Wyroby akcyzowe"),
    (Przyczyna.MALZONEK, "Małżonek na skali"),
    (Przyczyna.PRACODAWCA, "Czynności ze stosunku pracy"),
    (Przyczyna.SPRZEDAZ_PRODUKTOW, "Sprzedaż produktów"),
)
_NAZWY_RODZAJU_OSWIADCZENIA = (
    (RodzajOswiadczenia.RYCZALT, "Wybór ryczałtu"),
    (RodzajOswiadczenia.REZYGNACJA, "Rezygnacja z ryczałtu"),
    (RodzajOswiadczenia.MALZONKOWIE, "Oświadczenie małżonków o najmie"),
    (RodzajOswiadczenia.MALZONKOWIE_REZYGNACJA, "Rezygnacja małżonków z najmu"),
)
_NAZWY_RODZAJU_SKLADNIKA = (
    (RodzajSkladnika.RUCHOMY, "Ruchomość"),
    (RodzajSkladnika.PRAWO_LUB_NIERUCHOMOSC, "Prawo lub nieruchomość"),
    (RodzajSkladnika.MIESZKALNY, "Grunt albo prawo związane z budynkiem mieszkalnym"),
)
_NAZWY_GRUPY_SKLADNIKA = (
    (GrupaSkladnika.SRODEK_TRWALY, "Środek trwały"),
    (GrupaSkladnika.NISKOCENNY, "Składnik niskocenny"),
    (GrupaSkladnika.KROTKOTRWALY, "Składnik krótkotrwały"),
    (GrupaSkladnika.SPOLDZIELCZE_UZYTKOWE, "Spółdzielcze prawo do lokalu"),
    (GrupaSkladnika.PO_LEASINGU, "Rzecz ruchoma z leasingu"),
)

# Karta pokazuje zdanie, a ustalenia i zastrzeżenie idą jako osobne pola.
_WYNIK_KARTY: WynikKarta[KartaWyniku] = WynikKarta(
    zdanie=lambda wynik: wynik.zdanie,
    pola=(KolumnaWyniku("ustalenia", "Ustalenia"), KolumnaWyniku("zastrzezenie", "Zastrzeżenie")),
)

_POLE_WSPOLNIKA = PoleWejscia(
    "wspolnik_id",
    "Wspólnik, tylko w spółce cywilnej",
    podpowiedz="Bez wskazania karta dotyczy firmy.",
    nieobowiazkowe=True,
)

type OperacjaKarty = (
    Operacja[SprawdzPrawo, KartaWyniku, Never, Never]
    | Operacja[SprawdzUtrate, KartaWyniku, Never, Never]
    | Operacja[SprawdzOswiadczenie, KartaWyniku, Never, Never]
    | Operacja[SprawdzZbycie, KartaWyniku, Never, Never]
    | Operacja[SprawdzStawkeZastepcza, KartaWyniku, Never, Never]
    | Operacja[SprawdzWolnyZawod, KartaWyniku, Never, Never]
    | Operacja[SprawdzZwolnienie, KartaWyniku, Never, Never]
    | Operacja[SprawdzRzetelnosc, KartaWyniku, Never, Never]
)

OPERACJE_KARTY: tuple[OperacjaKarty, ...] = (
    Operacja(
        klucz="ryczalt.prawo_sprawdz",
        nazwa="Prawo do ryczałtu",
        opis="Czy ryczałt przysługuje za rok przy podanych przychodach i kursie euro. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzPrawo,
        wykonaj=usluga_karty.prawo_sprawdz,
        pola=(
            PoleWejscia("rok", "Rok podatkowy"),
            _POLE_WSPOLNIKA,
            PoleWejscia("rozpoczyna", "Działalność zaczyna się w tym roku"),
            PoleWejscia("karta_teraz", "W tym roku płacisz kartę podatkową"),
            PoleWejscia("karta_rok_wczesniej", "W poprzednim roku była karta podatkowa"),
            PoleWejscia("pierwszy_przychod", "Dzień pierwszego przychodu", nieobowiazkowe=True),
            PoleWejscia(
                "przychod_samodzielny",
                "Przychód działalności samodzielnej",
                "Przychód z poprzedniego roku z ewidencji pokazuje się jako podpowiedź.",
                nieobowiazkowe=True,
            ),
            PoleWejscia("przychod_spolki", "Przychód spółki", nieobowiazkowe=True),
        ),
        wynik=_WYNIK_KARTY,
        dzien=lambda p: date(p.rok, 1, 1),
    ),
    Operacja(
        klucz="ryczalt.utrata_sprawdz",
        nazwa="Utrata ryczałtu",
        opis="Czy ryczałt nadal przysługuje po zdarzeniu, i od kiedy stosuje się zasady ogólne. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzUtrate,
        wykonaj=usluga_karty.utrata_sprawdz,
        pola=(
            PoleWejscia("przyczyna", "Przyczyna utraty", nazwy=_NAZWY_PRZYCZYNY),
            PoleWejscia("dzien", "Dzień zdarzenia"),
            PoleWejscia(
                "byla_rok_wczesniej",
                "Była taka przyczyna w poprzednim roku",
                "Pytanie dotyczy przyczyn: apteka, wartości dewizowe i części pojazdów.",
            ),
            PoleWejscia("tylko_energia_oze", "Tylko energia z odnawialnych źródeł"),
            PoleWejscia("malzonek_na_skali", "Małżonek płacił podatek według skali"),
            PoleWejscia("czynnosci_ze_stosunku_pracy", "Czynności ze stosunku pracy wykonuje wspólnik"),
        ),
        wynik=_WYNIK_KARTY,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="ryczalt.oswiadczenie_termin",
        nazwa="Termin oświadczenia o ryczałcie",
        opis=(
            "Do kiedy złożyć oświadczenie o ryczałcie, rezygnacji albo o najmie małżonków, i czy złożono je w terminie."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzOswiadczenie,
        wykonaj=usluga_karty.oswiadczenie_termin_sprawdz,
        pola=(
            _POLE_WSPOLNIKA,
            PoleWejscia("rodzaj", "Rodzaj oświadczenia", nazwy=_NAZWY_RODZAJU_OSWIADCZENIA),
            PoleWejscia("pierwszy_przychod", "Pierwszy przychód w roku"),
            PoleWejscia("zlozono", "Dzień złożenia oświadczenia", "Bez złożenia zostaw puste.", nieobowiazkowe=True),
            PoleWejscia("rozpoczyna", "Działalność zaczyna się w tym roku"),
        ),
        wynik=_WYNIK_KARTY,
        dzien=lambda p: p.pierwszy_przychod,
    ),
    Operacja(
        klucz="ryczalt.zbycie_sprawdz",
        nazwa="Zbycie składnika w ryczałcie",
        opis="Jak rozlicza się zbycie składnika majątku w ewidencji ryczałtu. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzZbycie,
        wykonaj=usluga_karty.zbycie_sprawdz,
        pola=(
            PoleWejscia("dzien", "Dzień zbycia"),
            PoleWejscia("rodzaj", "Rodzaj składnika", nazwy=_NAZWY_RODZAJU_SKLADNIKA),
            PoleWejscia("grupa", "Grupa składnika", nazwy=_NAZWY_GRUPY_SKLADNIKA),
            PoleWejscia("przychod", "Przychód ze sprzedaży"),
            PoleWejscia(
                "wartosc_poczatkowa",
                "Wartość początkowa",
                "Potrzebna przy składniku niskocennym.",
                nieobowiazkowe=True,
            ),
            PoleWejscia("wycofano", "Dzień wycofania z działalności", nieobowiazkowe=True),
            PoleWejscia("nabyto", "Dzień nabycia", nieobowiazkowe=True),
        ),
        wynik=_WYNIK_KARTY,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="ryczalt.stawka_zastepcza_sprawdz",
        nazwa="Stawka zastępcza ryczałtu",
        opis="Jaka stawka przychodu obowiązuje, gdy nie ma ewidencji każdego rodzaju przychodu. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzStawkeZastepcza,
        wykonaj=usluga_karty.stawka_zastepcza_sprawdz,
        pola=(
            _POLE_WSPOLNIKA,
            PoleWejscia("dzien", "Dzień"),
            PoleWejscia(
                "punkty",
                "Punkty, z których firma ma przychody",
                pozycje=(PoleWejscia("punkt", "Punkt", nazwy=_NAZWY_PUNKTU),),
            ),
            PoleWejscia("ewidencja_dla_kazdego_rodzaju", "Czy ewidencja jest dla każdego rodzaju przychodu"),
        ),
        wynik=_WYNIK_KARTY,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="ryczalt.wolny_zawod_sprawdz",
        nazwa="Wolny zawód w ryczałcie",
        opis="Czy działalność jest wolnym zawodem z listy przepisu. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzWolnyZawod,
        wykonaj=usluga_karty.wolny_zawod_sprawdz,
        pola=(
            _POLE_WSPOLNIKA,
            PoleWejscia("dzien", "Dzień"),
            PoleWejscia("zawod", "Zawód", "Kod z listy zawodów, na przykład tlumacz albo adwokat."),
            PoleWejscia("zatrudnia_do_istoty_zawodu", "Czy zatrudnia osoby do istoty zawodu"),
        ),
        wynik=_WYNIK_KARTY,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="ryczalt.zwolnienie_sprawdz",
        nazwa="Zwolnienie z art. 10 w ryczałcie",
        opis="Czy przychód z danego punktu zwalnia się z ryczałtu i w jakiej kwocie. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzZwolnienie,
        wykonaj=usluga_karty.zwolnienie_sprawdz,
        pola=(
            _POLE_WSPOLNIKA,
            PoleWejscia("dzien", "Dzień przychodu"),
            PoleWejscia("kod", "Numer punktu z art. 21 ust. 1 PIT", "Na przykład 129."),
            PoleWejscia("przychod", "Przychód zwolniony"),
        ),
        wynik=_WYNIK_KARTY,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="ryczalt.rzetelnosc_sprawdz",
        nazwa="Rzetelność ewidencji ryczałtu",
        opis="Czy błędne albo brakujące wpisy mieszczą się w dopuszczalnej granicy za rok. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzRzetelnosc,
        wykonaj=usluga_karty.rzetelnosc_sprawdz,
        pola=(
            PoleWejscia("dzien", "Koniec roku podatkowego"),
            PoleWejscia("bledne_wpisy", "Błędne albo brakujące wpisy"),
        ),
        wynik=_WYNIK_KARTY,
        dzien=lambda p: p.dzien,
    ),
)
