"""Sekcja „Przekształcenie w spółkę” na ekranie Remanenty (`gui/zakonczenie_dzialalnosci.py`).

Wzorem `test_gui_zakonczenie.py`: ekran przez wątek roboczy, fixtury z `tests.conftest`. Wpis do KRS
w bazie zakłada test przed startem wątku, bo sekcja pokazuje stan z bazy, a nie z configu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog, QMessageBox  # noqa: E402

from eliczydlo.core import db  # noqa: E402
from eliczydlo.core.config import Konfiguracja  # noqa: E402
from eliczydlo.gui import zakonczenie_dzialalnosci as ekran_zakonczenia  # noqa: E402
from eliczydlo.gui import polecenia  # noqa: E402
from eliczydlo.gui.screens.remanenty import EkranRemanenty  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from eliczydlo.kpir import model as kpir_model  # noqa: E402
from tests.conftest import NIP_TESTOWY, oznacz_podmiot  # noqa: E402
from tests.udawane_lacze_zdalne import WatekZdalnyTestowy  # noqa: E402

ROK = 2027
WPIS = date(2027, 7, 1)


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def uruchom_watek(qtbot, pomost_zadan, tmp_path):
    """Wątek bazy ze świeżą bazą; opcjonalnie z wpisem przekształcenia zapisanym przed startem."""
    watki: list[WatekBazy] = []

    def fabryka(*, z_wpisem: bool, z_remanentem_poczatkowym: bool = False, z_srodkiem: bool = False):
        cfg = _cfg(tmp_path)
        sciezka_bazy = tmp_path / "test.db"
        conn_setup = db.polacz(sciezka_bazy)
        db.migruj(conn_setup)
        oznacz_podmiot(conn_setup)
        if z_wpisem:
            conn_setup.execute("INSERT INTO przeksztalcenie (id, data_wpisu_krs) VALUES (1, ?)", (WPIS.isoformat(),))
            conn_setup.commit()
        if z_remanentem_poczatkowym:
            # Spis na dzień wpisu zamyka rok, który ma początek: remanent początkowy 2027 jest warunkiem zapisu.
            kpir_model.zapisz_remanent_poczatkowy(conn_setup, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))
        if z_srodkiem:
            # Samochód przyjęty przed dniem wpisu i nieskreślony: wchodzi do wykazu (art. 24 ust. 3a PIT).
            conn_setup.execute(
                "INSERT INTO srodek_trwaly (nazwa, kst, data_nabycia, data_przyjecia, wartosc_poczatkowa,"
                " stawka_amortyzacji_roczna, wydatki_nabycia)"
                " VALUES ('Samochód', '320', '2026-07-20', '2026-08-01', '50000', '0.20', '50000')"
            )
            conn_setup.commit()
        conn_setup.close()
        watek = WatekBazy(cfg, sciezka_bazy)
        pomost_zadan.sledz(watek)
        with qtbot.waitSignal(watek.gotowy, timeout=5000):
            watek.start()
        watki.append(watek)
        return cfg, watek

    yield fabryka
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _ekran(qtbot, cfg, watek) -> EkranRemanenty:
    ekran = EkranRemanenty(cfg, watek)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setValue(ROK)
    return ekran


def _czekaj_na_stan(qtbot, pomost_zadan, ekran) -> None:
    with pomost_zadan.czekaj_na(qtbot, ekran._przeksztalcenie._id(ekran_zakonczenia._POL_PRZ_STAN)):
        ekran._przeksztalcenie.odswiez()


def test_bez_wpisu_zapis_jest_dostepny_a_wykaz_i_spis_nie(qtbot, tmp_path, pomost_zadan, uruchom_watek):
    cfg, watek = uruchom_watek(z_wpisem=False)
    ekran = _ekran(qtbot, cfg, watek)

    _czekaj_na_stan(qtbot, pomost_zadan, ekran)

    sekcja = ekran._przeksztalcenie
    assert "Brak wpisu przekształcenia" in sekcja._opis.text()
    assert sekcja._przycisk_zapisz.isEnabled()
    assert not sekcja._przycisk_spis.isEnabled()
    assert not sekcja._przycisk_wykaz.isEnabled()


def test_z_wpisem_w_bazie_jdg_odblokowuje_wykaz_i_spis(qtbot, tmp_path, pomost_zadan, uruchom_watek):
    cfg, watek = uruchom_watek(z_wpisem=True)
    ekran = _ekran(qtbot, cfg, watek)

    _czekaj_na_stan(qtbot, pomost_zadan, ekran)

    sekcja = ekran._przeksztalcenie
    assert "2027-07-01" in sekcja._opis.text()
    assert "2027-06-30" in sekcja._opis.text()
    assert not sekcja._przycisk_zapisz.isEnabled()
    assert sekcja._przycisk_spis.isEnabled()
    assert sekcja._przycisk_wykaz.isEnabled()


def test_wykaz_bez_skladnikow_mowi_zdaniem(qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch):
    cfg, watek = uruchom_watek(z_wpisem=True)
    ekran = _ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda self, tytul, tekst, *a: komunikaty.append(tekst))

    with pomost_zadan.czekaj_na(qtbot, ekran._przeksztalcenie._id(ekran_zakonczenia._POL_PRZ_WYKAZ)):
        ekran._przeksztalcenie._pokaz_wykaz()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == ["Na dzień zakończenia nie ma składników majątku w ewidencji."]
    # Po wykazie przyciski sekcji wracają: odpowiedź stanu odblokowuje je ponownie.
    sekcja = ekran._przeksztalcenie
    qtbot.waitUntil(lambda: sekcja._przycisk_wykaz.isEnabled(), timeout=5000)
    assert sekcja._przycisk_spis.isEnabled()


def _potwierdz_dialogi(monkeypatch, *, data_wpisu: date | None = None, wiersze: tuple[str, ...] = (), pusty=False):
    """Dialogi są modalne: zamiast `exec` zwracają zaakceptowanie z podanymi danymi, a pytanie tak."""
    if data_wpisu is not None:
        monkeypatch.setattr(ekran_zakonczenia._DialogDaty, "exec", lambda self: QDialog.DialogCode.Accepted)
        monkeypatch.setattr(ekran_zakonczenia._DialogDaty, "data", lambda self: data_wpisu)
    else:
        monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "exec", lambda self: QDialog.DialogCode.Accepted)
        monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "wiersze", lambda self: wiersze)
        monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "spis_pusty", lambda self: pusty)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)


def test_zapis_wpisu_z_ekranu_wpisuje_date_do_bazy_i_dziennika(qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch):
    cfg, watek = uruchom_watek(z_wpisem=False)
    ekran = _ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    _potwierdz_dialogi(monkeypatch, data_wpisu=WPIS)

    with pomost_zadan.czekaj_na(qtbot, ekran._przeksztalcenie._id(ekran_zakonczenia._POL_PRZ_ZAPISZ)):
        ekran._przeksztalcenie._zapisz_wpis()

    conn = db.polacz(tmp_path / "test.db")
    try:
        wpisy = conn.execute("SELECT data_wpisu_krs FROM przeksztalcenie").fetchall()
        dziennik = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", ("przeksztalcenie",)).fetchone()[0]
    finally:
        conn.close()
    assert [tuple(w) for w in wpisy] == [("2027-07-01",)]
    assert dziennik == 1


def test_spis_z_ekranu_zapisuje_remanent_koncowy_na_dzien_wpisu(qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch):
    # Jedna pozycja: 1 szt. po 4000 zł netto, VAT 23 %. Spis z natury na 1.07.2027 to 4000 zł (remanent końcowy).
    cfg, watek = uruchom_watek(z_wpisem=True, z_remanentem_poczatkowym=True)
    ekran = _ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    _potwierdz_dialogi(monkeypatch, wiersze=("Towar:1:szt:4000:23:oba",), pusty=False)

    with pomost_zadan.czekaj_na(qtbot, ekran._przeksztalcenie._id(ekran_zakonczenia._POL_PRZ_SPIS)):
        ekran._przeksztalcenie._zapisz_spis()

    conn = db.polacz(tmp_path / "test.db")
    try:
        remanenty = conn.execute("SELECT wartosc FROM remanent WHERE typ = 'koncowy'").fetchall()
    finally:
        conn.close()
    assert len(remanenty) == 1
    assert Decimal(remanenty[0][0]) == Decimal("4000")


def test_wykaz_ze_skladnikiem_pokazuje_pozycje_i_przyciski_wracaja(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    # Jeden samochód: nabyty 20.07.2026, przyjęty 1.08.2026 za 50000 zł wydatków, nieskreślony przed 1.07.2027.
    # Wykaz przekształcenia ma więc dokładnie jedną pozycję z tą wartością początkową (złożenie liczone ręcznie).
    cfg, watek = uruchom_watek(z_wpisem=True, z_srodkiem=True)
    ekran = _ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: komunikaty.append(a[2]))

    with pomost_zadan.czekaj_na(qtbot, ekran._przeksztalcenie._id(ekran_zakonczenia._POL_PRZ_WYKAZ)):
        ekran._przeksztalcenie._pokaz_wykaz()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert len(komunikaty) == 1
    assert komunikaty[0].startswith(
        "1. Samochód; nabycie 2026-07-20; wydatki na nabycie 50000,00 zł; wartość początkowa 50000,00 zł;"
    )
    assert "Na dzień zakończenia nie ma składników" not in komunikaty[0]
    sekcja = ekran._przeksztalcenie
    qtbot.waitUntil(lambda: sekcja._przycisk_wykaz.isEnabled(), timeout=5000)
    assert sekcja._przycisk_spis.isEnabled()


def test_po_odmowie_spisu_przeksztalcenia_dialog_wraca_z_pozycjami(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    # Jak w sekcji zakończenia (C120#4): usługa odrzuca pozycję z ilością, która nie jest liczbą.
    # Kolejne otwarcie dialogu ma wpisane wiersze, a po przyjęciu spisu następne otwarcie jest puste.
    cfg, watek = uruchom_watek(z_wpisem=True, z_remanentem_poczatkowym=True)
    ekran = _ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    sekcja = ekran._przeksztalcenie
    wpisane = "Towar:dwa:kg:4:23:oba"
    otwarte: list[ekran_zakonczenia._DialogSpisu] = []
    odpowiedzi = iter([QDialog.DialogCode.Accepted, QDialog.DialogCode.Accepted, QDialog.DialogCode.Rejected])

    def _otworz(self) -> QDialog.DialogCode:
        otwarte.append(self)
        return next(odpowiedzi)

    odmowy: list[BaseException] = []
    komunikaty: list[str] = []
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "exec", _otworz)
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "spis_pusty", lambda self: False)
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "wiersze", lambda self: (wpisane,))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(ekran_zakonczenia, "pokaz_blad_domenowy", lambda rodzic, wyjatek: odmowy.append(wyjatek))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: komunikaty.append(a[2]))
    zlecone: list[tuple] = []
    oryginal = polecenia.zapisz_spis_przeksztalcenia
    # Spy zapisuje wywołanie i przekazuje je dalej: po przyjęciu spisu test czeka na prawdziwy wynik.
    monkeypatch.setattr(
        polecenia, "zapisz_spis_przeksztalcenia", lambda *a, **k: (zlecone.append(a), oryginal(*a, **k))[1]
    )

    sekcja._zapisz_spis()
    assert "spis_nieliczbowa" in getattr(odmowy[0], "kod", "")
    assert sekcja._spis_w_toku == ((wpisane,), False)
    assert zlecone == []

    # Drugie otwarcie ma wpisane wiersze; tym razem usługa przyjmuje poprawioną pozycję.
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "wiersze", lambda self: ("Towar:1:szt:4000:23:oba",))
    sekcja._zapisz_spis()
    assert otwarte[1]._pozycje.toPlainText() == wpisane
    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert len(zlecone) == 1
    assert komunikaty[0].startswith("Spis z natury na 2027-07-01 zapisany.")
    assert sekcja._spis_w_toku is None

    # Po przyjęciu spisu następne otwarcie jest puste (ten raz dialog zostaje zamknięty bez zapisu).
    sekcja._zapisz_spis()
    assert otwarte[2]._pozycje.toPlainText() == ""


def test_pytanie_o_spis_przeksztalcenia_podaje_wartosc_i_vat_bez_zgody_nic_nie_zleca(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    """Pytanie przed spisem przekształcenia podaje wartość i VAT z usługi, tak jak sekcja zakończenia.
    Ręcznie: „Towar:1:szt:4000:23:oba”, czyli wartość 4000 zł i VAT 920 zł (4000 × 23 %). „Nie” nie zleca zapisu.
    MUTACJA: usuń `_sumy_spisu_tekst` z pytania w `_zapisz_spis` sekcji przekształcenia — test czerwienieje."""
    cfg, watek = uruchom_watek(z_wpisem=True, z_remanentem_poczatkowym=True)
    ekran = _ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    tresci: list[str] = []
    zlecone: list[tuple] = []
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "wiersze", lambda self: ("Towar:1:szt:4000:23:oba",))
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "spis_pusty", lambda self: False)
    monkeypatch.setattr(polecenia, "zapisz_spis_przeksztalcenia", lambda *a, **k: zlecone.append(a))

    def _pytaj(_rodzic, _tytul, tresc, *_a, **_k):
        tresci.append(tresc)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", _pytaj)
    ekran._przeksztalcenie._zapisz_spis()

    assert len(tresci) == 1
    assert "4000,00" in tresci[0] and "920,00" in tresci[0]
    assert zlecone == []


POPRAWIONA = date(2027, 6, 15)


@pytest.fixture
def uruchom_zdalny(qtbot, pomost_zadan, tmp_path):
    """Okno pracuje na kopii z serwera: serwerem jest baza testu za udawanym łączem (jak w `test_gui_okno_zdalne.py`)."""
    watki: list[WatekZdalnyTestowy] = []

    def fabryka(*, z_wpisem: bool):
        cfg = _cfg(tmp_path)
        sciezka_bazy = tmp_path / "test.db"
        conn_setup = db.polacz(sciezka_bazy)
        db.migruj(conn_setup)
        oznacz_podmiot(conn_setup)
        if z_wpisem:
            conn_setup.execute("INSERT INTO przeksztalcenie (id, data_wpisu_krs) VALUES (1, ?)", (WPIS.isoformat(),))
            conn_setup.commit()
        conn_setup.close()
        watek = WatekZdalnyTestowy(cfg, sciezka_bazy)
        pomost_zadan.sledz(watek)
        with qtbot.waitSignal(watek.gotowy, timeout=60000):
            watek.start()
        watki.append(watek)
        return cfg, watek

    yield fabryka
    for watek in watki:
        watek.zatrzymaj()
        watek.wait(30000)


def _wpis_i_korekty_w_dzienniku(sciezka_bazy) -> tuple[str | None, int]:
    conn = db.polacz(sciezka_bazy)
    try:
        wpis = conn.execute("SELECT data_wpisu_krs FROM przeksztalcenie").fetchone()
        korekty = conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", ("przeksztalcenie.korekta",)
        ).fetchone()[0]
    finally:
        conn.close()
    return (wpis[0] if wpis is not None else None), korekty


def test_korekta_wpisu_z_ekranu_po_potwierdzeniu_zmienia_date_w_bazie_lokalnie(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    """Przycisk „Popraw datę wpisu…” po dwóch potwierdzeniach (data w dialogu i pytanie): nowa data w tabeli,
    a w dzienniku jeden wpis korekty."""
    cfg, watek = uruchom_watek(z_wpisem=True)
    ekran = _ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    _potwierdz_dialogi(monkeypatch, data_wpisu=POPRAWIONA)

    with pomost_zadan.czekaj_na(qtbot, ekran._przeksztalcenie._id(ekran_zakonczenia._POL_PRZ_KOREKTA)):
        ekran._przeksztalcenie._przycisk_korekta.click()

    assert _wpis_i_korekty_w_dzienniku(tmp_path / "test.db") == ("2027-06-15", 1)


@pytest.mark.parametrize("odmowa", ["anulowany_dialog_daty", "nie_w_pytaniu"])
def test_korekta_wpisu_bez_potwierdzenia_nie_zmienia_bazy_lokalnie(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch, odmowa
):
    cfg, watek = uruchom_watek(z_wpisem=True)
    ekran = _ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    _potwierdz_dialogi(monkeypatch, data_wpisu=POPRAWIONA)
    if odmowa == "anulowany_dialog_daty":
        monkeypatch.setattr(ekran_zakonczenia._DialogDaty, "exec", lambda self: QDialog.DialogCode.Rejected)
    else:
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)

    ekran._przeksztalcenie._przycisk_korekta.click()
    # Stan idzie za ewentualną korektą w tej samej kolejce wątku: gdyby korekta poszła, byłaby już w bazie.
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)

    assert _wpis_i_korekty_w_dzienniku(tmp_path / "test.db") == ("2027-07-01", 0)


def test_korekta_wpisu_z_ekranu_po_potwierdzeniu_zmienia_date_na_serwerze(
    qtbot, tmp_path, pomost_zadan, uruchom_zdalny, monkeypatch
):
    """To samo przez okno zdalne: korekta z `WYMAGAJA_POTWIERDZENIA` idzie na serwer po potwierdzeniu w dialogu."""
    cfg, watek = uruchom_zdalny(z_wpisem=True)
    ekran = _ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    _potwierdz_dialogi(monkeypatch, data_wpisu=POPRAWIONA)

    with pomost_zadan.czekaj_na(qtbot, ekran._przeksztalcenie._id(ekran_zakonczenia._POL_PRZ_KOREKTA)):
        ekran._przeksztalcenie._przycisk_korekta.click()

    assert _wpis_i_korekty_w_dzienniku(tmp_path / "test.db") == ("2027-06-15", 1)


@pytest.mark.parametrize("odmowa", ["anulowany_dialog_daty", "nie_w_pytaniu"])
def test_korekta_wpisu_bez_potwierdzenia_nie_zmienia_serwera(
    qtbot, tmp_path, pomost_zadan, uruchom_zdalny, monkeypatch, odmowa
):
    cfg, watek = uruchom_zdalny(z_wpisem=True)
    ekran = _ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    _potwierdz_dialogi(monkeypatch, data_wpisu=POPRAWIONA)
    if odmowa == "anulowany_dialog_daty":
        monkeypatch.setattr(ekran_zakonczenia._DialogDaty, "exec", lambda self: QDialog.DialogCode.Rejected)
    else:
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)

    ekran._przeksztalcenie._przycisk_korekta.click()
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)

    assert _wpis_i_korekty_w_dzienniku(tmp_path / "test.db") == ("2027-07-01", 0)
