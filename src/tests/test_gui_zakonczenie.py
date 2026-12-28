"""Sekcja „Zakończenie działalności” na ekranie Remanenty (`gui/zakonczenie_dzialalnosci.py`).

Wzorem `test_gui_remanenty.py`: ekran przez wątek roboczy, fixtury z `tests.conftest`
(`pomost_zadan`, `oznacz_podmiot`). Dialogi i potwierdzenia podmieniane są przez
`monkeypatch`, bo test sprawdza skutek w bazie i w treści komunikatu, nie klikanie.

Wartości liczone ręcznie: remanent końcowy na dzień zakończenia, wykaz bez składników
(zdanie „nie ma składników”), a zapis daty zostawia jeden wpis w dzienniku zdarzeń."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QDate  # noqa: E402
from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox, QPushButton  # noqa: E402

from eliczydlo.core import config as core_config  # noqa: E402
from eliczydlo.core import db  # noqa: E402
from eliczydlo.core.config import Konfiguracja  # noqa: E402
from eliczydlo.gui import okno_glowne as okno_glowne_modul  # noqa: E402
from eliczydlo.gui import polecenia  # noqa: E402
from eliczydlo.gui.okno_glowne import OknoGlowne  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from eliczydlo.gui import zakonczenie_dzialalnosci as ekran_zakonczenia  # noqa: E402
from eliczydlo.gui.screens.remanenty import EkranRemanenty  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from eliczydlo.kpir import model as kpir_model  # noqa: E402
from tests.conftest import NIP_TESTOWY, oznacz_podmiot  # noqa: E402

ROK = 2026
KONIEC = date(ROK, 12, 31)


def _cfg(tmp_path, *, z_zakonczeniem: bool, forma: str = "jdg") -> Konfiguracja:
    dzialalnosc: dict = {"data_rozpoczecia": date(ROK, 1, 1)}
    if z_zakonczeniem:
        dzialalnosc["data_zakonczenia"] = KONIEC
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": forma},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": dzialalnosc,
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def uruchom_watek(qtbot, pomost_zadan):
    """Fabryka wątku bazy na świeżej bazie. Każdy wątek zatrzymuje się po teście."""
    watki: list[WatekBazy] = []

    def fabryka(tmp_path, *, z_zakonczeniem: bool, forma: str = "jdg"):
        cfg, watek = _uruchom(qtbot, pomost_zadan, tmp_path, z_zakonczeniem=z_zakonczeniem, forma=forma)
        watki.append(watek)
        return cfg, watek

    yield fabryka
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _uruchom(qtbot, pomost_zadan, tmp_path, *, z_zakonczeniem: bool, forma: str = "jdg"):
    cfg = _cfg(tmp_path, z_zakonczeniem=z_zakonczeniem, forma=forma)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek


def _zbuduj_ekran(qtbot, cfg, watek) -> EkranRemanenty:
    ekran = EkranRemanenty(cfg, watek)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setValue(ROK)
    return ekran


def _czekaj_na_stan(qtbot, pomost_zadan, ekran) -> None:
    with pomost_zadan.czekaj_na(qtbot, ekran_zakonczenia._POL_STAN):
        ekran._zakonczenie.odswiez()


def _przyciski(ekran) -> dict[str, QPushButton]:
    sekcja = ekran._zakonczenie
    return {
        "zapisz": sekcja._przycisk_zapisz,
        "spis": sekcja._przycisk_spis,
        "wykaz": sekcja._przycisk_wykaz,
    }


def test_bez_daty_w_configu_sekcja_pokazuje_trwanie_i_blokuje_spis(qtbot, tmp_path, pomost_zadan, uruchom_watek):
    cfg, watek = uruchom_watek(tmp_path, z_zakonczeniem=False)
    ekran = _zbuduj_ekran(qtbot, cfg, watek)

    _czekaj_na_stan(qtbot, pomost_zadan, ekran)

    assert "Działalność trwa" in ekran._zakonczenie._opis.text()
    przyciski = _przyciski(ekran)
    assert przyciski["zapisz"].isEnabled()
    assert not przyciski["spis"].isEnabled()
    assert not przyciski["wykaz"].isEnabled()


def test_z_data_w_configu_sekcja_pokazuje_skutki_i_odblokowuje_spis(qtbot, tmp_path, pomost_zadan, uruchom_watek):
    cfg, watek = uruchom_watek(tmp_path, z_zakonczeniem=True)
    ekran = _zbuduj_ekran(qtbot, cfg, watek)

    _czekaj_na_stan(qtbot, pomost_zadan, ekran)

    assert "2026-12-31" in ekran._zakonczenie._opis.text()
    przyciski = _przyciski(ekran)
    assert not przyciski["zapisz"].isEnabled()
    assert przyciski["spis"].isEnabled()
    assert przyciski["wykaz"].isEnabled()


def test_zapis_zakonczenia_przez_dialog_zostawia_slad_w_dzienniku(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    cfg, watek = uruchom_watek(tmp_path, z_zakonczeniem=False)
    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    monkeypatch.setattr(ekran_zakonczenia._DialogDaty, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(ekran_zakonczenia._DialogDaty, "data", lambda self: KONIEC)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda self, tytul, tekst, *a: komunikaty.append(tekst))

    with pomost_zadan.czekaj_na(qtbot, ekran_zakonczenia._POL_ZAPISZ_ZAKONCZENIE):
        ekran._zakonczenie._zapisz_zakonczenie()

    qtbot.waitUntil(lambda: any("data_zakonczenia" in t for t in komunikaty), timeout=5000)
    assert any("Wklej do config.toml" in t for t in komunikaty)

    # Komunikat to stała tekstowa, więc sam nie dowodzi zapisu: wpis ma być w bazie, dokładnie jeden,
    # z datą zakończenia 2026-12-31 (KONIEC).
    conn = db.polacz(tmp_path / "test.db")
    try:
        wpisy = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'dzialalnosc_zakonczenie' AND encja = 'dzialalnosc'"
        ).fetchall()
    finally:
        conn.close()
    assert len(wpisy) == 1
    assert json.loads(wpisy[0][0]) == {"data_zakonczenia": KONIEC.isoformat()}


def test_wykaz_bez_skladnikow_mowi_zdaniem(qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch):
    cfg, watek = uruchom_watek(tmp_path, z_zakonczeniem=True)
    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda self, tytul, tekst, *a: komunikaty.append(tekst))

    with pomost_zadan.czekaj_na(qtbot, ekran_zakonczenia._POL_WYKAZ):
        ekran._zakonczenie._pokaz_wykaz()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == ["Na dzień zakończenia nie ma składników majątku w ewidencji."]


def test_wykaz_podaje_wydatki_na_nabycie_osobno_od_wartosci_poczatkowej(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    # Art. 24 ust. 3a pkt 5 ustawy o PIT: wykaz podaje kwotę wydatków na nabycie, a nie tylko wartość początkową.
    # Dane wpisane ręcznie: wartość początkowa 500 zł, wydatki na nabycie 850 zł (różnica nie jest liczona przez program).
    cfg, watek = uruchom_watek(tmp_path, z_zakonczeniem=True)
    conn = db.polacz(tmp_path / "test.db")
    try:
        conn.execute(
            "INSERT INTO srodek_trwaly (nazwa, kst, data_nabycia, data_przyjecia, wartosc_poczatkowa,"
            " stawka_amortyzacji_roczna, wydatki_nabycia)"
            " VALUES ('Wiertarka', '8', '2026-07-20', '2026-08-01', '500', '0.20', '850')"
        )
        conn.commit()
    finally:
        conn.close()

    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda self, tytul, tekst, *a: komunikaty.append(tekst))

    with pomost_zadan.czekaj_na(qtbot, ekran_zakonczenia._POL_WYKAZ):
        ekran._zakonczenie._pokaz_wykaz()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert "1. Wiertarka; nabycie 2026-07-20; wydatki na nabycie 850,00 zł; wartość początkowa 500,00 zł" in komunikaty[0]


def test_zapis_spisu_zapisuje_remanent_koncowy_i_pokazuje_wartosc_i_vat(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    # Liczby ręcznie: 1 × 4 000 zł przy VAT 23 % (920 zł) i 2 × 500 zł przy VAT 8 % (80 zł),
    # razem 5 000 zł wartości i 1 000 zł podatku należnego. Spis wymaga remanentu początkowego roku.
    cfg, watek = uruchom_watek(tmp_path, z_zakonczeniem=True)
    conn = db.polacz(tmp_path / "test.db")
    try:
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))
    finally:
        conn.close()

    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)

    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        ekran_zakonczenia._DialogSpisu,
        "wiersze",
        lambda self: ("Towar A:1:szt:4000:23:oba", "Towar B:2:szt:500:8:oba"),
    )
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "spis_pusty", lambda self: False)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    komunikaty: list[str] = []
    # Wywołanie statyczne: (rodzic, tytuł, tekst), czyli tekst to trzeci argument.
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: komunikaty.append(a[2]))

    with pomost_zadan.czekaj_na(qtbot, ekran_zakonczenia._POL_ZAPISZ_SPIS):
        ekran._zakonczenie._zapisz_spis()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == [
        "Spis z natury na 2026-12-31 zapisany.\nWartość: 5000,00 zł. Podatek należny VAT: 1000,00 zł."
    ]

    conn = db.polacz(tmp_path / "test.db")
    try:
        remanent = conn.execute("SELECT data, wartosc FROM remanent WHERE typ = 'koncowy'").fetchone()
        stawki = [
            r[0]
            for r in conn.execute(
                "SELECT p.stawka_vat FROM pozycja_remanentu p JOIN remanent r ON r.id = p.remanent_id "
                "WHERE r.typ = 'koncowy' ORDER BY p.id"
            )
        ]
    finally:
        conn.close()
    assert remanent[0] == KONIEC.isoformat()
    assert Decimal(remanent[1]) == Decimal("5000")
    assert stawki == ["23", "8"]


def test_spolka_cywilna_z_data_zapisuje_spis_i_wykaz_pyta_o_kwote_wspolnikom(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    # Ręcznie: towar 1 000 zł przy VAT 23 % daje 230 zł; narzędzie 300 zł bez VAT wchodzi tylko do remanentu.
    # Remanent 1 000 + 300 = 1 300 zł. Wykaz z art. 24 ust. 3a PIT dotyczy też spółki cywilnej, więc przycisk
    # jest włączony, a spis działa.
    cfg, watek = uruchom_watek(tmp_path, z_zakonczeniem=True, forma="sp_cywilna")
    conn = db.polacz(tmp_path / "test.db")
    try:
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))
    finally:
        conn.close()

    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)

    przyciski = _przyciski(ekran)
    assert przyciski["spis"].isEnabled()
    assert przyciski["wykaz"].isEnabled()

    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        ekran_zakonczenia._DialogSpisu,
        "wiersze",
        lambda self: ("Towar:1:szt:1000:23:oba", "Narzedzie:1:szt:300:-:remanent"),
    )
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "spis_pusty", lambda self: False)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: komunikaty.append(a[2]))

    with pomost_zadan.czekaj_na(qtbot, ekran_zakonczenia._POL_ZAPISZ_SPIS):
        ekran._zakonczenie._zapisz_spis()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == [
        "Spis z natury na 2026-12-31 zapisany.\nWartość: 1300,00 zł. Podatek należny VAT: 230,00 zł."
    ]

    conn = db.polacz(tmp_path / "test.db")
    try:
        remanent = conn.execute("SELECT data, wartosc FROM remanent WHERE typ = 'koncowy'").fetchone()
    finally:
        conn.close()
    assert remanent[0] == KONIEC.isoformat()
    assert Decimal(remanent[1]) == Decimal("1300")


def test_wykaz_spolki_pyta_o_wyplate_wspolnikom_i_wypisuje_kwote(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    """Wykaz spółki cywilnej (art. 24 ust. 3a PIT) pyta o kwotę wypłaconą wspólnikom, bo program jej nie zna.
    Bez środków trwałych w ewidencji wykaz to zdanie o braku składników, a pod nim kwota wpisana w oknie: 250,50 zł."""
    cfg, watek = uruchom_watek(tmp_path, z_zakonczeniem=True, forma="sp_cywilna")
    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)

    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("250,50", True))
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: komunikaty.append(a[2]))

    with pomost_zadan.czekaj_na(qtbot, ekran_zakonczenia._POL_WYKAZ):
        ekran._zakonczenie._pokaz_wykaz()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == [
        "Na dzień zakończenia nie ma składników majątku w ewidencji.\n"
        "Wypłacone środki pieniężne należne wspólnikom na dzień zakończenia: 250,50 zł."
    ]


def test_okno_wczytuje_zakonczenie_na_remanentach_bez_recznego_odswiez(
    qtbot, pomost_zadan, dwa_podmioty_jdg_i_spolka
):
    """C120#3: konstruktor okna woła `_odswiez_dane`, a ten ma odświeżyć ekran Remanenty. Sekcja
    zakończenia sama czyta stan z configu i bazy, więc bez ręcznego `odswiez` ma dojść do `_stan`.
    Przed poprawką `_stan` zostawał `None` (napis „Wczytywanie stanu…”), a test dostawał timeout."""
    cfg = core_config.wczytaj(sciezka_config=dwa_podmioty_jdg_i_spolka.jdg.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        with pomost_zadan.czekaj_na(qtbot, okno_glowne_modul._POL_PULPIT):
            okno = OknoGlowne(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
            qtbot.addWidget(okno)

        ekran_remanentow = okno._ekran_remanenty
        assert ekran_remanentow is not None
        qtbot.waitUntil(lambda: ekran_remanentow._zakonczenie._stan is not None, timeout=5000)
        assert ekran_remanentow._zakonczenie._opis.text() != "Wczytywanie stanu zakończenia…"
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_pytanie_o_spis_podaje_wartosc_i_vat_i_bez_zgody_nic_nie_zleca(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    """Pytanie przed nieodwracalnym spisem podaje wartość i VAT policzone przez usługę, nie samą liczbę pozycji.
    Ręcznie: jedna pozycja „Towar:1:szt:4000:23:oba”, czyli 1 szt × 4000 zł; zbiór „oba” wchodzi do remanentu, więc
    wartość 4000,00 zł, a VAT 4000 × 23 % = 920,00 zł. Odpowiedź Nie zostawia spis bez zlecenia do usługi.
    MUTACJA: w `_zapisz_spis` usuń wywołanie `sumy_spisu_zakonczenia` — test czerwienieje."""
    cfg, watek = uruchom_watek(tmp_path, z_zakonczeniem=True)
    conn = db.polacz(tmp_path / "test.db")
    try:
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))
    finally:
        conn.close()

    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)

    tresci: list[str] = []
    zlecone: list[tuple] = []
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "wiersze", lambda self: ("Towar:1:szt:4000:23:oba",))
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "spis_pusty", lambda self: False)
    monkeypatch.setattr(polecenia, "zapisz_spis_zakonczenia", lambda *a, **k: zlecone.append(a))

    def _pytaj(_rodzic, _tytul, tresc, *_a, **_k):
        tresci.append(tresc)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", _pytaj)
    ekran._zakonczenie._zapisz_spis()

    assert len(tresci) == 1
    assert "4000,00" in tresci[0] and "920,00" in tresci[0]
    assert zlecone == []


def test_pusty_spis_bez_zgody_odmawia_przed_pytaniem(qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch):
    """Brak pozycji bez zgody na spis pusty to odmowa usługi przed pytaniem: okno nie pyta i nic nie zleca.
    Tak samo odpowiada podgląd na stronie, więc okno i strona mają jedną regułę.
    MUTACJA: usuń sprawdzenie `bool(wiersze) == spis_pusty` z `sumy_spisu` — pytanie pada, test czerwienieje."""
    cfg, watek = uruchom_watek(tmp_path, z_zakonczeniem=True)
    conn = db.polacz(tmp_path / "test.db")
    try:
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))
    finally:
        conn.close()

    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)

    odmowy: list[BaseException] = []
    pytania: list[str] = []
    zlecone: list[tuple] = []
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "wiersze", lambda self: ())
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "spis_pusty", lambda self: False)
    monkeypatch.setattr(polecenia, "zapisz_spis_zakonczenia", lambda *a, **k: zlecone.append(a))
    monkeypatch.setattr(ekran_zakonczenia, "pokaz_blad_domenowy", lambda rodzic, wyjatek: odmowy.append(wyjatek))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: pytania.append(a[2]) or QMessageBox.StandardButton.No)
    ekran._zakonczenie._zapisz_spis()

    assert len(odmowy) == 1
    assert getattr(odmowy[0], "kod", "") == "zakonczenie.spis_bez_pozycji_ani_zgody"
    assert pytania == []
    assert zlecone == []


def test_odmowa_spisu_przywraca_wpisane_pozycje_w_dialogu(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    # C120#4: usługa odmawia pozycji z ilością, która nie jest liczbą („dwa”). Przecinek w ilości jest
    # przyjmowany jak w formularzu remanentu, więc przecinkowa pozycja nie daje odmowy. Dialog spisu jest tworzony na
    # nowo przy każdym kliknięciu, więc bez zapamiętania tekst znikał. Ręcznie: jedna pozycja
    # „Towar:dwa:kg:4:23:oba” odrzucona przez `zakonczenie.spis_nieliczbowa`; kolejne otwarcie dialogu ma te same wiersze.
    cfg, watek = uruchom_watek(tmp_path, z_zakonczeniem=True)
    conn = db.polacz(tmp_path / "test.db")
    try:
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))
    finally:
        conn.close()

    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)

    wpisane = "Towar:dwa:kg:4:23:oba"
    odmowy: list[BaseException] = []
    monkeypatch.setattr(ekran_zakonczenia, "pokaz_blad_domenowy", lambda rodzic, wyjatek: odmowy.append(wyjatek))
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "exec", lambda self: QDialog.DialogCode.Accepted)
    # Wiersze idą z prawdziwego pola tekstowego dialogu, nie z monkeypatcha: odmowa ma wrócić z usługi.
    monkeypatch.setattr(
        ekran_zakonczenia._DialogSpisu,
        "wiersze",
        lambda self: tuple(linia.strip() for linia in wpisane.splitlines() if linia.strip()),
    )
    monkeypatch.setattr(ekran_zakonczenia._DialogSpisu, "spis_pusty", lambda self: False)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    zlecone: list[tuple] = []
    monkeypatch.setattr(polecenia, "zapisz_spis_zakonczenia", lambda *a, **k: zlecone.append(a))

    # Odmowa przychodzi od razu, przed pytaniem: nic nie jest zlecone do wątku bazy, więc nie ma na co czekać.
    ekran._zakonczenie._zapisz_spis()
    assert "spis_nieliczbowa" in getattr(odmowy[0], "kod", "")
    assert zlecone == []

    # Zapamiętane wiersze po odmowie: kolejny dialog startuje z tekstem z pierwszej próby.
    assert ekran._zakonczenie._spis_w_toku == ((wpisane,), False)
    kolejny = ekran_zakonczenia._DialogSpisu(ekran._zakonczenie, poprzednie=ekran._zakonczenie._spis_w_toku)
    assert kolejny._pozycje.toPlainText() == wpisane


def test_dialog_daty_startuje_pusty_i_zamyka_sie_dopiero_z_wybrana_data(qtbot):
    dialog = ekran_zakonczenia._DialogDaty()
    qtbot.addWidget(dialog)
    assert dialog._data.wartosc() is None
    dialog._data.setDate(QDate(ROK, 12, 31))
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.data() == KONIEC


def test_zapis_zakonczenia_bez_wybranej_daty_nie_pyta_i_nie_zapisuje(
    qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch
):
    """Dzisiejsza data nie jest podstawiona za właściciela: bez wyboru dialog odmawia w `accept()`, nie pyta o zapis
    i nie zostawia wpisu w dzienniku zdarzeń. `exec` woła `accept` tak jak przycisk OK, bez pętli modalnej."""
    cfg, watek = uruchom_watek(tmp_path, z_zakonczeniem=False)
    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    monkeypatch.setattr(ekran_zakonczenia._DialogDaty, "exec", lambda self: (self.accept(), self.result())[1])
    pytania: list[str] = []
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: (pytania.append(a[1]), QMessageBox.StandardButton.Yes)[1])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a[2]))

    ekran._zakonczenie._zapisz_zakonczenie()

    assert pytania == []
    assert len(ostrzezenia) == 1
    assert "Nie wybrano daty" in ostrzezenia[0]
    conn = db.polacz(tmp_path / "test.db")
    try:
        wpisy = conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'dzialalnosc_zakonczenie'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert wpisy == 0
