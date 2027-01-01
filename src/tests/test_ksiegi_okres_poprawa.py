"""Poprawa okresu obrotowego: przyleganie do sąsiadów, pola roku obrotowego i początek spółki.

Daty oczekiwane liczę z przepisów, nie z kodu: art. 3 ust. 1 pkt 9 UoR (rok obrotowy to pełne miesiące, okres
ponad 12 miesięcy tylko jako pierwszy po zmianie roku albo pierwszy okres spółki powstałej w drugiej połowie roku),
art. 8 ust. 3 CIT (najwyżej 23 miesiące).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.ksiegi import model
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy


def _spolka(tmp_path: Path, data_rozpoczecia: date) -> tuple[Path, sqlite3.Connection]:
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=data_rozpoczecia,
        forma_prawna="sp_zoo",
    )
    return wynik.plik_config, db.polacz(wynik.sciezka_bazy)


def _liczba_poprawek(conn: sqlite3.Connection) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'poprawa_okresu_obrotowego'"
    ).fetchone()[0]


def _okres(conn: sqlite3.Connection, okres_id: int) -> tuple[str, date, date, bool]:
    okres = model.okres_po_id(conn, okres_id)
    return okres.nazwa, okres.data_od, okres.data_do, okres.pierwszy_po_zmianie_roku


def test_przeniesienie_okresu_2027_na_2024_obok_2026_odmawia_bez_zapisu(tmp_path: Path):
    _, conn = _spolka(tmp_path, date(2026, 1, 1))
    okres_2026 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okresy"), nazwa="2026",
        data_od=date(2026, 1, 1), data_do=date(2026, 12, 31),
    )
    okres_2027 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okresy"), nazwa="2027",
        data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
    )
    poprawek_przed = _liczba_poprawek(conn)
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.popraw_okres_obrotowy(
            conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_2027,
            nazwa="2024", data_od=date(2024, 1, 1), data_do=date(2024, 12, 31),
        )
    # Sąsiad 2026 zaczyna się 1.01.2026, a nowy koniec 31.12.2024 zostawiłby cały 2025 rok bez okresu.
    assert blad.value.kod == "ksiegi.okres_dziura"
    assert "2026-01-01" in str(blad.value)
    assert _okres(conn, okres_2027) == ("2027", date(2027, 1, 1), date(2027, 12, 31), False)
    assert _liczba_poprawek(conn) == poprawek_przed
    assert _okres(conn, okres_2026) == ("2026", date(2026, 1, 1), date(2026, 12, 31), False)


def test_zmiana_samej_nazwy_przy_istniejacej_dziurze_przechodzi(tmp_path: Path):
    """2026 i 2028 zostawiają 2027 bez okresu. Poprawa samej nazwy tej dziury nie powiększa, więc przechodzi.
    Usługa takiego okresu już nie założy, więc dziurę ze starszej bazy zakłada model."""
    _, conn = _spolka(tmp_path, date(2026, 1, 1))
    kontekst = kontekst_testowy("okresy")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31),
    )
    okres_2028 = model.otworz_okres(
        conn, nazwa="2028", data_od=date(2028, 1, 1), data_do=date(2028, 12, 31),
    )
    uslugi_ksiegi.popraw_okres_obrotowy(
        conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_2028,
        nazwa="2028 po korekcie", data_od=date(2028, 1, 1), data_do=date(2028, 12, 31),
    )
    assert _okres(conn, okres_2028) == ("2028 po korekcie", date(2028, 1, 1), date(2028, 12, 31), False)


def test_zdjecie_blednej_flagi_razem_z_koncem_zapisuje_stan_w_dzienniku(tmp_path: Path):
    _, conn = _spolka(tmp_path, date(2027, 1, 1))
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="2027-2028",
        data_od=date(2027, 1, 1), data_do=date(2028, 6, 30),
        podstawa="zmiana roku obrotowego (test)", pierwszy_po_zmianie_roku=True,
    )
    uslugi_ksiegi.popraw_okres_obrotowy(
        conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
        nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
        pierwszy_po_zmianie_roku=False,
    )
    assert _okres(conn, okres_id) == ("2027", date(2027, 1, 1), date(2027, 12, 31), False)
    (dane_przed, dane_po) = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'poprawa_okresu_obrotowego'"
    ).fetchone()
    assert '"pierwszy_po_zmianie_roku": true' in dane_przed
    assert '"data_do": "2028-06-30"' in dane_przed
    assert '"pierwszy_po_zmianie_roku": false' in dane_po
    assert '"data_do": "2027-12-31"' in dane_po


def test_poprawa_bez_wyboru_pol_roku_obrotowego_zostawia_zapisane(tmp_path: Path):
    _, conn = _spolka(tmp_path, date(2027, 1, 1))
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="2027-2028",
        data_od=date(2027, 1, 1), data_do=date(2028, 6, 30),
        podstawa="zmiana roku obrotowego (test)", pierwszy_po_zmianie_roku=True,
        poczatek_roku_obrotowego=date(2027, 1, 1),
    )
    uslugi_ksiegi.popraw_okres_obrotowy(
        conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
        nazwa="2027-2028 po korekcie", data_od=date(2027, 1, 1), data_do=date(2028, 6, 30),
        # Okres ponad 12 miesięcy wymaga podstawy także przy poprawie; flagi i początku roku nie podaję.
        podstawa="zmiana roku obrotowego (test)",
    )
    assert _okres(conn, okres_id) == ("2027-2028 po korekcie", date(2027, 1, 1), date(2028, 6, 30), True)
    assert model.okres_po_id(conn, okres_id).poczatek_roku_obrotowego == date(2027, 1, 1)


def test_poczatek_roku_obrotowego_ustawia_sie_i_zdejmuje(tmp_path: Path):
    _, conn = _spolka(tmp_path, date(2027, 7, 1))
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="2027/2028",
        data_od=date(2027, 7, 1), data_do=date(2028, 6, 30),
    )
    uslugi_ksiegi.popraw_okres_obrotowy(
        conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
        nazwa="2027/2028", data_od=date(2027, 7, 1), data_do=date(2028, 6, 30),
        poczatek_roku_obrotowego=date(2027, 7, 1),
    )
    assert model.okres_po_id(conn, okres_id).poczatek_roku_obrotowego == date(2027, 7, 1)
    uslugi_ksiegi.popraw_okres_obrotowy(
        conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
        nazwa="2027/2028", data_od=date(2027, 7, 1), data_do=date(2028, 6, 30),
        bez_poczatku_roku_obrotowego=True,
    )
    assert model.okres_po_id(conn, okres_id).poczatek_roku_obrotowego is None
    wpisy = [
        w for w in core_dziennik.wpisy_encji(conn, encja="okres_obrotowy", encja_id=okres_id)
        if w["operacja"] == "poprawa_okresu_obrotowego"
    ]
    assert '"poczatek_roku_obrotowego": "2027-07-01"' in wpisy[0]["dane_po"]
    assert '"poczatek_roku_obrotowego": null' in wpisy[1]["dane_po"]


def test_poczatek_i_wyczyszczenie_naraz_odmawia(tmp_path: Path):
    _, conn = _spolka(tmp_path, date(2027, 7, 1))
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="2027/2028",
        data_od=date(2027, 7, 1), data_do=date(2028, 6, 30),
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.popraw_okres_obrotowy(
            conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
            nazwa="2027/2028", data_od=date(2027, 7, 1), data_do=date(2028, 6, 30),
            poczatek_roku_obrotowego=date(2027, 7, 1), bez_poczatku_roku_obrotowego=True,
        )
    assert blad.value.kod == "ksiegi.okres_poczatek_sprzeczny"


def test_okres_zakonczony_przez_likwidacje_poprawia_sie_bez_zmiany_konca(tmp_path: Path):
    _, conn = _spolka(tmp_path, date(2027, 1, 1))
    okres_id = model.otworz_okres(
        conn, nazwa="2027 do likwidacji", data_od=date(2027, 1, 1), data_do=date(2027, 6, 15),
        zamkniecie_znane=True,
    )
    uslugi_ksiegi.popraw_okres_obrotowy(
        conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
        nazwa="2027 do likwidacji (poprawiony)", data_od=date(2027, 1, 1), data_do=date(2027, 6, 15),
    )
    assert _okres(conn, okres_id) == ("2027 do likwidacji (poprawiony)", date(2027, 1, 1), date(2027, 6, 15), False)
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.popraw_okres_obrotowy(
            conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
            nazwa="2027 do likwidacji (poprawiony)", data_od=date(2027, 1, 1), data_do=date(2027, 6, 20),
        )
    assert blad.value.kod == "ksiegi.okres_koniec_nie_na_koncu_miesiaca"


def test_pierwszy_okres_ponad_12_miesiecy_odmawia_gdy_spolka_powstala_wczesniej(tmp_path: Path):
    """Spółka z 2020 r.: pierwszy okres 1.07.2026–31.12.2027 bez flagi zmiany roku nie łączy się z następnym rokiem."""
    plik_config, conn = _spolka(tmp_path, date(2020, 3, 1))
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst_testowy("okres"), nazwa="pierwszy",
            data_od=date(2026, 7, 1), data_do=date(2027, 12, 31),
            podstawa="pierwszy okres spółki od 1.07.2026", cfg=cfg,
        )
    assert blad.value.kod == "ksiegi.okres_dlugi_spolka_wczesniej"
    assert "2020-03-01" in str(blad.value)
    assert model.okresy(conn) == []


def test_pierwszy_okres_ponad_12_miesiecy_przechodzi_gdy_spolka_powstala_w_drugiej_polowie(tmp_path: Path):
    plik_config, conn = _spolka(tmp_path, date(2026, 7, 1))
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="pierwszy",
        data_od=date(2026, 7, 1), data_do=date(2027, 12, 31),
        podstawa="pierwszy okres spółki od 1.07.2026", cfg=cfg,
    )
    assert _okres(conn, okres_id) == ("pierwszy", date(2026, 7, 1), date(2027, 12, 31), False)


def test_cli_zdejmuje_bledna_flage_razem_z_koncem(tmp_path: Path):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="2027-2028",
        data_od=date(2027, 1, 1), data_do=date(2028, 6, 30),
        podstawa="zmiana roku obrotowego (test)", pierwszy_po_zmianie_roku=True,
    )
    conn.close()
    kod = main([
        "--config", str(wynik.plik_config), "ksiegi", "okres", "popraw", str(okres_id),
        "--nazwa", "2027", "--od", "2027-01-01", "--do", "2027-12-31", "--bez-pierwszego-po-zmianie-roku",
    ])
    assert kod == 0
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        assert _okres(conn, okres_id) == ("2027", date(2027, 1, 1), date(2027, 12, 31), False)
    finally:
        conn.close()


def test_poprawa_do_polowy_miesiaca_bez_podstawy_odmawia_bez_zapisu(tmp_path: Path):
    _, conn = _spolka(tmp_path, date(2027, 1, 1))
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="2027",
        data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
    )
    poprawek_przed = _liczba_poprawek(conn)
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.popraw_okres_obrotowy(
            conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
            nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 6, 14),
        )
    assert blad.value.kod == "ksiegi.okres_koniec_nie_na_koncu_miesiaca"
    assert _okres(conn, okres_id) == ("2027", date(2027, 1, 1), date(2027, 12, 31), False)
    assert model.okres_po_id(conn, okres_id).podstawa_zamkniecia is None
    assert _liczba_poprawek(conn) == poprawek_przed


def test_poprawa_z_podstawa_zapisuje_ja_w_dzienniku_zostaje_przy_zmianie_dnia_i_zdejmuje_ja(tmp_path: Path):
    _, conn = _spolka(tmp_path, date(2027, 1, 1))
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="2027",
        data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
    )
    uslugi_ksiegi.popraw_okres_obrotowy(
        conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
        nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 6, 14),
        podstawa_zamkniecia="przeksztalcenie",
    )
    assert _okres(conn, okres_id) == ("2027", date(2027, 1, 1), date(2027, 6, 14), False)
    assert model.okres_po_id(conn, okres_id).podstawa_zamkniecia == "przeksztalcenie"
    wpisy = [
        w for w in core_dziennik.wpisy_encji(conn, encja="okres_obrotowy", encja_id=okres_id)
        if w["operacja"] == "poprawa_okresu_obrotowego"
    ]
    assert '"podstawa_zamkniecia": null' in wpisy[0]["dane_przed"]
    assert '"podstawa_zamkniecia": "przeksztalcenie"' in wpisy[0]["dane_po"]

    # Zdjęcie podstawy przy końcu 14.06 odmawia, mimo że koniec zostaje ten sam: bez przyczyny koniec w połowie
    # miesiąca nie przechodzi, a ulgę zachowania końca dostaje tylko okres z likwidacji.
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.popraw_okres_obrotowy(
            conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
            nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 6, 14), bez_podstawy_zamkniecia=True,
        )
    assert blad.value.kod == "ksiegi.okres_koniec_nie_na_koncu_miesiaca"
    assert model.okres_po_id(conn, okres_id).podstawa_zamkniecia == "przeksztalcenie"

    # Poprawa bez wyboru podstawy zostawia ją, a zmiana końca na ostatni dzień miesiąca jej nie wymaga.
    uslugi_ksiegi.popraw_okres_obrotowy(
        conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
        nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 6, 30),
    )
    assert model.okres_po_id(conn, okres_id).podstawa_zamkniecia == "przeksztalcenie"
    uslugi_ksiegi.popraw_okres_obrotowy(
        conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
        nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31), bez_podstawy_zamkniecia=True,
    )
    assert model.okres_po_id(conn, okres_id).podstawa_zamkniecia is None


def test_poprawa_podstawy_i_jej_zdjecie_naraz_odmawia(tmp_path: Path):
    _, conn = _spolka(tmp_path, date(2027, 1, 1))
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="2027",
        data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.popraw_okres_obrotowy(
            conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
            nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 6, 14),
            podstawa_zamkniecia="przeksztalcenie", bez_podstawy_zamkniecia=True,
        )
    assert blad.value.kod == "ksiegi.okres_podstawa_sprzeczna"
    assert model.okres_po_id(conn, okres_id).podstawa_zamkniecia is None


def test_pierwszy_okres_bez_zmiany_roku_w_drugiej_polowie_z_podstawa_mozna_skrocic(tmp_path: Path):
    """Przekształcenie 15.12.2027 skraca pierwszy okres spółki z 1.07.2026. W poprawie to samo co przy zakładaniu:
    bez podstawy odmawia, z podstawą przechodzi, a dziennik niesie obie wartości."""
    _, conn = _spolka(tmp_path, date(2026, 7, 1))
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="pierwszy",
        data_od=date(2026, 7, 1), data_do=date(2027, 12, 31),
        podstawa="pierwszy okres spółki od 1.07.2026",
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.popraw_okres_obrotowy(
            conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
            nazwa="pierwszy", data_od=date(2026, 7, 1), data_do=date(2027, 12, 15),
            podstawa="pierwszy okres spółki od 1.07.2026",
        )
    assert blad.value.kod == "ksiegi.okres_dlugi_nie_pierwszy_od_polowy_roku"
    uslugi_ksiegi.popraw_okres_obrotowy(
        conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_id,
        nazwa="pierwszy", data_od=date(2026, 7, 1), data_do=date(2027, 12, 15),
        podstawa="pierwszy okres spółki od 1.07.2026", podstawa_zamkniecia="przeksztalcenie",
    )
    assert _okres(conn, okres_id) == ("pierwszy", date(2026, 7, 1), date(2027, 12, 15), False)
    assert model.okres_po_id(conn, okres_id).podstawa_zamkniecia == "przeksztalcenie"


def test_cli_zaklada_okres_z_podstawa_zamkniecia_i_zdejmuje_ja_przy_poprawie(tmp_path: Path):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_zoo",
    )
    kod = main([
        "--config", str(wynik.plik_config), "ksiegi", "okres", "otworz",
        "--nazwa", "2027 do przekształcenia", "--od", "2027-01-01", "--do", "2027-06-14",
        "--podstawa-zamkniecia", "przeksztalcenie",
    ])
    assert kod == 0
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        okres = model.okres_dla_daty(conn, date(2027, 3, 1))
        assert okres.podstawa_zamkniecia == "przeksztalcenie"
        okres_id = okres.id
    finally:
        conn.close()
    kod = main([
        "--config", str(wynik.plik_config), "ksiegi", "okres", "popraw", str(okres_id),
        "--nazwa", "2027 do przekształcenia", "--od", "2027-01-01", "--do", "2027-06-14",
        "--bez-podstawy-zamkniecia",
    ])
    assert kod == 1
    kod = main([
        "--config", str(wynik.plik_config), "ksiegi", "okres", "popraw", str(okres_id),
        "--nazwa", "2027", "--od", "2027-01-01", "--do", "2027-12-31", "--bez-podstawy-zamkniecia",
    ])
    assert kod == 0
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        assert model.okres_po_id(conn, okres_id).podstawa_zamkniecia is None
    finally:
        conn.close()


def test_cli_popraw_okres_ze_zla_data_to_blad_bez_sladu_stosu(tmp_path: Path, capsys):
    """`--do 2027-06-31` nie jest datą: komenda wypisuje BŁĄD i kończy się kodem 1. Zły zapis daty nie może
    dojść do `date.fromisoformat` w środku wywołania usługi, bo `main` łapie tylko błędy programu."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_zoo",
    )
    kod = main([
        "--config", str(wynik.plik_config), "ksiegi", "okres", "popraw", "1",
        "--nazwa", "2027", "--od", "2027-01-01", "--do", "2027-06-31",
    ])
    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD: ") and "--do" in wyjscie


def test_cli_odrzuca_podstawe_spoza_listy(tmp_path: Path):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_zoo",
    )
    with pytest.raises(SystemExit):
        main([
            "--config", str(wynik.plik_config), "ksiegi", "okres", "otworz",
            "--nazwa", "2027", "--od", "2027-01-01", "--do", "2027-06-14",
            "--podstawa-zamkniecia", "fuzja_z_wiatrem",
        ])
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        assert model.okresy(conn) == []
    finally:
        conn.close()


def test_przeniesienie_pustego_okresu_poza_sasiadow_odmawia_bez_zapisu(tmp_path: Path):
    """Okresy 2025, 2026 (pusty), 2027. Sąsiedzi 2026 to 2025 i 2027, więc nowe granice muszą leżeć między nimi,
    czyli od 1.01.2026 do 31.12.2026. Przeniesienie 2026 na 2028 albo na 2024 zostawiłoby rok 2026 bez okresu: odmowa
    przed zapisem i bez wpisu w dzienniku. Liczę ręcznie: 2028 leży za 2027, 2024 przed 2025."""
    _, conn = _spolka(tmp_path, date(2025, 1, 1))
    kontekst = kontekst_testowy("okresy")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2025", data_od=date(2025, 1, 1), data_do=date(2025, 12, 31),
    )
    okres_2026 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31),
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
    )
    poprawek_przed = _liczba_poprawek(conn)
    for rok in (2028, 2024):
        with pytest.raises(KsiegiError) as blad:
            uslugi_ksiegi.popraw_okres_obrotowy(
                conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_2026,
                nazwa=str(rok), data_od=date(rok, 1, 1), data_do=date(rok, 12, 31),
            )
        assert blad.value.kod == "ksiegi.okres_dziura"
        assert "od 2026-01-01 do 2026-12-31" in str(blad.value)
        assert _okres(conn, okres_2026) == ("2026", date(2026, 1, 1), date(2026, 12, 31), False)
    assert _liczba_poprawek(conn) == poprawek_przed
    conn.close()


def test_przeniesienie_ostatniego_okresu_za_luke_odmawia_bez_zapisu(tmp_path: Path):
    """Okres skrajny: 2026 jest ostatni, przed nim 2025, za nim nikogo. Przeniesienie 2026 na 2028 zostawia 2026 i 2027
    bez okresu. Bez sąsiada z tamtej strony działa przyleganie do nowego położenia, które tu odmawia."""
    _, conn = _spolka(tmp_path, date(2025, 1, 1))
    kontekst = kontekst_testowy("okresy")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2025", data_od=date(2025, 1, 1), data_do=date(2025, 12, 31),
    )
    okres_2026 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31),
    )
    poprawek_przed = _liczba_poprawek(conn)
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.popraw_okres_obrotowy(
            conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_2026,
            nazwa="2028", data_od=date(2028, 1, 1), data_do=date(2028, 12, 31),
        )
    assert blad.value.kod == "ksiegi.okres_dziura"
    assert "2026-01-01–2027-12-31" in str(blad.value)
    assert _okres(conn, okres_2026) == ("2026", date(2026, 1, 1), date(2026, 12, 31), False)
    assert _liczba_poprawek(conn) == poprawek_przed
    conn.close()


def test_przeniesienie_pierwszego_okresu_za_nastepny_odmawia_bez_zapisu(tmp_path: Path):
    """Okres skrajny z drugiej strony: 2025 jest pierwszy, za nim 2026. Przeniesienie 2025 na 2024 zostawia rok 2025
    między 2024 a 2026 bez okresu, więc odmawia."""
    _, conn = _spolka(tmp_path, date(2025, 1, 1))
    kontekst = kontekst_testowy("okresy")
    okres_2025 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2025", data_od=date(2025, 1, 1), data_do=date(2025, 12, 31),
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31),
    )
    poprawek_przed = _liczba_poprawek(conn)
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.popraw_okres_obrotowy(
            conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_2025,
            nazwa="2024", data_od=date(2024, 1, 1), data_do=date(2024, 12, 31),
        )
    assert blad.value.kod == "ksiegi.okres_dziura"
    assert _okres(conn, okres_2025) == ("2025", date(2025, 1, 1), date(2025, 12, 31), False)
    assert _liczba_poprawek(conn) == poprawek_przed
    conn.close()


def test_status_roku_poprzedniego_zostaje_przy_poprawie_a_przy_usunieciu_znika_ze_sladem(tmp_path: Path):
    """Status roku poprzedniego (`ksiegi status-roku`) opisuje rok przed okresem i nie ma polecenia, które go usuwa,
    więc nie może zamykać drogi do poprawy ani usunięcia okresu. Usunięcie zapisuje go w dzienniku."""
    _, conn = _spolka(tmp_path, date(2025, 3, 1))
    kontekst = kontekst_testowy("okresy")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31),
    )
    okres_2027 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
    )
    uslugi_ksiegi.ustaw_status_roku_poprzedniego(
        conn, kontekst=kontekst_testowy("status"), okres_id=okres_2027,
        kategoria="mikro", osoba="Anna Testowa", dzien=date(2027, 1, 15),
    )

    uslugi_ksiegi.popraw_okres_obrotowy(
        conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres_2027,
        nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 11, 30),
    )
    assert _okres(conn, okres_2027) == ("2027", date(2027, 1, 1), date(2027, 11, 30), False)
    assert conn.execute("SELECT kategoria FROM status_poprzedniego_roku").fetchone()[0] == "mikro"

    uslugi_ksiegi.usun_okres_obrotowy(conn, kontekst=kontekst_testowy("usunięcie"), okres_id=okres_2027)
    assert conn.execute("SELECT COUNT(*) FROM status_poprzedniego_roku").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM okres_obrotowy WHERE id = ?", (okres_2027,)).fetchone()[0] == 0
    (slad,) = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'usuniecie_okresu_obrotowego'"
    ).fetchone()
    assert "Anna Testowa" in slad and "mikro" in slad
    conn.close()
