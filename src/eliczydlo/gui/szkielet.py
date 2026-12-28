"""Szkielet okna: górny wiersz z firmą i miesiącem, pas stanu i pas powrotu.

Miesiąc wybiera się raz, w nagłówku okna. `NaglowekProgramu` go pokazuje i
zmienia, a `OknoGlowne` rozsyła go do ekranów miesięcznych. Ekrany nie mają
własnego selektora miesiąca, więc nie ma tu drugiego miejsca, w którym
miesiąc mógłby się rozjechać.

Nagłówek składa się z istniejących klas `gui.powloka` (wybór podmiotu,
pigułka formy, menu użytkownika, status synchronizacji), więc ich zachowanie
zostaje bez zmian. Klasy nie liczą niczego: kwoty pochodzą z usług (`uslugi.*`).
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import partial

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QWheelEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSizePolicy,
    QTabBar,
    QToolButton,
    QWidget,
)

from eliczydlo.gui import styl
from eliczydlo.gui.pasek_srodowiska import OPIS_SRODOWISKA, SRODOWISKO_PROD
from eliczydlo.gui.stan_kopii import StanKopii
from eliczydlo.gui.powloka import (
    ETYKIETY_FORM_PRAWNYCH,
    STAN_OCZEKUJE,
    STAN_ZABLOKOWANE,
    STAN_ZAKONCZONO,
    EtykietaElidowana,
    PigulkaStanu,
    StatusSynchronizacji,
    WyborPodmiotu,
    separator,
)
from eliczydlo.uslugi.nawigacja import PozycjaMenu, Zakladka

#: Wysokość górnego wiersza z firmą i miesiącem.
WYSOKOSC_NAGLOWKA_PROGRAMU = 48

#: Wysokość pasa stanu i pasa powrotu, w pikselach.
WYSOKOSC_PASA = 28

#: Nazwy miesięcy w mianowniku („listopad 2026”) i dopełniaczu („do listopada”).
MIESIACE_MIANOWNIK = (
    "styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec",
    "lipiec", "sierpień", "wrzesień", "październik", "listopad", "grudzień",
)
MIESIACE_DOPELNIACZ = (
    "stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca",
    "lipca", "sierpnia", "września", "października", "listopada", "grudnia",
)

#: Napis przy środowisku KSeF w nagłówku. Mówi, czy faktury idą do prawdziwego
#: KSeF, czy do próbnego (`prod` albo `test` z `config.toml`).
_KSEF_PRODUKCJA = "KSeF: prawdziwe faktury"
_KSEF_PROBNY = "KSeF: próbny"


def rozbij_okres(okres: str) -> tuple[int, int]:
    """Rok i miesiąc z napisu RRRR-MM. Zły napis to błąd wywołującego, nie danych."""
    rok_tekst, _, miesiac_tekst = okres.partition("-")
    return int(rok_tekst), int(miesiac_tekst)


def nazwa_miesiaca(okres: str) -> str:
    """„listopad 2026” dla „2026-11”."""
    rok, miesiac = rozbij_okres(okres)
    return f"{MIESIACE_MIANOWNIK[miesiac - 1]} {rok}"


def sasiedni_okres(okres: str, o_ile: int) -> str:
    """Miesiąc o `o_ile` dalej (ujemne cofa), jako RRRR-MM."""
    rok, miesiac = rozbij_okres(okres)
    indeks = rok * 12 + (miesiac - 1) + o_ile
    rok_nowy, miesiac_nowy = divmod(indeks, 12)
    return f"{rok_nowy:04d}-{miesiac_nowy + 1:02d}"


class NaglowekProgramu(QWidget):
    """Górny wiersz okna: firma (marka, wybór podmiotu, forma prawna), ‹ miesiąc ›,
    miejsce na pole zdarzenia, status pracy, napis KSeF i menu użytkownika.

    Klik w nazwę miesiąca otwiera menu z dwunastoma miesiącami roku okresu.
    Alt+← i Alt+→ przesuwają miesiąc o jeden. Kółko myszy nic nie zmienia, bo
    łatwo nim przesunąć miesiąc przypadkowo podczas przewijania listy.
    """

    okres_zmieniony = Signal(str)
    firma_wybrana = Signal(str)
    #: Ostatni odbiorca to pole zdarzenia; podłącza je ekran, który je wprowadza.
    zdarzenie_wybrane = Signal(object)

    def __init__(
        self,
        nazwa_firmy: str,
        podmioty: Sequence[tuple[str, str]],
        srodowisko: str = "test",
        parent: QWidget | None = None,
    ) -> None:
        """`podmioty`: pary (identyfikator, etykieta), w kolejności listy."""
        super().__init__(parent)
        self.setProperty("rola", "naglowek")
        self.setFixedHeight(WYSOKOSC_NAGLOWKA_PROGRAMU)
        self._okres = ""

        self._nazwa = EtykietaElidowana(nazwa_firmy, styl.SZEROKOSC_MARKI_MIN)
        self._nazwa.setProperty("rola", "marka")

        # Pigułka formy prawnej jest pusta, dopóki `ustaw_forme_prawna` nie poda wartości.
        self.pigulka_formy = PigulkaStanu(STAN_OCZEKUJE)
        self.pigulka_formy.setVisible(False)

        self.wybor_podmiotu = WyborPodmiotu(podmioty)
        self.wybor_podmiotu.podmiot_wybrany.connect(self.firma_wybrana)

        self.przycisk_wstecz = QPushButton("‹")
        self.przycisk_wstecz.setObjectName("okres_wstecz")
        self.przycisk_wstecz.clicked.connect(lambda: self._przesun(-1))

        self._miesiac = QPushButton()
        self._miesiac.setObjectName("okres_nazwa")
        self._miesiac.setFlat(True)
        self._miesiac.clicked.connect(self._pokaz_rok)

        self.przycisk_dalej = QPushButton("›")
        self.przycisk_dalej.setObjectName("okres_dalej")
        self.przycisk_dalej.clicked.connect(lambda: self._przesun(1))

        # Miejsce na pole zdarzenia; wstawia je ekran, który je obsługuje.
        self._miejsce_zdarzenia = QWidget()
        self._miejsce_zdarzenia.setObjectName("miejsce_zdarzenia")

        self.status = StatusSynchronizacji()

        self.pigulka_srodowiska = PigulkaStanu()
        self.ustaw_srodowisko(srodowisko)

        #: Program: O programie i sprawdzenie wersji. Pozycje wstawia okno.
        self.menu_firmy = MenuFirmy()

        uklad = QHBoxLayout(self)
        uklad.setContentsMargins(styl.ODSTEP_L, styl.ODSTEP_S, styl.ODSTEP_L, styl.ODSTEP_S)
        uklad.setSpacing(styl.ODSTEP_S)
        uklad.addWidget(self._nazwa)
        uklad.addWidget(self.pigulka_formy)
        # Lista firm bierze wolne miejsce nagłówka: ona ma najdłuższą treść (NIP i nazwa),
        # więc przy 1180 px chudnie i skraca się od końca nazwy, a NIP zostaje.
        uklad.addWidget(self.wybor_podmiotu, 1)
        uklad.addWidget(separator(poziomy=False))
        uklad.addWidget(self.przycisk_wstecz)
        uklad.addWidget(self._miesiac)
        uklad.addWidget(self.przycisk_dalej)
        uklad.addWidget(self._miejsce_zdarzenia, 1)
        uklad.addWidget(self.status)
        uklad.addWidget(self.pigulka_srodowiska)
        uklad.addWidget(separator(poziomy=False))
        uklad.addWidget(self.menu_firmy)

        # QShortcut z kontekstem okna: skrót działa, gdy fokus jest w dowolnym
        # ekranie tego okna, nie tylko w samym nagłówku.
        QShortcut(QKeySequence("Alt+Left"), self).activated.connect(lambda: self._przesun(-1))
        QShortcut(QKeySequence("Alt+Right"), self).activated.connect(lambda: self._przesun(1))

    # --- odczyt (dla testów) ---

    def okres(self) -> str:
        return self._okres

    def tekst_miesiaca(self) -> str:
        return self._miesiac.text()

    def miejsce_zdarzenia(self) -> QWidget:
        return self._miejsce_zdarzenia

    # --- ustawianie ---

    def ustaw_okres(self, okres: str) -> None:
        """Pokazuje miesiąc. Nie emituje `okres_zmieniony`: to zmiana z zewnątrz."""
        self._okres = okres
        self._miesiac.setText(nazwa_miesiaca(okres))

    def ustaw_nazwe_firmy(self, nazwa: str) -> None:
        self._nazwa.ustaw_tekst(nazwa)

    def ustaw_forme_prawna(self, forma: str) -> None:
        """Forma prawna bieżącego podmiotu. Pusta wartość chowa pigułkę."""
        if not forma:
            self.pigulka_formy.setVisible(False)
            return
        self.pigulka_formy.ustaw(STAN_OCZEKUJE, ETYKIETY_FORM_PRAWNYCH.get(forma, forma), None)
        self.pigulka_formy.setVisible(True)

    def ustaw_srodowisko(self, srodowisko: str) -> None:
        """Tylko „test” to próbny KSeF. Wszystko inne wygląda jak produkcja:
        pomyłka w nazwie środowiska nie może wyglądać jak bezpieczne testy."""
        if srodowisko == "test":
            self.pigulka_srodowiska.ustaw(STAN_ZAKONCZONO, _KSEF_PROBNY, "sukces")
            self.pigulka_srodowiska.setToolTip("")
        else:
            self.pigulka_srodowiska.ustaw(STAN_ZABLOKOWANE, _KSEF_PRODUKCJA, "blad")
            # Zdanie o nieodwracalności wysyłek ma odbiorcę: podpowiedź pigułki produkcji.
            self.pigulka_srodowiska.setToolTip(OPIS_SRODOWISKA[SRODOWISKO_PROD])

    # --- zdarzenia ---

    def wheelEvent(self, event: QWheelEvent) -> None:
        # Kółko nic nie zmienia. Przyjęte zdarzenie nie idzie dalej do okna.
        event.accept()

    def _przesun(self, o_ile: int) -> None:
        if not self._okres:
            return
        nowy = sasiedni_okres(self._okres, o_ile)
        self._okres = nowy
        self._miesiac.setText(nazwa_miesiaca(nowy))
        self.okres_zmieniony.emit(nowy)

    def _pokaz_rok(self) -> None:
        """Menu z dwunastoma miesiącami roku okresu. Wybór ustawia miesiąc
        i emituje `okres_zmieniony`. Nie czeka na menu, żeby test i zdarzenia
        nie blokowały się przy otwartym menu."""
        if not self._okres:
            return
        rok, _ = rozbij_okres(self._okres)
        menu = QMenu(self)
        for miesiac in range(1, 13):
            okres = f"{rok:04d}-{miesiac:02d}"
            akcja = menu.addAction(nazwa_miesiaca(okres))
            akcja.triggered.connect(lambda _=False, o=okres: self._wybierz(o))
        punkt = self._miesiac.mapToGlobal(self._miesiac.rect().bottomLeft())
        menu.popup(punkt)
        self._menu_roku = menu

    def _wybierz(self, okres: str) -> None:
        self._okres = okres
        self._miesiac.setText(nazwa_miesiaca(okres))
        self.okres_zmieniony.emit(okres)


class PasStanu(QWidget):
    """Pas pod nagłówkiem: wiek kopii, KSeF próbny, uwagi o stanie pracy.

    Pusty tekst chowa pas. `rodzaj`: „uwaga” (kolor ostrzeżenia) albo „blad”.
    Każdy inny rodzaj to błąd wywołującego i rzuca wyjątek, a nie cichy
    domyślny kolor. Przycisk „Odśwież kopię” pokazuje się tylko wtedy, gdy
    okno pracuje na kopii z serwera (`pokaz_odswiez`).
    """

    odswiez_zadano = Signal()

    _RODZAJE = ("uwaga", "blad")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("pas_stanu")
        self.setFixedHeight(WYSOKOSC_PASA)
        self.setProperty("rola", "pas-stanu")
        # Bez tego atrybutu Qt cicho ignoruje tło z QSS (patrz `powloka`, WA_StyledBackground).
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self._tekst = QLabel()
        self._tekst.setObjectName("pas_stanu_tekst")
        self._tekst.setWordWrap(True)
        self.przycisk_odswiez = QPushButton("Odśwież kopię")
        self.przycisk_odswiez.setObjectName("pas_stanu_odswiez")
        self.przycisk_odswiez.setFlat(True)
        self.przycisk_odswiez.setVisible(False)
        self.przycisk_odswiez.clicked.connect(self._odswiez_klik)

        uklad = QHBoxLayout(self)
        uklad.setContentsMargins(styl.ODSTEP_L, 0, styl.ODSTEP_L, 0)
        uklad.setSpacing(styl.ODSTEP_S)
        uklad.addWidget(self._tekst)
        uklad.addWidget(self.przycisk_odswiez)
        uklad.addStretch(1)
        self.setVisible(False)

    def _odswiez_klik(self) -> None:
        """Pobieranie w toku: przycisk gaśnie od razu, żeby kolejne kliki nie kolejkowały pełnych pobrań."""
        self.przycisk_odswiez.setEnabled(False)
        self.odswiez_zadano.emit()

    def ustaw_kopie(self, stan: StanKopii, napis: str) -> None:
        """Stan kopii w pasie: podpowiedź niesie przyczynę, a przycisk jest wyłączony w trakcie pobierania."""
        self.przycisk_odswiez.setToolTip(stan.przyczyna)
        self.przycisk_odswiez.setEnabled(not stan.odswiezanie)
        self._tekst.setToolTip(stan.przyczyna)
        self.ustaw(napis, "uwaga")

    def ustaw(self, tekst: str, rodzaj: str) -> None:
        if rodzaj not in self._RODZAJE:
            raise ValueError(f"Nieznany rodzaj pasa stanu: {rodzaj!r} — dozwolone: {self._RODZAJE}")
        if not tekst:
            self._tekst.clear()
            self.setVisible(False)
            return
        self.setProperty("rodzaj", rodzaj)
        self.style().unpolish(self)
        self.style().polish(self)
        self._tekst.setText(tekst)
        self.setVisible(True)

    def pokaz_odswiez(self, widoczny: bool) -> None:
        self.przycisk_odswiez.setVisible(widoczny)


class PasekPowrotu(QWidget):
    """Pas pod nagłówkiem, gdy ogląda się inny miesiąc niż miesiąc startowy.

    Treść: „Oglądasz październik 2026. ‹ Wróć do listopada.” Przycisk wraca
    do miesiąca startowego i emituje `powrot`.
    """

    powrot = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(WYSOKOSC_PASA)
        self._okres_powrotu = ""

        self._opis = QLabel()
        self._opis.setObjectName("pasek_powrotu_opis")
        self._przycisk = QPushButton()
        self._przycisk.setObjectName("pasek_powrotu_przycisk")
        self._przycisk.setFlat(True)
        self._przycisk.clicked.connect(lambda: self.powrot.emit(self._okres_powrotu))

        uklad = QHBoxLayout(self)
        uklad.setContentsMargins(styl.ODSTEP_L, 0, styl.ODSTEP_L, 0)
        uklad.setSpacing(styl.ODSTEP_S)
        uklad.addWidget(self._opis)
        uklad.addWidget(self._przycisk)
        uklad.addStretch(1)
        self.setVisible(False)

    def ustaw(self, okres_ogladany: str, okres_powrotu: str) -> None:
        """Pokazuje pas, gdy `okres_ogladany` różni się od `okres_powrotu`;
        w przeciwnym razie go chowa."""
        if okres_ogladany == okres_powrotu:
            self.setVisible(False)
            return
        self._okres_powrotu = okres_powrotu
        _, miesiac_powrotu = rozbij_okres(okres_powrotu)
        self._opis.setText(f"Oglądasz {nazwa_miesiaca(okres_ogladany)}.")
        self._przycisk.setText(f"‹ Wróć do {MIESIACE_DOPELNIACZ[miesiac_powrotu - 1]}.")
        self.setVisible(True)

    def okres_powrotu(self) -> str:
        return self._okres_powrotu


class MenuFirmy(QToolButton):
    """Przycisk przy nazwie firmy: „O programie” i „Sprawdź nową wersję”, czyli pozycje, które nie prowadzą do ekranu.

    Kliknięcie rozwija menu. Klucze pozycji znaczy wołający (`okno_glowne`); ten widżet ich nie interpretuje.
    """

    pozycja_wybrana = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("menu_firmy")
        self.setText("\u22ef")
        self.setToolTip("Program")
        self.setAccessibleName("Program")
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._klucze: list[str] = []
        self.setMenu(QMenu(self))

    def ustaw_pozycje(self, pozycje: Sequence[tuple[str, str] | None]) -> None:
        """Wymienia zawartość menu. `None` znaczy separator."""
        menu = self.menu()
        menu.clear()
        self._klucze.clear()
        for pozycja in pozycje:
            if pozycja is None:
                menu.addSeparator()
                continue
            klucz, etykieta = pozycja
            akcja = menu.addAction(etykieta)
            # `partial`, nie `lambda`: pętla domknęłaby się po ostatnim kluczu.
            akcja.triggered.connect(partial(self._wybrano, klucz))
            self._klucze.append(klucz)

    def _wybrano(self, klucz: str, *_: object) -> None:
        self.pozycja_wybrana.emit(klucz)

    def klucze(self) -> tuple[str, ...]:
        return tuple(self._klucze)


class MenuGlowne(QListWidget):
    """Menu boczne programu: same napisy pozycji, bez ikon, stała szerokość.

    Klik (albo Enter) w pozycję wysyła jej klucz. Zmiana zaznaczenia z kodu nie wysyła nic, więc
    `zaznacz` nie wywołuje ponownego otwarcia ekranu.
    """

    pozycja_wybrana = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("menu_glowne")
        self.setFixedWidth(styl.SZEROKOSC_MENU)
        self.itemClicked.connect(self._kliknieto)
        self.itemActivated.connect(self._kliknieto)

    def ustaw(self, pozycje: tuple[PozycjaMenu, ...], liczba_do_przyjecia: int) -> None:
        """Wymienia listę. `liczba_do_przyjecia` > 0 dokłada pozycję „Do przyjęcia” na drugim miejscu."""
        self.clear()
        wiersze = [(p.klucz, p.etykieta) for p in pozycje]
        if liczba_do_przyjecia > 0:
            wiersze.insert(1, ("do_przyjecia", f"Do przyjęcia ({liczba_do_przyjecia})"))
        for klucz, etykieta in wiersze:
            wiersz = QListWidgetItem(etykieta)
            wiersz.setData(Qt.ItemDataRole.UserRole, klucz)
            self.addItem(wiersz)

    def zaznacz(self, klucz: str) -> None:
        for numer in range(self.count()):
            wiersz = self.item(numer)
            if wiersz.data(Qt.ItemDataRole.UserRole) == klucz:
                self.setCurrentItem(wiersz)
                return
        self.setCurrentItem(None)

    def _kliknieto(self, wiersz: QListWidgetItem) -> None:
        self.pozycja_wybrana.emit(str(wiersz.data(Qt.ItemDataRole.UserRole)))


class PasekZakladek(QTabBar):
    """Zakładki pozycji menu pod tytułem ekranu. Przy jednej zakładce pasek się chowa."""

    zakladka_wybrana = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("pasek_zakladek")
        self.setExpanding(False)
        self.setDrawBase(False)
        self.currentChanged.connect(self._zmieniono)
        self.setVisible(False)

    def ustaw(self, zakladki: tuple[Zakladka, ...]) -> None:
        """Wymienia zakładki bez wysyłania `zakladka_wybrana`: to zmiana z zewnątrz."""
        self.blockSignals(True)
        while self.count():
            self.removeTab(0)
        for zakladka in zakladki:
            self.setTabData(self.addTab(zakladka.etykieta), zakladka.klucz)
        self.blockSignals(False)
        self.setVisible(len(zakladki) > 1)

    def zaznacz(self, klucz: str) -> None:
        for numer in range(self.count()):
            if self.tabData(numer) == klucz:
                self.blockSignals(True)
                self.setCurrentIndex(numer)
                self.blockSignals(False)
                return

    def _zmieniono(self, numer: int) -> None:
        if numer >= 0:
            self.zakladka_wybrana.emit(str(self.tabData(numer)))
