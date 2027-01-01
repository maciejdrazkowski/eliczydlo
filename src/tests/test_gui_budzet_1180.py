"""Zapadki budżetu okna (wysokość i szerokość): przy oknie
1180x820 `_stos_ekranow` dostaje ~681 px wysokości i 928 px szerokości —
ekrany z tego pliku (`ksiega.py`, `zamkniecia.py`,
`rozliczenie_roczne.py`, `vat_jpk.py`, `srodki_trwale.py`, `remanenty.py`)
mają swój `minimumSizeHint` TRZYMAĆ się tego budżetu i mieć ZERO pikseli
poziomego scrolla na własnych tabelach, bez chowania treści (`QScrollArea`
wewnętrzna albo kompaktowanie kolumn — zawartość ma zostać osiągalna,
tylko przez przewijanie zamiast urwania). Wyjątkiem jest tabela środków trwałych:
jej kolumny stałej szerokości nie mieszczą się w budżecie, więc przewija się w poziomie,
a nazwa, data i stawka pozostają czytelne (patrz jej test).

KLUCZOWE (trzy pułapki zmierzone ręcznie przed napisaniem tych testów):
1. Pomiar `minimumSizeHint` BEZ nałożonego arkusza stylów kłamie —
   ograniczenia (odstępy, min-width) żyją w QSS. Fixtura `arkusz`
   (wzorem `test_gui_komponenty.py`) nakłada `styl.arkusz` na
   `QApplication` PRZED zbudowaniem widgetu.
2. `resize` na widgecie TOP-LEVEL (albo jedynym dziecku layoutu bez
   rodzica) nie potrafi zejść PONIŻEJ jego własnego `minimumSizeHint` —
   Qt to wymusza tak, jak na oknie najwyższego poziomu. W PRODUKCJI
   `EkranSrodkiTrwale`/`EkranRemanenty` są STRONAMI `QStackedWidget`,
   który ustawia geometrię dzieci WPROST (`setGeometry`), z pominięciem
   layoutu i bez pytania o minimum. `_zamkniety_w_ramce` niżej odtwarza
   dokładnie to wymuszenie: `ekran.setGeometry` po `setParent`,
   zamiast `resize` na widgecie bez rodzica.
3. Budowanie PEŁNEGO `OknoGlowne` (28 ekranów) z ubogą konfiguracją
   testową jest ZAWODNE dla pomiarów szerokości: brakujące pola
   `config.toml`, których pilnuje prawdziwy plik, prowadzą INNE ekrany
   (nie ten mierzony) do stanu awaryjnego z nieograniczonym tekstem —
   `QStackedWidget.minimumSizeHint` liczy MAKSIMUM po WSZYSTKICH
   stronach naraz, więc jeden zepsuty ekran fałszuje pomiar wszystkich.
   Testy niżej mierzą więc POJEDYNCZY ekran, wymuszony na realnej
   szerokości `_stos_ekranow` (928 px, zmierzone `zmierz_powloke.py` na
   ZDROWYM oknie, ZANIM jakikolwiek ekran zdążył przeliczyć kolumny) —
   nie całe okno.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QScrollArea, QWidget

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import styl
from eliczydlo.gui.screens import remanenty as remanenty_modul
from eliczydlo.gui.screens import srodki_trwale as srodki_trwale_modul
from eliczydlo.gui.screens.faktury_sprzedaz import EkranFakturySprzedazy
from eliczydlo.gui.screens.faktury_zakup import EkranFakturyZakupu
from eliczydlo.gui.screens.ksiega import EkranKsiega
from eliczydlo.gui.screens.remanenty import EkranRemanenty
from eliczydlo.gui.screens.rozliczenie_roczne import EkranRozliczenieRoczne
from eliczydlo.gui.screens.srodki_trwale import EkranSrodkiTrwale
from eliczydlo.gui.screens.vat_jpk import EkranVatJpk
from eliczydlo.gui.screens.zamkniecia import EkranZamkniecia
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

ROK = 2026

# Zmierzone przy oknie
#: 1180x820: `_stos_ekranow` (`okno_glowne.py`) dostaje tyle wysokości,
#: gdy topbar/pasek środowiska/stopka zabiorą swoje. Budżet, nie
#: przybliżenie — MUTACJA: podnieś margines któregokolwiek ekranu
#: niżej tak, żeby przekroczył 681 — test spada.
_BUDZET_WYSOKOSCI_STOSU = 681

#: Realna szerokość, jaką `_stos_ekranow` daje KAŻDEMU ekranowi przy
#: PRAWDZIWYM, zdrowym oknie 1180x820 (zmierzone wprost: `okno.
#: _stos_ekranow.width` zaraz po `resize(1180, 820)` + `show`,
#: ZANIM jakikolwiek ekran zdążył przeliczyć własne kolumny — patrz
#: pułapka 3 wyżej). Zgadza się z rachunkiem: 1180 − 252
#: (nawigacja) = 928.
_SZEROKOSC_STOSU_EKRANOW = 928

#: Realna szerokość, jaką tabela środków trwałych dostaje w produkcji od
#: `_stos_ekranow` przy oknie 1180x820 (zmierzone tym samym skryptem).
_SZEROKOSC_TABELI_SRODKI_TRWALE = 908


@pytest.fixture
def arkusz(qapp):
    """Arkusz stylów NAŁOŻONY na aplikację — jak `gui.aplikacja.uruchom`
    zaraz po utworzeniu `QApplication`. Bez tego `minimumSizeHint` kłamie
    (patrz docstring modułu, pułapka 1)."""
    from eliczydlo.gui import styl as styl_modul

    qapp.setStyleSheet(styl_modul.arkusz())
    yield qapp
    qapp.setStyleSheet("")


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            "sciezki": {"eksport": "eksport"},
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
    oznacz_podmiot(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _stan(rok: int = ROK) -> StanAplikacji:
    return StanAplikacji(
        rok_domyslny=rok, srodowisko_domyslne="test", entity_id=NIP_TESTOWY
    )


# --- budżet wysokości: minimumSizeHint <= budżet stosu -----------------


def test_zamkniecia_miesci_sie_w_budzecie_wysokosci(qtbot, watek_gotowy, arkusz):
    cfg, watek, _ = watek_gotowy
    ekran = EkranZamkniecia(cfg, watek, _stan())
    qtbot.addWidget(ekran)

    wys = ekran.minimumSizeHint().height()
    assert wys <= _BUDZET_WYSOKOSCI_STOSU, (
        f"EkranZamkniecia.minimumSizeHint().height()={wys} przekracza "
        f"budżet stosu {_BUDZET_WYSOKOSCI_STOSU} px"
    )


def test_rozliczenie_roczne_miesci_sie_w_budzecie_wysokosci(qtbot, watek_gotowy, arkusz):
    cfg, watek, _ = watek_gotowy
    ekran = EkranRozliczenieRoczne(cfg, watek)
    qtbot.addWidget(ekran)

    wys = ekran.minimumSizeHint().height()
    assert wys <= _BUDZET_WYSOKOSCI_STOSU, (
        f"EkranRozliczenieRoczne.minimumSizeHint().height()={wys} przekracza "
        f"budżet stosu {_BUDZET_WYSOKOSCI_STOSU} px"
    )


def test_vat_jpk_miesci_sie_w_budzecie_wysokosci(qtbot, watek_gotowy, arkusz):
    cfg, watek, _ = watek_gotowy
    ekran = EkranVatJpk(cfg, watek, _stan())
    qtbot.addWidget(ekran)

    wys = ekran.minimumSizeHint().height()
    assert wys <= _BUDZET_WYSOKOSCI_STOSU, (
        f"EkranVatJpk.minimumSizeHint().height()={wys} przekracza budżet "
        f"stosu {_BUDZET_WYSOKOSCI_STOSU} px"
    )


def test_ksiega_miesci_sie_w_budzecie_szerokosci(qtbot, arkusz):
    """Uzupełnienie: przycisk CTA „Przejdź do pierwszego kroku" w
    pustym stanie (`PustyStan.dodaj_przycisk`) i pełna szerokość ilustracji
    (390 px, stała) podniosły `EkranKsiega.minimumSizeHint.width` z
    804 do 1000 px — ponad budżet 928 px (1180 − 252 nawigacji), mierzone
    na żywym oknie (okno
    1252 > 1180). Naprawa: `self._stos` (QStackedWidget pusty-stan/tabela)
    owinięty w `QScrollArea` (`setWidgetResizable`, `NoFrame`) — ten sam
    trik co przy wysokości w zadaniu — odcina naturalny rozmiar
    zawartości od `minimumSizeHint` całego ekranu."""
    ekran = EkranKsiega()
    qtbot.addWidget(ekran)

    szer = ekran.minimumSizeHint().width()
    assert szer <= _SZEROKOSC_STOSU_EKRANOW, (
        f"EkranKsiega.minimumSizeHint().width()={szer} przekracza budżet "
        f"stosu {_SZEROKOSC_STOSU_EKRANOW} px"
    )


# --- scroll poziomy: zero pikseli --------------------------------------


def _zamkniety_w_ramce(qtbot, ekran: QWidget, szerokosc: int, wysokosc: int) -> QWidget:
    """Wymusza na `ekran` DOKŁADNIE `szerokosc`x`wysokosc`, tak jak robi to
    `QStackedWidget` w produkcji (`setGeometry` wprost, z pominięciem
    layoutu) — patrz pułapka 2 w docstringu modułu. Zwraca `ramkę`
    (top-level), żeby wywołujący mógł ją oddać `qtbot.waitExposed`."""
    ramka = QWidget()
    qtbot.addWidget(ramka)
    ekran.setParent(ramka)
    ekran.setGeometry(0, 0, szerokosc, wysokosc)
    ekran.show()
    ramka.resize(szerokosc, wysokosc)
    ramka.show()
    qtbot.waitExposed(ramka)
    return ramka


def test_faktury_sprzedazy_kontrahent_ma_czytelna_szerokosc(qtbot, watek_gotowy, arkusz):
    """Kolumna Kontrahent przy realnej szerokości stosu nie może się ścisnąć
    do kilkunastu pikseli, jak na zrzucie „Faktury sprzedaży”: nazwa
    kontrahenta czyta się od 160 px, a tabela przewija się w poziomie."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranFakturySprzedazy(cfg, watek, _stan())
    ramka = _zamkniety_w_ramce(qtbot, ekran, _SZEROKOSC_STOSU_EKRANOW, 700)

    assert ekran._model.headerData(2, Qt.Orientation.Horizontal) == "Kontrahent"
    szerokosc = ekran._tabela.horizontalHeader().sectionSize(2)
    assert szerokosc >= 160, (
        f"Kontrahent ma {szerokosc} px przy szerokości stosu {_SZEROKOSC_STOSU_EKRANOW} px, "
        "nazwa kontrahenta się nie mieści"
    )
    del ramka


def test_faktury_zakupu_sprzedawca_ma_czytelna_szerokosc(qtbot, watek_gotowy, arkusz):
    """To samo dla „Sprzedawcy” na liście faktur zakupu: ta sama przyczyna, ta sama podłoga."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranFakturyZakupu(cfg, watek, _stan())
    ramka = _zamkniety_w_ramce(qtbot, ekran, _SZEROKOSC_STOSU_EKRANOW, 700)

    assert ekran._model.headerData(2, Qt.Orientation.Horizontal) == "Sprzedawca"
    szerokosc = ekran._tabela.horizontalHeader().sectionSize(2)
    assert szerokosc >= 160, (
        f"Sprzedawca ma {szerokosc} px przy szerokości stosu {_SZEROKOSC_STOSU_EKRANOW} px, "
        "nazwa sprzedawcy się nie mieści"
    )
    del ramka


def test_srodki_trwale_nazwa_data_i_stawka_sa_czytelne(qtbot, watek_gotowy, pomost_zadan, arkusz):
    """Na stosie 908 px nazwa składnika ma co najmniej 180 px, a data przyjęcia i stawka
    mieszczą się całe. Tabela przewija się w poziomie, bo jej osiem kolumn stałej szerokości
    przekracza budżet; obcinanie nazwy do „…” (zrzut ekran-16) jest gorsze niż przewinięcie."""
    cfg, watek, _ = watek_gotowy
    srodki_trwale.przyjmij_srodek_trwaly(
        watek.conn,
        nazwa="Laptop roboczy Dell Latitude 5540",
        kst="491",
        data_przyjecia=date(ROK, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

    ekran = EkranSrodkiTrwale(cfg, watek)
    # Referencja `ramka` MUSI zostać żywa do końca testu — bez niej
    # Python odzyskuje `ramka` (nic jej nie trzyma), C++ kasuje razem z
    # nią `ekran` jako dziecko, i każde kolejne wywołanie na `ekran`
    # kończy się `RuntimeError: Internal C++ object already deleted`
    # (pułapka zmierzona ręcznie w tym zadaniu).
    ramka = _zamkniety_w_ramce(
        qtbot, ekran, _SZEROKOSC_TABELI_SRODKI_TRWALE, 600
    )

    with pomost_zadan.czekaj_na(qtbot, srodki_trwale_modul._POL_LISTA, timeout=5000):
        ekran.odswiez()
    qtbot.wait(100)

    tabela = ekran._tabela
    naglowek = tabela.horizontalHeader()
    assert naglowek.sectionSize(0) >= 180, (
        f"nazwa składnika ma {naglowek.sectionSize(0)} px przy szerokości stosu "
        f"{_SZEROKOSC_TABELI_SRODKI_TRWALE} px, a ma się czytać od 180 px"
    )
    # Data przyjęcia (2) i stawka (5) muszą mieścić się całe: co najmniej tyle, ile zajmuje
    # ich tekst w czcionce tabeli, plus padding komórki z arkusza.
    metryka = QFontMetrics(tabela.font())
    for kolumna in (2, 5):
        tekst = tabela.model().index(0, kolumna).data()
        potrzebne = metryka.horizontalAdvance(tekst) + 2 * styl.ODSTEP_M
        assert naglowek.sectionSize(kolumna) >= potrzebne, (
            f"kolumna {kolumna} ({tekst!r}) ma {naglowek.sectionSize(kolumna)} px, "
            f"a jej tekst potrzebuje {potrzebne} px"
        )
    del ramka


#: Realna szerokość, jaką `_stos_ekranow` (`okno_glowne.py`) daje KAŻDEMU
#: ekranowi przy PRAWDZIWYM, zdrowym oknie 1180x820 — zmierzone wprost:
#: `okno._stos_ekranow.width` zaraz po `okno.resize(1180, 820)` +
#: `show`, ZANIM jakikolwiek ekran zdążył przeliczyć własne kolumny
#: Zgadza
#: się z rachunkiem: 1180 − 252 (nawigacja) = 928.
_SZEROKOSC_STOSU_EKRANOW = 928


def test_remanenty_tabela_bez_scrolla_poziomego(qtbot, watek_gotowy, pomost_zadan, arkusz):
    """Re-weryfikacja: pierwsza wersja tego testu wymuszała na CAŁYM
    `EkranRemanenty` 908 px — trochę mniej niż realne 928 px, jakie
    `_stos_ekranow` daje KAŻDEMU ekranowi (patrz `_SZEROKOSC_STOSU_
    EKRANOW`) — więc `remanenty.py` (dzieli się w środku na `podzial.
    addLayout(kolumna_lewa, 3)` / `addWidget(ramka_panel, 2)`) liczyło
    kolumnę tabeli z lekko zaniżonej podstawy. Różnica bywa akurat tymi
    kilkoma pikselami, które decydują o scrollu przy zaokrągleniu
    proporcji `QHBoxLayout` (`hscroll=1 nadmiar=4`
    przy realnym oknie, `0` w tamtym teście).

    Budowanie PEŁNEGO `OknoGlowne` (28 ekranów) w tym pliku okazało się
    zawodne: uboga konfiguracja testowa (bez pól, które ma prawdziwy
    `config.toml`) prowadzi część INNYCH ekranów do stanu awaryjnego z
    nieograniczonym tekstem, co samo w sobie rozdyma `_stos_ekranow`
    (QStackedWidget liczy `minimumSizeHint` jako MAKSIMUM po WSZYSTKICH
    stronach) i zafałszowuje pomiar TEJ tabeli, mimo że w zdrowym oknie
    (`zmierz_powloke.py`, 0/28 ekranów nad budżetem) real budżet jest
    solidnie 928 px. Ten test więc, zamiast całego okna, wymusza na
    SAMYM `EkranRemanenty` dokładnie ten realny, zmierzony budżet —
    `setGeometry` wprost, jak robi `QStackedWidget` w produkcji (patrz
    `_zamkniety_w_ramce`).

    PIERWSZA wersja tego testu sprawdzała
    WYŁĄCZNIE `_tabela` (lista remanentów) — nigdy nie zaznaczała wiersza,
    więc `_tabela_pozycji` (panel szczegółów, `remanenty.py:309-330`)
    zostawała pusta i test certyfikował bramę, której nie dotykał
    (`probe_kolumny.py`: `_tabela_pozycji` suma_kolumn=638, viewport=290,
    nadmiar=348, pasek widoczny — mimo zielonego testu). Teraz test
    zaznacza remanent, CZEKA na asynchroniczne pozycje (`_POL_POZYCJE`) i
    sprawdza scrollbar na `_tabela` ORAZ czytelność nagłówków
    `_tabela_pozycji`.

    naprawa zwęziła kolumny tak,
    że nagłówki „Lp."/„J.m." renderowały się PUSTE — zero scrolla
    osiągnięte kosztem czytelności, którą TEN test (mierzył tylko
    `sb_pozycji.maximum == 0`, nigdy tekstu nagłówka) też nie łapał.
    290 px panelu nie mieści sześciu w pełni czytelnych nagłówków I
    zerowego scrolla naraz (`remanenty.py:329+`) — test już nie wymaga
    zera na `_tabela_pozycji`, tylko że KAŻDY nagłówek dostał co najmniej
    tyle, ile Qt (`sectionSizeHint`, przechodzi przez realny styl/bold)
    mówi że potrzebuje."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    try:
        cur = conn.execute(
            "INSERT INTO remanent (rok, typ, data, wartosc) VALUES (?, 'koncowy', ?, ?)",
            (ROK, f"{ROK}-12-31", "41250.00"),
        )
        remanent_id = cur.lastrowid
        conn.execute(
            """
            INSERT INTO pozycja_remanentu
                (remanent_id, lp, nazwa, ilosc, jm, cena_jednostkowa, wartosc, zbior)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (remanent_id, 1, "Towar testowy o długiej nazwie", "12.500", "szt.", "99.90", "1248.75", "remanent"),
        )
        conn.commit()
    finally:
        conn.close()

    ekran = EkranRemanenty(cfg, watek)
    ramka = _zamkniety_w_ramce(qtbot, ekran, _SZEROKOSC_STOSU_EKRANOW, 700)

    ekran._pole_rok.setValue(ROK)
    with pomost_zadan.czekaj_na(qtbot, remanenty_modul._POL_LISTA, timeout=5000):
        ekran._pokaz()
    qtbot.wait(100)

    sb = ekran._tabela.horizontalScrollBar()
    assert sb.maximum() == 0, (
        f"tabela remanentów ma scroll poziomy o {sb.maximum()} px przy "
        f"realnej szerokości stosu ({_SZEROKOSC_STOSU_EKRANOW} px) — "
        f"kolumna tabeli dostała {ekran._tabela.viewport().width()} px"
    )

    # `watek_gotowy` przygotowuje rok 2026 z remanentem POCZĄTKOWYM już
    # istniejącym (liczba_pozycji=0) — wiersz 0 to on, KOŃCOWY (z
    # jedną pozycją, wstawiony wyżej) jest wierszem 1.
    dane = ekran._dane
    assert dane is not None
    nr_koncowego = next(
        i for i, w in enumerate(dane.wiersze) if w.typ == "koncowy"
    )
    ekran._tabela.selectRow(nr_koncowego)
    qtbot.waitUntil(lambda: ekran._tabela_pozycji.rowCount() > 0, timeout=5000)

    assert ekran._tabela_pozycji.rowCount() == 1, (
        "panel szczegółów remanentu nie wypełnił się po zaznaczeniu — "
        "test mierzyłby pustą tabelę"
    )
    # naprawa sama zmierzyła się
    # kolumnami, ale na TREŚCI komórek, nie na tekście nagłówka — „Lp."/
    # „J.m." renderowały się jako PUSTE (za wąsko nawet na jedną literę +
    # `padding` z arkusza). 290 px panelu NIE mieści sześciu w pełni
    # czytelnych nagłówków naraz z zerowym scrollem (`remanenty.py:329+`:
    # suma nawet SKRÓCONYCH etykiet to ~360 px) — priorytet 
    # („nie renderuj pustych") wygrywa z priorytetem („zero scrolla"),
    # więc TEN test już nie wymaga `sb_pozycji.maximum == 0`. Zamiast
    # tego: KAŻDA kolumna musi dostać co najmniej tyle, ile Qt samo mówi,
    # że potrzebuje na SWÓJ nagłówek — `header.sectionSizeHint(i)`, nie
    # ręczne `QFontMetrics(regular) + padding`. Powód: `QHeaderView::
    # section { font-weight: bold; padding: 0 12px }` (`styl.qss`) działa
    # WYŁĄCZNIE przy malowaniu (`QStyleSheetStyle::drawControl`) — wagi
    # bold nie widać w `header.font`/`fontMetrics`, więc ręczna
    # formuła zaniża prawdziwą szerokość o kilka-kilkanaście px na słowo
    #
    # `sectionSizeHint` przechodzi przez TEN SAM styl co malowanie —
    # to samo źródło prawdy, z którego korzysta `ResizeToContents` — więc
    # nie zgaduje, tylko pyta Qt wprost.
    naglowek_pozycji = ekran._tabela_pozycji.horizontalHeader()
    for kol in range(ekran._tabela_pozycji.columnCount()):
        etykieta = ekran._tabela_pozycji.horizontalHeaderItem(kol).text()
        potrzebne = naglowek_pozycji.sectionSizeHint(kol)
        dostal = naglowek_pozycji.sectionSize(kol)
        assert dostal >= potrzebne, (
            f"nagłówek {etykieta!r} (kolumna {kol}) tabeli pozycji "
            f"remanentu dostał {dostal} px, a Qt mówi (sectionSizeHint), "
            f"że jego WŁASNY tekst potrzebuje {potrzebne} px — renderowałby "
            f"się ucięty albo pusty"
        )
    del ramka


def test_vat_jpk_tresc_bez_scrolla_poziomego(qtbot, watek_gotowy, arkusz):
    """Pionowe przewijanie całego ekranu VAT jest dopuszczalne, poziome nie:
    `minimumSizeHint` ekranu nie mierzy szerokości treści (robi to
    `QScrollArea` wokół niego), więc mierzymy scroll poziomy tej przewijanki
    przy realnym budżecie stosu. Pasek okresu z czterema przyciskami podglądu
    był szerszy niż 928 px, a przewijanie poziome chowałoby „Wyślij do e-bramki”."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranVatJpk(cfg, watek, _stan())
    ramka = _zamkniety_w_ramce(
        qtbot, ekran, _SZEROKOSC_STOSU_EKRANOW, _BUDZET_WYSOKOSCI_STOSU
    )

    przewijanie = ekran.findChild(QScrollArea, "vat_jpk_przewijanie")
    assert przewijanie is not None, "EkranVatJpk nie ma przewijanki całego ekranu"
    sb = przewijanie.horizontalScrollBar()
    assert sb.maximum() == 0, (
        f"ekran VAT i JPK ma scroll poziomy o {sb.maximum()} px przy realnej "
        f"szerokości stosu ({_SZEROKOSC_STOSU_EKRANOW} px)"
    )
    # Treść ma wypełniać przewijankę w poziomie (`widgetResizable`), a nie
    # zostać przy swoim sizeHint: węższa treść zostawiłaby pusty pas z prawej.
    tresc = przewijanie.widget()
    assert tresc.width() >= przewijanie.viewport().width(), (
        f"treść ekranu VAT ma {tresc.width()} px, a obszar przewijanki "
        f"{przewijanie.viewport().width()} px: treść nie wypełnia szerokości"
    )
    del ramka
