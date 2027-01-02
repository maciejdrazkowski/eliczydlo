"""Operacje różnicy kursowej i sprzedaży składnika w ewidencji ryczałtu: formularze, bez reguł i SQL.

Liczy i zapisuje `usluga`. Każda operacja ma własny ekran z menu Ryczałt.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit.dane_waluty import RodzajRoznicy, ZrodloKursu
from eliczydlo.moduly.ryczalt import usluga
from eliczydlo.moduly.ryczalt.dane_ewidencja import WynikWpisu
from eliczydlo.moduly.ryczalt.dane_roznice import DodajRoznice, DodajZbycie
from eliczydlo.moduly.ryczalt.dane_skladniki import GrupaSkladnika, RodzajSkladnika
from eliczydlo.moduly.ryczalt.operacje_ewidencja import _NAZWY_PUNKTU, _adres_miesiaca
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.wybor import Gdy

_COFNIECIE_WPISU = "Wpis poprawisz stornem. Pierwotny zapis zostaje w ewidencji."

_NAZWY_RODZAJU_ROZNICY = (
    (RodzajRoznicy.PRZYCHOD, "Przychód"),
    (RodzajRoznicy.KOSZT, "Koszt"),
    (RodzajRoznicy.SRODKI_WLASNE, "Środki własne"),
    (RodzajRoznicy.KREDYT_UDZIELONY, "Kredyt udzielony"),
    (RodzajRoznicy.KREDYT_OTRZYMANY, "Kredyt otrzymany"),
)
_NAZWY_KURSU = (
    (ZrodloKursu.FAKTYCZNY, "Kurs faktyczny z banku"),
    (ZrodloKursu.SREDNI_NBP, "Kurs średni NBP"),
)
_NAZWY_RODZAJU_SKLADNIKA = (
    (RodzajSkladnika.RUCHOMY, "Ruchomy"),
    (RodzajSkladnika.PRAWO_LUB_NIERUCHOMOSC, "Prawo albo nieruchomość"),
    (RodzajSkladnika.MIESZKALNY, "Grunt albo lokal mieszkalny"),
)
_NAZWY_GRUPY = (
    (GrupaSkladnika.SRODEK_TRWALY, "Środek trwały"),
    (GrupaSkladnika.NISKOCENNY, "Niskocenny"),
    (GrupaSkladnika.KROTKOTRWALY, "Krótkotrwały"),
    (GrupaSkladnika.SPOLDZIELCZE_UZYTKOWE, "Spółdzielcze prawo do lokalu"),
    (GrupaSkladnika.PO_LEASINGU, "Po leasingu"),
)


def _zdanie(w: WynikWpisu) -> str:
    return f"Zapisano wpis z dowodu {w.numer_dowodu}. Wierszy w ewidencji: {len(w.wpisy)}, razem {kwota_tekst(w.kwota_razem)} zł."


def _wynik() -> WynikKarta[WynikWpisu]:
    return WynikKarta(
        zdanie=_zdanie,
        pola=(KolumnaWyniku(nazwa="miesiac", naglowek="Pokaż miesiąc", adres=_adres_miesiaca),),
    )


def _dzien_roznicy(p: DodajRoznice) -> date:
    return p.dzien


def _dzien_zbycia(p: DodajZbycie) -> date:
    return p.dzien


type OperacjaRoznicy = Operacja[DodajRoznice, WynikWpisu, Never, Never]
type OperacjaZbycia = Operacja[DodajZbycie, WynikWpisu, Never, Never]

OPERACJA_ROZNICY: OperacjaRoznicy = Operacja(
    klucz="ryczalt.roznica_dodaj",
    nazwa="Różnica kursowa",
    opis="Różnica kursowa po zapłacie walutowej. Program liczy ją z kursów i wpisuje ze znakiem.",
    skutek=Skutek.ZAPIS,
    polecenie=DodajRoznice,
    wykonaj=usluga.dodaj_roznice,
    pola=(
        PoleWejscia(nazwa="dzien", etykieta="Dzień zapłaty"),
        PoleWejscia(nazwa="numer_dowodu", etykieta="Numer dowodu"),
        PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj różnicy", nazwy=_NAZWY_RODZAJU_ROZNICY),
        PoleWejscia(nazwa="waluta", etykieta="Kod waluty"),
        PoleWejscia(nazwa="kwota_wal", etykieta="Kwota w walucie"),
        PoleWejscia(nazwa="kurs_poczatkowy", etykieta="Kurs początkowy"),
        PoleWejscia(nazwa="data_kursu_poczatkowego", etykieta="Data kursu początkowego"),
        PoleWejscia(
            nazwa="zrodlo_kursu_poczatkowego", etykieta="Źródło kursu początkowego", nazwy=_NAZWY_KURSU
        ),
        PoleWejscia(nazwa="tabela_poczatkowa", etykieta="Numer tabeli NBP początkowej", nieobowiazkowe=True),
        PoleWejscia(nazwa="kurs_zaplaty", etykieta="Kurs zapłaty"),
        PoleWejscia(nazwa="data_kursu_zaplaty", etykieta="Data kursu zapłaty"),
        PoleWejscia(nazwa="zrodlo_kursu_zaplaty", etykieta="Źródło kursu zapłaty", nazwy=_NAZWY_KURSU),
        PoleWejscia(nazwa="tabela_zaplaty", etykieta="Numer tabeli NBP zapłaty", nieobowiazkowe=True),
        PoleWejscia(
            nazwa="sredni_nbp_zaplaty",
            etykieta="Kurs średni NBP z dnia zapłaty",
            podpowiedz="Potrzebny, gdy kurs zapłaty jest faktyczny.",
            nieobowiazkowe=True,
        ),
        PoleWejscia(nazwa="punkt", etykieta="Punkt", nazwy=_NAZWY_PUNKTU),
        PoleWejscia(nazwa="powiazany", etykieta="Podmiot powiązany", nieobowiazkowe=True),
        PoleWejscia(nazwa="punkt_reszty", etykieta="Punkt dla reszty", nazwy=_NAZWY_PUNKTU, nieobowiazkowe=True),
    ),
    wynik=_wynik(),
    cofniecie=_COFNIECIE_WPISU,
    dzien=_dzien_roznicy,
    dostepnosc=usluga.dostepnosc_ewidencji,
    ekran="/ryczalt/roznica",
)

OPERACJA_ZBYCIA: OperacjaZbycia = Operacja(
    klucz="ryczalt.zbycie_dodaj",
    nazwa="Sprzedaż składnika majątku",
    opis="Sprzedaż składnika majątku z ewidencji ryczałtu. Program liczy przychód i punkt ewidencji.",
    skutek=Skutek.ZAPIS,
    polecenie=DodajZbycie,
    wykonaj=usluga.dodaj_zbycie,
    pola=(
        PoleWejscia(nazwa="faktura_sprzedazy_id", etykieta="Faktura", ukryte=True),
        PoleWejscia(nazwa="dzien", etykieta="Data sprzedaży"),
        PoleWejscia(nazwa="numer_dowodu", etykieta="Numer dowodu"),
        PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj składnika", nazwy=_NAZWY_RODZAJU_SKLADNIKA),
        PoleWejscia(nazwa="grupa", etykieta="Grupa składnika", nazwy=_NAZWY_GRUPY),
        PoleWejscia(nazwa="kwota", etykieta="Cena sprzedaży z dowodu w złotych z groszami"),
        PoleWejscia(
            nazwa="vat_nalezny",
            etykieta="VAT należny w złotych z groszami",
            gdy=Gdy(vat=(StatusVat.CZYNNY,)),
            nieobowiazkowe=True,
        ),
        PoleWejscia(
            nazwa="wartosc_poczatkowa",
            etykieta="Wartość początkowa w złotych",
            podpowiedz="Potrzebna przy niskocennym składniku.",
            nieobowiazkowe=True,
        ),
        PoleWejscia(nazwa="wycofano", etykieta="Data wycofania z działalności", nieobowiazkowe=True),
        PoleWejscia(nazwa="nabyto", etykieta="Data nabycia albo wybudowania", nieobowiazkowe=True),
        PoleWejscia(nazwa="bez_kontrahenta", etykieta="Brak nabywcy", nieobowiazkowe=True),
        PoleWejscia(nazwa="kontrahent_kraj", etykieta="Kraj nabywcy", nieobowiazkowe=True),
        PoleWejscia(nazwa="kontrahent_numer", etykieta="Numer nabywcy", nieobowiazkowe=True),
        PoleWejscia(nazwa="nr_ksef", etykieta="Numer KSeF", nieobowiazkowe=True),
    ),
    wynik=_wynik(),
    cofniecie=_COFNIECIE_WPISU,
    dzien=_dzien_zbycia,
    dostepnosc=usluga.dostepnosc_ewidencji,
    ekran="/ryczalt/zbycie",
)

OPERACJE_ROZNICY: tuple[OperacjaRoznicy | OperacjaZbycia, ...] = (OPERACJA_ROZNICY, OPERACJA_ZBYCIA)
