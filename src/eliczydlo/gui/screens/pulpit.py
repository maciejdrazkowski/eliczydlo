"""Ekran Pulpit: stan księgi,
najbliższe terminy ustawowe, miesiące bez wpisów, blokady po stronie
użytkownika. Wszystkie cztery pochodzą z JEDNEGO wywołania
`uslugi.pulpit.dane_pulpitu` (`DanePulpitu`) — ten widget tylko
układa gotowe napisy w widocznych sekcjach, nic nie liczy.

## Dziewięć stanów na tym ekranie

To jest ekran o najwyższej stawce w programie za pomylenie „nic do
zrobienia" z „nie wiadomo, bo się nie policzyło" — właściciel patrzy
tu PIERWSZY, żeby zdecydować, czy jest praca do zrobienia. Zero na tym
ekranie jest twierdzeniem, nie brakiem danych.

**Stan 6 (usługa zewnętrzna niedostępna) NIE DOTYCZY tego ekranu — to
sprawdzone, nie założone.** `uslugi.pulpit.dane_pulpitu` czyta
wyłącznie lokalną bazę i `config.toml`; nie woła KSeF, e-US ani białej
listy. Ostrzeżenie o milczącym automacie (`_etykieta_automat`) TEŻ nie
pyta systemu na żywo — `harmonogram.ostrzezenie_dla_pulpitu` czyta
`dziennik_zdarzen`, nie odpytuje `schtasks` (patrz docstring tamtej
funkcji: odpytanie systemu kosztowałoby uruchomienie procesu przy
każdym wejściu na ekran). Ten tekst już rozróżnia „zadanie w
Harmonogramie istnieje" od „ostatni pull się udał" (`StanAutomatu` w
`uslugi/harmonogram.py`) — `pokaz_dane` przepisuje go bez skracania,
więc to rozróżnienie NIE ginie na tym ekranie.

**Stan 1 (Ładowanie) i stan 5 (Błąd odczytu).** Bez nich świeżo
zbudowany `EkranPulpit` startowałby z pustymi etykietami
i pustymi listami, a błąd zlecenia (`OknoGlowne._blad`) w ogóle nie
dotykałby tego widgetu — więc "jeszcze się ładuje", "nie udało się
policzyć" i "sprawdzone, zero zaległości" wyglądałyby identycznie: pusto.
`__init__` ustawia więc jawne „Ładowanie…", a `pokaz_blad` (wołane z
`OknoGlowne._blad`) ustawia jawne „NIE WIADOMO" odróżnialne od zdań
„Brak …" pisanych przez `pokaz_dane` dla stanu 3 (pusty pierwotny).

## Układ — czego tu świadomie nie ma

Ekran ma pasek procesu rozliczenia,
karty zamiast gołych list, kafelki podsumowania i stopkę z metryczką
danych — i ani jednej liczby, której nie zwraca
`dane_pulpitu`. Trzy elementy zostały więc świadomie
pominięte albo zbudowane inaczej, niż podpowiada odruch:

1. **Stany siedmiu kroków procesu.** Krok mógłby mieć stan
   „Zakończono"/„Wymaga uwagi"/„Oczekuje"/„Zablokowane", ale
   `DanePulpitu` NIE zawiera stanu żadnego kroku — sprawdzone w
   `uslugi/pulpit.py`: pole po polu są tam remanent, miesiące księgi,
   terminy, luki, blokady i ostrzeżenie o automacie, i nic poza tym.
   Pasek kroków jest więc zbudowany jako NAWIGACJA (siedem kroków to
   dokładnie siedem istniejących ekranów, każdy klikalny), a stan
   każdego z nich stoi na `STAN_NIEZNANY` z napisem „NIE WIADOMO".
   Wpisanie tam „Oczekuje" byłoby twierdzeniem, że sprawdzono i nic nie
   zastano — czyli dokładnie tą pomyłką, przed którą broni się reszta
   tego pliku. Żeby te stany dało się pokazać naprawdę, policzyć je musi
   `uslugi.pulpit`.
2. **Tabela „Zobowiązania i deklaracje" z kolumnami Kwota, Status
   złożenia i Status płatności.** `terminarz.model.Termin` ma trzy pola:
   `data`, `opis`, `data_ustawowa`. Kwoty ani statusu nie ma tam skąd
   wziąć, więc karta pokazuje to, co program wie — datę i opis — a nie
   trzy puste kolumny udające, że wie więcej.
3. **Kafelki „% planu" z paskiem postępu.** Program nie ma pojęcia
   „plan"; nigdzie w konfiguracji ani w bazie nie ma planowanego
   przychodu, więc procent byłby dzieleniem przez liczbę, której nie ma.
   Kafelki pokazują cztery wielkości, które `dane_pulpitu` realnie
   zwraca, a pasek postępu został tam, gdzie ma pokrycie: przy
   kompletności wpisów miesięcznych (ile miesięcy roku ma wpisy).

## Skąd biorą się kwoty na kafelkach — i dlaczego NIE są sumą roku

Kafelki z kwotami rocznymi (Przychody, Koszty) jako suma pól
`przychod`/`koszty` po miesiącach nie przeszłyby
`test_architektura.py::test_regula_3_gui_nie_importuje_decimal_ani_stawek_podatkowych`.
Reguła 3 architektury mówi wprost: `gui/**` nie importuje `decimal`, bo GUI
podaje i odbiera gotowe struktury, a nie liczy samo. Suma dziesięciu
`Decimal`-i jest liczeniem — nawet jeśli składniki są już policzone, to
wynik jest NOWĄ wielkością, której nie ma w `DanePulpitu` i za którą nie
odpowiada żadna funkcja domenowa.

Kafelki pokazują więc wyłącznie wartości, które w danych stoją gotowe:
przychód i koszty OSTATNIEGO miesiąca z wpisami (jedno pole struktury,
sformatowane przez `core.kwoty.formatuj_kwote`, bez działania
arytmetycznego) oraz dwie liczności. Kwota roczna pojawi się na tym
ekranie wtedy, gdy policzy ją `uslugi.pulpit` — i wtedy będzie jedną
liczbą pochodzącą z domeny, a nie sumą złożoną w widoku.

Z tego samego powodu nie ma tu kafelka „Dochód" ani „Do zapłaty":
dochód podatkowy nie jest różnicą przychodów i kosztów (wchodzi
remanent, wchodzą korekty), a kwot do zapłaty ten ekran nie zna."""

from __future__ import annotations

from datetime import UTC, datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import ikony, styl
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    STAN_NIEZNANY,
    WYGLAD_KROKU,
    Karta,
    ListaKarty,
    PigulkaStanu,
    PustyStan,
    naglowek_ekranu,
    separator,
)
from eliczydlo.gui.stan_kopii import StanKopii, opis_zrodla
from eliczydlo.bledy import nazwa_bledu
from eliczydlo.uslugi.pulpit import (
    NAPIS_KOMPLETNOSCI_NIE_LICZONEJ,
    NAPIS_LUK_NIE_LICZONYCH,
    DanePulpitu,
)

#: Wartość `DanePulpitu.rodzaj_ksiegi` dla podmiotów prowadzących pełne
#: księgi rachunkowe. Literał lokalny, nie import z
#: `gui.okno_glowne.KSIEGI_HANDLOWE` — `okno_glowne` importuje
#: `EkranPulpit` z TEGO pliku, więc import w drugą stronę zamknąłby cykl.
_KSIEGI_HANDLOWE = "ksiegi_handlowe"

#: Siedem kroków rozliczenia miesiąca — i zarazem siedem
#: EKRANÓW, które program już ma. To nie jest zbieg okoliczności ani
#: dobrany przykład: `okno_glowne._GRUPY` ma dokładnie te klucze, a
#: `OknoGlowne` wiąże je z paskiem bocznym, więc kliknięcie kroku
#: przełącza na ten ekran. Krok, dla którego nie byłoby ekranu, nie
#: miałby tu czego robić.
#:
#: `(numer, klucz ekranu, etykieta, nazwa ikony)`.
KROKI: tuple[tuple[int, str, str, str], ...] = (
    (1, "dokumenty", "Dokumenty", "dokumenty"),
    (2, "bank", "Bank", "bank"),
    (3, "kontrola", "Kontrola", "kontrola"),
    (4, "wyliczenia", "Wyliczenia", "wyliczenia"),
    (5, "wysylki", "Wysyłki", "wysylki"),
    (6, "platnosci", "Płatności", "platnosci"),
    # Krok 7 ma własny ekran; zakładka `Księgowość > Zamknięcia`
    # jest katalogiem historii zamknięć całego roku, nie bramą jednego
    # miesiąca.
    (7, "zamkniecie_krok7", "Zamknięcie", "zamkniecie"),
)


class KrokProcesu(QWidget):
    """Jedna kolumna paska procesu: numer w kółku, ikona w kółku,
    etykieta, stan.

    Klikalny — patrz `KROKI`. Kursor łapki i sygnał `klikniety` są
    jedyną obietnicą, jaką ten widget składa; czy przełączenie ekranu
    faktycznie nastąpi, rozstrzyga `OknoGlowne`."""

    #: (klucz ekranu) — użytkownik kliknął ten krok.
    klikniety = Signal(str)

    def __init__(
        self,
        numer: int,
        klucz: str,
        etykieta: str,
        nazwa_ikony: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._klucz = klucz
        self._nazwa_ikony = nazwa_ikony
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"Przejdź do ekranu: {etykieta}")

        self._numer = QLabel(str(numer))
        self._numer.setProperty("rola", "wezel-kroku")
        self._numer.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._ikona = QLabel()
        self._ikona.setProperty("rola", "wezel-ikony")
        self._ikona.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._etykieta = QLabel(etykieta)
        self._etykieta.setProperty("rola", "etykieta-kroku")
        self._etykieta.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._stan = QLabel()
        self._stan.setProperty("rola", "status-kroku")
        self._stan.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._stan.setWordWrap(True)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(styl.ODSTEP_XS, 0, styl.ODSTEP_XS, 0)
        uklad.setSpacing(styl.ODSTEP_S)
        for widget in (self._numer, self._ikona, self._etykieta, self._stan):
            uklad.addWidget(widget, 0, Qt.AlignmentFlag.AlignHCenter)

        self.ustaw_stan(STAN_NIEZNANY)

    def ustaw_stan(self, stan: str) -> None:
        _, kolor, napis = WYGLAD_KROKU[stan]
        for widget in (self._numer, self._ikona, self._stan):
            widget.setProperty("stan", stan)
            styl_widgetu = widget.style()
            styl_widgetu.unpolish(widget)
            styl_widgetu.polish(widget)
        # Ikona jest bitmapą, więc arkusz jej nie przemaluje — kolor
        # trzeba wstawić przy renderowaniu (patrz `gui/ikony.py`).
        self._ikona.setPixmap(ikony.piktogram(self._nazwa_ikony, kolor, styl.ODSTEP_XL))
        self._stan.setText(napis)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (nazwa z Qt)
        if event.button() == Qt.MouseButton.LeftButton:
            self.klikniety.emit(self._klucz)
        super().mouseReleaseEvent(event)


class KafelekPodsumowania(Karta):
    """Kafelek KPI: ikona, etykieta, wielka liczba, opcjonalny
    pasek postępu i podpis.

    Liczba, której program NIE ZNA, jest pisana jako „NIE WIADOMO"
    mniejszym stopniem i kolorem drugorzędnym (reguła
    `QLabel[rola="kwota"][stan="nieznany"]` w arkuszu), a nie jako
    „0,00 zł" — bo zero jest twierdzeniem, a brak wiedzy nim nie jest.
    To ta sama zasada, na której stoi cały ten ekran."""

    def __init__(
        self,
        etykieta: str,
        nazwa_ikony: str,
        kolor_ikony: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent=parent)
        self.uklad.setContentsMargins(
            styl.ODSTEP_L, styl.ODSTEP_M, styl.ODSTEP_L, styl.ODSTEP_M
        )
        self.uklad.setSpacing(styl.ODSTEP_XS)

        ikona = QLabel()
        ikona.setPixmap(ikony.piktogram(nazwa_ikony, kolor_ikony, styl.ODSTEP_XL))
        nazwa = QLabel(etykieta)
        # Osobna rola od `naglowek-karty`: nagłówek karty jest tytułem
        # sekcji i ma stopień nagłówka, etykieta kafelka jest podpisem
        # NAD liczbą i musi być od tej liczby wyraźnie mniejsza — inaczej
        # dwa napisy konkurują i żaden nie wygrywa.
        nazwa.setProperty("rola", "etykieta-kafelka")
        nazwa.setWordWrap(True)

        gora = QHBoxLayout()
        gora.setSpacing(styl.ODSTEP_S)
        gora.addWidget(ikona)
        gora.addWidget(nazwa, 1)

        self._wartosc = QLabel()
        self._wartosc.setProperty("rola", "kwota")

        self._pasek = QProgressBar()
        self._pasek.setProperty("rola", "postep")
        self._pasek.setTextVisible(False)
        self._pasek.setVisible(False)

        self._podpis = QLabel()
        self._podpis.setProperty("rola", "podpis")
        self._podpis.setWordWrap(True)

        self.uklad.addLayout(gora)
        self.uklad.addWidget(self._wartosc)
        self.uklad.addWidget(self._pasek)
        self.uklad.addWidget(self._podpis)

        self.ustaw_nieznana()

    def ustaw(self, wartosc: str, podpis: str = "") -> None:
        self._wartosc.setProperty("stan", "znany")
        self._wartosc.setText(wartosc)
        self._podpis.setText(podpis)
        self._przemaluj()

    def ustaw_nieznana(self, podpis: str = "") -> None:
        self._wartosc.setProperty("stan", STAN_NIEZNANY)
        self._wartosc.setText("NIE WIADOMO")
        self._podpis.setText(podpis)
        self._pasek.setVisible(False)
        self._przemaluj()

    def ustaw_postep(self, wykonane: int, wszystkie: int, stan: str) -> None:
        """Pasek postępu pokazuje się WYŁĄCZNIE tam, gdzie licznik i
        mianownik są realnymi liczbami z danych — patrz docstring modułu,
        punkt o kafelkach „% planu"."""
        if wszystkie <= 0:
            self._pasek.setVisible(False)
            return
        self._pasek.setRange(0, wszystkie)
        self._pasek.setValue(wykonane)
        self._pasek.setProperty("stan", stan)
        self._pasek.setVisible(True)
        styl_paska = self._pasek.style()
        styl_paska.unpolish(self._pasek)
        styl_paska.polish(self._pasek)

    def _przemaluj(self) -> None:
        styl_widgetu = self._wartosc.style()
        styl_widgetu.unpolish(self._wartosc)
        styl_widgetu.polish(self._wartosc)


class EkranPulpit(QWidget):
    #: Stan 1: tekst widoczny między
    #: skonstruowaniem widgetu a pierwszą odpowiedzią z wątku roboczego —
    #: zastępuje domyślną pustkę `QLabel`/`QListWidget`, która przed
    #: tą zmianą wyglądała identycznie jak stan 3 (sprawdzone: pusto).
    _TEKST_LADOWANIA = "Ładowanie…"

    #: Powyżej tylu pikseli lista dostaje własny pasek przewijania
    #: zamiast rosnąć dalej — patrz `powloka.ListaKarty`. Dwanaście miesięcy
    #: księgi mieści się pod tym progiem, więc najczęstszy przypadek jest
    #: widoczny w całości bez przewijania.
    _MAKS_WYSOKOSC_LISTY = 360

    #: (klucz ekranu) — kliknięto krok w pasku procesu. `OknoGlowne`
    #: zamienia klucz na pozycję nawigacji; ten ekran nie wie, jaki numer
    #: ma który ekran, i wiedzieć nie musi.
    krok_wybrany = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        #: Stan kopii z serwera w oknie zdalnym (`ustaw_stan_kopii`); `None`
        #: to okno na lokalnej bazie. Stopka mówi wtedy o kopii z serwera,
        #: tym samym stanem co pasek kopii nad ekranem.
        self._stan_kopii: StanKopii | None = None
        #: Rok ostatnich pokazanych danych; `None` przed pierwszymi danymi.
        self._rok_stopki: int | None = None
        #: Po błędzie odczytu stopka mówi o błędzie, nie o źródle danych, i
        #: zmiana stanu kopii jej nie nadpisuje.
        self._blad_stopki = False

        # `naglowek_ekranu` (rola `tytul-ekranu`) zamiast
        # gołego `QLabel` + `<h2>` — stopień/grubość/kolor mają brać się
        # ze `styl.qss`, nie z domyślnej skali HTML Qt.
        self._naglowek_rok = naglowek_ekranu("Pulpit")
        self._naglowek_rok.setObjectName("pulpit_rok")

        self._etykieta_remanent = QLabel(f"Remanent początkowy: {self._TEKST_LADOWANIA}")
        self._etykieta_remanent.setWordWrap(True)

        # Ostrzeżenie o milczącym automacie stoi WYSOKO, nad stanem
        # księgi: brakująca faktura kosztowa nie pojawi się w żadnej
        # innej sekcji tego ekranu, bo z punktu widzenia księgi ona nie
        # istnieje.
        self._etykieta_automat = QLabel()
        self._etykieta_automat.setObjectName("pulpit_automat")
        self._etykieta_automat.setWordWrap(True)
        self._etykieta_automat.setVisible(False)

        self._lista_miesiecy = ListaKarty(self._MAKS_WYSOKOSC_LISTY)
        self._lista_miesiecy.setObjectName("pulpit_miesiace")
        self._lista_miesiecy.addItem(self._TEKST_LADOWANIA)

        self._lista_terminy = ListaKarty(self._MAKS_WYSOKOSC_LISTY)
        self._lista_terminy.setObjectName("pulpit_terminy")
        self._lista_terminy.addItem(self._TEKST_LADOWANIA)
        self._po_terminie = QLabel("")
        self._po_terminie.setObjectName("pulpit_po_terminie")
        self._uwaga_terminow = QLabel("")
        self._uwaga_terminow.setObjectName("pulpit_uwaga_terminow")

        # Zadanie: treść zależy od rodzaju księgi
        # (`pokaz_dane` przepisuje ją na "Miesiące bez dekretów" dla
        # ksiąg rachunkowych) — uchwyt, nie gołe wywołanie
        # `_podnaglowek` w `_karta_uwagi`, żeby dało się to zmienić po
        # fakcie, kiedy `DanePulpitu.rodzaj_ksiegi` jest już znane.
        self._naglowek_bez_wpisow = self._podnaglowek("Miesiące bez wpisów")

        self._lista_luki = ListaKarty(self._MAKS_WYSOKOSC_LISTY)
        self._lista_luki.setObjectName("pulpit_luki")
        self._lista_luki.addItem(self._TEKST_LADOWANIA)

        self._lista_blokady = ListaKarty(self._MAKS_WYSOKOSC_LISTY)
        self._lista_blokady.setObjectName("pulpit_blokady")
        self._lista_blokady.addItem(self._TEKST_LADOWANIA)

        self._kroki: dict[str, KrokProcesu] = {}
        self._kafelki: dict[str, KafelekPodsumowania] = {}

        self._zbuduj_uklad()

    # ------------------------------------------------------------------
    # Budowa układu
    # ------------------------------------------------------------------

    def _zbuduj_uklad(self) -> None:
        tresc = QWidget()
        kolumna = QVBoxLayout(tresc)
        kolumna.setContentsMargins(
            styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL
        )
        kolumna.setSpacing(styl.ODSTEP_L)

        kolumna.addWidget(self._etykieta_automat)
        kolumna.addWidget(self._karta_procesu())

        srodek = QHBoxLayout()
        srodek.setSpacing(styl.ODSTEP_L)
        srodek.addWidget(self._karta_terminow(), 2)
        srodek.addWidget(self._karta_uwagi(), 1)
        kolumna.addLayout(srodek)

        self._karta_stanu = self._karta_ksiegi()
        kolumna.addWidget(self._karta_stanu)
        kolumna.addLayout(self._rzad_kafelkow())
        kolumna.addStretch(1)

        # Cały Pulpit w obszarze przewijania: układ mieści się w oknie
        # o wysokości 1024 px, program musi działać także na 768 px. Bez
        # tego kafelki i stopka po prostu wypadałyby poza dolną krawędź.
        przewijanie = QScrollArea()
        przewijanie.setWidget(tresc)
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        # Stan 3 (pusta baza pierwotna) — zastępuje CAŁĄ treść jednym
        # wyjaśnieniem zamiast
        # siedmiu kart z samymi „Brak …”. `pokaz_dane` przełącza indeks
        # stosu WYŁĄCZNIE wtedy, gdy baza jest naprawdę pusta (bez
        # remanentu, bez ani jednego miesiąca, bez terminów) — karty pod
        # spodem są budowane i wypełniane jak dotąd, więc atrybuty czytane
        # przez testy (`_etykieta_remanent`, `_lista_*`, `_kafelki`, ...)
        # nie znikają, tylko chwilowo nie są na wierzchu.
        # Nagłówek KRÓTKI (styl `pusty-stan-naglowek` jest duży i
        # pogrubiony — myślany na jedno zdanie, nie na akapit), dłuższe
        # wyjaśnienie idzie do `opis` (mniejsza czcionka):
        # dwuzdaniowy tekst wciśnięty wprost w `naglowek` zawijałby
        # się na osiem linii pogrubionego tekstu — tak samo jak w
        # `faktury_zakup.py::_ustaw_siec_niedostepna`.
        self._pusty_stan = PustyStan(
            STAN_INFORMACJA,
            "pusty-dokumenty",
            "Pierwsze uruchomienie",
            "Brak danych na ekranie „Pulpit”.",
            "Program nie tworzy ich sam — zacznij od zaksięgowania "
            "pierwszego dokumentu w kroku 1.",
        )
        self._przycisk_pierwszy_krok = QPushButton("Przejdź do pierwszego kroku")
        self._przycisk_pierwszy_krok.clicked.connect(
            lambda: self.krok_wybrany.emit(KROKI[0][1])
        )
        self._pusty_stan.dodaj_przycisk(self._przycisk_pierwszy_krok, glowny=True)

        self._stos_tresci = QStackedWidget()
        self._stos_tresci.addWidget(przewijanie)
        self._stos_tresci.addWidget(self._pusty_stan)

        # Tytuł ekranu musi zostać
        # WIDOCZNY nawet w stanie 3 (pusta baza), nad ilustracją. Gdyby
        # `_naglowek_rok` siedział W `kolumna` (wewnątrz `tresc`, strony 0
        # `_stos_tresci`), znikałby razem z całą normalną treścią, gdy
        # `pokaz_dane` przełącza stos na stronę 1 (`_pusty_stan`). Owijka z
        # własnymi marginesami (ODSTEP_XL, bez dolnego — odstęp do
        # treści dają marginesy/`setSpacing` NIŻEJ) trzyma tytuł POZA
        # `_stos_tresci`, jako STAŁY nagłówek nad obiema stronami.
        naglowek_wrapper = QWidget()
        uklad_naglowka = QVBoxLayout(naglowek_wrapper)
        uklad_naglowka.setContentsMargins(
            styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL, 0
        )
        uklad_naglowka.addWidget(self._naglowek_rok)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.setSpacing(0)
        uklad.addWidget(naglowek_wrapper)
        uklad.addWidget(self._stos_tresci, 1)
        uklad.addWidget(self._stopka())

    def _karta_procesu(self) -> Karta:
        karta = Karta("Proces rozliczenia")

        pasek = QHBoxLayout()
        pasek.setSpacing(0)
        for indeks, (numer, klucz, etykieta, nazwa_ikony) in enumerate(KROKI):
            if indeks:
                lacznik = separator()
                lacznik.setProperty("rola", "lacznik")
                lacznik.setSizePolicy(
                    QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
                )
                pasek.addWidget(lacznik, 1)
            krok = KrokProcesu(numer, klucz, etykieta, nazwa_ikony)
            krok.klikniety.connect(self.krok_wybrany)
            self._kroki[klucz] = krok
            pasek.addWidget(krok, 0, Qt.AlignmentFlag.AlignTop)
        karta.uklad.addLayout(pasek)

        self._podpis_procesu = QLabel(
            "Stan poszczególnych kroków nie jest jeszcze liczony — dane pulpitu "
            "go nie zawierają. Kliknięcie kroku otwiera ekran, na którym ten "
            "stan widać."
        )
        self._podpis_procesu.setProperty("rola", "podpis")
        self._podpis_procesu.setWordWrap(True)
        karta.dodaj(self._podpis_procesu)
        return karta

    def _karta_terminow(self) -> Karta:
        karta = Karta("Zobowiązania i deklaracje")
        podpis = QLabel(
            "Najbliższe terminy ustawowe. Program nie zna na tym ekranie ani "
            "kwoty, ani statusu złożenia — pokazuje datę i opis."
        )
        podpis.setProperty("rola", "podpis")
        podpis.setWordWrap(True)
        karta.dodaj(podpis)
        karta.dodaj(self._lista_terminy)
        # JEDNA etykieta na `DanePulpitu.terminy_uwaga`:
        # zdanie o tym, dlaczego lista terminów jest niepełna. Powstaje w
        # usłudze (`uslugi.skrzynka.uwaga_terminow`) — okno go nie liczy
        # ani nie skleja, tylko pokazuje albo chowa. Bez tego Pulpit
        # spółki bez okresu obrotowego wyglądał jak „nic nie czeka".
        # `pigulka-tekst`/`wymaga-uwagi`: rola ISTNIEJĄCA w `styl.qss`
        # (kolor OSTRZEZENIE), a nie nowa nazwa, której arkusz nie zna —
        # taka byłaby etykietą bez stylu, czyli zdaniem niewidocznym
        # dokładnie tam, gdzie ma być widoczne.
        self._uwaga_terminow.setProperty("rola", "pigulka-tekst")
        self._uwaga_terminow.setProperty("stan", "wymaga-uwagi")
        self._uwaga_terminow.setWordWrap(True)
        self._uwaga_terminow.hide()
        karta.dodaj(self._uwaga_terminow)
        # „Po terminie”: tekst składa usługa
        # (`DanePulpitu.zaleglosci`), okno tylko pokazuje albo chowa.
        self._po_terminie.setProperty("rola", "pigulka-tekst")
        self._po_terminie.setProperty("stan", "wymaga-uwagi")
        self._po_terminie.setWordWrap(True)
        self._po_terminie.hide()
        karta.dodaj(self._po_terminie)
        # Wolne miejsce zbiera się NA DOLE karty, a nie rozpycha odstępy
        # między jej elementami. Bez tego `QVBoxLayout` rozdzielał nadmiar
        # po równo i tytuł karty odrywał się od swojej treści na kilkadziesiąt
        # pikseli — tym bardziej, im wyższa była karta obok.
        karta.uklad.addStretch(1)
        return karta

    def _karta_uwagi(self) -> Karta:
        karta = Karta("Wymaga uwagi")
        karta.dodaj(self._naglowek_bez_wpisow)
        karta.dodaj(self._lista_luki)
        karta.dodaj(separator())
        karta.dodaj(self._podnaglowek("Blokady po stronie użytkownika"))
        karta.dodaj(self._lista_blokady)
        karta.uklad.addStretch(1)
        return karta

    def _karta_ksiegi(self) -> Karta:
        karta = Karta("Stan księgi")
        karta.dodaj(self._etykieta_remanent)
        karta.dodaj(self._lista_miesiecy)
        karta.uklad.addStretch(1)
        return karta

    def _rzad_kafelkow(self) -> QGridLayout:
        siatka = QGridLayout()
        siatka.setSpacing(styl.ODSTEP_L)
        # Etykiety KRÓTKIE, uszczegółowienie idzie do podpisu pod liczbą.
        # Pierwsza wersja miała tu zdania w rodzaju „Przychód — ostatni
        # miesiąc z wpisami"; przy czterech kafelkach w rzędzie zawijały
        # się na trzy wiersze i kwota — czyli jedyny powód istnienia
        # kafelka — lądowała pod trzema linijkami drobnego druku.
        opisy = (
            ("przychody", "Przychód miesiąca", "wzrost", styl.SUKCES),
            ("koszty", "Koszty miesiąca", "spadek", styl.BLAD),
            ("miesiace", "Miesiące z wpisami", "kalendarz", styl.AKCENT),
            ("blokady", "Blokady", "ostrzezenie", styl.OSTRZEZENIE),
        )
        for kolumna, (klucz, etykieta, nazwa_ikony, kolor) in enumerate(opisy):
            kafelek = KafelekPodsumowania(etykieta, nazwa_ikony, kolor)
            self._kafelki[klucz] = kafelek
            siatka.addWidget(kafelek, 0, kolumna)
            siatka.setColumnStretch(kolumna, 1)
        return siatka

    def _stopka(self) -> QWidget:
        stopka = QWidget()
        stopka.setProperty("rola", "stopka")
        stopka.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        stopka.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        ikona = QLabel()
        ikona.setPixmap(ikony.piktogram("info", styl.TEKST_DRUGORZEDNY, 14))

        # Bez połączenia zdanie o kopii jest dłuższe niż stopka: zawija się, zamiast rozpychać okno.
        self._etykieta_zrodla = QLabel()
        self._etykieta_zrodla.setWordWrap(True)
        self._napisz_zrodlo()
        self._etykieta_zrodla.setProperty("rola", "podpis")

        self.pigulka_stopki = PigulkaStanu(STAN_NIEZNANY, "Dane niewczytane")

        uklad = QHBoxLayout(stopka)
        uklad.setContentsMargins(
            styl.ODSTEP_XL, styl.ODSTEP_S, styl.ODSTEP_XL, styl.ODSTEP_S
        )
        uklad.setSpacing(styl.ODSTEP_S)
        uklad.addWidget(ikona)
        uklad.addWidget(self._etykieta_zrodla, 1)
        uklad.addWidget(self.pigulka_stopki)
        return stopka

    @staticmethod
    def _podnaglowek(tekst: str) -> QLabel:
        etykieta = QLabel(tekst)
        etykieta.setProperty("rola", "naglowek-karty")
        return etykieta

    # ------------------------------------------------------------------
    # Dane
    # ------------------------------------------------------------------

    def pokaz_dane(self, dane: DanePulpitu) -> None:
        self._naglowek_rok.setText(f"Pulpit — rok {dane.rok}")

        # Karta „Stan księgi” (remanent i miesiące z przychodem i kosztem) to KPiR. Dla spółki byłaby fałszem,
        # więc się chowa; jej kompletność pokazuje kafelek „Miesiące z wpisami”.
        self._karta_stanu.setVisible(dane.rodzaj_ksiegi != _KSIEGI_HANDLOWE)

        if dane.automat_pobierania:
            self._etykieta_automat.setText(f"⚠ {dane.automat_pobierania}")
            self._etykieta_automat.setVisible(True)
        else:
            self._etykieta_automat.clear()
            self._etykieta_automat.setVisible(False)

        if dane.stan.remanent_istnieje:
            self._etykieta_remanent.setText("Remanent początkowy: TAK")
        else:
            self._etykieta_remanent.setText(
                "Remanent początkowy: BRAK — wymagany przed jakimkolwiek wpisem"
            )

        self._lista_miesiecy.clear()
        if not dane.stan.miesiace:
            self._lista_miesiecy.addItem("Brak wpisów KPIR w tym roku.")
        for m in dane.stan.miesiace:
            status = "ZAMKNIĘTY" if m.zamkniety else "otwarty"
            self._lista_miesiecy.addItem(
                f"{m.miesiac}: {status} — przychód {formatuj_kwote(m.przychod)} zł, "
                f"koszty {formatuj_kwote(m.koszty)} zł"
            )

        self._lista_terminy.clear()
        if not dane.terminy:
            self._lista_terminy.addItem("Brak terminów w najbliższym okresie.")
        for t in dane.terminy:
            self._lista_terminy.addItem(f"{t.data.isoformat()} — {t.opis}")

        self._uwaga_terminow.setText(dane.terminy_uwaga)
        self._uwaga_terminow.setVisible(bool(dane.terminy_uwaga))

        po_terminie = "\n".join(
            [
                z.zdanie
                for z in (dane.zaleglosci.pozycje if dane.zaleglosci is not None else ())
            ]
            + list(dane.zaleglosci_nie_ustalono)
        )
        self._po_terminie.setText(po_terminie)
        self._po_terminie.setVisible(bool(po_terminie))

        # dla ksiąg rachunkowych karta liczy
        # miesiące bez DEKRETU, nie bez "wpisu" — spółka `kpir_wpis` nie
        # ma i mieć nie powinna, więc dawny napis sugerowałby czytanie
        # z rejestru, którego dane pulpitu (`uslugi.pulpit`) świadomie
        # nie dotykają dla tego rodzaju księgi.
        if dane.ryczalt:
            naglowek = "Miesiące bez przychodu w ewidencji"
        elif dane.rodzaj_ksiegi == _KSIEGI_HANDLOWE:
            naglowek = "Miesiące bez dekretów"
        else:
            naglowek = "Miesiące bez wpisów"
        self._naglowek_bez_wpisow.setText(naglowek)

        self._lista_luki.clear()
        if not dane.miesiace_liczone:
            self._lista_luki.addItem(dane.powod_nieliczenia or NAPIS_LUK_NIE_LICZONYCH)
        elif not dane.miesiace_bez_wpisow:
            self._lista_luki.addItem("Brak luk do dziś.")
        for miesiac in dane.miesiace_bez_wpisow:
            self._lista_luki.addItem(miesiac)

        self._lista_blokady.clear()
        if not dane.blokady:
            self._lista_blokady.addItem("Brak blokad.")
        for opis in dane.blokady:
            self._lista_blokady.addItem(opis)

        self._pokaz_kafelki(dane)
        self._pokaz_stopke(dane)

        # Stan 3 rozstrzyga usługa na całej bazie. Pusty wybrany rok to za mało: zasłoniłby terminy i zaległości
        # działającej firmy na początku roku. Terminy tu nie wchodzą, bo z kalendarza ma je też świeża instalacja.
        self._stos_tresci.setCurrentIndex(1 if dane.nowy_podmiot else 0)

    def _pokaz_kwoty_kpir(self, dane: DanePulpitu) -> None:
        """Przychód i koszt ostatniego miesiąca z wpisami KPiR. Dla ksiąg handlowych nie ma ich wcale."""
        ostatni = dane.stan.miesiace[-1] if dane.stan.miesiace else None

        if ostatni is None:
            for klucz in ("przychody", "koszty"):
                self._kafelki[klucz].ustaw_nieznana(
                    "Księga nie ma w tym roku ani jednego wpisu."
                )
        else:
            self._kafelki["przychody"].ustaw(
                f"{formatuj_kwote(ostatni.przychod)} zł",
                f"Miesiąc {ostatni.miesiac}. Kwoty rocznej ten ekran nie zna — "
                "liczy ją ekran Podatki.",
            )
            self._kafelki["koszty"].ustaw(
                f"{formatuj_kwote(ostatni.koszty)} zł",
                f"Miesiąc {ostatni.miesiac}.",
            )

    def _pokaz_kafelki(self, dane: DanePulpitu) -> None:
        """Cztery wielkości, każda GOTOWA w `DanePulpitu` — ani jednego
        działania na kwotach, patrz docstring modułu, sekcja o kwotach.

        Kwoty to pojedyncze pola ostatniego miesiąca z wpisami, przepisane
        przez `formatuj_kwote`; liczby to długości krotek, a dla spółki liczby z usługi."""
        handlowe = dane.rodzaj_ksiegi == _KSIEGI_HANDLOWE
        # Przychód i koszt miesiąca to pola KPiR; spółka ich nie ma (`uslugi.pulpit._stan_ksiag`), więc kafelki się chowają.
        for klucz in ("przychody", "koszty"):
            self._kafelki[klucz].setVisible(not handlowe)
        if not handlowe:
            self._pokaz_kwoty_kpir(dane)

        bez_wpisow = len(dane.miesiace_bez_wpisow)
        if handlowe:
            # Kompletność spółki liczy usługa z dekretów; `stan.miesiace` dla spółki jest pusty.
            z_wpisami = dane.miesiace_z_dekretami
            wszystkie = dane.miesiace_w_zakresie
            brak, gotowy = "bez dekretu", "Każdy miesiąc do dziś ma dekret."
        elif dane.ryczalt:
            # Ryczałt nie ma KPiR: kompletność liczy usługa z ewidencji przychodów, nie z pustego stanu księgi.
            z_wpisami = dane.miesiace_z_dekretami
            wszystkie = dane.miesiace_w_zakresie
            brak, gotowy = "bez przychodu w ewidencji", "Każdy miesiąc do dziś ma przychód w ewidencji."
        else:
            z_wpisami = len(dane.stan.miesiace)
            wszystkie = z_wpisami + bez_wpisow
            brak, gotowy = "bez ani jednego wpisu", "Każdy miesiąc do dziś ma wpisy."
        kafelek_miesiecy = self._kafelki["miesiace"]
        if dane.miesiace_liczone and wszystkie:
            kafelek_miesiecy.ustaw(
                f"{z_wpisami} z {wszystkie}",
                f"{bez_wpisow} mies. {brak}."
                if bez_wpisow
                else gotowy,
            )
            kafelek_miesiecy.ustaw_postep(
                z_wpisami,
                wszystkie,
                "zakonczono" if not bez_wpisow else "wymaga-uwagi",
            )
        else:
            # Rok inny niż bieżący: `miesiace_bez_wpisow` jest wtedy puste, bo nic nie liczono (patrz
            # `uslugi/pulpit.py`). Mianownika nie ma, więc procent kompletności byłby zmyślony.
            kafelek_miesiecy.ustaw_nieznana(dane.powod_nieliczenia or NAPIS_KOMPLETNOSCI_NIE_LICZONEJ)

        self._kafelki["blokady"].ustaw(
            str(len(dane.blokady)),
            "Pola wymagane, których brakuje w konfiguracji."
            if dane.blokady
            else "Sprawdzone — nic nie blokuje kolejnych etapów.",
        )

    def ustaw_stan_kopii(self, stan: StanKopii) -> None:
        """Okno zdalne: dane pulpitu są z kopii ksiąg pobranej z serwera, a
        nie z lokalnej bazy. Wołane z tym samym stanem co pas stanu okna, więc
        stopka i pasek nie mówią o kopii dwóch różnych rzeczy."""
        self._stan_kopii = stan
        if not self._blad_stopki:
            self._napisz_zrodlo()

    def _napisz_zrodlo(self) -> None:
        if self._stan_kopii is None:
            zrodlo = "lokalna baza programu"
        else:
            zrodlo = opis_zrodla(self._stan_kopii, datetime.now(UTC))
        if self._rok_stopki is None:
            self._etykieta_zrodla.setText(f"Źródło: {zrodlo}. {self._TEKST_LADOWANIA}")
            return
        self._etykieta_zrodla.setText(
            f"Źródło: {zrodlo}, rok {self._rok_stopki}. "
            "Bez odpytywania KSeF, e-US ani białej listy."
        )

    def _pokaz_stopke(self, dane: DanePulpitu) -> None:
        self._rok_stopki = dane.rok
        self._blad_stopki = False
        self._napisz_zrodlo()
        if dane.do_sprawdzenia:
            self.pigulka_stopki.ustaw("wymaga-uwagi", f"{dane.do_sprawdzenia} do sprawdzenia")
        else:
            self.pigulka_stopki.ustaw("zakonczono", "Nic nie wymaga uwagi")

    def pokaz_blad(self, wyjatek: BaseException) -> None:
        """Stan 5:
        wołane z `OknoGlowne._blad`, gdy `pobierz_dane_pulpitu` zwróci
        wyjątkiem zamiast wynikiem. Bez tego wywołania okno komunikatu
        (`pokaz_blad_domenowy`) znika po kliknięciu OK, a Pulpit zostaje
        z treścią sprzed błędu (albo pusty, przy pierwszym otwarciu) —
        nie do odróżnienia od „sprawdzone, zero zaległości". Tekst
        „NIE WIADOMO" jest tu CELOWO inny niż „Brak …" pisane przez
        `pokaz_dane`: pierwsze znaczy „dane nieznane", drugie
        „sprawdzone i puste" — to dokładnie rozróżnienie stanu 5 od
        stanu 3, którego brakowało.

        Kafelki i stopka idą tą samą drogą: kafelek po błędzie pokazuje
        „NIE WIADOMO", a nie zero i nie kwotę sprzed błędu. Zostawienie
        na nich poprzedniej kwoty byłoby najgorszym z możliwych wyników —
        liczba wyglądająca na aktualną, opisująca stan sprzed awarii."""
        # Stan 5 nie jest stanem 3: „NIE WIADOMO” ma zostać widoczne na
        # kartach, nie zasłonięte pustym stanem, który twierdziłby „baza
        # jest pusta” — a błąd odczytu tego nie dowodzi.
        self._stos_tresci.setCurrentIndex(0)
        self._naglowek_rok.setText("Pulpit — błąd wczytywania danych")
        self._etykieta_automat.clear()
        self._etykieta_automat.setVisible(False)
        # Zaległości i uwaga o terminach sprzed błędu nie mogą stać obok „NIE WIADOMO”: zostałaby
        # zaległa do zapłaty, której program już nie potwierdza.
        self._po_terminie.clear()
        self._po_terminie.setVisible(False)
        self._uwaga_terminow.clear()
        self._uwaga_terminow.setVisible(False)
        self._etykieta_remanent.setText(
            "Remanent początkowy: NIE WIADOMO — nie udało się wczytać danych."
        )
        komunikat = (
            f"NIE WIADOMO — nie udało się wczytać ({nazwa_bledu(wyjatek)}). "
            "Treść błędu: patrz okno komunikatu. Odśwież ekran, aby spróbować ponownie."
        )
        for lista in (
            self._lista_miesiecy,
            self._lista_terminy,
            self._lista_luki,
            self._lista_blokady,
        ):
            lista.clear()
            lista.addItem(komunikat)

        for kafelek in self._kafelki.values():
            kafelek.ustaw_nieznana("Nie udało się wczytać danych.")
        for krok in self._kroki.values():
            krok.ustaw_stan(STAN_NIEZNANY)

        self._blad_stopki = True
        self._etykieta_zrodla.setText(
            f"Nie udało się wczytać danych ({nazwa_bledu(wyjatek)})."
        )
        self.pigulka_stopki.ustaw(STAN_NIEZNANY, "Dane niewczytane")
