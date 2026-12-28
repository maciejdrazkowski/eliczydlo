"""Ekran JPK_KR_PD: przycisk potwierdzenia zakresu spółki.

Zakres (załącznik nr 3) potwierdza się wyłącznie po wybraniu
okresu. Bez okresu przycisk jest wyłączony, a kliknięcie nie wysyła żadnego
zlecenia do bazy, więc nie zapisuje nic w dzienniku.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

from PySide6.QtWidgets import QMessageBox, QWidget

from eliczydlo.bledy import KsiegiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.jpk_kr_pd import EkranJpkKrPd
from eliczydlo.gui.watek_bazy import WatekBazy

NIP_A = "1111111111"


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_A, "forma_prawna": "sp_zoo"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
        "sciezki": {"eksport": "eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek(cfg, tmp_path, qapp) -> WatekBazy:
    """Wątek zbudowany, nieuruchomiony: zlecenia nie idą do bazy."""
    return WatekBazy(cfg, tmp_path / "test.db")


@pytest.fixture
def okno_z_powloka(qtbot) -> QWidget:
    """Namiastka `OknoGlowne` z atrybutem `kontekst_powloki`. Osobna fixtura,
    żeby rodzic żył tyle co ekran (jak w `test_gui_rachunki_bankowe_blad_zalegly`)."""
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    rodzic.kontekst_powloki = KontekstPowloki(NIP_A, rodzic)
    return rodzic


@pytest.fixture
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranJpkKrPd:
    e = EkranJpkKrPd(cfg, watek, parent=okno_z_powloka)
    qtbot.addWidget(e)
    return e


def test_przycisk_zakresu_wylaczony_bez_okresu(ekran):
    assert ekran._okres_id is None
    assert not ekran._przycisk_zakres.isEnabled()


def test_przycisk_zakresu_wlaczany_po_wyborze_okresu(ekran, monkeypatch):
    # Prawdziwa ścieżka: combo z okresem, wybór okresu woła `_okres_wybrany`.
    # Odświeżenie stanu (usługi, baza) wyłączone, bo sprawdzamy tylko przycisk.
    monkeypatch.setattr(ekran, "_odswiez_stan", lambda okres_id: None)
    ekran._wybor_okresu.addItem("— wybierz okres —", None)
    ekran._wybor_okresu.addItem("2026", 7)
    ekran._wybor_okresu.setCurrentIndex(1)
    assert ekran._okres_id == 7
    assert ekran._przycisk_zakres.isEnabled()

    ekran._wybor_okresu.setCurrentIndex(0)
    assert ekran._okres_id is None
    assert not ekran._przycisk_zakres.isEnabled()


def test_pytanie_o_zakres_nie_wymienia_cit_estonskiego(ekran, monkeypatch):
    # CIT estoński program wykrywa z kartoteki sam, więc pytanie o zakres go nie wymienia.
    pytania: list[str] = []

    def pytanie(_rodzic, _tytul, tekst, *_a, **_k):
        pytania.append(tekst)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", pytanie)
    wyslane: list[object] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(a))
    ekran._okres_id = 7
    ekran._potwierdz_zakres()
    assert len(pytania) == 1
    assert "CIT estoński" not in pytania[0]
    assert "Załącznika nr 3" in pytania[0]
    assert wyslane == []


def test_potwierdz_zakres_bez_okresu_nie_wysyla_zlecenia(ekran, monkeypatch):
    wyslane: list[object] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(a))
    ekran._okres_id = None
    ekran._potwierdz_zakres()
    assert wyslane == []


# --- odpowiedź w pytaniu: „Nie” nie wysyła nic, „Tak” wysyła dokładnie jedno zlecenie ---


def test_zmiana_okresu_czysci_plik_i_korekte(ekran, monkeypatch):
    """Plik za 2026 i zaznaczona korekta nie przechodzą na 2025: przycisk „Otwórz plik” nie wskazuje już pliku,
    a korekta wraca do odznaczonej. Bez tego „Otwórz plik” pokazałby plik za inny okres."""
    monkeypatch.setattr(ekran, "_odswiez_stan", lambda okres_id: None)
    ekran._wybor_okresu.addItem("— wybierz okres —", None)
    ekran._wybor_okresu.addItem("2026", 7)
    ekran._wybor_okresu.addItem("2025", 6)
    ekran._wybor_okresu.setCurrentIndex(1)
    ekran._otworz_plik.ustaw_plik("eksport/JPK_KR_PD_2026.xml")
    ekran._checkbox_korekta.setChecked(True)

    ekran._wybor_okresu.setCurrentIndex(2)

    assert ekran._otworz_plik._sciezka is None
    assert not ekran._checkbox_korekta.isChecked()


def test_zmiana_okresu_czysci_stary_wynik_zanim_przyjdzie_nowy(ekran, monkeypatch):
    """Sumy poprzedniego okresu nie zostają na ekranie po wyborze innego. Podgląd nowego okresu może potem odmówić
    zaległym zapisem, a wtedy na ekranie nie ma starych danych, tylko odmowa w oknie. Przed poprawką tekst zostawał,
    choć wybrany był inny okres."""
    monkeypatch.setattr(ekran, "_odswiez_stan", lambda okres_id: None)
    ekran._wybor_okresu.addItem("— wybierz okres —", None)
    ekran._wybor_okresu.addItem("2026", 7)
    ekran._wybor_okresu.addItem("2025", 6)
    ekran._wybor_okresu.setCurrentIndex(1)
    ekran._wynik.setPlainText("JPK_KR_PD: 2026-01-01 – 2026-12-31, urząd 2213")

    ekran._wybor_okresu.setCurrentIndex(2)

    assert ekran._wynik.toPlainText() == ""


def test_zmiana_podmiotu_czysci_plik_korekte_i_zapis(ekran):
    """Zmiana podmiotu zdejmuje wszystko, co dotyczy poprzedniej spółki: plik, korektę i napis „Zapisano”."""
    ekran._otworz_plik.ustaw_plik("eksport/JPK_KR_PD_2026.xml")
    ekran._checkbox_korekta.setChecked(True)
    ekran._etykieta_zapisu.setText("Zapisano JPK_KR_PD_2026.xml")

    ekran._podmiot_zmieniony("podmiot-drugi")

    assert ekran._otworz_plik._sciezka is None
    assert not ekran._checkbox_korekta.isChecked()
    assert ekran._etykieta_zapisu.text() == ""


def _pytania_zwracaja(monkeypatch, odpowiedz) -> list[str]:
    """Podmienia `QMessageBox.question` na odpowiedź `odpowiedz`; zwraca tytuły pytań, które padły."""
    tytuly: list[str] = []

    def pytanie(_rodzic, tytul, _tekst, *_a, **_k):
        tytuly.append(tytul)
        return odpowiedz

    monkeypatch.setattr(QMessageBox, "question", pytanie)
    return tytuly


def _wyslania(ekran, monkeypatch) -> list[tuple[tuple, dict]]:
    """Zapisuje każde wywołanie `_kontekst.wyslij` (argumenty pozycyjne i nazwane)."""
    wyslane: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append((a, k)))
    return wyslane


_TAK = QMessageBox.StandardButton.Yes
_NIE = QMessageBox.StandardButton.No


@pytest.mark.parametrize(("odpowiedz", "zlecen"), [(_TAK, 1), (_NIE, 0)], ids=["tak", "nie"])
def test_zakres_zapisuje_sie_tylko_po_tak(ekran, monkeypatch, odpowiedz, zlecen):
    tytuly = _pytania_zwracaja(monkeypatch, odpowiedz)
    wyslane = _wyslania(ekran, monkeypatch)
    monkeypatch.setattr(ekran._zaslona, "pokaz", lambda *a, **k: None)
    ekran._okres_id = 7
    ekran._potwierdz_zakres()
    assert tytuly == ["Potwierdzenie zakresu"]
    assert len(wyslane) == zlecen
    if zlecen:
        (_watek, polecenie, funkcja, okres_id, zakresy), _k = wyslane[0]
        assert polecenie == "jpk_kr_pd.zakres"
        assert funkcja is polecenia.potwierdz_zakres_jpk_kr_pd
        assert okres_id == 7
        assert zakresy == ["zalacznik_3"]


@pytest.mark.parametrize(("odpowiedz", "zlecen"), [(_TAK, 1), (_NIE, 0)], ids=["tak", "nie"])
def test_zera_zapisuja_sie_tylko_po_tak(ekran, monkeypatch, odpowiedz, zlecen):
    tytuly = _pytania_zwracaja(monkeypatch, odpowiedz)
    wyslane = _wyslania(ekran, monkeypatch)
    monkeypatch.setattr(ekran._zaslona, "pokaz", lambda *a, **k: None)
    ekran._okres_id = 7
    ekran._ostatnie_pola = ["K_1", "K_3"]
    ekran._potwierdz_zera()
    assert tytuly == ["Potwierdzenie zer"]
    assert len(wyslane) == zlecen
    if zlecen:
        (_watek, polecenie, funkcja, okres_id, pola), _k = wyslane[0]
        assert polecenie == "jpk_kr_pd.zera"
        assert funkcja is polecenia.potwierdz_zera_jpk_kr_pd
        assert okres_id == 7
        assert pola == ["K_1", "K_3"]


@pytest.mark.parametrize(("odpowiedz", "zlecen"), [(_TAK, 1), (_NIE, 0)], ids=["tak", "nie"])
def test_nadpisanie_pliku_zapisuje_sie_tylko_po_tak(ekran, monkeypatch, odpowiedz, zlecen):
    # Odmowa „plik istnieje” pyta o nadpisanie; „Tak” ponawia generowanie z `nadpisz=True`.
    tytuly = _pytania_zwracaja(monkeypatch, odpowiedz)
    wyslane = _wyslania(ekran, monkeypatch)
    monkeypatch.setattr(ekran._zaslona, "pokaz", lambda *a, **k: None)
    monkeypatch.setattr(ekran._zaslona, "ukryj", lambda *a, **k: None)
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)
    ekran._okres_id = 7
    odmowa = KsiegiError(
        "Plik JPK_KR_PD za ten okres już istnieje.", kod="ksiegi.jpk_kr_pd_plik_istnieje"
    )
    ekran._blad("jpk_kr_pd.generuj", odmowa)
    assert tytuly == ["Plik istnieje"]
    assert len(wyslane) == zlecen
    if zlecen:
        (_watek, polecenie, funkcja, okres_id), k = wyslane[0]
        assert polecenie == "jpk_kr_pd.generuj"
        assert funkcja is polecenia.generuj_jpk_kr_pd
        assert okres_id == 7
        # Okno zawsze przekazuje korektę z pola wyboru (CelZlozenia), domyślnie odznaczonego.
        assert k == {"nadpisz": True, "korekta": False}


def test_generuj_wysyla_jedno_zlecenie_bez_nadpisania(ekran, monkeypatch):
    wyslane = _wyslania(ekran, monkeypatch)
    monkeypatch.setattr(ekran._zaslona, "pokaz", lambda *a, **k: None)
    ekran._okres_id = 7
    ekran._generuj()
    assert len(wyslane) == 1
    (_watek, polecenie, funkcja, okres_id), k = wyslane[0]
    assert (polecenie, okres_id, k) == ("jpk_kr_pd.generuj", 7, {"korekta": False})
    assert funkcja is polecenia.generuj_jpk_kr_pd
