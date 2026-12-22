"""Zapadki wokół wspólnych komponentów:
`Banner`, `PanelSzczegolow`, `PustyStan`, `NakladkaZajetosci`,
`zastosuj_wyglad_tabeli` i okno potwierdzenia operacji nieodwracalnej.

Te komponenty mają w programie po JEDNEJ definicji, którą dwadzieścia
siedem ekranów ma kopiować zamiast wymyślać — więc każda ich cicha wada
rozejdzie się na wszystkie naraz. Testy niżej pilnują dokładnie tych
własności, które da się złamać nie zauważając:

1. Bitmapy są skalowane PROPORCJONALNIE i mieszczą się w prostokącie z
   `styl.py` (`wytyczne interfejsu`: „nie wolno rozciągać ich do
   wypełnienia całej karty").
2. Katalog zasobów zawiera dokładnie te pliki, które deklaruje
   `zasoby.ILUSTRACJE`, i nic nie odwołuje się do nieistniejącej bitmapy.
3. Czerwony przycisk (`rola="nieodwracalny"`) istnieje w programie w
   JEDNYM miejscu — oknie potwierdzenia operacji nieodwracalnej.
4. Panel szczegółów wymienia zawartość, a nie dopisuje do poprzedniej.
5. Zasłona zajętości zakrywa całego rodzica również po zmianie rozmiaru.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import io
import re
import tokenize
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QPushButton, QTableView, QWidget

from eliczydlo.gui import dialogi, powloka, styl, zasoby
from eliczydlo.gui.stan_aplikacji import dolna_granica_roku


@pytest.fixture
def arkusz(qapp):
    """Arkusz stylów NAŁOŻONY na aplikację — tak, jak robi to
    `gui.aplikacja.uruchom` zaraz po utworzeniu `QApplication`.

    Potrzebny wszędzie tam, gdzie test mierzy ROZMIARY paska górnego.
    Ograniczenia szerokości (`min-width` listy podmiotów, selektora roku)
    żyją w `styl.qss`, więc widżet zbudowany bez arkusza podaje minimum
    wyliczone przez Qt z pełnej treści — czyli mierzy program, którego
    nie ma. Pierwsza wersja tych testów tak właśnie mierzyła i pokazywała
    1438 px tam, gdzie realny pasek ma 1173 px."""
    poprzedni = qapp.styleSheet()
    qapp.setStyleSheet(styl.arkusz())
    yield qapp
    qapp.setStyleSheet(poprzedni)

_KATALOG_GUI = Path(__file__).resolve().parent.parent / "eliczydlo" / "gui"


# --------------------------------------------------------------------
# Bitmapy: reguła skalowania i zamknięty słownik
# --------------------------------------------------------------------


def test_kazda_zadeklarowana_ilustracja_ma_plik_na_dysku():
    """MUTACJA: wpisz w `zasoby.ILUSTRACJE` nazwę pliku, którego nie ma —
    test spada. Bez tej zapadki literówka w nazwie pliku objawiłaby się
    dopiero na ekranie użytkownika, jako karta bez ilustracji."""
    brakujace = [
        plik
        for plik in zasoby.ILUSTRACJE.values()
        if not zasoby.sciezka(plik).is_file()
    ]
    assert not brakujace, f"Brak plików bitmap w gui/zasoby/: {brakujace}"
    assert zasoby.sciezka(zasoby.ZNAK_APLIKACJI).is_file()


@pytest.mark.parametrize("nazwa", sorted(zasoby.ILUSTRACJE))
def test_ilustracja_skalowana_proporcjonalnie_i_miesci_sie_w_ramce(qapp, nazwa):
    """Dwie własności naraz, obie wymagane wprost przez
    `wytyczne interfejsu`:

    - MIEŚCI SIĘ w prostokącie `SZEROKOSC × WYSOKOSC_ILUSTRACJI_STANU`
      (zakaz rozciągania do wypełnienia karty),
    - zachowuje PROPORCJE oryginału.

    MUTACJA: podmień w `zasoby.ilustracja` `KeepAspectRatio` na
    `IgnoreAspectRatio` — druga asercja spada, bo bitmapa 1536×1024
    wciśnięta w 390×330 zmienia proporcję z 1,50 na 1,18.
    """
    oryginal = QPixmap(str(zasoby.sciezka(zasoby.ILUSTRACJE[nazwa])))
    assert not oryginal.isNull(), "bitmapa źródłowa nie daje się wczytać"

    wynik = zasoby.ilustracja(nazwa)

    assert wynik.width() <= styl.SZEROKOSC_ILUSTRACJI_STANU
    assert wynik.height() <= styl.WYSOKOSC_ILUSTRACJI_STANU

    proporcja_zrodla = oryginal.width() / oryginal.height()
    proporcja_wyniku = wynik.width() / wynik.height()
    assert proporcja_wyniku == pytest.approx(proporcja_zrodla, abs=0.01), (
        f"{nazwa}: proporcja {proporcja_wyniku:.3f} zamiast "
        f"{proporcja_zrodla:.3f} — bitmapa została rozciągnięta"
    )


def test_nieznana_ilustracja_konczy_sie_wyjatkiem_a_nie_pusta_bitmapa(qapp):
    """Pusty `QPixmap` byłby niewidoczny, więc literówka wyglądałaby jak
    decyzja projektowa. Słownik jest zamknięty i mówi o tym wprost."""
    with pytest.raises(KeyError, match="Nieznana ilustracja"):
        zasoby.ilustracja("takiego-stanu-nie-ma")


def test_zaden_ekran_nie_wczytuje_bitmapy_z_pominieciem_zasoby_py():
    """`zasoby.py` jest do bitmap tym, czym `styl.py` jest do kolorów —
    jedynym wejściem. `QPixmap("cokolwiek.png")` w ekranie omijałby regułę
    skalowania i zamknięty słownik naraz.

    MUTACJA: dopisz w dowolnym pliku `gui/` poza `zasoby.py`
    `QPixmap("plik.png")` — test spada z file:line.
    """
    wzorzec = re.compile(r"""QPixmap\s*\(\s*['"f]""")
    naruszenia: list[str] = []
    for plik in sorted(_KATALOG_GUI.rglob("*.py")):
        if plik.name == "zasoby.py" or "__pycache__" in plik.parts:
            continue
        for numer, linia in enumerate(
            plik.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if wzorzec.search(linia):
                naruszenia.append(f"{plik}:{numer}: {linia.strip()}")

    assert not naruszenia, (
        "Bitmapy wolno wczytywać wyłącznie przez gui/zasoby.py:\n"
        + "\n".join(naruszenia)
    )


# --------------------------------------------------------------------
# Czerwony przycisk — jedno miejsce w programie
# --------------------------------------------------------------------


def test_czerwony_przycisk_istnieje_tylko_w_oknie_potwierdzenia():
    """Reguła `destructive_action_requires_danger_confirmation` z
    `TOKENS.json` znaczy dwie rzeczy: operacja nieodwracalna MA mieć
    czerwone potwierdzenie, i nic innego czerwonego przycisku mieć nie
    może. Druga połowa jest tą, która rozjeżdża się po cichu — czerwień
    „dla podkreślenia wagi" na trzecim ekranie kasuje znaczenie czerwieni
    na wszystkich.

    MUTACJA: ustaw `setProperty("rola", "nieodwracalny")` w dowolnym
    ekranie — test spada.

    ## Dlaczego KOMENTARZE są odsiewane

    Pierwsza wersja skanowała surowy tekst pliku i przez to złapała
    `screens/zamkniecie_krok7.py`, gdzie nazwa roli stoi w KOMENTARZU
    tłumaczącym, że ten przycisk nią NIE jest (dostaje `rola="glowny"`).
    Zapadka wskazywała więc jako naruszenie plik, który regułę stosuje
    poprawnie i jeszcze ją opisuje.

    To nie jest drobiazg do przemilczenia: test, który czerwienieje od
    dobrze napisanego komentarza, uczy zespół usuwać komentarze zamiast
    naprawiać kod, a przy okazji podważa własne pozostałe wskazania.
    Komentarze idą więc do odsiania przez `tokenize`, a nie przez
    zgadywanie wyrażeniem regularnym — reszta pliku (kod ORAZ napisy)
    zostaje pod skanem, bo rola nadana przez zmienną jest tak samo
    nadaniem roli jak literał w wywołaniu.
    """
    wzorzec = re.compile(r"""["']nieodwracalny["']""")

    def bez_komentarzy(zrodlo: str) -> str:
        return tokenize.untokenize(
            token
            for token in tokenize.generate_tokens(io.StringIO(zrodlo).readline)
            if token.type != tokenize.COMMENT
        )

    pliki: list[str] = []
    for plik in sorted(_KATALOG_GUI.rglob("*.py")):
        if "__pycache__" in plik.parts:
            continue
        if wzorzec.search(bez_komentarzy(plik.read_text(encoding="utf-8"))):
            pliki.append(plik.name)

    assert pliki == ["dialogi.py"], (
        "Rola 'nieodwracalny' (czerwony przycisk) wolno nadawać wyłącznie w "
        f"dialogi.py — znaleziona w: {pliki}"
    )


def test_okno_potwierdzenia_ma_czerwony_przycisk_a_domyslny_jest_anuluj(qtbot):
    """Operacja nieodwracalna nie ma prawa wykonać się od przytrzymanego
    Entera po poprzednim oknie."""
    okno = dialogi.OknoPotwierdzenia(
        None,
        "Zamknąć miesiąc?",
        "Potwierdzenie nieodwracalnego zamknięcia miesiąca.",
        "Wpisy sierpnia zostaną zablokowane.",
    )
    qtbot.addWidget(okno)

    assert okno.przycisk_potwierdz.property("rola") == "nieodwracalny"
    assert okno.przycisk_anuluj.isDefault()
    assert not okno.przycisk_potwierdz.autoDefault()
    assert okno.banner.stan() == powloka.STAN_ZABLOKOWANE


def test_okno_potwierdzenia_bez_skutkow_chowa_banner(qtbot):
    okno = dialogi.OknoPotwierdzenia(None, "Zamknąć rok?")
    qtbot.addWidget(okno)
    assert not okno.banner.isVisibleTo(okno)


# --------------------------------------------------------------------
# Banner
# --------------------------------------------------------------------


def test_banner_ustawia_stan_na_sobie_i_na_obu_etykietach(qtbot):
    """Stan trzymany w trzech widżetach naraz (tło, tytuł, treść) — gdyby
    `ustaw` zapomniał o którymkolwiek, banner miałby czerwone tło i
    bursztynowy tytuł. MUTACJA: usuń `self._tytul` z pętli w `ustaw`."""
    banner = powloka.Banner()
    qtbot.addWidget(banner)

    banner.ustaw(powloka.STAN_WYMAGA_UWAGI, "Uwaga", "Czegoś brakuje.")

    assert banner.stan() == powloka.STAN_WYMAGA_UWAGI
    assert banner.property("stan") == powloka.STAN_WYMAGA_UWAGI
    for dziecko in banner.findChildren(type(banner._tytul)):
        if dziecko.property("rola") in ("banner-tytul", "banner-tresc"):
            assert dziecko.property("stan") == powloka.STAN_WYMAGA_UWAGI


def test_banner_bez_tytulu_nie_zostawia_pustej_linii(qtbot):
    banner = powloka.Banner(powloka.STAN_INFORMACJA, "", "Jedno zdanie.")
    qtbot.addWidget(banner)
    assert not banner._tytul.isVisibleTo(banner)
    assert banner.tresc() == "Jedno zdanie."


def test_banner_odmawia_stanu_spoza_slownika(qtbot):
    banner = powloka.Banner()
    qtbot.addWidget(banner)
    with pytest.raises(AssertionError):
        banner.ustaw("stan-ktorego-nie-ma")


# --------------------------------------------------------------------
# Panel szczegółów
# --------------------------------------------------------------------


def test_panel_szczegolow_wymienia_zawartosc_zamiast_dopisywac(qtbot):
    """Dopisywanie zostawiłoby szczegóły poprzedniej pozycji pod
    szczegółami bieżącej — błąd, który wygląda jak dane.

    MUTACJA: usuń `self.wyczysc` z początku `ustaw` — test spada na
    liczbie wierszy (2 + 1 zamiast 1).
    """
    panel = powloka.PanelSzczegolow()
    qtbot.addWidget(panel)

    panel.ustaw([("Dokument", "FV/2026/18"), ("Kwota", "7 380,00 zł")])
    assert panel.liczba_wierszy() == 2
    assert panel.wiersz(0) == ("Dokument", "FV/2026/18")

    panel.ustaw([("Dokument", "FV/2026/19")])
    assert panel.liczba_wierszy() == 1
    assert panel.wiersz(0) == ("Dokument", "FV/2026/19")


def test_wartosc_w_panelu_szczegolow_da_sie_zaznaczyc_myszka(qtbot):
    """W tym panelu stoją numer faktury, NIP i ślad audytu — dane, które
    użytkownik przepisuje gdzie indziej."""
    from PySide6.QtCore import Qt

    panel = powloka.PanelSzczegolow()
    qtbot.addWidget(panel)
    panel.ustaw([("Ślad audytu", "a8f4d2c9…7a8b9c0")])

    _, wartosc = panel._wiersze[0]
    assert wartosc.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse


# --------------------------------------------------------------------
# Pusty stan
# --------------------------------------------------------------------


def test_pusty_stan_i_usluga_niedostepna_roznia_sie_wszystkim(qapp, qtbot):
    """Brama weryfikacyjna z `wytyczne interfejsu`: „pusty, zajęty,
    błąd usługi i błąd krytyczny są wizualnie różne", a osobno „błąd
    usługi zewnętrznej ≠ uszkodzenie danych lokalnych".

    Test sprawdza, że różnią się TRZEMA kanałami naraz (stan, ilustracja,
    nagłówek), a nie jednym — bursztyn od czerwieni rozróżnia się gorzej
    niż wtyczka od skrzynki.
    """
    pusty = powloka.PustyStan(
        powloka.STAN_INFORMACJA,
        "pusty-dokumenty",
        "Pierwsze uruchomienie",
        "Brak danych na ekranie „Dokumenty miesiąca”",
    )
    qtbot.addWidget(pusty)

    usluga = powloka.PustyStan(
        powloka.STAN_WYMAGA_UWAGI,
        "usluga-niedostepna",
        "Usługa chwilowo niedostępna",
        "KSeF nie odpowiedział",
    )
    qtbot.addWidget(usluga)

    awaria = powloka.PustyStan(
        powloka.STAN_ZABLOKOWANE,
        "awaria-odzyskiwanie",
        "Baza niedostępna",
        "Nie udało się otworzyć bazy programu",
    )
    qtbot.addWidget(awaria)

    stany = {pusty.stan(), usluga.stan(), awaria.stan()}
    naglowki = {pusty.naglowek(), usluga.naglowek(), awaria.naglowek()}
    assert len(stany) == 3, "trzy sytuacje muszą mieć trzy różne stany"
    assert len(naglowki) == 3, "trzy sytuacje muszą mieć trzy różne nagłówki"

    # Ilustracje porównujemy z widżetów, a nie z cache zasobów: cacheKey różni się także przy tej samej treści,
    # więc taki test przechodziłby, gdyby ekran awarii pokazywał obraz usługi. Pusty QImage to błąd, nie równość.
    obrazy = [stan._ilustracja.pixmap().toImage() for stan in (pusty, usluga, awaria)]
    assert all(not obraz.isNull() for obraz in obrazy)
    assert obrazy[0] != obrazy[1]
    assert obrazy[1] != obrazy[2]
    assert obrazy[0] != obrazy[2]


def test_pusty_stan_bez_plakietki_chowa_ja(qapp, qtbot):
    pusty = powloka.PustyStan(powloka.STAN_INFORMACJA, "pusty-bank", "")
    qtbot.addWidget(pusty)
    assert not pusty.plakietka.isVisibleTo(pusty)


def test_przycisk_glowny_pustego_stanu_dostaje_role_glowny(qapp, qtbot):
    pusty = powloka.PustyStan(powloka.STAN_INFORMACJA, "pusty-bank")
    qtbot.addWidget(pusty)

    pierwszy = QPushButton("Przejdź do pierwszego kroku")
    drugi = QPushButton("Pokaż instrukcję")
    pusty.dodaj_przycisk(pierwszy, glowny=True)
    pusty.dodaj_przycisk(drugi)

    assert pierwszy.property("rola") == "glowny"
    assert drugi.property("rola") is None
    # Czerwieni w pustym stanie nie ma i być nie może — patrz
    # `test_czerwony_przycisk_istnieje_tylko_w_oknie_potwierdzenia`.
    assert pierwszy.property("rola") != "nieodwracalny"


# --------------------------------------------------------------------
# Zasłona zajętości
# --------------------------------------------------------------------


def test_zaslona_zakrywa_calego_rodzica_takze_po_zmianie_rozmiaru(qtbot):
    """MUTACJA: usuń `installEventFilter` z `__init__` — zasłona zostaje
    przy starym rozmiarze i po powiększeniu okna odsłania kontrolki,
    które miała zablokować.

    Rodzic jest tu POKAZANY, a nie tylko skonstruowany, i to nie jest
    kosmetyka testu: Qt dostarcza `QResizeEvent` widżetowi ZREALIZOWANEMU,
    a `resize` na widżecie ukrytym tylko zapisuje geometrię. Pierwsza
    wersja tego testu nie pokazywała rodzica i przez to sprawdzała
    sytuację, która w programie nie zachodzi — zasłona jest widoczna
    wyłącznie wtedy, gdy widoczne jest okno pod nią. Geometrię przy
    samym odsłonięciu pokrywa asercja `pokaz` niżej.
    """
    rodzic = QWidget()
    rodzic.resize(400, 300)
    qtbot.addWidget(rodzic)
    rodzic.show()
    qtbot.waitExposed(rodzic)

    zaslona = powloka.NakladkaZajetosci(rodzic)
    assert not zaslona.isVisibleTo(rodzic)

    zaslona.pokaz("Wczytywanie danych…")
    assert zaslona.tekst() == "Wczytywanie danych…"
    assert zaslona.geometry() == rodzic.rect()

    rodzic.resize(900, 700)
    qtbot.waitUntil(lambda: zaslona.geometry() == rodzic.rect(), timeout=2000)

    zaslona.ukryj()
    assert not zaslona.isVisibleTo(rodzic)


def test_zaslona_nie_orzeka_o_stanie_danych(qtbot):
    """Zasłona przy zapisie i wysyłce nie może mówić, że dane nie zostały zmienione:
    wątek roboczy mógł już zatwierdzić zapis, a program tego nie wie (C089#1, C090#4)."""
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    zaslona = powloka.NakladkaZajetosci(rodzic)

    assert "nie zostały" not in powloka.ZASLONA_UWAGA
    assert powloka.ZASLONA_UWAGA == "Kontrolki są chwilowo zablokowane. Poczekaj na wynik."
    assert zaslona._uwaga.text() == powloka.ZASLONA_UWAGA


def test_zaslona_blokuje_przycisk_pod_soba_i_zdejmuje_blokade(qtbot):
    """Fokus zostaje na przycisku pod zasłoną, a spacja wysyłała zlecenie drugi raz.
    Przycisk ma być wyłączony, dopóki zasłona stoi, i wrócić po jej zdjęciu (C089#2, C090#3)."""
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    przycisk = QPushButton("Zapisz", rodzic)
    zaslona = powloka.NakladkaZajetosci(rodzic)
    assert przycisk.isEnabled()

    zaslona.pokaz("Zapisywanie…")
    assert not przycisk.isEnabled()

    zaslona.ukryj()
    assert przycisk.isEnabled()


# --------------------------------------------------------------------
# Pasek górny: budżet szerokości i forma prawna
# --------------------------------------------------------------------

# Twardy cel z `wytyczne interfejsu` („żaden tekst ani kontrolka nie
#: jest ucięta przy 1180 × 820"). Pasek górny jest jedynym elementem
#: powłoki, który potrafi ten cel złamać sam z siebie — nawigacja, stopka
#: i pasek środowiska mają wymiary stałe i drobne.
_MAKS_SZEROKOSC_OKNA = 1180


def test_selektor_roku_w_pasku_pokazuje_rok_startu_sprzed_2020(qtbot):
    """Firma od 2015 r.: pasek ma pokazać 2015, a nie przyciąć wartości do 2020.

    Wcześniej `setRange(2020, 2100)` przed `setValue(2015)` przycinało rok, więc
    pasek pokazywał 2020, a program liczył za 2015 (C090#1)."""
    naglowek = powloka.NaglowekAplikacji(
        "kowalski.example Jan Kowalski",
        (("1122003017", "NIP 1122003017 — kowalski.example Jan Kowalski"),),
        "test",
        2015,
    )
    qtbot.addWidget(naglowek)
    assert naglowek.wybor_roku.minimum() == 2015
    assert naglowek.wybor_roku.value() == 2015


def test_dolna_granica_roku_obejmuje_rok_startu_i_nie_schodzi_pod_2020():
    """2015 zostaje 2015 (firma sprzed 2020), a 2026 daje dolną granicę 2020."""
    assert dolna_granica_roku(2015) == 2015
    assert dolna_granica_roku(2026) == 2020


def test_dolna_granica_roku_bierze_rok_rozpoczecia_firmy():
    # Firma od 2018 r. z zapamiętanym 2026: zakres sięga 2018, a nie tylko do 2020, bo inaczej wybór roku z
    # dawnego okresu chowa lata przed 2020.
    assert dolna_granica_roku(2026, 2018) == 2018
    assert dolna_granica_roku(2015, 2018) == 2015
    assert dolna_granica_roku(2026, 2022) == 2020


def test_pasek_roku_pozwala_wybrac_rok_rozpoczecia_firmy(qtbot):
    naglowek = powloka.NaglowekAplikacji(
        "Firma testowa",
        (("1122003017", "NIP 1122003017 — Firma testowa"),),
        "test",
        2026,
        rok_rozpoczecia=2018,
    )
    qtbot.addWidget(naglowek)
    assert naglowek.wybor_roku.minimum() == 2018
    naglowek.wybor_roku.setValue(2018)
    assert naglowek.wybor_roku.value() == 2018


def _naglowek_testowy(nazwa: str = "kowalski.example Jan Kowalski"):
    return powloka.NaglowekAplikacji(
        nazwa,
        (("1122003017", f"NIP 1122003017 — {nazwa}"),),
        "test",
        2031,
    )


def test_pasek_gorny_miesci_sie_w_1180(qtbot, arkusz):
    """Zapadka na REGRESJĘ, która już raz się zdarzyła.

    Pomiar: pasek wymuszał `minimumSizeHint` okna na **1501 px**, bo trzy jego
    elementy podawały minimum równe swojej pełnej treści — marka 341 px,
    lista podmiotów 462 px, selektor roku 264 px. Skutkiem było ucinanie
    NIP-u na liście podmiotów przy oknie 1180 px, czyli objaw daleko od
    przyczyny.

    Ten test mierzy przyczynę. MUTACJA: podnieś
    `styl.SZEROKOSC_SELEKTORA_PODMIOTU` z powrotem do 368 — test spada.
    """
    naglowek = _naglowek_testowy()
    qtbot.addWidget(naglowek)
    # Forma prawna WIDOCZNA — tak stoi pasek w programie od chwili, gdy
    # `OknoGlowne` woła `ustaw_forme_prawna`. Mierzenie paska ze schowaną
    # pigułką mierzyłoby okno, którego użytkownik nie zobaczy.
    naglowek.ustaw_forme_prawna("sp_zoo")

    minimum = naglowek.minimumSizeHint().width()
    assert minimum <= _MAKS_SZEROKOSC_OKNA, (
        f"pasek górny wymusza okno szerokie na {minimum} px, a cel to "
        f"{_MAKS_SZEROKOSC_OKNA} px — coś w pasku podaje minimum równe "
        "swojej pełnej treści zamiast sensownego minimum"
    )


def test_dluzsza_nazwa_firmy_nie_rozpycha_paska(qtbot, arkusz):
    """Marka skraca się wielokropkiem, więc nazwa firmy — jedyna treść
    paska, której program nie zna z góry — nie ma prawa dyktować
    minimalnej szerokości okna.

    Nazwa wchodzi do paska DWOMA drogami — jako marka i jako ogon
    etykiety na liście podmiotów („NIP … — nazwa") — więc test bierze
    nazwę patologicznie długą: zapadka ma trzymać obie drogi naraz, a
    nie tylko tę, którą akurat naprawiano.

    MUTACJA: zamień `EtykietaElidowana` na zwykły `QLabel` w
    `NaglowekAplikacji` — test spada, bo minimum urośnie z nazwą.
    """
    krotka = _naglowek_testowy("AB")
    qtbot.addWidget(krotka)
    dluga = _naglowek_testowy("Przedsiębiorstwo Wielobranżowe " * 4)
    qtbot.addWidget(dluga)

    assert dluga.minimumSizeHint().width() == krotka.minimumSizeHint().width()
    assert dluga.minimumSizeHint().width() <= _MAKS_SZEROKOSC_OKNA


def test_dlugi_komunikat_statusu_nie_rozpycha_paska(qtbot, arkusz):
    """Minimalna szerokość okna nie ma prawa ZMIENIAĆ SIĘ w trakcie pracy.

    Plakietka statusu jest jedynym elementem paska, którego treść
    przychodzi z biegu programu (`OknoGlowne` wstawia tam „Przełączanie
    na podmiot 1122003017…"). Dopóki był to zwykły `QLabel`, podawał
    minimum równe swojej treści, więc okno dawało się zwęzić przed
    przełączeniem podmiotu i nie dawało w jego trakcie — usterka
    widoczna dopiero w ruchu, nie na zrzucie.

    MUTACJA: cofnij `StatusSynchronizacji` do `QLabel` — test spada.
    """
    naglowek = _naglowek_testowy()
    qtbot.addWidget(naglowek)
    naglowek.ustaw_forme_prawna("jdg")

    spoczynek = naglowek.minimumSizeHint().width()

    naglowek.status.pracuje("Przełączanie na podmiot 1122003017…")
    assert naglowek.minimumSizeHint().width() == spoczynek
    naglowek.status.blad(
        "Nie udało się połączyć z usługą — ponawiam próbę 3 z 5, "
        "dane lokalne pozostają nietknięte."
    )
    assert naglowek.minimumSizeHint().width() == spoczynek
    assert spoczynek <= _MAKS_SZEROKOSC_OKNA

    # Skracany jest WYGLĄD, nie informacja.
    assert naglowek.status.pelny_tekst().startswith("Nie udało się połączyć")
    assert naglowek.status.toolTip() == naglowek.status.pelny_tekst()


def test_lista_podmiotow_skraca_wielokropkiem_a_nie_obcina(qtbot, arkusz):
    """Ucięty napis BEZ wielokropka czyta się jak pełna treść.

    Zmierzone przy 1180 px: pozycja „NIP 1122003017 — kowalski.example
    Jan Kowalski" kończyła się w połowie słowa, równo z ramką —
    Qt nie skraca treści `QComboBox`, tylko ją przycina. Wielokropek jest
    jedynym znakiem mówiącym „to nie wszystko".

    Skracany jest WYGLĄD, nie dane: `itemText` zostaje w formacie
    „NIP X — Firma", którego pilnuje `test_gui_przelacznik_podmiotu`,
    a pełna treść stoi w podpowiedzi.

    MUTACJA: cofnij `WyborPodmiotu._lista` do zwykłego `QComboBox` —
    test spada na braku wielokropka.
    """
    nazwa = "kowalski.example Jan Kowalski"
    pelna_pozycja = f"NIP 1122003017 — {nazwa}"
    naglowek = _naglowek_testowy(nazwa)
    qtbot.addWidget(naglowek)
    naglowek.show()
    qtbot.waitExposed(naglowek)
    naglowek.resize(_MAKS_SZEROKOSC_OKNA, naglowek.height())

    lista = naglowek.wybor_podmiotu._lista

    # Dane NIETKNIĘTE — to jest warunek, pod którym wolno ruszać wygląd.
    assert lista.itemText(0) == pelna_pozycja
    assert lista.currentText() == pelna_pozycja
    assert lista.itemData(0) == "1122003017"
    assert lista.toolTip() == pelna_pozycja

    # A rysowany jest skrót — pytany jest o to PROGRAM, przez
    # `tekst_wyswietlany`, a nie liczona druga raz ta sama metryka.
    from PySide6.QtGui import QFontMetrics

    metryka = QFontMetrics(lista.font())
    assert metryka.horizontalAdvance(pelna_pozycja) > lista.width(), (
        "test przestał mierzyć ciasnotę — pozycja mieści się w kontrolce, "
        "więc nie ma czego skracać i asercje niżej nic nie sprawdzają"
    )

    rysowany = lista.tekst_wyswietlany()
    assert rysowany != pelna_pozycja, (
        "lista podmiotów rysuje pełną pozycję w kontrolce, w której się "
        "ona nie mieści — czyli obcina ją na krawędzi bez znaku"
    )
    assert "…" in rysowany
    assert rysowany.startswith("NIP 1122003017"), (
        "skracanie zjadło identyfikator — ucinać wolno ogon nazwy, "
        "nigdy NIP (patrz styl.SZEROKOSC_SELEKTORA_PODMIOTU)"
    )


def test_forma_prawna_widoczna_w_pasku(qtbot):
    """Brama 6: „JDG i spółka pokazują właściwą nawigację i formę
    prawną". Wcześniej forma prawna nie była pokazana NIGDZIE, mimo
    że nawigacja już się po niej rozgałęziała."""
    naglowek = _naglowek_testowy()
    qtbot.addWidget(naglowek)

    # Bez ustawienia — pigułka schowana, bo program nie zgaduje formy.
    assert not naglowek.pigulka_formy.isVisibleTo(naglowek)

    naglowek.ustaw_forme_prawna("jdg")
    assert naglowek.pigulka_formy.isVisibleTo(naglowek)
    assert naglowek.pigulka_formy.tekst() == "JDG"

    naglowek.ustaw_forme_prawna("sp_zoo")
    assert naglowek.pigulka_formy.tekst() == "sp. z o.o."

    # Nieznana forma pokazuje się SUROWA, a nie chowa: config z formą,
    # której program nie zna, jest rzeczą do zobaczenia.
    naglowek.ustaw_forme_prawna("fundacja")
    assert naglowek.pigulka_formy.isVisibleTo(naglowek)
    assert naglowek.pigulka_formy.tekst() == "fundacja"

    naglowek.ustaw_forme_prawna("")
    assert not naglowek.pigulka_formy.isVisibleTo(naglowek)


def test_etykiety_form_prawnych_pokrywaja_wszystkie_formy_z_domeny():
    """`core.config.FORMY_PRAWNE` jest źródłem prawdy o tym, jakie formy
    istnieją. Dopisanie tam trzeciej bez etykiety tutaj dałoby w pasku
    surowy klucz (`"sp_ka"`), a nie nazwę dla człowieka.

    MUTACJA: dopisz do `FORMY_PRAWNE` `"sa"` — test spada."""
    from eliczydlo.core.config import FORMY_PRAWNE

    brakujace = [f for f in FORMY_PRAWNE if f not in powloka.ETYKIETY_FORM_PRAWNYCH]
    assert not brakujace, (
        f"formy prawne bez etykiety w powloka.ETYKIETY_FORM_PRAWNYCH: {brakujace}"
    )


def test_etykieta_elidowana_skraca_i_zachowuje_pelny_tekst(qtbot):
    pelny = "kowalski.example Jan Kowalski"
    etykieta = powloka.EtykietaElidowana(pelny, 60)
    qtbot.addWidget(etykieta)
    # `show` przed pomiarem, i to nie jest ozdoba testu.
    #
    # Samo `resize` na widżecie NIGDY nie pokazanym zmienia geometrię,
    # ale nie dostarcza `QResizeEvent` — zmierzone: `contentsRect` ma
    # już 60 px, a napis stoi nieskrócony. Skracanie dzieje się w
    # `resizeEvent`, więc bez pokazania test sprawdzałby ścieżkę, którą
    # program nigdy nie idzie. Ta sama własność Qt wywróciła wcześniej
    # test `NakladkaZajetosci`.
    etykieta.resize(60, 20)
    etykieta.show()
    qtbot.waitExposed(etykieta)
    qtbot.waitUntil(lambda: etykieta.text() != pelny)

    assert etykieta.pelny_tekst() == pelny
    # Informacja NIE ginie — całość zostaje w podpowiedzi i w nazwie
    # dostępnościowej, skracane są wyłącznie piksele.
    assert etykieta.toolTip() == pelny
    assert etykieta.accessibleName() == pelny
    assert etykieta.minimumSizeHint().width() == 60
    assert etykieta.text() != pelny, "napis się nie skrócił mimo ciasnoty"
    assert "…" in etykieta.text() or "..." in etykieta.text()


def test_znak_aplikacji_rysowany_kodem_i_zapamietany(qapp):
    """Kafelek znaku jest rysowany, nie skalowany z bitmapy 1254 × 1254
    (uzasadnienie w `zasoby.znak_aplikacji`). Sprawdzane jest to, co
    widać: rozmiar LOGICZNY zgodny z tokenem, niezależnie od skalowania
    ekranu, i ta sama piksmapa przy drugim wywołaniu."""
    znak = zasoby.znak_aplikacji()
    assert not znak.isNull()
    assert round(znak.width() / znak.devicePixelRatio()) == styl.SREDNICA_ZNAKU
    assert zasoby.znak_aplikacji().cacheKey() == znak.cacheKey()
    # Bitmapa źródłowa dalej leży w pakiecie — jako ikona okna i źródło,
    # nie jako to, co pasek górny pokazuje.
    assert zasoby.sciezka(zasoby.ZNAK_APLIKACJI).is_file()


# --------------------------------------------------------------------
# Tabela
# --------------------------------------------------------------------


def test_tabela_dostaje_wysokosc_wiersza_z_tokenow_i_nie_pozwala_edytowac(qtbot):
    """Wysokość wiersza z `TOKENS.json` (`table_row_height`), a brak
    edycji w miejscu: księga jest zapisem dopisywalnym,
    więc widok nie ma prawa oferować afordancji, której prawo nie
    dopuszcza."""
    from PySide6.QtWidgets import QAbstractItemView

    widok = QTableView()
    qtbot.addWidget(widok)
    powloka.zastosuj_wyglad_tabeli(widok)

    assert widok.verticalHeader().defaultSectionSize() == styl.WYSOKOSC_WIERSZA_TABELI
    assert widok.horizontalHeader().height() == styl.WYSOKOSC_NAGLOWKA_TABELI
    assert widok.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
    # Nagłówek skracany na KOŃCU i wyrównany do lewej.
    #
    # Domyślny `QHeaderView` ma `ElideNone` i wyrównanie do środka, więc
    # etykieta szersza od kolumny była przycinana SYMETRYCZNIE — ze
    # zrzutów: „Obowiązuje od" -> „bowiązuje o", „Biała lista
    # VAT" -> „iała lista VAT". Nagłówek tracił pierwszą literę, czyli tę,
    # po której kolumnę się rozpoznaje.
    #
    # MUTACJA: usuń `setTextElideMode` z `zastosuj_wyglad_tabeli` — test
    # spada, bo `ElideNone` wraca jako domyślny.
    assert widok.horizontalHeader().textElideMode() == Qt.TextElideMode.ElideRight
    assert widok.horizontalHeader().defaultAlignment() & Qt.AlignmentFlag.AlignLeft
    assert (
        widok.selectionBehavior() == QAbstractItemView.SelectionBehavior.SelectRows
    )
    assert not widok.showGrid()
# --------------------------------------------------------------------
# Wspólne komponenty
# --------------------------------------------------------------------


def test_naglowek_ekranu_bierze_stopien_z_tokenow_a_nie_z_h2(qtbot):
    """Tytul ekranu ma role, nie znaczniki HTML.

    Wcześniej kazdy z 32 ekranow budowal tytul jako
    `QLabel("<h2>...</h2>")`, wiec jego stopien pisma bral sie z regul Qt
    dla HTML, a nie z `ROZMIAR_TYTUL`. Zmiana tokenu nie ruszala tytulow
    ani o piksel — byly jedynym napisem w programie poza systemem stylu.

    MUTACJA: usun `setProperty("rola", ...)` z `naglowek_ekranu` — test
    spada, bo arkusz nie ma sie o co zaczepic.
    """
    etykieta = powloka.naglowek_ekranu("Centrum systemu — Backup")
    qtbot.addWidget(etykieta)

    assert etykieta.property("rola") == "tytul-ekranu"
    assert etykieta.text() == "Centrum systemu — Backup"


def test_naglowek_ekranu_nie_interpretuje_znacznikow(qtbot):
    """Tytul jest tekstem ZWYKLYM, i to jest zabezpieczenie, nie detal.

    `QLabel` domyslnie zgaduje format po zawartosci (`Qt.AutoText`), wiec
    nazwa kontrahenta z ostrym nawiasem — a takie sie zdarzaja — zostalaby
    wzieta za tag i zniknela z ekranu razem z nim.
    """
    tytul = "Kontrahent <SPAM> sp. z o.o."
    etykieta = powloka.naglowek_ekranu(tytul)
    qtbot.addWidget(etykieta)

    assert etykieta.textFormat() == Qt.TextFormat.PlainText
    assert etykieta.text() == tytul


def test_podtytul_ekranu_ma_wlasna_role_i_zawija(qtbot):
    """Para do `naglowek_ekranu`. Ekrany nosily te zdania od dawna
    („Remanenty — spisy z natury…"), ale w etykietach BEZ roli, wiec ich
    wyglad zalezal od tego, co odziedziczyly.

    Rola `podtytul-ekranu` wygladala na „martwa" w arkuszu, ale
    uzywa jej kod — martwa jest tylko w arkuszu.

    MUTACJA: usun `setProperty` z `podtytul_ekranu` — test spada.
    """
    podtytul = powloka.podtytul_ekranu(
        "Remanenty — spisy z natury na otwarcie i zamkniecie roku"
    )
    qtbot.addWidget(podtytul)

    assert podtytul.property("rola") == "podtytul-ekranu"
    assert podtytul.textFormat() == Qt.TextFormat.PlainText
    # Tytul jest nazwa i ma sie zmiescic w linii; podtytul jest zdaniem i
    # wolno mu splynac do drugiej, zamiast wypychac okno wszerz.
    assert podtytul.wordWrap()


def test_role_naglowka_i_podtytulu_istnieja_w_arkuszu():
    """Zapadka na UMOWE MIEDZY PLIKAMI: helper nadaje role, ktorej arkusz
    moze nie znac, i wtedy napis wyglada jak zwykly tekst — bez zadnego
    bledu. Dokladnie tak bylo by z `podtytul-ekranu`, gdyby usunac ja
    jako „role bez ustawienia w kodzie".

    MUTACJA: usun regule `QLabel[rola="podtytul-ekranu"]` ze `styl.qss` —
    test spada."""
    arkusz = (_KATALOG_GUI / "styl.qss").read_text(encoding="utf-8")
    for rola in ("tytul-ekranu", "podtytul-ekranu"):
        assert f'QLabel[rola="{rola}"]' in arkusz, (
            f"`powloka` nadaje role {rola!r}, ale `styl.qss` jej nie zna — "
            "napis dostanie wyglad domyslny, bez sladu bledu"
        )


def test_kafelek_liczby_startuje_od_nie_wiadomo_a_nie_od_zera(qtbot):
    """Zero jest TWIERDZENIEM („sprawdzono, nie ma ani jednego"), a przed
    pierwszym odczytem program nie ma prawa go postawic. Ta sama regula,
    co przy `STAN_NIEZNANY` w tabelach.

    MUTACJA: zamien `NAPIS_NIEZNANY` na `"0"` w `ustaw_nieznana` — test
    spada.
    """
    kafelek = powloka.KafelekLiczby("Do zaplaty", "kartoteki", styl.TEKST_DRUGORZEDNY)
    qtbot.addWidget(kafelek)

    assert kafelek.tekst() == powloka.NAPIS_NIEZNANY
    assert kafelek.tekst() != "0"

    kafelek.ustaw("7")
    assert kafelek.tekst() == "7"

    # Powrot do niewiedzy musi byc mozliwy: po nieudanym odswiezeniu
    # kafelek ma przestac twierdzic, ze wie.
    kafelek.ustaw_nieznana()
    assert kafelek.tekst() == powloka.NAPIS_NIEZNANY


def test_pusty_stan_wystawia_opis_obok_naglowka(qtbot):
    """`opis` odsloniete w zadaniu — ewidencje sprawdzaja u siebie,
    ze pusta ewidencja tlumaczy sie wlasciwym zdaniem, a dotad jedyna
    droga do tego napisu bylo prywatne `_opis`."""
    stan = powloka.PustyStan()
    qtbot.addWidget(stan)
    stan.ustaw(
        powloka.STAN_INFORMACJA,
        "pusty-dokumenty",
        naglowek="Brak dokumentow",
        opis="Wczytaj pierwsza fakture, zeby zaczac miesiac.",
    )

    assert stan.naglowek() == "Brak dokumentow"
    assert stan.opis() == "Wczytaj pierwsza fakture, zeby zaczac miesiac."


def test_okno_potwierdzenia_ginie_z_zamknieciem_a_nie_z_rodzicem(qtbot):
    """ bez `WA_DeleteOnClose` kazde potwierdzenie zostawalo dzieckiem
    okna glownego do konca zycia programu — a to okno wychodzi przy kazdym
    zamknieciu miesiaca, zamknieciu roku i wysylce do KSeF.

    MUTACJA: usun `setAttribute(WA_DeleteOnClose)` z `OknoPotwierdzenia`
    — test spada.
    """
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    okno = dialogi.OknoPotwierdzenia(rodzic, "Zamknac miesiac?")

    assert okno.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

    przed = len(rodzic.findChildren(dialogi.OknoPotwierdzenia))
    assert przed == 1, "okno nie jest dzieckiem rodzica — test nic nie mierzy"

    okno.close()
    # `deleteLater` dochodzi dopiero przy przetwarzaniu zdarzen.
    qtbot.waitUntil(
        lambda: len(rodzic.findChildren(dialogi.OknoPotwierdzenia)) == 0,
        timeout=2000,
    )
