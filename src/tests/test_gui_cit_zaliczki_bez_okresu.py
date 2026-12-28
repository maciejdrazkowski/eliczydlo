"""Ekran CIT w oknie: lista zaliczek CIT czekających na okres obrotowy i wskazanie okresu.

Lista i wskazanie idą tymi samymi funkcjami co strona (`cit/zaliczka/okres`) i CLI
`podatki wplata uzupelnij-okres` (`klienci.polecenia`). Okno nie wybiera okresu samo:
okres wybiera człowiek z listy okresów tej wpłaty. Test podmienia wysyłkę do wątku, więc
sprawdza, jakie polecenie i jakie argumenty idą do usługi, a nie zapis w bazie.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

from PySide6.QtWidgets import QWidget

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens import cit as cit_modul
from eliczydlo.gui.screens.cit import _POL_WSKAZ_OKRES, _POL_ZALICZKI_BEZ_OKRESU, EkranCit
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.podatki import WynikZapisuWplaty, ZaliczkaCitBezOkresu

NIP_A = "1111111111"
NIP_B = "9999999999"

# Zaliczka 10 000,00 zł za wrzesień 2027 leży w miesiącu granicy: dwa okresy, id 1 i 2.
ZALICZKA = ZaliczkaCitBezOkresu(
    id=7,
    data_wplaty="2027-09-10",
    okres="2027-09",
    kwota="10 000,00",
    okresy=((1, "przed podziałem (2027-07-01–2027-09-29)"), (2, "likwidacja (2027-09-30–2027-12-31)")),
)


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Spółka", "nip": NIP_A, "forma_prawna": "sp_zoo"},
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
    """Wątek ZBUDOWANY, nieuruchomiony: `router_bledow` i sygnał `wynik_gotowy` są gotowe po konstruktorze."""
    return WatekBazy(cfg, tmp_path / "test.db")


@pytest.fixture
def okno_z_powloka(qtbot) -> QWidget:
    """Namiastka `OknoGlowne` z atrybutem `kontekst_powloki`, tyle, ile szuka `dialogi.znajdz_powloke`."""
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    rodzic.kontekst_powloki = KontekstPowloki(NIP_A, rodzic)
    return rodzic


@pytest.fixture
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranCit:
    e = EkranCit(cfg, watek, parent=okno_z_powloka)
    qtbot.addWidget(e)
    return e


def test_lista_pokazuje_wplate_i_okresy_tej_wplaty(ekran):
    """Wpłata zaliczki za miesiąc granicy trafia do listy z numerem, datą, miesiącem i kwotą. Okresy do wyboru
    są okresami tej wpłaty, a lista startuje na „— wybierz —”, więc program nie wybiera okresu sam.
    MUTACJA: usuń `self._lista_okresow_zaliczki.addItem(_NAPIS_WYBIERZ, None)` z `_zbuduj_zaliczki_bez_okresu`
    albo pętlę `for numer, opis in ...okresy` z `_zaliczka_zaznaczona` — test czerwienieje."""
    ekran._pokaz_zaliczki_bez_okresu((ZALICZKA,))

    tabela = ekran._tabela_zaliczek_bez_okresu
    assert tabela.rowCount() == 1
    assert [tabela.item(0, kolumna).text() for kolumna in range(4)] == ["7", "2027-09-10", "2027-09", "10 000,00"]

    tabela.setCurrentCell(0, 0)
    assert ekran._lista_okresow_zaliczki.count() == 3  # „— wybierz —” plus dwa okresy miesiąca
    assert ekran._lista_okresow_zaliczki.currentData() is None
    assert ekran._przycisk_wskaz_okres.isEnabled() is False


def test_wskazanie_okresu_idzie_do_tej_samej_funkcji_co_strona_i_cli(ekran, monkeypatch):
    """Przycisk wysyła do usługi `ustal_okres_wplaty_cit` numer wpłaty i numer okresu wybrany z listy: ta sama
    funkcja co strona i CLI. Przed wyborem okresu przycisk jest wyłączony.
    MUTACJA: podmień w `_wskaz_okres_zaliczki` funkcję na inną albo zamień argumenty miejscami — test czerwienieje."""
    wyslane: list[tuple[object, object, tuple[object, ...]]] = []
    monkeypatch.setattr(
        ekran._kontekst,
        "wyslij",
        lambda _watek, id_polecenia, funkcja, *args, **_kwargs: wyslane.append((id_polecenia, funkcja, args)),
    )
    ekran._pokaz_zaliczki_bez_okresu((ZALICZKA,))
    ekran._tabela_zaliczek_bez_okresu.setCurrentCell(0, 0)
    ekran._lista_okresow_zaliczki.setCurrentIndex(2)  # okres nr 2: likwidacja

    assert ekran._przycisk_wskaz_okres.isEnabled() is True
    ekran._przycisk_wskaz_okres.click()

    assert wyslane == [(_POL_WSKAZ_OKRES, polecenia.ustal_okres_wplaty_cit, (7, 2))]
    assert ekran._przycisk_wskaz_okres.isEnabled() is False


def test_odmowa_wskazania_okresu_wlacza_przycisk_z_powrotem_i_wysylka_idzie_ponownie(ekran, monkeypatch):
    """Odmowa `ustal_okres_wplaty_cit` wraca przez router błędów. Wpłata i okres dalej są wybrane, więc przycisk
    wraca do życia, a drugie kliknięcie wysyła tę samą prośbę ponownie.
    MUTACJA: usuń gałąź `elif id_polecenia == _POL_WSKAZ_OKRES: self._ustaw_stan_wskazania_okresu()` z `EkranCit._blad`
    — przycisk zostaje wyłączony i test czerwienieje."""
    monkeypatch.setattr(cit_modul, "pokaz_blad_domenowy", lambda *_args, **_kwargs: None)
    wyslane: list[tuple[object, object, tuple[object, ...]]] = []
    monkeypatch.setattr(
        ekran._kontekst,
        "wyslij",
        lambda _watek, id_polecenia, funkcja, *args, **_kwargs: wyslane.append((id_polecenia, funkcja, args)),
    )
    ekran._pokaz_zaliczki_bez_okresu((ZALICZKA,))
    ekran._tabela_zaliczek_bez_okresu.setCurrentCell(0, 0)
    ekran._lista_okresow_zaliczki.setCurrentIndex(2)  # okres nr 2: likwidacja
    ekran._przycisk_wskaz_okres.click()
    assert ekran._przycisk_wskaz_okres.isEnabled() is False

    ekran._watek.router_bledow.obsluz(_POL_WSKAZ_OKRES, RuntimeError("okres zamknięty"))

    assert ekran._przycisk_wskaz_okres.isEnabled() is True
    ekran._przycisk_wskaz_okres.click()
    assert wyslane == [(_POL_WSKAZ_OKRES, polecenia.ustal_okres_wplaty_cit, (7, 2))] * 2


def test_bez_wybranego_okresu_nie_ma_wskazania(ekran):
    """Sama zaznaczona wpłata bez okresu z listy nie włącza przycisku: program nie zgaduje okresu."""
    ekran._pokaz_zaliczki_bez_okresu((ZALICZKA,))
    assert ekran._przycisk_wskaz_okres.isEnabled() is False

    ekran._tabela_zaliczek_bez_okresu.setCurrentCell(0, 0)
    assert ekran._przycisk_wskaz_okres.isEnabled() is False


def test_zmiana_podmiotu_czysci_liste_cudzych_wplat(ekran):
    """Lista należy do podmiotu: po przełączeniu nie zostaje z wpłatami poprzedniej spółki.
    MUTACJA: usuń `self._wyczysc_zaliczki_bez_okresu(...)` z `_podmiot_zmieniony` — test czerwienieje."""
    ekran._pokaz_zaliczki_bez_okresu((ZALICZKA,))

    ekran._podmiot_zmieniony(NIP_B)

    assert ekran._tabela_zaliczek_bez_okresu.rowCount() == 0
    assert ekran._lista_okresow_zaliczki.count() == 1
    assert ekran._przycisk_wskaz_okres.isEnabled() is False


def test_odmowa_odczytu_listy_mowi_wprost_ze_nie_wczytano(ekran, monkeypatch):
    """Odmowa odczytu idzie przez router błędów. Lista nie jest wczytana, więc ekran mówi to wprost, zamiast
    pokazać pustą tabelę jako „nie ma zaliczek".
    MUTACJA: usuń `router.zarejestruj` dla `_POL_ZALICZKI_BEZ_OKRESU` z `EkranCit.__init__` — test czerwienieje."""
    monkeypatch.setattr(cit_modul, "pokaz_blad_domenowy", lambda *_args, **_kwargs: None)

    ekran._watek.router_bledow.obsluz(_POL_ZALICZKI_BEZ_OKRESU, RuntimeError("odmowa odczytu"))

    assert ekran._etykieta_zaliczki_bez_okresu.text() == cit_modul._ZALICZKI_BEZ_OKRESU_NIE_WCZYTANE


def test_udane_wskazanie_czysci_wynik_zaliczki_i_czyta_liste_od_nowa(ekran, monkeypatch):
    """Po zapisanym okresie zaliczka narastająco liczona wcześniej jest nieaktualna, więc okno ją czyści
    i czyta listę od nowa: wpłata z listy ma już okres i znika z niej.
    MUTACJA: usuń `self.odswiez_zaliczki_bez_okresu()` z gałęzi `_POL_WSKAZ_OKRES` — test czerwienieje."""
    wyslane: list[object] = []
    monkeypatch.setattr(
        ekran._kontekst,
        "wyslij",
        lambda _watek, id_polecenia, funkcja, *args, **_kwargs: wyslane.append(id_polecenia),
    )
    monkeypatch.setattr(cit_modul.QMessageBox, "information", staticmethod(lambda *_a, **_k: None))
    ekran._wplata_okres_w_toku = 7

    ekran._wynik_gotowy(_POL_WSKAZ_OKRES, None)

    assert wyslane == [_POL_ZALICZKI_BEZ_OKRESU]
    assert ekran._przycisk_wskaz_okres.isEnabled() is False


def test_formularz_wplaty_cit_pokazuje_okres_tylko_dla_miesiaca_granicy(ekran):
    """Okno CIT dla spółki: w miesiącu, który dzieli granicę okresów, formularz wpłaty pokazuje wybór okresu
    z dwoma okresami; w miesiącu w jednym okresie pola nie ma. Ręcznie: luty 2027 ma 2026/2027 i likwidację.
    Na starym kodzie formularza wpłaty w oknie CIT nie ma, więc atrybut combo nie istnieje i test pada na błędzie."""
    from eliczydlo.gui.screens.cit import _POL_OKRESY_WPLATY_CIT
    dwa = (
        polecenia.WierszOkresuObrotowego(okres_id=7, etykieta="2026/2027", nazwa="2026/2027", data_od=date(2026, 7, 1),
                                         data_do=date(2027, 2, 14), pierwszy_po_zmianie_roku=False,
                                         poczatek_roku_obrotowego=None, podstawa_zamkniecia=None),
        polecenia.WierszOkresuObrotowego(okres_id=8, etykieta="likwidacja", nazwa="likwidacja", data_od=date(2027, 2, 15),
                                         data_do=date(2027, 6, 30), pierwszy_po_zmianie_roku=False,
                                         poczatek_roku_obrotowego=None, podstawa_zamkniecia=None),
    )
    ekran._odswiez_formularz_wplaty_cit("2027-02")
    ekran._wynik_gotowy(_POL_OKRESY_WPLATY_CIT, dwa)
    assert ekran._pole_okres_obrotowy_wplaty_cit.isHidden() is False
    assert ekran._pole_okres_obrotowy_wplaty_cit.count() == 3  # „— bez wskazania —” plus dwa okresy
    ekran._odswiez_formularz_wplaty_cit("2027-03")
    ekran._wynik_gotowy(_POL_OKRESY_WPLATY_CIT, ())
    assert ekran._pole_okres_obrotowy_wplaty_cit.isHidden()


def _okresy_granicy() -> tuple[polecenia.WierszOkresuObrotowego, ...]:
    """Dwa okresy luty 2027: 2026/2027 do 14.02 (nr 7) i likwidacja od 15.02 (nr 8)."""
    return (
        polecenia.WierszOkresuObrotowego(
            okres_id=7, etykieta="2026/2027 (2026-07-01–2027-02-14, otwarty)", nazwa="2026/2027",
            data_od=date(2026, 7, 1), data_do=date(2027, 2, 14), pierwszy_po_zmianie_roku=False,
            poczatek_roku_obrotowego=None, podstawa_zamkniecia=None,
        ),
        polecenia.WierszOkresuObrotowego(
            okres_id=8, etykieta="likwidacja (2027-02-15–2027-06-30, otwarty)", nazwa="likwidacja",
            data_od=date(2027, 2, 15), data_do=date(2027, 6, 30), pierwszy_po_zmianie_roku=False,
            poczatek_roku_obrotowego=None, podstawa_zamkniecia=None,
        ),
    )


def _wypelnij_formularz_wplaty(ekran: EkranCit) -> None:
    ekran._pole_data_wplaty_cit.setText("2027-02-20")
    ekran._pole_miesiac_wplaty_cit.setText("2027-02")
    ekran._pole_kwota_wplaty_cit.setText("300,00")
    ekran._pokaz_okresy_wplaty_cit(_okresy_granicy())
    ekran._pole_okres_obrotowy_wplaty_cit.setCurrentIndex(2)  # „likwidacja” (nr 8)
    ekran._potwierdzenie_zlozonego_wplaty.setChecked(True)


def test_zapis_wplaty_cit_z_okna_niesie_okres_potwierdzenie_i_blokuje_przycisk(ekran, monkeypatch):
    """Zapis z okna idzie tą samą funkcją co strona i CLI: z numerem okresu z listy i z potwierdzeniem wpłaty
    złożonego zeznania. Przycisk blokuje się na czas zapisu, a po wyniku wraca, żeby dwuklik nie zapisał dwóch
    zaliczek. Na starym kodzie przycisk zostaje włączony, a wywołanie nie niesie potwierdzenia (brak klucza), więc
    asercje padają."""
    wyslane: list[tuple[object, object, tuple[object, ...], dict[str, object]]] = []
    monkeypatch.setattr(
        ekran._kontekst,
        "wyslij",
        lambda _watek, id_polecenia, funkcja, *args, **kwargs: wyslane.append((id_polecenia, funkcja, args, kwargs)),
    )
    monkeypatch.setattr(cit_modul.QMessageBox, "information", lambda *_a, **_k: None)
    _wypelnij_formularz_wplaty(ekran)

    ekran._przycisk_zapisz_wplate_cit.click()

    assert len(wyslane) == 1
    id_polecenia, funkcja, args, kwargs = wyslane[0]
    assert id_polecenia == cit_modul._POL_ZAPIS_WPLATY_CIT
    assert funkcja is polecenia.zapisz_wplate
    assert args[1:4] == ("2027-02-20", "2027-02", "300,00")
    assert kwargs["okres_obrotowy_id"] == 8
    assert kwargs["zlozone_bez_tej_wplaty"] is True
    assert ekran._przycisk_zapisz_wplate_cit.isEnabled() is False

    ekran._wynik_gotowy(
        cit_modul._POL_ZAPIS_WPLATY_CIT, WynikZapisuWplaty(id=1, tytul_przelewu="", zdanie="")
    )
    assert ekran._przycisk_zapisz_wplate_cit.isEnabled() is True
    assert ekran._pole_kwota_wplaty_cit.text() == ""


def test_odmowa_zapisu_wplaty_cit_odblokowuje_przycisk(ekran, monkeypatch):
    """Odmowa usługi (np. zeznanie złożone bez potwierdzenia) też odblokowuje przycisk, bo nic nie zostało zapisane.
    Na starym kodzie przycisk nie ma co odblokować, więc przycisk zostaje wyłączony i asercja pada."""
    from eliczydlo.bledy import NieprawidloweDaneError

    monkeypatch.setattr(cit_modul, "pokaz_blad_domenowy", lambda *_a, **_k: None)
    _wypelnij_formularz_wplaty(ekran)
    ekran._przycisk_zapisz_wplate_cit.setEnabled(False)

    ekran._blad(cit_modul._POL_ZAPIS_WPLATY_CIT, NieprawidloweDaneError("Za 2026 rok złożono CIT-8."))

    assert ekran._przycisk_zapisz_wplate_cit.isEnabled() is True


def test_zmiana_podmiotu_czysci_formularz_wplaty_cit(ekran):
    """Dane wpłaty wpisane dla jednej spółki nie zostają w formularzu po przełączeniu na inną: data, miesiąc, kwota,
    potwierdzenie i lista okresów wracają do stanu „nie wybrano”. Na starym kodzie zostają i zapis poszedłby z danymi
    poprzedniej spółki."""
    _wypelnij_formularz_wplaty(ekran)

    ekran._podmiot_zmieniony("inny-podmiot")

    assert ekran._pole_data_wplaty_cit.text() == ""
    assert ekran._pole_miesiac_wplaty_cit.text() == ""
    assert ekran._pole_kwota_wplaty_cit.text() == ""
    assert ekran._potwierdzenie_zlozonego_wplaty.isChecked() is False
    assert ekran._pole_okres_obrotowy_wplaty_cit.count() == 1
    assert ekran._pole_okres_obrotowy_wplaty_cit.isHidden() is True

