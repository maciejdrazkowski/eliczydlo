"""Składki płatnika (DRA) w wierszu poleceń: `podatki qr-przelew --rodzaj
skladki_zus_platnika` i `podatki wplata dodaj --rodzaj skladki_zus_platnika`.

Obie komendy idą tymi funkcjami, które woła ekran DRA: kod QR przez
`klienci.polecenia.zapisz_kod_qr_przelewu` z `RODZAJ_QR_SKLADEK_PLATNIKA`,
wpłata przez `uslugi.place.zaplac_skladki_platnika`. Oczekiwana kwota to IX.02
DRA 2026-12 = 3815,67, liczona ręcznie w nagłówku `test_zus_kedu_platnika.py`
(fixtura `spolka_z_lista` z `test_place_wplaty.py`), a nie odczyt z programu.
Kod QR czytany jest dekoderem OpenCV z PNG, jak w `test_przelew_qr.py`.
Dane fikcyjne: NIP testowy i rachunek składkowy z `test_place_wplaty.py`.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal
from pathlib import Path

import cv2
import numpy as np

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.klienci import polecenia
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.podatki import wplaty as podatki_wplaty
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy
from tests.test_place_wplaty import _RACHUNEK_ZUS, spolka, spolka_z_lista  # noqa: F401 (fixtury)

OKRES = "2026-12"
RODZAJ = podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA


def _png(cfg) -> Path:
    return cfg.sciezka("biezace") / "2026" / "przelewy" / f"{OKRES}-qr-przelew-{RODZAJ}.png"


def _odczyt_qr(bajty: bytes) -> str:
    obraz = cv2.imdecode(np.frombuffer(bajty, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert obraz is not None
    odczyt, *_ = cv2.QRCodeDetector().detectAndDecode(obraz)
    return odczyt


def _liczba_wplat(cfg) -> int:
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        return conn.execute("SELECT COUNT(*) FROM wplata WHERE rodzaj = ?", (RODZAJ,)).fetchone()[0]
    finally:
        conn.close()


def _zasiej_nadwyzke(cfg) -> None:
    """Spółka bez deklaracji JPK za listopad w programie: P_39 grudnia wpisuje człowiek, także zero
    (`jpk nadwyzka-otwarcia`). Bez wpisu płatności za grudzień, w tym składki, odmawiają z tym powodem."""
    assert main(["--config", str(cfg.plik_config), "jpk", "nadwyzka-otwarcia", "--okres", OKRES, "--kwota", "0"]) == 0


def test_qr_skladek_z_cli_niesie_kwote_ix02_na_rachunek_zus(spolka_z_lista, capsys):
    cfg, conn = spolka_z_lista
    conn.close()
    _zasiej_nadwyzke(cfg)

    kod = main(
        ["--config", str(cfg.plik_config), "podatki", "qr-przelew", "--okres", OKRES, "--rodzaj", RODZAJ]
    )

    assert kod == 0
    bajty = _png(cfg).read_bytes()
    assert bajty.startswith(b"\x89PNG\r\n\x1a\n")
    # 3815,67 zł to 381567 w polu kwoty; rachunek z sekcji [zus]; tytuł DRA za 2026-12.
    lancuch = _odczyt_qr(bajty)
    assert lancuch.startswith(f"|PL|{_RACHUNEK_ZUS}|381567|")
    assert lancuch.endswith(f"|DRA 26M12 / NIP {NIP_TESTOWY}|||")
    assert "3815,67 zł" in capsys.readouterr().out

    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        wpisy = conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'qr_przelew_zapisany'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert wpisy == 1


def test_qr_skladek_z_cli_bajt_w_bajt_jak_z_ekranu_dra(spolka_z_lista):
    cfg, conn = spolka_z_lista
    conn.close()
    _zasiej_nadwyzke(cfg)
    assert main(
        ["--config", str(cfg.plik_config), "podatki", "qr-przelew", "--okres", OKRES, "--rodzaj", RODZAJ]
    ) == 0
    z_cli = _png(cfg).read_bytes()

    # Ekran DRA (przycisk „Kod QR”) woła ten sam adapter z tym samym rodzajem.
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        wynik = polecenia.zapisz_kod_qr_przelewu(
            cfg,
            conn,
            OKRES,
            polecenia.RODZAJ_QR_SKLADEK_PLATNIKA,
            kontekst=kontekst_testowy("ekran DRA"),
        )
    finally:
        conn.close()

    assert wynik.sha256 == hashlib.sha256(z_cli).hexdigest()
    assert _png(cfg).read_bytes() == z_cli


def test_wplata_skladek_z_cli_zapisuje_wiersz_i_dekret_spolki(spolka_z_lista, capsys):
    cfg, conn = spolka_z_lista
    conn.close()

    kod = main(
        [
            "--config", str(cfg.plik_config), "podatki", "wplata", "dodaj",
            "--rodzaj", RODZAJ, "--data", "2027-01-15", "--okres", OKRES, "--kwota", "3815,67",
        ]
    )

    assert kod == 0
    # Komunikat wpłaty DRA z usługi (`WynikWplatyPlatnika.komunikat`) pisze kwotę z kropką.
    assert "Wpłata 3815.67 zł za DRA 2026-12 zapisana" in capsys.readouterr().out
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        rodzaj, data_wplaty, okres, kwota, dekret_id = conn.execute(
            "SELECT rodzaj, data_wplaty, okres, kwota, dekret_id FROM wplata WHERE rodzaj = ?",
            (RODZAJ,),
        ).fetchone()
        assert (rodzaj, data_wplaty, okres) == (RODZAJ, "2027-01-15", OKRES)
        assert Decimal(kwota) == Decimal("3815.67")
        assert dekret_id is not None
        # Ten sam dekret co ekran DRA: Wn 225 = Ma 130 = 3815,67 (test_place_wplaty.py).
        pozycje = ksiegi_dziennik.pozycje_dekretu(conn, dekret_id)
        wn = {p.konto_numer: p.kwota for p in pozycje if p.strona == "Wn"}
        ma = {p.konto_numer: p.kwota for p in pozycje if p.strona == "Ma"}
        assert wn == {"225": Decimal("3815.67")}
        assert ma == {"130": Decimal("3815.67")}
        _asercje_wpisu_wplaty(conn)
    finally:
        conn.close()

    assert main(
        ["--config", str(cfg.plik_config), "podatki", "wplata", "lista", "--rodzaj", RODZAJ]
    ) == 0
    assert "składki ZUS płatnika" in capsys.readouterr().out


def _asercje_wpisu_wplaty(conn) -> str:
    """Wiersz wpłaty składek ma dokładnie jeden wpis `wplata_zapisana` w dzienniku, w tym samym
    formacie co `podatki wplata dodaj`. Zwraca `dane_po` wpisu."""
    wplata_id = conn.execute("SELECT id FROM wplata WHERE rodzaj = ?", (RODZAJ,)).fetchone()[0]
    wpisy = conn.execute(
        "SELECT encja_id, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'wplata_zapisana' AND encja = 'wplata'"
    ).fetchall()
    assert [w[0] for w in wpisy] == [wplata_id]
    assert '"rodzaj": "skladki_zus_platnika"' in wpisy[0][1]
    return wpisy[0][1]


def test_place_wplata_z_cli_zapisuje_wpis_dziennika(spolka_z_lista, capsys):
    """`place wplata` (CLI) idzie tą samą funkcją co ekran DRA i `podatki wplata dodaj`, więc
    zapisuje ten sam wpis `wplata_zapisana`, a uwagi z wiersza poleceń trafiają do wpisu."""
    cfg, conn = spolka_z_lista
    conn.close()

    kod = main(
        [
            "--config", str(cfg.plik_config), "place", "wplata",
            "--okres", OKRES, "--data", "2027-01-15", "--kwota", "3815,67", "--uwagi", "przelew CLI",
        ]
    )

    assert kod == 0
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        dane_po = _asercje_wpisu_wplaty(conn)
    finally:
        conn.close()
    assert '"okres": "2026-12"' in dane_po
    assert '"uwagi": "przelew CLI"' in dane_po


def _wiersz_wplaty_z_dokumentem(cfg) -> tuple[int, str, str, str, str]:
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        return conn.execute(
            "SELECT w.id, w.dokument_id, w.uwagi, d.sciezka, d.encja_typ || ':' || d.encja_id "
            "FROM wplata AS w JOIN dokument AS d ON d.id = w.dokument_id WHERE w.rodzaj = ?",
            (RODZAJ,),
        ).fetchone()
    finally:
        conn.close()


def test_wplata_skladek_z_plikiem_i_uwagami_kopia_w_rejestrze_i_powiazanie(spolka_z_lista, tmp_path, capsys):
    """Potwierdzenie przelewu idzie jak przy innych wpłatach: kopia w rejestrze dokumentów,
    wiersz wpłaty wskazuje ją przez `dokument_id`, dokument jest powiązany z wpłatą."""
    cfg, conn = spolka_z_lista
    conn.close()
    potwierdzenie = tmp_path / "przelew.pdf"
    potwierdzenie.write_bytes(b"%PDF-1.4\nprzelew 15.01\n")

    kod = main(
        [
            "--config", str(cfg.plik_config), "podatki", "wplata", "dodaj",
            "--rodzaj", RODZAJ, "--data", "2027-01-15", "--okres", OKRES, "--kwota", "3815,67",
            "--plik", str(potwierdzenie), "--uwagi", "przelew 15.01",
        ]
    )

    assert kod == 0
    assert "Potwierdzenie przelewu zapisane" in capsys.readouterr().out
    wplata_id, dokument_id, uwagi, sciezka, encja = _wiersz_wplaty_z_dokumentem(cfg)
    assert uwagi == "przelew 15.01"
    assert encja == f"wplata:{wplata_id}"
    assert Path(sciezka).read_bytes() == potwierdzenie.read_bytes()


def test_wplata_skladek_ten_sam_plik_drugi_raz_odmowa_bez_wiersza(spolka_z_lista, tmp_path, capsys):
    cfg, conn = spolka_z_lista
    conn.close()
    potwierdzenie = tmp_path / "przelew.pdf"
    potwierdzenie.write_bytes(b"%PDF-1.4\nprzelew 15.01\n")
    argumenty = [
        "--config", str(cfg.plik_config), "place", "wplata",
        "--okres", OKRES, "--data", "2027-01-15", "--kwota", "3815,67", "--plik", str(potwierdzenie),
    ]
    assert main(argumenty) == 0
    assert "Potwierdzenie przelewu zapisane" in capsys.readouterr().out

    kod = main(argumenty)

    assert kod == 1
    assert "ODMOWA" in capsys.readouterr().out
    assert _liczba_wplat(cfg) == 1


def test_wplata_skladek_z_cli_zerowa_kwota_odmowa_bez_wiersza(spolka_z_lista, capsys):
    cfg, conn = spolka_z_lista
    conn.close()

    kod = main(
        [
            "--config", str(cfg.plik_config), "podatki", "wplata", "dodaj",
            "--rodzaj", RODZAJ, "--data", "2027-01-15", "--okres", OKRES, "--kwota", "0,00",
        ]
    )

    assert kod == 1
    assert "ODMOWA" in capsys.readouterr().out
    assert _liczba_wplat(cfg) == 0


def test_wplata_skladek_z_okresem_obrotowym_odmawia_przed_wplata(spolka_z_lista, capsys):
    # Okres obrotowy jest tylko przy zaliczce CIT. Składki płatnika tą drogą go nie zapisują, więc opcja ma odmowę,
    # a nie ciche pominięcie: bez wiersza i bez dekretu.
    cfg, conn = spolka_z_lista
    conn.close()

    kod = main(
        [
            "--config", str(cfg.plik_config), "podatki", "wplata", "dodaj",
            "--rodzaj", RODZAJ, "--data", "2027-01-15", "--okres", OKRES, "--kwota", "4920,00",
            "--okres-obrotowy", "2",
        ]
    )

    assert kod == 1
    assert "Okres obrotowy wskazuje się tylko przy zaliczce CIT" in capsys.readouterr().out
    assert _liczba_wplat(cfg) == 0
