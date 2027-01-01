"""Wynagrodzenie w naturze wpisu KPiR i koszty uzyskania (objaśnienie 22 pkt 2 DU/2025/1299).

Wartości oczekiwane liczę ręcznie z przykładu z objaśnienia 24 (Dz.U. 2025 poz. 1299, s. 12-13):
spis początkowy 58 678,28 + zakup (kol. 12) 289 288,56 + koszty uboczne (kol. 13) 10 320,40
- spis końcowy 46 524,32 + wydatki (kol. 16) 78 328,09 - wynagrodzenia w naturze ujęte w innych
kolumnach 4 826,00 = 385 265,01 zł. Przychód (kol. 11) 455 600,75 zł minus to daje dochód 70 335,74 zł.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import KpirError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.jpk import pkpir
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import widok as kpir_widok
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import deklaracja, skladka_roczna
from eliczydlo.uslugi import os_podatkow
from tests.stare_fikstury import oznacz_podmiot, zasiej_zbieg_tytulow
from tests.test_jpk_pkpir import _zapisz_config_pkpir
from tests.test_jpk_v7m import _KOD_URZEDU_TESTOWY

_ROK = 2026
_MIESIAC_WPISOW = "2026-03"


def _dodaj_wpis(conn: sqlite3.Connection, lp: int, **kwoty: str) -> int:
    """Surowy wpis KPiR z podanymi kolumnami (reszta zostaje zerem). Pola zgodne z
    zapisem `kpir_model`, a kolumny sum są już wyliczone przez wołającego."""
    kolumny = {
        "kol9_wartosc_sprzedanych_towarow": "0",
        "kol10_pozostale_przychody": "0",
        "kol11_razem_przychod": "0",
        "kol12_zakup_towarow": "0",
        "kol13_koszty_uboczne_zakupu": "0",
        "kol14_wynagrodzenia": "0",
        "kol15_pozostale_wydatki": "0",
        "kol16_razem_wydatki": "0",
        "kol18_koszty_br": "0",
    }
    kolumny.update(kwoty)
    cur = conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, "
        + ", ".join(kolumny)
        + ", zrodlo_typ) VALUES (?, ?, ?, ?, ?, "
        + ", ".join("?" for _ in kolumny)
        + ", 'dowod_wewnetrzny')",
        (_ROK, lp, _MIESIAC_WPISOW, "2026-03-15", f"Wpis testowy {lp}", *kolumny.values()),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _rok_jak_w_objasnieniu_24(conn: sqlite3.Connection) -> int:
    """Rok 2026 z liczbami przykładu 24. Zwraca id wpisu z wynagrodzeniem (kol. 14 = 4 826,00).
    Miesiące zostają otwarte: zamknięcie robią testy, które o to pytają."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=_ROK, data_spisu=date(2026, 1, 1), wartosc=Decimal("58678.28")
    )
    # Lp 1 zajmuje remanent początkowy zapisany wyżej.
    _dodaj_wpis(conn, 2, kol9_wartosc_sprzedanych_towarow="455600.75", kol11_razem_przychod="455600.75")
    _dodaj_wpis(conn, 3, kol12_zakup_towarow="289288.56")
    _dodaj_wpis(conn, 4, kol13_koszty_uboczne_zakupu="10320.40")
    wynagrodzenie = _dodaj_wpis(
        conn, 5, kol14_wynagrodzenia="4826.00", kol16_razem_wydatki="4826.00"
    )
    _dodaj_wpis(conn, 6, kol15_pozostale_wydatki="73502.09", kol16_razem_wydatki="73502.09")
    return wynagrodzenie


def _zamknij_miesiace(conn: sqlite3.Connection, do_miesiaca: int) -> None:
    for miesiac_nr in range(1, do_miesiaca + 1):
        zamkniecie.zamknij_miesiac(conn, f"{_ROK}-{miesiac_nr:02d}")


def _zamknij_rok(conn: sqlite3.Connection) -> None:
    _zamknij_miesiace(conn, 12)
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=_ROK, data_spisu=date(2026, 12, 31), wartosc=Decimal("46524.32")
    )


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path):
    return core_config.wczytaj(sciezka_config=_zapisz_config_pkpir(tmp_path))


def test_p3_i_dochod_jak_w_objasnieniu_24(conn: sqlite3.Connection, cfg):
    """Najważniejsza liczba: P_3 i P_4 z przykładu 24 po wpisaniu natury na wpisie wynagrodzenia."""
    wynagrodzenie = _rok_jak_w_objasnieniu_24(conn)
    kpir_model.ustaw_wynagrodzenie_natura(conn, wynagrodzenie, Decimal("4826.00"))
    _zamknij_rok(conn)

    dane = pkpir.zbierz(conn, cfg, _ROK)

    assert dane.koszty_razem == Decimal("385265.01")
    assert dane.dochod == Decimal("70335.74")
    xml = pkpir.buduj_xml(
        dane,
        data_wytworzenia=datetime(2027, 4, 20, 8, 0, 0, tzinfo=timezone.utc),
        
        nip="1122003017",
        imie="Jan",
        nazwisko="Kowalski",
        data_urodzenia=date(1990, 1, 1),
        email="test@example.com",
        kod_urzedu=_KOD_URZEDU_TESTOWY,
    )
    assert b"<P_3>385265.01</P_3>" in xml
    assert b"<P_4>70335.74</P_4>" in xml


def test_bez_natury_p3_to_suma_kosztow_pomniejszona_o_spisy(conn: sqlite3.Connection, cfg):
    """Ten sam rok bez wpisu natury: P_3 rośnie o 4 826,00, bo wynagrodzenie wchodzi do kol. 16."""
    _rok_jak_w_objasnieniu_24(conn)
    _zamknij_rok(conn)

    dane = pkpir.zbierz(conn, cfg, _ROK)

    assert dane.koszty_razem == Decimal("390091.01")
    assert dane.dochod == Decimal("65509.74")


def test_natura_wieksza_niz_kol14_odmawia(conn: sqlite3.Connection):
    wynagrodzenie = _rok_jak_w_objasnieniu_24(conn)
    with pytest.raises(KpirError) as wyjatek:
        kpir_model.ustaw_wynagrodzenie_natura(conn, wynagrodzenie, Decimal("4826.01"))
    assert wyjatek.value.kod == "kpir.natura_ponad_wynagrodzenie"


def test_natura_ujemna_odmawia(conn: sqlite3.Connection):
    wynagrodzenie = _rok_jak_w_objasnieniu_24(conn)
    with pytest.raises(KpirError) as wyjatek:
        kpir_model.ustaw_wynagrodzenie_natura(conn, wynagrodzenie, Decimal("-1"))
    assert wyjatek.value.kod == "kpir.natura_kwota"


def test_natura_zero_usuwa_wpis_i_zostawia_slad_w_dzienniku(conn: sqlite3.Connection):
    """Pomyłkowe 3 000 zł w naturze da się cofnąć: zero zdejmuje wiersz, a dziennik pokazuje
    kwotę przed i po (po = null)."""
    wynagrodzenie = _rok_jak_w_objasnieniu_24(conn)
    kpir_model.ustaw_wynagrodzenie_natura(conn, wynagrodzenie, Decimal("4826.00"))
    assert conn.execute("SELECT COUNT(*) FROM wynagrodzenie_natura").fetchone()[0] == 1

    kpir_model.ustaw_wynagrodzenie_natura(conn, wynagrodzenie, Decimal("0"))

    assert conn.execute("SELECT COUNT(*) FROM wynagrodzenie_natura").fetchone()[0] == 0
    dane_przed, dane_po = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'ustawienie_wynagrodzenia_natury' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert json.loads(dane_przed)["wynagrodzenie_natura"] == "4826.00"
    assert json.loads(dane_po)["wynagrodzenie_natura"] is None


def test_natura_na_wpisie_bez_wynagrodzenia_odmawia(conn: sqlite3.Connection):
    _rok_jak_w_objasnieniu_24(conn)
    wpis_zakupu = conn.execute(
        "SELECT id FROM kpir_wpis WHERE kol12_zakup_towarow = '289288.56'"
    ).fetchone()[0]
    with pytest.raises(KpirError) as wyjatek:
        kpir_model.ustaw_wynagrodzenie_natura(conn, wpis_zakupu, Decimal("10.00"))
    assert wyjatek.value.kod == "kpir.natura_bez_wynagrodzenia"


def test_natura_w_zamknietym_miesiacu_odmawia(conn: sqlite3.Connection):
    wynagrodzenie = _rok_jak_w_objasnieniu_24(conn)
    zamkniecie.zamknij_miesiac(conn, f"{_ROK}-03")
    with pytest.raises(KpirError) as wyjatek:
        kpir_model.ustaw_wynagrodzenie_natura(conn, wynagrodzenie, Decimal("100.00"))
    assert wyjatek.value.kod == "kpir.miesiac_zamkniety"


def test_natura_zmienia_pieczec_roku(conn: sqlite3.Connection):
    """Kwota natury zmienia koszty roku, więc pieczęć musi to widzieć."""
    wynagrodzenie = _rok_jak_w_objasnieniu_24(conn)
    przed = zamkniecie_roku.hash_tresci_roku(conn, _ROK)
    kpir_model.ustaw_wynagrodzenie_natura(conn, wynagrodzenie, Decimal("4826.00"))
    po = zamkniecie_roku.hash_tresci_roku(conn, _ROK)
    assert przed != po


def test_generuj_odmawia_gdy_grudzien_otwarty(conn: sqlite3.Connection, cfg):
    _rok_jak_w_objasnieniu_24(conn)
    _zamknij_miesiace(conn, 11)
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=_ROK, data_spisu=date(2026, 12, 31), wartosc=Decimal("46524.32")
    )
    with pytest.raises(KpirError) as wyjatek:
        pkpir.generuj(conn, cfg, _ROK)
    assert wyjatek.value.kod == "kpir.rok_niekompletny"


def test_koszty_bez_natury_w_kol14_w_zaliczce_i_w_widoku_ksiegi(conn: sqlite3.Connection):
    """Wynagrodzenie w naturze 4 826,00 zł jest w kol. 16, a jego koszt już w kol. 12 albo 13, więc
    koszt do dochodu marca liczy się bez tej kwoty: 289 288,56 + 10 320,40 + 73 502,09 = 373 111,05 zł.
    Zaliczka (`deklaracja`) i narastające koszty widoku księgi muszą dać tę samą kwotę. Bez odjęcia
    natury wychodzi 377 937,05 zł (dodane 4 826,00 zł)."""
    wynagrodzenie = _rok_jak_w_objasnieniu_24(conn)
    kpir_model.ustaw_wynagrodzenie_natura(conn, wynagrodzenie, Decimal("4826.00"))

    assert deklaracja._suma_kosztow_miesiaca(conn, "2026-03") == Decimal("373111.05")
    assert kpir_widok.wiersze_roku(conn, _ROK)[-1].koszty_narastajaco == Decimal("373111.05")


def test_cli_kpir_natura_zapisuje_i_odmawia(tmp_path: Path, capsys):
    sciezka_config = _zapisz_config_pkpir(tmp_path)
    polaczenie = db.polacz(tmp_path / "dane" / "eliczydlo.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    wynagrodzenie = _rok_jak_w_objasnieniu_24(polaczenie)
    polaczenie.close()

    assert main(
        ["--config", str(sciezka_config), "kpir", "natura", "--wpis", str(wynagrodzenie), "--kwota", "4826,00"]
    ) == 0
    assert "zapisane" in capsys.readouterr().out

    assert main(
        ["--config", str(sciezka_config), "kpir", "natura", "--wpis", str(wynagrodzenie), "--kwota", "5000,00"]
    ) == 1
    assert "BŁĄD" in capsys.readouterr().out

    polaczenie = db.polacz(tmp_path / "dane" / "eliczydlo.db")
    try:
        kwota = polaczenie.execute(
            "SELECT kwota FROM wynagrodzenie_natura WHERE kpir_wpis_id = ?", (wynagrodzenie,)
        ).fetchone()[0]
    finally:
        polaczenie.close()
    assert kwota == "4826.00"

    assert main(
        ["--config", str(sciezka_config), "kpir", "natura", "--wpis", str(wynagrodzenie), "--kwota", "0"]
    ) == 0
    assert "usunięte" in capsys.readouterr().out
    polaczenie = db.polacz(tmp_path / "dane" / "eliczydlo.db")
    try:
        zostalo = polaczenie.execute("SELECT COUNT(*) FROM wynagrodzenie_natura").fetchone()[0]
    finally:
        polaczenie.close()
    assert zostalo == 0

def test_pieczec_miesiaca_odejmuje_nature(conn: sqlite3.Connection):
    """Koszty w sumie kontrolnej miesiaca to koszty do dochodu: kol. 12 + 13 + 16 minus natura.
    Marzec: 289288,56 + 10320,40 + (kol. 16 wpisu 14: 4826,00 - natura 4826,00 = 0,00) + 73502,09 = 373111,05.
    Przychod (kol. 11) 455600,75. Bez odjecia natury koszty to 377937,05."""
    wynagrodzenie = _rok_jak_w_objasnieniu_24(conn)
    kpir_model.ustaw_wynagrodzenie_natura(conn, wynagrodzenie, Decimal("4826.00"))
    zamkniecie.zamknij_miesiac(conn, f"{_ROK}-03")
    (suma,) = conn.execute(
        "SELECT suma_kontrolna_kpir FROM zamkniecie_miesiaca WHERE okres = ?", (f"{_ROK}-03",)
    ).fetchone()
    assert suma == "przychod=455600.75;koszty=373111.05"


def test_sumy_miesiaca_dla_podatkow_odejmuja_nature(conn: sqlite3.Connection):
    """Składka roczna i pit czytają `_sumy_miesiaca`: ten sam koszt miesiąca co pieczęć, 373111,05."""
    wynagrodzenie = _rok_jak_w_objasnieniu_24(conn)
    kpir_model.ustaw_wynagrodzenie_natura(conn, wynagrodzenie, Decimal("4826.00"))
    assert os_podatkow._sumy_miesiaca(conn, f"{_ROK}-03") == (
        Decimal("455600.75"),
        Decimal("373111.05"),
    )


def test_koszt_wpisu_w_zawieszeniu_odejmuje_nature(conn: sqlite3.Connection):
    """Okres zawieszenia z odpowiedzią „nie” wyłącza z podstawy przychód i koszt wpisu. Wpis z marca:
    przychod 2000,00; koszt = kol. 12 500,00 + kol. 13 0,00 + kol. 16 1500,00 - natura 400,00 = 1600,00.
    Bez odjęcia natury koszt to 2000,00."""
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa, przychody_kasowe) "
        "VALUES ('2026-03-01', '2026-03-31', 'wniosek testowy', 0)"
    )
    wpis = _dodaj_wpis(
        conn,
        2,
        kol11_razem_przychod="2000.00",
        kol12_zakup_towarow="500.00",
        kol14_wynagrodzenia="1500.00",
        kol16_razem_wydatki="1500.00",
    )
    kpir_model.ustaw_wynagrodzenie_natura(conn, wpis, Decimal("400.00"))
    assert skladka_roczna._przychod_i_koszt_zawieszony(conn, _ROK) == (
        Decimal("2000.00"),
        Decimal("1600.00"),
    )
