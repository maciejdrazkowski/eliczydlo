"""Szkielet okna: górny wiersz z firmą i miesiącem, pas stanu i pas powrotu.

Miesiąc wybiera się raz, w nagłówku okna. `NaglowekProgramu` go pokazuje i
zmienia, a `OknoGlowne` rozsyła go do ekranów miesięcznych. Ekrany nie mają
własnego selektora miesiąca, więc nie ma tu drugiego miejsca, w którym
miesiąc mógłby się rozjechać.

Klasy nie liczą niczego. Miesiąc jest napisem RRRR-MM, a wszystkie kwoty
pochodzą z usług (`uslugi.*`), nie z widżetów.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QPoint, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QWheelEvent
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QWidget,
)

from eliczydlo.gui import styl

#: Wysokość górnego wiersza z firmą i miesiącem (zlecenie E02).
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
    """Górny wiersz okna: firma z listą, ‹ miesiąc ›, miejsce na pole zdarzenia,
    stan pracy i napis środowiska KSeF.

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
        podmioty: Sequence[tuple[str, str]],
        parent: QWidget | None = None,
    ) -> None:
        """`podmioty`: pary (identyfikator, etykieta), w kolejności listy."""
        super().__init__(parent)
        self.setFixedHeight(WYSOKOSC_NAGLOWKA_PROGRAMU)
        self._okres = ""

        self._firma = QComboBox()
        self._firma.setObjectName("firma_naglowka")
        for identyfikator, etykieta in podmioty:
            self._firma.addItem(etykieta, identyfikator)
        self._firma.activated.connect(self._firma_wybrana)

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

        # Miejsce na pole zdarzenia; wstawia je ekran, który je obsługuje (E14).
        self._miejsce_zdarzenia = QWidget()
        self._miejsce_zdarzenia.setObjectName("miejsce_zdarzenia")

        self._stan_pracy = QLabel()
        self._stan_pracy.setObjectName("stan_pracy_naglowka")
        self._ksef = QLabel()
        self._ksef.setObjectName("ksef_naglowka")

        uklad = QHBoxLayout(self)
        uklad.setContentsMargins(styl.ODSTEP_L, styl.ODSTEP_XS, styl.ODSTEP_L, styl.ODSTEP_XS)
        uklad.setSpacing(styl.ODSTEP_S)
        uklad.addWidget(self._firma)
        uklad.addWidget(self.przycisk_wstecz)
        uklad.addWidget(self._miesiac)
        uklad.addWidget(self.przycisk_dalej)
        uklad.addWidget(self._miejsce_zdarzenia, 1)
        uklad.addWidget(self._stan_pracy)
        uklad.addWidget(self._ksef)

        # QShortcut z kontekstem okna: skrót działa, gdy fokus jest w dowolnym
        # ekranie tego okna, nie tylko w samym nagłówku.
        QShortcut(QKeySequence("Alt+Left"), self).activated.connect(lambda: self._przesun(-1))
        QShortcut(QKeySequence("Alt+Right"), self).activated.connect(lambda: self._przesun(1))

    # --- odczyt (dla testów) ---

    def okres(self) -> str:
        return self._okres

    def tekst_miesiaca(self) -> str:
        return self._miesiac.text()

    def tekst_ksef(self) -> str:
        return self._ksef.text()

    def stan_pracy(self) -> QLabel:
        return self._stan_pracy

    def miejsce_zdarzenia(self) -> QWidget:
        return self._miejsce_zdarzenia

    # --- ustawianie ---

    def ustaw_okres(self, okres: str) -> None:
        """Pokazuje miesiąc. Nie emituje `okres_zmieniony`: to zmiana z zewnątrz."""
        self._okres = okres
        self._miesiac.setText(nazwa_miesiaca(okres))

    def ustaw_firme(self, nazwa: str, nip: str) -> None:
        """Wybiera firmę o podanym NIP-ie. Brakującą dopisuje, bez emitowania sygnału."""
        poprzednio = self._firma.blockSignals(True)
        try:
            indeks = self._firma.findData(nip)
            if indeks < 0:
                self._firma.addItem(nazwa, nip)
                indeks = self._firma.count() - 1
            self._firma.setCurrentIndex(indeks)
        finally:
            self._firma.blockSignals(poprzednio)

    def ustaw_srodowisko(self, srodowisko: str) -> None:
        self._ksef.setText(_KSEF_PRODUKCJA if srodowisko == "prod" else _KSEF_PROBNY)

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

    def _firma_wybrana(self, indeks: int) -> None:
        self.firma_wybrana.emit(str(self._firma.itemData(indeks)))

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
        punkt = self._miesiac.mapToGlobal(QPoint(0, self._miesiac.height()))
        menu.popup(punkt)
        self._menu_roku = menu

    def _wybierz(self, okres: str) -> None:
        self._okres = okres
        self._miesiac.setText(nazwa_miesiaca(okres))
        self.okres_zmieniony.emit(okres)


class PasStanu(QLabel):
    """Pas pod nagłówkiem na wiek kopii i uwagi. Pusty tekst chowa pas.

    `rodzaj`: „uwaga” (kolor ostrzeżenia) albo „blad”. Każdy inny rodzaj to
    błąd wywołującego i rzuca wyjątek, a nie cichy domyślny kolor.
    """

    _RODZAJE = ("uwaga", "blad")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("pas_stanu")
        self.setFixedHeight(WYSOKOSC_PASA)
        self.setProperty("rola", "pas-stanu")
        self.setVisible(False)

    def ustaw(self, tekst: str, rodzaj: str) -> None:
        if rodzaj not in self._RODZAJE:
            raise ValueError(f"Nieznany rodzaj pasa stanu: {rodzaj!r} — dozwolone: {self._RODZAJE}")
        if not tekst:
            self.clear()
            self.setVisible(False)
            return
        self.setProperty("rodzaj", rodzaj)
        self.style().unpolish(self)
        self.style().polish(self)
        self.setText(tekst)
        self.setVisible(True)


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
