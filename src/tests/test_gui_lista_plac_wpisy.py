"""Okno „Płace > Lista płac”: trzy dialogi wpisów na roboczej liście (nieobecność 331, ewidencja czasu pracy,
ekwiwalent za urlop) zbierają pola pod nazwy, których oczekują adaptery `klienci/polecenia.py`, i nie zamykają się
bez umowy ani pustego pola. Zapis i odmowy usługi testują testy usługi i strony; tu sprawdzamy kształt wejścia okna.
"""

from __future__ import annotations

import inspect
from decimal import Decimal
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog, QLabel, QMessageBox

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens import lista_plac as ekran_lista
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.place import WynikZmiany
from tests.conftest import NIP_TESTOWY


def _ostrzezenia(monkeypatch) -> list:
    wywolania: list = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *argumenty, **_: wywolania.append(argumenty))
    return wywolania


def test_dialog_nieobecnosci_zbiera_pola_uslugi(qtbot):
    dialog = ekran_lista._DodajNieobecnoscDialog(())
    qtbot.addWidget(dialog)
    dialog._od.setText("2026-11-01")
    dialog._do.setText("2026-11-10")
    dialog._przyczyna.setCurrentIndex(1)
    dialog._czas_pracy.setText("2025-11:tak:0,00")
    dialog._dni_u_innych.setText("30")
    dialog._podstawa_przejeta.setText("5500,5")
    assert dialog.dane() == {
        "umowa_id": None,
        "okres_od_tekst": "2026-11-01",
        "okres_do_tekst": "2026-11-10",
        "przyczyna": "brak",
        "czas_pracy_tekst": "2025-11:tak:0,00",
        "dni_u_innych_platnikow_tekst": "30",
        "podstawa_przejeta_tekst": "5500,5",
    }


def test_dialog_nieobecnosci_bez_umowy_i_przyczyny_nie_zamyka_sie(qtbot, monkeypatch):
    wywolania = _ostrzezenia(monkeypatch)
    dialog = ekran_lista._DodajNieobecnoscDialog(())
    qtbot.addWidget(dialog)
    dialog._od.setText("2026-11-01")
    dialog._do.setText("2026-11-10")
    dialog._czas_pracy.setText("2025-11:tak:0,00")
    dialog._sprobuj_zaakceptowac()
    assert len(wywolania) == 1
    assert "umowa" in wywolania[0][-1]
    assert "przyczyna" in wywolania[0][-1]
    assert dialog.result() == 0


def test_dialog_ewidencji_zbiera_pola_uslugi(qtbot):
    dialog = ekran_lista._DodajEwidencjeDialog(())
    qtbot.addWidget(dialog)
    dialog._przepracowane.setText("152,00")
    dialog._wymiar.setText("160,00")
    assert dialog.dane() == {
        "umowa_id": None,
        "godziny_przepracowane_tekst": "152,00",
        "godziny_wymiaru_tekst": "160,00",
    }


def test_dialog_ekwiwalentu_zbiera_pola_uslugi(qtbot):
    dialog = ekran_lista._DodajEkwiwalentDialog(())
    qtbot.addWidget(dialog)
    dialog._godziny.setText("40")
    dialog._podstawa.setText("6000,00")
    assert dialog.dane() == {
        "umowa_id": None,
        "godziny_tekst": "40",
        "podstawa_miesieczna_tekst": "6000,00",
    }


def test_dialog_ekwiwalentu_podpowiada_skladniki_i_miesiace_podstawy(qtbot):
    """Podpowiedz mówi, co zsumować na miesięczną podstawę (§ 15-17): stałe z miesiąca nabycia prawa,
    średnia zmiennych z 3 miesięcy (§ 16) i średnia z 12 miesięcy dla okresów dłuższych (§ 17), bez sumy wypłat i bez § 6."""
    dialog = ekran_lista._DodajEkwiwalentDialog(())
    qtbot.addWidget(dialog)
    assert dialog._podstawa.placeholderText() == "np. 6000,00"
    tekst = dialog._podpowiedz.text()
    assert "stałe składniki z miesiąca nabycia prawa do ekwiwalentu (miesiąc ustania umowy)" in tekst
    assert "średnia miesięczna składników zmiennych z 3 poprzednich miesięcy (§ 16)" in tekst
    assert "średnia miesięczna składników za okresy dłuższe z 12 poprzednich miesięcy (§ 17)" in tekst
    assert "Nie wpisuj sumy wypłat z kilku miesięcy" in tekst
    assert "§ 6" in tekst


def test_dialog_ekwiwalentu_pusta_suma_nie_zamyka_sie(qtbot, monkeypatch):
    wywolania = _ostrzezenia(monkeypatch)
    dialog = ekran_lista._DodajEkwiwalentDialog(())
    qtbot.addWidget(dialog)
    dialog._godziny.setText("5")
    dialog._sprobuj_zaakceptowac()
    assert len(wywolania) == 1
    assert "miesięczna podstawa" in wywolania[0][-1]
    assert dialog.result() == 0


def test_przycisk_nieobecnosci_wysyla_liste_i_chorobe_zgodnie_z_podpisem_polecenia(qtbot, monkeypatch, tmp_path, pomost_zadan):
    """Okno dokłada do wpisu 331 `lista_id` i rodzaj choroby. Zaakceptowany dialog wysyła kwargi, które muszą
    pasować do podpisu `polecenia.dodaj_nieobecnosc_listy_plac`: zmiana podpisu albo brakujące pole daje błąd
    tutaj, a nie TypeError przy wpisywaniu wynagrodzenia chorobowego. `opis` to opis zlecenia dla powłoki, nie pole usługi."""
    # Ekran podłącza sygnały `wynik_gotowy` i `router_bledow` z wątku w konstruktorze, więc wątek to prawdziwy
    # `WatekBazy` (jak w test_gui_lista_plac.py), a nie atrapa. Wysyłkę zastępuje lambda poniżej, więc baza nie jest czytana.
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )
    watek = WatekBazy(cfg, tmp_path / "test.db")
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    ekran = ekran_lista.EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    lista = SimpleNamespace(id=7, numer="11/2026", status=ekran_lista.STATUS_ROBOCZY)
    ekran._zaznaczona_lista = lambda: lista
    monkeypatch.setattr(ekran_lista, "_opis_listy", lambda _lista: "Lista 11/2026")
    monkeypatch.setattr(ekran_lista._DodajNieobecnoscDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        ekran_lista._DodajNieobecnoscDialog,
        "dane",
        lambda self: {
            "umowa_id": 3,
            "okres_od_tekst": "2026-11-01",
            "okres_do_tekst": "2026-11-10",
            "przyczyna": "brak",
            "czas_pracy_tekst": "2025-11:tak:0,00",
            "dni_u_innych_platnikow_tekst": "30",
            "podstawa_przejeta_tekst": "5500,5",
        },
    )
    wyslane: list[tuple[str, object, dict]] = []
    monkeypatch.setattr(
        ekran._kontekst,
        "wyslij",
        lambda watek, nazwa, polecenie, **kwargi: wyslane.append((nazwa, polecenie, kwargi)),
    )

    try:
        ekran._dodaj_nieobecnosc()

        assert len(wyslane) == 1
        nazwa, polecenie, kwargi = wyslane[0]
        assert nazwa == "lista_plac_dodaj_nieobecnosc"
        assert polecenie is ekran_lista.polecenia.dodaj_nieobecnosc_listy_plac
        assert kwargi["lista_id"] == 7
        assert kwargi["rodzaj"] == ekran_lista.polecenia.RODZAJ_NIEOBECNOSCI_CHOROBA
        assert kwargi["umowa_id"] == 3
        polecenie_kwargi = {k: v for k, v in kwargi.items() if k != "opis"}
        inspect.signature(polecenie).bind_partial(**polecenie_kwargi)
    finally:
        watek.zatrzymaj()
        watek.wait()


def _pozycja_listy(**pola):
    dane = dict(
        id=21, lista_plac_id=7, umowa_id=1, rodzaj_umowy=None, kod_tytulu="011000", brutto=Decimal("6000.00"),
        zdrowotna=Decimal("0"), zaliczka=Decimal("0"), netto=Decimal("0"), koszt_pracodawcy=Decimal("0"),
        data_rachunku=None, naleznosc_od_uczestnika=Decimal("0"),
    )
    dane.update(pola)
    return SimpleNamespace(**dane)


@pytest.fixture
def watek_pusty(qtbot, tmp_path, pomost_zadan):
    """Prawdziwy wątek bazy na pustej bazie, jak w test_gui_lista_plac.py. Ekran podłącza `wynik_gotowy`,
    rejestruje `router_bledow` i przy starcie czyta listy przez powłokę (`ustaw_powloke`), więc atrapa się nie nadaje."""
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )
    watek = WatekBazy(cfg, tmp_path / "test.db")
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def _ekran_z_pozycja(qtbot, watek_pusty, pozycja):
    cfg, watek = watek_pusty
    ekran = ekran_lista.EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    # Odczyty startowe wracają z wątku. Czekamy na nie, zanim test podmieni dane ekranu.
    qtbot.waitUntil(lambda: not ekran._oczekiwane, timeout=5000)
    ekran._zaznaczona_lista = lambda: SimpleNamespace(id=7, numer="11/2026", status=ekran_lista.STATUS_ROBOCZY)
    ekran._umowy = (SimpleNamespace(id=1, imie="Anna", nazwisko="Testowa", rodzaj="umowa_o_prace"),)
    ekran._pozycje = (pozycja,)
    ekran._pokaz_pozycje()
    return ekran


def test_kolumna_rodzaj_pokazuje_rodzaj_pozycji_a_brak_z_numerem(qtbot, watek_pusty):
    """Kolumna „Rodzaj” bierze rodzaj z pozycji (z chwili naliczenia), nie z karty osoby. Pozycja bez
    rodzaju (sprzed migracji 0343) pokazuje „brak (wpisz)” z numerem, żeby wiadomo było, którą wpisać.
    Karta osoby to umowa o pracę, a pozycja z umową zlecenia: w kolumnie ma być zlecenie."""
    ekran = _ekran_z_pozycja(qtbot, watek_pusty, _pozycja_listy(rodzaj_umowy="umowa_zlecenia"))
    # Kolumna 0 to „Nr”, 1 to osoba, 2 to rodzaj.
    assert ekran._tabela_pozycji.item(0, 2).text() == "Umowa zlecenia"

    # Drugi ekran na tym samym wątku rejestrowałby te same `id` w routerze, więc pozycję podmienia ten sam ekran.
    ekran._pozycje = (_pozycja_listy(id=22, rodzaj_umowy=None),)
    ekran._pokaz_pozycje()
    assert ekran._tabela_pozycji.item(0, 2).text() == "brak (wpisz), pozycja nr 22"


def test_dialog_rodzaju_bez_wyboru_odmawia_i_nic_nie_wysyla(qtbot, monkeypatch, watek_pusty):
    """Dialog zaczyna od „— wybierz —”. Zatwierdzenie bez wyboru daje ostrzeżenie i nie wysyła polecenia."""
    ostrzezenia = _ostrzezenia(monkeypatch)
    monkeypatch.setattr(
        ekran_lista.QInputDialog, "getItem", lambda *a, **k: (ekran_lista._WYBIERZ_RODZAJ, True)
    )
    wyslane: list = []
    ekran = _ekran_z_pozycja(qtbot, watek_pusty, _pozycja_listy())
    ekran._tabela_pozycji.setCurrentCell(0, 0)
    ekran._kontekst = SimpleNamespace(wyslij=lambda *a, **k: wyslane.append(a))

    ekran._rodzaj_pozycji()

    assert len(ostrzezenia) == 1
    assert wyslane == []


def test_dialog_rodzaju_przy_pozycji_z_rodzajem_pozwala_poprawic(qtbot, monkeypatch, watek_pusty):
    """Pozycja z rodzajem też otwiera wybór: rodzaj wpisany poleceniem da się poprawić
    ze śladem w dzienniku. Zapis idzie tym samym poleceniem; odmowę (np. umowa o pracę na ryczałt) mówi usługa."""
    pytano: list = []
    monkeypatch.setattr(
        ekran_lista.QInputDialog, "getItem", lambda *a, **k: pytano.append(a) or ("Umowa zlecenia", True)
    )
    wyslane: list = []
    ekran = _ekran_z_pozycja(qtbot, watek_pusty, _pozycja_listy(rodzaj_umowy="umowa_o_prace"))
    ekran._tabela_pozycji.setCurrentCell(0, 0)
    ekran._kontekst = SimpleNamespace(
        wyslij=lambda watek, id_polecenia, polecenie, **kwargi: wyslane.append((id_polecenia, polecenie, kwargi))
    )

    ekran._rodzaj_pozycji()

    assert len(pytano) == 1
    assert len(wyslane) == 1
    id_polecenia, polecenie, kwargi = wyslane[0]
    assert id_polecenia == ekran_lista._POL_RODZAJ_POZYCJI
    assert polecenie is ekran_lista.polecenia.ustaw_rodzaj_pozycji_listy_plac
    assert kwargi["pozycja_id"] == 21
    assert kwargi["rodzaj"] == "umowa_zlecenia"


def test_rodzaj_pozycji_jest_w_routerze_bledow_okna(qtbot, monkeypatch, watek_pusty):
    """Polecenie rodzaju pozycji bez obsługi w routerze zostawia zasłonę po odmowie i nie odświeża
    po sukcesie. Okno rejestruje błąd tego polecenia w routerze, tak jak pozostałe zapisy listy."""
    cfg, watek = watek_pusty
    zarejestrowane: dict = {}
    monkeypatch.setattr(
        watek.router_bledow,
        "zarejestruj",
        lambda id_polecenia, obsluga: zarejestrowane.setdefault(id_polecenia, obsluga),
    )
    ekran = ekran_lista.EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)

    assert ekran_lista._POL_RODZAJ_POZYCJI in zarejestrowane
    assert zarejestrowane[ekran_lista._POL_RODZAJ_POZYCJI] == ekran._blad


def test_autorskie_pozycji_jest_w_routerze_bledow_okna(qtbot, monkeypatch, watek_pusty):
    """Brutto z praw autorskich bez rejestracji w routerze zostawia zasłonę „Wczytywanie danych” po odmowie,
    bo błąd nie trafia do ekranu. Polecenie ma własną obsługę jak rodzaj pozycji."""
    cfg, watek = watek_pusty
    zarejestrowane: dict = {}
    monkeypatch.setattr(
        watek.router_bledow,
        "zarejestruj",
        lambda id_polecenia, obsluga: zarejestrowane.setdefault(id_polecenia, obsluga),
    )
    ekran = ekran_lista.EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)

    assert zarejestrowane[ekran_lista._POL_AUTORSKIE_POZYCJI] == ekran._blad


def test_autorskie_pozycji_po_sukcesie_odswieza_liste(qtbot, monkeypatch, watek_pusty):
    """Zapis brutto z praw autorskich ma przeładować listy. Bez wpisu w krotce zapis kończyłby się
    bez odświeżenia i bez zdjęcia zasłony."""
    ekran = _ekran_z_pozycja(qtbot, watek_pusty, _pozycja_listy())
    odswiezenia: list = []
    monkeypatch.setattr(ekran, "_pokaz", lambda: odswiezenia.append(1))
    ekran._kontekst = SimpleNamespace(przyjmij=lambda _id: True)

    ekran._wynik_gotowy(ekran_lista._POL_AUTORSKIE_POZYCJI, None)

    assert odswiezenia == [1]


def test_dialog_podstawy_chorobowej_wysyla_polecenie_z_pozycja(qtbot, monkeypatch, watek_pusty):
    """Podstawa chorobowa pozycji zatwierdzonej listy idzie poleceniem `ustaw_podstawe_chorobowej_pozycji` z numerem
    pozycji i wpisaną kwotą. Zapis i odmowę wykonuje usługa, więc okno tylko przekazuje tekst."""
    monkeypatch.setattr(ekran_lista.QInputDialog, "getText", lambda *a, **k: ("3550,00", True))
    wyslane: list = []
    ekran = _ekran_z_pozycja(qtbot, watek_pusty, _pozycja_listy())
    ekran._tabela_pozycji.setCurrentCell(0, 0)
    ekran._kontekst = SimpleNamespace(
        wyslij=lambda watek, id_polecenia, polecenie, **kwargi: wyslane.append((id_polecenia, polecenie, kwargi))
    )

    ekran._podstawa_chorobowa()

    assert len(wyslane) == 1
    id_polecenia, polecenie, kwargi = wyslane[0]
    assert id_polecenia == ekran_lista._POL_PODSTAWA_CHOROBOWA
    assert polecenie is ekran_lista.polecenia.ustaw_podstawe_chorobowej_pozycji
    assert kwargi["pozycja_id"] == 21
    assert kwargi["podstawa_tekst"] == "3550,00"


def test_podstawa_chorobowa_jest_w_routerze_bledow_okna(qtbot, monkeypatch, watek_pusty):
    """Bez rejestracji w routerze odmowa zostawia zasłonę „Wczytywanie danych” po błędzie. Polecenie ma obsługę
    jak rodzaj i brutto z praw autorskich."""
    cfg, watek = watek_pusty
    zarejestrowane: dict = {}
    monkeypatch.setattr(
        watek.router_bledow,
        "zarejestruj",
        lambda id_polecenia, obsluga: zarejestrowane.setdefault(id_polecenia, obsluga),
    )
    ekran = ekran_lista.EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)

    assert zarejestrowane[ekran_lista._POL_PODSTAWA_CHOROBOWA] == ekran._blad


def test_zatwierdzenie_z_ostrzezeniem_o_pliku_dra_pokazuje_je_w_oknie(qtbot, monkeypatch, watek_pusty):
    """Zatwierdzenie zapisane w bazie, a plik DRA nie zmienił nazwy: okno pokazuje ostrzeżenie (QMessageBox.warning)
    i przeładowuje listy. Odmowa usługi idzie inną drogą, więc to nie jest błąd zapisu."""
    ostrzezenia = _ostrzezenia(monkeypatch)
    ekran = _ekran_z_pozycja(qtbot, watek_pusty, _pozycja_listy())
    odswiezenia: list = []
    monkeypatch.setattr(ekran, "_pokaz", lambda: odswiezenia.append(1))
    ekran._kontekst = SimpleNamespace(przyjmij=lambda _id: True)
    tresc = "Zmiana jest zapisana w bazie, ale nie udało się zmienić nazwy pliku DRA 2026-11-dra.xml."

    ekran._wynik_gotowy(ekran_lista._POL_ZATWIERDZ, WynikZmiany(uwagi=(tresc,)))

    assert len(ostrzezenia) == 1
    assert tresc in ostrzezenia[0][-1]
    assert odswiezenia == [1]


def test_podstawa_chorobowa_po_sukcesie_odswieza_liste(qtbot, monkeypatch, watek_pusty):
    """Zapis podstawy chorobowej przeładowuje listy jak brutto z praw autorskich. Bez wpisu w krotce zasłona zostaje."""
    ekran = _ekran_z_pozycja(qtbot, watek_pusty, _pozycja_listy())
    odswiezenia: list = []
    monkeypatch.setattr(ekran, "_pokaz", lambda: odswiezenia.append(1))
    ekran._kontekst = SimpleNamespace(przyjmij=lambda _id: True)

    ekran._wynik_gotowy(ekran_lista._POL_PODSTAWA_CHOROBOWA, None)

    assert odswiezenia == [1]


def test_dialog_nieobecnosci_zdanie_o_dniach_przed_praca_widoczne_stale(qtbot):
    # Zdanie o dniach sprzed rozpoczęcia pracy w programie stoi pod polem, zawija się i jest widoczne bez podpowiedzi.
    # Przed poprawką tekst był tylko w placeholderze pola, który znika po wpisaniu pierwszego znaku.
    dialog = ekran_lista._DodajNieobecnoscDialog(())
    qtbot.addWidget(dialog)
    dialog.show()
    zdania = [e for e in dialog.findChildren(QLabel) if "Wlicz też dni chorobowego u Ciebie" in e.text()]
    assert len(zdania) == 1
    assert zdania[0].wordWrap()
    assert zdania[0].isVisible()
    assert "przed rozpoczęciem pracy w programie" in zdania[0].text()
