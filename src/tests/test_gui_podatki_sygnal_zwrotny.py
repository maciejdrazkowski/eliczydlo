"""Ekran "Podatki" — sygnał zwrotny po kliknięciu, gdy odpowiedź jest
ZALEGŁA (podmiot przełączony w trakcie liczenia).

Ten sam defekt i ta sama łata, co `gui/screens/vat_jpk.py`
(`tests/test_gui_vat_jpk_sygnal_zwrotny.py`): zapadka
`KontekstPowloki.przyjmij` słusznie NIE wpuszcza zaległej odpowiedzi na
ekran (dane należą do poprzedniego podmiotu), ale robi to PIERWSZĄ
instrukcją `_wynik_gotowy` — czyli PRZED liniami, które z powrotem
włączają przycisk wyłączony na czas liczenia. `EkranPodatki
._podmiot_zmieniony` czyścił dane, ale zmiany stanu NIE włączał z
powrotem przycisków odczytowych — użytkownik, który przełączył podmiot w
trakcie liczenia zaliczki (czy dowolnej innej z siedmiu akcji
odczytowych tego ekranu), zostawał z trwale martwym przyciskiem i ZEREM
komunikatów.

Atrapa okna z powłoką i wątek zbudowany-ale-nieuruchomiony: ten sam
wzorzec co `tests/test_gui_vat_jpk_sygnal_zwrotny.py`/`tests/
test_gui_powloka_ekranow.py` — badana reguła siedzi w warstwie GUI, baza
nie ma tu nic do rzeczy."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMessageBox, QWidget

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.podatki import (
    _POL_OS_PODATKOW,
    _POL_PIT36L,
    _POL_PLATNOSCI,
    _POL_SKLADKA_ZDROWOTNA,
    _POL_WPLATA_OKRES,
    _POL_WPLATA_PRZEKLASYFIKUJ,
    _POL_WPLATA_USUN,
    _POL_WPLATA_ZAPISZ,
    _POL_WPLATY_LISTA,
    _POL_ZALICZKA,
    EkranPodatki,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy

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
    """Wątek ZBUDOWANY, nieuruchomiony — `run` nigdy nie startuje, więc
    nie ma czego zatrzymywać, a `router_bledow` i sygnał `wynik_gotowy`
    są gotowe już po konstruktorze."""
    return WatekBazy(cfg, tmp_path / "test.db")


@pytest.fixture
def okno_z_powloka(qtbot) -> QWidget:
    """Namiastka `OknoGlowne`: widżet-rodzic z atrybutem
    `kontekst_powloki` — tyle, ile szuka `dialogi.znajdz_powloke`."""
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    rodzic.kontekst_powloki = KontekstPowloki(NIP_A, rodzic)
    return rodzic


@pytest.fixture
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranPodatki:
    e = EkranPodatki(
        cfg,
        watek,
        StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"),
        parent=okno_z_powloka,
    )
    qtbot.addWidget(e)
    return e


@pytest.fixture
def okna(monkeypatch) -> list[tuple[str, str]]:
    """Wszystko, co ekran mógłby powiedzieć użytkownikowi — w jednej
    liście, żeby test mógł sprawdzić, że zaległa odpowiedź NIE pokazała
    niczego."""
    zapis: list[tuple[str, str]] = []

    def _statyczne(nazwa):
        def _f(rodzic, tytul, tekst, *a, **k):
            zapis.append((nazwa, f"{tytul}: {tekst}"))
            return QMessageBox.StandardButton.Ok

        return _f

    for nazwa in ("information", "warning", "critical", "question"):
        monkeypatch.setattr(QMessageBox, nazwa, staticmethod(_statyczne(nazwa)))
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda self: (
            zapis.append(("exec", f"{self.windowTitle()}: {self.text()}")),
            QMessageBox.StandardButton.Ok,
        )[1],
    )
    return zapis


@pytest.mark.parametrize(
    ("id_polecenia", "przycisk", "przygotuj"),
    [
        (_POL_ZALICZKA, "_przycisk_przelicz", lambda e: e._pole_miesiac.setText("2026-07")),
        (_POL_PLATNOSCI, "_przycisk_pokaz_platnosci", lambda e: e._pole_miesiac_platnosci.setText("2026-07")),
        (_POL_SKLADKA_ZDROWOTNA, "_przycisk_przelicz_skladke", lambda e: e._pole_miesiac_skladka.setText("2026-07")),
        (_POL_WPLATY_LISTA, "_przycisk_odswiez_wplaty", lambda e: None),
    ],
)
def test_zalegla_odpowiedz_nie_zostawia_martwego_przycisku(
    ekran, okno_z_powloka, okna, id_polecenia, przycisk, przygotuj
):
    """Użytkownik klika, przełącza podmiot zanim wynik wróci.

    Wynik nie ma prawa trafić na ekran (dane poprzedniego podmiotu) i nie
    trafia — ale ekran ma zostać UŻYWALNY, bo inaczej cisza jest jedynym,
    co użytkownik dostaje.

    MUTACJA: usuń odpowiednią linię `self._przycisk_*.setEnabled(True)` z
    `_podmiot_zmieniony` (`gui/screens/podatki.py`) — dokładnie ten
    przypadek czerwienieje, pozostałe trzy zostają zielone (a to jest
    właśnie dowód, że mutacja trafia w JEDNĄ gałąź, nie w cały test)."""
    przygotuj(ekran)
    getattr(ekran, przycisk).click()
    assert getattr(ekran, przycisk).isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    ekran._wynik_gotowy(id_polecenia, object())

    assert okna == [], f"zaległa odpowiedź pokazała komunikat: {okna}"
    assert getattr(ekran, przycisk).isEnabled() is True, (
        "przycisk został martwy — użytkownik nie ma jak powtórzyć operacji "
        "i nie dostał żadnego sygnału, że coś poszło nie tak"
    )


def _przygotuj_zapis_wplaty(ekran):
    ekran._pokaz_ewidencje_wplat(
        SimpleNamespace(rodzaje=(("zaliczka_pit", "Zaliczka PIT"),), pozycje=(), okresy=(), podsumowanie="")
    )
    ekran._pole_kwota_wplaty.setText("100,00")


def _przygotuj_wybrana_wplate(ekran):
    """Ewidencja z jedną wpłatą (id 7) i zaznaczonym wierszem: usuwanie i zmiana rodzaju
    biorą wpłatę z zaznaczonego wiersza, bez zaznaczenia kończą się ostrzeżeniem."""
    wplata = SimpleNamespace(
        id=7,
        data_wplaty="2026-08-20",
        okres="2026-07",
        kwota="100,00 zł",
        rodzaj_nazwa="Zaliczka PIT",
        uwagi="",
        okres_obrotowy="",
    )
    ekran._pokaz_ewidencje_wplat(
        SimpleNamespace(
            rodzaje=(("zaliczka_pit", "Zaliczka PIT"),),
            pozycje=(wplata,),
            okresy=((1, "rok 2026"),),
            podsumowanie="",
        )
    )
    ekran._tabela_wplat.setCurrentCell(0, 0)


def _przygotuj_wskazanie_okresu(ekran):
    _przygotuj_wybrana_wplate(ekran)
    ekran._wybor_okresu_wplaty.setCurrentIndex(ekran._wybor_okresu_wplaty.findData(1))


def _przygotuj_os(ekran):
    ekran._pole_rok_os.setText("2026")


@pytest.mark.parametrize(
    ("id_polecenia", "przycisk", "przygotuj", "pyta_o_potwierdzenie"),
    [
        (_POL_WPLATA_ZAPISZ, "_przycisk_zapisz_wplate", _przygotuj_zapis_wplaty, False),
        (_POL_WPLATA_USUN, "_przycisk_usun_wplate", _przygotuj_wybrana_wplate, True),
        (_POL_WPLATA_PRZEKLASYFIKUJ, "_przycisk_na_ryczalt", _przygotuj_wybrana_wplate, True),
        (_POL_WPLATA_OKRES, "_przycisk_uzupelnij_okres", _przygotuj_wskazanie_okresu, False),
        (_POL_OS_PODATKOW, "_przycisk_os", _przygotuj_os, False),
    ],
)
def test_zalegla_odpowiedz_wraca_do_zycia_dla_kazdego_przycisku_zlecenia(
    ekran, okno_z_powloka, okna, monkeypatch, id_polecenia, przycisk, przygotuj, pyta_o_potwierdzenie
):
    """Każdy przycisk, który wyłącza się na czas zlecenia, wraca po przełączeniu podmiotu, także gdy odpowiedź
    jest zaległa. Dwa przypadki (usuń wpłatę, zmiana na ryczałt) pytają najpierw o potwierdzenie, więc
    potwierdzenie „Tak” jest tu podmienione, a komunikaty nie mogą się pojawić.

    MUTACJA: usuń z `_podmiot_zmieniony` (`gui/screens/podatki.py`) linię `setEnabled(True)` dla tego przycisku:
    czerwienieje tylko ten przypadek."""
    if pyta_o_potwierdzenie:
        monkeypatch.setattr(
            QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
        )
    przygotuj(ekran)
    getattr(ekran, przycisk).click()
    assert getattr(ekran, przycisk).isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    ekran._wynik_gotowy(id_polecenia, object())

    assert okna == []
    assert getattr(ekran, przycisk).isEnabled() is True


def test_wskazanie_okresu_wplaty_wraca_do_zycia_po_odmowie(ekran):
    """Odmowa wskazania okresu (np. numer spoza miesiąca wpłaty) idzie przez `RouterBledow` do
    ekranu, który wysłał polecenie. Bez rejestracji `_POL_WPLATA_OKRES` błąd trafiał do
    domyślnego odbiorcy, a przycisk „Wskaż okres” zostawał wyłączony do restartu programu.
    MUTACJA: usuń `router.zarejestruj(_POL_WPLATA_OKRES, ...)` z `EkranPodatki.__init__`."""
    ekran._przycisk_uzupelnij_okres.setEnabled(False)

    ekran._watek.router_bledow.obsluz(_POL_WPLATA_OKRES, RuntimeError("odmowa okresu"))

    assert ekran._przycisk_uzupelnij_okres.isEnabled() is True


def test_pit36l_wraca_do_zycia(ekran, okno_z_powloka, okna, monkeypatch):
    """`_policz_pit36l` jest bramkowany `czy_dostepne(rok)` — podmienione
    na zawsze-prawdę, żeby test sprawdzał TYLKO ścieżkę zaległej
    odpowiedzi, nie regułę stawek."""
    monkeypatch.setattr("eliczydlo.gui.screens.podatki.czy_dostepne", lambda rok: True)
    ekran._przycisk_pit36l.click()
    assert ekran._przycisk_pit36l.isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    ekran._wynik_gotowy(_POL_PIT36L, object())

    assert okna == []
    assert ekran._przycisk_pit36l.isEnabled() is True


def test_zalegly_blad_po_zmianie_podmiotu_nie_pokazuje_okna(ekran, okno_z_powloka, okna):
    """Wymaganie, twarz druga (»odpowiedź, która przychodzi późno«,
    oś błędu — `_blad` obok `_wynik_gotowy`): błąd zlecenia wysłanego
    PRZED przełączeniem podmiotu nie ma prawa pokazać okna komunikatu
    opisującego podmiot, którego właściciel już nie ogląda.

    `_podmiot_zmieniony` włącza przyciski odczytowe z powrotem SAM
    (patrz test wyżej) — ten test sprawdza wyłącznie oś okna błędu, nie
    powtarza asercji o przyciskach.

    MUTACJA: usuń `if not self._kontekst.przyjmij(id_polecenia): return`
    z początku `_blad` (`gui/screens/podatki.py`) — ten test czerwienieje
    (okno się pojawia), reszta pliku zostaje zielona."""
    ekran._pole_miesiac.setText("2026-07")
    ekran._przycisk_przelicz.click()
    assert ekran._przycisk_przelicz.isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    ekran._blad(_POL_ZALICZKA, RuntimeError("błąd z poprzedniego podmiotu"))

    assert okna == [], f"zaległy błąd pokazał komunikat: {okna}"


def test_zapisy_wydrukow_zostaja_wylaczone_swiadomie_a_nie_przez_zapomnienie(
    ekran, okno_z_powloka, okna
):
    """`_przycisk_zapisz_zaliczke`/`_zapisz_pit36l`/`_zapisz_skladke` są
    jedynymi trzema, które po przełączeniu podmiotu MAJĄ zostać
    WYŁĄCZONE — nie ma już czego zapisać (`_wyczysc_pola` cofnęła
    wszystkie wyliczenia do „—”), więc włączenie ich z powrotem byłoby
    zapisem wydruku pustych rubryk. To stan zamierzony, ten sam kształt
    co `EkranVatJpk._przycisk_wyslij` po przełączeniu podmiotu — nie
    zawieszenie, tylko odzwierciedlenie „nie ma czego"."""
    # `PowlokaEkranu` wiąże się z kontekstem okna LENIWIE, przy pierwszym
    # `wyslij`/`przyjmij` (patrz `dialogi.PowlokaEkranu._zwiaz`) —
    # bez tego wywołania sygnał `podmiot_zmieniony` okna nie byłby jeszcze
    # podłączony i `przelacz_podmiot` niżej nie wywołałoby w ogóle
    # `_podmiot_zmieniony`. Ten sam warunek wstępny co w referencyjnym
    # `test_gui_vat_jpk_sygnal_zwrotny.py::
    # test_wysylka_zostaje_wylaczona_swiadomie_a_nie_przez_zapomnienie`.
    ekran._odswiez_wplaty()

    ekran._pole_miesiac.setText("2026-07")
    ekran._przycisk_zapisz_zaliczke.setEnabled(True)
    ekran._przycisk_zapisz_pit36l.setEnabled(True)
    ekran._przycisk_zapisz_skladke.setEnabled(True)

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)

    assert ekran._przycisk_zapisz_zaliczke.isEnabled() is False
    assert ekran._przycisk_zapisz_pit36l.isEnabled() is False
    assert ekran._przycisk_zapisz_skladke.isEnabled() is False
    assert okna == []
