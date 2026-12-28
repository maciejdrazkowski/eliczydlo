"""Ekran „Rozliczenie miesiąca — Bank" (b /, krok 2 z 7) —
trzeci z pięciu ekranów procesu, zbudowany po Kontroli i Dokumentach.

Ekran ma dokładnie tyle mocy co `python -m eliczydlo bank
dopasuj` — lista nierozliczonych + „Dopasuj automatycznie", bo
`bank.dopasowanie` nie miało wtedy żadnej funkcji do ręcznego
rozstrzygnięcia jednej niepewnej pozycji (zamiast
obejścia w GUI). Warstwa usług ma dziś
`uslugi.bank.zatwierdz_dopasowanie`/`oznacz_bez_dopasowania`, więc ekran
dostał tabelę „Do ręcznego rozstrzygnięcia" i okno z trzema równoprawnymi
opcjami (sprzedaż / zakup / brak dopasowania).

Logika dopasowywania i rozstrzygania sama w sobie ma już dedykowane
testy domenowe (`test_bank_dopasowanie.py`, `test_bank_integracja.py`,
`test_cli_bank_rozstrzygnij.py`) — ten plik sprawdza tylko, że ekran
poprawnie woła adaptery `uslugi.bank.*` i pokazuje/odświeża wynik, nie
powtarza testów logiki dopasowania."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from datetime import date
from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox

from decimal import Decimal

from eliczydlo.bank.dopasowanie import WierszDoPrzejrzenia
from eliczydlo.bank.reguly import PropozycjaWpisu, Regula
from eliczydlo.bank.salda import RozjazdSalda
from eliczydlo.bledy import BankError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens.bank import (
    _POL_DATA_ZLECENIA,
    _POL_ROZNICA_POPRAW,
    _POL_ZNACZNIK_MPP,
    EkranBank,
    _DialogRozstrzygniecia,
    _ImportCsvDialog,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir.roznice_kursowe import WierszDoPoprawy
from eliczydlo.uslugi.bank import (
    DecyzjaPropozycji,
    WplataZatwierdzenia,
    WynikPoprawyRoznicy,
    WynikRozstrzygniecia,
    WynikZatwierdzeniaPropozycji,
)
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje, _rachunek_wlasny
from tests.test_bank_roznice_kursowe import _rachunek, _stan_sprzed_poprawki

ROK = 2026
OKRES = f"{ROK}-01"
#: Rachunek składkowy ZUS z `_cfg` (cyfry) — przelew na niego to propozycja `zus`.
NRS_CYFRY = "61109010140000071219812874"
#: Rachunek własny, na który idzie wyciąg CSV bez kolumny z numerem rachunku.
RACHUNEK_WLASNY_CSV = "PL27114020040000300201355387"
FIXTURE_MT940 = Path(__file__).resolve().parent / "fixtures" / "wyciag_syntetyczny_20.sta"
CSV_WYCIAG = (
    "Data operacji;Data księgowania;Opis operacji;Kwota;Saldo po operacji;"
    "Nazwa kontrahenta;Rachunek kontrahenta;Nr referencyjny\n"
    "2026-09-01;2026-09-01;Zaplata FV/2026/1;1230,00;11230,00;"
    "Kontrahent Sp. z o.o.;PL61109010140000071219812874;REF001\n"
).encode("utf-8")


def _cfg(tmp_path, forma_prawna: str = "jdg") -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": forma_prawna},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
            "zus": {"rachunek_skladkowy": "61 1090 1014 0000 0712 1981 2874"},
        },
    )


def _dodaj_pozycje_wyciagu(
    conn: sqlite3.Connection, *, data_waluty: str, kwota: str, opis: str
) -> int:
    """Pozycja wyciągu bez powiązania z fakturą — obie FK `NULL`, wzorem
    `test_uslugi_rozliczenie.py::_dodaj_pozycje_wyciagu`."""
    kursor = conn.execute(
        """
        INSERT INTO wyciag_pozycja
            (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
             hash_pozycji)
        VALUES ('PL00', ?, ?, ?, 'test.csv', 'csv', ?)
        """,
        (data_waluty, kwota, opis, f"hash-{data_waluty}-{opis}"),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


# --- Adaptery (bez Qt) --------------------------------------------------


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def kontekst() -> Kontekst:
    return kontekst_testowy()


def test_pobierz_nierozliczone_pozycje_wyciagu_widzi_pozycje(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _dodaj_pozycje_wyciagu(
        conn, data_waluty=f"{OKRES}-10", kwota="500.00", opis="przelew bez tytułu"
    )

    pozycje = polecenia.pobierz_nierozliczone_pozycje_wyciagu(
        cfg, conn, OKRES, kontekst=kontekst
    )

    assert len(pozycje) == 1
    assert pozycje[0].opis == "przelew bez tytułu"


def test_pobierz_nierozliczone_pozycje_wyciagu_filtruje_po_okresie(
    tmp_path, conn, kontekst
):
    """Fixture różnicująca: dwie pozycje w RÓŻNYCH miesiącach — inaczej
    filtr po okresie nie byłby czym sprawdzić."""
    cfg = _cfg(tmp_path)
    _dodaj_pozycje_wyciagu(
        conn, data_waluty=f"{OKRES}-10", kwota="500.00", opis="w styczniu"
    )
    _dodaj_pozycje_wyciagu(
        conn, data_waluty=f"{ROK}-02-10", kwota="700.00", opis="w lutym"
    )

    pozycje = polecenia.pobierz_nierozliczone_pozycje_wyciagu(
        cfg, conn, OKRES, kontekst=kontekst
    )

    assert [p.opis for p in pozycje] == ["w styczniu"]


def test_dopasuj_wyciag_i_eksportuj_bez_kandydata_zostawia_pozycje(
    tmp_path, conn, kontekst
):
    """Pozycja bez numeru faktury w opisie i bez fatalnej kwoty-dopasowania
    nie ma żadnego kandydata — `dopasuj_i_eksportuj` ma zwrócić ją w
    `do_przejrzenia` z `kandydat=None`, nie usunąć po cichu."""
    cfg = _cfg(tmp_path)
    _dodaj_pozycje_wyciagu(
        conn, data_waluty=f"{OKRES}-10", kwota="500.00", opis="przelew bez tytułu"
    )

    wynik = polecenia.dopasuj_wyciag_i_eksportuj(cfg, conn, kontekst=kontekst)

    assert wynik.dopasowane_automatycznie == ()
    assert len(wynik.do_przejrzenia) == 1
    assert wynik.do_przejrzenia[0].kandydat is None


# --- Ekran (przez wątek roboczy) ----------------------------------------


def _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=None, forma_prawna: str = "jdg"):
    cfg = _cfg(tmp_path, forma_prawna)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    if przygotuj is not None:
        przygotuj(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek, sciezka_bazy


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _pokaz_i_czekaj(qtbot, ekran) -> None:
    ekran._pole_okres.setText(OKRES)
    ekran._pokaz()
    qtbot.waitUntil(lambda: ekran._stan is not None, timeout=5000)


def test_import_csv_z_ekranu_mutuje_i_pokazuje_wynik(qtbot, watek_gotowy, pomost_zadan, monkeypatch, tmp_path):
    """Import wyciągu CSV z ekranu Bank: wybór pliku i numer rachunku z dialogów, zapis przez
    `WatekBazy` (ta sama usługa co `bank import-csv`), pozycja w bazie i wynik w oknie."""
    cfg, watek, sciezka_bazy = watek_gotowy
    plik = tmp_path / "wyciag.csv"
    plik.write_bytes(CSV_WYCIAG)
    pokazane: list[str] = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(plik), "Wyciąg CSV (*.csv)"))
    monkeypatch.setattr(_ImportCsvDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(_ImportCsvDialog, "rachunek", lambda self: RACHUNEK_WLASNY_CSV)
    monkeypatch.setattr(QMessageBox, "information", lambda parent, tytul, tekst, *a, **kw: pokazane.append(tekst))

    ekran = EkranBank(cfg, watek)
    ekran._importuj_csv()
    qtbot.waitUntil(lambda: bool(pokazane), timeout=5000)
    assert "Zaimportowane: 1" in pokazane[0]

    conn = db.polacz(sciezka_bazy)
    assert conn.execute("SELECT count(*) FROM wyciag_pozycja WHERE typ_zrodla = 'csv'").fetchone()[0] == 1
    conn.close()


def test_import_mt940_z_ekranu_mutuje_i_pokazuje_wynik(qtbot, watek_gotowy, monkeypatch):
    """Import wyciągu MT940 z ekranu Bank: plik z dysku, bez pytania o rachunek (MT940 niesie go w nagłówku :25:),
    ta sama usługa co `bank import-mt940` i strona. Dwadzieścia pozycji syntetycznego wyciągu trafia do bazy."""
    cfg, watek, sciezka_bazy = watek_gotowy
    pokazane: list[str] = []
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        lambda *args, **kwargs: (str(FIXTURE_MT940), "Wyciąg MT940 (*.mt940 *.sta)"),
    )
    monkeypatch.setattr(QMessageBox, "information", lambda parent, tytul, tekst, *a, **kw: pokazane.append(tekst))

    ekran = EkranBank(cfg, watek)
    ekran._importuj_mt940()
    qtbot.waitUntil(lambda: bool(pokazane), timeout=5000)
    assert "Zaimportowane: 20" in pokazane[0]

    conn = db.polacz(sciezka_bazy)
    assert conn.execute("SELECT count(*) FROM wyciag_pozycja WHERE typ_zrodla = 'mt940'").fetchone()[0] == 20
    conn.close()


def test_import_mt940_pokazuje_tytul_mt940(qtbot, watek_gotowy, monkeypatch):
    # Wynik importu MT940 nosi tytuł MT940: okno z tytułem CSV myliło, który import się wykonał.
    cfg, watek, _ = watek_gotowy
    tytuly: list[str] = []
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        lambda *args, **kwargs: (str(FIXTURE_MT940), "Wyciąg MT940 (*.mt940 *.sta)"),
    )
    monkeypatch.setattr(QMessageBox, "information", lambda parent, tytul, tekst, *a, **kw: tytuly.append(tytul))

    ekran = EkranBank(cfg, watek)
    ekran._importuj_mt940()
    qtbot.waitUntil(lambda: bool(tytuly), timeout=5000)
    assert tytuly == ["Import wyciągu MT940"]


def test_zwrot_zaliczki_bez_wpisanego_id_odmawia_i_nic_nie_wysyla(qtbot, watek_gotowy, monkeypatch):
    # Pusty numer nie jest cichą jedynką: okno odmawia i nic nie idzie do usługi.
    cfg, watek, _ = watek_gotowy
    ekran = EkranBank(cfg, watek)
    qtbot.addWidget(ekran)
    zlecenia: list[dict] = []
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", True))
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, tytul, tekst, *a, **kw: ostrzezenia.append(tekst))
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: zlecenia.append(k))

    ekran._zaliczka_z_wyciagu()

    assert zlecenia == []
    assert len(ostrzezenia) == 1


def test_zwrot_zaliczki_wysyla_wpisane_numery(qtbot, watek_gotowy, monkeypatch):
    cfg, watek, _ = watek_gotowy
    ekran = EkranBank(cfg, watek)
    qtbot.addWidget(ekran)
    odpowiedzi = iter([("12", True), ("7", True)])
    zlecenia: list[dict] = []
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: zlecenia.append(k))

    ekran._zaliczka_z_wyciagu()

    assert [(z["pozycja_id"], z["faktura_id"]) for z in zlecenia] == [(12, 7)]


def test_blad_pominietych_propozycji_wraca_do_ekranu_banku(qtbot, watek_gotowy, monkeypatch):
    # Bez rejestracji błąd odczytu pominiętych szedł do domyślnego odbiorcy, a ekran zostawał zasłonięty.
    from eliczydlo.gui.screens import bank as ekran_bank

    cfg, watek, _ = watek_gotowy
    ekran = EkranBank(cfg, watek)
    qtbot.addWidget(ekran)
    pokazane: list[str] = []
    monkeypatch.setattr(ekran_bank, "pokaz_blad_domenowy", lambda _ekran, wyjatek: pokazane.append(str(wyjatek)))
    ekran._ustaw_zajety(True)

    watek.router_bledow.obsluz(ekran_bank._POL_POMINIETE, RuntimeError("odczyt pominiętych"))

    assert pokazane == ["odczyt pominiętych"]
    assert not ekran._zaslona.isVisibleTo(ekran)


def test_pokaz_zeruje_pominiete_z_poprzedniego_okresu(qtbot, watek_gotowy, monkeypatch):
    # Pominięte propozycje poprzedniego okresu nie mogą dopisać się do etykiety nowego, zanim przyjdzie odczyt.
    cfg, watek, _ = watek_gotowy
    ekran = EkranBank(cfg, watek)
    qtbot.addWidget(ekran)
    ekran._pominiete = (object(),)
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: None)
    ekran._pole_okres.setText(OKRES)

    ekran._pokaz()

    assert ekran._pominiete == ()


def test_bramka_krok2_pusta_gdy_brak_nierozliczonych(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek, _ = watek_gotowy
    ekran = EkranBank(cfg, watek)
    qtbot.addWidget(ekran)

    _pokaz_i_czekaj(qtbot, ekran)

    assert ekran._tabela_problemow.rowCount() == 0
    assert "nie znalazł" in ekran._werdykt.text().lower()
    assert ekran._tabela_nierozliczone.rowCount() == 0
    #: pusta tabela wygląda tak samo w „nic do rozliczenia" i „coś nie
    # działa" — dowód od strony właściciela czyta ZDANIE, nie liczbę wierszy.
    tekst_nierozliczone = ekran._etykieta_nierozliczone.text()
    assert tekst_nierozliczone != ""
    # "nierozliczone" ZAWIERA "rozliczone" jako podciąg — samo sprawdzenie
    # obecności nie odróżnia zdania „są rozliczone" od „0 nierozliczone".
    assert "wszystkie" in tekst_nierozliczone.lower()
    assert "nierozliczon" not in tekst_nierozliczone.lower()


def test_bramka_krok2_pokazuje_nierozliczona_pozycje(qtbot, tmp_path, pomost_zadan):
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pozycje_wyciagu(
            conn, data_waluty=f"{OKRES}-10", kwota="500.00", opis="wpłata bez faktury"
        ),
    )
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_nierozliczone.rowCount() == 1, timeout=5000)

        assert ekran._tabela_problemow.rowCount() == 1
        assert "Bank" in ekran._tabela_problemow.item(0, 3).text()
        assert ekran._tabela_nierozliczone.item(0, 2).text() == "wpłata bez faktury"
        assert "500,00" in ekran._tabela_nierozliczone.item(0, 1).text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_dopasuj_automatycznie_z_ekranu_pokazuje_wynik_i_odswieza(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Dowód mutacyjny na poziomie ekranu: klik „Dopasuj automatycznie"
    -> `WatekBazy` naprawdę wykonuje `dopasuj_i_eksportuj` (ślad w
    dzienniku) -> ekran pokazuje wynik i odświeża listę."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pozycje_wyciagu(
            conn, data_waluty=f"{OKRES}-10", kwota="500.00", opis="przelew bez tytułu"
        ),
    )
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_nierozliczone.rowCount() == 1, timeout=5000)

        wolania = []
        monkeypatch.setattr(
            QMessageBox,
            "information",
            lambda *a, **k: wolania.append(a) or QMessageBox.StandardButton.Ok,
        )

        ekran._dopasuj()
        qtbot.waitUntil(lambda: len(wolania) == 1, timeout=5000)
        assert "Dopasowano automatycznie: 0" in wolania[0][2]
        assert "do ręcznego rozstrzygnięcia: 1" in wolania[0][2]

        # Skutek widoczny: ekran zdążył się odświeżyć po odpowiedzi
        # `_POL_DOPASUJ` (ta sama pozycja wciąż nierozliczona, bo nikt jej
        # nie dopasował — nie zniknęła po cichu), a tabela „Do ręcznego
        # rozstrzygnięcia" pokazuje ten sam wiersz, który wcześniej
        # ginął wyłącznie w oknie komunikatu.
        qtbot.waitUntil(lambda: ekran._tabela_nierozliczone.rowCount() == 1, timeout=5000)
        assert ekran._tabela_do_przejrzenia.rowCount() == 1
        # Rachunku własnego nie ma w kartotece, więc powód braku propozycji to ten, a nie ogólnik.
        assert (
            ekran._tabela_do_przejrzenia.item(0, 2).text()
            == "rachunku nie ma w kartotece bankowej (bank rachunek dodaj)"
        )
        assert not ekran._przycisk_rozstrzygnij.isEnabled()
        ekran._tabela_do_przejrzenia.selectRow(0)
        assert ekran._przycisk_rozstrzygnij.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def _zakup_108g_w_firmie_czynnej(conn: sqlite3.Connection) -> None:
    """Firma czynna, dostawca czynny w wykazie na 4.01.2027 i płatność 24 600,00 zł z opisem bez numeru KSeF."""
    from eliczydlo.kontrahenci import cache as kontrahenci_cache
    from tests.conftest import oznacz_profil_vat
    from tests.test_bank_108g_status import NIP_A, _zakup
    from tests.test_bank_dopasowanie import _rachunek_wlasny

    _rachunek_wlasny(conn, "PL00", "PLN")
    oznacz_profil_vat(conn, status_vat="czynny")
    _zakup(conn, nr_ksef="KSEF-A", numer="FZ/1", nip=NIP_A)
    kontrahenci_cache.zapisz_status_na_dzien(
        conn, nip=NIP_A, dzien=date(2027, 1, 4), status_vat="Czynny", request_id="REQ-GUI"
    )
    _dodaj_pozycje_wyciagu(conn, data_waluty="2027-01-04", kwota="-24600.00", opis="Przelew za FZ/1")


def test_zakup_od_2027_z_uwaga_108g_idzie_do_przejrzenia_z_tytulem(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Firma i dostawca czynni, opis bez numeru KSeF: automat nie zapisuje takiej płatności jako pewnej.
    Trafia do przejrzenia z dopiskiem art. 108g i gotowym tytułem, który widzi człowiek na ekranie."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _zakup_108g_w_firmie_czynnej)
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        # Płatność z 4.01.2027 jest w miesiącu 2027-01, więc ekran pokazuje ten miesiąc.
        ekran._pole_okres.setText("2027-01")
        ekran._pokaz()
        qtbot.waitUntil(lambda: ekran._stan is not None, timeout=5000)
        qtbot.waitUntil(lambda: ekran._tabela_nierozliczone.rowCount() == 1, timeout=5000)

        wolania = []
        monkeypatch.setattr(
            QMessageBox,
            "information",
            lambda *a, **k: wolania.append(a) or QMessageBox.StandardButton.Ok,
        )
        ekran._dopasuj()
        qtbot.waitUntil(lambda: len(wolania) == 1, timeout=5000)
        qtbot.waitUntil(lambda: ekran._tabela_do_przejrzenia.rowCount() == 1, timeout=5000)

        tekst = ekran._tabela_do_przejrzenia.item(0, 2).text()
        assert "art. 108g" in tekst
        assert "tytuł: Za fakturę FZ/1; nr KSeF KSEF-A" in tekst
    finally:
        watek.zatrzymaj()
        watek.wait()


def _zobowiazanie_eur_w_spolce(cfg: Konfiguracja, conn: sqlite3.Connection, kwota: str) -> None:
    """Spółka z zakupem 1000,00 EUR zadekretowanym po kursie 4,3100 (zobowiązanie 5301,30 zł)
    i pozycją wyciągu z rachunku w złotych o kwocie `kwota`, której rozrachunek jeszcze nie zamknął."""
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
    from eliczydlo.ksiegi import osoba
    from eliczydlo.uslugi import ksiegi_dokumenty
    from tests.test_ksiegi_roznica_kursowa_zaplaty import _faktura_zakupu_eur

    start = date(2027, 1, 1)
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy(), nazwa="2027", data_od=start, data_do=date(2027, 12, 31)
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst_testowy(), obowiazuje_od=start)
    wstaw_rachunek_wlasny_domyslny(conn)
    # Spółka prowadzi księgi handlowe, więc dekret odmawia bez osoby odpowiedzialnej (UoR art. 14 ust. 4).
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(1990, 1, 1))
    conn.execute("UPDATE rachunek_bankowy SET waluta = 'PLN'")
    conn.commit()
    faktura_id = _faktura_zakupu_eur(conn)
    ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=date(2027, 3, 24),
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
            hash_pozycji, faktura_zakupu_id, pewnosc_dopasowania
        ) VALUES ('PL61109010140000071219812874', '2027-03-20', ?, 'Zapłata FZ EUR/2027',
                  'wyciag.mt940', 'mt940', ?, ?, 'pewne')
        """,
        (kwota, f"hash-eur-{kwota}", faktura_id),
    )
    conn.commit()


@pytest.mark.parametrize(
    ("kwota", "tekst_wyniku", "rozliczony"),
    [
        ("-5350.00", "Domknięto rozrachunków: 1.", True),
        ("-5250.00", "mniejsza niż zobowiązanie", False),
    ],
)
def test_domkniecie_zobowiazania_eur_z_ekranu_pokazuje_wynik_albo_powod(
    qtbot, tmp_path, pomost_zadan, monkeypatch, kwota, tekst_wyniku, rozliczony
):
    """Spółka: zapłata 5350,00 zł zamyka fakturę w EUR (różnica 48,70 zł na 755), a zapłata
    5250,00 zł zostaje w wyciągu, a okno mówi, dlaczego pozycja nie została domknięta."""
    from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki

    cfg_spolki = _cfg(tmp_path, "sp_zoo")
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _zobowiazanie_eur_w_spolce(cfg_spolki, conn, kwota),
        forma_prawna="sp_zoo",
    )
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)

        wolania = []
        monkeypatch.setattr(
            QMessageBox,
            "information",
            lambda *a, **k: wolania.append(a) or QMessageBox.StandardButton.Ok,
        )

        ekran._domknij_rozrachunki()
        qtbot.waitUntil(lambda: len(wolania) == 1, timeout=5000)
        assert tekst_wyniku in wolania[0][2]

        polaczenie = db.polacz(sciezka_bazy)
        try:
            rozrachunek_id = int(polaczenie.execute("SELECT id FROM rozrachunek").fetchone()[0])
            assert ksiegi_rozrachunki.rozrachunek(polaczenie, rozrachunek_id).rozliczony == rozliczony
        finally:
            polaczenie.close()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_podmiot_zmieniony_czysci_widok(qtbot, tmp_path, pomost_zadan):
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pozycje_wyciagu(
            conn, data_waluty=f"{OKRES}-10", kwota="500.00", opis="wpłata"
        ),
    )
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_nierozliczone.rowCount() == 1, timeout=5000)

        ekran._podmiot_zmieniony(NIP_TESTOWY)

        assert ekran._stan is None
        assert ekran._tabela_problemow.rowCount() == 0
        assert ekran._tabela_nierozliczone.rowCount() == 0
        assert ekran._werdykt.text() == ""
        #: zdanie stanu pustego wolno pokazać wyłącznie o danych, które
        # NAPRAWDĘ wróciły puste — przy zmianie podmiotu dane jeszcze nie
        # przyszły, więc etykieta ma być pusta (nie „Wszystkie pozycje są
        # rozliczone"), a etykieta „do przejrzenia" wraca do zachęty do
        # uruchomienia dopasowania, nie do zdania „brak pozycji".
        assert ekran._etykieta_nierozliczone.text() == ""
        assert "Dopasuj automatycznie" in ekran._etykieta_do_przejrzenia.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_podmiot_zmieniony_w_trakcie_zlecenia_zdejmuje_zaslone(
    qtbot, watek_gotowy, pomost_zadan
):
    """`_pokaz` podnosi `_zaslona` SYNCHRONICZNIE
    (`_ustaw_zajety(True)`), zanim odpowiedź wątku bazy w ogóle wróci.
    Gdy właściciel przełączy podmiot W TEJ CHWILI, zlecenie w locie
    NIGDY nie trafi z powrotem do tego ekranu — `_kontekst.przyjmij`
    odrzuci je jako zaległe z opuszczonego podmiotu (inny `id_kontekstu`)
    — więc `_ustaw_zajety(False)` z `_wynik_gotowy`/`_blad` się nie
    wykona. Bez jawnego zdjęcia zasłony w `_podmiot_zmieniony` ekran
    zostaje zablokowany „Wczytywaniem danych…” NA STAŁE, mimo że nikt
    już na te dane nie czeka.

    MUTACJA-DOWOD: usunięcie `self._zaslona.ukryj` z
    `EkranBank._podmiot_zmieniony` czerwieni ostatnią asercję — zasłona
    zostaje widoczna."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranBank(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._pole_okres.setText(OKRES)
    ekran._pokaz()
    assert ekran._zaslona.isVisibleTo(ekran), (
        "zlecenie w locie ma podnieść zasłonę"
    )

    ekran._podmiot_zmieniony(NIP_TESTOWY)

    assert not ekran._zaslona.isVisibleTo(ekran), (
        "przełączenie podmiotu w trakcie zlecenia zostawiło zasłonę na "
        "stałe — zaległa odpowiedź nigdy nie wróci do tego ekranu"
    )


# --- Rozstrzyganie pojedynczej pozycji ------------


def test_zatwierdz_dopasowanie_z_adaptera_mutuje_do_bazy(tmp_path, conn, kontekst):
    """Połowa pierwsza (rozdzielone z
    dawnego `..._mutuje_i_regeneruje_eksport`): DOWÓD MUTACJI DO BAZY.
    Plik eksportu ten test celowo NIE dotyka — patrz
    `test_zatwierdz_dopasowanie_z_adaptera_regeneruje_plik_eksportu`
    niżej."""
    cfg = _cfg(tmp_path)
    # Usługa bierze walutę wyciągu z rachunku w kartotece i bez niej odmawia przypisania.
    _rachunek_wlasny(conn, "PL0", "PLN")
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),)
    )
    pozycja_id = _dodaj_pozycje(
        conn, data_waluty=f"{OKRES}-10", kwota=Decimal("1230.00"), opis="wpłata bez tytułu"
    )

    polecenia.zatwierdz_dopasowanie(
        cfg, conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kontekst=kontekst
    )

    wiersz = conn.execute(
        "SELECT faktura_sprzedazy_id, pewnosc_dopasowania FROM wyciag_pozycja WHERE id = ?",
        (pozycja_id,),
    ).fetchone()
    assert wiersz[0] == faktura_id
    assert wiersz[1] == "pewne"


def test_zatwierdz_dopasowanie_z_adaptera_regeneruje_plik_eksportu(tmp_path, conn, kontekst):
    """Połowa druga: DOWÓD REGENERACJI
    PLIKU NA DYSKU — wzorzec `tresc_przed`/`tresc_po` przeniesiony z
    `test_uslugi_eksport_po_mutacji.py` (dwanaście testów tego kształtu
    tam), nie skopiowany z sąsiada w tym pliku. Dawne `assert pliki`
    dowodziło wyłącznie, że zwrócona LISTA ścieżek jest niepusta —
    nigdy, że plik pod tą ścieżką naprawdę zmienił TREŚĆ. Baza
    `eksportuj_wyciagi` wołana WPROST przed mutacją (nie przez inną
    mutację), żeby `tresc_przed` odzwierciedlała stan „jeszcze
    niedopasowane", nie plik przypadkiem sprzed innego zapisu."""
    cfg = _cfg(tmp_path)
    # Usługa bierze walutę wyciągu z rachunku w kartotece i bez niej odmawia przypisania.
    _rachunek_wlasny(conn, "PL0", "PLN")
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),)
    )
    pozycja_id = _dodaj_pozycje(
        conn, data_waluty=f"{OKRES}-10", kwota=Decimal("1230.00"), opis="wpłata bez tytułu"
    )

    plik = polecenia.uslugi_bank.eksportuj_wyciagi(cfg, conn)[0]
    tresc_przed = plik.read_bytes()
    assert b"pewne" not in tresc_przed

    wynik = polecenia.zatwierdz_dopasowanie(
        cfg, conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kontekst=kontekst
    )

    assert plik in wynik.eksport
    tresc_po = plik.read_bytes()
    assert tresc_po != tresc_przed
    assert b"pewne" in tresc_po
    # Pozycja rozstrzygnięta znika z nierozliczonych, bez powtórnego wołania:
    pozostale = polecenia.pobierz_nierozliczone_pozycje_wyciagu(cfg, conn, OKRES, kontekst=kontekst)
    assert pozostale == ()


def test_rozdzial_z_okna_przekazuje_przydzialy_do_uslugi(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Okno „Rozdziel wpłatę…”: tekst `ID:KWOTA; ID:KWOTA` z pola zamienia się na pary (id, tekst kwoty) i idzie do
    `polecenia.rozdziel_wplate`. Sumę i resztę sprawdza usługa; atrapa tylko zapamiętuje argumenty."""
    from eliczydlo.gui import polecenia as gui_polecenia

    cfg, watek, _sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pozycje(
            conn, data_waluty=f"{OKRES}-10", kwota=Decimal("1353.00"), opis="przelew za dwie faktury"
        ),
    )
    przekazane: dict[str, object] = {}

    def _zapamietaj(cfg_, conn_, pozycja_id, **kwargs):
        przekazane.update(kwargs)

    monkeypatch.setattr(gui_polecenia, "rozdziel_wplate", _zapamietaj)
    _nie_pokazuj_okien(monkeypatch)
    monkeypatch.setattr(
        "eliczydlo.gui.screens.bank.QInputDialog.getText",
        lambda *a, **k: ("12:1230,00; 13:123,00", True),
    )
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_nierozliczone.rowCount() == 1, timeout=5000)
        ekran._dopasuj()
        qtbot.waitUntil(lambda: ekran._tabela_do_przejrzenia.rowCount() == 1, timeout=5000)

        ekran._tabela_do_przejrzenia.selectRow(0)
        ekran._rozdziel()

        qtbot.waitUntil(lambda: przekazane.get("przydzialy") == [(12, "1230,00"), (13, "123,00")], timeout=5000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_cofnij_przypisanie_z_okna_przekazuje_pozycje_do_uslugi(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Okno „Cofnij przypisanie…”: numer pozycji z dialogu idzie do `polecenia.cofnij_przypisanie`, tą samą usługą
    co CLI `bank cofnij-przypisanie` i strona."""
    from eliczydlo.gui import polecenia as gui_polecenia

    cfg, watek, _sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pozycje(
            conn, data_waluty=f"{OKRES}-10", kwota=Decimal("1230.00"), opis="przelew"
        ),
    )
    przekazane: list[int] = []

    def _zapamietaj(cfg_, conn_, pozycja_id, **kwargs):
        przekazane.append(pozycja_id)

    monkeypatch.setattr(gui_polecenia, "cofnij_przypisanie", _zapamietaj)
    _nie_pokazuj_okien(monkeypatch)
    monkeypatch.setattr("eliczydlo.gui.screens.bank.QInputDialog.getInt", lambda *a, **k: (7, True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        ekran._cofnij_przypisanie()

        qtbot.waitUntil(lambda: przekazane == [7], timeout=5000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_oznacz_bez_dopasowania_z_adaptera_mutuje_bez_regeneracji_eksportu(
    tmp_path, conn, kontekst
):
    """Fixture RÓŻNICUJE od testu wyżej dokładnie na polu, które ekran
    pokazuje jako trzecią, równoprawną opcję: żadna faktura sprzedaży
    ani zakupu nie istnieje w tej bazie w ogóle — `oznacz_bez_dopasowania`
    nie potrzebuje kandydata, żeby rozstrzygnąć pozycję."""
    cfg = _cfg(tmp_path)
    pozycja_id = _dodaj_pozycje(
        conn, data_waluty=f"{OKRES}-10", kwota=Decimal("500.00"), opis="zwrot bankowy"
    )

    wynik = polecenia.oznacz_bez_dopasowania(cfg, conn, pozycja_id, kontekst=kontekst)

    assert wynik is None
    wiersz = conn.execute(
        "SELECT 1 FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()
    assert wiersz is not None
    pozostale = polecenia.pobierz_nierozliczone_pozycje_wyciagu(cfg, conn, OKRES, kontekst=kontekst)
    assert pozostale == ()


def test_zatwierdz_dopasowanie_juz_rozstrzygnietej_pozycji_przechodzi_przez_wrapper_bez_zmian(
    tmp_path, conn, kontekst
):
    """Wyjątek domenowy przechodzi
    przez `polecenia.zatwierdz_dopasowanie` NIEZMIENIONY — ten sam typ i
    ta sama treść co z warstwy `bank.dopasowanie`."""
    cfg = _cfg(tmp_path)
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1")
    pozycja_id = _dodaj_pozycje(
        conn, data_waluty=f"{OKRES}-10", kwota=Decimal("1230.00"), opis="wpłata"
    )
    polecenia.oznacz_bez_dopasowania(cfg, conn, pozycja_id, kontekst=kontekst)

    with pytest.raises(BankError) as exc:
        polecenia.zatwierdz_dopasowanie(
            cfg, conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kontekst=kontekst
        )
    assert exc.value.kod == "bank.pozycja_juz_rozstrzygnieta"


def test_oznacz_bez_dopasowania_nieznanej_pozycji_przechodzi_przez_wrapper_bez_zmian(
    tmp_path, conn, kontekst
):
    cfg = _cfg(tmp_path)
    with pytest.raises(BankError) as exc:
        polecenia.oznacz_bez_dopasowania(cfg, conn, 999999, kontekst=kontekst)
    assert exc.value.kod == "bank.nieznana_pozycja_wyciagu"


def _nie_pokazuj_okien(monkeypatch) -> list[str]:
    """Okna informacyjne i ostrzeżeń są modalne i nie domykają się pod offscreen:
    zapisujemy treść zamiast je wyświetlać."""
    komunikaty: list[str] = []
    for nazwa in ("information", "warning", "critical"):
        monkeypatch.setattr(
            QMessageBox,
            nazwa,
            lambda *a, **k: komunikaty.append(str(a[2]) if len(a) > 2 else "") or QMessageBox.StandardButton.Ok,
        )
    return komunikaty


def test_okres_nie_w_formacie_rrrr_mm_odmawia_przed_zapytaniem(qtbot, watek_gotowy, monkeypatch):
    """Okres „2026-1”, „2026.12”, „2026-13” i „2026-00” nie jest RRRR-MM. Ekran ma odmówić ostrzeżeniem,
    zanim zapyta bazę: przed poprawką filtr po `substr(data_waluty, 1, 7)` nie znajdował nic, a ekran pisał,
    że wszystkie pozycje wyciągu są rozliczone, choć w styczniu były nierozliczone przelewy."""
    cfg, watek, _ = watek_gotowy
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, tytul, tekst, *a, **kw: ostrzezenia.append(tytul))
    ekran = EkranBank(cfg, watek)
    qtbot.addWidget(ekran)

    for zly in ("2026-1", "2026.12", "2026-13", "2026-00"):
        ekran._pole_okres.setText(zly)
        ekran._pokaz()

    assert ostrzezenia == ["Zły okres"] * 4
    assert ekran._stan is None


def test_zatwierdzenie_zus_z_ekranu_przekazuje_kwote_zdrowotnej(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Dialog zatwierdzenia przelewu ZUS pyta o podział składek i przekazuje go do usługi.
    Przelew 200,00 zł na rachunek składkowy z podziałem na składkę zdrowotną 200,00 zł daje wpłatę 200,00 zł."""
    from eliczydlo.gui.screens import bank as ekran_bank
    from eliczydlo.podatki import wplaty

    def przygotuj(conn: sqlite3.Connection) -> None:
        # Zatwierdzenie odmawia rachunku bez waluty PLN (bank.propozycja_waluta): przelew jest z rachunku w złotych.
        _rachunek_wlasny(conn, "PL0", "PLN")
        _dodaj_pozycje(
            conn,
            kwota=Decimal("-200.00"),
            opis="ZUS składki za 11.2026",
            kontrahent_rachunek=NRS_CYFRY,
            data_waluty=f"{OKRES}-15",
        )

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj)
    _nie_pokazuj_okien(monkeypatch)

    def _wypelnij_i_zaakceptuj(self) -> QDialog.DialogCode:
        self._okres.setText("2026-11")
        self._pola_podzialu["skladka_zdrowotna"].setText("200,00")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ekran_bank._DialogZatwierdzeniaPropozycji, "exec", _wypelnij_i_zaakceptuj)

    def _skladki() -> list[str]:
        polaczenie = db.polacz(sciezka_bazy)
        try:
            return [
                str(w.kwota)
                for w in wplaty.lista(polaczenie, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA)
            ]
        finally:
            polaczenie.close()

    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_propozycji.rowCount() == 1, timeout=5000)
        assert ekran._propozycje[0].rodzaj == "zus"
        ekran._tabela_propozycji.selectRow(0)
        ekran._zatwierdz()
        qtbot.waitUntil(lambda: _skladki() == ["200.00"], timeout=5000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_cofniecie_decyzji_z_ekranu_usuwa_wplate_utworzona(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Na ekranie: rozstrzygnięta propozycja jest w karcie „Rozstrzygnięte”;
    cofnięcie po potwierdzeniu usuwa wpłatę utworzoną przez zatwierdzenie i wraca
    pozycję do propozycji."""
    from eliczydlo.podatki import mikrorachunek, wplaty
    from eliczydlo.uslugi import bank as uslugi_bank

    def przygotuj(conn: sqlite3.Connection) -> None:
        _rachunek_wlasny(conn, "PL0", "PLN")
        pozycja_id = _dodaj_pozycje(
            conn,
            kwota=Decimal("-1073.00"),
            opis="PPL 26M11 / NIP 1122003017",
            kontrahent_rachunek=mikrorachunek.numer(NIP_TESTOWY),
            data_waluty=f"{OKRES}-15",
        )
        uslugi_bank.zatwierdz_propozycje(
            _cfg(tmp_path), conn, pozycja_id, kontekst=kontekst_testowy("zatwierdzenie przed oknem")
        )

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj)
    _nie_pokazuj_okien(monkeypatch)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)

    def _stan() -> tuple[int, int]:
        polaczenie = db.polacz(sciezka_bazy)
        try:
            return (
                polaczenie.execute("SELECT COUNT(*) FROM wplata").fetchone()[0],
                polaczenie.execute("SELECT COUNT(*) FROM bank_propozycja_decyzja").fetchone()[0],
            )
        finally:
            polaczenie.close()

    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_decyzji.rowCount() == 1, timeout=5000)
        assert ekran._decyzje[0].wplaty[0].utworzona is True
        ekran._tabela_decyzji.selectRow(0)
        assert ekran._przycisk_cofnij.isEnabled()
        ekran._cofnij()
        qtbot.waitUntil(lambda: _stan() == (0, 0), timeout=5000)
        qtbot.waitUntil(lambda: ekran._tabela_decyzji.rowCount() == 0, timeout=5000)
        qtbot.waitUntil(lambda: ekran._tabela_propozycji.rowCount() == 1, timeout=5000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_rozdzial_zakupu_z_okna_przekazuje_przydzialy_do_uslugi(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Okno „Rozdziel zapłatę zakupu…”: tekst `ID:KWOTA; ID:KWOTA` z pola zamienia się na pary (id faktury zakupu,
    tekst kwoty), a pozycją jest wydatek z zaznaczonego wiersza „do przejrzenia”. Sumę sprawdza usługa; atrapa tylko
    zapamiętuje argumenty. Wydatek 1 230,00 zł, przydziały 1 000,00 zł i 230,00 zł (suma równa wydatkowi)."""
    from eliczydlo.gui import polecenia as gui_polecenia

    pozycje: list[int] = []
    cfg, watek, _sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: pozycje.append(
            _dodaj_pozycje_wyciagu(conn, data_waluty=f"{OKRES}-10", kwota="-1230.00", opis="przelew za dwie faktury")
        ),
    )
    przekazane: dict[str, object] = {}

    def _zapamietaj(cfg_, conn_, pozycja_id, **kwargs):
        przekazane.update(kwargs, pozycja_id=pozycja_id)

    monkeypatch.setattr(gui_polecenia, "rozdziel_zaplate_zakupu", _zapamietaj)
    _nie_pokazuj_okien(monkeypatch)
    monkeypatch.setattr(
        "eliczydlo.gui.screens.bank.QInputDialog.getText",
        lambda *a, **k: ("12:1000,00; 13:230,00", True),
    )
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        ekran._dopasuj()
        qtbot.waitUntil(lambda: ekran._tabela_do_przejrzenia.rowCount() == 1, timeout=5000)

        ekran._tabela_do_przejrzenia.selectRow(0)
        ekran._rozdziel_zakupu()

        qtbot.waitUntil(lambda: przekazane.get("przydzialy") == [(12, "1000,00"), (13, "230,00")], timeout=5000)
        assert przekazane["pozycja_id"] == pozycje[0]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_cofnij_rozdzial_zakupu_z_okna_przekazuje_pozycje_do_uslugi(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Okno „Cofnij rozdział zakupu…”: id wydatku z dialogu idzie do `polecenia.cofnij_rozdzial_zakupu` tą samą usługą
    co CLI `bank cofnij-rozdzial-zakupu` i strona. Potwierdzenie pytania jest przyjęte."""
    from eliczydlo.gui import polecenia as gui_polecenia

    cfg, watek, _sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    przekazane: list[int] = []

    def _zapamietaj(cfg_, conn_, pozycja_id, **kwargs):
        przekazane.append(pozycja_id)

    monkeypatch.setattr(gui_polecenia, "cofnij_rozdzial_zakupu", _zapamietaj)
    _nie_pokazuj_okien(monkeypatch)
    monkeypatch.setattr("eliczydlo.gui.screens.bank.QInputDialog.getInt", lambda *a, **k: (7, True))
    monkeypatch.setattr(
        "eliczydlo.gui.screens.bank.QMessageBox.question",
        lambda *a, **k: QMessageBox.StandardButton.Yes,
    )
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        ekran._cofnij_rozdzial_zakupu()

        qtbot.waitUntil(lambda: przekazane == [7], timeout=5000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_rozstrzygniecie_mpp_z_okna_przekazuje_argumenty_do_uslugi(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Okno „Rozstrzygnij zapłatę poza MPP…”: id zapłaty i faktury z dialogów, rodzaj z listy i dzień z pola idą do
    `polecenia.zapisz_rozstrzygniecie_mpp` tą samą usługą co CLI `bank mpp-rozstrzygnij` i strona. Atrapa zapamiętuje
    argumenty. Wybrany rodzaj „Dostawca rozliczył VAT” przechodzi jako `dostawca_rozliczyl_vat`, dzień 10.01.2027 jako data."""
    from eliczydlo.gui import polecenia as gui_polecenia

    cfg, watek, _sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    przekazane: list[tuple] = []

    def _zapamietaj(cfg_, conn_, pozycja_id, faktura_id, **kwargs):
        przekazane.append((pozycja_id, faktura_id, kwargs["rodzaj"], kwargs["data"]))

    monkeypatch.setattr(gui_polecenia, "zapisz_rozstrzygniecie_mpp", _zapamietaj)
    _nie_pokazuj_okien(monkeypatch)
    liczby = iter([7, 9])
    monkeypatch.setattr("eliczydlo.gui.screens.bank.QInputDialog.getInt", lambda *a, **k: (next(liczby), True))
    monkeypatch.setattr(
        "eliczydlo.gui.screens.bank.QInputDialog.getItem",
        lambda *a, **k: ("Dostawca rozliczył VAT (cała faktura)", True),
    )
    monkeypatch.setattr("eliczydlo.gui.screens.bank.QInputDialog.getText", lambda *a, **k: ("2027-01-10", True))
    monkeypatch.setattr(
        "eliczydlo.gui.screens.bank.QMessageBox.question",
        lambda *a, **k: QMessageBox.StandardButton.Yes,
    )
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        ekran._mpp_rozstrzygnij()

        qtbot.waitUntil(
            lambda: przekazane == [(7, 9, "dostawca_rozliczyl_vat", date(2027, 1, 10))], timeout=5000
        )
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_cofniecie_rozstrzygniecia_mpp_z_okna_przekazuje_argumenty_do_uslugi(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Okno „Cofnij rozstrzygnięcie MPP…”: id zapłaty, faktury i rodzaj z dialogów idą do
    `polecenia.cofnij_rozstrzygniecie_mpp` tą samą usługą co CLI `bank mpp-cofnij` i strona."""
    from eliczydlo.gui import polecenia as gui_polecenia

    cfg, watek, _sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    przekazane: list[tuple] = []

    def _zapamietaj(cfg_, conn_, pozycja_id, faktura_id, **kwargs):
        przekazane.append((pozycja_id, faktura_id, kwargs["rodzaj"]))

    monkeypatch.setattr(gui_polecenia, "cofnij_rozstrzygniecie_mpp", _zapamietaj)
    _nie_pokazuj_okien(monkeypatch)
    liczby = iter([7, 9])
    monkeypatch.setattr("eliczydlo.gui.screens.bank.QInputDialog.getInt", lambda *a, **k: (next(liczby), True))
    monkeypatch.setattr(
        "eliczydlo.gui.screens.bank.QInputDialog.getItem",
        lambda *a, **k: ("Koszt skorygowany (ta płatność)", True),
    )
    monkeypatch.setattr(
        "eliczydlo.gui.screens.bank.QMessageBox.question",
        lambda *a, **k: QMessageBox.StandardButton.Yes,
    )
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        ekran._mpp_cofnij()

        qtbot.waitUntil(lambda: przekazane == [(7, 9, "koszt_skorygowany")], timeout=5000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def _monkeypatch_dialog_wybor(monkeypatch, wybor: tuple[str, int | None]) -> None:
    """Omija modalne `exec` (nigdy nie domyka się pod offscreen) i
    wymusza wybór, jakby właściciel zaznaczył dany radiobutton i
    zatwierdził okno — wzorzec identyczny z `PotwierdzenieWysylkiJPKDialog`
    w `test_gui_vat_jpk.py`."""
    monkeypatch.setattr(
        _DialogRozstrzygniecia, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    monkeypatch.setattr(_DialogRozstrzygniecia, "wybor", lambda self: wybor)


def test_rozstrzygniecie_do_faktury_sprzedazy_z_ekranu_mutuje_i_odswieza(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Dowód mutacyjny na poziomie ekranu, druga mutacja kroku 2
    klik „Rozstrzygnij…" po wybraniu „sprzedaż" w oknie -> ekran
    woła `polecenia.zatwierdz_dopasowanie` przez wątek roboczy -> pozycja
    znika z OBU tabel bez powtórnego „Dopasuj automatycznie”."""

    def przygotuj(conn):
        # Usługa bierze walutę wyciągu z rachunku w kartotece i bez niej odmawia przypisania.
        _rachunek_wlasny(conn, "PL0", "PLN")
        _dodaj_pozycje(
            conn, data_waluty=f"{OKRES}-10", kwota=Decimal("500.00"), opis="przelew bez tytułu"
        )

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj)
    try:
        conn_setup = db.polacz(sciezka_bazy)
        faktura_id = _dodaj_fakture_sprzedazy(
            conn_setup, numer="FV/2026/1", pozycje=(("23", "406.50", "93.50"),)
        )
        conn_setup.close()

        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_nierozliczone.rowCount() == 1, timeout=5000)

        monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
        ekran._dopasuj()
        qtbot.waitUntil(lambda: ekran._tabela_do_przejrzenia.rowCount() == 1, timeout=5000)

        _monkeypatch_dialog_wybor(monkeypatch, ("sprzedaz", faktura_id))
        ekran._tabela_do_przejrzenia.selectRow(0)
        ekran._rozstrzygnij()

        # Rozstrzygnięcie odświeża obie tabele OSOBNYMI zadaniami; czekanie
        # tylko na pierwszą i asercja na drugiej to wyścig (czerwone pod
        # obciążeniem pełnej bramki).
        qtbot.waitUntil(
            lambda: ekran._tabela_do_przejrzenia.rowCount() == 0
            and ekran._tabela_nierozliczone.rowCount() == 0,
            timeout=5000,
        )

        conn_sprawdz = db.polacz(sciezka_bazy)
        wiersz = conn_sprawdz.execute(
            "SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE opis = ?",
            ("przelew bez tytułu",),
        ).fetchone()
        conn_sprawdz.close()
        assert wiersz[0] == faktura_id
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_rozstrzygniecie_brak_dopasowania_z_ekranu_mutuje_i_odswieza(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Trzecia opcja („brak dopasowania") sprawdzona OSOBNO od dopasowania
    do faktury — nie jako gałąź uboczna tamtego testu — bo
    ma być tak samo widoczna i tak samo przetestowana jak
    pozostałe dwie."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pozycje(
            conn, data_waluty=f"{OKRES}-10", kwota=Decimal("321.00"), opis="opłata bankowa"
        ),
    )
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_nierozliczone.rowCount() == 1, timeout=5000)

        monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
        ekran._dopasuj()
        qtbot.waitUntil(lambda: ekran._tabela_do_przejrzenia.rowCount() == 1, timeout=5000)

        _monkeypatch_dialog_wybor(monkeypatch, ("brak", None))
        ekran._tabela_do_przejrzenia.selectRow(0)
        ekran._rozstrzygnij()

        # Rozstrzygnięcie odświeża obie tabele OSOBNYMI zadaniami; czekanie
        # tylko na pierwszą i asercja na drugiej to wyścig (czerwone pod
        # obciążeniem pełnej bramki).
        qtbot.waitUntil(
            lambda: ekran._tabela_do_przejrzenia.rowCount() == 0
            and ekran._tabela_nierozliczone.rowCount() == 0,
            timeout=5000,
        )

        conn_sprawdz = db.polacz(sciezka_bazy)
        wiersz = conn_sprawdz.execute(
            "SELECT wp.id FROM wyciag_pozycja wp "
            "JOIN wyciag_pozycja_bez_dopasowania b ON b.pozycja_id = wp.id "
            "WHERE wp.opis = ?",
            ("opłata bankowa",),
        ).fetchone()
        conn_sprawdz.close()
        assert wiersz is not None
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_rozstrzygniecie_pozycji_juz_rozstrzygnietej_pokazuje_komunikat_a_nie_wywala_okna(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Pierwsza pozycja rozstrzygnięta w dwóch oknach naraz jest sytuacją
    normalną: symulowane tu przez stary, zaległy wiersz „do
    przejrzenia" wskazujący na pozycję, którą MIĘDZYCZASIE rozstrzygnęło
    inne okno wprost przez usługę — drugie kliknięcie „Rozstrzygnij…" ma
    pokazać komunikat, nie wywrócić program."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pozycje(
            conn, data_waluty=f"{OKRES}-10", kwota=Decimal("111.00"), opis="pozycja sporna"
        ),
    )
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_nierozliczone.rowCount() == 1, timeout=5000)

        monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
        ekran._dopasuj()
        qtbot.waitUntil(lambda: ekran._tabela_do_przejrzenia.rowCount() == 1, timeout=5000)
        pozycja_id = ekran._do_przejrzenia[0].pozycja_id

        # „Inne okno" rozstrzyga tę samą pozycję w międzyczasie, wprost
        # przez usługę — bez przechodzenia przez TEN ekran:
        conn_inne_okno = db.polacz(sciezka_bazy)
        polecenia.oznacz_bez_dopasowania(
            cfg, conn_inne_okno, pozycja_id, kontekst=kontekst_testowy()
        )
        conn_inne_okno.close()

        wywolania_bledu = []
        monkeypatch.setattr(
            QMessageBox, "exec", lambda self: wywolania_bledu.append(self.text()) or QMessageBox.StandardButton.Ok
        )
        _monkeypatch_dialog_wybor(monkeypatch, ("brak", None))
        ekran._tabela_do_przejrzenia.selectRow(0)
        ekran._rozstrzygnij()

        qtbot.waitUntil(lambda: len(wywolania_bledu) == 1, timeout=5000)
        assert "już" in wywolania_bledu[0].lower()
        # Program nie wywalił się — przycisk wraca do życia:
        assert ekran._przycisk_pokaz.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_rozstrzygniecie_rozjazdu_sald_z_ekranu_zapisuje_decyzje(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Rozjazd sald rozstrzygnięty z ekranu zapisuje decyzję dla pary wyciągów.
    Pozycje nie są przepinane, więc decyzja jest jedynym zapisem."""
    from eliczydlo.gui.screens import bank as ekran_bank
    from tests.test_bank_salda import _zaladuj_wyciag

    def przygotuj(conn: sqlite3.Connection) -> None:
        _zaladuj_wyciag(
            conn,
            numer="STMT1",
            data_zamkniecia="2026-08-31",
            saldo_otwarcia=Decimal("500.00"),
            saldo_zamkniecia=Decimal("870.00"),
            kwoty=(Decimal("370.00"),),
        )
        _zaladuj_wyciag(
            conn,
            numer="STMT2",
            data_zamkniecia="2026-09-30",
            saldo_otwarcia=Decimal("900.00"),  # zgodne byłoby 870,00
            saldo_zamkniecia=Decimal("950.00"),
            kwoty=(Decimal("50.00"),),
        )

    class _Uzasadnienie:
        @staticmethod
        def getText(*_args, **_kwargs):
            return ("Przelew na konto oszczędnościowe", True)

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj)
    _nie_pokazuj_okien(monkeypatch)
    monkeypatch.setattr(ekran_bank, "QInputDialog", _Uzasadnienie)

    def _decyzje_salda() -> int:
        polaczenie = db.polacz(sciezka_bazy)
        try:
            return polaczenie.execute("SELECT COUNT(*) FROM bank_rozjazd_decyzja").fetchone()[0]
        finally:
            polaczenie.close()

    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_sald.rowCount() == 1, timeout=5000)
        ekran._tabela_sald.selectRow(0)
        ekran._rozstrzygnij_salde()
        qtbot.waitUntil(lambda: _decyzje_salda() == 1, timeout=5000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_propozycje_wpisow_widoczne_na_ekranie_i_niczego_nie_ksieguja_sam(
    qtbot, tmp_path, pomost_zadan
):
    """Pozycja na mikrorachunku podatkowym trafia do karty „Propozycje
    wpisów" po SAMEJ twardej cesze (numer rachunku odbiorcy) — ekran
    pokazuje ją z uzasadnieniem i NIE księguje niczego bez decyzji
    właściciela: przyciski zostają nieczynne bez zaznaczenia wiersza, a
    tabela `wplata` w bazie pozostaje pusta."""
    from eliczydlo.podatki import mikrorachunek

    def przygotuj(conn: sqlite3.Connection) -> None:
        _rachunek_wlasny(conn, "PL0", "PLN")
        _dodaj_pozycje(
            conn,
            kwota=Decimal("-1073.00"),
            opis="PPL 26M11 / NIP 1122003017",
            kontrahent_rachunek=mikrorachunek.numer(NIP_TESTOWY),
            data_waluty=f"{OKRES}-15",
        )

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj)
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_propozycji.rowCount() == 1, timeout=5000)

        wiersz = ekran._propozycje[0]
        assert wiersz.rodzaj == "podatek"
        assert wiersz.rodzaj_wplaty == "zaliczka_pit"
        assert wiersz.okres == "2026-11"
        assert "mikrorachunkiem" in wiersz.uzasadnienie
        assert "podatek" in ekran._tabela_propozycji.item(0, 3).text()
        # Bez zatwierdzenia przez właściciela program niczego nie księguje.
        assert not ekran._przycisk_zatwierdz.isEnabled()
        assert not ekran._przycisk_odrzucz.isEnabled()
        polaczenie = db.polacz(sciezka_bazy)
        try:
            assert polaczenie.execute("SELECT count(*) FROM wplata").fetchone()[0] == 0
            assert (
                polaczenie.execute(
                    "SELECT count(*) FROM bank_propozycja_decyzja"
                ).fetchone()[0]
                == 0
            )
        finally:
            polaczenie.close()
        ekran._tabela_propozycji.selectRow(0)
        assert ekran._przycisk_zatwierdz.isEnabled()
        assert ekran._przycisk_odrzucz.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_rozstrzygniecie_z_kursem_z_ekranu_przekazuje_kurs_do_uslugi(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Pole kursu z okna rozstrzygnięcia idzie do `polecenia.zatwierdz_dopasowanie` jako
    tekst `kurs_platnosci` (parsuje go usługa, jak kwotę). Rachunek w walucie faktury wymaga
    tego kursu, więc okno ma go przekazać, a nie zgubić."""
    from eliczydlo.gui import polecenia as gui_polecenia

    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pozycje(
            conn, data_waluty=f"{OKRES}-10", kwota=Decimal("500.00"), opis="przelew w euro"
        ),
    )
    przekazane: dict[str, object] = {}

    def _zapamietaj(cfg_, conn_, pozycja_id, **kwargs):
        przekazane.update(kwargs)
        return []

    monkeypatch.setattr(gui_polecenia, "zatwierdz_dopasowanie", _zapamietaj)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(_DialogRozstrzygniecia, "kurs", lambda self: "4,2500")
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_nierozliczone.rowCount() == 1, timeout=5000)
        ekran._dopasuj()
        qtbot.waitUntil(lambda: ekran._tabela_do_przejrzenia.rowCount() == 1, timeout=5000)

        _monkeypatch_dialog_wybor(monkeypatch, ("zakup", 1))
        ekran._tabela_do_przejrzenia.selectRow(0)
        ekran._rozstrzygnij()

        qtbot.waitUntil(lambda: przekazane.get("kurs_platnosci") == "4,2500", timeout=5000)
        assert przekazane["typ"] == "zakup"
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_okno_po_zatwierdzeniu_skladek_platnika_pokazuje_zdanie(qtbot, watek_gotowy, monkeypatch):
    """Okno po zatwierdzeniu pokazuje zdanie z zapisu wpłaty składek płatnika (nkup, korekta CIT-8), a nie tylko id wpłaty."""
    cfg, watek, _sciezka = watek_gotowy
    ekran = EkranBank(cfg, watek)
    qtbot.addWidget(ekran)
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _rodzic, _tytul, tresc: komunikaty.append(tresc))
    zdanie = "Nkup za DRA 2026-11 nie został ujęty: test."
    wynik = WynikZatwierdzeniaPropozycji(
        pozycja_id=3,
        rodzaj="zus",
        okres="2026-11",
        wplaty=(
            WplataZatwierdzenia(
                wplata_id=7, rodzaj="skladki_zus_platnika", kwota=Decimal("2000.00"), dowiazana=False, zdanie=zdanie
            ),
        ),
    )

    ekran._po_decyzji_propozycji(wynik)

    assert len(komunikaty) == 1 and "id=7" in komunikaty[0] and zdanie in komunikaty[0]


def test_rozstrzygniecie_z_kwota_waluty_z_ekranu_przekazuje_kwote_do_uslugi(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Pole kwoty w walucie faktury z okna idzie do `polecenia.zatwierdz_dopasowanie` jako tekst
    `kwota_waluty`. Zapłata z rachunku w złotych bez tej kwoty jest odmową usługi, więc okno ma ją
    przekazać, a nie zgubić. Okno działa tu prawdziwie (`_sprobuj_zaakceptowac` czyta pole), podmieniony
    jest tylko modalny `exec`, który wypełnia pola zamiast właściciela."""
    from eliczydlo.gui import polecenia as gui_polecenia

    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pozycje(
            conn, data_waluty=f"{OKRES}-10", kwota=Decimal("-391.50"), opis="przelew z rachunku w złotych"
        ),
    )
    przekazane: dict[str, object] = {}

    def _zapamietaj(cfg_, conn_, pozycja_id, **kwargs):
        przekazane.update(kwargs)
        return []

    def _wypelnij_i_zaakceptuj(self) -> QDialog.DialogCode:
        self._rb_zakup.setChecked(True)
        self._pole_zakup.setText("1")
        self._rb_mpp_nie.setChecked(True)
        self._pole_kwota_waluty.setText("90,00")
        self._sprobuj_zaakceptowac()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(gui_polecenia, "zatwierdz_dopasowanie", _zapamietaj)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(_DialogRozstrzygniecia, "exec", _wypelnij_i_zaakceptuj)
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_nierozliczone.rowCount() == 1, timeout=5000)
        ekran._dopasuj()
        qtbot.waitUntil(lambda: ekran._tabela_do_przejrzenia.rowCount() == 1, timeout=5000)

        ekran._tabela_do_przejrzenia.selectRow(0)
        ekran._rozstrzygnij()

        qtbot.waitUntil(lambda: przekazane.get("kwota_waluty") == "90,00", timeout=5000)
        assert przekazane["typ"] == "zakup"
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_rozstrzygniecie_zakupu_przekazuje_odpowiedz_o_mpp_do_uslugi(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Odpowiedź „tak/nie” o MPP z okna idzie do `polecenia.zatwierdz_dopasowanie` jako `zaplata_mpp`.
    Bez wybranej odpowiedzi okno przekazuje `None`, a nie wartość domyślną: to usługa decyduje, czy brak
    odpowiedzi wystarcza."""
    from eliczydlo.gui import polecenia as gui_polecenia

    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pozycje(
            conn, data_waluty=f"{OKRES}-10", kwota=Decimal("-500.00"), opis="przelew za fakture zakupu"
        ),
    )
    przekazane: dict[str, object] = {}

    def _zapamietaj(cfg_, conn_, pozycja_id, **kwargs):
        przekazane.update(kwargs)
        return []

    monkeypatch.setattr(gui_polecenia, "zatwierdz_dopasowanie", _zapamietaj)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(_DialogRozstrzygniecia, "mpp", lambda self: False)
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_nierozliczone.rowCount() == 1, timeout=5000)
        ekran._dopasuj()
        qtbot.waitUntil(lambda: ekran._tabela_do_przejrzenia.rowCount() == 1, timeout=5000)

        _monkeypatch_dialog_wybor(monkeypatch, ("zakup", 1))
        ekran._tabela_do_przejrzenia.selectRow(0)
        ekran._rozstrzygnij()

        qtbot.waitUntil(lambda: przekazane.get("zaplata_mpp") is False, timeout=5000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def _ekran_z_pozycja_do_przejrzenia(qtbot, tmp_path, pomost_zadan):
    """Ekran banku z jedną pozycją wydatku na liście „do przejrzenia”; zwraca (ekran, wątek)."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pozycje(
            conn, data_waluty=f"{OKRES}-10", kwota=Decimal("-500.00"), opis="przelew za fakture zakupu"
        ),
    )
    ekran = EkranBank(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    qtbot.waitUntil(lambda: ekran._tabela_nierozliczone.rowCount() == 1, timeout=5000)
    ekran._dopasuj()
    qtbot.waitUntil(lambda: ekran._tabela_do_przejrzenia.rowCount() == 1, timeout=5000)
    ekran._tabela_do_przejrzenia.selectRow(0)
    return ekran, watek


def test_rozdzial_bez_przydzialu_pokazuje_komunikat_i_nic_nie_wysyla(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Pusta lista przydziałów (same separatory) to komunikat w oknie, a nie cicha rezygnacja. Nic nie idzie do usługi."""
    ostrzezenia: list[tuple] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *a, **k: (ostrzezenia.append(a), QMessageBox.StandardButton.Ok)[1]
    )
    monkeypatch.setattr("eliczydlo.gui.screens.bank.QInputDialog.getText", lambda *a, **k: (" ; ", True))
    ekran, watek = _ekran_z_pozycja_do_przejrzenia(qtbot, tmp_path, pomost_zadan)
    try:
        ekran._rozdziel_zakupu()

        assert len(ostrzezenia) == 1
        assert "faktur" in ostrzezenia[0][2]
        assert ekran._rozdzial_czeka is None
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_rozdzielona_zaplata_znika_z_listy_do_przejrzenia(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Po udanym rozdziale wiersz znika z lokalnej listy „do przejrzenia”: odświeżenie z bazy go nie usuwa."""
    from eliczydlo.gui import polecenia as gui_polecenia

    monkeypatch.setattr(gui_polecenia, "rozdziel_zaplate_zakupu", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr("eliczydlo.gui.screens.bank.QInputDialog.getText", lambda *a, **k: ("7:500,00", True))
    ekran, watek = _ekran_z_pozycja_do_przejrzenia(qtbot, tmp_path, pomost_zadan)
    try:
        ekran._rozdziel_zakupu()

        qtbot.waitUntil(lambda: ekran._tabela_do_przejrzenia.rowCount() == 0, timeout=5000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def _spy_rozdzialu_z_pytaniem_o_mpp(monkeypatch) -> list[dict[str, object]]:
    """Usługa rozdziału jak domena: bez odpowiedzi o MPP odmawia, z odpowiedzią wraca bez zapisu (test nie dotyka
    bazy). Zwraca listę wywołań, żeby test liczył, ile razy okno wysłało rozdział."""
    from eliczydlo.gui import polecenia as gui_polecenia

    przekazane: list[dict[str, object]] = []

    def _zapamietaj(cfg_, conn_, pozycja_id, **kwargs):
        przekazane.append(kwargs)
        if kwargs.get("zaplata_mpp") is None:
            raise BankError("Faktura podlega MPP, a opis wyciągu tego nie mówi.", kod="bank.mpp_brak_odpowiedzi")
        return None

    monkeypatch.setattr(gui_polecenia, "rozdziel_zaplate_zakupu", _zapamietaj)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    return przekazane


def _pytanie_o_mpp_z_przyciskiem(monkeypatch, tekst_przycisku: str) -> None:
    """Pytanie o MPP bez pętli zdarzeń: `exec` od razu wraca, a `clickedButton` zwraca przycisk o tym napisie, jak po
    kliknięciu właściciela. Przyciski tworzy prawdziwe `_zapytaj_o_mpp_rozdzialu`."""
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(
        QMessageBox,
        "clickedButton",
        lambda self: next(przycisk for przycisk in self.buttons() if przycisk.text() == tekst_przycisku),
    )


def _liczba_przydzialow_zakupu(tmp_path) -> int:
    polaczenie = db.polacz(tmp_path / "test.db")
    try:
        return polaczenie.execute("SELECT COUNT(*) FROM wyciag_pozycja_przypisanie_zakup").fetchone()[0]
    finally:
        polaczenie.close()


@pytest.mark.parametrize(
    ("tekst_przycisku", "oczekiwana"),
    [("Tak, w MPP", True), ("Nie, zwykłym przelewem", False)],
)
def test_odmowa_mpp_przy_rozdziale_pyta_i_ponawia_z_odpowiedzia(
    qtbot, tmp_path, pomost_zadan, monkeypatch, tekst_przycisku, oczekiwana
):
    """Odmowa `bank.mpp_brak_odpowiedzi` otwiera prawdziwe pytanie o MPP, a wybrany przycisk idzie w ponowionym
    rozdziale jako `zaplata_mpp`. Pierwsze wysłanie nie ma odpowiedzi (`None`), a nie wartości domyślnej. Od kliknięcia
    „Rozdziel” ekran jest zajęty, a po odpowiedzi zasłona zdejmuje się dopiero po zapisie."""
    przekazane = _spy_rozdzialu_z_pytaniem_o_mpp(monkeypatch)
    _pytanie_o_mpp_z_przyciskiem(monkeypatch, tekst_przycisku)
    monkeypatch.setattr("eliczydlo.gui.screens.bank.QInputDialog.getText", lambda *a, **k: ("7:500,00", True))
    ekran, watek = _ekran_z_pozycja_do_przejrzenia(qtbot, tmp_path, pomost_zadan)
    try:
        ekran._przycisk_rozdziel_zakupu.click()

        assert ekran._zaslona.isVisibleTo(ekran)
        assert not ekran._przycisk_rozdziel_zakupu.isEnabled()
        qtbot.waitUntil(lambda: len(przekazane) == 2, timeout=5000)
        qtbot.waitUntil(lambda: not ekran._zaslona.isVisibleTo(ekran), timeout=5000)
        assert przekazane[0]["zaplata_mpp"] is None
        assert przekazane[1]["zaplata_mpp"] is oczekiwana
        assert przekazane[1]["przydzialy"] == [(7, "500,00")]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_mpp_anuluj_wysyla_raz_bez_zapisu_i_odblokowuje_ekran(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """„Anuluj” w pytaniu o MPP: jedno wywołanie usługi bez odpowiedzi, zero przydziałów w bazie, a ekran wraca do pracy
    (zasłona zdjęta, „Rozdziel” i „Dopasuj” znów włączone). Bez odpowiedzi rozdział nie idzie drugi raz."""
    from eliczydlo.gui.screens import bank as gui_bank

    przekazane = _spy_rozdzialu_z_pytaniem_o_mpp(monkeypatch)
    pokazane: list[BankError] = []
    monkeypatch.setattr(gui_bank, "pokaz_blad_domenowy", lambda okno, wyjatek: pokazane.append(wyjatek))
    _pytanie_o_mpp_z_przyciskiem(monkeypatch, "Anuluj")
    monkeypatch.setattr("eliczydlo.gui.screens.bank.QInputDialog.getText", lambda *a, **k: ("7:500,00", True))
    ekran, watek = _ekran_z_pozycja_do_przejrzenia(qtbot, tmp_path, pomost_zadan)
    try:
        ekran._przycisk_rozdziel_zakupu.click()

        assert ekran._zaslona.isVisibleTo(ekran)
        assert not ekran._przycisk_rozdziel_zakupu.isEnabled()
        qtbot.waitUntil(lambda: len(pokazane) == 1, timeout=5000)

        assert len(przekazane) == 1
        assert przekazane[0]["zaplata_mpp"] is None
        assert pokazane[0].kod == "bank.mpp_brak_odpowiedzi"
        assert not ekran._zaslona.isVisibleTo(ekran)
        assert ekran._przycisk_rozdziel_zakupu.isEnabled()
        assert ekran._przycisk_dopasuj.isEnabled()
        assert _liczba_przydzialow_zakupu(tmp_path) == 0
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_cofnij_brak_odblokowuje_ekran_i_pokazuje_powod(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Kliknięcie „Cofnij „brak dopasowania”” na pozycji bez takiego rozstrzygnięcia: prawdziwa domena odmawia,
    okno pokazuje powód. Ekran jest zajęty od kliknięcia i odblokowany po odmowie."""
    from eliczydlo.gui.screens import bank as gui_bank

    pokazane: list[BankError] = []
    monkeypatch.setattr(gui_bank, "pokaz_blad_domenowy", lambda okno, wyjatek: pokazane.append(wyjatek))
    monkeypatch.setattr("eliczydlo.gui.screens.bank.QInputDialog.getInt", lambda *a, **k: (1, True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    ekran, watek = _ekran_z_pozycja_do_przejrzenia(qtbot, tmp_path, pomost_zadan)
    try:
        ekran._przycisk_cofnij_brak.click()

        assert ekran._zaslona.isVisibleTo(ekran)
        assert not ekran._przycisk_dopasuj.isEnabled()
        qtbot.waitUntil(lambda: len(pokazane) == 1, timeout=5000)

        assert pokazane[0].kod == "bank.brak_dopasowania_nie_ma"
        assert not ekran._zaslona.isVisibleTo(ekran)
        assert ekran._przycisk_dopasuj.isEnabled()
        assert ekran._przycisk_rozdziel_zakupu.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_nie_zostawia_zapadki_i_cofniecie_nie_zdejmuje_cudzej_pozycji(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Odmowa rozdziału zostawiała w oknie numer pozycji „w trakcie”, a udane cofnięcie
    przypisania zdejmowało z listy tę pozycję, a nie swoją. Scenariusz: rozdział pozycji 7 odmawia (`_blad`), potem
    cofnięcie przypisania pozycji 9 idzie OK. Pozycja 7 musi zostać na liście, zapadka wyzerowana w obu drogach.
    Bez poprawki zapadka wskazuje pozycję 7 i zdejmuje ją z listy po udanym cofnięciu.
    """
    from eliczydlo.gui.screens import bank as ekran_bank

    cfg, watek, _sciezka = _uruchom_watek(qtbot, pomost_zadan, tmp_path, lambda conn: None)
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        monkeypatch.setattr(ekran_bank, "pokaz_blad_domenowy", lambda *_a, **_k: None)
        wyslane: list[str] = []
        monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)
        monkeypatch.setattr(ekran._kontekst, "wyslij", lambda _w, pol, *_a, **_k: wyslane.append(pol))
        monkeypatch.setattr("eliczydlo.gui.screens.bank.QInputDialog.getInt", lambda *_a, **_k: (9, True))
        monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)

        ekran._pozycja_w_trakcie_rozstrzygania = 7
        ekran._blad("rozdzial-7", RuntimeError("odmowa rozdziału"))
        assert ekran._pozycja_w_trakcie_rozstrzygania is None

        ekran._pozycja_w_trakcie_rozstrzygania = 7
        ekran._cofnij_przypisanie()
        assert ekran._pozycja_w_trakcie_rozstrzygania is None
        assert wyslane == [ekran_bank._POL_COFNIJ_PRZYPISANIE]
    finally:
        watek.zatrzymaj()
        watek.wait()


def _rozliczenia_w_bazie(sciezka_bazy) -> list[tuple]:
    polaczenie = db.polacz(sciezka_bazy)
    try:
        wiersze = polaczenie.execute(
            "SELECT id, rozrachunek_id, zapis_id, wyciag_pozycja_id FROM rozliczenie_rozrachunku ORDER BY id"
        )
        return [tuple(w) for w in wiersze.fetchall()]
    finally:
        polaczenie.close()


def test_rozlicz_rozrachunek_z_okna_zapisuje_wiersz_po_cofnieciu(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Sukces „Rozlicz rozrachunek…” z okna. Po domknięciu i cofnięciu rozliczenia wpłata 5350,00 zł wraca do
    ksiąg jako zapis rozliczający, a okno zapisuje rozliczenie na całą kwotę zobowiązania: wiersz w bazie się pojawia,
    rozrachunek jest zamknięty, a powiązanie z pozycją wyciągu zostaje puste (rozliczenie ręczne, bez wyciągu)."""
    from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki

    cfg_spolki = _cfg(tmp_path, "sp_zoo")
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _zobowiazanie_eur_w_spolce(cfg_spolki, conn, "-5350.00"),
        forma_prawna="sp_zoo",
    )
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        komunikaty = _nie_pokazuj_okien(monkeypatch)

        ekran._domknij_rozrachunki()
        qtbot.waitUntil(lambda: len(komunikaty) == 1, timeout=5000)
        _, rozrachunek_id, zapis_id, _ = _rozliczenia_w_bazie(sciezka_bazy)[0]
        polaczenie = db.polacz(sciezka_bazy)
        try:
            ksiegi_rozrachunki.cofnij_rozliczenie(polaczenie, rozliczenie_id=_rozliczenia_w_bazie(sciezka_bazy)[0][0])
            polaczenie.commit()
        finally:
            polaczenie.close()
        assert _rozliczenia_w_bazie(sciezka_bazy) == []

        odpowiedzi = iter([(rozrachunek_id, True), (zapis_id, True)])
        monkeypatch.setattr(QInputDialog, "getInt", lambda *_a, **_k: next(odpowiedzi))
        monkeypatch.setattr(QInputDialog, "getText", lambda *_a, **_k: ("", True))
        ekran._rozlicz_rozrachunek()
        qtbot.waitUntil(lambda: len(komunikaty) == 2, timeout=5000)

        assert komunikaty[-1].endswith("zapisane.")
        assert [w[1:] for w in _rozliczenia_w_bazie(sciezka_bazy)] == [(rozrachunek_id, zapis_id, None)]
        polaczenie = db.polacz(sciezka_bazy)
        try:
            assert ksiegi_rozrachunki.rozrachunek(polaczenie, rozrachunek_id).rozliczony
        finally:
            polaczenie.close()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_rozlicz_rozrachunek_z_okna_przekazuje_pozycje_wyciagu(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Okno „Rozlicz rozrachunek…” pyta o id pozycji wyciągu, tak jak strona i CLI, i przekazuje je do usługi.
    Podana pozycja idzie jako `wyciag_pozycja_id = 77`. Bez pytania domknięcie z wyciągu zaksięgowałoby tę
    wpłatę drugi raz."""
    from eliczydlo.gui import polecenia as gui_polecenia

    cfg_spolki = _cfg(tmp_path, "sp_zoo")
    cfg, watek, _sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _zobowiazanie_eur_w_spolce(cfg_spolki, conn, "-5350.00"),
        forma_prawna="sp_zoo",
    )
    przekazane: dict[str, object] = {}

    def _zapamietaj(cfg_, conn_, **kwargs):
        przekazane.update(kwargs)
        return 1

    monkeypatch.setattr(gui_polecenia, "rozlicz_rozrachunek", _zapamietaj)
    _nie_pokazuj_okien(monkeypatch)
    odpowiedzi_liczb = iter([(5, True), (9, True)])
    odpowiedzi_tekstu = iter([("77", True), ("", True)])
    monkeypatch.setattr(QInputDialog, "getInt", lambda *_a, **_k: next(odpowiedzi_liczb))
    monkeypatch.setattr(QInputDialog, "getText", lambda *_a, **_k: next(odpowiedzi_tekstu))
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)

        ekran._rozlicz_rozrachunek()
        qtbot.waitUntil(lambda: przekazane.get("wyciag_pozycja_id") == 77, timeout=5000)
        assert przekazane["rozrachunek_id"] == 5 and przekazane["zapis_id"] == 9
        assert przekazane["kwota"] is None
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_cofniecie_rozliczenia_z_okna_zdejmuje_wiersz(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Sukces „Cofnij rozliczenie…” z okna. Po domknięciu z wyciągu wiersz `rozliczenie_rozrachunku` istnieje;
    po cofnięciu znika, rozrachunek wraca do otwartych, a zapisy w księgach zostają (ich liczba bez zmian)."""
    from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki

    cfg_spolki = _cfg(tmp_path, "sp_zoo")
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _zobowiazanie_eur_w_spolce(cfg_spolki, conn, "-5350.00"),
        forma_prawna="sp_zoo",
    )
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        komunikaty = _nie_pokazuj_okien(monkeypatch)

        ekran._domknij_rozrachunki()
        qtbot.waitUntil(lambda: len(komunikaty) == 1, timeout=5000)
        rozliczenie_id, rozrachunek_id, _, _ = _rozliczenia_w_bazie(sciezka_bazy)[0]
        polaczenie = db.polacz(sciezka_bazy)
        try:
            dekrety_przed = polaczenie.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]
        finally:
            polaczenie.close()

        monkeypatch.setattr(QInputDialog, "getInt", lambda *_a, **_k: (rozliczenie_id, True))
        ekran._cofnij_rozliczenie()
        qtbot.waitUntil(lambda: len(komunikaty) == 2, timeout=5000)

        assert komunikaty[-1] == "Rozliczenie cofnięte; zapisy zostały bez zmian."
        assert _rozliczenia_w_bazie(sciezka_bazy) == []
        polaczenie = db.polacz(sciezka_bazy)
        try:
            assert not ksiegi_rozrachunki.rozrachunek(polaczenie, rozrachunek_id).rozliczony
            assert polaczenie.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
        finally:
            polaczenie.close()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_rozliczenia_z_okna_odblokowuje_przyciski(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Odmowa „Rozlicz rozrachunek…” i „Cofnij rozliczenie…” dla nieistniejących numerów: okno pokazuje komunikat
    z programu i zostawia przyciski czynne. Przed poprawką odmowy tych poleceń nie było w routerze błędów, więc
    ekran zostawał zablokowany na „Wczytywanie danych…” i nie pokazywał żadnego powodu."""
    from eliczydlo.gui.screens import bank as ekran_bank

    cfg_spolki = _cfg(tmp_path, "sp_zoo")
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _zobowiazanie_eur_w_spolce(cfg_spolki, conn, "-5350.00"),
        forma_prawna="sp_zoo",
    )
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        komunikaty = _nie_pokazuj_okien(monkeypatch)
        bledy: list[str] = []
        monkeypatch.setattr(ekran_bank, "pokaz_blad_domenowy", lambda _okno, wyjatek: bledy.append(str(wyjatek)))
        polaczenie = db.polacz(sciezka_bazy)
        try:
            rozrachunek_id = int(polaczenie.execute("SELECT id FROM rozrachunek").fetchone()[0])
        finally:
            polaczenie.close()

        odpowiedzi = iter([(rozrachunek_id, True), (999999, True)])
        monkeypatch.setattr(QInputDialog, "getInt", lambda *_a, **_k: next(odpowiedzi))
        monkeypatch.setattr(QInputDialog, "getText", lambda *_a, **_k: ("", True))
        ekran._rozlicz_rozrachunek()
        qtbot.waitUntil(lambda: len(bledy) == 1, timeout=5000)
        assert "999999" in bledy[0]
        assert ekran._przycisk_rozlicz.isEnabled()
        assert ekran._przycisk_cofnij_rozliczenie.isEnabled()

        monkeypatch.setattr(QInputDialog, "getInt", lambda *_a, **_k: (999999, True))
        ekran._cofnij_rozliczenie()
        qtbot.waitUntil(lambda: len(bledy) == 2, timeout=5000)
        assert "999999" in bledy[1]
        assert ekran._przycisk_rozlicz.isEnabled()
        assert ekran._przycisk_cofnij_rozliczenie.isEnabled()
        assert komunikaty == []
        assert _rozliczenia_w_bazie(sciezka_bazy) == []
    finally:
        watek.zatrzymaj()
        watek.wait()


def _zaplata_zakupu_bez_daty(conn: sqlite3.Connection) -> None:
    """Zapłata 24 600,00 zł dopasowana do faktury zakupu bez daty zlecenia przelewu, jak zostawia dopasowanie."""
    from tests.test_bank_108g_status import NIP_A, _zakup
    from tests.test_bank_dopasowanie import _rachunek_wlasny

    _rachunek_wlasny(conn, "PL00", "PLN")
    faktura_id = _zakup(conn, nr_ksef="KSEF-BEZ-ZL", numer="FZ/BEZ-ZL", nip=NIP_A)
    pozycja_id = _dodaj_pozycje_wyciagu(
        conn, data_waluty="2027-01-05", kwota="-24600.00", opis="Przelew za FZ/BEZ-ZL"
    )
    conn.execute("UPDATE wyciag_pozycja SET faktura_zakupu_id = ? WHERE id = ?", (faktura_id, pozycja_id))
    conn.commit()


def test_ustaw_date_zlecenia_z_ekranu_wola_polecenie_z_pozycja_i_data(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Ekran pokazuje zapłatę za fakturę zakupu bez daty zlecenia. Przycisk „Ustaw datę zlecenia…” jest
    wyłączony bez zaznaczenia i w trakcie zlecenia, a po wpisaniu daty woła `polecenia.ustaw_date_zlecenia` z tą
    pozycją i tą datą."""
    from eliczydlo.gui.screens import bank as ekran_bank

    przekazane: dict[str, object] = {}

    def _zapamietaj(cfg_, conn_, pozycja_id, **kwargs):
        przekazane.update(kwargs)
        przekazane["pozycja_id"] = pozycja_id
        return None

    class _DataZlecenia:
        @staticmethod
        def getText(*_args, **_kwargs):
            return ("2027-01-04", True)

    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _zaplata_zakupu_bez_daty)
    monkeypatch.setattr(polecenia, "ustaw_date_zlecenia", _zapamietaj)
    monkeypatch.setattr(ekran_bank, "QInputDialog", _DataZlecenia)
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_bez_daty.rowCount() == 1, timeout=5000)
        assert ekran._tabela_bez_daty.item(0, 2).text() == "Przelew za FZ/BEZ-ZL"
        assert not ekran._przycisk_data_zlecenia.isEnabled()

        ekran._tabela_bez_daty.selectRow(0)
        assert ekran._przycisk_data_zlecenia.isEnabled()
        ekran._ustaw_zajety(True)
        assert not ekran._przycisk_data_zlecenia.isEnabled()
        ekran._ustaw_zajety(False)
        assert ekran._przycisk_data_zlecenia.isEnabled()

        pozycja_id = ekran._zaplaty_bez_daty[0].pozycja_id
        ekran._ustaw_date_zlecenia()
        qtbot.waitUntil(lambda: przekazane.get("data_zlecenia") == "2027-01-04", timeout=5000)
        assert przekazane["pozycja_id"] == pozycja_id
    finally:
        watek.zatrzymaj()
        watek.wait()


def _okno_rozstrzygniecia_bez_kandydata(qtbot, monkeypatch, *, rodzaj, id_faktury="", mpp=None, kurs=""):
    """Okno rozstrzygnięcia pozycji bez podpowiedzi, z odpowiedziami zaznaczonymi jak u właściciela.
    `rodzaj` to zaznaczony radiobutton („sprzedaz”, „zakup”, „brak” albo None), `mpp` to „tak”, „nie” albo None.
    Modalnego `exec` nikt nie woła: testuje się `_sprobuj_zaakceptowac` i jego wyniki. Zwraca okno i listę
    tytułów ostrzeżeń."""
    okno = _DialogRozstrzygniecia(
        WierszDoPrzejrzenia(pozycja_id=7, kwota=Decimal("-500.00"), opis="przelew za fakture", kandydat=None)
    )
    qtbot.addWidget(okno)
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a[1]) or QMessageBox.StandardButton.Ok
    )
    radiobuttony = {"sprzedaz": okno._rb_sprzedaz, "zakup": okno._rb_zakup, "brak": okno._rb_brak}
    if rodzaj is not None:
        radiobuttony[rodzaj].setChecked(True)
    if rodzaj == "sprzedaz":
        okno._pole_sprzedaz.setText(id_faktury)
    if rodzaj == "zakup":
        okno._pole_zakup.setText(id_faktury)
    if mpp is not None:
        (okno._rb_mpp_tak if mpp == "tak" else okno._rb_mpp_nie).setChecked(True)
    okno._pole_kurs.setText(kurs)
    return okno, ostrzezenia


@pytest.mark.parametrize(
    ("rodzaj", "id_faktury", "mpp", "kurs", "wybor", "mpp_oczekiwane", "kurs_oczekiwany"),
    [
        # Zakup z odpowiedzią o MPP i kursem: odpowiedź „tak” idzie jako True, kurs bez zmian.
        ("zakup", "1", "tak", "4,2500", ("zakup", 1), True, "4,2500"),
        ("zakup", "1", "nie", "", ("zakup", 1), False, None),
        # Brak zaznaczonej odpowiedzi o MPP to None, nie domyślne False.
        ("zakup", "1", None, "", ("zakup", 1), None, None),
        # MPP dotyczy tylko zakupu: przy sprzedaży zaznaczone „tak” nie daje odpowiedzi.
        ("sprzedaz", "2", "tak", "", ("sprzedaz", 2), None, None),
        # Przy braku dopasowania kurs z pola nie trafia do wyniku.
        ("brak", "", "tak", "4,2500", ("brak", None), None, None),
    ],
)
def test_rozstrzygniecie_oddaje_wybor_mpp_i_kurs_z_zaznaczonego_okna(
    qtbot, monkeypatch, rodzaj, id_faktury, mpp, kurs, wybor, mpp_oczekiwane, kurs_oczekiwany
):
    okno, ostrzezenia = _okno_rozstrzygniecia_bez_kandydata(
        qtbot, monkeypatch, rodzaj=rodzaj, id_faktury=id_faktury, mpp=mpp, kurs=kurs
    )
    with qtbot.waitSignal(okno.accepted, timeout=1000):
        okno._sprobuj_zaakceptowac()

    assert ostrzezenia == []
    assert okno.wybor() == wybor
    assert okno.mpp() is mpp_oczekiwane
    assert okno.kurs() == kurs_oczekiwany


def test_rozstrzygniecie_bez_zaznaczonego_wyboru_nie_zamyka_okna(qtbot, monkeypatch):
    okno, ostrzezenia = _okno_rozstrzygniecia_bez_kandydata(qtbot, monkeypatch, rodzaj=None)
    with qtbot.assertNotEmitted(okno.accepted):
        okno._sprobuj_zaakceptowac()

    assert ostrzezenia == ["Brak wyboru"]


def test_rozstrzygniecie_zakupu_z_nieliczbowym_id_nie_zamyka_okna(qtbot, monkeypatch):
    okno, ostrzezenia = _okno_rozstrzygniecia_bez_kandydata(
        qtbot, monkeypatch, rodzaj="zakup", id_faktury="faktura", mpp="tak"
    )
    with qtbot.assertNotEmitted(okno.accepted):
        okno._sprobuj_zaakceptowac()

    assert ostrzezenia == ["Nieprawidłowy id"]


def test_podmiot_zmieniony_czysci_wszystkie_listy_ekranu(qtbot, tmp_path, pomost_zadan):
    """Przełączenie podmiotu zabiera każdą listę, z której przyciski biorą `pozycja_id` albo id wiersza do zapisu:
    do przejrzenia, propozycje, decyzje, reguły, rozjazdy sald i różnice kursowe. Listy wypełnia sam ekran jego
    własnymi `_ustaw_*` (te same, które wstawiają dane z odczytu), więc test nie zależy od łańcucha usług.
    Bez czyszczenia w `_podmiot_zmieniony` któraś asercja poniżej jest czerwona."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)

        ekran._ustaw_do_przejrzenia(
            (WierszDoPrzejrzenia(pozycja_id=1, kwota=Decimal("-500.00"), opis="przelew za fakture", kandydat=None),)
        )
        ekran._ustaw_propozycje(
            (
                PropozycjaWpisu(
                    pozycja_id=2,
                    rodzaj="podatek",
                    rodzaj_wplaty=None,
                    okres="2026-11",
                    kwota=Decimal("100.00"),
                    data_wplaty="2026-12-10",
                    opis="PODATEK",
                    uzasadnienie="mikrorachunek",
                ),
            )
        )
        ekran._ustaw_decyzje(
            (
                DecyzjaPropozycji(
                    pozycja_id=3,
                    data="2026-12-10",
                    kwota=Decimal("100.00"),
                    opis="ZUS",
                    decyzja="odrzucona",
                    rodzaj=None,
                    okres=None,
                    wplaty=(),
                ),
            )
        )
        ekran._ustaw_reguly(
            (Regula(regula_id=1, wzorzec="prowizja", rodzaj="prowizja", etykieta="Prowizja", aktywna=True),)
        )
        ekran._ustaw_salda(
            (
                RozjazdSalda(
                    wyciag_id=4,
                    poprzedni_wyciag_id=5,
                    rachunek_wlasny=RACHUNEK_WLASNY_CSV,
                    numer="2",
                    data_zamkniecia="2026-11-30",
                    saldo_otwarcia=Decimal("10.00"),
                    saldo_zamkniecia=Decimal("9.00"),
                    roznica=Decimal("1.00"),
                    opis="Otwarcie różni się od zamknięcia poprzedniego wyciągu o 1,00 zł.",
                    waluta="PLN",
                    roznica_tekst="1,00 PLN",
                ),
            )
        )
        ekran._ustaw_roznice(
            (
                WierszDoPoprawy(
                    roznica_id=6,
                    pozycja_id=7,
                    typ="zakup",
                    numer_faktury="FV/1/2026",
                    waluta="EUR",
                    brutto=Decimal("1000.00"),
                    data_platnosci=date(2026, 12, 10),
                    kwota_waluty=Decimal("1000.00"),
                    poprawialny=True,
                ),
            )
        )

        listy = (
            ekran._do_przejrzenia,
            ekran._propozycje,
            ekran._decyzje,
            ekran._reguly,
            ekran._rozjazdy,
            ekran._wiersze_roznic,
        )
        tabele = (
            ekran._tabela_do_przejrzenia,
            ekran._tabela_propozycji,
            ekran._tabela_decyzji,
            ekran._tabela_regul,
            ekran._tabela_sald,
            ekran._tabela_roznic,
        )
        assert all(len(lista) == 1 for lista in listy)
        assert all(tabela.rowCount() == 1 for tabela in tabele)

        ekran._podmiot_zmieniony(NIP_TESTOWY)

        # `listy` to krotka wartości sprzed zmiany (tuple są niezmienne), więc czyta się atrybuty na nowo.
        po_zmianie = (
            ekran._do_przejrzenia,
            ekran._propozycje,
            ekran._decyzje,
            ekran._reguly,
            ekran._rozjazdy,
            ekran._wiersze_roznic,
        )
        assert all(lista == () for lista in po_zmianie)
        assert all(tabela.rowCount() == 0 for tabela in tabele)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ustaw_date_zlecenia_z_ekranu_zapisuje_date_i_odswieza_liste(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Okno zapisuje datę tą samą usługą co CLI: pozycja dostaje `data_zlecenia`, a po zapisie lista jest pusta."""
    from eliczydlo.gui.screens import bank as ekran_bank

    class _DataZlecenia:
        @staticmethod
        def getText(*_args, **_kwargs):
            return ("2027-01-04", True)

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _zaplata_zakupu_bez_daty)
    monkeypatch.setattr(ekran_bank, "QInputDialog", _DataZlecenia)
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_bez_daty.rowCount() == 1, timeout=5000)

        ekran._tabela_bez_daty.selectRow(0)
        ekran._ustaw_date_zlecenia()
        qtbot.waitUntil(lambda: ekran._tabela_bez_daty.rowCount() == 0, timeout=5000)

        conn = db.polacz(sciezka_bazy)
        try:
            zapisana = conn.execute(
                "SELECT data_zlecenia FROM wyciag_pozycja WHERE opis = 'Przelew za FZ/BEZ-ZL'"
            ).fetchone()[0]
        finally:
            conn.close()
        assert zapisana == "2027-01-04"
    finally:
        watek.zatrzymaj()
        watek.wait()


def _stan_roznic_jak_w_testach_roznic(conn: sqlite3.Connection) -> None:
    """Remanent początkowy i rachunek w złotych jak w `conn` z test_bank_roznice_kursowe, potem stan po migracji 0280."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    _rachunek(conn, "PL0", "PLN")
    _stan_sprzed_poprawki(conn)


def test_roznice_kursowe_z_watku_bazy_pokazuja_wiersz_i_poprawka_przelicza_kpir(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Ekran Bank czyta różnice kursowe przez wątek bazy, tak jak strona i CLI. Stan po migracji 0280: faktura
    zakupu 1000,00 EUR (netto po kursie NBP 4310,00 zł) i zapłata 2100,00 zł z konta w złotych z kwotą w walucie
    1000,00 EUR. Wiersz ma się pokazać bez okna błędu, a „Popraw kwotę…” ma się włączyć.
    Poprawka na 500,00 EUR: część NBP 4310,00 x 500 / 1000 = 2155,00 zł, różnica 2100,00 - 2155,00 = -55,00 zł,
    czyli przychód 55,00 zł w kol. 10. Stary wpis 2210,00 zł idzie w storno: kol. 10 to 2210 - 2210 + 55 = 55,00 zł."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, przygotuj=_stan_roznic_jak_w_testach_roznic
    )
    bledy: list[BaseException] = []
    okna: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.bank.pokaz_blad_domenowy", lambda rodzic, wyjatek: bledy.append(wyjatek)
    )
    for metoda in ("warning", "critical", "information"):
        monkeypatch.setattr(QMessageBox, metoda, lambda *a, _m=metoda, **k: okna.append(_m))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: okna.append("exec") or 0)
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        ekran._pole_okres.setText(OKRES)
        ekran._pokaz()
        qtbot.waitUntil(lambda: ekran._tabela_roznic.rowCount() == 1, timeout=5000)
        assert ekran._tabela_roznic.item(0, 3).text() == "1000.00 EUR"

        ekran._tabela_roznic.selectRow(0)
        assert ekran._przycisk_popraw_roznice.isEnabled()

        monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("500.00", True))
        ekran._popraw_roznice()
        qtbot.waitUntil(lambda: ekran._tabela_roznic.item(0, 3).text() == "500.00 EUR", timeout=5000)

        conn = db.polacz(sciezka_bazy)
        try:
            roznice = conn.execute(
                "SELECT kwota_waluty, wartosc_nbp_pln, wartosc_platnosci_pln FROM roznica_kursowa"
            ).fetchall()
            kol10 = [
                Decimal(k)
                for (k,) in conn.execute(
                    "SELECT kol10_pozostale_przychody FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny' ORDER BY id"
                )
            ]
        finally:
            conn.close()
        assert [tuple(r) for r in roznice] == [("500.00", "2155.00", "2100.00")]
        assert kol10 == [Decimal("2210"), Decimal("-2210"), Decimal("55")]
        assert bledy == []
        assert okna == []
    finally:
        watek.zatrzymaj()
        watek.wait()


def _zaplata_zakupu_bez_mpp(conn: sqlite3.Connection) -> int:
    """Zapłata 24 600,00 zł dopasowana do faktury zakupu bez znacznika MPP, jak zostawia dopasowanie automatyczne
    (`zaplata_mpp` NULL). Zwraca id pozycji wyciągu."""
    from tests.test_bank_108g_status import NIP_A, _zakup
    from tests.test_bank_dopasowanie import _rachunek_wlasny

    _rachunek_wlasny(conn, "PL00", "PLN")
    faktura_id = _zakup(conn, nr_ksef="KSEF-BEZ-MPP", numer="FZ/BEZ-MPP", nip=NIP_A)
    pozycja_id = _dodaj_pozycje_wyciagu(conn, data_waluty="2027-01-05", kwota="-24600.00", opis="Przelew za FZ/BEZ-MPP")
    conn.execute("UPDATE wyciag_pozycja SET faktura_zakupu_id = ? WHERE id = ?", (faktura_id, pozycja_id))
    conn.commit()
    return pozycja_id


def test_znacznik_mpp_z_ekranu_zapisuje_tak_i_zdejmuje_zaplate_z_listy(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Okno: zapłata bez znacznika MPP jest na liście, a odpowiedź „tak” w pytaniu woła `polecenia.ustaw_znacznik_mpp`
    z id pozycji i `zaplata_mpp=True`. Po zapisie lista jest pusta, a w bazie stoi `zaplata_mpp = 1`."""
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _zaplata_zakupu_bez_mpp)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_bez_mpp.rowCount() == 1, timeout=5000)

        ekran._tabela_bez_mpp.selectRow(0)
        ekran._ustaw_znacznik_mpp()
        qtbot.waitUntil(lambda: ekran._tabela_bez_mpp.rowCount() == 0, timeout=5000)

        conn = db.polacz(sciezka_bazy)
        try:
            zapisany = conn.execute(
                "SELECT zaplata_mpp FROM wyciag_pozycja WHERE opis = 'Przelew za FZ/BEZ-MPP'"
            ).fetchone()[0]
        finally:
            conn.close()
        assert zapisany == 1
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_znacznik_mpp_odmowa_odblokowuje_przycisk(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Okno: odmowa domeny (zapłata bez faktury zakupu) zostawia zapłatę na liście i odblokowuje przycisk, bo router
    błędów wywołuje `_blad` i zwalnia zajętość. Bez tego przycisk zostałby wyłączony na stałe."""
    cfg, watek, _sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _zaplata_zakupu_bez_mpp)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    okna_bledu: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda self: okna_bledu.append(self.text()) or QMessageBox.StandardButton.Ok
    )

    def _odmowa(*_args, **_kwargs):
        raise BankError("Odmowa testowa.", kod="bank.mpp_nie_dotyczy")

    monkeypatch.setattr(polecenia, "ustaw_znacznik_mpp", _odmowa)
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_bez_mpp.rowCount() == 1, timeout=5000)

        ekran._tabela_bez_mpp.selectRow(0)
        ekran._ustaw_znacznik_mpp()
        qtbot.waitUntil(lambda: len(okna_bledu) == 1, timeout=5000)
        qtbot.waitUntil(lambda: ekran._przycisk_znacznik_mpp.isEnabled(), timeout=5000)

        assert ekran._tabela_bez_mpp.rowCount() == 1
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_znacznik_mpp_anulowanie_pytania_nic_nie_zapisuje(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Okno zamknięte bez odpowiedzi (Esc albo „Anuluj”) nie może zapisać „nie”: polecenie w ogóle nie idzie."""
    cfg, watek, _sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _zaplata_zakupu_bez_mpp)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Cancel)
    wyslane: list[object] = []
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_bez_mpp.rowCount() == 1, timeout=5000)

        ekran._tabela_bez_mpp.selectRow(0)
        monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(a))
        ekran._ustaw_znacznik_mpp()

        assert wyslane == []
    finally:
        watek.zatrzymaj()
        watek.wait()


@pytest.mark.parametrize(
    ("ile", "do_przejrzenia", "propozycje"),
    [
        (1, "1 pozycja czeka", "1 propozycja czeka"),
        (2, "2 pozycje czekają", "2 propozycje czekają"),
        (5, "5 pozycji czeka", "5 propozycji czeka"),
        (12, "12 pozycji czeka", "12 propozycji czeka"),
        (22, "22 pozycje czekają", "22 propozycje czekają"),
    ],
)
def test_etykiety_banku_odmieniaja_liczbe_po_polsku(
    qtbot, tmp_path, pomost_zadan, ile, do_przejrzenia, propozycje
):
    """Etykiety nad listami Banku: pozycje do ręcznego rozstrzygnięcia i propozycje wpisów. Liczba 1 ma formy
    pojedyncze, 2 i 22 formy „czekają”, a 5, 12 dopełniacz mnogi. Przed poprawką przy 22 pozycjach pisało się
    „22 pozycji czeka”, a przy 2 propozycjach „2 propozycji czeka na decyzję”."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranBank(cfg, watek)
        qtbot.addWidget(ekran)
        ekran._ustaw_do_przejrzenia(
            tuple(
                WierszDoPrzejrzenia(pozycja_id=n, kwota=Decimal("-500.00"), opis="przelew za fakture", kandydat=None)
                for n in range(1, ile + 1)
            )
        )
        ekran._ustaw_propozycje(
            tuple(
                PropozycjaWpisu(
                    pozycja_id=n,
                    rodzaj="podatek",
                    rodzaj_wplaty=None,
                    okres="2026-11",
                    kwota=Decimal("100.00"),
                    data_wplaty="2026-12-10",
                    opis="PODATEK",
                    uzasadnienie="mikrorachunek",
                )
                for n in range(1, ile + 1)
            )
        )

        assert ekran._etykieta_do_przejrzenia.text().startswith(f"{do_przejrzenia} na ręczne rozstrzygnięcie.")
        assert ekran._etykieta_propozycji.text().startswith(f"{propozycje} na decyzję.")
    finally:
        watek.zatrzymaj()
        watek.wait()


@pytest.mark.parametrize("identyfikator", [_POL_DATA_ZLECENIA, _POL_ZNACZNIK_MPP])
def test_ostrzezenie_eksportu_po_dacie_zlecenia_i_znaczniku_mpp_ma_tytul_dopasowanie(
    qtbot, watek_gotowy, monkeypatch, identyfikator
):
    # Zapis w bazie jest, a plik wyciągów nie powstał: okno ma to pokazać, nie przełknąć.
    cfg, watek, _ = watek_gotowy
    tytuly: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, tytul, tekst, *a, **kw: tytuly.append(tytul))

    ekran = EkranBank(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)
    monkeypatch.setattr(ekran, "_ustaw_zajety", lambda *_: None)
    monkeypatch.setattr(ekran, "_pokaz", lambda: None)

    ekran._wynik_gotowy(
        identyfikator,
        WynikRozstrzygniecia(
            eksport=[],
            uwagi="",
            ostrzezenia=["Zapis jest w bazie, ale plik wyciągów nie powstał (zablokowany). Uruchom bank eksportuj."],
        ),
    )

    assert tytuly == ["Dopasowanie: do sprawdzenia"]


def test_po_bledzie_pliku_wyciagow_ekran_pokazuje_ostrzezenie_i_odswieza_widok(
    qtbot, watek_gotowy, kontekst, monkeypatch
):
    """Zapis przypisania jest w bazie, a plik wyciągów nie powstał, bo zablokował go arkusz (PermissionError z eksportu).
    Droga idzie od błędu pliku przez usługę (`zatwierdz_dopasowanie`) do ekranu: ekran pokazuje jedno ostrzeżenie z
    „bank eksportuj” i odświeża widok, żeby pozycja z zapisem nie wyglądała na nierozliczoną. Usługa łapie błąd pliku
    już w `eksportuj_po_zapisie`, więc test pilnuje tej drogi przed regresją, a nie naprawia brak obsługi."""
    from eliczydlo.bank import eksport as bank_eksport
    from eliczydlo.gui.screens.bank import _POL_ROZSTRZYGNIJ
    from eliczydlo.uslugi import bank as uslugi_bank

    cfg, watek, _ = watek_gotowy
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        _rachunek_wlasny(conn, "PL0", "PLN")
        faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
        pozycja_id = _dodaj_pozycje(
            conn, data_waluty=f"{OKRES}-10", kwota=Decimal("1230.00"), opis="wpłata bez tytułu"
        )

        def _zablokowany(_conn, _rok, _sciezka):
            raise PermissionError("plik otwarty w arkuszu")

        monkeypatch.setattr(bank_eksport, "eksportuj_wyciagi", _zablokowany)
        wynik = uslugi_bank.zatwierdz_dopasowanie(
            cfg, conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kontekst=kontekst
        )
    finally:
        conn.close()

    ostrzezenia_okien: list[str] = []
    odswiezenia: list[bool] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, tytul, tekst, *a, **kw: ostrzezenia_okien.append(tekst))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: None)

    ekran = EkranBank(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)
    monkeypatch.setattr(ekran, "_ustaw_zajety", lambda *_: None)
    monkeypatch.setattr(ekran, "_po_rozstrzygnieciu", lambda: odswiezenia.append(True))

    ekran._wynik_gotowy(_POL_ROZSTRZYGNIJ, wynik)

    assert len(ostrzezenia_okien) == 1
    assert "bank eksportuj" in ostrzezenia_okien[0]
    assert odswiezenia == [True]


def test_ostrzezenie_eksportu_po_poprawie_roznicy_ma_tytul_dopasowanie_a_kwota_zostaje_przy_roznicy(
    qtbot, watek_gotowy, monkeypatch
):
    cfg, watek, _ = watek_gotowy
    tytuly: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda parent, tytul, tekst, *a, **kw: tytuly.append(tytul))

    ekran = EkranBank(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)
    monkeypatch.setattr(ekran, "_ustaw_zajety", lambda *_: None)
    monkeypatch.setattr(ekran, "_pokaz", lambda: None)

    ekran._wynik_gotowy(
        _POL_ROZNICA_POPRAW,
        WynikPoprawyRoznicy(
            zmieniono=True,
            eksport=[],
            ostrzezenia=(
                "Zapłata z 2026-12-30 jest przed fakturą",
                "Zapis jest w bazie, ale plik KPiR za 2027 nie powstał (zablokowany).",
            ),
        ),
    )

    assert tytuly == ["Różnica kursowa", "Dopasowanie: do sprawdzenia"]


def test_ostrzezenie_po_poprawie_roznicy_ma_tytul_roznica_kursowa(qtbot, watek_gotowy, monkeypatch):
    # Po poprawie kwoty zdanie o zapłacie (także o przedpłacie, która nie jest środkiem trwałym) idzie pod tytułem
    # „Różnica kursowa”. Tytuł „Zapłata za środek trwały” mylił przy zakupie, który środkiem nie jest.
    cfg, watek, _ = watek_gotowy
    tytuly: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda parent, tytul, tekst, *a, **kw: tytuly.append(tytul))

    ekran = EkranBank(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)
    monkeypatch.setattr(ekran, "_ustaw_zajety", lambda *_: None)
    monkeypatch.setattr(ekran, "_pokaz", lambda: None)

    ekran._wynik_gotowy(
        _POL_ROZNICA_POPRAW,
        WynikPoprawyRoznicy(zmieniono=True, eksport=[], ostrzezenia=("Zapłata z 2026-12-30 jest przed fakturą",)),
    )

    assert tytuly == ["Różnica kursowa"]
