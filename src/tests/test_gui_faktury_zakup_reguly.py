"""Ekran Faktury zakupu — reguła księgowania zakupu i zdanie o koszcie środka
(migracja 0061, próg `PROG_SRODKA_TRWALEGO`).

Dwie rzeczy dowodzone tutaj:

1. Zapisana reguła dla NIP sprzedawcy WYPEŁNIA pola dialogu księgowania
   (kolumna i odliczenie). Dialog tworzony dwa razy, drugi bez reguły, nadpisuje
   pierwszy i reguła nigdy nie trafia do pól — ten test to łapie.
2. Okno pokazuje zdanie o koszcie z WYNIKU usługi (`opis_kosztu`), a nie własny
   tekst: do progu koszt od razu, powyżej progu informacja o odpisach i o VAT
   nieodliczonym w wartości początkowej.

Test wymaga PySide6 i biegnie w jobie okna `tests.yml`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from datetime import date
from decimal import Decimal

from PySide6.QtWidgets import QDialog

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.dialogi_ksef import RegulaZakupuDialog, ZaksiegujZakupDialog
from eliczydlo.gui.screens import faktury_zakup as ekran_modul
from eliczydlo.gui.screens.faktury_zakup import EkranFakturyZakupu
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import reguly as kpir_reguly

_NIP_FIRMY = "1122003017"
_NIP_SPRZEDAWCY = "1112223344"


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": _NIP_FIRMY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def _wstaw_fakture_zakupu(
    conn: sqlite3.Connection, *, netto: str, vat: str, sprzedawca_nip: str = _NIP_SPRZEDAWCY
) -> None:
    brutto = str(Decimal(netto) + Decimal(vat))
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            status_walidacji_xsd
        ) VALUES (1, 'KSEF-ZAKUP-1', 'FV/ZAKUP/1', ?, 'Dostawca Testowy', ?,
                  '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05',
                  ?, ?, ?, 'PLN', 'zakup.xml', 'ok')
        """,
        (sprzedawca_nip, _NIP_FIRMY, netto, vat, brutto),
    )
    conn.commit()


def test_nowa_regula_podpowiada_ulamek_ktory_przyjmuje_parser(qtbot) -> None:
    """Podpowiedź pola proporcji w oknie „Nowa reguła księgowania zakupu” podaje zapis, który parser przyjmuje.

    Dawne „np. 50 (%)” kończyło się odmową przy zapisie reguły, już po zamknięciu okna: `50` to odmowa.
    Oba zapisy z podpowiedzi (`0,5` i `50%`) dają 50 %."""
    dialog = RegulaZakupuDialog()
    qtbot.addWidget(dialog)
    # Proporcja jest czytana tylko przy odliczeniu częściowym, więc test wybiera je tak jak użytkownik.
    dialog._combo_odliczenie.setCurrentIndex(dialog._combo_odliczenie.findData("czesciowe"))
    podpowiedz = dialog._pole_proporcja.placeholderText()
    assert "0,5" in podpowiedz
    assert "50 (%)" not in podpowiedz
    for zapis in ("0,5", "50%"):
        dialog._pole_proporcja.setText(zapis)
        assert dialog.proporcja() == Decimal("0.5")


def test_regula_czesciowa_w_oknie_nie_zapisuje_sie_bez_zrodla(qtbot) -> None:
    """Odliczenie częściowe bez źródła proporcji: przycisk „Zapisz regułę” jest zablokowany, a wybór źródła
    go odblokowuje i trafia do `podstawa_czesciowego()`. Program nie zgaduje źródła."""
    dialog = RegulaZakupuDialog()
    qtbot.addWidget(dialog)
    dialog._pole_nip.setText(_NIP_SPRZEDAWCY)
    dialog._combo_kolumna.setCurrentIndex(dialog._combo_kolumna.findData("15"))
    dialog._combo_odliczenie.setCurrentIndex(dialog._combo_odliczenie.findData("czesciowe"))
    dialog._pole_proporcja.setText("0,5")
    assert not dialog._przycisk_zapisz.isEnabled()
    dialog._combo_podstawa.setCurrentIndex(dialog._combo_podstawa.findData("pojazd_86a"))
    assert dialog._przycisk_zapisz.isEnabled()
    assert dialog.podstawa_czesciowego() == "pojazd_86a"


def _ekran(qtbot, cfg, watek, pomost_zadan) -> EkranFakturyZakupu:
    stan = StanAplikacji(srodowisko_domyslne="test", entity_id=_NIP_FIRMY)
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    # Miesiąc przypięty do danych testu (faktura z sierpnia 2026), nie do zegara maszyny.
    ekran.ustaw_okres("2026-08")
    # Odświeżenie zleca listę i, dla JDG, reguły i propozycje. Czekamy na
    # komplet: bez tego zaległy wynik reguł wypadłby jako „wynik zaksięgowania”
    # w kolejnym czekaniu (kontrakt pomostu, `czekaj_na` w fikstury_qt).
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran.odswiez()
    return ekran


def test_zapisana_regula_wypelnia_pola_dialogu_ksiegowania(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Reguła NIP sprzedawcy: kolumna 13, pełne odliczenie. Dialog otwarty
    przez „Zaksięguj" ma je w polach; odrzucony, bo test nie księguje."""
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn, netto="1000.00", vat="230.00")
    kpir_reguly.wstaw_regule(
        watek.conn,
        sprzedawca_nip=_NIP_SPRZEDAWCY,
        kolumna_kosztu="13",
        prawo_do_odliczenia="pelne",
    )
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    ekran._tabela.selectRow(0)

    otwarte: list[ZaksiegujZakupDialog] = []

    def _odrzuc(self) -> QDialog.DialogCode:
        otwarte.append(self)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(ZaksiegujZakupDialog, "exec", _odrzuc)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_PODPOWIEDZ_REGULY, timeout=5000):
        ekran._zaksieguj()

    assert len(otwarte) == 1, "księgowanie ma otworzyć dokładnie jeden dialog"
    dialog = otwarte[0]
    assert dialog._combo_kolumna.currentData() == "13"
    assert dialog._combo_odliczenie.currentData() == "pelne"


def test_bez_reguly_zaksieguj_czeka_na_wybor_odliczenia(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """C104#2. Bez reguly dialog nie wybiera prawa do odliczenia za firme: start na „— wybierz —”, a Zaksięguj jest
    wyłączone, dopóki nie wybrano prawa ORAZ kolumny kosztu (kolumna też startuje na „— wybierz —”). Faktura fikcyjna:
    netto 1000,00, VAT 230,00. Przed poprawką start był na „z przepisu” (`None`), a kliknięcie bez zmian dawało 100 %
    odliczenia."""
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn, netto="1000.00", vat="230.00")
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    ekran._tabela.selectRow(0)

    otwarte: list[ZaksiegujZakupDialog] = []

    def _odrzuc(self) -> QDialog.DialogCode:
        otwarte.append(self)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(ZaksiegujZakupDialog, "exec", _odrzuc)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_PODPOWIEDZ_REGULY, timeout=5000):
        ekran._zaksieguj()

    assert len(otwarte) == 1
    dialog = otwarte[0]
    assert dialog._combo_odliczenie.currentData() == "bez-wyboru"
    assert not dialog._przycisk_zaksieguj.isEnabled()
    dialog._combo_odliczenie.setCurrentIndex(dialog._combo_odliczenie.findData("pelne"))
    assert not dialog._przycisk_zaksieguj.isEnabled(), "sama decyzja o prawie bez kolumny kosztu nie odblokowuje"
    dialog._combo_kolumna.setCurrentIndex(dialog._combo_kolumna.findData("13"))
    assert dialog._przycisk_zaksieguj.isEnabled()


def test_podpowiedz_reguly_znajduje_regule_gdy_nip_sprzedawcy_ma_inna_pisownie(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Faktura z NIP sprzedawcy z myślnikami, reguła zapisana bez nich. Porównanie surowych napisów w oknie
    gubiło taką regułę; podpowiedź z usługi normalizuje NIP i trafia do dialogu."""
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn, netto="1000.00", vat="230.00", sprzedawca_nip="111-222-33-44")
    kpir_reguly.wstaw_regule(
        watek.conn,
        sprzedawca_nip=_NIP_SPRZEDAWCY,
        kolumna_kosztu="13",
        prawo_do_odliczenia="pelne",
    )
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    ekran._tabela.selectRow(0)

    otwarte: list[ZaksiegujZakupDialog] = []

    def _odrzuc(self) -> QDialog.DialogCode:
        otwarte.append(self)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(ZaksiegujZakupDialog, "exec", _odrzuc)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_PODPOWIEDZ_REGULY, timeout=5000):
        ekran._zaksieguj()

    assert len(otwarte) == 1
    assert otwarte[0]._combo_kolumna.currentData() == "13"
    assert otwarte[0]._combo_odliczenie.currentData() == "pelne"


@pytest.mark.parametrize(
    ("netto", "vat", "odliczenie", "srodek", "oczekiwane", "zakazane"),
    [
        # Do progu: koszt od razu, bez zdania o odpisach i bez informacji o VAT.
        (
            "1000.00",
            "230.00",
            "brak",
            True,
            ["Koszt w KPiR: 1230.00 zł."],
            ["odpisami", "Nieodliczony VAT"],
        ),
        # Powyżej progu (11 070 zł z VAT nieodliczonym): koszt zero, odpisy i informacja o VAT.
        (
            "9000.00",
            "2070.00",
            "brak",
            True,
            [
                "Koszt w KPiR: 0.00 zł.",
                "przekracza 10000 zł",
                "odpisami",
                "Nieodliczony VAT 2070,00 zł nie wchodzi do kosztu KPiR",
            ],
            [],
        ),
    ],
)
def test_okno_pokazuje_zdanie_o_koszcie_srodka_z_wyniku_uslugi(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, netto, vat, odliczenie, srodek, oczekiwane, zakazane
):
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn, netto=netto, vat=vat)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    ekran._tabela.selectRow(0)

    monkeypatch.setattr(ZaksiegujZakupDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(ZaksiegujZakupDialog, "miesiac", lambda self: "2026-08")
    monkeypatch.setattr(ZaksiegujZakupDialog, "kolumna_kosztu", lambda self: "13")
    monkeypatch.setattr(ZaksiegujZakupDialog, "odliczenie", lambda self: odliczenie)
    monkeypatch.setattr(ZaksiegujZakupDialog, "proporcja", lambda self: None)
    monkeypatch.setattr(ZaksiegujZakupDialog, "srodek_trwaly", lambda self: srodek)

    komunikaty: list[str] = []
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "information", lambda *a, **k: komunikaty.append(a[-1])
    )

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_PODPOWIEDZ_REGULY, ekran_modul._POL_ZAKSIEGUJ, timeout=10000
    ):
        ekran._zaksieguj()

    assert len(komunikaty) == 1, "po udanym księgowaniu okno ma pokazać jeden komunikat"
    tresc = komunikaty[0]
    for fraza in oczekiwane:
        assert fraza in tresc, tresc
    for fraza in zakazane:
        assert fraza not in tresc, tresc


def test_okno_leasingu_samochodu_przekazuje_limit_i_pokazuje_koszt_po_limicie(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    # Faktura leasingu 4 000 zł, samochód 200 000 zł, lit. b (150 000 zł), spłata wartości 3 000 zł:
    # poza kosztem 3 000 × 0,25 = 750 zł, w KPiR 3 250 zł (art. 23 ust. 1 pkt 47a, ust. 5c).
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn, netto="4000.00", vat="0.00")
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    ekran._tabela.selectRow(0)

    monkeypatch.setattr(ZaksiegujZakupDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(ZaksiegujZakupDialog, "miesiac", lambda self: "2026-08")
    monkeypatch.setattr(ZaksiegujZakupDialog, "kolumna_kosztu", lambda self: "15")
    monkeypatch.setattr(ZaksiegujZakupDialog, "odliczenie", lambda self: "brak")
    monkeypatch.setattr(ZaksiegujZakupDialog, "proporcja", lambda self: None)
    monkeypatch.setattr(ZaksiegujZakupDialog, "srodek_trwaly", lambda self: False)
    monkeypatch.setattr(
        ZaksiegujZakupDialog,
        "leasing_samochodu",
        lambda self: (Decimal("200000"), "b", Decimal("3000")),
    )

    komunikaty: list[str] = []
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "information", lambda *a, **k: komunikaty.append(a[-1])
    )

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_PODPOWIEDZ_REGULY, ekran_modul._POL_ZAKSIEGUJ, timeout=10000
    ):
        ekran._zaksieguj()

    assert len(komunikaty) == 1, "po udanym księgowaniu okno ma pokazać jeden komunikat"
    assert "Koszt w KPiR: 3250.00 zł." in komunikaty[0], komunikaty[0]
