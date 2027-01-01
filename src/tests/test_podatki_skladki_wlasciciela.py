"""Składki społeczne właściciela JDG w zeznaniu rocznym (migracja 0135).

Oczekiwane kwoty policzone RĘCZNIE z przepisu. Podstawa 5 652,00 zł (art. 18 ust. 8
ustawy o s.u.s.), stawki: emerytalne 19,52 %, rentowe 8 %, chorobowe 2,45 %,
wypadkowe 1,67 %:
  5 652 × 19,52 % = 1 103,27 (1 103,2704 w górę do grosza przy zaokrągleniu do 0,01)
  5 652 × 8 %     =   452,16
  5 652 × 2,45 %  =   138,47 (138,474)
  5 652 × 1,67 %  =    94,39 (94,3884)
  razem          = 1 788,29 zł miesięcznie. FP i FS do odliczenia nie wchodzą.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import danina_solidarnosciowa, deklaracja, pit36_roczny, pit36l_roczny, pit37, profil as podatki_profil
from eliczydlo.podatki import pit36_ulgi, pit36_xml, pit36l_xml
from eliczydlo.podatki import skladki_spoleczne, ubezpieczenie, wplaty
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.zlozenia import model as zlozenia_model
from tests.stare_fikstury import NIP_TESTOWY, zasiej_pit11_bez_wyplat
from tests.test_podatki_pit36l_roczny import _profil_liniowy, _zaksieguj_przychod

RODZAJ = wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA
#: Składka należna za pełny miesiąc (ręcznie, patrz nagłówek modułu).
SKLADKA_MIESIECZNA = Decimal("1788.29")
#: Fikcyjny PESEL właściciela urodzonego w 1990 r. (poprawna suma kontrolna).
PESEL = "90010100016"


def _baza(tmp_path: Path, rok: int = 2026, podstawa: str = "5652.00", *, koniec: date | None = None):
    """Baza z pełnym ZUS właściciela od 1 stycznia `rok`: 05 10 00, domyślnie podstawa 5 652,00 zł.
    `koniec` zamyka okres kartoteki tym dniem (działalność zakończona)."""
    return _baza_z_okresami(tmp_path, ((date(rok, 1, 1), koniec, podstawa),))


def _baza_z_okresami(tmp_path: Path, okresy):
    """Baza z pełnym ZUS właściciela: jeden okres ubezpieczenia 05 10 00 na każdą pozycję `(od, do, podstawa)`."""
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    uid = ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL, rola="wlasciciel"
    )
    for obowiazuje_od, obowiazuje_do, podstawa in okresy:
        ubezpieczenie.zapisz_okres(
            conn,
            ubezpieczony_id=uid,
            kod_tytulu="05 10 00",
            obowiazuje_od=obowiazuje_od,
            obowiazuje_do=obowiazuje_do,
            podstawa_zdrowotnej="dochod",
            zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
            podstawa_deklarowana=podstawa,
        )
    return conn


def _zaplac(conn, okres: str, kwota: Decimal, data_wplaty: date) -> None:
    wplaty.zapisz(conn, rodzaj=RODZAJ, data_wplaty=data_wplaty, okres=okres, kwota=kwota)


def _zaplac_caly_rok(conn, rok: int = 2026, kwota: Decimal = SKLADKA_MIESIECZNA) -> None:
    for miesiac in range(1, 13):
        _zaplac(conn, f"{rok}-{miesiac:02d}", kwota, date(rok, miesiac, 10))


# --- odliczenie kasowe i odmowa -------------------------------------------------


def test_miesieczna_skladka_z_kartoteki_to_1788_29(tmp_path: Path):
    conn = _baza(tmp_path)
    odliczenie = skladki_spoleczne.odliczenie_miesiaca(conn, "2026-01")
    conn.close()
    assert odliczenie.odliczenie_pit == SKLADKA_MIESIECZNA


def test_odlicza_wplacone_za_okresy_roku_a_grudzien_zaplacony_w_styczniu_nie_wchodzi(tmp_path: Path):
    """Pełny ZUS od stycznia, wpłaty za 01–11 w 2026, za 12 dnia 20.01.2027. Odliczenie za 2026:
    11 × 1 788,29 = 19 671,19 zł. Składka za grudzień wchodzi do roku wpłaty (2027)."""
    conn = _baza(tmp_path)
    for miesiac in range(1, 12):
        _zaplac(conn, f"2026-{miesiac:02d}", SKLADKA_MIESIECZNA, date(2026, miesiac, 10))
    with pytest.raises(PodatkiError) as blad:
        skladki_spoleczne.odliczenie_zaplacone_w_roku(conn, rok=2026, miesiac_startowy="2026-01")
    assert blad.value.kod == skladki_spoleczne.KOD_SKLADKA_NIEOPLACONA
    assert "2026-12" in str(blad.value)
    assert "podatki wplata dodaj --rodzaj skladki_spoleczne_wlasciciela --okres 2026-12" in str(blad.value)

    _zaplac(conn, "2026-12", SKLADKA_MIESIECZNA, date(2027, 1, 20))
    odliczenie = skladki_spoleczne.odliczenie_zaplacone_w_roku(conn, rok=2026, miesiac_startowy="2026-01")
    conn.close()
    assert odliczenie == Decimal("19671.19")


def test_wplata_za_grudzien_zaplacona_w_styczniu_wchodzi_do_odliczenia_roku_wplaty(tmp_path: Path):
    """Składka za grudzień 2026 (1 788,29 zł) wpłacona 20.01.2027 wchodzi do odliczenia roku WPŁATY, czyli 2027.
    Oczekiwane 1 788,29 zł to ta sama kwota za grudzień 2026, bo zapis jest za 2026, a 2026 ma stawki i podstawę z nagłówka.
    `miesiac_startowy="2028-01"` wyłącza sprawdzanie miesięcy 2027: ich składki nie są w tym teście, a sprawdzenie
    kompletności 2027 wymagałoby wpłat, których tu nie ma. Mutacja: filtr po roku okresu zamiast daty wpłaty zeruje wynik."""
    conn = _baza(tmp_path)
    for miesiac in range(1, 12):
        _zaplac(conn, f"2026-{miesiac:02d}", SKLADKA_MIESIECZNA, date(2026, miesiac, 10))
    _zaplac(conn, "2026-12", SKLADKA_MIESIECZNA, date(2027, 1, 20))
    odliczenie = skladki_spoleczne.odliczenie_zaplacone_w_roku(conn, rok=2027, miesiac_startowy="2028-01")
    conn.close()
    assert odliczenie == Decimal("1788.29")


def test_odliczenie_2027_to_dwanascie_wplat_2027_plus_grudzien_2026(tmp_path: Path):
    """Odliczenie za 2027 liczy wpłaty DATĄ wpłaty w 2027: składka za grudzień 2026 zapłacona 20.01.2027
    (1 788,29 zł) i dwanaście składek za 2027 po 1 904,66 zł (podstawa 6 019,80 zł wg testu danina 2027 w tym
    samym module, 31,64 %). Ręcznie: 12 × 1 904,66 = 22 855,92 zł; 22 855,92 + 1 788,29 = 24 644,21 zł.
    Mutacja: filtr po roku okresu zamiast daty wpłaty zostawia 22 855,92 zł i test pada."""
    skladka_2027 = Decimal("1904.66")
    # Grudzień 2026 należy do okresu 2026 (podstawa 5 652,00), więc jego składka to 1 788,29 zł jak w roku 2026.
    conn = _baza_z_okresami(
        tmp_path,
        ((date(2026, 1, 1), date(2026, 12, 31), "5652.00"), (date(2027, 1, 1), None, "6019.80")),
    )
    _zaplac(conn, "2026-12", SKLADKA_MIESIECZNA, date(2027, 1, 20))
    for miesiac in range(1, 13):
        _zaplac(conn, f"2027-{miesiac:02d}", skladka_2027, date(2027, miesiac, 10))
    odliczenie = skladki_spoleczne.odliczenie_zaplacone_w_roku(conn, rok=2027, miesiac_startowy="2027-01")
    conn.close()
    assert odliczenie == Decimal("24644.21")


def test_po_zakonczeniu_dzialalnosci_nie_zada_wplat_za_kolejne_miesiace(tmp_path: Path):
    """Działalność kończy się 30.09.2026 (config), a kartoteka dalej ma pełny ZUS, bo nie ma w niej daty
    końca. Za październik–grudzień tytułu nie ma, więc brak wpłat za te miesiące nie blokuje odliczenia.
    Ręcznie: 9 miesięcy × 1 788,29 zł = 16 094,61 zł. Bez daty końca ta sama baza odmawia za 2026-10."""
    conn = _baza(tmp_path)
    for miesiac in range(1, 10):
        _zaplac(conn, f"2026-{miesiac:02d}", SKLADKA_MIESIECZNA, date(2026, miesiac, 10))
    with pytest.raises(PodatkiError) as blad:
        skladki_spoleczne.odliczenie_zaplacone_w_roku(conn, rok=2026, miesiac_startowy="2026-01")
    assert blad.value.kod == skladki_spoleczne.KOD_SKLADKA_NIEOPLACONA
    assert "2026-10" in str(blad.value)

    odliczenie = skladki_spoleczne.odliczenie_zaplacone_w_roku(
        conn, rok=2026, miesiac_startowy="2026-01", data_zakonczenia=date(2026, 9, 30)
    )
    conn.close()
    assert odliczenie == Decimal("16094.61")


def test_odmawia_gdy_wplata_za_miesiac_jest_niepelna(tmp_path: Path):
    """Składka nie jest odliczana w części: 1 000 zł za styczeń przy należnej 1 788,29 zł to odmowa."""
    conn = _baza(tmp_path)
    _zaplac(conn, "2026-01", Decimal("1000.00"), date(2026, 2, 10))
    with pytest.raises(PodatkiError, match="2026-01") as blad:
        skladki_spoleczne.odliczenie_zaplacone_w_roku(conn, rok=2026, miesiac_startowy="2026-01")
    conn.close()
    assert blad.value.kod == skladki_spoleczne.KOD_SKLADKA_NIEOPLACONA


def test_nadplata_za_okres_nie_zwieksza_odliczenia(tmp_path: Path):
    """Dwanaście pełnych wpłat i 500 zł nadpłaty za marzec. Odliczenie: 12 × 1 788,29 = 21 459,48 zł."""
    conn = _baza(tmp_path)
    _zaplac_caly_rok(conn)
    _zaplac(conn, "2026-03", Decimal("500.00"), date(2026, 3, 20))
    odliczenie = skladki_spoleczne.odliczenie_zaplacone_w_roku(conn, rok=2026, miesiac_startowy="2026-01")
    conn.close()
    assert odliczenie == Decimal("21459.48")


def test_wplata_za_okres_odliczona_w_poprzednim_roku_nie_wchodzi_drugi_raz(tmp_path: Path):
    """C064#11: składka za styczeń 2026 (1 788,29 zł) wpłacona 20.12.2025 poszła do odliczenia 2025. Pomyłkowa druga
    wpłata za ten sam okres 15.01.2026 nie zwiększa odliczenia 2026. Odliczenie 2026: 11 × 1 788,29 = 19 671,19 zł
    (luty–grudzień). Zaliczka do stycznia 2026: 1 788,29 − 1 788,29 = 0,00 zł. Przed poprawką: 12 × 1 788,29 = 21 459,48 zł
    i zaliczka 1 788,29 zł."""
    conn = _baza(tmp_path)
    _zaplac(conn, "2026-01", SKLADKA_MIESIECZNA, date(2025, 12, 20))
    _zaplac(conn, "2026-01", SKLADKA_MIESIECZNA, date(2026, 1, 15))
    for miesiac in range(2, 13):
        _zaplac(conn, f"2026-{miesiac:02d}", SKLADKA_MIESIECZNA, date(2026, miesiac, 10))
    odliczenie = skladki_spoleczne.odliczenie_zaplacone_w_roku(conn, rok=2026, miesiac_startowy="2026-01")
    zaliczka = skladki_spoleczne.odliczenie_zaplacone_do_miesiaca(conn, rok=2026, do_miesiaca="2026-01")
    conn.close()
    assert odliczenie == Decimal("19671.19")
    assert zaliczka == Decimal("0.00")


def test_wplata_w_zeznaniu_zlozonym_jest_blokowana_jak_zdrowotna(tmp_path: Path):
    """Wpłata z datą w roku złożonego PIT-36L wchodzi do tego zeznania, więc usługa ją odmawia."""
    conn = _baza(tmp_path)
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-36L",
        zlozono="2028-04-20",
        status="przyjete",
        zrodlo="recznie",
        okres="2027",
    )
    zeznanie = uslugi_podatki._zeznanie_obejmujace_wplate(
        conn, rodzaj=RODZAJ, data_wplaty=date(2027, 1, 20), okres="2026-12"
    )
    conn.close()
    assert zeznanie == ("PIT-36L", 2027)


def test_zaliczka_odlicza_skladke_zaplacona_a_nie_nalezna(tmp_path: Path):
    """Składka za styczeń (1 788,29 zł) zapłacona 20.01, za luty bez wpłaty. Przychód 10 000 zł w każdym
    miesiącu, bez kosztów. Zaliczka za styczeń: 10 000 − 1 788,29 = 8 211,71 zł, podstawa 8 212 zł,
    19 % = 1 560,28 zł, czyli 1 560 zł. Zaliczka za luty: narastająco 20 000 − 1 788,29 = 18 211,71 zł,
    podstawa 18 212 zł, 19 % = 3 460,28 zł, czyli 3 460 zł; minus 1 560 zł = 1 900 zł. Gdyby za luty
    odliczano należną składkę (1 788,29 zł), narastająco wyszłoby 16 423,42 zł, podstawa 16 423 zł,
    19 % = 3 120,37 zł, czyli 3 120 zł, a zaliczka za luty 1 560 zł."""
    conn = _baza(tmp_path)
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, "2026-01", "10000", 1)
    _zaksieguj_przychod(conn, "2026-02", "10000", 2)
    _zaplac(conn, "2026-01", SKLADKA_MIESIECZNA, date(2026, 1, 20))
    # Działalność od 1.01.2026, bo kartoteka ubezpieczeń w teście zaczyna się tego dnia: grudzień 2025
    # nie ma składek do odliczenia i nie wymaga okresu.
    wynik = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-02", rok=2026, od_dzialalnosci=date(2026, 1, 1))
    conn.close()
    assert wynik.zaliczka_biezaca == Decimal("1900")


# --- zeznanie roczne: PIT-36L i PIT-36 ------------------------------------------


def test_pit36l_odejmuje_zaplacone_skladki_przed_podstawa(tmp_path: Path):
    """Dochód 100 000,48 zł, wszystkie składki z 2026 zapłacone: odliczenie 21 459,48 zł.
    Podstawa przed stratą 100 000,48 − 21 459,48 = 78 541,00 zł. Składka zdrowotna bez wpłat: 0."""
    conn = _baza(tmp_path)
    _profil_liniowy(conn)
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, f"{rok}-01", "100000.48", 1)
    _zaplac_caly_rok(conn, rok)
    for miesiac in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{miesiac:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0"))

    dane = pit36l_roczny.wylicz(conn, rok)
    conn.close()
    assert dane.dochod_roczny == Decimal("100000.48")
    assert dane.odliczenie_skladek_spolecznych == Decimal("21459.48")
    assert dane.podstawa_przed_strata == Decimal("78541")


def test_pit36_skala_odejmuje_zaplacone_skladki_od_dochodu_dzialalnosci(tmp_path: Path):
    """Ta sama baza na skali: dochód działalności 100 000,48 − 21 459,48 = 78 541,00 zł, bez składki
    zdrowotnej (art. 27 ust. 1 i Polski Ład, pit36_roczny docstring punkt 1)."""
    conn = _baza(tmp_path)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )
    # Kod 05 10 w roku to dla programu zbieg tytułów, więc skala wymaga wpisu PIT-11 (zero, bez umowy).
    zasiej_pit11_bez_wyplat(conn, rok=2026)
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, f"{rok}-01", "100000.48", 1)
    _zaplac_caly_rok(conn, rok)
    for miesiac in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{miesiac:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0"))

    dane = pit36_roczny.wylicz(conn, rok)
    conn.close()
    assert dane.odliczenie_skladek_spolecznych == Decimal("21459.48")
    assert dane.dochod_dzialalnosci == Decimal("78541")
    assert dane.podstawa_opodatkowania == Decimal("78541")


def test_skladki_odejmowane_od_sumy_z_pit11_nie_tylko_od_dzialalnosci(tmp_path: Path):
    """Dochód z działalności 20 000 zł, składki zapłacone za cały 2026: 21 459,48 zł. PIT-11 z umowy:
    dochód 60 000 zł, bez składek. Ręcznie: nadwyżka składek nad działalnością (1 459,48 zł) obniża PIT-11.
    Suma 20 000 + 60 000 − 21 459,48 = 58 540,52 zł, podstawa zaokrąglona raz do 58 541 zł (art. 63 § 1
    Ordynacji). Przed poprawką składki odejmowały się od samej działalności (max(20 000 − 21 459,48; 0) = 0),
    więc podstawa wychodziła 60 000 zł. Danina za 2026 bierze tę samą podstawę 58 541 zł (prog nie przekroczony)."""
    conn = _baza(tmp_path)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )
    rok = 2026
    pit37.zapisz(
        conn,
        rok=rok,
        rodzaj_informacji="PIT-11",
        platnik_nazwa="Pracodawca testowy",
        platnik_nip="5252248481",
        zrodlo=pit37.ZRODLO_STOSUNEK_PRACY,
        przychod=Decimal("60000"),
        koszty_uzyskania=Decimal("0"),
        dochod=Decimal("60000"),
        zaliczka=Decimal("0"),
        skladki_spoleczne=Decimal("0"),
        dzisiaj=date(2030, 1, 1),
    )
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, f"{rok}-01", "20000.00", 1)
    _zaplac_caly_rok(conn, rok)
    for miesiac in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{miesiac:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0"))

    dane = pit36_roczny.wylicz(conn, rok)
    danina = danina_solidarnosciowa.wylicz(conn, rok)
    conn.close()
    assert dane.odliczenie_skladek_spolecznych == Decimal("21459.48")
    assert dane.podstawa_opodatkowania == Decimal("58541")
    assert danina.podstawa_zrodlowa == Decimal("58541")


def test_darowizna_pozytku_limit_6_procent_liczy_sie_od_dochodu_przed_skladkami(tmp_path: Path):
    """Dochód 100 000,48 zł, składki zapłacone 21 459,48 zł. Limit 6 % liczy się od dochodu z art. 9 ust. 2,
    czyli przed składkami: 6 % × 100 000,48 = 6 000,03 zł, więc darowizna pożytku 6 000 zł mieści się.
    Od dochodu po składkach (78 541 zł) limit wyniósłby 4 712,46 zł i zeznanie by odmówiło. Po odliczeniu
    darowizny podstawa to 78 541 − 6 000 = 72 541 zł."""
    conn = _baza(tmp_path)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )
    zasiej_pit11_bez_wyplat(conn, rok=2026)
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, f"{rok}-01", "100000.48", 1)
    _zaplac_caly_rok(conn, rok)
    for miesiac in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{miesiac:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0"))
    darowizna = pit36_ulgi.Darowizna(
        id=1,
        rodzaj="pozytku",
        nazwa_obdarowanego="Fundacja",
        identyfikator="1234567890",
        kraj="PL",
        kwota=Decimal("6000.00"),
    )
    ulgi = pit36_ulgi.UlgiZeznania(dzieci=(), ikze=(), darowizny=(darowizna,), internet=None)

    obl = pit36_xml.wylicz(
        conn, rok, pit36l_xml.zaliczki_miesieczne(conn, rok), malzonek=None, ulgi=ulgi, stan_cywilny=None
    )
    conn.close()
    assert obl.poz["P_212"] == Decimal("6000")
    assert obl.poz["P_290"] == Decimal("72541")


def test_danina_2027_skladki_odejmowane_od_sumy_z_pit11_nie_tylko_od_dzialalnosci(tmp_path: Path):
    """Ten sam układ co w teście za 2026, ale za rok 2027 (art. 30h ust. 2 pkt 1 lit. b w zw. z
    Dz.U. 2026 poz. 1585). Podstawa 6 019,80 zł to dolna granica 2027 (60% prognozy 10 033 zł), więc 5 652 zł
    byłoby odmową. Składka miesięczna: emerytalne 1 175,06 + rentowe 481,58 + chorobowe 147,49 + wypadkowe 100,53
    = 1 904,66 zł, za rok 22 855,92 zł. Działalność 20 000 zł, PIT-11 60 000 zł. Ręcznie:
    20 000 + 60 000 − 22 855,92 = 57 144,08 zł, podstawa zaokrąglona raz do 57 144 zł. Część z działalności
    to 57 144 − 60 000 = −2 856 zł (składki przewyższają działalność). Przed poprawką składki odejmowały się od
    samej działalności (max(20 000 − 22 855,92; 0) = 0), więc podstawa wychodziła 60 000 zł."""
    rok = 2027
    conn = _baza(tmp_path, rok=rok, podstawa="6019.80")
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(rok, 1, 1),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )
    pit37.zapisz(
        conn,
        rok=rok,
        rodzaj_informacji="PIT-11",
        platnik_nazwa="Pracodawca testowy",
        platnik_nip="5252248481",
        zrodlo=pit37.ZRODLO_STOSUNEK_PRACY,
        przychod=Decimal("60000"),
        koszty_uzyskania=Decimal("0"),
        dochod=Decimal("60000"),
        zaliczka=Decimal("0"),
        skladki_spoleczne=Decimal("0"),
        dzisiaj=date(2030, 1, 1),
    )
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, f"{rok}-01", "20000.00", 1)
    _zaplac_caly_rok(conn, rok, kwota=Decimal("1904.66"))
    for miesiac in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{miesiac:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0"))

    danina = danina_solidarnosciowa.wylicz(conn, rok)
    conn.close()
    assert danina.forma == "skala"
    assert danina.podstawa_zrodlowa == Decimal("57144")
    assert danina.podstawa_dzialalnosci == Decimal("-2856")


# --- ewidencja i wybór w oknie/CLI ----------------------------------------------


def test_rodzaj_jest_w_ewidencji_ale_nie_w_kroku_zaliczki():
    """Składki społeczne są na liście wyboru ekranu, lecz nie w kroku zaliczki miesiąca.
    Przy zbiegu z etatem są zerowe i krok nie może na nie czekać."""
    assert RODZAJ in wplaty.RODZAJE_EWIDENCJI_PIT
    assert RODZAJ not in wplaty.RODZAJE_TORU_PIT
    assert RODZAJ in wplaty.RODZAJE
    assert wplaty.NAZWY_RODZAJOW[RODZAJ] == "składki społeczne właściciela (ZUS, rachunek składkowy)"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def test_cli_zapisuje_skladki_spoleczne_wlasciciela(repo: Path, capsys):
    """`podatki wplata dodaj --rodzaj skladki_spoleczne_wlasciciela` przyjmuje rodzaj (argparse),
    zapisuje wiersz i pokazuje nazwę rodzaju pod odbiorcę."""
    kod = main(
        [
            "--config",
            str(repo / "config.toml"),
            "podatki",
            "wplata",
            "dodaj",
            "--rodzaj",
            RODZAJ,
            "--data",
            "2026-01-20",
            "--okres",
            "2026-01",
            "--kwota",
            "1788,29",
        ]
    )
    assert kod == 0
    assert "składki społeczne właściciela" in capsys.readouterr().out

    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        zapisane = wplaty.lista(conn, rodzaj=RODZAJ)
    finally:
        conn.close()
    assert [(w.okres, w.kwota) for w in zapisane] == [("2026-01", Decimal("1788.29"))]


def test_podstawa_skladki_zdrowotnej_odejmuje_zaplacone_a_nie_nalezne(tmp_path: Path):
    """Składka za styczeń (1 788,29 zł) nie jest zapłacona, przychód stycznia 10 000 zł, bez kosztów.
    Art. 81 ust. 2c pkt 2 ustawy o świadczeniach opieki zdrowotnej odejmuje składkę opłaconą w miesiącu,
    więc dochód stycznia to 10 000 zł i jest podstawą składki za luty: 10 000 × 4,9 % = 490,00 zł.
    Przed poprawką odejmowano należne 1 788,29 zł, podstawa 8 211,71 zł, a składka 402,37 zł (albo minimum)."""
    conn = _baza(tmp_path)
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, "2026-01", "10000", 1)
    miesiac_podstawy, dochod_podstawy, skladka = deklaracja.skladka_za_miesiac(
        conn, "2026-02", od_dzialalnosci=date(2020, 1, 1)
    )
    conn.close()
    assert miesiac_podstawy == "2026-01"
    assert dochod_podstawy == Decimal("10000")
    assert skladka == Decimal("490.00")


# --- koniec działalności 30.09.2026: składki po miesiącu zakończenia (`data_zakonczenia` z configu) ---

KONIEC_2026 = date(2026, 9, 30)


def _zaplac_do_konca_2026(conn) -> None:
    """Składki za styczeń–sierpień zapłacone w swoich miesiącach. Za wrzesień zapłacone 20.10.2026: w tym
    samym roku, po zakończeniu działalności, więc wchodzą do odliczenia zeznania za 2026 (art. 26 ust. 1 pkt 2)."""
    for miesiac in range(1, 9):
        _zaplac(conn, f"2026-{miesiac:02d}", SKLADKA_MIESIECZNA, date(2026, miesiac, 10))
    _zaplac(conn, "2026-09", SKLADKA_MIESIECZNA, date(2026, 10, 20))


def _zamknij_do_konca_2026(conn) -> None:
    """Miesiące do zakończenia zamknięte, remanent końcowy na 30.09.2026 jako spis zakończenia (pusty, zero zł)."""
    for miesiac in range(1, 10):
        zamkniecie.zamknij_miesiac(conn, f"2026-{miesiac:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=2026,
        data_spisu=KONIEC_2026,
        wartosc=Decimal("0"),
        pozycje=[],
        dni_spisu_zakonczenia=frozenset({KONIEC_2026}),
        ze_spisu_zakonczenia=True,
    )


def test_pit36l_po_zakonczeniu_odlicza_skladke_za_wrzesien_zaplacona_w_pazdzierniku(tmp_path: Path):
    """Działalność zakończona 30.09.2026, kartoteka zamknięta tym dniem. Odliczenie: 9 × 1 788,29 = 16 094,61 zł
    (styczeń–wrzesień, wrzesień zapłacony 20.10). Październik–grudzień nie mają kartoteki ani składki zdrowotnej,
    więc zeznanie powstaje bez odmowy. Przychód 30 000 zł w styczniu, bez kosztów: dochód 30 000 zł."""
    conn = _baza(tmp_path, koniec=KONIEC_2026)
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, "2026-01", "30000", 1)
    _zaplac_do_konca_2026(conn)
    _zamknij_do_konca_2026(conn)

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-10", rok=2026, data_zakonczenia=KONIEC_2026)
    dane = pit36l_roczny.wylicz(conn, 2026, data_zakonczenia=KONIEC_2026)
    conn.close()
    assert wynik.skladka_zdrowotna == Decimal("0")
    assert dane.dochod_roczny == Decimal("30000")
    assert dane.odliczenie_skladek_spolecznych == Decimal("16094.61")


def test_pit36_skala_po_zakonczeniu_odlicza_skladke_za_wrzesien_zaplacona_w_pazdzierniku(tmp_path: Path):
    """Ta sama sytuacja na skali (PIT-36): odliczenie 9 × 1 788,29 = 16 094,61 zł, bez odmowy za październik."""
    conn = _baza(tmp_path, koniec=KONIEC_2026)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )
    zasiej_pit11_bez_wyplat(conn, rok=2026)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, "2026-01", "30000", 1)
    _zaplac_do_konca_2026(conn)
    _zamknij_do_konca_2026(conn)

    dane = pit36_roczny.wylicz(conn, 2026, data_zakonczenia=KONIEC_2026)
    conn.close()
    assert dane.odliczenie_skladek_spolecznych == Decimal("16094.61")


def test_brak_kartoteki_za_miesiac_przed_zakonczeniem_nadal_odmawia(tmp_path: Path):
    """Kartoteka kończy się 31.07, działalność 30.09. Sierpień jest w działalności, a tytułu nie ma:
    odmowa za 2026-08 zostaje (ta sama odmowa co bez daty zakończenia)."""
    conn = _baza(tmp_path, koniec=date(2026, 7, 31))
    for miesiac in range(1, 8):
        _zaplac(conn, f"2026-{miesiac:02d}", SKLADKA_MIESIECZNA, date(2026, miesiac, 10))
    with pytest.raises(PodatkiError) as blad:
        skladki_spoleczne.odliczenie_zaplacone_w_roku(
            conn, rok=2026, miesiac_startowy="2026-01", data_zakonczenia=KONIEC_2026
        )
    conn.close()
    assert blad.value.kod == "podatki.brak_okresu_ubezpieczenia"
    assert "2026-08-01" in str(blad.value)


def test_dzialalnosc_trwajaca_nadal_odmawia_za_pazdziernik_bez_daty_zakonczenia(tmp_path: Path):
    """Kartoteka kończy się 30.09, ale config nie ma `data_zakonczenia`: program nie zakłada zakończenia
    i odmawia za październik jak dotąd."""
    conn = _baza(tmp_path, koniec=KONIEC_2026)
    for miesiac in range(1, 10):
        _zaplac(conn, f"2026-{miesiac:02d}", SKLADKA_MIESIECZNA, date(2026, miesiac, 10))
    with pytest.raises(PodatkiError) as blad:
        skladki_spoleczne.odliczenie_zaplacone_w_roku(conn, rok=2026, miesiac_startowy="2026-01")
    conn.close()
    assert blad.value.kod == "podatki.brak_okresu_ubezpieczenia"
    assert "2026-10-01" in str(blad.value)


def test_koniec_po_roku_nie_zmienia_odliczenia_dzialalnosci_trwajacej(tmp_path: Path):
    """Działalność trwa cały rok 2026 i zakończy się dopiero w 2027: odliczenie jak dotąd, 12 × 1 788,29 = 21 459,48 zł."""
    conn = _baza(tmp_path)
    _zaplac_caly_rok(conn)
    odliczenie = skladki_spoleczne.odliczenie_zaplacone_w_roku(
        conn, rok=2026, miesiac_startowy="2026-01", data_zakonczenia=date(2027, 3, 31)
    )
    conn.close()
    assert odliczenie == Decimal("21459.48")
