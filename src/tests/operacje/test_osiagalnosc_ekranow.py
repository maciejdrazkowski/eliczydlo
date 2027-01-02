"""Kryterium ekranu ręcznego, osiągalność każdej operacji i usunięcie `dodaj` z RACHUNKI.

Ekran ręczny jest potrzebny, gdy operacja ma więcej niż 8
widocznych pól albo pole jest listą pozycji. Osiągalność: operacja wchodzi z menu, z `dodaj` innej operacji,
z czynności wiersza listy, z ekranu ręcznego, z `po_niepewnym` innej operacji albo z czynności Cofnij po zapisie.

Na końcu są testy całego rejestru programu. Operacja bez drogi stoi na `BEZ_DROGI` z numerem kroku, który ją
domknie. Droga spoza rejestru (start i okno) stoi na `DROGA_POZA_REJESTREM` z plikiem i napisami, które test
znajduje w kodzie. Operacja wymagająca ekranu bez niego stoi na `BEZ_EKRANU`.
"""

from __future__ import annotations

import dataclasses
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import cast

from eliczydlo.moduly.pcc.dane import (
    CzasUzywania,
    DanePcc,
    DeklaracjaRodziny,
    FormaUmowy,
    Pozyczkodawca,
    Rodzaj,
    RodzajZmiany,
)
from eliczydlo.moduly.pcc.reguly import wybor_dla
from eliczydlo.moduly.pcc.usluga import pola_przyjmowane, pola_pytane
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.strona import dzialy, menu
from eliczydlo.strona.ekrany import EKRANY, StanEkranu
from eliczydlo.strona.ekrany.pcc_czynnosc import przytnij
from eliczydlo.strona.operacje import formularz_operacji
from eliczydlo.strona.widok import Czynnosc, Formularz, Pole, RodzajPola, Sekcja
from tests.operacje import modul_probny

NAJWYZEJ_WIDOCZNYCH_POL_BEZ_EKRANU = 8
KOREN_PROGRAMU = Path(__file__).resolve().parents[2] / "eliczydlo"

_WZOR_KROKU = r"porcja \d+|[A-Z]+\d*-\d+[a-z]?|N\d+-\d+-\d+|M\d[a-z]"

# Operacje bez drogi z programu, z numerem kroku planu, który dokłada drogę
BEZ_DROGI: dict[str, str] = {
    "rdzen.kopia_wyslij": "N14-1-5: przycisk „Zrób kopię i wyślij” otwiera rdzen.kopia_wyslij_potwierdz",
    "przeniesienie.sprawdz": "FG-10a (porcja 16): ekran „Nowe księgi”, sprawdzenie i raport",
    "przeniesienie.zatwierdz": "FG-10b (porcja 16): ekran „Nowe księgi”, zatwierdzenie",
    "przeniesienie.wykonaj": "FG-10b (porcja 16): przełączenie w osobnym procesie",
    "przeniesienie.cofnij": "FG-10b (porcja 16): cofnięcie w osobnym procesie",
    "przeniesienie.odtworz_kopie": "FG-21 (porcja 16): ekran awaryjny ZAGUBIONA",
    "bank.rachunek_domyslny": "N17-1-1: krok wymienia operację",
    "bank.rachunek_przywroc": "N17-1-1: krok wymienia operację",
    "bank.rachunek_wycofaj": "N17-1-1: krok wymienia operację",
    "bank.rachunek_zmien": "N17-1-1: krok wymienia operację",
    "bank.rachunek_zus_ustaw": "N17-1-1: krok wymienia operację",
    "cit.dokumentacja_tp_dane": "N09-3-4: krok wymienia operację",
    "cit.dokumentacja_tp_zadanie": "N09-3-4: krok wymienia operację",
    "cit.pozyczka_uproszczona": "N09-3-14: krok wymienia operację",
    "cit.profil_popraw": "N09-1-1a: krok wymienia operację",
    "cit.profil_zapisz": "N09-1-1a: krok wymienia operację",
    "cit.rok_opisz": "N09-1-1a: krok wymienia operację",
    "cit.rok_pokaz": "N09-1-1a: krok wymienia operację",
    "cit.transakcja_tp_cofnij": "N09-3-4: krok wymienia operację",
    "cit.transakcja_tp_dodaj": "N09-3-4: krok wymienia operację",
    "cit.transakcje_tp": "N09-3-4: krok wymienia operację",
    "cit.uslugi_niskiej_wartosci": "N09-3-14: krok wymienia operację",
    "doradca.pomysl": "N15-3-3: krok wymienia operację",
    "doradca.pomysly": "N15-3-3: krok wymienia operację",
    "faktury.kara_oblicz": "N05-1-11: krok wymienia operację",
    "faktury.komunikat_zakoncz": "N05-1-5: krok wymienia operację",
    "faktury.komunikaty": "N05-1-5: krok wymienia operację",
    "faktury.sankcja_oblicz": "N05-1-11: krok wymienia operację",
    "ksiegi.inwentaryzacja_odstapienie": "N08-2-2: krok wymienia operację",
    "ksiegi.osoba_ustaw": "N08-1-7: krok wymienia operację",
    "ksiegi.plan_wzorcowy": "N08-1-2: krok wymienia operację",
    "ksiegi.polityka_dokument": "N08-1-7: krok wymienia operację",
    "ksiegi.polityka_ustal": "N08-1-7: krok wymienia operację",
    "ordynacja.czynny_zal": "N11-2-8: krok wymienia operację",
    "ordynacja.dlug_handlowy": "N11-2-3: krok wymienia operację",
    "ordynacja.forma_zaplaty": "N11-1-3: krok wymienia operację",
    "ordynacja.interpretacja_uzupelnij": "N11-2-6: krok wymienia operację",
    "ordynacja.interpretacja_wycofaj": "N11-2-6: krok wymienia operację",
    "ordynacja.interpretacja_zamknij": "N11-2-6: krok wymienia operację",
    "ordynacja.interpretacje": "N11-2-6: krok wymienia operację",
    "ordynacja.kalendarz_ics": "N11-3-5: krok wymienia operację",
    "ordynacja.kontrole_kas": "N11-3-3: krok wymienia operację",
    "ordynacja.korekta_organu": "N11-2-9: krok wymienia operację",
    "ordynacja.koszty_egzekucji": "N11-2-11: krok wymienia operację",
    "ordynacja.milczace_umorzenie": "N11-1-2: krok wymienia operację",
    "ordynacja.monitoring_potwierdz": "N11-2-9: krok wymienia operację",
    "ordynacja.odpowiedz_dowod": "N11-2-4: krok wymienia operację",
    "ordynacja.odsetki": "N11-1-1: krok wymienia operację",
    "ordynacja.odsetki_stale": "N11-2-11: krok wymienia operację",
    "ordynacja.odsetki_ustawowe": "N11-2-11: krok wymienia operację",
    "ordynacja.oprocentowanie": "N11-1-4: krok wymienia operację",
    "ordynacja.pismo_automatyczne": "N11-2-9: krok wymienia operację",
    "ordynacja.pismo_odbierz": "N11-2-4: krok wymienia operację",
    "ordynacja.pismo_odpowiedz": "N11-2-4: krok wymienia operację",
    "ordynacja.pismo_wycofaj": "N11-2-4: krok wymienia operację",
    "ordynacja.pismo_zalatw": "N11-2-4: krok wymienia operację",
    "ordynacja.prog_wykroczenia": "N11-2-8: krok wymienia operację",
    "ordynacja.prolongacyjna": "N11-1-2: krok wymienia operację",
    "ordynacja.sprawozdanie_oznacz": "N11-3-2: krok wymienia operację",
    "ordynacja.stawka_odsetek": "N11-1-2: krok wymienia operację",
    "ordynacja.terminy": "N11-3-4: krok wymienia operację",
    "ordynacja.widelki_kary": "N11-2-8: krok wymienia operację",
    "ordynacja.wplata_dane": "N01-3-13: krok wymienia operację",
    "ordynacja.wplata_po_akceptacji": "N11-2-9: krok wymienia operację",
    "ordynacja.wspolnik_vat_zapisz": "N01-2-11: krok wymienia operację",
    "ordynacja.zadanie_jpk": "N11-2-9: krok wymienia operację",
    "ordynacja.zaliczenie": "N11-1-3: krok wymienia operację",
    "ordynacja.zgoda_e_us_wycofaj": "N11-2-4: krok wymienia operację",
    "ordynacja.zgoda_e_us_zapisz": "N11-2-4: krok wymienia operację",
    "pit.forma_oswiadczenie": "N01-1-8: krok wymienia operację",
    "pit.informacje_zestawienie": "N01-3-10: krok wymienia operację",
    "pit.inwestycja_kwota_zapisz": "N02-4-6: krok wymienia operację",
    "pit.inwestycja_pomoc_zapisz": "N02-4-6: krok wymienia operację",
    "pit.inwestycja_zmien": "N02-4-6: krok wymienia operację",
    "pit.inwestycja_zwolnienie": "N02-4-6: krok wymienia operację",
    "pit.metoda_kasowa": "N01-3-2: krok wymienia operację",
    "pit.metoda_kasowa_zapisz": "N01-3-2: krok wymienia operację",
    "pit.odliczenie_ikze_dodaj": "N01-4-8: krok wymienia operację",
    "pit.odliczenie_internet_dodaj": "N01-4-8: krok wymienia operację",
    "pit.odliczenie_zwiazki_dodaj": "N01-4-8: krok wymienia operację",
    "pit.opp": "N01-4-13: krok wymienia operację",
    "pit.rehabilitacja_dodaj": "N01-4-8: krok wymienia operację",
    "pit.rozliczenie_kosztow_zapisz": "N01-3-7: krok wymienia operację",
    "pit.ulga_abolicyjna": "N01-4-13: krok wymienia operację",
    "pit.uproszczona_podstawa_zapisz": "N01-1-6: krok wymienia operację",
    "pit.wierzytelnosc_nabyta": "N01-4-2: krok wymienia operację",
    "pit.wydatek_koszt": "N01-4-1: krok wymienia operację",
    "pit.zaliczki_dane_zapisz": "N01-1-5: krok wymienia operację",
    "pit.zeznanie_kwota_zapisz": "N01-2-3: krok wymienia operację",
    "pit.zeznanie_kwoty": "N01-2-3: krok wymienia operację",
    "pit.zeznanie_termin": "N01-2-1: krok wymienia operację",
    "pit.zeznanie_wyjazd_zapisz": "N01-2-1: krok wymienia operację",
    "rdzen.aport_dochod": "N10-4-7: krok wymienia operację",
    "rdzen.aport_wyrownanie": "N10-4-7: krok wymienia operację",
    "rdzen.baza_sprawdz": "N14-1-4: krok wymienia operację",
    "rdzen.bdo_sprawdz": "N10-2-1: krok wymienia operację",
    "rdzen.bdo_zakonczenie": "N10-2-1: krok wymienia operację",
    "rdzen.bdo_zlozone": "N10-2-1: krok wymienia operację",
    "rdzen.decyzja_termin": "N10-2-12: krok wymienia operację",
    "rdzen.forma_zmien": "N10-1-21: krok wymienia operację",
    "rdzen.gotowka_sprawdz": "N10-2-2: krok wymienia operację",
    "rdzen.haslo_zapisz": "N14-1-11: krok wymienia operację",
    "rdzen.historia_eksport": "N14-1-19: krok wymienia operację",
    "rdzen.kontrahent_pobierz": "N10-1-34: krok wymienia operację",
    "rdzen.kopia_sprawdz": "N14-1-4: krok wymienia operację",
    "rdzen.kopia_sprawdz_plik": "N14-1-4: krok wymienia operację",
    "rdzen.kurs_pobierz": "N14-1-2: krok wymienia operację",
    "rdzen.kurs_wpisz": "N14-1-2: krok wymienia operację",
    "rdzen.niewyplacalnosc_sprawdz": "N10-2-12: krok wymienia operację",
    "rdzen.niewyplacalnosc_zamknij": "N10-2-12: krok wymienia operację",
    "rdzen.niewyplacalnosc_zapisz": "N10-2-12: krok wymienia operację",
    "rdzen.odpad_wycofaj": "N10-2-1: krok wymienia operację",
    "rdzen.odpad_zapisz": "N10-2-1: krok wymienia operację",
    "rdzen.odpowiedzialnosc_po_przeksztalceniu": "N10-4-6: krok wymienia operację",
    "rdzen.odpowiedzialnosc_sprawdz": "N10-2-12: krok wymienia operację",
    "rdzen.osoba_przywroc": "N10-1-10: krok wymienia operację",
    "rdzen.osoba_wycofaj": "N10-1-10: krok wymienia operację",
    "rdzen.pelnomocnictwo_oplata": "N10-2-2: krok wymienia operację",
    "rdzen.pkd_sprawdz": "N10-2-2: krok wymienia operację",
    "rdzen.pliki_ponow": "N14-1-6: krok wymienia operację",
    "rdzen.podzial_spolki_plan": "N10-4-6: krok wymienia operację",
    "rdzen.polaczenie_plan": "N10-4-6: krok wymienia operację",
    "rdzen.przeksztalcenie_plan": "N10-4-6: krok wymienia operację",
    "rdzen.regon_sprawdz": "N10-1-10: krok wymienia operację",
    "rdzen.srodowisko_oblicz": "N10-2-2: krok wymienia operację",
    "rdzen.srodowisko_zapisz": "N10-2-2: krok wymienia operację",
    "rdzen.srodowisko_zlozone": "N10-2-2: krok wymienia operację",
    "rdzen.umowa_spolki_zapisz": "N10-3-1: krok wymienia operację",
    "rdzen.urzad_zmien": "N10-1-2: krok wymienia operację",
    "rdzen.warunki_przeksztalcenia_jdg": "N10-4-6: krok wymienia operację",
    "rdzen.wpis_krs_zapisz": "N10-3-1: krok wymienia operację",
    "rdzen.wycena_likwidacyjna": "N10-4-5: krok wymienia operację",
    "rdzen.wystapienie_cofnij": "N10-1-6: krok wymienia operację",
    "rdzen.wznow": "N10-1-3: krok wymienia operację",
    "rdzen.zawiazanie_wycofaj": "N10-3-1: krok wymienia operację",
    "rdzen.zawiazanie_zapisz": "N10-3-1: krok wymienia operację",
    "rdzen.zawies": "N10-1-3: krok wymienia operację",
    "rdzen.zawieszenie_wycofaj": "N10-1-3: krok wymienia operację",
    "rdzen.zbycie_po_przeksztalceniu": "N10-4-7: krok wymienia operację",
    "rdzen.zlozenia": "N10-1-9: krok wymienia operację",
    "rdzen.zlozenie_odnotuj": "N10-1-9: krok wymienia operację",
    "rdzen.zlozenie_status": "N10-1-9: krok wymienia operację",
    "rdzen.zmiana_sprawdz": "N10-1-2: krok wymienia operację",
    "ryczalt.decyzja_organu_zapisz": "N02-2-9: krok wymienia operację",
    "ryczalt.nabywca_uzupelnij": "N02-1-14: krok wymienia operację",
    "ryczalt.odliczenie_zapisz": "N02-2-1: krok wymienia operację",
    "ryczalt.przychod_popraw": "N02-1-14: krok wymienia operację",
    "ryczalt.sankcja_pokaz": "N02-2-9: krok wymienia operację",
    "ryczalt.zagranica_zapisz": "N02-2-3: krok wymienia operację",
    "vat.import_sprawdz": "N04-4-18: krok wymienia operację",
    "vat.korekta_pojazdu_policz": "N04-2-6: krok wymienia operację",
    "vat.kurs_zasada_zmien": "N04-4-1: krok wymienia operację",
    "vat.pojazd_vat26_zapisz": "N04-2-6: krok wymienia operację",
    "vat.pojazd_zmiana": "N04-2-6: krok wymienia operację",
    "vat.pojazdy": "N04-2-6: krok wymienia operację",
    "vat.powrot": "N04-1-2: krok wymienia operację",
    "vat.prezenty": "N11-1-8: krok wymienia operację",
    "vat.proporcja_policz": "N04-2-7: krok wymienia operację",
    "vat.proporcja_zapisz": "N04-2-7: krok wymienia operację",
    "vat.przekazanie_cofnij": "N04-2-1: krok wymienia operację",
    "vat.przekazanie_dodaj": "N11-1-8: krok wymienia operację",
    "vat.przelew_ocen": "N04-4-9: krok wymienia operację",
    "vat.przyczyna_utraty_zapisz": "N04-1-2: krok wymienia operację",
    "vat.rachunek_banku_zapisz": "N04-4-9: krok wymienia operację",
    "vat.rozpoczecie_zapisz": "N04-1-10: krok wymienia operację",
    "vat.sprzedaz_bez_faktur_zapisz": "N04-1-10: krok wymienia operację",
    "vat.sprzedaz_oznacz": "N04-1-10: krok wymienia operację",
    "vat.sprzedaz_oznaczenie_cofnij": "N04-1-10: krok wymienia operację",
    "vat.sprzedaz_roku_zapisz": "N04-1-10: krok wymienia operację",
    "vat.status_zmien": "N04-1-3: krok wymienia operację",
    "vat.ue_wyjasnij": "N04-4-19: krok wymienia operację",
    "vat.vat_r_termin": "N04-1-3: krok wymienia operację",
    "vat.waluta_przelicz": "N04-2-11: krok wymienia operację",
    "vat.wpis_wycofaj": "N04-2-1: krok wymienia operację",
    "vat.wylaczenia_zapisz": "N04-1-2: krok wymienia operację",
    "vat.zdarzenie_zapisz": "N04-1-3: krok wymienia operację",
    "vat.zgloszenie_odnotuj": "N04-1-3: krok wymienia operację",
    "vat.zmiana_danych": "N04-1-3: krok wymienia operację",
    "zus.korekta_sprawdz": "N07-2-11: krok wymienia operację",
    "zus.przedawnienie_pokaz": "N07-2-12: krok wymienia operację",
    "zus.zwrot_pokaz": "N07-2-12: krok wymienia operację",
}

# Drogi istniejące poza rejestrem (start i okno). Każda ma plik i napisy, które muszą być w tym pliku.
DROGA_POZA_REJESTREM: dict[str, tuple[str, tuple[str, ...]]] = {
    "rdzen.kopia": ("strona/kopia.py", ('OPERACJA_KOPII = "rdzen.kopia"',)),
    "rdzen.firma_zaloz": (
        "strona/start.py",
        ('"/pierwsze-uruchomienie"', 'droga == "nowa"', "usluga.zaloz_w_rejestrze("),
    ),
}

# Operacje z kryterium ekranu ręcznego, które nie mają `ekran`
BEZ_EKRANU: dict[str, str] = {
    "przeniesienie.sprawdz": "FG-10a (porcja 16): ekran z raportem",
    "przeniesienie.zatwierdz": "FG-10b (porcja 16): ekran zatwierdzenia",
    "cit.transakcja_tp_dodaj": "N09-3-4: krok wymienia operację",
    "cit.uslugi_niskiej_wartosci": "N09-3-14: krok wymienia operację",
    "ksiegi.polityka_ustal": "N08-1-7: krok wymienia operację",
    "ordynacja.czynny_zal": "N11-2-8: krok wymienia operację",
    "ordynacja.decyzja_dodaj": "N11-1-5: krok wymienia operację",
    "ordynacja.dlug_handlowy": "N11-2-3: krok wymienia operację",
    "ordynacja.odsetki": "N11-1-1: krok wymienia operację",
    "ordynacja.odsetki_ustawowe": "N11-2-11: krok wymienia operację",
    "ordynacja.oprocentowanie": "N11-1-4: krok wymienia operację",
    "ordynacja.pismo_zapisz": "N11-2-4: krok wymienia operację",
    "ordynacja.stawka_odsetek": "N11-1-2: krok wymienia operację",
    "ordynacja.zaliczenie": "N11-1-3: krok wymienia operację",
    "pit.informacja_dodaj": "N01-3-10: krok wymienia operację",
    "rdzen.aport_dochod": "N10-4-7: krok wymienia operację",
    "rdzen.odpowiedzialnosc_sprawdz": "N10-2-12: krok wymienia operację",
    "rdzen.srodowisko_oblicz": "N10-2-2: krok wymienia operację",
    "rdzen.srodowisko_zapisz": "N10-2-2: krok wymienia operację",
    "rdzen.wycena_likwidacyjna": "N10-4-5: krok wymienia operację",
    "rdzen.zawiazanie_zapisz": "N10-3-1: krok wymienia operację",
    "ryczalt.zagranica_zapisz": "N02-2-3: krok wymienia operację",
    "vat.proporcja_policz": "N04-2-7: krok wymienia operację",
    "vat.proporcja_zapisz": "N04-2-7: krok wymienia operację",
    "vat.przekazanie_dodaj": "N11-1-8: krok wymienia operację",
    "vat.przelew_ocen": "N04-4-9: krok wymienia operację",
    "zus.przedawnienie_pokaz": "N07-2-12: krok wymienia operację",
    "zus.zwrot_pokaz": "N07-2-12: krok wymienia operację",
}


def _bez_dodaj_z_rachunkow(operacje: tuple[Operacja, ...]) -> tuple[Operacja, ...]:
    return tuple(
        dataclasses.replace(op, wynik=dataclasses.replace(op.wynik, dodaj=""))
        if op.klucz == "bank.rachunki"
        else op
        for op in operacje
    )


@dataclasses.dataclass(frozen=True, slots=True)
class _Rejestr:
    # Ten sam kształt co `Rejestr`, ale z podanymi operacjami, żeby zmienić jedną deklarację
    operacje: tuple[Operacja, ...]

    def wszystkie(self) -> tuple[Operacja, ...]:
        return self.operacje

    def operacja(self, klucz: str) -> Operacja:
        return next(op for op in self.operacje if op.klucz == klucz)


def test_dziewiec_widocznych_pol_wymaga_ekranu() -> None:
    dziewiec = tuple(PoleWejscia(f"pole{i}", f"Pole {i}") for i in range(9))
    assert menu.wymaga_ekranu(dziewiec) is True


def test_osiem_widocznych_pol_bez_listy_nie_wymaga_ekranu() -> None:
    osiem = tuple(PoleWejscia(f"pole{i}", f"Pole {i}") for i in range(8))
    assert menu.wymaga_ekranu(osiem) is False


def test_ukryte_pola_nie_licza_sie_do_dziewieciu() -> None:
    siedem_i_dwa_ukryte = tuple(PoleWejscia(f"pole{i}", f"Pole {i}") for i in range(7)) + (
        PoleWejscia("ukryte1", "Ukryte", ukryte=True),
        PoleWejscia("ukryte2", "Ukryte", ukryte=True),
    )
    assert menu.wymaga_ekranu(siedem_i_dwa_ukryte) is False


def test_lista_pozycji_wymaga_ekranu_nawet_przy_dwoch_polach() -> None:
    pozycje = (
        PoleWejscia("pozycje", "Pozycje", pozycje=(PoleWejscia("nazwa", "Nazwa"), PoleWejscia("netto", "Netto"))),
        PoleWejscia("numer", "Numer"),
    )
    assert menu.wymaga_ekranu(pozycje) is True


def test_probny_rejestr_ma_ekran_przy_kazdym_wymaganym_kryterium() -> None:
    operacje = modul_probny.REJESTR.wszystkie()
    # Sprawdzenie nie jest puste: zakup z listą pozycji musi być wśród wymagających ekranu
    assert "faktury.zakup_zapisz" in {op.klucz for op in operacje if menu.wymaga_ekranu(op.pola)}
    assert menu.bez_ekranu(modul_probny.REJESTR) == ()
    adresy = {ekran.adres for ekran in modul_probny.EKRANY}
    assert all(op.ekran in adresy for op in operacje if op.ekran)


def test_kazda_operacja_probnego_modulu_jest_osiagalna() -> None:
    assert menu.nieosiagalne(modul_probny.REJESTR, modul_probny.EKRANY) == ()


def test_usuniecie_dodaj_z_rachunkow_czyni_rachunek_dodaj_nieosiagalnym() -> None:
    operacje = _bez_dodaj_z_rachunkow(modul_probny.REJESTR.wszystkie())
    assert menu.nieosiagalne(_Rejestr(operacje), modul_probny.EKRANY) == ("bank.rachunek_dodaj",)


def test_kazda_operacja_programu_jest_osiagalna_albo_na_liscie_z_krokiem() -> None:
    assert set(menu.nieosiagalne(REJESTR, EKRANY)) == set(BEZ_DROGI) | set(DROGA_POZA_REJESTREM)
    assert not set(BEZ_DROGI) & set(DROGA_POZA_REJESTREM)
    assert all(re.search(_WZOR_KROKU, krok) for krok in BEZ_DROGI.values())


def test_droga_poza_rejestrem_istnieje_w_kodzie() -> None:
    for klucz, (plik, napisy) in DROGA_POZA_REJESTREM.items():
        tekst = (KOREN_PROGRAMU / plik).read_text(encoding="utf-8")
        for napis in napisy:
            assert napis in tekst, f"{klucz}: brak {napis!r} w {plik}"


def test_kazdy_wymagajacy_ekranu_program_ma_ekran_albo_krok() -> None:
    # Operacja z drogi poza rejestrem ma własny ekran w swoim pliku, więc na żaden krok nie czeka
    assert set(menu.bez_ekranu(REJESTR)) - set(DROGA_POZA_REJESTREM) == set(BEZ_EKRANU)
    assert all(re.search(_WZOR_KROKU, krok) for krok in BEZ_EKRANU.values())


def test_ekrany_programu_zgadzaja_sie_z_rejestrem() -> None:
    assert menu.sprawdz_ekrany(REJESTR, EKRANY) == ()


def test_grupy_menu_programu_maja_jedno_miejsce() -> None:
    # Grupa spoza `GRUPY` nie ma miejsca w działach ani na stronie Więcej, więc menu nie może jej pokazać
    assert dzialy.nieznane_grupy(REJESTR, EKRANY) == ()


def test_pcc_czynnosc_ma_ekran_a_lista_menu_podatki() -> None:
    zapisz = REJESTR.operacja("pcc.czynnosc_zapisz")
    assert zapisz.ekran == "/pcc/czynnosc"
    assert any(ekran.adres == "/pcc/czynnosc" and ekran.operacje == (zapisz.klucz,) for ekran in EKRANY)
    lista = REJESTR.operacja("pcc.czynnosci")
    assert lista.menu is not None and lista.menu.grupa == "Podatki"


def _formularz_pcc(nazwy: tuple[str, ...]) -> Formularz:
    # Formularz z polami wszystkich nazw, tak jak układa go `formularz_operacji`
    pola = tuple(Pole(klucz=nazwa, etykieta=nazwa, rodzaj=RodzajPola.TEKST) for nazwa in nazwy)
    return Formularz(
        id="formularz-pcc-test",
        zapis=Czynnosc(etykieta="Zapisz", adres="/op/pcc/czynnosc_zapisz"),
        czesci=(Sekcja(tytul="Czynność", pola=pola),),
    )


def test_formularz_ekranu_pokazuje_dokladnie_pola_pytane_i_zapis_je_przyjmuje() -> None:
    nazwy = tuple(pole.nazwa for pole in REJESTR.operacja("pcc.czynnosc_zapisz").pola)
    formularz = _formularz_pcc(nazwy)
    for forma_firmy in FORMY_FIRM:
        for rodzaj in Rodzaj:
            for forma in (None, *FormaUmowy):
                for zmiana in (None, *RodzajZmiany):
                    pytane = pola_pytane(forma_firmy, rodzaj, forma, zmiana)
                    przyjmowane = pola_przyjmowane(forma_firmy, rodzaj, forma, zmiana)
                    pokazane = {pole.klucz for czesc in przytnij(formularz, pytane).czesci for pole in czesc.pola}
                    # Formularz pokazuje dokładnie pytane pola, a każde z nich zapis przyjmuje
                    assert pokazane == set(nazwy) & pytane, (forma_firmy.name, rodzaj.name, forma, zmiana)
                    assert pytane <= przyjmowane, (forma_firmy.name, rodzaj.name, forma, zmiana)


def test_zmiana_rodzaju_zmiany_umowy_pokazuje_forme_i_rodzaj_zmiany() -> None:
    # Odświeżenie po samym rodzaju zmiany umowy spółki: zestaw pól liczy się z nowego rodzaju,
    # więc pola wyboru formy i rodzaju zmiany muszą być w odpowiedzi, choć żadnej ich wartości nie ma w zapytaniu
    formularz = _formularz_pcc(tuple(pole.nazwa for pole in REJESTR.operacja("pcc.czynnosc_zapisz").pola))
    for forma_firmy in FORMY_FIRM:
        pytane = pola_pytane(forma_firmy, Rodzaj.ZMIANA_UMOWY_SPOLKI, None, None)
        assert {"forma_umowy", "rodzaj_zmiany"} <= pytane, forma_firmy.name
        pokazane = {pole.klucz for czesc in przytnij(formularz, pytane).czesci for pole in czesc.pola}
        assert {"forma_umowy", "rodzaj_zmiany"} <= pokazane, forma_firmy.name


# Wszystkie typy firm, dla których formularz czynności PCC pokazuje inne pola
FORMY_FIRM = (Forma.JDG, Forma.SPOLKA_CYWILNA, Forma.SPOLKA_ZOO)
CECHY_FIRM = (
    Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY),
    Cechy(
        forma=Forma.SPOLKA_CYWILNA,
        ksiega=Ksiega.KPIR,
        opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
        vat=StatusVat.CZYNNY,
    ),
    Cechy(
        forma=Forma.SPOLKA_ZOO,
        ksiega=Ksiega.KSIEGI_RACHUNKOWE,
        opodatkowanie=Opodatkowanie.CIT,
        vat=StatusVat.CZYNNY,
    ),
)
DZIEN_CZYNNOSCI = date(2027, 3, 3)
PRZEPISY = wczytaj()
# Wartości wpisane w pola formularza poza wyborami (rodzaj, forma, zmiana, czas), które podaje sam test.
# Brak wartości przy polu widocznym byłby odmową o braku pola, więc każde widoczne pole dostaje wartość.
WPISANE_W_FORMULARZU: dict[str, object] = {
    "wartosc": Decimal("50000.00"),
    "pozyczkodawca": Pozyczkodawca.INNY,
    "oprocentowana": False,
    "oplaty": Decimal("0.00"),
    "czesc_zwolniona": Decimal("0"),
    "dzien_umowy": date(2026, 10, 1),
    "wczesniej_od_tej_osoby": Decimal("0"),
    "akt_notarialny": False,
    "osoba_z_art_4a": False,
    "pieniadze_na_rachunek": False,
    "deklaracja": DeklaracjaRodziny.ZLOZONA_W_TERMINIE,
    "podatek_zaplacony": False,
    "przewidziane_w_umowie": True,
}


def test_odmowa_o_braku_pola_wskazuje_pole_widoczne_na_ekranie_w_kazdej_kombinacji() -> None:
    # Kombinacje: typ firmy, rodzaj czynności, forma umowy, rodzaj zmiany i czas używania. Pole spoza zestawu formularza
    # zostaje puste, jak przy zwykłym wpisywaniu, więc reguła nie może o nie prosić z powodu braku.
    for cechy in CECHY_FIRM:
        for rodzaj in Rodzaj:
            for forma in (None, *FormaUmowy):
                for zmiana in (None, *RodzajZmiany):
                    for czas in (None, *CzasUzywania):
                        widoczne = pola_pytane(cechy.forma, rodzaj, forma, zmiana)
                        pola: dict[str, object] = {
                            klucz: wartosc for klucz, wartosc in WPISANE_W_FORMULARZU.items() if klucz in widoczne
                        }
                        wybrane: dict[str, object] = {"forma_umowy": forma, "rodzaj_zmiany": zmiana, "czas_uzywania": czas}
                        pola.update({klucz: wartosc for klucz, wartosc in wybrane.items() if klucz in widoczne})
                        try:
                            policz(
                                wybor_dla(rodzaj),
                                DanePcc(rodzaj, **pola),  # type: ignore[arg-type]
                                cechy=cechy,
                                na_dzien=DZIEN_CZYNNOSCI,
                                przepisy=PRZEPISY,
                            )
                        except Odmowa as odmowa:
                            assert odmowa.pole is None or odmowa.pole in widoczne, (
                                f"{cechy.forma.name} {rodzaj.name} forma={forma} zmiana={zmiana} czas={czas}: "
                                f"odmowa {odmowa.kod} wskazuje pole {odmowa.pole}, którego formularz nie pokazuje"
                            )


def test_formularz_strony_pyta_o_krag_art_4a_z_wyjatkami_i_warunkiem() -> None:
    # Strona i konsola biorą podpowiedź z tego samego pola, więc sprawdzam pole formularza zbudowanego jak przy pierwszym wejściu na ekran
    # Rodzaje w formularzu bierze się z cech firmy, a prawdziwy Kontekst zawsze ma `firma`, więc atrapa też ją niesie
    cechy = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
    k = cast(
        Kontekst,
        SimpleNamespace(
            firma=SimpleNamespace(na_dzien=lambda _dzien: cechy),
            zegar=SimpleNamespace(dzis=lambda: date(2026, 11, 10)),
        ),
    )
    stan = cast(StanEkranu, SimpleNamespace(parametry=(), wartosci=(), id_polecenia="0" * 32, odmowy=(), komunikat=None))
    formularz = formularz_operacji(k, REJESTR.operacja("pcc.czynnosc_zapisz"), stan)
    pola = {pole.klucz: pole for czesc in formularz.czesci if isinstance(czesc, Sekcja) for pole in czesc.pola}
    osoba = pola["osoba_z_art_4a"].podpowiedz
    assert "Zięć, synowa i teściowie to „nie”." in osoba
    assert "obywatelstwo polskie albo państwa UE lub EFTA" in osoba
    assert "miejsce zamieszkania w Polsce lub w takim państwie" in osoba
    assert "Gotówka do ręki to „nie”." in pola["pieniadze_na_rachunek"].podpowiedz


def test_podpowiedz_pieniedzy_na_rachunek_wymienia_rachunek_platniczy() -> None:
    # Art. 9 pkt 10 lit. b liczy rachunek płatniczy obok innego rachunku w banku albo SKOK i przekazu pocztowego, więc podpowiedź ma je wszystkie i nie pomija rachunku płatniczego
    cechy = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
    k = cast(
        Kontekst,
        SimpleNamespace(
            firma=SimpleNamespace(na_dzien=lambda _dzien: cechy),
            zegar=SimpleNamespace(dzis=lambda: date(2026, 11, 10)),
        ),
    )
    stan = cast(StanEkranu, SimpleNamespace(parametry=(), wartosci=(), id_polecenia="0" * 32, odmowy=(), komunikat=None))
    formularz = formularz_operacji(k, REJESTR.operacja("pcc.czynnosc_zapisz"), stan)
    pola = {pole.klucz: pole for czesc in formularz.czesci if isinstance(czesc, Sekcja) for pole in czesc.pola}
    podpowiedz = pola["pieniadze_na_rachunek"].podpowiedz
    assert "rachunek płatniczy" in podpowiedz
    assert "inny rachunek w banku albo w SKOK" in podpowiedz
    assert "przekazem pocztowym" in podpowiedz
