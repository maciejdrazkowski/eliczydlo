"""Uzasadnienie korekty z wiersza poleceń: `podatki pit36l-xml --korekta`,
`jpk v7m --okres` i `jpk v7k --okres` (art. 81 § 2b Ordynacji podatkowej).

Odmowa bez uzasadnienia przy nadpłacie ponad próg z rejestru daje kod 1 i nie
zostawia pliku ani wiersza w bazie. Z uzasadnieniem plik korekty powstaje obok
pierwotnego, a wiersz `uzasadnienie_korekty` niesie tekst po przycięciu spacji.

Nadwyżka naliczonego (P_53) nie jest nadpłatą: zakup 50 000,00 zł netto z VAT 11 500,00 zł
i brak sprzedaży daje P_53 równe 11 500 zł przy P_51 0 zł.
Nadpłatę z korekty liczy P_51 złożonego pliku minus P_51 korekty. Bez pliku wysłanego przez program jest
nieznana, a z plikiem o znanym P_51 próg 10 000 zł pilnują testy `_wysylka_z_p51`. W PIT-36L nadpłatę ustawia
`pit36l_roczny.wylicz`
w teście odmowy, bo rok z zaliczkami nie daje się ułożyć do nadpłaty ponad próg
bez zmiany wszystkich pozycji zeznania."""

from __future__ import annotations

import dataclasses
import hashlib
import sqlite3
from decimal import Decimal
from pathlib import Path

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.podatki import pit36l_roczny
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_pit36l_xml import _config, _zbuduj_rok_2026
from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu


def _konfiguracja(tmp_path: Path) -> tuple[Path, core_config.Konfiguracja]:
    plik = _config(tmp_path)
    return plik, core_config.wczytaj(sciezka_config=plik)


def _baza(cfg: core_config.Konfiguracja) -> sqlite3.Connection:
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    # Program zapisuje właściciela przy pierwszym otwarciu; usługi odmawiają bazy bez niego.
    oznacz_podmiot(conn, nip=cfg.firma_nip)
    return conn


def _uzasadnienia(cfg: core_config.Konfiguracja) -> list[tuple[object, ...]]:
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        return [
            tuple(w)
            for w in conn.execute(
                "SELECT rodzaj, okres, nadplata, uzasadnienie FROM uzasadnienie_korekty ORDER BY id"
            ).fetchall()
        ]
    finally:
        conn.close()


def _zakup_ponad_prog(conn, data: str) -> None:
    faktura = _dodaj_fakture_zakupu(conn, netto="50000.00", vat="11500.00", data=data)
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")


def _zloz(conn, rodzaj: str, okres: str) -> None:
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj=rodzaj,
        zlozono="2026-11-20",
        status="przyjete",
        zrodlo="recznie",
        okres=okres,
    )


def _nadwyzka_zero(plik: Path, okres: str) -> None:
    """P_39 za `okres` wpisuje człowiek z deklaracji złożonej poza programem. Program nie zgaduje tej kwoty,
    a deklaracji za poprzedni okres w programie nie ma, więc test wpisuje zero jawnie."""
    assert main(["--config", str(plik), "jpk", "nadwyzka-otwarcia", "--okres", okres, "--kwota", "0"]) == 0


# --- PIT-36L -----------------------------------------------------------------


def test_cli_jpk_v7k_zwrot_wypisuje_p_54(tmp_path, capsys):
    """`jpk v7k --zwrot` wypisuje P_54 obok P_53 i P_62: kwota z P_53 idzie do zwrotu, a nie do przeniesienia.
    Kwoty: zakup 5000,00 netto i VAT 1150,00 (pełne odliczenie), bez sprzedaży, więc P_53 = P_54 = 1150."""
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    fz = _dodaj_fakture_zakupu(conn, netto="5000.00", vat="1150.00", data="2026-12-10")
    rv.zasilanie_zakup(conn, fz, prawo_do_odliczenia="pelne")
    conn.close()
    _nadwyzka_zero(plik, "2026-12")

    kod = main(
        ["--config", str(plik), "jpk", "v7k", "--okres", "2026-12", "--zwrot", "rozliczeniowy-25"]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "P_54 (zwrot na rachunek): 1150" in wyjscie
    assert "P_62 (do przeniesienia): 0" in wyjscie


def _skrot_zapisanego(cfg: core_config.Konfiguracja, tabela: str, okres: str) -> str:
    """SHA-256 bajtów pliku, który program zapisał za okres. Ścieżkę bierze z wiersza deklaracji, tak jak usługa."""
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        sciezka = conn.execute(f"SELECT sciezka_xml FROM {tabela} WHERE okres = ?", (okres,)).fetchone()[0]
    finally:
        conn.close()
    return hashlib.sha256(Path(sciezka).read_bytes()).hexdigest()


def test_cli_jpk_v7m_wypisuje_sha256_zapisanego_pliku(tmp_path, capsys):
    """`jpk v7m` drukuje SHA-256 pliku, który przed chwilą zapisał. Ten skrót podaje się na produkcji
    w `jpk wyslij --oczekiwany-sha256`, więc musi być skrótem bajtów na dysku, a nie wartością trzymaną w pamięci."""
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    oznacz_profil_vat(conn, czestotliwosc_jpk="miesieczna")
    fz = _dodaj_fakture_zakupu(conn, netto="5000.00", vat="1150.00", data="2026-08-10")
    rv.zasilanie_zakup(conn, fz, prawo_do_odliczenia="pelne")
    conn.close()
    _nadwyzka_zero(plik, "2026-08")

    kod = main(["--config", str(plik), "jpk", "v7m", "--okres", "2026-08"])

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert f"  SHA-256 pliku: {_skrot_zapisanego(cfg, 'jpk_v7m_deklaracja', '2026-08')}" in wyjscie


def test_cli_jpk_v7k_wypisuje_sha256_zapisanego_pliku(tmp_path, capsys):
    """`jpk v7k` drukuje SHA-256 pliku kwartalnego, tak jak `jpk v7m`."""
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    fz = _dodaj_fakture_zakupu(conn, netto="5000.00", vat="1150.00", data="2026-12-10")
    rv.zasilanie_zakup(conn, fz, prawo_do_odliczenia="pelne")
    conn.close()
    _nadwyzka_zero(plik, "2026-12")

    kod = main(["--config", str(plik), "jpk", "v7k", "--okres", "2026-12", "--zwrot", "rozliczeniowy-25"])

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert f"  SHA-256 pliku: {_skrot_zapisanego(cfg, 'jpk_v7k_deklaracja', '2026-12')}" in wyjscie


def test_cli_pit36l_korekta_ponad_prog_bez_uzasadnienia_kod_1_bez_pliku(tmp_path, capsys, monkeypatch):
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    _zbuduj_rok_2026(conn)
    _zloz(conn, "PIT-36L", "2026")
    conn.close()
    prawdziwe = pit36l_roczny.wylicz
    monkeypatch.setattr(
        pit36l_roczny,
        "wylicz",
        lambda c, rok, **k: dataclasses.replace(
            prawdziwe(c, rok, **k), kwota_do_doplaty=Decimal("-10000.01")
        ),
    )

    kod = main(["--config", str(plik), "podatki", "pit36l-xml", "--rok", "2026", "--korekta"])

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "art. 81 § 2b" in wyjscie
    assert "Plik zeznania NIE powstał." in wyjscie
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l_korekta.xml").exists()
    assert _uzasadnienia(cfg) == []


def test_cli_pit36l_korekta_z_uzasadnieniem_pisze_plik_obok_zlozonego_i_wiersz(tmp_path, capsys):
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    _zbuduj_rok_2026(conn)
    _zloz(conn, "PIT-36L", "2026")
    conn.close()

    kod = main(
        [
            "--config", str(plik), "podatki", "pit36l-xml", "--rok", "2026", "--korekta",
            "--uzasadnienie", "  Pomyłka w poz. 47 ",
        ]
    )

    assert kod == 0, capsys.readouterr().out
    katalog = cfg.sciezka("biezace") / "2026" / "deklaracje"
    assert (katalog / "2026-pit36l_korekta.xml").exists()
    assert not (katalog / "2026-pit36l.xml").exists()
    assert [(rodzaj, okres, tekst) for rodzaj, okres, _nadplata, tekst in _uzasadnienia(cfg)] == [
        ("PIT-36L", "2026", "Pomyłka w poz. 47")
    ]


def test_cli_pit36l_uzasadnienie_bez_korekty_kod_1_bez_wiersza(tmp_path, capsys):
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    _zbuduj_rok_2026(conn)
    conn.close()

    kod = main(
        ["--config", str(plik), "podatki", "pit36l-xml", "--rok", "2026", "--uzasadnienie", "Pomyłka"]
    )

    assert kod == 1
    assert "Uzasadnienie dotyczy tylko korekty" in capsys.readouterr().out
    assert _uzasadnienia(cfg) == []


# --- JPK_V7M -----------------------------------------------------------------


def test_cli_jpk_v7m_nadplata_nieustalona_bez_uzasadnienia_kod_1_bez_pliku(tmp_path, capsys):
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    oznacz_profil_vat(conn)
    _zakup_ponad_prog(conn, "2026-10-10")
    _zloz(conn, "JPK_V7M", "2026-10")
    conn.close()
    _nadwyzka_zero(plik, "2026-10")

    kod = main(["--config", str(plik), "jpk", "v7m", "--okres", "2026-10"])

    assert kod == 1
    assert "art. 81 § 2b" in capsys.readouterr().out
    assert not (cfg.sciezka("biezace") / "2026" / "jpk" / "JPK_V7M_2026-10_korekta.xml").exists()
    assert _uzasadnienia(cfg) == []


def test_cli_jpk_v7m_korekta_z_uzasadnieniem_pisze_plik_i_wiersz(tmp_path, capsys):
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    oznacz_profil_vat(conn)
    _zakup_ponad_prog(conn, "2026-10-10")
    _zloz(conn, "JPK_V7M", "2026-10")
    conn.close()
    _nadwyzka_zero(plik, "2026-10")

    kod = main(
        [
            "--config", str(plik), "jpk", "v7m", "--okres", "2026-10",
            "--uzasadnienie", " Zawyżony podatek naliczony ",
        ]
    )

    assert kod == 0, capsys.readouterr().out
    xml = (cfg.sciezka("biezace") / "2026" / "jpk" / "JPK_V7M_2026-10_korekta.xml").read_bytes()
    # C031#1: uzasadnienie idzie do pliku (P_ORDZU), nie tylko do bazy.
    assert "<P_ORDZU>Zawyżony podatek naliczony</P_ORDZU>".encode("utf-8") in xml
    wiersze = _uzasadnienia(cfg)
    assert [(rodzaj, okres, tekst) for rodzaj, okres, _nadplata, tekst in wiersze] == [
        ("JPK_V7M", "2026-10", "Zawyżony podatek naliczony")
    ]
    # Plik pierwotny złożono poza programem, więc nadpłata jest nieznana, a nie zgadnięta.
    assert wiersze[0][2] == "nieustalona"


# --- JPK_V7K -----------------------------------------------------------------


def test_cli_jpk_v7k_nadplata_nieustalona_bez_uzasadnienia_kod_1_bez_pliku(tmp_path, capsys):
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    _zakup_ponad_prog(conn, "2026-09-10")
    _zloz(conn, "JPK_V7K", "2026-09")
    conn.close()

    kod = main(["--config", str(plik), "jpk", "v7k", "--okres", "2026-09"])

    assert kod == 1
    assert "art. 81 § 2b" in capsys.readouterr().out
    assert not (cfg.sciezka("biezace") / "2026" / "jpk" / "JPK_V7K_2026-09_korekta.xml").exists()
    assert _uzasadnienia(cfg) == []


def test_cli_jpk_v7k_korekta_z_uzasadnieniem_pisze_plik_i_wiersz(tmp_path, capsys):
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    _zakup_ponad_prog(conn, "2026-09-10")
    _zloz(conn, "JPK_V7K", "2026-09")
    conn.close()

    kod = main(
        [
            "--config", str(plik), "jpk", "v7k", "--okres", "2026-09",
            "--uzasadnienie", "Zawyżony podatek naliczony",
        ]
    )

    assert kod == 0, capsys.readouterr().out
    xml = (cfg.sciezka("biezace") / "2026" / "jpk" / "JPK_V7K_2026-09_korekta.xml").read_bytes()
    assert "<P_ORDZU>Zawyżony podatek naliczony</P_ORDZU>".encode("utf-8") in xml
    wiersze = _uzasadnienia(cfg)
    assert [(rodzaj, okres, tekst) for rodzaj, okres, _nadplata, tekst in wiersze] == [
        ("JPK_V7K", "2026-09", "Zawyżony podatek naliczony")
    ]


def _wysylka_z_p51(conn, tabela: str, okres: str, p51: str) -> None:
    """Przyjęty plik wysłany przez program z P_51 = `p51`. Wpis `_zloz` jest z 20.11, a wysyłka z 25.11, więc złożenie
    poza programem nie jest po wysyłce i nadpłata jest znana. Korekta ma P_51 0 zł (zakup daje naliczony)."""
    # Wysyłka idzie po wygenerowaniu deklaracji, więc `okres` wskazuje na jej wiersz (klucz obcy). Program kopiuje
    # P_51 deklaracji do wysyłki, a korekta i tak nadpisuje deklarację (UPSERT), więc reszta kwot tu nie wchodzi.
    if tabela == "jpk_v7m_wysylka":
        conn.execute(
            "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
            "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
            "VALUES (?, 'JPK_V7M.xml', '0.00', '0.00', '0.00', ?, '0.00', '0.00')",
            (okres, p51),
        )
    else:
        conn.execute(
            "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml, p_37_suma_podstaw, "
            "p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, "
            "p_62_do_przeniesienia) "
            "VALUES (?, 1, 'JPK_V7K.xml', '0.00', '0.00', '0.00', ?, '0.00', '0.00')",
            (okres, p51),
        )
    conn.execute(
        f"INSERT INTO {tabela} (okres, tryb_autoryzacji, srodowisko, status, p_51_do_zaplaty, wyslano_ts) "
        "VALUES (?, 'dane_autoryzujace', 'prod', 'przetworzone', ?, '2026-11-25 10:00:00')",
        (okres, p51),
    )
    conn.commit()


def test_cli_jpk_v7m_nadplata_ponad_prog_z_znanym_p51_bez_uzasadnienia_odmawia(tmp_path, capsys):
    # Nadpłata 10 001 zł - P_51 korekty 0 zł = 10 001 zł, czyli ponad próg 10 000 zł: odmowa, bez pliku i wiersza.
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    oznacz_profil_vat(conn)
    _zakup_ponad_prog(conn, "2026-10-10")
    _zloz(conn, "JPK_V7M", "2026-10")
    # Za wrzesień nie ma deklaracji w programie, więc P_39 października to kwota wpisana przez człowieka (zero).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-10", "0", kontekst=kontekst_testowy())
    _wysylka_z_p51(conn, "jpk_v7m_wysylka", "2026-10", "10001")
    conn.close()

    kod = main(["--config", str(plik), "jpk", "v7m", "--okres", "2026-10"])

    wyjscie = capsys.readouterr().out
    assert kod == 1, wyjscie
    assert "ponad próg" in wyjscie
    assert not (cfg.sciezka("biezace") / "2026" / "jpk" / "JPK_V7M_2026-10_korekta.xml").exists()
    assert _uzasadnienia(cfg) == []


def test_cli_jpk_v7m_nadplata_rowna_progowi_przechodzi_bez_uzasadnienia(tmp_path, capsys):
    # Nadpłata 10 000 zł nie jest ponad próg (art. 81 § 2b mówi o kwocie większej niż 10 000 zł): plik powstaje.
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    oznacz_profil_vat(conn)
    _zakup_ponad_prog(conn, "2026-10-10")
    _zloz(conn, "JPK_V7M", "2026-10")
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-10", "0", kontekst=kontekst_testowy())
    _wysylka_z_p51(conn, "jpk_v7m_wysylka", "2026-10", "10000")
    conn.close()

    kod = main(["--config", str(plik), "jpk", "v7m", "--okres", "2026-10"])

    assert kod == 0, capsys.readouterr().out
    assert (cfg.sciezka("biezace") / "2026" / "jpk" / "JPK_V7M_2026-10_korekta.xml").exists()
    assert _uzasadnienia(cfg) == []


def test_cli_jpk_v7k_nadplata_ponad_prog_z_znanym_p51_bez_uzasadnienia_odmawia(tmp_path, capsys):
    # Nadpłata 10 001 zł - P_51 korekty 0 zł = 10 001 zł, czyli ponad próg 10 000 zł (deklaracja kwartalna): odmowa.
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    _zakup_ponad_prog(conn, "2026-09-10")
    _zloz(conn, "JPK_V7K", "2026-09")
    _wysylka_z_p51(conn, "jpk_v7k_wysylka", "2026-09", "10001")
    conn.close()

    kod = main(["--config", str(plik), "jpk", "v7k", "--okres", "2026-09"])

    wyjscie = capsys.readouterr().out
    assert kod == 1, wyjscie
    assert "ponad próg" in wyjscie
    assert not (cfg.sciezka("biezace") / "2026" / "jpk" / "JPK_V7K_2026-09_korekta.xml").exists()
    assert _uzasadnienia(cfg) == []


def test_cli_jpk_v7k_nadplata_rowna_progowi_przechodzi_bez_uzasadnienia(tmp_path, capsys):
    # Nadpłata 10 000 zł nie jest ponad próg: plik powstaje bez uzasadnienia.
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    _zakup_ponad_prog(conn, "2026-09-10")
    _zloz(conn, "JPK_V7K", "2026-09")
    _wysylka_z_p51(conn, "jpk_v7k_wysylka", "2026-09", "10000")
    conn.close()

    kod = main(["--config", str(plik), "jpk", "v7k", "--okres", "2026-09"])

    assert kod == 0, capsys.readouterr().out
    assert (cfg.sciezka("biezace") / "2026" / "jpk" / "JPK_V7K_2026-09_korekta.xml").exists()
    assert _uzasadnienia(cfg) == []


def test_cli_jpk_v7k_uzasadnienie_w_miesiacu_bez_deklaracji_kod_1_bez_pliku(tmp_path, capsys):
    """Miesiąc 2 kwartału nie ma deklaracji (P_ORDZU idzie do niej), więc korekta
    z uzasadnieniem jest odmowiona: bez pliku i bez wiersza uzasadnienia."""
    plik, cfg = _konfiguracja(tmp_path)
    conn = _baza(cfg)
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    _zloz(conn, "JPK_V7K", "2026-08")
    conn.close()

    kod = main(
        [
            "--config", str(plik), "jpk", "v7k", "--okres", "2026-08",
            "--uzasadnienie", "Zawyżony podatek naliczony",
        ]
    )

    assert kod == 1
    assert "Uzasadnienie korekty idzie do deklaracji kwartalnej" in capsys.readouterr().out
    assert not (cfg.sciezka("biezace") / "2026" / "jpk" / "JPK_V7K_2026-08_korekta.xml").exists()
    assert _uzasadnienia(cfg) == []
