"""Ekran "VAT i JPK" — sygnał zwrotny po kliknięciu, gdy odpowiedź jest
ZALEGŁA (podmiot przełączony w trakcie liczenia).

Zapadka `KontekstPowloki.przyjmij` słusznie NIE wpuszcza takiej
odpowiedzi na ekran — dane należą do poprzedniego podmiotu. Ale
`_wynik_gotowy` odrzuca ją PIERWSZĄ instrukcją metody, czyli przed
liniami, które włączają z powrotem przycisk wyłączony na czas liczenia.
Bez przywrócenia tych przycisków w `_podmiot_zmieniony` użytkownik
zostawał z trwale martwym „Generuj JPK_V7M" i ZEREM komunikatów: bez
wyniku, bez błędu, bez zmiany stanu. Ten ekran generuje pliki dla urzędu
skarbowego, więc cisza jest gorsza niż błąd — użytkownik może uznać, że
JPK powstał.

Atrapa okna z powłoką i wątek zbudowany-ale-nieuruchomiony: ten sam
wzorzec co `tests/test_gui_powloka_ekranow.py` — badana reguła siedzi w
warstwie GUI, baza nie ma tu nic do rzeczy."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox, QWidget

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.vat_jpk import (
    _POL_GENERUJ_PKPIR,
    _POL_GENERUJ_ST,
    _POL_GENERUJ_V7M,
    _POL_METODA,
    _POL_REJESTRY,
    _POL_UZGODNIJ,
    EkranVatJpk,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.jpk.dane import DaneOkresuJPK
from eliczydlo.jpk.pkpir import DaneRokuPKPIR, WynikGeneracjiPKPIR
from eliczydlo.jpk.v7m import WynikGeneracji
from eliczydlo.uslugi.jpk import PodgladV7
from tests.conftest import oznacz_profil_vat

NIP_A = "1111111111"
NIP_B = "9999999999"


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_A},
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
    są gotowe już po konstruktorze.

    Baza ma zmigrowany profil VAT (firma miesięczna), bo bez wiersza profilu
    metoda JPK jest nieznana (reguła 5) i generowanie nie rusza."""
    sciezka = tmp_path / "test.db"
    polaczenie = db.polacz(sciezka)
    db.migruj(polaczenie)
    oznacz_profil_vat(polaczenie)
    polaczenie.close()
    return WatekBazy(cfg, sciezka)


@pytest.fixture
def okno_z_powloka(qtbot) -> QWidget:
    """Namiastka `OknoGlowne`: widżet-rodzic z atrybutem
    `kontekst_powloki` — tyle, ile szuka `dialogi.znajdz_powloke`."""
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    rodzic.kontekst_powloki = KontekstPowloki(NIP_A, rodzic)
    return rodzic


@pytest.fixture
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranVatJpk:
    e = EkranVatJpk(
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
    liście. `QMessageBox.exec` też, bo `pokaz_blad_domenowy` i gałąź
    uzgodnienia budują okno ręcznie; bez tej podmiany bieg bezekranowy
    zawisłby na zagnieżdżonej pętli zdarzeń zamiast się zaczerwienić."""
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


def _wynik_pkpir(rok: int = 2026) -> WynikGeneracjiPKPIR:
    return WynikGeneracjiPKPIR(
        rok=rok,
        sciezka_xml=Path("eksport") / f"JPK_PKPiR_{rok}.xml",
        dane=DaneRokuPKPIR(
            rok=rok,
            wiersze=(),
            remanent_poczatkowy=Decimal("0.00"),
            remanent_koncowy=Decimal("0.00"),
            koszty_razem=Decimal("0.00"),
            dochod=Decimal("123.45"),
        ),
        xml_bytes=b"<JPK/>",
    )


def test_odpowiedz_biezacej_rewizji_trafia_na_ekran(ekran, okna):
    """Kontrola pozytywna. Bez niej test niżej przechodziłby również dla
    ekranu, który nie pokazuje niczego nigdy."""
    ekran._selektor_rok_pkpir.setValue(2026)
    ekran._przycisk_generuj_pkpir.click()
    assert ekran._przycisk_generuj_pkpir.isEnabled() is False, (
        "przycisk miał zostać wyłączony na czas liczenia"
    )

    ekran._wynik_gotowy(_POL_GENERUJ_PKPIR, _wynik_pkpir())

    assert ekran._przycisk_generuj_pkpir.isEnabled() is True
    assert "123,45" in ekran._etykieta_pkpir.text()


def _pokaz_okres(ekran, okres: str) -> None:
    """Ustawia okres jak przycisk „Pokaż rejestry” i dokłada odpowiedź metody JPK.

    `_pokaz_rejestry` zapisuje okres, za który poszło pytanie o metodę (`_okres_metody`);
    bez tego kroku `_wynik_gotowy(_POL_METODA, …)` jest odrzucany jako odpowiedź na inny
    okres i metoda zostaje nieznana. Fixture `watek` jest nieuruchomiony, więc samo zlecenie
    trafia do kolejki i nie wraca; odpowiedź podajemy ręcznie, jak wynik generacji niżej.
    Bez metody klik „Generuj” trafia w wyłączony przycisk (generacja czeka na metodę)."""
    ekran._pole_okres.setText(okres)
    ekran._pokaz_rejestry()
    ekran._wynik_gotowy(_POL_METODA, "miesieczna")


@pytest.mark.parametrize(
    ("id_polecenia", "przycisk"),
    [
        (_POL_UZGODNIJ, "_przycisk_uzgodnij"),
        (_POL_GENERUJ_PKPIR, "_przycisk_generuj_pkpir"),
        (_POL_GENERUJ_ST, "_przycisk_generuj_st"),
    ],
)
def test_zalegla_odpowiedz_nie_zostawia_martwego_przycisku(
    ekran, okno_z_powloka, okna, id_polecenia, przycisk, watek, monkeypatch
):
    """Użytkownik klika, przełącza podmiot zanim wynik wróci.

    Wynik nie ma prawa trafić na ekran (dane poprzedniego podmiotu) i nie
    trafia — ale ekran ma zostać UŻYWALNY, bo inaczej cisza jest jedynym,
    co użytkownik dostaje.

    Przypadek ST (`_POL_GENERUJ_ST`/`_przycisk_generuj_st`) był POMINIĘTY
    przez wcześniejszą łatę (#9649aa5), bo trzy `setEnabled(True)` w
    `_podmiot_zmieniony` były przepisane osobno, nie z jednego źródła.

    JPK_V7M nie ma tu przypadku: `_podmiot_zmieniony` włącza jego przycisk,
    ale zaraz potem `_ustaw_metode(None)` go wyłącza, a włącza dopiero
    odpowiedź metody, którą test podaje. Test z tą odpowiedzią nie dowodzi
    więc przywrócenia; zaległy wynik V7M sprawdza
    `test_wysylka_zostaje_wylaczona_swiadomie_a_nie_przez_zapomnienie`.

    MUTACJA: usuń `self._przycisk_generuj_st.setEnabled(True)` z
    `_ustaw_przyciski_generowania` (`gui/screens/vat_jpk.py`) — TYLKO
    ten przypadek czerwienieje, pozostałe zostają zielone
    (dowód, że to osobna połowa łaty, nie ta sama linia co zapadka w
    `_blad`)."""
    _pokaz_okres(ekran, "2026-07")
    ekran._selektor_rok_pkpir.setValue(2026)
    getattr(ekran, przycisk).click()
    assert getattr(ekran, przycisk).isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    # NIP_B ma metodę miesięczną (profil w jego bazie); bez niej generacja jest
    # słusznie wyłączona, a test sprawdza coś innego: stary wynik nie zabija przycisku.
    ekran._wynik_gotowy(_POL_METODA, "miesieczna")
    ekran._wynik_gotowy(id_polecenia, _wynik_pkpir())

    assert okna == [], f"zaległa odpowiedź pokazała komunikat: {okna}"
    assert ekran._etykieta_pkpir.text() == ""
    assert ekran._etykieta_sumy.text() == ""

    assert getattr(ekran, przycisk).isEnabled() is True, (
        "przycisk został martwy — użytkownik nie ma jak powtórzyć operacji "
        "i nie dostał żadnego sygnału, że coś poszło nie tak"
    )
    # Klik zleca pracę workerowi NIP_A, a kontekst jest już na NIP_B. Worker nie ma
    # tu czego wykonywać, a prawdziwa generacja w tym układzie zawisała bieg CI (30 min).
    # Podmieniamy wyłącznie oddanie zadania; rejestr rewizji, czyli to, co test
    # sprawdza, zostaje prawdziwy.
    zlecone: list[object] = []
    monkeypatch.setattr(watek, "wykonaj", lambda *a, **k: zlecone.append(a[0]))
    przed = len(ekran._kontekst._wlasny._rewizje_w_locie.get(id_polecenia, ()))
    getattr(ekran, przycisk).click()
    assert id_polecenia in zlecone
    assert len(ekran._kontekst._wlasny._rewizje_w_locie.get(id_polecenia, ())) == przed + 1, (
        "kliknięcie po przełączeniu podmiotu nie zleciło pracy"
    )


def _podglad_v7m() -> PodgladV7:
    """Podgląd JPK_V7M za 2026-07. Zapis z niego zleca generację, jak w oknie po „Zapisz plik”."""
    return PodgladV7(
        okres="2026-07",
        rodzaj="JPK_V7M",
        data_wytworzenia="2026-08-20T10:00:00",
        sha256="0" * 64,
        cel_zlozenia=1,
        p_38=Decimal("0.00"),
        p_48=Decimal("0.00"),
        p_51=Decimal("0.00"),
        p_53=None,
        zwrot_termin=None,
        uzasadnienie=None,
        uwagi=(),
    )


def _wynik_v7m() -> WynikGeneracji:
    """Prawdziwy typ wyniku JPK_V7M. Wynik PKPiR gałąź V7M odrzuca na `isinstance`,
    więc test z nim przechodziłby także bez zapadki na zaległą odpowiedź."""
    return WynikGeneracji(
        okres="2026-07",
        sciezka_xml=Path("eksport") / "JPK_V7M_2026-07.xml",
        dane=DaneOkresuJPK(
            okres="2026-07",
            sprzedaz=(),
            zakup=(),
            p_39_nadwyzka_z_poprzedniej=Decimal("0.00"),
        ),
        xml_bytes=b"<JPK/>",
    )


def test_wysylka_zostaje_wylaczona_swiadomie_a_nie_przez_zapomnienie(
    ekran, okno_z_powloka, okna
):
    """`_przycisk_wyslij` jest jedynym, który po przełączeniu podmiotu ma
    zostać WYŁĄCZONY — nie ma już czego wysyłać (`_ostatni_wynik_v7m`
    wyzerowany), a powód stoi w tooltipie. To stan zamierzony, nie
    zawieszenie.

    Zaległy wynik JPK_V7M z NIP_A nie może pokazać okna, zostawić
    `_ostatni_wynik_v7m` ani włączyć „Wyślij” u NIP_B.

    MUTACJA: usuń zapadkę `przyjmij` z początku `_wynik_gotowy`. Ten test
    czerwienieje (okno, `_ostatni_wynik_v7m` i włączona wysyłka)."""
    _pokaz_okres(ekran, "2026-07")
    # Najpierw podgląd (`vat_jpk_podglad_zapisu`), potem zapis z niego: dopiero zapis zleca generację V7M.
    ekran._przycisk_generuj_v7m.click()
    ekran._zapisz_z_podgladu(_podglad_v7m())
    ekran._przycisk_wyslij.setEnabled(True)

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    # Jak wyżej: NIP_B ma metodę miesięczną, więc „Generuj” zostaje aktywne.
    ekran._wynik_gotowy(_POL_METODA, "miesieczna")
    ekran._wynik_gotowy(_POL_GENERUJ_V7M, _wynik_v7m())

    assert ekran._ostatni_wynik_v7m is None
    assert ekran._przycisk_wyslij.isEnabled() is False
    assert "Wymaga najpierw wygenerowania" in ekran._przycisk_wyslij.toolTip()
    assert ekran._przycisk_generuj_v7m.isEnabled() is True
    assert okna == []


def test_zalegly_blad_generuj_st_nie_pokazuje_okna(ekran, okno_z_powloka, okna):
    """, druga połowa łaty:
    `_blad` — jak `_wynik_gotowy` wyżej — musi odrzucić odpowiedź
    zaległego zlecenia PIERWSZĄ instrukcją, zanim dotknie ekranu. Bez
    tego błąd zlecenia z podmiotu, który właściciel już opuścił,
    pokazywałby okno komunikatu opisujące TEN podmiot na ekranie
    NOWEGO.

    Celowo bez asercji `isEnabled` tutaj: zaległy `_blad` poprawnie
    WRACA wcześniej (zapadka), nigdy nie dochodząc do własnego
    `setEnabled(True)`, więc stan przycisku w tym miejscu dowodziłby
    WYŁĄCZNIE fixa w `_podmiot_zmieniony` (patrz test wyżej), nie
    zapadki w `_blad`. Jedynym czystym dowodem zapadki jest brak okna.

    MUTACJA: usuń `if not self._kontekst.przyjmij(id_polecenia): return`
    z początku `_blad` (`gui/screens/vat_jpk.py`) — ten test czerwienieje
    (okno się pojawia), reszta pliku zostaje zielona."""
    ekran._przycisk_generuj_st.click()
    assert ekran._przycisk_generuj_st.isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    ekran._blad(_POL_GENERUJ_ST, RuntimeError("błąd z poprzedniego podmiotu"))

    assert okna == [], f"zaległy błąd pokazał komunikat: {okna}"


def test_rejestry_o_nieoczekiwanym_typie_milcza_i_nic_nie_psuja(ekran, okna):
    """Gałąź `_POL_REJESTRY` przy nieoczekiwanym typie nie pokazuje nic i
    nie zmienia stanu żadnego przycisku — pełna cisza. Jest to obrona
    NIEOSIĄGALNA w normalnej pracy (`polecenia.pobierz_dane_okresu_jpk`
    zwraca `DaneOkresuJPK` albo rzuca, a błąd idzie osobną drogą przez
    `RouterBledow`), i ten test utrwala właśnie tyle: obrona nie zamienia
    dziwnego wyniku w dziwny ekran."""
    ekran._wynik_gotowy(_POL_REJESTRY, object())

    assert okna == []
    assert ekran._etykieta_sumy.text() == ""
    assert ekran._model_sprzedaz.rowCount() == 0
