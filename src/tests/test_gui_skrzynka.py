"""Ekran „Skrzynka pracy".

Testy pilnują sześciu rzeczy, które ten ekran może zepsuć najdrożej:

1. zakładki i liczniki pochodzą WPROST z `Skrzynka.liczniki` — ekran ich
   nie wynajduje i nie dokłada zakładki `Nowe`, której warstwa usług
   świadomie nie ma,
2. `bledy_zrodel` widać jako pas z NAZWANYM powodem, a pusta lista po
   awarii NIE mówi „nic nie czeka" (stan degradacji ≠ stan 3),
3. pusta skrzynka bez awarii mówi wprost, że sprawdzono,
4. stan 5 (błąd odczytu) czyści listę i mówi „NIE WIADOMO",
5. wiersz prowadzi do EKRANU naprawy, a wiersz bez celu wyłącza przycisk
   z powodem zamiast go chować,
6. **pozycja znika po naprawie stanu** — scenariusz na poziomie ekranu,
   na realnej bazie: miesiąc gotowy do zamknięcia stoi w skrzynce, po
   zamknięciu go nie ma, i nikt niczego nie „odhaczał".

Oczekiwanie na zlecenia jest NAZWANE (`pomost_zadan.czekaj_na`,
`tests/gui/fikstury_qt.py`): `OknoGlowne` tego ekranu nie buduje w
tych testach, ale sam ekran potrafi mieć dwa zlecenia w locie po
`odswiez` wołanym dwa razy pod rząd."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from datetime import date

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QPushButton

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import okno_glowne, polecenia, styl
from eliczydlo.gui.screens import skrzynka as modul_ekranu
from eliczydlo.gui.dialogi_rachunek_vat import DialogRachunekVat
from eliczydlo.gui.screens.skrzynka import EkranSkrzynka
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import likwidacja as uslugi_likwidacja
from eliczydlo.uslugi import zdarzenia_podmiotu as uslugi_zdarzenia
from eliczydlo.uslugi.skrzynka import KATEGORIE, PozycjaSkrzynki, Skrzynka
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

ROK = 2026
#: Okres, o który ekran pyta — PODANY jawnie, nie wzięty z zegara.
#: Dzięki temu kategoria `Do zatwierdzenia` i pozycja `zamkniecie:2026-07`
#: nie zależą od dnia, w którym akurat leci ten plik.
OKRES = "2026-08"
#: Miesiąc, który dostaje wpis i który da się zamknąć — musi być
#: WCZEŚNIEJSZY niż `OKRES`: `uslugi.skrzynka._pozycje_zamkniec` pomija
#: miesiąc bieżący świadomie (jeszcze trwa).
OKRES_DO_ZAMKNIECIA = "2026-07"

_POL_SKRZYNKA = modul_ekranu._POL_SKRZYNKA

# Zdanie zadania użyte w teście szerokości kolumn —
#: wydzielone jako stała, żeby próg szerokości mierzył TEN SAM napis,
#: który naprawdę ląduje w tabeli, a nie sztuczne „x”*20. Litery mają
#: różną szerokość niż „x” (szerokie), spacje są wąskie — placeholder
#: fałszywie zawyżał albo zaniżał próg zależnie od przypadku.
TYTUL_DLUGI = (
    "Zaległa deklaracja JPK_V7 za poprzedni miesiąc czeka na wysyłkę do "
    "bramki Ministerstwa Finansów"
)


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            "sciezki": {
                "eksport": "eksport",
                "baza_danych": "test.db",
                "biezace": "biezace",
            },
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


def _wpis_kosztowy(conn: sqlite3.Connection, *, rok: int, miesiac: str) -> None:
    nastepny_lp = conn.execute(
        "SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (rok,)
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol6_nazwa,
            kol7_adres, kol8_opis, kol9_wartosc_sprzedanych_towarow,
            kol10_pozostale_przychody, kol11_razem_przychod,
            kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
            kol14_wynagrodzenia, kol15_pozostale_wydatki,
            kol16_razem_wydatki, kol17_wolna, kol18_koszty_br, kol19_uwagi,
            zrodlo_typ, miesiac_zamkniety
        ) VALUES (?, ?, ?, ?, 'RECZNY/1', 'Dostawca', 'ul. Testowa 1',
                  'Zakup materiałów', 0, 0, 0, 100, 0, 0, 0, 100, 0, 0, '',
                  'dowod_wewnetrzny', 0)
        """,
        (rok, nastepny_lp, miesiac, f"{miesiac}-15"),
    )
    conn.commit()


def _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=None):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    if przygotuj is not None:
        przygotuj(cfg, conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek, sciezka_bazy


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _z_dysku(sciezka_bazy, odczyt):
    """Świeże, krótkotrwałe połączenie — nigdy przez `watek.conn`, gdy
    wątek roboczy może mieć własne zlecenie w locie (pełne uzasadnienie:
    `test_gui_faktury_sprzedaz.py`)."""
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()


def _pozycja(
    *,
    identyfikator: str = "sztuczna:1",
    kategoria: str = "Do decyzji",
    waga: str = "Wysoki",
    tytul: str = "Sztuczna pozycja",
    zdanie: str = "Zdanie opisujące, co czeka.",
    termin_tekst: str = "Dziś",
    zrodlo: str = "KSeF",
    cel_nawigacji: str = "Wysyłki",
    naprawa: str = "python -m eliczydlo ksef rozstrzygnij --proba 1",
) -> PozycjaSkrzynki:
    return PozycjaSkrzynki(
        identyfikator=identyfikator,
        kategoria=kategoria,  # type: ignore[arg-type]
        waga=waga,  # type: ignore[arg-type]
        tytul=tytul,
        zdanie=zdanie,
        termin=None,
        termin_tekst=termin_tekst,
        zrodlo=zrodlo,
        cel_nawigacji=cel_nawigacji,
        naprawa=naprawa,
    )


def _skrzynka_sztuczna(
    pozycje: tuple[PozycjaSkrzynki, ...] = (),
    bledy: tuple[tuple[str, str], ...] = (),
) -> Skrzynka:
    """Model widoku ułożony ręcznie — jedyny sposób, żeby zmierzyć
    ZACHOWANIE EKRANU w oderwaniu od tego, co akurat siedzi w bazie
    testowej. Liczniki liczone tu tak samo jak w usłudze, bo ekran ma je
    przepisywać, a nie sprawdzać."""
    liczniki = (("Wszystkie", len(pozycje)),) + tuple(
        (k, sum(1 for p in pozycje if p.kategoria == k)) for k in KATEGORIE
    )
    return Skrzynka(
        okres=OKRES,
        rok=ROK,
        pozycje=pozycje,
        liczniki=liczniki,
        bledy_zrodel=bledy,
    )


def _podmien(monkeypatch, skrzynka: Skrzynka) -> None:
    monkeypatch.setattr(
        polecenia,
        "pobierz_skrzynke_pracy",
        lambda cfg, conn, okres, *, kontekst: skrzynka,
    )


def _ekran(qtbot, cfg, watek) -> EkranSkrzynka:
    ekran = EkranSkrzynka(cfg, watek)
    qtbot.addWidget(ekran)
    ekran._pole_okres.setText(OKRES)
    # Okno przekazuje mapę celów; tu wszystkie etykiety słownika są otwieralne.
    ekran.ustaw_cele_otwieralne(frozenset(okno_glowne._CELE_SKRZYNKI))
    return ekran


# --- szerokość kolumn: priorytet dla „Zadanie" --------


def test_kolumna_zadanie_ma_priorytet_szerokosci_w_realnym_oknie(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """dwie poprzednie wersje tej naprawy wychodziły
    zielone w teście, a czerwone na oko — patrz historia w
    `EkranSkrzynka._SZEROKOSC_KOLUMNY`. Pierwsza mierzyła szerokości na
    GOŁYM widżecie (pełne 1180 px), gdzie `Stretch` na „Zadanie" ma z
    czego brać; w REALNYM oknie tabela żyje w lewej kolumnie „3 z 5"
    (`srodek` w `_zbuduj_uklad`) obok panelu szczegółów, w środku obok
    nawigacji bocznej (`styl.SZEROKOSC_NAWIGACJI`) — dostępna szerokość
    jest o kilkaset pikseli węższa. Druga próba (`setMinimumSectionSize`)
    naprawiła to na papierze, ale w praktyce podbiła też CIASNE stałe
    szerokości pozostałych kolumn, co pośrednio POPSUŁO nawet sam podział
    3:2 między tabelą a panelem szczegółów.

    Ostateczna naprawa: WSZYSTKIE kolumny dostają jawną, stałą szerokość
    (`Interactive`, nigdy `Stretch`/`ResizeToContents`/
    `setMinimumSectionSize`) — „Zadanie" ma WIĘC zawsze dokładnie tyle
    samo miejsca, niezależnie od szerokości okna; gdy suma kolumn
    przerasta widok, dostaje się poziomy suwak, nie ucięte zdanie.

    `show`+`resize(szerokosc_tresci...)` NIE
    wpływają dziś na żadną z asercji niżej — przy `Interactive`
    `columnWidth` jest STAŁE niezależnie od rozmiaru widżetu
    (zmierzone: 200/400/928/3000 px dają tę samą wartość) — zostają
    mimo to jako tania polisa: dopiero REGRESJA do `Stretch` sprawia,
    że geometria zaczyna grać, i wtedy ten test ma jej znów pilnować.

    kolumna 0 (Termin) dostała 88 px z komentarzem
    „mieści pełną datę", nigdy niezmierzonym — wystarczyło spojrzeć
    na ekran („21.03.2026” → „21.03.20…”). Rok jest daną
    ROZSTRZYGAJĄCĄ (30.04.2026 vs 30.04.2027 to inny obowiązek), więc
    dostaje własną asercję, mierzoną `QFontMetrics` NA REALNYM foncie i
    arkuszu (`app.setStyleSheet(styl.arkusz)` PRZED pomiarem, jak w
    produkcji — bez tego metryki liczą się z domyślnego fontu Qt). Bez
    `QT_QPA_FONTDIR` w `conftest.py` ten sam
    pomiar wychodził 130 px (font zapasowy Qt, KAŻDY znak = `pixelSize`)
    zamiast realnych ~60 px — dlatego `conftest.py` ustawia
    `QT_QPA_FONTDIR` + `tests.conftest.KROJ_TESTOW_GUI`/
    `STOPIEN_TESTOW_GUI` („Segoe UI”, 9pt, po kaskadzie `styl.arkusz`
    z `ROZMIAR_BAZOWY`), więc progi niżej są PONOWNIE skalibrowane na
    realnym foncie, nie na foncie zapasowym.

    — trzy poprawki testu strażniczego po review:

    / druga asercja porównywała `columnWidth(1)` z WŁASNĄ,
    mutowalną stałą (`_SZEROKOSC_KOLUMNY[1]`) — obie strony czytają
    TĘ SAMĄ (ewentualnie zmutowaną) wartość, więc żadna mutacja samej
    liczby nie mogła jej zaczerwienić (tautologia). Ta asercja
    zostaje, bo chroni przed INNĄ regresją: powrotem do
    `Stretch`/`ResizeToContents`, gdzie realna szerokość ucieka OD
    stałej. Trzecia asercja (próg treści) dostała brakujący padding
    komórki — bez niego test zielenieje ucięcie o dokładnie `2×
    ODSTEP_M` pikseli.

     próg treści mierzy teraz pierwsze 20 znaków ZASIANEGO tytułu
    (`TYTUL_DLUGI`), nie syntetyczne `"x" * 20` — litery mają różną
    szerokość niż „x” (szerokie) i spacje (wąskie); u tego konkretnego
    zdania to nawet dawało WĘŻSZY próg niż realna treść (120 px vs
    115 px zmierzone), czyli przypadkiem nie kłamało w TĘ stronę, ale
    nie było to nic gwarantowane — inne zdanie mogłoby dać odwrotnie.

    MUTACJA-DOWOD (zweryfikowana ręcznie, `_SZEROKOSC_KOLUMNY[1]` 280→40
    w `EkranSkrzynka.__init__`): czerwieni WYŁĄCZNIE trzecią asercję
    (próg treści, `TYTUL_DLUGI[:20]` + padding) — 40 px nie mieści
    nawet pierwszych 20 znaków. Druga asercja (`>=` do stałej) NIE
    czerwienieje z tej mutacji — nie MOŻE, bo obie strony porównania
    czytają tę samą zmutowaną stałą (patrz akapit / wyżej);
    poprzednia wersja tego docstringu twierdziła inaczej („czerwieni
    pierwszą i drugą asercję" ) — było to fałszywe, dopisane bez
    ponownego przeliczenia po tym, jak dołożyło asercję Terminu na
    początku i przesunęło numerację."""
    cfg, watek, _ = watek_gotowy
    _podmien(
        monkeypatch,
        _skrzynka_sztuczna(
            (
                _pozycja(
                    tytul=TYTUL_DLUGI,
                    kategoria="Do zatwierdzenia",
                    waga="Wysoki",
                    zrodlo="Rozliczenie miesiąca",
                ),
            )
        ),
    )
    # Arkusz REALNY, naniesiony PRZED każdym pomiarem czcionki niżej —
    # bez tego `QFontMetrics` liczyłby z domyślnego fontu Qt, nie z
    # tego, który program naprawdę stosuje. Przywrócony
    # w `finally`, żeby nie przeciekł do innych testów tego samego
    # procesu (QApplication jest jedna na cały bieg pytest).
    app = QApplication.instance()
    poprzedni_arkusz = app.styleSheet()
    app.setStyleSheet(styl.arkusz())
    try:
        ekran = _ekran(qtbot, cfg, watek)
        szerokosc_tresci = 1180 - styl.SZEROKOSC_NAWIGACJI
        ekran.resize(szerokosc_tresci, 820)
        ekran.show()
        qtbot.waitExposed(ekran)

        with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
            ekran.odswiez()

        # pomiar: suma
        # kolumn (710 px) przerastającą viewport o 72 px, z poziomym
        # paskiem, którego `maximum==1` — podejrzanie mała liczba jak
        # na tak duży nadmiar. Przyczyna: `QAbstractItemView.
        # ScrollPerItem` (domyślny tryb) liczy zasięg paska w CAŁYCH
        # kolumnach, nie w pikselach — `EkranSkrzynka.__init__` dostał
        # `setHorizontalScrollMode(ScrollPerPixel)`, więc `maximum`
        # teraz WPROST odzwierciedla realny nadmiar w pikselach. Ten
        # test dowodzi tego na REALNEJ geometrii (nie zgaduje liczby):
        # przewija pasek do jego własnego maksimum i sprawdza, że
        # ostatnia kolumna („Waga") faktycznie wchodzi w kadr — nie
        # wystarczy, że pasek ISTNIEJE, musi też DZIAŁAĆ.
        pasek = ekran._tabela.horizontalScrollBar()
        suma_kolumn = sum(modul_ekranu._SZEROKOSC_KOLUMNY.values())
        szerokosc_viewportu = ekran._tabela.viewport().width()
        nadmiar = suma_kolumn - szerokosc_viewportu
        if nadmiar > 0:
            assert pasek.maximum() >= nadmiar, (
                f"suma kolumn ({suma_kolumn} px) przerasta viewport "
                f"({szerokosc_viewportu} px) o {nadmiar} px, ale pasek "
                f"poziomy ma maximum()=={pasek.maximum()} — nadmiar "
                "gubi się w zaokrągleniu do kroku kolumny (ScrollPerItem "
                "zamiast ScrollPerPixel)"
            )
            pasek.setValue(pasek.maximum())
            rect_waga = ekran._tabela.visualRect(
                ekran._tabela.model().index(0, 4)
            )
            assert 0 <= rect_waga.left() and rect_waga.right() <= szerokosc_viewportu, (
                f"po przewinięciu paska do maximum() kolumna „Waga” nadal "
                f"nie mieści się w viewpoincie (left={rect_waga.left()}, "
                f"right={rect_waga.right()}, viewport={szerokosc_viewportu}) "
                "— ostatnia kolumna jest NIEOSIĄGALNA"
            )

        szerokosc_termin = ekran._tabela.columnWidth(0)
        szerokosc_zadanie = ekran._tabela.columnWidth(1)
        szerokosc_kategoria = ekran._tabela.columnWidth(3)
        szerokosc_waga = ekran._tabela.columnWidth(4)
        metryki = ekran._tabela.fontMetrics()

        # Padding komórki: `QTableView::item { padding: 0 {ODSTEP_M}px; }`
        # w `styl.qss` — `ODSTEP_M` po OBU stronach, nie `ODSTEP_S` (ta
        # pomyłka w tym samym miejscu, dla Wagi, przeszła niezauważona
        # w — poprawiona tu razem z I1).
        padding_komorki = 2 * styl.ODSTEP_M

        # I1: rok jest daną ROZSTRZYGAJĄCĄ (30.04.2026 vs
        # 30.04.2027 to inny obowiązek) — Termin ma pomieścić PEŁNĄ datę,
        # zmierzoną, nie zgadniętą.
        potrzebne_na_termin = (
            metryki.horizontalAdvance("21.09.2026") + padding_komorki
        )
        assert szerokosc_termin >= potrzebne_na_termin, (
            f"Termin ma {szerokosc_termin} px, „21.09.2026” potrzebuje "
            f"{potrzebne_na_termin} px — ucina się do „21.09.20…”, rok "
            "znika"
        )

        # PRÓG do stałej, nie `==` — obie strony tego
        # porównania czytają `_SZEROKOSC_KOLUMNY[1]`, więc żadna mutacja
        # SAMEJ liczby nie może tej asercji zaczerwienić (patrz
        # MUTACJA-DOWOD w docstringu wyżej). Zostaje mimo to: chroni
        # przed INNĄ, realną regresją — powrotem którejkolwiek kolumny do
        # `Stretch`/`ResizeToContents`, gdzie faktyczna szerokość ucieka
        # OD skonfigurowanej stałej (regresja /).
        oczekiwana_zadanie = modul_ekranu._SZEROKOSC_KOLUMNY[1]
        assert szerokosc_zadanie >= oczekiwana_zadanie, (
            f"Zadanie ma {szerokosc_zadanie} px w realnym oknie (nawigacja "
            f"+ panel szczegółów odjęte), oczekiwano co najmniej "
            f"{oczekiwana_zadanie} px (stała szerokość, patrz "
            "_SZEROKOSC_KOLUMNY) — kolumna znów zależy od miejsca, jakie "
            "zostawiły inne, zamiast mieć własną, gwarantowaną"
        )
        # / próg treści dostał brakujący padding
        # komórki (bez niego test zielenieje ucięcie o dokładnie
        # `2×ODSTEP_M` px) i mierzy pierwsze 20 znaków ZASIANEGO
        # `TYTUL_DLUGI`, nie syntetyczne `"x" * 20` — realne litery i
        # spacje mają inną szerokość niż „x” powtórzone. 20 znaków to
        # dużo więcej niż ucięte „Skład…”/„JPK_…” z bramki, i tyle
        # wystarcza, żeby przeczytać PIERWSZE, najważniejsze słowa
        # dowolnego realnego `tytul` z `uslugi.skrzynka` (żaden nie
        # zaczyna się od ozdobnika — pierwsze 20 znaków to zawsze treść).
        potrzebne_na_zadanie_tresc = (
            metryki.horizontalAdvance(TYTUL_DLUGI[:20]) + padding_komorki
        )
        assert szerokosc_zadanie >= potrzebne_na_zadanie_tresc, (
            f"Zadanie ma {szerokosc_zadanie} px, pierwsze 20 znaków "
            f"zasianego tytułu potrzebuje {potrzebne_na_zadanie_tresc} px "
            "— za wąsko na początek zdania zadania"
        )
        # Kategoria nie miała ŻADNEJ asercji — komentarz
        # przy `_SZEROKOSC_KOLUMNY[3]` w produkcji TWIERDZIŁ „mieści «Do
        # zatwierdzenia»”, ale nic tego nigdy nie sprawdzało (mutacja
        # 130→20 przechodziła 12/12 bez zmian). „Do zatwierdzenia” to
        # najdłuższa realna wartość (`uslugi.skrzynka.KATEGORIE`).
        potrzebne_na_kategorie = (
            metryki.horizontalAdvance("Do zatwierdzenia") + padding_komorki
        )
        assert szerokosc_kategoria >= potrzebne_na_kategorie, (
            f"Kategoria ma {szerokosc_kategoria} px, „Do zatwierdzenia” "
            f"potrzebuje {potrzebne_na_kategorie} px — ucina się mimo "
            "komentarza, który twierdzi inaczej"
        )
        # „Średnia" (najdłuższa z trzech wag, 7 znaków) ma się zmieścić W CAŁOŚCI — mierzone
        # czcionką tabeli, nie zgadywane stałą pikselową.
        potrzebne_na_srednia = metryki.horizontalAdvance("Średnia") + padding_komorki
        assert szerokosc_waga >= potrzebne_na_srednia, (
            f"Waga ma {szerokosc_waga} px, Średnia potrzebuje "
            f"{potrzebne_na_srednia} px — ucina się do Średn..."
        )
        #: projekt tej tabeli opiera się na zdaniu „gdy
        # suma kolumn przerasta widok, jest poziomy suwak, nie ucięcie"
        # (patrz akapit wyżej) — nic tego nigdy nie pilnowało, a
        # `powloka.py` ma TRZY miejsca z `ScrollBarAlwaysOff`, więc
        # pomyłka o jedną linijkę w konstruktorze tej tabeli wyłączyłaby
        # suwak po cichu i „poziomy suwak” przestałby być prawdą.
        assert (
            ekran._tabela.horizontalScrollBarPolicy()
            != Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        ), "suwak poziomy wyłączony — kolumny szersze niż widok się utną"
    finally:
        app.setStyleSheet(poprzedni_arkusz)


def test_ekran_ma_dokladnie_jeden_widoczny_przycisk_glowny_na_stan(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """CTA pustego stanu („Odśwież") bez `glowny=True` byłby jedynym
    z 14 wywołań `dodaj_przycisk` w GUI bez roli — szary przycisk tam,
    gdzie stan pusty ma niebieski.

    Dlatego (ten sam wzorzec co `faktury_zakup.py`) OBA
    przyciski dostają rolę `glowny`. Stany są ROZŁĄCZNE — 0 wierszy
    pokazuje `_pusty_stan` (a `_lewa`/`_prawa`, więc i
    `_przycisk_przejdz`, są schowane), dane pokazują `_lewa`/`_prawa`
    (a `_pusty_stan` jest schowany) — więc reguła „jeden glowny na
    WIDOCZNY stan" (wzorzec, `test_gui_ksiega.py`) trzyma MIMO
    dwóch przycisków z tą rolą w całym drzewie widżetów. Dlatego ten
    test liczy WIDOCZNE przyciski `glowny` w KAŻDYM z dwóch stanów
    osobno (`isVisibleTo(ekran)`), nie po całym drzewie —
    `findChildren` samo w sobie nie odróżnia widocznego od schowanego.

    MUTACJA-DOWOD: zdjęcie `glowny=True` z KTÓREGOKOLWIEK z dwóch
    przycisków czerwieni WŁAŚCIWY stan (zweryfikowane ręcznie,
    przywrócone)."""
    cfg, watek, _ = watek_gotowy

    def _widoczne_glowne(ekran):
        return [
            p
            for p in ekran.findChildren(QPushButton)
            if p.property("rola") == "glowny" and p.isVisibleTo(ekran)
        ]

    # Stan pusty (0 wierszy): `_pusty_stan` na wierzchu, jego CTA
    # „Odśwież" widoczne z rolą glowny; `_przycisk_przejdz` schowany
    # razem z `_prawa`.
    _podmien(monkeypatch, _skrzynka_sztuczna())
    ekran = _ekran(qtbot, cfg, watek)
    ekran.show()
    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    glowne_puste = _widoczne_glowne(ekran)
    assert len(glowne_puste) == 1, (
        f"stan pusty: oczekiwano 1 widocznego przycisku glowny, jest "
        f"{len(glowne_puste)}"
    )
    assert glowne_puste[0].text() == "Odśwież", (
        "w stanie pustym widocznym przyciskiem glowny ma być CTA "
        f"pustego stanu, jest: {glowne_puste[0].text()!r}"
    )

    # Stan z danymi: `_lewa`/`_prawa` na wierzchu, `_przycisk_przejdz`
    # widoczny z rolą glowny; CTA pustego stanu schowane razem z
    # `_pusty_stan`.
    _podmien(monkeypatch, _skrzynka_sztuczna((_pozycja(),)))
    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    glowne_dane = _widoczne_glowne(ekran)
    assert len(glowne_dane) == 1, (
        f"stan z danymi: oczekiwano 1 widocznego przycisku glowny, jest "
        f"{len(glowne_dane)}"
    )
    assert glowne_dane[0] is ekran._przycisk_przejdz, (
        "w stanie z danymi widocznym przyciskiem glowny ma być „Przejdź "
        "do ekranu”"
    )


# --- zakładki i liczniki -------------------------------------------------


def test_zakladki_biora_liczniki_wprost_z_uslugi(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Napis zakładki to para z `Skrzynka.liczniki`, w kolejności, którą
    warstwa usług nazywa częścią kontraktu.

    MUTACJA-DOWOD: przestawienie kolejności zakładek w
    `EkranSkrzynka.__init__` (np. `Terminy` przed `Zablokowane`) albo
    liczenie ich samodzielnie z `skrzynka.pozycje` zamiast przepisania z
    `liczniki` — obie mutacje czerwienią asercję niżej, bo licznik
    znalazłby się przy innej nazwie."""
    cfg, watek, _ = watek_gotowy
    _podmien(
        monkeypatch,
        _skrzynka_sztuczna(
            (
                _pozycja(identyfikator="a", kategoria="Zablokowane"),
                _pozycja(identyfikator="b", kategoria="Zablokowane"),
                _pozycja(identyfikator="c", kategoria="Terminy"),
            )
        ),
    )
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    napisy = [ekran._zakladki.tabText(n) for n in range(ekran._zakladki.count())]
    assert napisy == [
        "Wszystkie (3)",
        "Zablokowane (2)",
        "Do decyzji (0)",
        "Do zatwierdzenia (0)",
        "Terminy (1)",
    ]


def test_ustaw_okres_wpisuje_miesiac_bez_odczytu_a_odswiez_czyta(qtbot, watek_gotowy, monkeypatch):
    """Miesiąc z nagłówka wchodzi do pola i nic nie czyta; przeliczenie zleca dopiero `odswiez`."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranSkrzynka(cfg, watek)
    qtbot.addWidget(ekran)
    wyslane: list[tuple[object, ...]] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(a))

    ekran.ustaw_okres(OKRES)

    assert ekran._pole_okres.text() == OKRES
    assert wyslane == []

    ekran.odswiez()
    assert wyslane[0][3] == OKRES


def test_nie_ma_zakladki_nowe(qtbot, watek_gotowy):
    """`uslugi.skrzynka.KATEGORIE` ma cztery zakładki, bez „Nowe" — bo
    stan „przeczytane/nowe" wymagałby TABELI, której program nie ma.
    Ekran nie ma prawa jej dorobić.

    MUTACJA-DOWOD: dopisanie `„Nowe”` do pętli budującej
    zakładki czerwieni ten test od razu, a przy pierwszym odświeżeniu
    wywraca asercję w `_ustaw_etykiety_zakladek` (pięć par liczników na
    sześć zakładek). Dwie niezależne zapadki, bo to jest dokładnie ta
    rzecz, która „wraca szersza przy budowie"."""
    cfg, watek, _ = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)

    napisy = [ekran._zakladki.tabText(n) for n in range(ekran._zakladki.count())]
    assert napisy == [modul_ekranu.WSZYSTKIE, *KATEGORIE]
    assert "Nowe" not in napisy


# --- stan degradacji vs stan 3 ------------------------------------------


def test_bledy_zrodel_daja_pas_z_powodem_a_pustka_nie_mowi_ze_nic_nie_czeka(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Idiom stanów z 29.08: pustka ≠ błąd. Źródło, które padło, ma być
    NAZWANE razem z powodem, a zdanie pod tabelą nie ma prawa twierdzić,
    że sprawdzono i nic nie ma.

    MUTACJA-DOWOD: usunięcie gałęzi `if skrzynka
    .bledy_zrodel` z `_zdanie_dla` zostawia pod pustą tabelą zdanie „Nic
    nie czeka na decyzję… Sprawdzono wszystkie źródła" nad skrzynką,
    której połowa źródeł się nie policzyła — czyli twierdzenie ODWROTNE
    od prawdy. Druga mutacja: `setVisible(False)` na stałe w
    `_ustaw_pas_zrodel` — powód znika i zostaje sama pustka."""
    cfg, watek, _ = watek_gotowy
    _podmien(
        monkeypatch,
        _skrzynka_sztuczna(bledy=(("KSeF", "baza nie odpowiada"),)),
    )
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    assert ekran._pas_zrodel.isVisibleTo(ekran)
    pas = ekran._pas_zrodel.text()
    assert "KSeF" in pas
    assert "baza nie odpowiada" in pas
    assert "NIEPEŁNA" in pas

    zdanie = ekran._zdanie_stanu.text()
    assert "Nic nie czeka" not in zdanie
    assert "nie wie" in zdanie
    assert ekran._tabela.rowCount() == 0
    # Stan degradacji NIE jest stan 3, mimo pustej tabeli: `PustyStan`
    # (który TWIERDZI „nic do zrobienia") zostaje schowany, pas źródeł i
    # tabela (choć pusta — to prawda, nie twierdzenie) zostają na widoku.
    assert not ekran._pusty_stan.isVisibleTo(ekran)
    assert ekran._lewa.isVisibleTo(ekran)


def test_pusta_skrzynka_bez_bledow_mowi_ze_sprawdzono(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Stan 3 (pusty pierwotny): zero jest tu TWIERDZENIEM i wolno je
    postawić dokładnie wtedy, gdy `bledy_zrodel` jest puste."""
    cfg, watek, _ = watek_gotowy
    _podmien(monkeypatch, _skrzynka_sztuczna())
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    assert not ekran._pas_zrodel.isVisibleTo(ekran)
    zdanie = ekran._zdanie_stanu.text()
    assert "Nic nie czeka na decyzję" in zdanie
    assert OKRES in zdanie
    # Stan 3 (`PustyStan`, jedyne z czterech zer, które go dostaje —
    # patrz `_ustaw_pusty_stan`): ilustracja + zdanie zamiast gołej
    # tabeli, tabela i panel szczegółów schowane pod spodem.
    assert ekran._pusty_stan.isVisibleTo(ekran)
    assert not ekran._lewa.isVisibleTo(ekran)
    assert not ekran._prawa.isVisibleTo(ekran)
    assert OKRES in ekran._pusty_stan.naglowek()


def test_pusta_zakladka_przy_niepustej_skrzynce_ma_wlasne_zdanie(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Czwarte zero: kategoria pusta, skrzynka nie. Bez osobnego zdania
    właściciel czytałby „nic nie czeka" stojąc na zakładce, która zawęża
    do jednej piątej listy."""
    cfg, watek, _ = watek_gotowy
    _podmien(
        monkeypatch,
        _skrzynka_sztuczna((_pozycja(kategoria="Do decyzji"),)),
    )
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    ekran._zakladki.setCurrentIndex(1 + KATEGORIE.index("Zablokowane"))

    assert ekran._tabela.rowCount() == 0
    zdanie = ekran._zdanie_stanu.text()
    assert "Zablokowane" in zdanie
    assert "W pozostałych kategoriach 1 pozycja czeka" in zdanie
    assert "Nic nie czeka na decyzję" not in zdanie


# --- stan 5 --------------------------------------------------------------


def test_blad_odczytu_czysci_liste_i_mowi_nie_wiadomo(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Stan 5. Lista sprzed błędu NIE MOŻE zostać: znikła pozycja znaczy
    na tym ekranie „stan naprawiony", a tu nic naprawione nie zostało.

    MUTACJA-DOWOD: usunięcie `self._wyczysc_widok` z
    gałęzi `_POL_SKRZYNKA` w `_blad` zostawia wiersz z pierwszego,
    udanego biegu jako odpowiedź na żądanie, które się nie powiodło —
    asercja o pustej tabeli czerwienieje. Druga mutacja: zostawienie
    starego zdania zamiast `POWOD_BLAD_ODCZYTU`."""
    cfg, watek, _ = watek_gotowy
    _podmien(monkeypatch, _skrzynka_sztuczna((_pozycja(),)))
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()
    assert ekran._tabela.rowCount() == 1

    def _wybuchnij(cfg, conn, okres, *, kontekst):
        raise RuntimeError("baza zwróciła błąd")

    monkeypatch.setattr(polecenia, "pobierz_skrzynke_pracy", _wybuchnij)

    ekran.odswiez()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)

    assert ekran._tabela.rowCount() == 0
    assert ekran._skrzynka is None
    assert ekran._zdanie_stanu.text() == modul_ekranu.POWOD_BLAD_ODCZYTU
    assert not ekran._pas_zrodel.isVisibleTo(ekran)
    assert not ekran._przycisk_przejdz.isEnabled()
    # Stan 5 NIE jest stanem 3: „NIE WIADOMO" ma zostać widoczne, nie
    # schowane za `PustyStan`, który twierdzi „nic do zrobienia".
    assert not ekran._pusty_stan.isVisibleTo(ekran)
    assert ekran._lewa.isVisibleTo(ekran)


def _zdarzenia_z_id_stub(cfg_, conn, *, kontekst):
    """Odczyt dat z numerami wpisów; wątek przekazuje `kontekst` także tutaj."""
    from types import SimpleNamespace

    return ((1, SimpleNamespace(rodzaj="Wpis do KRS", data=date(2027, 7, 1))),)


def test_odczyt_zapisanych_dat_nie_zostawia_napisu_ladowania(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """„Pokaż zapisane daty” nie zmienia zdania nad tabelą: po udanym odczycie zostaje zdanie bieżącej
    skrzynki, a nie „Ładowanie…”, które wpisywał `_ustaw_zajety(True)` przed odczytem.

    MUTACJA-DOWOD: przywrócenie `_ustaw_zajety(True)` bez `zdanie_ladowania=False` w `_pokaz_zapisane_zdarzenia`
    zostawia „Ładowanie…” i asercja czerwieje."""
    cfg, watek, _ = watek_gotowy
    _podmien(monkeypatch, _skrzynka_sztuczna((_pozycja(),)))
    monkeypatch.setattr(polecenia, "zdarzenia_podmiotu_z_id", _zdarzenia_z_id_stub)
    ekran = _ekran(qtbot, cfg, watek)
    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    zdanie = ekran._zdanie_stanu.text()
    assert zdanie != modul_ekranu._TEKST_LADOWANIA

    with pomost_zadan.czekaj_na(qtbot, modul_ekranu._POL_ZDARZENIA_WPISANE):
        ekran._pokaz_zapisane_zdarzenia()
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)

    assert ekran._wycofanie_wybor.count() == 1
    assert ekran._zdanie_stanu.text() == zdanie


def test_blad_odczytu_zapisanych_dat_wraca_do_zdania_skrzynki(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Po błędzie odczytu dat ekran czyta skrzynkę od nowa i wraca zdanie bieżącej skrzynki, nie „Ładowanie…”."""
    cfg, watek, _ = watek_gotowy
    _podmien(monkeypatch, _skrzynka_sztuczna((_pozycja(),)))
    ekran = _ekran(qtbot, cfg, watek)
    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    zdanie = ekran._zdanie_stanu.text()

    def _wybuchnij(cfg_, conn, *, kontekst):
        raise RuntimeError("baza zwróciła błąd")

    monkeypatch.setattr(polecenia, "zdarzenia_podmiotu_z_id", _wybuchnij)
    ekran._pokaz_zapisane_zdarzenia()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)

    assert ekran._zdanie_stanu.text() == zdanie


def test_pytanie_przed_zapisem_zdarzenia_mowi_jak_wycofac_date(qtbot, watek_gotowy, monkeypatch):
    """Pytanie przed zapisem nie twierdzi, że z okna nie da się cofnąć daty: ta sama sekcja ma „Wycofaj wybraną datę”.

    MUTACJA-DOWÓD: przywrócenie zdania „Z tego okna nie da się go cofnąć.” czerwieni asercję o tekście."""
    from PySide6.QtCore import QDate

    cfg, watek, _ = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    pytania: list[str] = []

    def _nie(_rodzic, _tytul, tekst, *_a, **_k):
        pytania.append(tekst)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", _nie)
    ekran._zdarzenie_rodzaj.setCurrentIndex(1)
    ekran._zdarzenie_data.setDate(QDate(2027, 7, 1))
    ekran._zapisz_zdarzenie()

    assert len(pytania) == 1
    assert "nie da się" not in pytania[0]
    assert "Wycofaj wybraną datę" in pytania[0]


def test_otwarcie_likwidacji_mowi_o_okresie_przed_i_dekretach(qtbot, watek_gotowy, monkeypatch):
    """Komunikat po otwarciu podaje, że okres przed otwarciem jest nadal otwarty i ile dekretów przeszło do
    okresu likwidacji, jak CLI. Bez tego właściciel nie wie, że okres przed likwidacją czeka na zamknięcie.

    MUTACJA-DOWÓD: stary komunikat (bez stanu okresu i liczby dekretów) czerwieni asercje o treści."""
    from PySide6.QtCore import QDate

    cfg, watek, _ = watek_gotowy
    informacje: list[str] = []

    def otworz(cfg_, conn, *, kontekst, data_tekst, podstawa, koniec_roku_tekst):
        return uslugi_likwidacja.WynikOtwarcia(
            likwidacja_id=1,
            data_otwarcia=date(2026, 10, 1),
            ostatni_dzien_okresu_przed=date(2026, 9, 30),
            okres_przed_id=1,
            okres_przed_nazwa="2026/II",
            okres_przed_zamkniety=False,
            okres_likwidacji_nazwa="likwidacja 2026",
            koniec_okresu_likwidacji=date(2026, 12, 31),
            przeniesione_dekrety=3,
        )

    monkeypatch.setattr(polecenia, "otworz_likwidacje", otworz)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(
        QMessageBox, "information", lambda _rodzic, _tytul, tekst, *_a, **_k: informacje.append(tekst)
    )
    ekran = _ekran(qtbot, cfg, watek)
    ekran._likwidacja_data.setDate(QDate(2026, 10, 1))
    ekran._likwidacja_podstawa.setText("uchwała 2/2026")
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)

    ekran._przycisk_likwidacja.click()
    qtbot.waitUntil(lambda: len(informacje) == 1, timeout=5000)

    assert "Okres „2026/II” kończy się 2026-09-30. Jest nadal otwarty" in informacje[0]
    assert "Dekrety z datą od dnia otwarcia przypisane do okresu likwidacji: 3." in informacje[0]


# --- prowadzenie do ekranu naprawy --------------------------------------


def test_wiersz_prowadzi_do_ekranu_naprawy(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """`PozycjaSkrzynki.cel_nawigacji` wychodzi z ekranu sygnałem —
    ETYKIETĄ, nie kluczem strony. Tłumaczenie na klucz należy do
    `okno_glowne._CELE_SKRZYNKI` i ma własny test w
    `test_gui_smoke.py`.

    MUTACJA-DOWOD: zamiana ładunku sygnału na
    `pozycja.zrodlo` (pigułka przy wierszu, często ta sama wartość!)
    czerwieni ten test — pozycja ma tu `zrodlo='Dziennik'` i
    `cel_nawigacji='Historia'` właśnie po to, żeby te dwa pola dało się
    rozróżnić."""
    cfg, watek, _ = watek_gotowy
    _podmien(
        monkeypatch,
        _skrzynka_sztuczna(
            (_pozycja(zrodlo="Dziennik", cel_nawigacji="Historia"),)
        ),
    )
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    # Pierwszy wiersz zaznacza się sam — panel szczegółów nie może być
    # pusty nad niepustą listą.
    assert ekran.zaznaczona_pozycja() is not None
    assert ekran._przycisk_przejdz.isEnabled()
    assert ekran._przycisk_przejdz.text() == "Przejdź do ekranu: Historia"

    with qtbot.waitSignal(ekran.zadano_ekran, timeout=1000) as sygnal:
        ekran._przycisk_przejdz.click()
    assert sygnal.args == ["Historia"]


def test_pozycja_bez_celu_wylacza_przycisk_zamiast_go_chowac(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Pusty `cel_nawigacji` znaczy „tej pozycji nie da się UCZCIWIE
    przypiąć do ekranu". Przycisk zostaje widoczny i wyłączony z powodem
    — kontrolka znikająca między jednym wierszem a drugim czyta się jak
    usterka, nie jak wypowiedź.

    MUTACJA-DOWOD: `setVisible(False)` zamiast
    `setEnabled(False)` w gałęzi bez celu, albo wysłanie sygnału mimo
    pustego celu w `_przejdz` (wtedy `zadano_ekran` niesie pusty napis, a
    `_pokaz_ekran_z_skrzynki` po cichu nic nie robi — martwy przycisk)."""
    cfg, watek, _ = watek_gotowy
    _podmien(monkeypatch, _skrzynka_sztuczna((_pozycja(cel_nawigacji=""),)))
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    assert not ekran._przycisk_przejdz.isHidden()
    assert not ekran._przycisk_przejdz.isEnabled()
    assert "nie wskazuje ekranu" in ekran._przycisk_przejdz.toolTip()

    odebrane: list[str] = []
    ekran.zadano_ekran.connect(odebrane.append)
    ekran._przejdz()
    assert odebrane == []


# --- pozycja znika po naprawie stanu ------------------------------------


def test_pozycja_znika_po_naprawie_stanu(qtbot, tmp_path, pomost_zadan):
    """Rdzeń kontraktu skrzynki, zmierzony NA EKRANIE i na realnej bazie.

    Miesiąc `2026-07` ma wpis, przeszedł sprawdzenia i nie jest zamknięty
    — więc stoi w skrzynce jako jedyna pozycja `Do zatwierdzenia`. Po
    zamknięciu miesiąca ta pozycja ZNIKA, i nie dlatego, że ktoś ją
    odhaczył: przestał istnieć stan, który ją powołał. Nie ma tabeli
    „przeczytane", nie ma czego zgubić.

    Zamknięcie idzie osobnym, krótkotrwałym połączeniem (`_z_dysku`), a
    nie z ekranu: ten ekran NICZEGO nie mutuje i test nie ma prawa
    udawać, że mutuje.

    MUTACJA-DOWOD: dopisanie do ekranu jakiegokolwiek
    zapamiętywania pokazanych pozycji (np. `self._widoczne` scalane
    zamiast nadpisywane w `_przefiltruj`) zostawia wiersz `zamkniecie:
    2026-07` po zamknięciu — druga asercja czerwienieje. Mutacja
    ostrzejsza, po stronie okna: usunięcie `self._ekran_skrzynka
    .odswiez` z `OknoGlowne._odswiez_dane` — ten test go nie łapie (nie
    buduje okna) i dlatego łapie go osobny test w `test_gui_smoke.py`."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda cfg, conn: _wpis_kosztowy(conn, rok=ROK, miesiac=OKRES_DO_ZAMKNIECIA),
    )
    try:
        ekran = _ekran(qtbot, cfg, watek)

        with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
            ekran.odswiez()

        skrzynka = ekran._skrzynka
        assert skrzynka is not None
        identyfikatory = {p.identyfikator for p in skrzynka.pozycje}
        assert f"zamkniecie:{OKRES_DO_ZAMKNIECIA}" in identyfikatory
        assert dict(skrzynka.liczniki)["Do zatwierdzenia"] == 1

        # Zakładka `Do zatwierdzenia` pokazuje dokładnie tę jedną pozycję,
        # a jej wiersz odsyła do ekranu Zamknięć.
        ekran._zakladki.setCurrentIndex(1 + KATEGORIE.index("Do zatwierdzenia"))
        assert ekran._tabela.rowCount() == 1
        pozycja = ekran.zaznaczona_pozycja()
        assert pozycja is not None
        assert pozycja.cel_nawigacji == "Zamknięcia"
        assert OKRES_DO_ZAMKNIECIA in pozycja.tytul

        # --- naprawa stanu: miesiąc zostaje zamknięty ---
        _z_dysku(
            sciezka_bazy,
            lambda conn: uslugi_kpir.zamknij_miesiac_i_eksportuj(
                cfg, conn, OKRES_DO_ZAMKNIECIA, kontekst=kontekst_testowy()
            ),
        )

        with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
            ekran.odswiez()

        skrzynka_po = ekran._skrzynka
        assert skrzynka_po is not None
        assert f"zamkniecie:{OKRES_DO_ZAMKNIECIA}" not in {
            p.identyfikator for p in skrzynka_po.pozycje
        }
        assert dict(skrzynka_po.liczniki)["Do zatwierdzenia"] == 0
        assert ekran._zakladki.tabText(
            1 + KATEGORIE.index("Do zatwierdzenia")
        ) == "Do zatwierdzenia (0)"
        # Zakładka została ta sama, a wiersza już nie ma — i to jest
        # dokładnie to zdanie, którego brakowałoby przy tabeli „odhaczeń".
        assert ekran._tabela.rowCount() == 0
        assert "W pozostałych kategoriach " in ekran._zdanie_stanu.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ekran_niczego_nie_mutuje(qtbot, watek_gotowy, pomost_zadan):
    """Skrzynka jest wyliczana i nie ma prawa zostawić po sobie śladu —
    w szczególności wpisu „właściciel otworzył skrzynkę" w dzienniku
    zdarzeń, który jest tu jedyną tabelą kuszącą do zapisu.

    MUTACJA-DOWOD: dopisanie do
    `polecenia.pobierz_skrzynke_pracy` czegokolwiek, co pisze
    (`core.dziennik.zapisz`), czerwieni porównanie liczby wpisów."""
    cfg, watek, sciezka_bazy = watek_gotowy

    def _ile(conn):
        return int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])

    przed = _z_dysku(sciezka_bazy, _ile)

    ekran = _ekran(qtbot, cfg, watek)
    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()
    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    assert _z_dysku(sciezka_bazy, _ile) == przed


# --- higiena ekranu -----------------------------------------------------


def test_podmiot_zmieniony_czysci_widok(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Cudza skrzynka pod nazwą nowej firmy to lista rzeczy do zrobienia
    w niewłaściwej księdze."""
    cfg, watek, _ = watek_gotowy
    _podmien(monkeypatch, _skrzynka_sztuczna((_pozycja(),)))
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()
    assert ekran._tabela.rowCount() == 1

    ekran._podmiot_zmieniony(NIP_TESTOWY)

    assert ekran._skrzynka is None
    assert ekran._tabela.rowCount() == 0
    assert ekran.zaznaczona_pozycja() is None
    assert not ekran._przycisk_przejdz.isEnabled()
    assert not ekran._pas_zrodel.isVisibleTo(ekran)

# --- eksport kalendarza (.ics) --------------------------------------------


def test_przycisk_kalendarz_zapisuje_plik_i_pokazuje_sciezke(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Przycisk „Zapisz kalendarz (.ics)" idzie przez TĘ SAMĄ funkcję co
    CLI i strona (`polecenia.zapisz_kalendarz`); plik powstaje w dokumentach
    bieżącego roku, a okno pokazuje ścieżkę z wyniku usługi."""
    from PySide6.QtWidgets import QDialog

    cfg, watek, _ = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    monkeypatch.setattr(
        modul_ekranu._DialogKalendarza, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    monkeypatch.setattr(modul_ekranu._DialogKalendarza, "od_tekst", lambda self: "2026-09-01")
    monkeypatch.setattr(modul_ekranu._DialogKalendarza, "do_tekst", lambda self: "2026-12-31")

    with pomost_zadan.czekaj_na(qtbot, modul_ekranu._POL_KALENDARZ):
        ekran._przycisk_kalendarz.click()

    plik = cfg.sciezka("biezace") / "2026/kalendarz/terminy-2026-09-01_2026-12-31.ics"
    assert plik.exists()
    assert b"BEGIN:VCALENDAR" in plik.read_bytes()
    okna = [w for w in zapadka_okien_bledu.statyczne if w.metoda == "information"]
    assert okna and str(plik) in okna[0].tekst
    # Przyciski wracają do życia po zakończeniu zlecenia.
    assert ekran._przycisk_kalendarz.isEnabled()


def test_kalendarz_odmawia_gdy_od_po_do_bez_pliku(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """„Od" późniejsze niż „do" to odmowa z komunikatem usługi (ValueError
    wraca routerem błędów) i plik NIE powstaje."""
    from PySide6.QtWidgets import QDialog

    cfg, watek, _ = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    monkeypatch.setattr(
        modul_ekranu._DialogKalendarza, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    monkeypatch.setattr(modul_ekranu._DialogKalendarza, "od_tekst", lambda self: "2026-12-31")
    monkeypatch.setattr(modul_ekranu._DialogKalendarza, "do_tekst", lambda self: "2026-09-01")

    ekran._przycisk_kalendarz.click()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)

    plik = cfg.sciezka("biezace") / "2026/kalendarz/terminy-2026-12-31_2026-09-01.ics"
    assert not plik.exists()
    assert not (cfg.sciezka("biezace") / "2026/kalendarz").exists()
    assert "jest późniejszy niż koniec" in zapadka_okien_bledu[0].tekst
    assert ekran._przycisk_kalendarz.isEnabled()


# --- potwierdzenie przeglądu kalendarza publikacji --------------------------

_ID_KALENDARZA = "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2027"


def test_przycisk_potwierdz_idzie_przez_te_sama_usluge_co_cli_i_strona(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Przycisk „Potwierdź przegląd" przy pozycji kalendarza woła
    `polecenia.potwierdz_monitoring` (tę samą funkcję co CLI i strona).
    Zapis jest podstawiony, bo sama pozycja zależy od daty i rejestru, a
    ten test sprawdza tylko drogę wywołania."""
    cfg, watek, _ = watek_gotowy
    _podmien(
        monkeypatch,
        _skrzynka_sztuczna(
            (_pozycja(identyfikator=_ID_KALENDARZA, zrodlo="Kalendarz publikacji", cel_nawigacji=""),)
        ),
    )
    wywolania: list[str] = []
    monkeypatch.setattr(
        polecenia,
        "potwierdz_monitoring",
        lambda cfg, conn, identyfikator, *, kontekst: wywolania.append(identyfikator) or 1,
    )
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()
    assert ekran._przycisk_potwierdz.isVisibleTo(ekran)
    assert ekran._przycisk_potwierdz.isEnabled()

    # Po potwierdzeniu ekran od razu odświeża listę i trzyma blokadę do jej
    # powrotu. Bez czekania na `_POL_SKRZYNKA` asercja trafiałaby w ten odcinek.
    with pomost_zadan.czekaj_na(qtbot, modul_ekranu._POL_POTWIERDZ, _POL_SKRZYNKA):
        ekran._przycisk_potwierdz.click()

    assert wywolania == [_ID_KALENDARZA]
    assert not ekran._zajety


def test_przycisk_potwierdz_jest_tylko_przy_pozycji_kalendarza(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Pozycja z innego źródła nie ma przycisku potwierdzenia."""
    cfg, watek, _ = watek_gotowy
    _podmien(monkeypatch, _skrzynka_sztuczna((_pozycja(identyfikator="sztuczna:1"),)))
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    assert ekran._przycisk_potwierdz.isHidden()


def test_przycisk_potwierdz_zablokowany_w_czasie_zlecenia(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """W czasie zlecenia przycisk przy pozycji kalendarza jest zablokowany,
    żeby drugi klik nie wysłał drugiego potwierdzenia tej samej pozycji."""
    cfg, watek, _ = watek_gotowy
    _podmien(
        monkeypatch,
        _skrzynka_sztuczna(
            (_pozycja(identyfikator=_ID_KALENDARZA, zrodlo="Kalendarz publikacji", cel_nawigacji=""),)
        ),
    )
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()
    assert ekran._przycisk_potwierdz.isEnabled()

    ekran._ustaw_zajety(True)
    assert not ekran._przycisk_potwierdz.isEnabled()
    ekran._ustaw_zajety(False)
    assert ekran._przycisk_potwierdz.isEnabled()


def test_zmiana_zaznaczenia_w_czasie_zlecenia_nie_odblokowuje_przycisku(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Zaznaczenie pozycji kalendarza w trakcie zlecenia nie zdejmuje blokady:
    drugi klik trafiłby w to samo potwierdzenie. Blokadę zdejmuje dopiero
    koniec zlecenia."""
    cfg, watek, _ = watek_gotowy
    _podmien(
        monkeypatch,
        _skrzynka_sztuczna(
            (_pozycja(identyfikator=_ID_KALENDARZA, zrodlo="Kalendarz publikacji", cel_nawigacji=""),)
        ),
    )
    ekran = _ekran(qtbot, cfg, watek)
    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    ekran._ustaw_zajety(True)
    ekran._ustaw_szczegoly(_pozycja(identyfikator=_ID_KALENDARZA, zrodlo="Kalendarz publikacji", cel_nawigacji=""))
    assert not ekran._przycisk_potwierdz.isEnabled()


def test_odmowa_potwierdzenia_odblokowuje_przycisk_i_pokazuje_powod(
    qtbot, watek_gotowy, monkeypatch, zapadka_okien_bledu
):
    """Odmowa usługi (pozycja nie jest już w skrzynce) wraca routerem błędów
    do `_blad_potwierdzenia`: blokada znika, a komunikat pokazuje się w oknie."""
    from eliczydlo.bledy import NieprawidloweDaneError

    cfg, watek, _ = watek_gotowy
    _podmien(
        monkeypatch,
        _skrzynka_sztuczna(
            (_pozycja(identyfikator=_ID_KALENDARZA, zrodlo="Kalendarz publikacji", cel_nawigacji=""),)
        ),
    )

    def odmowa(cfg, conn, identyfikator, *, kontekst):
        raise NieprawidloweDaneError("Pozycja nie jest dziś w skrzynce.", kod="monitoring.pozycja_nieaktualna")

    monkeypatch.setattr(polecenia, "potwierdz_monitoring", odmowa)
    ekran = _ekran(qtbot, cfg, watek)
    ekran.odswiez()
    qtbot.waitUntil(lambda: ekran._przycisk_potwierdz.isEnabled(), timeout=5000)

    ekran._przycisk_potwierdz.click()

    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)
    assert "nie jest dziś w skrzynce" in zapadka_okien_bledu[0].tekst
    # Odmowa odświeża listę i trzyma blokadę do powrotu skrzynki, więc czekamy
    # na zdjęcie blokady, a nie na sam komunikat.
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    assert ekran._przycisk_potwierdz.isEnabled()


def test_przycisk_pkd_wola_potwierdz_pkd(qtbot, monkeypatch, watek_gotowy):
    """Przycisk „Potwierdź kod PKD" przy pozycji PKD woła `polecenia.potwierdz_pkd`,
    tę samą funkcję co CLI i strona. Zapis jest podstawiony: test sprawdza tylko
    drogę wywołania, nie datę z kalendarza."""
    from eliczydlo.uslugi.skrzynka import IDENTYFIKATOR_PKD, PozycjaSkrzynki

    cfg, watek, _ = watek_gotowy
    wywolania: list[int] = []

    def potwierdz(cfg_, conn, *, kontekst):
        wywolania.append(1)
        return None

    monkeypatch.setattr(polecenia, "potwierdz_pkd", potwierdz)
    ekran = _ekran(qtbot, cfg, watek)
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    ekran._ustaw_szczegoly(
        PozycjaSkrzynki(
            identyfikator=IDENTYFIKATOR_PKD,
            kategoria="Do decyzji",
            waga="Średni",
            tytul="PKD 2025: potwierdź kod firmy",
            zdanie="Od 1.01.2027 obowiązuje PKD 2025.",
            termin=None,
            termin_tekst="",
            zrodlo="Dziennik",
            cel_nawigacji="",
            naprawa="python -m eliczydlo zdarzenia pkd-potwierdz",
        )
    )
    assert not ekran._przycisk_pkd.isHidden()
    assert ekran._przycisk_pkd.isEnabled()
    ekran._przycisk_pkd.click()
    qtbot.waitUntil(lambda: wywolania == [1], timeout=5000)


def test_formularz_zdarzenia_wola_usluge_z_polami(qtbot, monkeypatch, watek_gotowy):
    """„Zapisz datę" przekazuje rodzaj, datę i puste kwoty jako brak danych
    (None), nie jako zero, do tej samej funkcji co CLI i strona."""
    from PySide6.QtCore import QDate

    cfg, watek, _ = watek_gotowy
    wywolania: list[tuple[object, ...]] = []

    def zapisz(cfg, conn, *, rodzaj, data, kontekst, forma, kapital, udzial, oplaty, bilans_tekst):
        wywolania.append((rodzaj, data.isoformat(), kapital, bilans_tekst))
        # Okno czyta wynik zapisu (rodzaj, data, bilans), więc usługa zwraca zdarzenie bez kwot.
        return uslugi_zdarzenia.Zdarzenie(rodzaj, data, None, None, None, None, None)

    monkeypatch.setattr(polecenia, "zapisz_zdarzenie_podmiotu", zapisz)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    # Po zapisie okno pokazuje potwierdzenie; test sprawdza wywołanie usługi, nie treść tego okna.
    monkeypatch.setattr(QMessageBox, "information", lambda *_a, **_k: QMessageBox.StandardButton.Ok)
    ekran = _ekran(qtbot, cfg, watek)
    ekran._zdarzenie_rodzaj.setCurrentIndex(ekran._zdarzenie_rodzaj.findData("wpis_krs"))
    ekran._zdarzenie_data.setDate(QDate(2027, 3, 1))
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    ekran._przycisk_zdarzenie.click()
    qtbot.waitUntil(lambda: wywolania == [("wpis_krs", "2027-03-01", "", "")], timeout=5000)


def test_formularz_zdarzenia_ma_wykreslenie_i_wola_usluge(qtbot, monkeypatch, watek_gotowy):
    """Wykreślenie z KRS jest w liście rodzajów okna i idzie tą samą funkcją co CLI
    i strona, z rodzajem `wykreslenie` i datą, bez kwot."""
    from PySide6.QtCore import QDate

    cfg, watek, _ = watek_gotowy
    wywolania: list[tuple[object, ...]] = []

    def zapisz(cfg, conn, *, rodzaj, data, kontekst, forma, kapital, udzial, oplaty, bilans_tekst):
        wywolania.append((rodzaj, data.isoformat(), kapital, bilans_tekst))
        # Okno czyta wynik zapisu (rodzaj, data, bilans), więc usługa zwraca zdarzenie bez kwot.
        return uslugi_zdarzenia.Zdarzenie(rodzaj, data, None, None, None, None, None)

    monkeypatch.setattr(polecenia, "zapisz_zdarzenie_podmiotu", zapisz)
    # Zapis zdarzenia pyta o rodzaj i datę przed wysłaniem; test je potwierdza.
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    # Po zapisie okno pokazuje potwierdzenie; test sprawdza wywołanie usługi, nie treść tego okna.
    monkeypatch.setattr(QMessageBox, "information", lambda *_a, **_k: QMessageBox.StandardButton.Ok)
    ekran = _ekran(qtbot, cfg, watek)
    indeks = ekran._zdarzenie_rodzaj.findData("wykreslenie")
    assert indeks >= 0
    ekran._zdarzenie_rodzaj.setCurrentIndex(indeks)
    ekran._zdarzenie_data.setDate(QDate(2028, 3, 20))
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    ekran._przycisk_zdarzenie.click()
    qtbot.waitUntil(lambda: wywolania == [("wykreslenie", "2028-03-20", "", "")], timeout=5000)


def test_formularz_zdarzenia_startuje_bez_rodzaju_i_daty(qtbot, monkeypatch, watek_gotowy):
    """Nowy formularz nie zgaduje rodzaju ani daty: „Zapisz datę” bez obu odmawia i nie woła usługi."""
    cfg, watek, _ = watek_gotowy
    wywolania: list[object] = []
    ostrzezenia: list[object] = []
    monkeypatch.setattr(polecenia, "zapisz_zdarzenie_podmiotu", lambda *_a, **_k: wywolania.append(1))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **_k: ostrzezenia.append(a))
    ekran = _ekran(qtbot, cfg, watek)
    assert ekran._zdarzenie_rodzaj.currentData() == ""
    assert ekran._zdarzenie_data.date() == ekran._zdarzenie_data.minimumDate()
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    ekran._przycisk_zdarzenie.click()
    assert wywolania == []
    assert len(ostrzezenia) == 1


def test_zapis_zdarzenia_bez_potwierdzenia_nic_nie_wola(qtbot, monkeypatch, watek_gotowy):
    """Odmowa w oknie potwierdzenia zostawia dziennik zdarzeń: usługa nie jest wołana, a zgoda idzie z rodzajem i datą."""
    from PySide6.QtCore import QDate

    cfg, watek, _ = watek_gotowy
    wywolania: list[tuple[object, ...]] = []

    def zapisz(cfg, conn, *, rodzaj, data, kontekst, forma, kapital, udzial, oplaty, bilans_tekst):
        wywolania.append((rodzaj, data.isoformat()))
        return uslugi_zdarzenia.Zdarzenie(rodzaj, data, None, None, None, None, None)

    monkeypatch.setattr(polecenia, "zapisz_zdarzenie_podmiotu", zapisz)
    pytania: list[tuple[object, ...]] = []

    def pytaj(*argumenty, **_k):
        pytania.append(argumenty)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", pytaj)
    ekran = _ekran(qtbot, cfg, watek)
    ekran._zdarzenie_rodzaj.setCurrentIndex(ekran._zdarzenie_rodzaj.findData("wykreslenie"))
    ekran._zdarzenie_data.setDate(QDate(2028, 3, 20))
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    ekran._przycisk_zdarzenie.click()
    assert len(pytania) == 1
    assert "2028-03-20" in pytania[0][2]
    assert wywolania == []

    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    ekran._przycisk_zdarzenie.click()
    qtbot.waitUntil(lambda: wywolania == [("wykreslenie", "2028-03-20")], timeout=5000)
    # Po zapisie formularz się czyści, więc drugi klik nie wysyła tego samego wpisu.
    qtbot.waitUntil(lambda: ekran._zdarzenie_rodzaj.currentData() == "", timeout=5000)


def test_cel_spoza_mapy_okna_wylacza_przycisk_z_powodem(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Usługa może nadać etykietę, której okno nie ma dla tej formy prawnej (np. „Księgi”
    na KPiR). Przycisk zostaje wyłączony z powodem, a nie włączony i martwy."""
    cfg, watek, _ = watek_gotowy
    _podmien(
        monkeypatch,
        _skrzynka_sztuczna(
            (_pozycja(zrodlo="Przekształcenie", cel_nawigacji="Księgi"),)
        ),
    )
    ekran = _ekran(qtbot, cfg, watek)
    ekran.ustaw_cele_otwieralne(frozenset({"Historia"}))

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    assert ekran.zaznaczona_pozycja() is not None
    assert not ekran._przycisk_przejdz.isEnabled()
    assert ekran._przycisk_przejdz.text() == "Przejdź do ekranu"
    assert "nie ma ekranu" in ekran._przycisk_przejdz.toolTip()


def test_mapa_celow_okna_obejmuje_wszystkie_etykiety_uslug():
    """Każda etykieta `cel_nawigacji`, którą usługi Skrzynki i rozliczenia nadają w wywołaniach
    `PozycjaSkrzynki`/`Problem`/`_BrakTerminu`, ma wpis w mapie celów okna (dla co najmniej jednej formy).
    Zbiór idzie z drzewa składni, więc nowa etykieta bez wpisu czerwieni ten test."""
    import ast
    from pathlib import Path

    katalog_uslug = Path(modul_ekranu.__file__).resolve().parents[2] / "uslugi"
    emitowane: set[str] = set()
    for plik in ("skrzynka.py", "rozliczenie.py"):
        drzewo = ast.parse((katalog_uslug / plik).read_text(encoding="utf-8"))
        for wezel in ast.walk(drzewo):
            if isinstance(wezel, ast.keyword) and wezel.arg == "cel_nawigacji":
                for stala in ast.walk(wezel.value):
                    if isinstance(stala, ast.Constant) and isinstance(stala.value, str) and stala.value:
                        emitowane.add(stala.value)

    assert {"Księgi rachunkowe", "Podatki lokalne", "Rozliczenie miesiąca"} <= emitowane
    mapowane = (
        set(okno_glowne._CELE_SKRZYNKI)
        | set(okno_glowne._CELE_SKRZYNKI_KSIEGI_HANDLOWE)
        | set(okno_glowne._CELE_SKRZYNKI_SPOLKA_CYWILNA)
    )
    assert sorted(emitowane - mapowane) == []


def test_korespondencja_prowadzi_do_ekranu_korespondencji():
    """Ta sama etykieta celu co w `web.trasy.skrzynka.CELE_SKRZYNKI`, którą sprawdza `test_uslugi_skrzynka_korespondencja.py`."""
    assert okno_glowne._CELE_SKRZYNKI["Korespondencja z urzędem"] == "korespondencja_urzedu"


def test_ogloszenie_likwidacji_wola_usluge(qtbot, monkeypatch, watek_gotowy):
    """„Wpisz datę ogłoszenia” przekazuje dzień do tej samej funkcji co CLI i strona
    (`klienci.polecenia.wpisz_ogloszenie_likwidacji`)."""
    from PySide6.QtCore import QDate

    cfg, watek, _ = watek_gotowy
    wywolania: list[tuple[object, ...]] = []

    def wpisz(cfg_, conn, *, kontekst, data_tekst):
        wywolania.append((data_tekst,))
        return uslugi_likwidacja.WynikOgloszenia(
            likwidacja_id=1, data_ogloszenia=date(2027, 10, 15), podzial_najwczesniej=date(2028, 4, 16)
        )

    monkeypatch.setattr(polecenia, "wpisz_ogloszenie_likwidacji", wpisz)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    ekran = _ekran(qtbot, cfg, watek)
    ekran._ogloszenie_data.setDate(QDate(2027, 10, 15))
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    ekran._przycisk_ogloszenie.click()
    qtbot.waitUntil(lambda: wywolania == [("2027-10-15",)], timeout=5000)


def test_ogloszenie_bez_wybranej_daty_nic_nie_wola(qtbot, monkeypatch, watek_gotowy):
    """Pole daty startuje bez dnia. Kliknięcie bez wybranej daty pokazuje ostrzeżenie i nie wola usługi,
    więc dzisiejszy dzień nie trafia do wiersza przypadkiem."""
    cfg, watek, _ = watek_gotowy
    wywolania: list[object] = []
    ostrzezenia: list[object] = []
    monkeypatch.setattr(polecenia, "wpisz_ogloszenie_likwidacji", lambda *_a, **_k: wywolania.append(1))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **_k: ostrzezenia.append(a))
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    ekran = _ekran(qtbot, cfg, watek)
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    assert ekran._ogloszenie_data.date() == ekran._ogloszenie_data.minimumDate()
    ekran._przycisk_ogloszenie.click()
    assert len(ostrzezenia) == 1
    assert wywolania == []


def test_ogloszenie_pokazuje_date_i_podzial_przed_zapisem(qtbot, monkeypatch, watek_gotowy):
    """Przed zapisem okno pokazuje datę i najwcześniejszy podział majątku. Odpowiedź „Nie” nie wola usługi.
    Ręcznie: ogłoszenie 15.10.2027 kończy termin 15.04.2028, podział wolno od 16.04.2028."""
    from PySide6.QtCore import QDate

    cfg, watek, _ = watek_gotowy
    wywolania: list[object] = []
    pytania: list[str] = []

    def pytaj(_okno, _tytul, tekst, *_a, **_k):
        pytania.append(tekst)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(polecenia, "wpisz_ogloszenie_likwidacji", lambda *_a, **_k: wywolania.append(1))
    monkeypatch.setattr(QMessageBox, "question", pytaj)
    ekran = _ekran(qtbot, cfg, watek)
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    ekran._ogloszenie_data.setDate(QDate(2027, 10, 15))
    ekran._przycisk_ogloszenie.click()
    assert len(pytania) == 1
    assert "2027-10-15" in pytania[0]
    assert "2028-04-16" in pytania[0]
    assert wywolania == []


def test_otwarcie_likwidacji_bez_potwierdzenia_nic_nie_wola(qtbot, monkeypatch, watek_gotowy):
    """Odmowa w oknie potwierdzenia zostawia księgi: usługa nie jest wołana, a okno nie wchodzi w stan
    zajęty. `_zajety` ustawia się SYNCHRONICZNIE przed zleceniem do wątku bazy, więc asercja zaraz po kliku
    łapie usunięcie warunku odpowiedzi (bez niego `_zajety` jest True od razu). Liczymy też pytanie: jedno,
    z tytułem „Otwarcie likwidacji”."""
    from PySide6.QtCore import QDate
    from PySide6.QtWidgets import QMessageBox

    cfg, watek, _ = watek_gotowy
    wywolania: list[object] = []
    pytania: list[tuple[object, ...]] = []

    def pytaj(*argumenty: object, **_k: object) -> QMessageBox.StandardButton:
        pytania.append(argumenty)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(polecenia, "otworz_likwidacje", lambda *_a, **_k: wywolania.append(1))
    monkeypatch.setattr(QMessageBox, "question", pytaj)
    ekran = _ekran(qtbot, cfg, watek)
    ekran._likwidacja_data.setDate(QDate(2026, 10, 1))
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    ekran._przycisk_likwidacja.click()

    assert len(pytania) == 1
    assert pytania[0][1] == "Otwarcie likwidacji"
    assert not ekran._zajety
    assert wywolania == []


def test_otwarcie_likwidacji_bez_daty_to_ostrzezenie_bez_pytania(qtbot, monkeypatch, watek_gotowy):
    """Dzień otwarcia startuje pusty. Klik bez daty to jedno ostrzeżenie: bez pytania i bez usługi.
    MUTACJA: przywróć `QDate.currentDate()` w `_zbuduj_likwidacje` — test czerwienieje."""
    from PySide6.QtWidgets import QMessageBox

    cfg, watek, _ = watek_gotowy
    wywolania: list[object] = []
    pytania: list[tuple[object, ...]] = []
    ostrzezenia: list[str] = []

    def pytaj(*argumenty: object, **_k: object) -> QMessageBox.StandardButton:
        pytania.append(argumenty)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(polecenia, "otworz_likwidacje", lambda *_a, **_k: wywolania.append(1))
    monkeypatch.setattr(QMessageBox, "question", pytaj)
    monkeypatch.setattr(QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *_a, **_k: ostrzezenia.append(tekst))
    ekran = _ekran(qtbot, cfg, watek)
    ekran._likwidacja_podstawa.setText("uchwała 1/2026")
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    assert ekran._likwidacja_data.wartosc() is None

    ekran._przycisk_likwidacja.click()

    assert len(ostrzezenia) == 1
    assert "Wybierz dzień otwarcia" in ostrzezenia[0]
    assert pytania == []
    assert wywolania == []
    assert not ekran._zajety


def test_otwarcie_likwidacji_z_data_pyta_z_domyslnym_nie(qtbot, monkeypatch, watek_gotowy):
    """Z datą pytanie dostaje domyślny przycisk „Nie”, więc Enter nie otwiera likwidacji. Odpowiedź Nie nie wola usługi.
    MUTACJA: usuń `defaultButton=No` z pytania w `_otworz_likwidacje` — test czerwienieje."""
    from PySide6.QtCore import QDate
    from PySide6.QtWidgets import QMessageBox

    cfg, watek, _ = watek_gotowy
    wywolania: list[object] = []
    pytania: list[tuple[object, ...]] = []

    def pytaj(*argumenty: object, **_k: object) -> QMessageBox.StandardButton:
        pytania.append(argumenty)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(polecenia, "otworz_likwidacje", lambda *_a, **_k: wywolania.append(1))
    monkeypatch.setattr(QMessageBox, "question", pytaj)
    ekran = _ekran(qtbot, cfg, watek)
    ekran._likwidacja_data.setDate(QDate(2026, 10, 1))
    ekran._likwidacja_podstawa.setText("uchwała 2/2026")
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)

    ekran._przycisk_likwidacja.click()

    assert len(pytania) == 1
    assert pytania[0][4] == QMessageBox.StandardButton.No
    assert wywolania == []


def test_otwarcie_likwidacji_wola_usluge_po_potwierdzeniu(qtbot, monkeypatch, watek_gotowy):
    """„Otwórz likwidację” po potwierdzeniu przekazuje datę i podstawę do tej samej
    funkcji co CLI i strona (`klienci.polecenia.otworz_likwidacje`). Pytanie pada dokładnie raz."""
    from PySide6.QtCore import QDate
    from PySide6.QtWidgets import QMessageBox

    cfg, watek, _ = watek_gotowy
    wywolania: list[tuple[object, ...]] = []
    pytania: list[tuple[object, ...]] = []

    def otworz(cfg_, conn, *, kontekst, data_tekst, podstawa, koniec_roku_tekst):
        wywolania.append((data_tekst, podstawa, koniec_roku_tekst))
        return uslugi_likwidacja.WynikOtwarcia(
            likwidacja_id=1,
            data_otwarcia=date(2027, 9, 30),
            ostatni_dzien_okresu_przed=date(2027, 9, 29),
            okres_przed_id=1,
            okres_przed_nazwa="2027",
            okres_przed_zamkniety=False,
            okres_likwidacji_nazwa="likwidacja 2027",
            koniec_okresu_likwidacji=date(2027, 12, 31),
            przeniesione_dekrety=0,
        )

    def pytaj(*argumenty: object, **_k: object) -> QMessageBox.StandardButton:
        pytania.append(argumenty)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(polecenia, "otworz_likwidacje", otworz)
    monkeypatch.setattr(QMessageBox, "question", pytaj)
    ekran = _ekran(qtbot, cfg, watek)
    ekran._likwidacja_data.setDate(QDate(2027, 9, 30))
    ekran._likwidacja_podstawa.setText("uchwała 1/2027")
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    ekran._przycisk_likwidacja.click()
    qtbot.waitUntil(lambda: wywolania == [("2027-09-30", "uchwała 1/2027", None)], timeout=5000)
    assert len(pytania) == 1


def test_otwarcie_likwidacji_bez_konca_roku_pokazuje_odmowe_a_z_koncem_zapisuje(qtbot, monkeypatch, watek_gotowy):
    """Okno przekazuje pole „Koniec przyjętego roku obrotowego” do tej samej funkcji co CLI i strona. Pierwsze
    otwarcie bez pola dostaje odmowę od usługi i okno ją pokazuje; po wpisaniu końca roku drugie przechodzi.
    Atrapa usługi zgłasza tę samą odmowę co `uslugi.likwidacja` dla okresu kończącego się dniem przed otwarciem;
    prawdziwą regułę sprawdzają testy strony i usługi."""
    from PySide6.QtCore import QDate
    from PySide6.QtWidgets import QMessageBox

    from eliczydlo.bledy import NieprawidloweDaneError

    cfg, watek, _ = watek_gotowy
    wywolania: list[str | None] = []
    bledy: list[str] = []

    def otworz(cfg_, conn, *, kontekst, data_tekst, podstawa, koniec_roku_tekst):
        wywolania.append(koniec_roku_tekst)
        if koniec_roku_tekst is None:
            raise NieprawidloweDaneError(
                "Podaj w polu „Koniec przyjętego roku obrotowego” koniec roku, w którym leży dzień otwarcia.",
                kod="likwidacja.przyjety_rok_nieznany",
            )
        return uslugi_likwidacja.WynikOtwarcia(
            likwidacja_id=1,
            data_otwarcia=date(2026, 10, 1),
            ostatni_dzien_okresu_przed=date(2026, 9, 30),
            okres_przed_id=1,
            okres_przed_nazwa="2026/II",
            okres_przed_zamkniety=False,
            okres_likwidacji_nazwa="likwidacja 2026",
            koniec_okresu_likwidacji=date(2026, 12, 31),
            przeniesione_dekrety=0,
        )

    monkeypatch.setattr(polecenia, "otworz_likwidacje", otworz)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *_a, **_k: None)
    monkeypatch.setattr(modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(str(wyjatek)))
    ekran = _ekran(qtbot, cfg, watek)
    ekran._likwidacja_data.setDate(QDate(2026, 10, 1))
    ekran._likwidacja_podstawa.setText("uchwała 2/2026")
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)

    ekran._przycisk_likwidacja.click()
    qtbot.waitUntil(lambda: len(bledy) == 1, timeout=5000)
    assert "Koniec przyjętego roku obrotowego" in bledy[0]
    assert wywolania == [None]

    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    ekran._likwidacja_koniec_roku.setText("2026-12-31")
    ekran._przycisk_likwidacja.click()
    qtbot.waitUntil(lambda: wywolania == [None, "2026-12-31"], timeout=5000)
    assert len(bledy) == 1


def test_zawieszenie_wola_usluge_z_datami_i_podstawa(qtbot, monkeypatch, watek_gotowy):
    """„Zapisz zawieszenie” przekazuje daty i podstawę do tej samej funkcji co CLI i strona
    (`klienci.polecenia.zapisz_zawieszenie`). Sprawdzenie końca (KRS wymaga go, JDG nie)
    należy do usługi, nie do okna."""
    cfg, watek, _ = watek_gotowy
    wywolania: list[tuple[object, ...]] = []

    def zapisz(cfg_, conn, *, kontekst, od_tekst, do_tekst, podstawa, urlopy_tekst):
        wywolania.append((od_tekst, do_tekst, podstawa, urlopy_tekst))
        return 1

    monkeypatch.setattr(polecenia, "zapisz_zawieszenie", zapisz)
    ekran = _ekran(qtbot, cfg, watek)
    ekran._zawieszenie_od.setText("2027-02-01")
    ekran._zawieszenie_do.setText("2027-03-31")
    ekran._zawieszenie_podstawa.setText("wpis KRS 1/2027")
    ekran._zawieszenie_urlopy.setText("3=wychowawczy")
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    ekran._przycisk_zawieszenie.click()
    qtbot.waitUntil(
        lambda: wywolania == [("2027-02-01", "2027-03-31", "wpis KRS 1/2027", "3=wychowawczy")],
        timeout=5000,
    )


def test_okno_pokazuje_tytul_zeznania_z_formy_jak_podaje_usluga(
    qtbot, monkeypatch, watek_gotowy, pomost_zadan
):
    """Okno wypisuje tytuł pozycji tak, jak podaje go usługa: przy formie ryczałtu zeznanie to
    PIT-28. Napis układa usługa (`terminarz.model.zeznanie_roczne_opis`), okno go nie zmienia."""
    cfg, watek, _ = watek_gotowy
    tytul = "Zeznanie PIT-28 za 2026 i wpłata podatku z zeznania"
    _podmien(
        monkeypatch,
        _skrzynka_sztuczna(
            (
                _pozycja(
                    identyfikator="termin:zeznanie:2026",
                    kategoria="Do decyzji",
                    waga="Średni",
                    tytul=tytul,
                    zrodlo="Terminarz",
                ),
            )
        ),
    )
    ekran = _ekran(qtbot, cfg, watek)
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    assert ekran._tabela.rowCount() == 1
    assert ekran._tabela.item(0, 1).text() == tytul


def test_formularze_spolki_zostaja_przy_pustej_skrzynce(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Zdarzenia, likwidacja i ogłoszenie nie zależą od tego, czy coś czeka na decyzję. Pusta skrzynka chowa
    tabelę, a te formularze zostają, bo żadne inne okno tych czynności nie ma.

    MUTACJA-DOWOD: powrót formularzy do `_lewa` chowa je razem z tabelą, asercje o widoczności czerwienieją."""
    cfg, watek, _ = watek_gotowy
    _podmien(monkeypatch, _skrzynka_sztuczna())
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()

    assert not ekran._lewa.isVisibleTo(ekran)
    assert ekran._zdarzenia.isVisibleTo(ekran)
    assert ekran._likwidacja.isVisibleTo(ekran)
    assert ekran._ogloszenie.isVisibleTo(ekran)


def test_odmowa_zapisu_zdarzenia_wraca_zdanie_z_listy(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Odmowa usługi po zleceniu zapisu zostawiała nad tabelą „Ładowanie…”. Po odmowie skrzynka czyta się
    od nowa i zdanie wraca takie samo jak przed zapisem.

    MUTACJA-DOWOD: usunięcie `self.odswiez()` z `_blad_zdarzenia` zostawia „Ładowanie…” i asercja czerwieni się."""
    from PySide6.QtCore import QDate

    from eliczydlo.bledy import NieprawidloweDaneError

    cfg, watek, _ = watek_gotowy
    _podmien(monkeypatch, _skrzynka_sztuczna((_pozycja(),)))
    ekran = _ekran(qtbot, cfg, watek)
    with pomost_zadan.czekaj_na(qtbot, _POL_SKRZYNKA):
        ekran.odswiez()
    zdanie = ekran._zdanie_stanu.text()

    def odmow(cfg_, conn, **_k):
        raise NieprawidloweDaneError("odmowa testowa", kod="podmiot.zle_dane")

    monkeypatch.setattr(polecenia, "zapisz_zdarzenie_podmiotu", odmow)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    ekran._zdarzenie_rodzaj.setCurrentIndex(ekran._zdarzenie_rodzaj.findData("wykreslenie"))
    ekran._zdarzenie_data.setDate(QDate(2028, 3, 20))
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    ekran._przycisk_zdarzenie.click()

    qtbot.waitUntil(lambda: not ekran._zajety and ekran._zdanie_stanu.text() == zdanie, timeout=5000)


def test_ogloszenie_bez_daty_nie_zleca_nic_a_pytanie_pokazuje_podzial(qtbot, monkeypatch, watek_gotowy):
    """Data ogłoszenia nie ma domyślnej wartości: pole startuje puste, klik bez daty ostrzega i nie zleca zapisu.
    Z datą pytanie podaje najwcześniejszy podział majątku, a odpowiedź „Nie” nie zleca zapisu.
    Ręcznie: ogłoszenie 15.10.2027, sześć miesięcy do 15.04.2028, podział od 16.04.2028 (KSH art. 286 § 1).

    MUTACJA-DOWOD: `QDateEdit(QDate.currentDate())` zamiast pustej daty zlecają zapis bez ostrzeżenia i pytania."""
    from PySide6.QtCore import QDate

    cfg, watek, _ = watek_gotowy
    wywolania: list[object] = []
    ostrzezenia: list[tuple[object, ...]] = []
    pytania: list[tuple[object, ...]] = []

    def pytaj(*argumenty: object, **_k: object) -> QMessageBox.StandardButton:
        pytania.append(argumenty)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(polecenia, "wpisz_ogloszenie_likwidacji", lambda *_a, **_k: wywolania.append(1))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **_k: ostrzezenia.append(a))
    monkeypatch.setattr(QMessageBox, "question", pytaj)
    ekran = _ekran(qtbot, cfg, watek)
    assert ekran._ogloszenie_data.date() == ekran._ogloszenie_data.minimumDate()
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)

    ekran._przycisk_ogloszenie.click()
    assert len(ostrzezenia) == 1
    assert pytania == []
    assert wywolania == []

    ekran._ogloszenie_data.setDate(QDate(2027, 10, 15))
    ekran._przycisk_ogloszenie.click()
    assert len(pytania) == 1
    assert "2028-04-16" in pytania[0][2]
    assert wywolania == []


def test_rachunek_vat_z_okna_startuje_z_miesiacem_ekranu_przy_kazdym_otwarciu(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Otwarcie rachunku VAT ze skrzynki przechodzi przez `ustaw_okres_ekranu` i nie wybucha. Drugie otwarcie
    po zmianie miesiąca na ekranie niesie nowy miesiąc, a dialog jest ten sam obiekt."""
    cfg, watek, _sciezka = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = _ekran(qtbot, cfg, watek)
        widziane: list[tuple[int, str]] = []

        def przechwyc(self: DialogRachunekVat) -> QDialog.DialogCode:
            widziane.append((id(self), self._okres_ekranu))
            return QDialog.DialogCode.Rejected

        monkeypatch.setattr(DialogRachunekVat, "exec", przechwyc)
        ekran._pole_okres.setText("2026-10")
        ekran._otworz_rachunek_vat()
        ekran._pole_okres.setText("2026-11")
        ekran._otworz_rachunek_vat()

        assert [okres for _id, okres in widziane] == ["2026-10", "2026-11"]
        assert widziane[0][0] == widziane[1][0]
    finally:
        watek.zatrzymaj()
        watek.wait()
