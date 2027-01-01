"""Skrzynka pracy, dwie sekcje: przekształcenie w spółkę (tylko baza spółki) oraz lista okresów
zawieszenia z usuwaniem po potwierdzeniu (obie bazy).

Ekran przez wątek roboczy, dane w bazie tymczasowej. Test sprawdza wiersz w bazie i widoczność
kontrolki, nie tylko to, że funkcja została wołana."""

from __future__ import annotations

from datetime import date

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog, QMessageBox  # noqa: E402

from eliczydlo.core import db  # noqa: E402
from eliczydlo.core.config import Konfiguracja  # noqa: E402
from eliczydlo.gui import zakonczenie_dzialalnosci as ekran_zakonczenia  # noqa: E402
from eliczydlo.gui.screens import skrzynka as ekran_skrzynki  # noqa: E402
from eliczydlo.gui.screens.remanenty import EkranRemanenty  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from eliczydlo.uslugi.skrzynka import KATEGORIE, Skrzynka  # noqa: E402
from tests.stare_fikstury import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, oznacz_podmiot  # noqa: E402

WPIS = date(2027, 7, 1)
ROK = 2027


def _cfg(tmp_path, forma_prawna: str, nip: str) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa firma", "nip": nip, "forma_prawna": forma_prawna},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db", "biezace": "biezace"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def uruchom_watek(qtbot, pomost_zadan, tmp_path):
    """Wątek bazy ze świeżą bazą. `przygotuj` dostaje połączenie przed startem wątku."""
    watki: list[WatekBazy] = []

    def fabryka(cfg: Konfiguracja, przygotuj=None):
        sciezka_bazy = tmp_path / "test.db"
        conn_setup = db.polacz(sciezka_bazy)
        db.migruj(conn_setup)
        oznacz_podmiot(conn_setup, nip=cfg.firma_nip)
        if przygotuj is not None:
            przygotuj(conn_setup)
        conn_setup.close()
        watek = WatekBazy(cfg, sciezka_bazy)
        pomost_zadan.sledz(watek)
        with qtbot.waitSignal(watek.gotowy, timeout=5000):
            watek.start()
        watki.append(watek)
        return watek

    yield fabryka
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _liczba(tmp_path, zapytanie: str) -> int:
    conn = db.polacz(tmp_path / "test.db")
    try:
        return conn.execute(zapytanie).fetchone()[0]
    finally:
        conn.close()


def _wiersze(tmp_path, zapytanie: str) -> list[tuple]:
    conn = db.polacz(tmp_path / "test.db")
    try:
        return [tuple(w) for w in conn.execute(zapytanie).fetchall()]
    finally:
        conn.close()


def _skrzynka(qtbot, cfg, watek) -> ekran_skrzynki.EkranSkrzynka:
    ekran = ekran_skrzynki.EkranSkrzynka(cfg, watek)
    qtbot.addWidget(ekran)
    return ekran


TYTUL_TERMINU = "Otwarcie ksiąg spółki po przekształceniu"


def _odczekaj_skrzynke(qtbot, pomost_zadan, ekran) -> None:
    """Skrzynka, lista zawieszeń i stan sekcji przekształcenia: trzy odpowiedzi wątku przed asercjami."""
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_skrzynki._POL_SKRZYNKA,
        ekran_skrzynki._POL_ZAWIESZENIA,
        ekran._przeksztalcenie._id(ekran_zakonczenia._POL_PRZ_STAN),
    ):
        ekran.odswiez()
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)


def _tytuly_tabeli(ekran) -> list[str]:
    return [ekran._tabela.item(wiersz, 1).text() for wiersz in range(ekran._tabela.rowCount())]


def _potwierdz_zapis_wpisu(monkeypatch) -> None:
    monkeypatch.setattr(ekran_zakonczenia._DialogDaty, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(ekran_zakonczenia._DialogDaty, "data", lambda self: WPIS)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)


# --- przekształcenie: widoczność i zapis ---


@pytest.mark.parametrize(
    ("forma_prawna", "nip", "widoczna"),
    [("sp_zoo", NIP_TESTOWY_SPOLKA, True), ("jdg", NIP_TESTOWY, False)],
)
def test_sekcja_przeksztalcenia_jest_tylko_w_bazie_spolki(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, forma_prawna, nip, widoczna
):
    cfg = _cfg(tmp_path, forma_prawna, nip)
    watek = uruchom_watek(cfg)
    ekran = _skrzynka(qtbot, cfg, watek)

    assert (not ekran._przeksztalcenie.isHidden()) is widoczna


def test_wpis_przeksztalcenia_z_skrzynki_zapisuje_date_w_bazie_spolki(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    """Zapis z sekcji na Skrzynce idzie tą samą usługą co Remanenty i CLI: wiersz w `przeksztalcenie`
    i wpis w dzienniku. Remanenty działa obok na tym samym wątku, więc ich identyfikatory są różne."""
    cfg = _cfg(tmp_path, "sp_zoo", NIP_TESTOWY_SPOLKA)
    watek = uruchom_watek(cfg)
    ekran = _skrzynka(qtbot, cfg, watek)
    remanenty = EkranRemanenty(cfg, watek)
    qtbot.addWidget(remanenty)

    with pomost_zadan.czekaj_na(qtbot, ekran._przeksztalcenie._id(ekran_zakonczenia._POL_PRZ_STAN)):
        ekran._przeksztalcenie.odswiez()
    monkeypatch.setattr(ekran_zakonczenia._DialogDaty, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(ekran_zakonczenia._DialogDaty, "data", lambda self: WPIS)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)

    with pomost_zadan.czekaj_na(qtbot, ekran._przeksztalcenie._id(ekran_zakonczenia._POL_PRZ_ZAPISZ)):
        ekran._przeksztalcenie._zapisz_wpis()

    assert _wiersze(tmp_path, "SELECT data_wpisu_krs FROM przeksztalcenie") == [("2027-07-01",)]
    assert _liczba(tmp_path, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'przeksztalcenie'") == 1
    assert remanenty._przeksztalcenie._id(ekran_zakonczenia._POL_PRZ_STAN) != ekran._przeksztalcenie._id(
        ekran_zakonczenia._POL_PRZ_STAN
    )


def test_sekcja_przeksztalcenia_na_skrzynce_zapisuje_wpis_przyciskiem_i_pokazuje_stan(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    """Okno Skrzynki podpina sekcję: stan czyta się przy „Pokaż”, przycisk „Zapisz” działa, a po zapisie
    opis pokazuje datę i przycisk jest wyłączony."""
    cfg = _cfg(tmp_path, "sp_zoo", NIP_TESTOWY_SPOLKA)
    watek = uruchom_watek(cfg)
    ekran = _skrzynka(qtbot, cfg, watek)
    sekcja = ekran._przeksztalcenie
    _odczekaj_skrzynke(qtbot, pomost_zadan, ekran)
    assert "Brak wpisu przekształcenia" in sekcja._opis.text()
    assert sekcja._przycisk_zapisz.isEnabled()

    _potwierdz_zapis_wpisu(monkeypatch)
    with pomost_zadan.czekaj_na(qtbot, sekcja._id(ekran_zakonczenia._POL_PRZ_ZAPISZ)):
        sekcja._przycisk_zapisz.click()

    qtbot.waitUntil(lambda: "Wpis do KRS: 2027-07-01" in sekcja._opis.text(), timeout=5000)
    assert not sekcja._przycisk_zapisz.isEnabled()
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)


def test_po_zapisie_wpisu_termin_otwarcia_ksiag_jest_na_liscie_bez_pokazania(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    """Zapis z sekcji przelicza skrzynkę: pozycja terminu pojawia się w tabeli od razu, bez „Pokaż”."""
    cfg = _cfg(tmp_path, "sp_zoo", NIP_TESTOWY_SPOLKA)
    watek = uruchom_watek(cfg)
    ekran = _skrzynka(qtbot, cfg, watek)
    sekcja = ekran._przeksztalcenie
    _odczekaj_skrzynke(qtbot, pomost_zadan, ekran)
    assert TYTUL_TERMINU not in _tytuly_tabeli(ekran)

    _potwierdz_zapis_wpisu(monkeypatch)
    with pomost_zadan.czekaj_na(qtbot, sekcja._id(ekran_zakonczenia._POL_PRZ_ZAPISZ)):
        sekcja._zapisz_wpis()
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)

    assert TYTUL_TERMINU in _tytuly_tabeli(ekran)


# --- zawieszenie: lista i usuwanie ---


def _wpis_zawieszenia(conn) -> None:
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa, rejestr) VALUES (?, ?, ?, ?)",
        ("2027-02-01", "2027-03-31", "wpis KRS 1/2027", "krs"),
    )
    conn.commit()


def _odczekaj_liste(qtbot, pomost_zadan, ekran) -> None:
    with pomost_zadan.czekaj_na(qtbot, ekran_skrzynki._POL_ZAWIESZENIA):
        ekran.odswiez()
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)


def test_lista_zawieszen_pokazuje_wpisany_okres_spolki(qtbot, tmp_path, pomost_zadan, uruchom_watek):
    cfg = _cfg(tmp_path, "sp_zoo", NIP_TESTOWY_SPOLKA)
    watek = uruchom_watek(cfg, przygotuj=_wpis_zawieszenia)
    ekran = _skrzynka(qtbot, cfg, watek)

    _odczekaj_liste(qtbot, pomost_zadan, ekran)

    assert ekran._tabela_zawieszen.rowCount() == 1
    assert ekran._tabela_zawieszen.item(0, 1).text() == "2027-02-01"
    assert ekran._tabela_zawieszen.item(0, 2).text() == "2027-03-31"
    assert ekran._tabela_zawieszen.item(0, 3).text() == "wpis KRS 1/2027"
    assert ekran._zawieszenia_puste.isHidden()


def test_usuniecie_zawieszenia_po_potwierdzeniu_kasuje_wiersz(qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch):
    cfg = _cfg(tmp_path, "sp_zoo", NIP_TESTOWY_SPOLKA)
    watek = uruchom_watek(cfg, przygotuj=_wpis_zawieszenia)
    ekran = _skrzynka(qtbot, cfg, watek)
    _odczekaj_liste(qtbot, pomost_zadan, ekran)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)

    ekran._tabela_zawieszen.selectRow(0)
    assert ekran._przycisk_usun_zawieszenie.isEnabled()
    ekran._przycisk_usun_zawieszenie.click()

    qtbot.waitUntil(lambda: _liczba(tmp_path, "SELECT COUNT(*) FROM okres_zawieszenia") == 0, timeout=5000)
    qtbot.waitUntil(lambda: ekran._tabela_zawieszen.rowCount() == 0, timeout=5000)


def test_odmowa_potwierdzenia_nie_usuwa_zawieszenia(qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch):
    cfg = _cfg(tmp_path, "sp_zoo", NIP_TESTOWY_SPOLKA)
    watek = uruchom_watek(cfg, przygotuj=_wpis_zawieszenia)
    ekran = _skrzynka(qtbot, cfg, watek)
    _odczekaj_liste(qtbot, pomost_zadan, ekran)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    # Szpieg na powłoce ekranu: zlecenie idzie do wątku synchronicznie z kliknięcia, więc brak bramki
    # widać od razu, bez czekania na kolejkę. Prawdziwa funkcja zostaje, żeby liczba wierszy coś znaczyła.
    zlecone: list[object] = []
    wyslij = ekran._kontekst.wyslij

    def _szpieg(*args, **kwargs):
        zlecone.append(args[1])
        return wyslij(*args, **kwargs)

    monkeypatch.setattr(ekran._kontekst, "wyslij", _szpieg)

    ekran._tabela_zawieszen.selectRow(0)
    ekran._przycisk_usun_zawieszenie.click()

    assert ekran_skrzynki._POL_USUN_ZAWIESZENIE not in zlecone
    assert not ekran._zajety
    # Kolejka wątku idzie po kolei: odpowiedź listy przychodzi po ewentualnym usunięciu.
    _odczekaj_liste(qtbot, pomost_zadan, ekran)
    assert _liczba(tmp_path, "SELECT COUNT(*) FROM okres_zawieszenia") == 1
    assert ekran._tabela_zawieszen.rowCount() == 1


def test_przy_pustej_skrzynce_sekcje_przeksztalcenia_i_zawieszen_zostaja_widoczne(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    """Pusta skrzynka chowa tabelę i szczegóły, ale nie czynności: wpis przekształcenia i usunięcie
    błędnego zawieszenia mają być dostępne, bo zawieszenie jest wpisane mimo pustej skrzynki."""
    cfg = _cfg(tmp_path, "sp_zoo", NIP_TESTOWY_SPOLKA)
    watek = uruchom_watek(cfg, przygotuj=_wpis_zawieszenia)
    ekran = _skrzynka(qtbot, cfg, watek)
    pusta = Skrzynka(
        okres="2027-07",
        rok=ROK,
        pozycje=(),
        liczniki=(("Wszystkie", 0),) + tuple((kategoria, 0) for kategoria in KATEGORIE),
        bledy_zrodel=(),
    )
    monkeypatch.setattr(ekran_skrzynki.polecenia, "pobierz_skrzynke_pracy", lambda *a, **k: pusta)
    _odczekaj_skrzynke(qtbot, pomost_zadan, ekran)

    assert ekran._pusty_stan.isVisibleTo(ekran)
    assert not ekran._tabela.isVisibleTo(ekran)
    assert ekran._przeksztalcenie.isVisibleTo(ekran)
    assert ekran._zawieszenie.isVisibleTo(ekran)
    assert ekran._tabela_zawieszen.isVisibleTo(ekran)
    ekran._tabela_zawieszen.selectRow(0)
    assert ekran._przycisk_usun_zawieszenie.isVisibleTo(ekran)
    assert ekran._przycisk_usun_zawieszenie.isEnabled()
