"""Zbycie składnika majątku wypada z podstawy wymiaru składki zdrowotnej
— art. 81 ust. 2zd pkt 3 ustawy o świadczeniach opieki zdrowotnej
(t.j. Dz.U. 2025 poz. 1461) — i zostaje w dochodzie do podatku.

Kwoty oczekiwane policzone RĘCZNIE, nie testowaną funkcją."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale, zamkniecie, zamkniecie_roku
from eliczydlo.podatki import deklaracja, skladka_roczna
from eliczydlo.podatki import profil as podatki_profil
from tests.conftest import zasiej_zbieg_tytulow

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    # Liniowy od 2026: liczenie zaliczki i składki wymaga formy z profilu.
    podatki_profil.zapisz(
        polaczenie,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()

def _zamknij_lipiec_grudzien(conn: sqlite3.Connection) -> None:
    """: `skladka_roczna.wylicz` wymaga teraz, żeby każdy miesiąc
    roku dochodu był formalnie zamknięty (`zamkniecie_roku.
    waliduj_kompletnosc_roku`) — nie tylko żeby istniały oba remanenty.
    Fixtura `conn` tego pliku zapisuje remanent początkowy na 2026-07-14,
    więc zakres roku to lipiec-grudzień."""
    for miesiac in ("2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"):
        zamkniecie.zamknij_miesiac(conn, miesiac)

def _srodek_ze_zbyciem(conn: sqlite3.Connection) -> srodki_trwale.WynikZbycia:
    """Środek za 6 000 zł przyjęty 15.07.2026, stawka 20% (rata 100,00 zł),
    dwie raty w księdze (VIII i IX), sprzedany 20.09.2026 za 120 000 zł
    bez faktury z tego programu.

    Ręcznie: suma odpisów = 100,00 + 100,00 = 200,00 zł; wartość
    niezamortyzowana = 6 000,00 - 200,00 = 5 800,00 zł."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Wiertarka kolumnowa",
        kst="8",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("6000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")
    return srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 20),
        przyczyna="S",
        dokument="Umowa sprzedaży z 20.09.2026",
        przychod=Decimal("120000"),
    )

def test_zbycie_liczy_wartosc_niezamortyzowana_i_ksieguje_obie_strony(
    conn: sqlite3.Connection,
):
    wynik = _srodek_ze_zbyciem(conn)

    assert wynik.wartosc_niezamortyzowana == Decimal("5800.00")
    assert wynik.przychod == Decimal("120000")
    assert wynik.koszt_pominiety_powod is None

    conn.row_factory = sqlite3.Row
    wpis = conn.execute(
        "SELECT * FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)
    ).fetchone()
    # Przychód ze zbycia idzie do kolumny 10 („pozostałe przychody" —
    # pkt 8 objaśnień do wzoru księgi, Dz.U. 2025 poz. 1299), a wartość
    # niezamortyzowana do kolumny 15 („pozostałe wydatki").
    assert Decimal(wpis["kol10_pozostale_przychody"]) == Decimal("120000")
    assert Decimal(wpis["kol9_wartosc_sprzedanych_towarow"]) == Decimal("0")
    assert Decimal(wpis["kol11_razem_przychod"]) == Decimal("120000")
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("5800.00")
    assert Decimal(wpis["kol16_razem_wydatki"]) == Decimal("5800.00")

def test_zbycie_zapisuje_wylaczenie_z_podstawy_skladki(conn: sqlite3.Connection):
    wynik = _srodek_ze_zbyciem(conn)

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM wylaczenie_ze_skladki WHERE id = ?", (wynik.wylaczenie_id,)
    ).fetchone()
    assert wiersz["miesiac"] == "2026-09"
    assert Decimal(wiersz["przychod"]) == Decimal("120000")
    assert Decimal(wiersz["koszt"]) == Decimal("5800.00")
    assert wiersz["podstawa_prawna"] == "art. 81 ust. 2zd pkt 3 u.ś.o.z."

def test_skladka_za_pazdziernik_nie_widzi_sprzedazy_srodka(conn: sqlite3.Connection):
    _srodek_ze_zbyciem(conn)

    miesiac_podstawy, dochod_podstawy, skladka = deklaracja.skladka_za_miesiac(conn, "2026-10")

    # Ręcznie, gdyby wyłączenia NIE BYŁO: przychód września 120 000,00;
    # koszty września = odpis 100,00 + wartość niezamortyzowana 5 800,00 =
    # 5 900,00; dochód = 114 100,00; składka = 4,9% * 114 100,00 =
    # 5 590,90 zł.
    #
    # Z wyłączeniem (art. 81 ust. 2zd pkt 3): przychód 120 000,00 -
    # 120 000,00 = 0,00; koszty 5 900,00 - 5 800,00 = 100,00; dochód
    # narastający ujemny (-100,00). Miesiąc ze stratą wnosi 0 do sumy
    # dochodów, więc podstawa 0,00 -> obowiązuje minimum 432,54 zł.
    # Minus bierze się z odpisu września, który zostaje kosztem także po
    # wyłączeniu: wyłączeniu podlega wartość NIEZAMORTYZOWANA, nie odpis.
    assert miesiac_podstawy == "2026-09"
    assert dochod_podstawy == Decimal("0")
    assert skladka == Decimal("432.54")

def test_dochod_do_podatku_nadal_widzi_sprzedaz_srodka(conn: sqlite3.Connection):
    _srodek_ze_zbyciem(conn)

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-09")

    # W PODATKU obie kwoty zostają: przychód 120 000,00 i koszty
    # 5 900,00 (odpis września 100,00 + niezamortyzowane 5 800,00).
    # Wyłączenie dotyczy WYŁĄCZNIE składki zdrowotnej.
    assert wynik.przychod == Decimal("120000")
    assert wynik.koszty == Decimal("5900.00")

def test_roczna_podstawa_skladki_tez_pomija_zbycie(conn: sqlite3.Connection):
    _srodek_ze_zbyciem(conn)
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )
    _zamknij_lipiec_grudzien(conn)

    rozliczenie = skladka_roczna.wylicz(
        conn,
        rok_skladkowy=2026,
        data_rozpoczecia=date(2026, 7, 14),
        dzis=date(2027, 2, 1),
    )

    # Ręcznie: dochód roczny 2026 = przychód 120 000,00 - koszty
    # (100,00 + 100,00 odpisy + 5 800,00 niezamortyzowane = 6 000,00)
    # + korekta remanentowa 0,00 = 114 000,00 zł.
    # Roczna podstawa składki = 114 000,00 - 120 000,00 + 5 800,00 =
    # -200,00, czyli po obcięciu do zera: 0,00 zł.
    assert rozliczenie.przychod_zbycia_majatku == Decimal("120000")
    assert rozliczenie.koszt_zbycia_majatku == Decimal("5800.00")
    assert rozliczenie.zbycie_wliczone is False
    assert rozliczenie.roczna_podstawa == Decimal("0")

def test_roczna_podstawa_z_doliczonym_zbyciem_na_zadanie(conn: sqlite3.Connection):
    _srodek_ze_zbyciem(conn)
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )
    _zamknij_lipiec_grudzien(conn)

    rozliczenie = skladka_roczna.wylicz(
        conn,
        rok_skladkowy=2026,
        data_rozpoczecia=date(2026, 7, 14),
        dzis=date(2027, 2, 1),
        wlicz_zbycie_majatku=True,
    )

    # Art. 81 ust. 2ze — doliczenie na oświadczenie w bloku XII ZUS DRA.
    # Wtedy roczna podstawa to pełny dochód roczny: 114 000,00 zł.
    assert rozliczenie.zbycie_wliczone is True
    assert rozliczenie.roczna_podstawa == Decimal("114000.00")
    assert "art. 81 ust. 2ze" in skladka_roczna.formatuj_wydruk(rozliczenie)

def test_zbycie_odmawia_gdy_brakuje_odpisow_do_miesiaca_zbycia(
    conn: sqlite3.Connection,
):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Wiertarka kolumnowa",
        kst="8",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("6000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    # Rata za wrzesień NIE jest zaksięgowana, a amortyzacja biegnie do
    # końca miesiąca zbycia włącznie (art. 22h ust. 1 pkt 1). Bez niej
    # wartość niezamortyzowana wyszłaby o 100,00 zł za wysoka.
    with pytest.raises(srodki_trwale.KpirError) as blad:
        srodki_trwale.zbadz_skladnik(
            conn,
            srodek_id,
            data_zbycia=date(2026, 9, 20),
            przyczyna="S",
            dokument="Umowa sprzedaży",
            przychod=Decimal("120000"),
        )
    assert "2026-09" in str(blad.value)

def test_zbycie_zatrzymuje_amortyzacje_na_miesiacu_zbycia(conn: sqlite3.Connection):
    wynik = _srodek_ze_zbyciem(conn)

    plan = srodki_trwale.plan_odpisow(conn, wynik.srodek_trwaly_id)
    assert plan[-1].miesiac == "2026-09"
    with pytest.raises(srodki_trwale.KpirError):
        srodki_trwale.zaksieguj_odpis(conn, wynik.srodek_trwaly_id, "2026-10")

def test_drugie_zbycie_tego_samego_skladnika_zablokowane(conn: sqlite3.Connection):
    wynik = _srodek_ze_zbyciem(conn)
    with pytest.raises(srodki_trwale.KpirError):
        srodki_trwale.zbadz_skladnik(
            conn,
            wynik.srodek_trwaly_id,
            data_zbycia=date(2026, 9, 21),
            przyczyna="S",
            dokument="Druga umowa",
            przychod=Decimal("1"),
        )

def _wiertarka(conn: sqlite3.Connection) -> int:
    """Środek za 6000 zł z jednym odpisem 100 zł, czyli 5900 zł niezamortyzowanej wartości."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Wiertarka kolumnowa",
        kst="8",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("6000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    return srodek_id


def _zlikwiduj(conn: sqlite3.Connection, srodek_id: int, powod: str | None) -> srodki_trwale.WynikZbycia:
    return srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 8, 30),
        przyczyna="I",
        dokument="Protokół likwidacji LT/1/2026",
        powod_innego=powod,
    )


def test_likwidacja_zuzytego_srodka_daje_koszt_bez_wylaczenia_ze_skladki(conn: sqlite3.Connection):
    """Art. 23 ust. 1 pkt 6 ustawy o PIT wyłącza z kosztów tylko stratę z likwidacji wymuszonej zmianą
    rodzaju działalności, więc przy zużyciu 5900 zł jest kosztem. To nie jest odpłatne zbycie, więc
    wyłączenia z podstawy składki nie ma."""
    wynik = _zlikwiduj(conn, _wiertarka(conn), "likwidacja")

    assert wynik.wartosc_niezamortyzowana == Decimal("5900.00")
    koszt = conn.execute(
        "SELECT kol15_pozostale_wydatki, kol11_razem_przychod FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)
    ).fetchone()
    assert (Decimal(koszt[0]), Decimal(koszt[1])) == (Decimal("5900.00"), Decimal("0"))
    assert wynik.wylaczenie_id is None
    assert wynik.koszt_pominiety_powod is None


@pytest.mark.parametrize("powod", ["likwidacja_zmiana_dzialalnosci", "cele_osobiste"])
def test_likwidacja_przez_zmiane_dzialalnosci_i_cele_osobiste_bez_kosztu(conn: sqlite3.Connection, powod: str):
    wynik = _zlikwiduj(conn, _wiertarka(conn), powod)

    assert wynik.kpir_wpis_id is None
    assert wynik.wylaczenie_id is None
    assert wynik.koszt_pominiety_powod is not None
    assert "5900.00 zł" in wynik.koszt_pominiety_powod
    assert "art. 23 ust. 1 pkt 6" in wynik.koszt_pominiety_powod


def test_inne_zbycie_bez_powodu_odmawia_bez_zapisu(conn: sqlite3.Connection):
    srodek_id = _wiertarka(conn)
    with pytest.raises(srodki_trwale.KpirError) as blad:
        _zlikwiduj(conn, srodek_id, None)
    assert blad.value.kod == "kpir.zbycie_bez_powodu"
    assert "art. 23 ust. 1 pkt 6" in str(blad.value)
    assert conn.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0] is None

def test_przychod_z_faktury_musi_byc_z_tego_samego_miesiaca(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Wiertarka kolumnowa",
        kst="8",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("6000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    wpis_sierpniowy = kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1234567890",
        nazwa_kontrahenta="Nabywca sp. z o.o.",
        opis="Faktura FV/2026/5",
        kwota_netto=Decimal("120000"),
        nip_pracodawcow=[],
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")

    with pytest.raises(srodki_trwale.KpirError) as blad:
        srodki_trwale.zbadz_skladnik(
            conn,
            srodek_id,
            data_zbycia=date(2026, 9, 20),
            przyczyna="S",
            dokument="Faktura FV/2026/5",
            przychod_z_kpir_wpisu_id=wpis_sierpniowy,
        )
    assert "2026-08" in str(blad.value)

def test_przychod_z_faktury_nie_jest_ksiegowany_drugi_raz(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Wiertarka kolumnowa",
        kst="8",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("6000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")
    wpis_faktury = kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-09",
        data_zdarzenia=date(2026, 9, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1234567890",
        nazwa_kontrahenta="Nabywca sp. z o.o.",
        opis="Faktura FV/2026/5",
        kwota_netto=Decimal("120000"),
        nip_pracodawcow=[],
    )

    wynik = srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 20),
        przyczyna="S",
        dokument="Faktura FV/2026/5",
        przychod_z_kpir_wpisu_id=wpis_faktury,
    )

    # Przychód jest już w księdze wpisem faktury — wpis zbycia niesie
    # WYŁĄCZNIE koszt, a suma przychodu miesiąca zostaje jedna.
    assert wynik.przychod == Decimal("120000")
    conn.row_factory = sqlite3.Row
    wpis = conn.execute(
        "SELECT * FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)
    ).fetchone()
    assert Decimal(wpis["kol11_razem_przychod"]) == Decimal("0")
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("5800.00")

    suma_przychodu = deklaracja._suma_przychodu_miesiaca(conn, "2026-09")
    assert suma_przychodu == Decimal("120000")

    # I tak samo jak przy sprzedaży bez faktury — składka października
    # nie widzi tej transakcji.
    _, _, skladka = deklaracja.skladka_za_miesiac(conn, "2026-10")
    assert skladka == Decimal("432.54")

def _skladnik(conn: sqlite3.Connection, nazwa: str) -> int:
    return srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa=nazwa,
        kst="8",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("6000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

def test_jedna_faktura_na_dwa_skladniki_nie_wylacza_sie_dwa_razy(
    conn: sqlite3.Connection,
):
    # Typowa sytuacja: laptop i drukarka na jednym dokumencie. Bez straży
    # oba zbycia wyłączały z podstawy składki PEŁNĄ kwotę faktury, czyli
    # razem dwa razy więcej, niż w księdze w ogóle jest.
    pierwszy = _skladnik(conn, "Laptop")
    drugi = _skladnik(conn, "Drukarka")
    for srodek_id in (pierwszy, drugi):
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")
    wpis_faktury = kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-09",
        data_zdarzenia=date(2026, 9, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1234567890",
        nazwa_kontrahenta="Nabywca sp. z o.o.",
        opis="Faktura FV/2026/5 — laptop i drukarka",
        kwota_netto=Decimal("20000"),
        nip_pracodawcow=[],
    )

    srodki_trwale.zbadz_skladnik(
        conn,
        pierwszy,
        data_zbycia=date(2026, 9, 20),
        przyczyna="S",
        dokument="Faktura FV/2026/5",
        przychod=Decimal("12000"),
        przychod_z_kpir_wpisu_id=wpis_faktury,
    )
    srodki_trwale.zbadz_skladnik(
        conn,
        drugi,
        data_zbycia=date(2026, 9, 20),
        przyczyna="S",
        dokument="Faktura FV/2026/5",
        przychod=Decimal("8000"),
        przychod_z_kpir_wpisu_id=wpis_faktury,
    )

    wylaczony_przychod, _ = deklaracja.sumy_wylaczone_ze_skladki(conn, "2026-09")
    assert wylaczony_przychod == Decimal("20000")

def test_wylaczenie_ponad_kwote_wpisu_jest_odmowa(conn: sqlite3.Connection):
    pierwszy = _skladnik(conn, "Laptop")
    drugi = _skladnik(conn, "Drukarka")
    for srodek_id in (pierwszy, drugi):
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")
    wpis_faktury = kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-09",
        data_zdarzenia=date(2026, 9, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1234567890",
        nazwa_kontrahenta="Nabywca sp. z o.o.",
        opis="Faktura FV/2026/5",
        kwota_netto=Decimal("20000"),
        nip_pracodawcow=[],
    )
    srodki_trwale.zbadz_skladnik(
        conn,
        pierwszy,
        data_zbycia=date(2026, 9, 20),
        przyczyna="S",
        dokument="Faktura FV/2026/5",
        przychod_z_kpir_wpisu_id=wpis_faktury,
    )

    # Pierwsze zbycie zużyło CAŁY wpis (brak `--przychod` = cała kolumna 11).
    # Drugie musi odmówić, zamiast wyłączyć te same 20 000 zł jeszcze raz.
    with pytest.raises(srodki_trwale.KpirError) as blad:
        srodki_trwale.zbadz_skladnik(
            conn,
            drugi,
            data_zbycia=date(2026, 9, 20),
            przyczyna="S",
            dokument="Faktura FV/2026/5",
            przychod_z_kpir_wpisu_id=wpis_faktury,
        )
    assert "już wyłączone" in str(blad.value)

def test_zbycie_odmawia_gdy_sa_odpisy_po_miesiacu_zbycia(conn: sqlite3.Connection):
    # Odpis za miesiąc PO zbyciu jest kosztem składnika, którego w firmie
    # nie ma. Po zbyciu plan go ucina, więc znika z widoku, zostając w
    # księdze — i zaniża wartość niezamortyzowaną.
    srodek_id = _skladnik(conn, "Laptop")
    for miesiac in ("2026-08", "2026-09", "2026-10", "2026-11"):
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, miesiac)

    with pytest.raises(srodki_trwale.KpirError) as blad:
        srodki_trwale.zbadz_skladnik(
            conn,
            srodek_id,
            data_zbycia=date(2026, 9, 20),
            przyczyna="S",
            dokument="Umowa sprzedaży",
            przychod=Decimal("120000"),
        )
    assert "2026-10" in str(blad.value)
    assert "2026-11" in str(blad.value)

def test_roczna_podstawa_z_dodatnim_wynikiem_ma_wlasciwy_znak_kosztu(
    conn: sqlite3.Connection,
):
    # Test na ZNAK: podstawa po wyłączeniu musi wyjść DODATNIA i różna od
    # dochodu rocznego, inaczej `max(..., 0)` przykrywa błąd arytmetyczny.
    srodek_id = _skladnik(conn, "Laptop")
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1234567890",
        nazwa_kontrahenta="Klient sp. z o.o.",
        opis="Usługi sierpniowe",
        kwota_netto=Decimal("50000"),
        nip_pracodawcow=[],
    )
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 20),
        przyczyna="S",
        dokument="Umowa sprzedaży",
        przychod=Decimal("20000"),
    )
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )
    _zamknij_lipiec_grudzien(conn)

    rozliczenie = skladka_roczna.wylicz(
        conn,
        rok_skladkowy=2026,
        data_rozpoczecia=date(2026, 7, 14),
        dzis=date(2027, 2, 1),
    )

    # Ręcznie: przychód roku = 50 000,00 (usługi) + 20 000,00 (zbycie) =
    # 70 000,00. Koszty = odpisy 100,00 + 100,00 + wartość niezamortyzowana
    # 5 800,00 = 6 000,00. Dochód roczny = 64 000,00.
    # Podstawa składki = 64 000,00 - 20 000,00 + 5 800,00 = 49 800,00.
    # Przy błędnym ZNAKU kosztu wyszłoby 38 200,00 — obie dodatnie, więc
    # `max(..., 0)` niczego nie przykrywa.
    assert rozliczenie.roczna_podstawa == Decimal("49800.00")



# --- roczna podstawa składki: zbycie i zawieszenie nie liczą się dwa razy ----------------
#
# Składnik: 6 000,00 zł, stawka 20 %, odpisy 100,00 zł za VIII i IX (art. 22h ust. 1 pkt 1: odpisy
# do miesiąca zbycia muszą być w księdze). Wartość niezamortyzowana = 6 000,00 − 200,00 = 5 800,00 zł.
# Koszty roku: odpisy 200,00 zł + wartość niezamortyzowana 5 800,00 zł = 6 000,00 zł.


def _zawieszenie_wrzesien(conn: sqlite3.Connection) -> None:
    """Zawieszenie 1–30.09.2026 (30 dni, najkrótsze dopuszczalne). Wstawione wprost, bo testy
    roczne nie potrzebują konta podmiotu z CEIDG."""
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2026-09-01', '2026-09-30', 'wniosek testowy')"
    )


def _srodek_z_odpisami(conn: sqlite3.Connection) -> int:
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Maszyna",
        kst="8",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("6000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")
    return srodek_id


def _przychod(conn: sqlite3.Connection, miesiac: str, dzien: date, kwota: str, opis: str) -> int:
    return kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac=miesiac,
        data_zdarzenia=dzien,
        kraj_kontrahenta="PL",
        nip_kontrahenta="1234567890",
        nazwa_kontrahenta="Klient sp. z o.o.",
        opis=opis,
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def _przychod_bez_nip(conn: sqlite3.Connection, miesiac: str, dzien: date, kwota: str, opis: str) -> int:
    return kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac=miesiac,
        data_zdarzenia=dzien,
        kraj_kontrahenta="PL",
        nip_kontrahenta="",
        nazwa_kontrahenta="Osoba prywatna",
        opis=opis,
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def _domknij_rok_i_wylicz(conn: sqlite3.Connection):
    """Remanent końcowy i zamknięcie miesięcy idą na samym końcu: zamknięty miesiąc nie przyjmuje
    już wpisów, więc testy wpisują księgę w całości, zanim wywołają to raz."""
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )
    _zamknij_lipiec_grudzien(conn)
    return skladka_roczna.wylicz(
        conn,
        rok_skladkowy=2026,
        data_rozpoczecia=date(2026, 7, 14),
        dzis=date(2027, 2, 1),
    )


def test_zbycie_w_zawieszeniu_odejmuje_wartosc_raz_bez_faktury(conn: sqlite3.Connection):
    # Ręcznie: przychody 100 000,00 (sierpień) + 40 000,00 (sprzedaż) = 140 000,00. Koszty: odpis VIII
    # 100,00, odpis IX 100,00 i wartość niezamortyzowana 5 800,00 = 6 000,00. Dochód roczny 134 000,00.
    # Zbycie (art. 81 ust. 2zd pkt 3): −40 000,00 przychodu, +5 800,00 kosztu.
    # Odpis IX przypada w zawieszeniu, więc pkt 1 wyłącza go z podstawy: +100,00.
    # Podstawa = 134 000,00 − 40 000,00 + 5 800,00 + 100,00 = 99 900,00.
    # Błąd sprzed poprawki dawał 65 700,00 (zmierzone na origin/main): podstawa o 34 200,00 niższa.
    _zawieszenie_wrzesien(conn)
    _przychod(conn, "2026-08", date(2026, 8, 10), "100000", "Usługi sierpniowe")
    srodek_id = _srodek_z_odpisami(conn)
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 15),
        przyczyna="S",
        dokument="Umowa sprzedaży z 15.09.2026",
        przychod=Decimal("40000"),
    )
    # Odpis IX przypada w zawieszeniu, więc program pyta o metodę kasową; „nie” wyłącza go z podstawy.
    conn.execute("UPDATE okres_zawieszenia SET przychody_kasowe = 0")

    assert _domknij_rok_i_wylicz(conn).roczna_podstawa == Decimal("99900.00")


def test_zbycie_z_faktury_w_zawieszeniu_odejmuje_wartosc_raz(conn: sqlite3.Connection):
    # Ta sama liczba przy sprzedaży fakturą: wpis faktury niesie przychód 40 000,00, a wpis
    # kosztowy zbycia (tworzony przez program) niesie 5 800,00. Filtr zawieszenia nie może
    # zabrać ani wpisu faktury, ani wpisu kosztowego, bo wylaczenie_ze_skladki już je odlicza.
    # Podstawa = 134 000,00 − 40 000,00 + 5 800,00 + 100,00 = 99 900,00 (odpis IX jak wyżej).
    _zawieszenie_wrzesien(conn)
    _przychod(conn, "2026-08", date(2026, 8, 10), "100000", "Usługi sierpniowe")
    srodek_id = _srodek_z_odpisami(conn)
    faktura = _przychod(conn, "2026-09", date(2026, 9, 15), "40000", "Faktura FV/2026/9")
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 15),
        przyczyna="S",
        dokument="Faktura FV/2026/9",
        przychod_z_kpir_wpisu_id=faktura,
    )
    conn.execute("UPDATE okres_zawieszenia SET przychody_kasowe = 0")

    assert _domknij_rok_i_wylicz(conn).roczna_podstawa == Decimal("99900.00")


def test_przychod_w_zawieszeniu_bez_odpowiedzi_o_metode_kasowa_odmawia(conn: sqlite3.Connection):
    _zawieszenie_wrzesien(conn)
    _przychod(conn, "2026-08", date(2026, 8, 10), "100000", "Usługi sierpniowe")
    _przychod(conn, "2026-09", date(2026, 9, 10), "5000", "Usługi wrześniowe")

    with pytest.raises(PodatkiError) as blad:
        _domknij_rok_i_wylicz(conn)

    assert blad.value.kod == "podatki.zawieszenie_metoda_kasowa_nierozstrzygnieta"
    assert "nr 1, od 2026-09-01 do 2026-09-30" in str(blad.value)
    assert "podatki zawieszenie ustaw-kasowe --id 1 --przychody-kasowe tak|nie" in str(blad.value)


def test_przychod_w_zawieszeniu_bez_metody_kasowej_wylaczony_z_podstawy(conn: sqlite3.Connection):
    # Ręcznie: przychód sierpnia 100 000,00 + wrześniowy w zawieszeniu 5 000,00 = 105 000,00.
    # Odpowiedź „nie” (przychód nie jest z art. 14c): pkt 1 wyłącza 5 000,00 z podstawy.
    # Podstawa = 105 000,00 − 5 000,00 = 100 000,00.
    _zawieszenie_wrzesien(conn)
    _przychod(conn, "2026-08", date(2026, 8, 10), "100000", "Usługi sierpniowe")
    _przychod(conn, "2026-09", date(2026, 9, 10), "5000", "Usługi wrześniowe")
    conn.execute("UPDATE okres_zawieszenia SET przychody_kasowe = 0")

    assert _domknij_rok_i_wylicz(conn).roczna_podstawa == Decimal("100000.00")


def test_przychod_w_zawieszeniu_z_metoda_kasowa_od_przedsiebiorcy_z_nip_odmawia(
    conn: sqlite3.Connection,
):
    # Odpowiedź „tak” (art. 14c PIT) wymaga wiedzy, czy przychód od przedsiębiorcy z NIP jest
    # udokumentowany fakturą, czy kontrahent nie jest powiązany (ust. 5 pkt 1) i czy terminy faktury
    # są dopuszczalne (ust. 4 pkt 2). Program tego nie zna, więc odmawia, a nie zgaduje.
    _zawieszenie_wrzesien(conn)
    _przychod(conn, "2026-08", date(2026, 8, 10), "100000", "Usługi sierpniowe")
    _przychod(conn, "2026-09", date(2026, 9, 10), "5000", "Usługi wrześniowe")
    conn.execute("UPDATE okres_zawieszenia SET przychody_kasowe = 1")

    with pytest.raises(PodatkiError) as blad:
        _domknij_rok_i_wylicz(conn)

    assert blad.value.kod == "podatki.zawieszenie_kasowe_nieustalone"
    assert "2026-09-10" in str(blad.value)
    assert "podatki zawieszenie ustaw-kasowe --id 1 --przychody-kasowe nie" in str(blad.value)


def test_przychod_w_zawieszeniu_z_metoda_kasowa_bez_nip_wychodzi_z_podstawy(
    conn: sqlite3.Connection,
):
    # Ręcznie: przychód sierpnia 100 000,00 + sprzedaż osobie bez NIP we wrześniu 5 000,00.
    # Osoba bez identyfikatora nie prowadzi działalności, więc transakcja nie jest z art. 14c
    # ust. 4 pkt 1 i wychodzi z podstawy także przy „tak”. Podstawa = 105 000,00 − 5 000,00 = 100 000,00.
    _zawieszenie_wrzesien(conn)
    _przychod(conn, "2026-08", date(2026, 8, 10), "100000", "Usługi sierpniowe")
    _przychod_bez_nip(conn, "2026-09", date(2026, 9, 10), "5000", "Sprzedaż detaliczna")
    conn.execute("UPDATE okres_zawieszenia SET przychody_kasowe = 1")

    assert _domknij_rok_i_wylicz(conn).roczna_podstawa == Decimal("100000.00")


def test_reszta_faktury_zbycia_w_zawieszeniu_idzie_wedlug_odpowiedzi(conn: sqlite3.Connection):
    # Faktura 40 000,00 we wrześniu (w zawieszeniu), z niej sprzedaż składnika za 12 000,00.
    # Reszta 28 000,00 to zwykły przychód w zawieszeniu, bez zbycia.
    # Dochód roczny: sierpień 100 000,00 + faktura 40 000,00 − koszty 6 000,00 = 134 000,00.
    # Zbycie: −12 000,00 przychodu, +5 800,00 kosztu. Odpis IX (100,00) w zawieszeniu wychodzi z
    # podstawy przy obu odpowiedziach, bo art. 22 ust. 4a wyłącza odpisy z kosztów kasowych.
    # „nie”: 134 000,00 − 12 000,00 + 5 800,00 + 100,00 − 28 000,00 = 99 900,00;
    # „tak”: reszta faktury (28 000,00) jest od przedsiębiorcy z NIP, więc program odmawia.
    _zawieszenie_wrzesien(conn)
    _przychod(conn, "2026-08", date(2026, 8, 10), "100000", "Usługi sierpniowe")
    srodek_id = _srodek_z_odpisami(conn)
    faktura = _przychod(conn, "2026-09", date(2026, 9, 15), "40000", "Faktura FV/2026/10")
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 15),
        przyczyna="S",
        dokument="Faktura FV/2026/10",
        przychod=Decimal("12000"),
        przychod_z_kpir_wpisu_id=faktura,
    )
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )
    _zamknij_lipiec_grudzien(conn)

    with pytest.raises(PodatkiError):
        skladka_roczna.wylicz(
            conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=date(2027, 2, 1)
        )

    conn.execute("UPDATE okres_zawieszenia SET przychody_kasowe = 0")
    nie = skladka_roczna.wylicz(
        conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=date(2027, 2, 1)
    )
    assert nie.roczna_podstawa == Decimal("99900.00")

    conn.execute("UPDATE okres_zawieszenia SET przychody_kasowe = 1")
    with pytest.raises(PodatkiError) as blad:
        skladka_roczna.wylicz(
            conn, rok_skladkowy=2026, data_rozpoczecia=date(2026, 7, 14), dzis=date(2027, 2, 1)
        )
    assert blad.value.kod == "podatki.zawieszenie_kasowe_nieustalone"


def test_tak_wyklucza_odpis_z_zawieszenia_a_koszty_kasowe_zostaja(conn: sqlite3.Connection):
    # Ręcznie: przychód sierpnia 100 000,00 + zbycie 40 000,00 we wrześniu (bez faktury) = 140 000,00.
    # Koszty: odpis VIII 100,00 (poza zawieszeniem), odpis IX 100,00 (w zawieszeniu), wartość
    # niezamortyzowana 5 800,00 (zbycie). Dochód roczny 134 000,00.
    # Zbycie (pkt 3): −40 000,00 przychodu, +5 800,00 kosztu. Odpis IX wychodzi z podstawy także
    # przy „tak” (ust. 4a wyłącza odpisy z ust. 8 z kosztów kasowych).
    # Podstawa = 134 000,00 − 40 000,00 + 5 800,00 + 100,00 = 99 900,00.
    _zawieszenie_wrzesien(conn)
    _przychod(conn, "2026-08", date(2026, 8, 10), "100000", "Usługi sierpniowe")
    srodek_id = _srodek_z_odpisami(conn)
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 15),
        przyczyna="S",
        dokument="Umowa sprzedaży z 15.09.2026",
        przychod=Decimal("40000"),
    )
    conn.execute("UPDATE okres_zawieszenia SET przychody_kasowe = 1")

    assert _domknij_rok_i_wylicz(conn).roczna_podstawa == Decimal("99900.00")


def test_zawieszenie_od_2_wrzesnia_nie_obejmuje_odpisu_z_1_wrzesnia(conn: sqlite3.Connection):
    # Zawieszenie 2.09–1.10 (30 dni, najkrótsze dopuszczalne). Odpis za wrzesień ma datę 1.09, czyli
    # leży PRZED zawieszeniem: zostaje kosztem w podstawie, bez względu na odpowiedź. Odpis za sierpień
    # też zostaje. Podstawa = 134 000,00 (dochód) − 40 000,00 (zbycie, pkt 3) + 5 800,00 (koszt zbycia, pkt 3)
    # = 99 800,00.
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2026-09-02', '2026-10-01', 'wniosek testowy')"
    )
    _przychod(conn, "2026-08", date(2026, 8, 10), "100000", "Usługi sierpniowe")
    srodek_id = _srodek_z_odpisami(conn)
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 15),
        przyczyna="S",
        dokument="Umowa sprzedaży z 15.09.2026",
        przychod=Decimal("40000"),
    )

    assert _domknij_rok_i_wylicz(conn).roczna_podstawa == Decimal("99800.00")


def test_koszt_w_zawieszeniu_bez_odpowiedzi_odmawia(conn: sqlite3.Connection):
    # Sam odpis IX (100,00 zł = 6 000,00 × 20 % / 12) w zawieszeniu, bez przychodu w zawieszeniu.
    # Program nie wie, czy to koszt z art. 22 ust. 4a–4b, więc odmawia, a nie zgaduje.
    _zawieszenie_wrzesien(conn)
    _przychod(conn, "2026-08", date(2026, 8, 10), "100000", "Usługi sierpniowe")
    _srodek_z_odpisami(conn)

    with pytest.raises(PodatkiError) as blad:
        _domknij_rok_i_wylicz(conn)

    assert blad.value.kod == "podatki.zawieszenie_metoda_kasowa_nierozstrzygnieta"


def _faktura(
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    seria: str = "FV",
    data_wystawienia: str,
    data_sprzedazy: str,
    usluga_budowlana: int = 0,
) -> None:
    """Faktura sprzedaży z rejestru programu, na którą wskazuje wpis KPiR (`zrodlo_id`)."""
    conn.execute(
        "INSERT INTO faktura_sprzedazy (id, numer, rok, nr_w_roku, seria, data_wystawienia, "
        "data_sprzedazy, usluga_budowlana) VALUES (?, ?, 2026, ?, ?, ?, ?, ?)",
        (
            faktura_id,
            f"{seria}/2026/{faktura_id}",
            faktura_id,
            seria,
            data_wystawienia,
            data_sprzedazy,
            usluga_budowlana,
        ),
    )


def _sprzedaz_z_faktury(conn: sqlite3.Connection, dzien: date, kwota: str, faktura_id: int) -> int:
    """Sprzedaż dla przedsiębiorcy z NIP (kol. 5 „PL1234567890”), zaksięgowana z faktury."""
    return kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac=dzien.strftime("%Y-%m"),
        data_zdarzenia=dzien,
        kraj_kontrahenta="PL",
        nip_kontrahenta="1234567890",
        nazwa_kontrahenta="Klient sp. z o.o.",
        opis=f"Faktura FV/2026/{faktura_id}",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
        zrodlo_id=faktura_id,
    )


def _powiazanie(conn: sqlite3.Connection, podmiot_powiazany: int) -> None:
    conn.execute(
        "INSERT INTO kontrahent_powiazany (identyfikator, podmiot_powiazany) VALUES (?, ?)",
        ("PL1234567890", podmiot_powiazany),
    )


def _zawieszenie_z_sprzedaza_wrzesniowa(conn: sqlite3.Connection, faktura: dict) -> None:
    """Przychód sierpnia 100 000,00 poza zawieszeniem i sprzedaż 5 000,00 z 10.09.2026 w zawieszeniu
    (od 1 do 30.09). Podstawa bez wyłączeń: 105 000,00. Odpowiedź „tak” (metoda kasowa)."""
    _zawieszenie_wrzesien(conn)
    _przychod(conn, "2026-08", date(2026, 8, 10), "100000", "Usługi sierpniowe")
    _faktura(conn, 1, **faktura)
    _sprzedaz_z_faktury(conn, date(2026, 9, 10), "5000", 1)
    conn.execute("UPDATE okres_zawieszenia SET przychody_kasowe = 1")


_FAKTURA_W_TERMINIE = {"data_wystawienia": "2026-09-15", "data_sprzedazy": "2026-09-10"}


def test_tak_sprzedaz_niepowiazanemu_przedsiebiorcy_z_faktura_w_terminie_zostaje_w_podstawie(
    conn: sqlite3.Connection,
):
    # Ręcznie: 100 000,00 (sierpień) + 5 000,00 (sprzedaż 10.09, faktura 15.09 przed terminem
    # 15.10 z art. 106i ust. 1 VAT) = 105 000,00. Kontrahent niepowiązany (0): art. 14c ust. 5
    # pkt 1 nie wyłącza, więc przychód zostaje w podstawie przy „tak”.
    _zawieszenie_z_sprzedaza_wrzesniowa(conn, _FAKTURA_W_TERMINIE)
    _powiazanie(conn, 0)

    assert _domknij_rok_i_wylicz(conn).roczna_podstawa == Decimal("105000.00")


def test_tak_sprzedaz_w_ostatnim_dniu_terminu_faktury_zostaje_w_podstawie(conn: sqlite3.Connection):
    # Ręcznie: termin z art. 106i ust. 1 VAT dla dostawy w 09.2026 to 15.10.2026, włącznie.
    _zawieszenie_z_sprzedaza_wrzesniowa(
        conn, {"data_wystawienia": "2026-10-15", "data_sprzedazy": "2026-09-10"}
    )
    _powiazanie(conn, 0)

    assert _domknij_rok_i_wylicz(conn).roczna_podstawa == Decimal("105000.00")


def test_tak_sprzedaz_podmiotowi_powiazanemu_wychodzi_z_podstawy(conn: sqlite3.Connection):
    # Ręcznie: 105 000,00 − 5 000,00 = 100 000,00. Art. 14c ust. 5 pkt 1 PIT: metoda kasowa nie
    # ma zastosowania do transakcji z podmiotem powiązanym, więc przychód wychodzi jak przy „nie”.
    _zawieszenie_z_sprzedaza_wrzesniowa(conn, _FAKTURA_W_TERMINIE)
    _powiazanie(conn, 1)

    assert _domknij_rok_i_wylicz(conn).roczna_podstawa == Decimal("100000.00")


def test_tak_sprzedaz_bez_odpowiedzi_o_powiazaniu_odmawia_z_poleceniem(conn: sqlite3.Connection):
    _zawieszenie_z_sprzedaza_wrzesniowa(conn, _FAKTURA_W_TERMINIE)

    with pytest.raises(PodatkiError) as blad:
        _domknij_rok_i_wylicz(conn)

    assert blad.value.kod == "podatki.zawieszenie_kasowe_nieustalone"
    assert "2026-09-10, kontrahent PL1234567890, przychód" in str(blad.value)
    assert "(brak odpowiedzi, czy kontrahent jest podmiotem powiązanym" in str(blad.value)
    assert (
        "podatki zawieszenie kontrahent-powiazany --identyfikator PL1234567890 "
        "--podmiot-powiazany tak|nie"
    ) in str(blad.value)
    assert "podatki zawieszenie ustaw-kasowe --id 1 --przychody-kasowe nie" in str(blad.value)


def test_tak_faktura_po_terminie_wychodzi_bez_pytania_o_powiazanie(conn: sqlite3.Connection):
    # Faktura 16.10.2026 po terminie 15.10: przychód nie spełnia art. 14c ust. 4 pkt 2 PIT, więc
    # wychodzi z podstawy bez względu na powiązanie. Program nie pyta o nie, bo odpowiedź o
    # powiązaniu nie zmienia wyniku. Podstawa = 105 000,00 − 5 000,00 = 100 000,00.
    _zawieszenie_z_sprzedaza_wrzesniowa(
        conn, {"data_wystawienia": "2026-10-16", "data_sprzedazy": "2026-09-10"}
    )

    assert _domknij_rok_i_wylicz(conn).roczna_podstawa == Decimal("100000.00")


def test_tak_sprzedaz_budowlana_w_przesunietym_terminie_zostaje_w_podstawie(conn: sqlite3.Connection):
    # Usługa budowlana (art. 106i ust. 3 pkt 1 VAT): 30 dni od wykonania 10.09.2026 to sobota 10.10,
    # więc termin przechodzi na poniedziałek 12.10.2026 (art. 12 § 5 OP). Faktura 12.10 jest w terminie,
    # sprzedaż zostaje w podstawie: ręcznie 100 000,00 + 5 000,00 = 105 000,00.
    _zawieszenie_z_sprzedaza_wrzesniowa(
        conn,
        {"data_wystawienia": "2026-10-12", "data_sprzedazy": "2026-09-10", "usluga_budowlana": 1},
    )
    _powiazanie(conn, 0)

    assert _domknij_rok_i_wylicz(conn).roczna_podstawa == Decimal("105000.00")


def test_tak_sprzedaz_budowlana_po_przesunietym_terminie_wychodzi_z_podstawy(conn: sqlite3.Connection):
    # Faktura 13.10.2026 jest po terminie 12.10.2026, więc sprzedaż 5 000,00 wychodzi z podstawy:
    # ręcznie 100 000,00 (sierpień) + 0,00 = 100 000,00.
    _zawieszenie_z_sprzedaza_wrzesniowa(
        conn,
        {"data_wystawienia": "2026-10-13", "data_sprzedazy": "2026-09-10", "usluga_budowlana": 1},
    )
    _powiazanie(conn, 0)

    assert _domknij_rok_i_wylicz(conn).roczna_podstawa == Decimal("100000.00")


def test_tak_faktura_zaliczkowa_odmawia_bo_jej_termin_ma_inna_regule(conn: sqlite3.Connection):
    # Faktura zaliczkowa (ZAL) ma termin z art. 106i ust. 2 VAT, czyli od daty zapłaty, której
    # program nie zna. Odmowa, a nie liczenie z terminu z ust. 1.
    _zawieszenie_wrzesien(conn)
    _faktura(conn, 1, seria="ZAL", data_wystawienia="2026-09-15", data_sprzedazy="2026-09-10")
    _sprzedaz_z_faktury(conn, date(2026, 9, 10), "5000", 1)
    conn.execute("UPDATE okres_zawieszenia SET przychody_kasowe = 1")
    _powiazanie(conn, 0)

    with pytest.raises(PodatkiError) as blad:
        _domknij_rok_i_wylicz(conn)

    assert blad.value.kod == "podatki.zawieszenie_kasowe_nieustalone"
    assert "faktura zaliczkowa" in str(blad.value)


def test_zbycie_z_faktury_wybranej_z_listy_wylacza_przychod_i_koszt_z_podstawy(conn: sqlite3.Connection):
    # Ręcznie, wrzesień 2026: przychód bez faktury z programu 20 000,00 (kol. 10), faktura sprzedaży
    # środka 50 000,00 netto zaksięgowana wpisem faktury (kol. 11). Środek przyjęty 15.09.2026: pierwszy
    # odpis za październik, więc do zbycia 20.09.2026 nie ma rat, a wartość niezamortyzowana to cała
    # wartość początkowa 40 000,00.
    # Zbycie z tą fakturą: −50 000,00 przychodu (wpis faktury), +40 000,00 kosztu, nic nowego w kol. 10.
    # Podstawa = 20 000,00 + 50 000,00 − 50 000,00 − (40 000,00 − 40 000,00) = 20 000,00, czyli
    # 4,9 % = 980,00 zł. Bez wskazania faktury przychód 0 zostawiał podstawę 70 000,00.
    _przychod(conn, "2026-09", date(2026, 9, 10), "20000", "Usługi wrześniowe")
    _faktura(conn, 7, data_wystawienia="2026-09-20", data_sprzedazy="2026-09-20")
    faktura = _sprzedaz_z_faktury(conn, date(2026, 9, 20), "50000", 7)
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Prasa",
        kst="8",
        data_przyjecia=date(2026, 9, 15),
        wartosc_poczatkowa=Decimal("40000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

    wynik = srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 20),
        przyczyna="S",
        dokument="Faktura FV/2026/7",
        przychod_z_kpir_wpisu_id=faktura,
    )

    assert wynik.wartosc_niezamortyzowana == Decimal("40000")
    przychod, koszt, wpis = conn.execute(
        "SELECT przychod, koszt, kpir_wpis_id FROM wylaczenie_ze_skladki WHERE srodek_trwaly_id = ?",
        (srodek_id,),
    ).fetchone()
    assert (Decimal(przychod), Decimal(koszt), wpis) == (Decimal("50000"), Decimal("40000"), faktura)
    kol10 = conn.execute("SELECT kol10_pozostale_przychody FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)).fetchone()[0]
    assert Decimal(kol10) == 0
    assert _domknij_rok_i_wylicz(conn).roczna_podstawa == Decimal("20000.00")


def test_odplatne_zbycie_bez_kwoty_i_bez_faktury_odmawia(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Prasa",
        kst="8",
        data_przyjecia=date(2026, 9, 15),
        wartosc_poczatkowa=Decimal("40000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

    with pytest.raises(srodki_trwale.KpirError) as blad:
        srodki_trwale.zbadz_skladnik(
            conn,
            srodek_id,
            data_zbycia=date(2026, 9, 20),
            przyczyna="S",
            dokument="Umowa sprzedaży",
            przychod=Decimal("0"),
        )

    assert blad.value.kod == "kpir.zbycie_bez_przychodu"
    assert conn.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0] is None
    assert conn.execute("SELECT count(*) FROM wylaczenie_ze_skladki").fetchone()[0] == 0
    # Inne przyczyny nie wyceniają przychodu ze zbycia, więc zero jest tam poprawne.
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 20),
        przyczyna="K",
        dokument="Protokół kradzieży",
        przychod=Decimal("0"),
    )
    assert conn.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0] == "2026-09-20"


def test_lista_wpisow_zbycia_pomija_wylaczone_i_pokazuje_przychody_reczne(conn: sqlite3.Connection):
    # Ręczny przychód (bez faktury z programu) jest na liście, bo sprzedaż zaksięgowaną ręcznie
    # też trzeba wskazać, żeby nie zapisać jej drugi raz. Pełnie wyłączona faktura znika.
    # Faktury sprzedaży z rejestru programu, na które wskazują wpisy KPiR (`zrodlo_id`).
    _faktura(conn, 8, data_wystawienia="2026-09-02", data_sprzedazy="2026-09-02")
    _faktura(conn, 9, data_wystawienia="2026-08-03", data_sprzedazy="2026-08-03")
    pelny = _sprzedaz_z_faktury(conn, date(2026, 9, 2), "20000", 8)
    czesc = _sprzedaz_z_faktury(conn, date(2026, 8, 3), "30000", 9)
    reczny = _przychod(conn, "2026-09", date(2026, 9, 5), "1000", "Sprzedaż prasy na umowę")
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Prasa",
        kst="8",
        data_przyjecia=date(2026, 9, 1),
        wartosc_poczatkowa=Decimal("40000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 2),
        przyczyna="S",
        dokument="Faktura FV/2026/8",
        przychod_z_kpir_wpisu_id=pelny,
    )

    wpisy = srodki_trwale.wpisy_faktur_do_zbycia(conn)

    # Od najnowszego miesiąca: ręczny z września, potem faktura z sierpnia.
    assert [(w.id, w.dostepny, w.reczny) for w in wpisy] == [
        (reczny, Decimal("1000"), True),
        (czesc, Decimal("30000"), False),
    ]
    assert wpisy[0].zrodlo == "wpis ręczny"
    assert wpisy[1].zrodlo == "faktura z programu"


def test_korekta_z_tego_miesiaca_pomniejsza_dostepny_i_straz_zbycia(conn: sqlite3.Connection):
    # Faktura 50 000,00 netto września 2026 i jej korekta −5 000,00 w tym samym miesiącu (osobny
    # wpis KPiR z ujemną kwotą). Do wyłączenia zostaje 50 000,00 − 5 000,00 = 45 000,00. Obok
    # sprzedaż ręczna 20 000,00, której korekta nie dotyczy.
    _faktura(conn, 10, data_wystawienia="2026-09-10", data_sprzedazy="2026-09-10")
    faktura = _sprzedaz_z_faktury(conn, date(2026, 9, 10), "50000", 10)
    conn.execute(
        "INSERT INTO faktura_sprzedazy (id, numer, rok, nr_w_roku, seria, data_wystawienia, "
        "data_sprzedazy, usluga_budowlana, koryguje_fakture_id, typ_korekty) "
        "VALUES (11, 'FK/2026/11', 2026, 11, 'FK', '2026-09-12', '2026-09-10', 0, 10, 2)"
    )
    _sprzedaz_z_faktury(conn, date(2026, 9, 12), "-5000", 11)
    reczny = _przychod(conn, "2026-09", date(2026, 9, 5), "20000", "Usługi wrześniowe")
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Prasa",
        kst="8",
        data_przyjecia=date(2026, 9, 15),
        wartosc_poczatkowa=Decimal("40000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

    wpisy = srodki_trwale.wpisy_faktur_do_zbycia(conn)

    # Korekta sama (−5 000,00) nie jest na liście: jest w przychodzie faktury pierwotnej.
    assert {w.id: w.dostepny for w in wpisy} == {faktura: Decimal("45000"), reczny: Decimal("20000")}

    # Ponad 45 000,00 odmawia: straż liczy przychód wpisu po korekcie, a nie 50 000,00.
    with pytest.raises(srodki_trwale.KpirError) as blad:
        srodki_trwale.zbadz_skladnik(
            conn,
            srodek_id,
            data_zbycia=date(2026, 9, 20),
            przyczyna="S",
            dokument="Faktura FV/2026/10",
            przychod=Decimal("50000"),
            przychod_z_kpir_wpisu_id=faktura,
        )
    assert blad.value.kod == "kpir.zbycie_niemozliwe"
    assert conn.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0] is None

    # Bez kwoty (0,00 = cały wpis) wyłączane jest to, co zostało po korekcie: 45 000,00.
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 20),
        przyczyna="S",
        dokument="Faktura FV/2026/10",
        przychod_z_kpir_wpisu_id=faktura,
    )
    przychod = conn.execute(
        "SELECT przychod FROM wylaczenie_ze_skladki WHERE srodek_trwaly_id = ?", (srodek_id,)
    ).fetchone()[0]
    assert Decimal(przychod) == Decimal("45000")


def _korekta_w_tym_miesiacu(conn: sqlite3.Connection, faktura_id: int, korekta_id: int, kwota: str) -> int:
    """Korekta FK/2026 wystawiona 12.09.2026 (typ 1: skutek w dacie ujęcia faktury), z osobnym
    wpisem KPiR w tym samym miesiącu co faktura pierwotna."""
    _faktura(conn, faktura_id, data_wystawienia="2026-09-10", data_sprzedazy="2026-09-10")
    faktura = _sprzedaz_z_faktury(conn, date(2026, 9, 10), "50000", faktura_id)
    conn.execute(
        "INSERT INTO faktura_sprzedazy (id, numer, rok, nr_w_roku, seria, data_wystawienia, "
        "data_sprzedazy, usluga_budowlana, koryguje_fakture_id, typ_korekty) "
        "VALUES (?, ?, 2026, ?, 'FK', '2026-09-12', '2026-09-10', 0, ?, 1)",
        (korekta_id, f"FK/2026/{korekta_id}", korekta_id, faktura_id),
    )
    _sprzedaz_z_faktury(conn, date(2026, 9, 12), kwota, korekta_id)
    return faktura


def test_korekta_w_gore_z_tego_miesiaca_nie_podwaja_przychodu(conn: sqlite3.Connection):
    # Faktura 50 000,00 netto i korekta +5 000,00 we wrześniu 2026. Przychód faktury po korekcie to
    # 55 000,00. Korekta nie jest osobną pozycją listy ani drugim źródłem dostępnej kwoty.
    faktura = _korekta_w_tym_miesiacu(conn, 20, 21, "5000")
    korekta = conn.execute("SELECT id FROM kpir_wpis WHERE zrodlo_id = 21").fetchone()[0]
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Prasa",
        kst="8",
        data_przyjecia=date(2026, 9, 15),
        wartosc_poczatkowa=Decimal("40000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

    wpisy = srodki_trwale.wpisy_faktur_do_zbycia(conn)
    assert [(w.id, w.przychod, w.dostepny) for w in wpisy] == [(faktura, Decimal("55000"), Decimal("55000"))]

    # Wpis korekty nie jest do wskazania: jego przychód już jest we wpisie faktury.
    with pytest.raises(srodki_trwale.KpirError) as blad:
        srodki_trwale.zbadz_skladnik(
            conn,
            srodek_id,
            data_zbycia=date(2026, 9, 20),
            przyczyna="S",
            dokument="Faktura FK/2026/21",
            przychod_z_kpir_wpisu_id=korekta,
        )
    assert blad.value.kod == "kpir.zbycie_niemozliwe"

    # Zbycie 50 000,00 z faktury wyłącza 50 000,00 z 55 000,00, zostaje 5 000,00 do wyłączenia.
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 20),
        przyczyna="S",
        dokument="Faktura FV/2026/20",
        przychod=Decimal("50000"),
        przychod_z_kpir_wpisu_id=faktura,
    )
    wpisy = srodki_trwale.wpisy_faktur_do_zbycia(conn)
    assert [(w.id, w.dostepny) for w in wpisy] == [(faktura, Decimal("5000"))]


def test_wylaczenie_zapisane_na_korekcie_pomniejsza_wpis_faktury(conn: sqlite3.Connection):
    # Wyłączenie wpisane wprost na wpisie korekty (sprzed zmiany, gdy korekta była pozycją listy)
    # liczy się przy fakturze: 50 000,00 + 5 000,00 − 5 000,00 wyłączone = 50 000,00 dostępne.
    faktura = _korekta_w_tym_miesiacu(conn, 30, 31, "5000")
    korekta = conn.execute("SELECT id FROM kpir_wpis WHERE zrodlo_id = 31").fetchone()[0]
    conn.execute(
        "INSERT INTO wylaczenie_ze_skladki (rok, miesiac, przychod, koszt, podstawa_prawna, opis, "
        "kpir_wpis_id) VALUES (2026, '2026-09', '5000', '0', 'art. 81 ust. 2zd pkt 3 u.ś.o.z.', "
        "'test', ?)",
        (korekta,),
    )

    wpisy = srodki_trwale.wpisy_faktur_do_zbycia(conn)
    assert [(w.id, w.przychod, w.dostepny) for w in wpisy] == [(faktura, Decimal("55000"), Decimal("50000"))]


# --- likwidacja samochodu i ubezpieczenie dobrowolne (art. 23 ust. 1 pkt 48 ustawy o PIT) ---
#
# Ręcznie: ciężarówka 60 000 zł, KŚT 742 (20 %), rata 60 000 × 20 % / 12 = 1 000,00 zł. Przyjęta 15.07.2026,
# odpisy za 08 i 09.2026 po 1 000,00 zł. Wartość niezamortyzowana 60 000 − 2 000 = 58 000,00 zł.


def _ciezarowka(conn: sqlite3.Connection) -> int:
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Ciężarówka",
        kst="742",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("60000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")
    return srodek_id


def _likwiduj_samochod(conn: sqlite3.Connection, srodek_id: int, ubezpieczony: bool | None):
    return srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 30),
        przyczyna="I",
        dokument="Protokół likwidacji 1/2026",
        powod_innego="likwidacja",
        ubezpieczony_dobrowolnie=ubezpieczony,
    )


def test_likwidacja_samochodu_bez_odpowiedzi_o_ubezpieczeniu_odmawia_bez_zapisu(conn: sqlite3.Connection):
    srodek_id = _ciezarowka(conn)

    with pytest.raises(srodki_trwale.KpirError) as blad:
        _likwiduj_samochod(conn, srodek_id, None)

    assert blad.value.kod == "kpir.zbycie_bez_ubezpieczenia"
    assert "pkt 48" in str(blad.value)
    assert conn.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0] is None


def test_likwidacja_samochodu_nieubezpieczonego_daje_koszt_zero_z_ostrzezeniem(conn: sqlite3.Connection):
    srodek_id = _ciezarowka(conn)

    wynik = _likwiduj_samochod(conn, srodek_id, False)

    assert wynik.wartosc_niezamortyzowana == Decimal("58000.00")
    assert wynik.kpir_wpis_id is None
    assert wynik.wylaczenie_id is None
    assert wynik.koszt_pominiety_powod is not None
    assert "58000.00 zł" in wynik.koszt_pominiety_powod
    assert "pkt 48" in wynik.koszt_pominiety_powod
    zapisana = conn.execute("SELECT ubezpieczony_przy_zbyciu FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()
    assert zapisana[0] == 0


def test_likwidacja_samochodu_ubezpieczonego_ksieguje_koszt_w_kol15(conn: sqlite3.Connection):
    srodek_id = _ciezarowka(conn)

    wynik = _likwiduj_samochod(conn, srodek_id, True)

    assert wynik.koszt_pominiety_powod is None
    kol15 = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)).fetchone()
    assert Decimal(kol15[0]) == Decimal("58000.00")
    zapisana = conn.execute("SELECT ubezpieczony_przy_zbyciu FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()
    assert zapisana[0] == 1


def test_likwidacja_z_przychodem_wylacza_z_podstawy_przychod_a_koszt_zostaje(conn: sqlite3.Connection):
    # Wiertarka 6 000 zł, 20 %: odpis za sierpień 100,00 zł, wartość niezamortyzowana 5 900,00 zł. Złom za 100,00 zł:
    # przychód 100,00 zł wychodzi z podstawy składki, a koszt likwidacji 5 900,00 zł w niej zostaje (kol. 15).
    srodek_id = _wiertarka(conn)

    wynik = srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 8, 30),
        przyczyna="I",
        dokument="Protokół likwidacji LT/2/2026",
        przychod=Decimal("100"),
        powod_innego="likwidacja",
    )

    wylaczenie = conn.execute("SELECT przychod, koszt FROM wylaczenie_ze_skladki WHERE id = ?", (wynik.wylaczenie_id,)).fetchone()
    assert (Decimal(wylaczenie[0]), Decimal(wylaczenie[1])) == (Decimal("100"), Decimal("0"))
    kol15 = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)).fetchone()
    assert Decimal(kol15[0]) == Decimal("5900.00")


def test_storno_odpisu_zbytego_skladnika_jest_odmowa_i_odpis_zostaje(conn: sqlite3.Connection):
    # Wiertarka: odpis za sierpień 100,00 zł, sprzedaż 30.08.2026. Storno sierpnia zmieniłoby koszt zbycia,
    # więc jest odmowa i odpis zostaje w KPiR.
    srodek_id = _wiertarka(conn)
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 8, 30),
        przyczyna="S",
        dokument="FV 1/2026",
        przychod=Decimal("500"),
    )

    with pytest.raises(srodki_trwale.KpirError) as blad:
        srodki_trwale.stornuj_odpis(conn, srodek_id, "2026-08")

    assert blad.value.kod == "kpir.storno_zbytego_skladnika"
    assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek_id,)).fetchone()[0] == 1


def test_zbycie_wskazujace_wpis_bez_przychodu_odmawia_przed_zapisem(conn: sqlite3.Connection):
    """Wpis odpisu z września ma kol. 15 = 100,00 zł i kol. 11 = 0,00 zł, więc nie zapisał przychodu ze sprzedaży.
    Zbycie, które go wskazuje jako źródło przychodu, odmawia kodem `kpir.zbycie_niemozliwe` przed zapisem: wpis zbycia
    z przychodem zero wyszedłby z zawyżoną podstawą składki, a składnik byłby zbyty bez śladu w przychodzie."""
    srodek_id = _skladnik(conn, "Laptop")
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    wpis_wrzesniowy = srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")

    with pytest.raises(srodki_trwale.KpirError) as blad:
        srodki_trwale.zbadz_skladnik(
            conn,
            srodek_id,
            data_zbycia=date(2026, 9, 20),
            przyczyna="S",
            dokument="Umowa sprzedaży",
            przychod=Decimal("0"),
            przychod_z_kpir_wpisu_id=wpis_wrzesniowy,
        )

    assert blad.value.kod == "kpir.zbycie_niemozliwe"
    assert f"Wpis id={wpis_wrzesniowy} nie ma przychodu" in str(blad.value)
    assert conn.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0] is None
