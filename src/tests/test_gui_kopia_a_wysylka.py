"""Okno zdalne: odświeżona kopia nie kasuje operacji w toku.

`kopia_odswiezona` przychodzi PRZED wynikiem albo błędem operacji, którą
ekran właśnie zlecił (np. wysyłka JPK do bramki). Ekran ma zachować stan
tej operacji: plik, numer dokumentu w toku i rodzaj wysyłki. Dawny kod
wiązał sygnał z `_na_zmiane_podmiotu`, więc kopia czyściła ekran jak zmiana
podmiotu, a odpowiedź na wysyłkę trafiała w pusty stan. Każdy test poniżej
pada na tamtym zachowaniu.

Mechanizm: `dialogi.PowlokaEkranu._po_odswiezeniu_kopii`. Ostatni test
pilnuje, że zmiana podmiotu dalej czyści ten stan.

Zlecenia idą do atrapy (protokół zleceniodawcy), a czytanie po kopii do
przechwyconego `watek.wykonaj`. Wątek nie jest uruchomiony, więc żadna
prawdziwa odpowiedź nie zdejmuje pozycji z kolejki w środku testu."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from types import SimpleNamespace

import httpx
from PySide6.QtWidgets import QMessageBox, QWidget

from eliczydlo.bledy import VatJpkError, WynikNierozstrzygniety
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens import podatki as podatki_modul
from eliczydlo.gui.screens import vat_jpk as vat_modul
from eliczydlo.gui.screens.podatki import _POL_EDEKLARACJE_WYSLIJ, EkranPodatki
from eliczydlo.gui.screens.vat_jpk import (
    _POL_GENERUJ_V7M,
    _POL_STAN_PROB,
    _POL_STATUS_VAT,
    _POL_WYSLIJ,
    EkranVatJpk,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.jpk import KOD_WYNIK_NIEZNANY, WynikWysylkiIZapisu
from tests.stare_fikstury import oznacz_profil_vat

NIP_A = "1111111111"
NIP_B = "9999999999"
OKRES_VAT = "2026-11"
OKRES_ED = "2026"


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
    """Wątek zbudowany, nieuruchomiony, z zmigrowaną bazą i profilem VAT."""
    sciezka = tmp_path / "test.db"
    polaczenie = db.polacz(sciezka)
    db.migruj(polaczenie)
    oznacz_profil_vat(polaczenie)
    polaczenie.close()
    return WatekBazy(cfg, sciezka)


@pytest.fixture
def okno_z_powloka(qtbot) -> QWidget:
    """Namiastka `OknoGlowne`: widżet-rodzic z atrybutem `kontekst_powloki`."""
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    rodzic.kontekst_powloki = KontekstPowloki(NIP_A, rodzic)
    return rodzic


@pytest.fixture
def ekran_vat(qtbot, cfg, watek, okno_z_powloka) -> EkranVatJpk:
    e = EkranVatJpk(
        cfg,
        watek,
        StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"),
        parent=okno_z_powloka,
    )
    qtbot.addWidget(e)
    return e


@pytest.fixture
def ekran_podatki(qtbot, cfg, watek, okno_z_powloka) -> EkranPodatki:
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
    """Każde okno komunikatu zapisuje się tutaj zamiast blokować bieg."""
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


class _Zleceniodawca:
    """Protokół zleceniodawcy z `kontekst_powloki`: zapamiętuje id zleceń, nic nie liczy."""

    def __init__(self) -> None:
        self.ids: list[object] = []

    def wykonaj(self, id_zadania, polecenie, *args, opis="", **kwargs):
        self.ids.append(id_zadania)


def _przechwyc_wykonaj(monkeypatch, watek) -> list[object]:
    """Czytanie po kopii idzie przez `watek.wykonaj`; tu zostaje zapisane zamiast trafić do kolejki."""
    zlecone: list[object] = []
    monkeypatch.setattr(
        watek, "wykonaj", lambda id_polecenia, *args, **kwargs: zlecone.append(id_polecenia)
    )
    return zlecone


def test_kopia_w_trakcie_wysylki_jpk_zostawia_stan_a_blad_daje_wysylke_bez_rozstrzygniecia(
    ekran_vat, okno_z_powloka, watek, okna, monkeypatch
):
    """Wysyłka JPK_V7M czeka na bramkę, przychodzi kopia, potem błąd transportu. Kopia ma
    tylko przeczytać status VAT od nowa i zostawić `_zlecona_wysylka`. Błąd ma wtedy dać
    trwały komunikat „nie ma rozstrzygnięcia”, a nie zwykłe okno błędu."""
    ekran = ekran_vat
    zlecone = _przechwyc_wykonaj(monkeypatch, watek)
    atrapa = _Zleceniodawca()
    pokazane: list[BaseException] = []
    monkeypatch.setattr(vat_modul, "pokaz_blad_domenowy", lambda rodzic, wyjatek: pokazane.append(wyjatek))

    ekran._zlecona_wysylka = (OKRES_VAT, "JPK_V7M")
    ekran._kontekst.wyslij(atrapa, _POL_WYSLIJ, lambda *a, **k: None, OKRES_VAT, opis="test")

    okno_z_powloka.kontekst_powloki.kopia_odswiezona.emit()

    assert zlecone == [_POL_STATUS_VAT], (
        "kopia nie doszła do ekranu: ekran nie zlecił ponownego odczytu statusu VAT"
    )
    assert ekran._zlecona_wysylka == (OKRES_VAT, "JPK_V7M"), (
        "odświeżona kopia wyczyściła wysyłkę w toku, a bramka jeszcze nie odpowiedziała"
    )

    ekran._blad(_POL_WYSLIJ, httpx.ConnectError("bramka nie odpowiedziała"))

    # Błąd bez kodu `KOD_WYNIK_NIEZNANY` nie rozstrzyga stanu sam: okno pyta bazę o wiszące próby za okres.
    assert zlecone == [_POL_STATUS_VAT, _POL_STAN_PROB]
    assert pokazane == [], (
        "błąd wysyłki w toku pokazał się jako zwykłe okno zamiast stanu bez rozstrzygnięcia"
    )

    # Odpowiedź bazy: próba V7M za okres wisi. Zdanie trwałe i wysyłka zablokowana.
    ekran._pole_okres.setText(OKRES_VAT)
    ekran._pokaz_stan_prob(("JPK_V7M",))

    assert pokazane == [], (
        "wisząca próba pokazała się jako zwykłe okno zamiast stanu bez rozstrzygnięcia"
    )
    assert "Wysyłka JPK_V7M za 2026-11 nie ma rozstrzygnięcia" in ekran._etykieta_stan_wysylki.text(), (
        "po błędzie wysyłki w toku ekran nie pokazuje komunikatu o braku rozstrzygnięcia"
    )


def test_kopia_w_trakcie_wysylki_jpk_nie_kasuje_metody_a_wynik_przychodzi_jak_zwykle(
    ekran_vat, okno_z_powloka, watek, okna, monkeypatch
):
    """Wysyłka JPK_V7K czeka na wynik, przychodzi kopia, potem wynik powodzenia. Metoda
    kwartalna ma zostać, a wynik ma dojść na ekran. Po kopii generowanie też nie może
    zgłaszać, że metoda JPK jest nieznana."""
    ekran = ekran_vat
    zlecone = _przechwyc_wykonaj(monkeypatch, watek)
    atrapa = _Zleceniodawca()

    # Zmiana okresu zdejmuje metodę (`_okres_zmieniony` woła `_ustaw_metode(None)`), więc okres idzie pierwszy.
    ekran._pole_okres.setText(OKRES_VAT)
    ekran._ustaw_metode("kwartalna")
    assert ekran._kwartalna is True, "kontrola pozytywna: metoda kwartalna nie została ustawiona"
    ekran._zlecona_wysylka = (OKRES_VAT, "JPK_V7K")
    ekran._rodzaj_zlecenia = "JPK_V7K"
    ekran._kontekst.wyslij(atrapa, _POL_WYSLIJ, lambda *a, **k: None, OKRES_VAT, opis="test")

    okno_z_powloka.kontekst_powloki.kopia_odswiezona.emit()

    assert ekran._kwartalna is True, "odświeżona kopia zmieniła metodę podatnika"

    ekran._wynik_gotowy(
        _POL_WYSLIJ,
        WynikWysylkiIZapisu(
            okres=OKRES_VAT,
            srodowisko="test",
            wynik=SimpleNamespace(numer_referencyjny="REF-JPK-KOPIA-1"),
            status="przyjęto",
            sciezka_upo=None,
        ),
    )

    assert any("Wysłano JPK_V7K za 2026-11" in tekst for _, tekst in okna), (
        "wynik wysyłki po odświeżonej kopii nie dotarł na ekran"
    )
    assert ekran._kwartalna is True

    zlecone.clear()
    ekran._generuj_v7m()

    assert _POL_GENERUJ_V7M in zlecone, "generowanie po kopii zatrzymało się na sprawdzeniu metody"
    assert not any("Metoda JPK nieznana" in tekst for _, tekst in okna), (
        "po odświeżonej kopii ekran zgłasza, że metoda JPK jest nieznana"
    )


def test_kopia_w_trakcie_wysylki_edeklaracji_zostawia_plik_i_numer_w_toku(
    ekran_podatki, okno_z_powloka, watek, okna, monkeypatch, tmp_path
):
    """Wysyłka zeznania w toku: numer dokumentu poprzedniej wysyłki i plik nowej zostają po
    kopii (ekran podatków nie ma własnego czytania po kopii, więc nic nie ma go czyścić).
    Po błędzie bramki wysyłka bez rozstrzygnięcia idzie do okna błędu jako
    `WynikNierozstrzygniety`."""
    ekran = ekran_podatki
    _przechwyc_wykonaj(monkeypatch, watek)
    atrapa = _Zleceniodawca()
    pokazane: list[BaseException] = []
    monkeypatch.setattr(podatki_modul, "pokaz_blad_domenowy", lambda rodzic, wyjatek: pokazane.append(wyjatek))

    stary = tmp_path / "PIT-36L-stary.xml"
    nowy = tmp_path / "PIT-36L-nowy.xml"
    ekran._edeklaracje_w_toku = ("REF-STARY-1", stary, OKRES_ED)
    ekran._edeklaracje_plik = (nowy, OKRES_ED)
    ekran._kontekst.wyslij(
        atrapa, _POL_EDEKLARACJE_WYSLIJ, lambda *a, **k: None, nowy, okres=OKRES_ED, opis="test"
    )

    okno_z_powloka.kontekst_powloki.kopia_odswiezona.emit()

    assert ekran._edeklaracje_plik == (nowy, OKRES_ED), "odświeżona kopia wyczyściła plik wysyłki w toku"
    assert ekran._edeklaracje_w_toku == ("REF-STARY-1", stary, OKRES_ED), (
        "odświeżona kopia zgubiła numer dokumentu w toku"
    )

    blad = WynikNierozstrzygniety(
        "Polecenie „wyslij_zeznanie_testowo_edeklaracje” zostało wysłane do serwera, ale odpowiedź "
        "nie dotarła. Serwer mógł je wykonać: sprawdź stan polecenia, zanim cokolwiek powtórzysz.",
        command_id="cmd-test-1",
        podmiot=NIP_A,
        nazwa="wyslij_zeznanie_testowo_edeklaracje",
    )
    ekran._blad(_POL_EDEKLARACJE_WYSLIJ, blad)

    assert pokazane == [blad], (
        "wysyłka bez rozstrzygnięcia po kopii nie pokazała komunikatu o błędzie"
    )
    assert ekran._edeklaracje_plik == (nowy, OKRES_ED), "błąd bez rozstrzygnięcia wyczyścił plik wysyłki"
    assert ekran._edeklaracje_w_toku == ("REF-STARY-1", stary, OKRES_ED), (
        "błąd bez rozstrzygnięcia wyczyścił numer dokumentu w toku"
    )


def test_zmiana_podmiotu_po_kopii_czysci_wysylke_w_toku_i_jej_komunikat(
    ekran_vat, okno_z_powloka, watek, okna, monkeypatch
):
    """Po kopii i błędzie wysyłki (komunikat „nie ma rozstrzygnięcia” widoczny) zmiana podmiotu
    ma zdjąć wysyłkę w toku i jej komunikat. Sama kopia nie ma tego stanu zdejmować,
    więc przed zmianą podmiotu asercja pilnuje, że został na miejscu."""
    ekran = ekran_vat
    _przechwyc_wykonaj(monkeypatch, watek)
    atrapa = _Zleceniodawca()

    ekran._zlecona_wysylka = (OKRES_VAT, "JPK_V7M")
    ekran._kontekst.wyslij(atrapa, _POL_WYSLIJ, lambda *a, **k: None, OKRES_VAT, opis="test")

    okno_z_powloka.kontekst_powloki.kopia_odswiezona.emit()
    assert ekran._zlecona_wysylka == (OKRES_VAT, "JPK_V7M"), "odświeżona kopia wyczyściła wysyłkę w toku"

    ekran._blad(
        _POL_WYSLIJ,
        VatJpkError("Wynik wysyłki JPK_V7M za 2026-11 jest nieznany.", kod=KOD_WYNIK_NIEZNANY),
    )
    assert "nie ma rozstrzygnięcia" in ekran._etykieta_stan_wysylki.text(), (
        "kontrola pozytywna: komunikat o braku rozstrzygnięcia nie pojawił się przed zmianą podmiotu"
    )

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)

    assert ekran._zlecona_wysylka is None, "zmiana podmiotu zostawiła wysyłkę poprzedniego podmiotu"
    assert ekran._kwartalna is None, "zmiana podmiotu zostawiła metodę poprzedniego podmiotu"
    assert ekran._etykieta_stan_wysylki.text() == "", (
        "zmiana podmiotu zostawiła komunikat o wysyłce poprzedniego podmiotu"
    )


def test_zmiana_podmiotu_po_kopii_czysci_plik_i_numer_w_toku_edeklaracji(
    ekran_podatki, okno_z_powloka, watek, okna, monkeypatch, tmp_path
):
    """Plik wysyłki i numer dokumentu w toku zostają po kopii, a zmiana podmiotu je zdejmuje."""
    ekran = ekran_podatki
    _przechwyc_wykonaj(monkeypatch, watek)
    atrapa = _Zleceniodawca()

    stary = tmp_path / "PIT-36L-stary.xml"
    nowy = tmp_path / "PIT-36L-nowy.xml"
    ekran._edeklaracje_w_toku = ("REF-STARY-1", stary, OKRES_ED)
    ekran._edeklaracje_plik = (nowy, OKRES_ED)
    ekran._kontekst.wyslij(
        atrapa, _POL_EDEKLARACJE_WYSLIJ, lambda *a, **k: None, nowy, okres=OKRES_ED, opis="test"
    )

    okno_z_powloka.kontekst_powloki.kopia_odswiezona.emit()
    assert ekran._edeklaracje_plik == (nowy, OKRES_ED), "odświeżona kopia wyczyściła plik wysyłki w toku"
    assert ekran._edeklaracje_w_toku == ("REF-STARY-1", stary, OKRES_ED), (
        "odświeżona kopia zgubiła numer dokumentu w toku"
    )

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)

    assert ekran._edeklaracje_plik is None, "zmiana podmiotu zostawiła plik wysyłki poprzedniego podmiotu"
    assert ekran._edeklaracje_w_toku is None, (
        "zmiana podmiotu zostawiła numer dokumentu w toku poprzedniego podmiotu"
    )
