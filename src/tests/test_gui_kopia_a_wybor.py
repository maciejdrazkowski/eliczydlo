"""Okno zdalne: odświeżona kopia nie zdejmuje wyboru ani pól użytkownika na ekranach z danymi z kopii.

Kopia tego samego podmiotu idzie sygnałem `kopia_odswiezona` (`KontekstPowloki`). Ekran podaje
`dialogi.PowlokaEkranu` tylko `na_zmiane_podmiotu`, a kopia nie woła go wcale. Ekrany tutaj nie podają
`na_odswiezenie_kopii`, więc kopia zostawia ich stan na miejscu.

`PowlokaEkranu` wiąże się z oknem dopiero przy pierwszym zleceniu (`_dogon`). Dlatego każdy test najpierw
wiąże ekran (`_zwiaz`), a dopiero potem ustawia stan. Bez tego sygnał kopii nie miałby odbiorcy i test
przechodziłby bez pilnowania czegokolwiek.

Gdyby kopia wołała `_na_zmiane_podmiotu`, każdy test kopii w tym pliku padłby: `_podmiot_zmieniony` każdego
z tych ekranów zeruje dokładnie ten stan (wybrana osoba w panelu ZUS, okres w sprawozdaniu i w JPK_KR_PD,
stan zer w JPK_KR_PD, lista do rozstrzygnięcia w banku, pola formularza wspólnika). Testy zmiany podmiotu
są tylko dla banku i wspólników: tam pilnują, że `na_zmiane_podmiotu` dalej czyści stan.

Zlecenie wiążące idzie do atrapy `_Zleceniodawca`, a czytanie po zleceniu do przechwyconego
`watek.wykonaj` (tam, gdzie test go używa). Wątek nie jest uruchomiony, więc żadna prawdziwa odpowiedź
nie zdejmuje pozycji z kolejki w środku testu."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from PySide6.QtWidgets import QWidget

from eliczydlo.bank.dopasowanie import WierszDoPrzejrzenia
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.dialogi_zgloszenia_zus import PanelZgloszeniaZus
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens import jpk_kr_pd as jpk_modul
from eliczydlo.gui.screens.bank import EkranBank
from eliczydlo.gui.screens.jpk_kr_pd import EkranJpkKrPd
from eliczydlo.gui.screens.sprawozdanie import EkranSprawozdanie
from eliczydlo.gui.screens.wspolnicy_spolki import EkranWspolnicySpolki
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci.polecenia import WierszOkresuObrotowego

NIP_A = "1111111111"
NIP_B = "9999999999"


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_A, "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek(cfg, tmp_path, qapp) -> WatekBazy:
    """Wątek zbudowany, nieuruchomiony: `run` nigdy nie startuje."""
    return WatekBazy(cfg, tmp_path / "test.db")


@pytest.fixture
def przechwycone(monkeypatch, watek) -> list[object]:
    """Czytanie po zleceniu idzie przez `watek.wykonaj`; tu zostaje zapisane zamiast trafić do kolejki."""
    zlecone: list[object] = []
    monkeypatch.setattr(
        watek, "wykonaj", lambda id_polecenia, *args, **kwargs: zlecone.append(id_polecenia)
    )
    return zlecone


@pytest.fixture
def okno_z_powloka(qtbot) -> QWidget:
    """Namiastka `OknoGlowne`: widżet-rodzic z atrybutem `kontekst_powloki`."""
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    rodzic.kontekst_powloki = KontekstPowloki(NIP_A, rodzic)
    return rodzic


@pytest.fixture
def panel_zgloszen(qtbot, cfg, watek, okno_z_powloka) -> PanelZgloszeniaZus:
    panel = PanelZgloszeniaZus(cfg, watek, parent=okno_z_powloka)
    qtbot.addWidget(panel)
    return panel


@pytest.fixture
def ekran_bank(qtbot, cfg, watek, okno_z_powloka) -> EkranBank:
    ekran = EkranBank(cfg, watek, parent=okno_z_powloka)
    qtbot.addWidget(ekran)
    return ekran


@pytest.fixture
def ekran_jpk(qtbot, cfg, watek, okno_z_powloka) -> EkranJpkKrPd:
    ekran = EkranJpkKrPd(cfg, watek, parent=okno_z_powloka)
    qtbot.addWidget(ekran)
    return ekran


@pytest.fixture
def ekran_sprawozdanie(qtbot, cfg, watek, okno_z_powloka) -> EkranSprawozdanie:
    ekran = EkranSprawozdanie(cfg, watek, parent=okno_z_powloka)
    qtbot.addWidget(ekran)
    return ekran


@pytest.fixture
def ekran_wspolnicy(qtbot, cfg, watek, okno_z_powloka) -> EkranWspolnicySpolki:
    ekran = EkranWspolnicySpolki(cfg, watek, parent=okno_z_powloka)
    qtbot.addWidget(ekran)
    return ekran


class _Zleceniodawca:
    """Protokół zleceniodawcy z `kontekst_powloki`: przyjmuje zlecenie i nic z nim nie robi."""

    def wykonaj(self, id_zadania, polecenie, *args, opis="", **kwargs):
        return None


def _zwiaz(ekran) -> None:
    """Pierwsze zlecenie wiąże `PowlokaEkranu` z oknem. Bez tego sygnał kopii i zmiany podmiotu nie dociera do ekranu."""
    ekran._kontekst.wyslij(_Zleceniodawca(), "test.wiazanie", lambda: None)


def test_kopia_nie_zmienia_wybranej_osoby_w_zgloszeniu_zus(panel_zgloszen, okno_z_powloka):
    """Panel zgłoszeń ZUS: wybrana osoba z umowy zostaje po kopii tego samego podmiotu.
    Panel nie ma własnego czytania po kopii, a listę osób ustawia ekran nadrzędny przez
    `ustaw_osoby`, który zachowuje wybór."""
    panel = panel_zgloszen
    _zwiaz(panel)
    umowa = SimpleNamespace(id=12, imie="Anna", nazwisko="Testowa", kod_tytulu="0411 00")
    panel.ustaw_osoby([umowa])
    indeks = panel._wybor_osoby.findData(12)
    assert indeks > 0, "kontrola pozytywna: osoba z umowy nie jest na liście osób panelu"
    panel._wybor_osoby.setCurrentIndex(indeks)
    assert panel._wybor_osoby.currentData() == 12, "kontrola pozytywna: wybór osoby nie doszedł do panelu"

    okno_z_powloka.kontekst_powloki.kopia_odswiezona.emit()

    assert panel._wybor_osoby.currentData() == 12, (
        "kopia tego samego podmiotu zdjęła wybraną osobę w zgłoszeniu ZUS"
    )


def test_kopia_nie_zdejmuje_pozycji_do_rozstrzygniecia_w_banku(ekran_bank, okno_z_powloka):
    """Bank, „Do ręcznego rozstrzygnięcia”: pozycja z dopasowania i jej zaznaczenie zostają po kopii.
    Lista przychodzi z wyniku dopasowania, a tu wstawiamy ją tym samym setterem, którego używa wynik."""
    ekran = ekran_bank
    _zwiaz(ekran)
    wiersz = WierszDoPrzejrzenia(
        pozycja_id=7,
        kwota=Decimal("125.50"),
        opis="Przelew testowy",
        kandydat=None,
        powod_braku="brak propozycji",
    )
    ekran._ustaw_do_przejrzenia((wiersz,))
    ekran._tabela_do_przejrzenia.selectRow(0)
    assert ekran._przycisk_rozstrzygnij.isEnabled(), "kontrola pozytywna: pozycja nie jest zaznaczona"

    okno_z_powloka.kontekst_powloki.kopia_odswiezona.emit()

    assert ekran._do_przejrzenia == (wiersz,), "kopia tego samego podmiotu zdjęła pozycję do rozstrzygnięcia"
    assert ekran._tabela_do_przejrzenia.rowCount() == 1, "kopia opróżniła tabelę do rozstrzygnięcia"
    assert ekran._przycisk_rozstrzygnij.isEnabled(), "kopia odznaczyła pozycję do rozstrzygnięcia"


def _okres_obrotowy(okres_id: int, rok: int) -> WierszOkresuObrotowego:
    """Okres obrotowy równy rokowi kalendarzowemu, bez zmiany roku i bez podstawy zamknięcia."""
    return WierszOkresuObrotowego(
        okres_id=okres_id,
        etykieta=str(rok),
        nazwa=str(rok),
        data_od=date(rok, 1, 1),
        data_do=date(rok, 12, 31),
        pierwszy_po_zmianie_roku=False,
        poczatek_roku_obrotowego=None,
        podstawa_zamkniecia=None,
    )


def test_kopia_nie_zmienia_wybranego_okresu_w_sprawozdaniu(ekran_sprawozdanie, okno_z_powloka, przechwycone):
    """Sprawozdanie: wybrany okres obrotowy zostaje po kopii tego samego podmiotu."""
    ekran = ekran_sprawozdanie
    _zwiaz(ekran)
    ekran._ustaw_okresy((_okres_obrotowy(3, 2026), _okres_obrotowy(4, 2025)))
    ekran._wybor_okresu.setCurrentIndex(1)
    assert ekran._okres_id() == 4, "kontrola pozytywna: wybór okresu nie doszedł do ekranu"

    okno_z_powloka.kontekst_powloki.kopia_odswiezona.emit()

    assert ekran._okres_id() == 4, "kopia tego samego podmiotu zmieniła wybrany okres sprawozdania"
    assert ekran._wybor_okresu.currentText() == "2025", "kopia przestawiła listę okresów sprawozdania"


def test_kopia_nie_zmienia_okresu_ani_stanu_zer_w_jpk_kr_pd(ekran_jpk, okno_z_powloka, przechwycone):
    """JPK_KR_PD: wybrany okres i odczytany stan zer (pola do potwierdzenia) zostają po kopii."""
    ekran = ekran_jpk
    _zwiaz(ekran)
    ekran.odswiez_okresy()
    ekran._wynik_gotowy(jpk_modul._POL_OKRESY, (_okres_obrotowy(5, 2026),))
    ekran._wybor_okresu.setCurrentIndex(1)
    ekran._wynik_gotowy(
        jpk_modul._POL_STAN, SimpleNamespace(zera=(), do_potwierdzenia=("C_1",))
    )
    assert ekran._okres_id == 5, "kontrola pozytywna: okres nie został wybrany"
    assert ekran._przycisk_potwierdz.isEnabled(), "kontrola pozytywna: stan zer nie wystawił pola do potwierdzenia"

    okno_z_powloka.kontekst_powloki.kopia_odswiezona.emit()

    assert ekran._okres_id == 5, "kopia tego samego podmiotu zdjęła wybrany okres JPK_KR_PD"
    assert ekran._wybor_okresu.currentData() == 5, "kopia przestawiła listę okresów JPK_KR_PD"
    assert ekran._ostatnie_pola == ["C_1"], "kopia zdjęła stan zer z pól do potwierdzenia"
    assert ekran._przycisk_potwierdz.isEnabled(), "kopia wyłączyła potwierdzenie zer"
    assert "C_1" in ekran._etykieta_zer.text(), "kopia zdjęła opis stanu zer z ekranu"


def test_kopia_nie_czysci_wpisanych_pol_formularza_wspolnika(ekran_wspolnicy, okno_z_powloka):
    """Wspólnicy spółki cywilnej: wpisane pola formularza dopisania wspólnika zostają po kopii."""
    ekran = ekran_wspolnicy
    _zwiaz(ekran)
    ekran._nazwa.setText("Anna Testowa")
    ekran._udzial.setText("1/2")
    ekran._od.setText("2026-01-01")
    ekran._forma.setCurrentIndex(1)
    forma = ekran._forma.currentData()
    assert forma, "kontrola pozytywna: forma opodatkowania nie została wybrana"

    okno_z_powloka.kontekst_powloki.kopia_odswiezona.emit()

    assert ekran._nazwa.text() == "Anna Testowa", "kopia tego samego podmiotu wyczyściła nazwę wspólnika"
    assert ekran._udzial.text() == "1/2", "kopia tego samego podmiotu wyczyściła udział wspólnika"
    assert ekran._od.text() == "2026-01-01", "kopia tego samego podmiotu wyczyściła datę od"
    assert ekran._forma.currentData() == forma, "kopia tego samego podmiotu zmieniła formę opodatkowania"


def test_zmiana_podmiotu_po_kopii_czysci_pozycje_do_rozstrzygniecia_w_banku(
    ekran_bank, okno_z_powloka
):
    """Po kopii lista do rozstrzygnięcia nadal stoi, a zmiana podmiotu ją zdejmuje."""
    ekran = ekran_bank
    _zwiaz(ekran)
    wiersz = WierszDoPrzejrzenia(
        pozycja_id=7,
        kwota=Decimal("125.50"),
        opis="Przelew testowy",
        kandydat=None,
        powod_braku="brak propozycji",
    )
    ekran._ustaw_do_przejrzenia((wiersz,))

    okno_z_powloka.kontekst_powloki.kopia_odswiezona.emit()
    assert ekran._do_przejrzenia == (wiersz,), "kopia zdjęła listę przed zmianą podmiotu"

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)

    assert ekran._do_przejrzenia == (), "zmiana podmiotu zostawiła pozycje do rozstrzygnięcia poprzedniego podmiotu"
    assert ekran._tabela_do_przejrzenia.rowCount() == 0, "zmiana podmiotu zostawiła wiersze tabeli poprzedniego podmiotu"


def test_zmiana_podmiotu_po_kopii_czysci_pola_formularza_wspolnika(ekran_wspolnicy, okno_z_powloka):
    """Po kopii pola formularza wspólnika nadal stoją, a zmiana podmiotu je czyści."""
    ekran = ekran_wspolnicy
    _zwiaz(ekran)
    ekran._nazwa.setText("Anna Testowa")
    ekran._udzial.setText("1/2")
    ekran._od.setText("2026-01-01")
    ekran._do.setText("2030-12-31")

    okno_z_powloka.kontekst_powloki.kopia_odswiezona.emit()
    assert ekran._nazwa.text() == "Anna Testowa", "kopia wyczyściła pola przed zmianą podmiotu"

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)

    assert ekran._nazwa.text() == "", "zmiana podmiotu zostawiła nazwę wspólnika poprzedniego podmiotu"
    assert ekran._udzial.text() == "", "zmiana podmiotu zostawiła udział wspólnika poprzedniego podmiotu"
    assert ekran._od.text() == "", "zmiana podmiotu zostawiła datę od poprzedniego podmiotu"
    assert ekran._do.text() == "", "zmiana podmiotu zostawiła datę do poprzedniego podmiotu"


def test_zmiana_podmiotu_czysci_okres_i_przyczyne_w_zgloszeniu_zus(panel_zgloszen, okno_z_powloka):
    """Numer okresu ZWUA i kod przyczyny z poprzedniego podmiotu nie zostają w panelu nowego."""
    panel = panel_zgloszen
    _zwiaz(panel)
    panel._wybor_rodzaju.setCurrentIndex(panel._wybor_rodzaju.findData("ZWUA"))
    panel._okres_id.setValue(3)
    panel._wybor_przyczyny.setCurrentIndex(1)
    assert panel._okres_id.value() == 3, "kontrola pozytywna: numer okresu nie został wpisany"
    assert panel._wybor_przyczyny.currentIndex() == 1, "kontrola pozytywna: kod przyczyny nie został wybrany"

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)

    assert panel._okres_id.value() == 0, "zmiana podmiotu zostawiła numer okresu ZWUA poprzedniego podmiotu"
    assert panel._wybor_przyczyny.currentIndex() == 0, "zmiana podmiotu zostawiła kod przyczyny poprzedniego podmiotu"
