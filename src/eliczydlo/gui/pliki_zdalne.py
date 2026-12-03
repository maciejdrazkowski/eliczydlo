"""Pliki serwera w oknie pracującym na kopii ksiąg (tryb zdalny).

Plik wystawionej faktury, XML zakupu i pliki wynikowe zapisów (eksporty,
wydruki, JPK) leżą na serwerze, a w kopii ksiąg są tylko ich ścieżkami
serwera. Okno nie otwiera ich z dysku laptopa: prosi wątek zdalny o pobranie
do katalogu podręcznego i otwiera pobraną kopię. Drugie otwarcie tego samego
pliku bierze go z katalogu podręcznego, bez łączenia z serwerem.

`PobieraczPlikow` należy do jednego ekranu (lub okna): zbiera odpowiedzi
wątku (`plik_pobrany`, `plik_blad`) po tokenach własnych zleceń, więc ekran
nie musi wiedzieć, co jeszcze idzie przez ten sam wątek.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterable
from pathlib import Path

from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QMessageBox, QPushButton, QWidget

from eliczydlo.gui.dialogi import pokaz_blad_domenowy
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import WatekZdalny

__all__ = [
    "PanelPlikowSerwera",
    "PobieraczPlikow",
    "PrzyciskPlikuSerwera",
    "opis_pliku",
    "otworz_plik_lokalny",
]

_LICZNIK = itertools.count(1)


def opis_pliku(sciezka: str | Path, *, tryb_zdalny: bool) -> str:
    """Plik wyniku w komunikacie ekranu. Na lokalnej bazie pełna ścieżka:
    plik leży na tym komputerze i tam go użytkownik szuka. W trybie zdalnym
    nazwa pliku z dopiskiem „na serwerze”: ścieżka serwera nic na laptopie
    nie mówi, a plik pobiera przycisk obok komunikatu (`PanelPlikowSerwera`,
    `PrzyciskPlikuSerwera`)."""
    if not tryb_zdalny:
        return str(sciezka)
    return f"{Path(str(sciezka)).name} (na serwerze)"


def otworz_plik_lokalny(rodzic: QWidget | None, sciezka: Path, *, nazwa_rodzaju: str) -> bool:
    """Otwiera plik programem systemu; przy niepowodzeniu pokazuje, gdzie
    plik leży. `nazwa_rodzaju` to „PDF”, „XML” itp. do tytułu komunikatu."""
    if QDesktopServices.openUrl(QUrl.fromLocalFile(str(sciezka))):
        return True
    QMessageBox.warning(rodzic, f"Nie udało się otworzyć {nazwa_rodzaju}", f"Ścieżka: {sciezka}")
    return False


class PobieraczPlikow(QObject):
    """Pobiera pliki serwera przez wątek zdalny i oddaje je ekranowi.

    Tylko dla wątku w trybie zdalnym (`watek.tryb_zdalny`); na lokalnej bazie
    ekran otwiera plik z dysku sam i tej klasy nie używa."""

    def __init__(self, watek: WatekBazy, rodzic: QWidget) -> None:
        super().__init__(rodzic)
        if not isinstance(watek, WatekZdalny):
            raise TypeError("PobieraczPlikow działa tylko z wątkiem w trybie zdalnym (WatekZdalny).")
        self._watek = watek
        self._rodzic = rodzic
        self._oczekujace: dict[object, Callable[[Path], object]] = {}
        watek.plik_pobrany.connect(self._pobrany)
        watek.plik_blad.connect(self._blad)

    def pobierz(
        self,
        sciezka_serwera: str | Path,
        po_pobraniu: Callable[[Path], object],
        *,
        swiezo: bool = False,
    ) -> None:
        """Zleca pobranie; `po_pobraniu(lokalna)` woła się w wątku UI po
        udanym pobraniu. Porażka pokazuje odmowę domenową (połączenie, plik
        poza katalogami danych, brak pliku)."""
        token = ("pobranie-pliku", next(_LICZNIK))
        self._oczekujace[token] = po_pobraniu
        self._watek.pobierz_plik(token, sciezka_serwera, swiezo=swiezo)

    def otworz(self, sciezka_serwera: str | Path, *, nazwa_rodzaju: str, swiezo: bool = False) -> None:
        """Pobiera plik serwera i otwiera go programem systemu."""
        self.pobierz(
            sciezka_serwera,
            lambda lokalna: otworz_plik_lokalny(self._rodzic, lokalna, nazwa_rodzaju=nazwa_rodzaju),
            swiezo=swiezo,
        )

    def _pobrany(self, token: object, lokalna: object) -> None:
        akcja = self._oczekujace.pop(token, None)
        if akcja is not None:
            akcja(Path(str(lokalna)))

    def _blad(self, token: object, wyjatek: object) -> None:
        if self._oczekujace.pop(token, None) is not None:
            assert isinstance(wyjatek, BaseException)
            pokaz_blad_domenowy(self._rodzic, wyjatek)


class PrzyciskPlikuSerwera(QPushButton):
    """„Otwórz plik” dla wyniku, który serwer zapisał u siebie (dialogi
    generujące plik, np. DRA KEDU i XML PIT-36L): pobiera plik do katalogu
    podręcznego i otwiera go programem systemu. Widoczny tylko w trybie
    zdalnym i tylko po `ustaw_plik`; na lokalnej bazie plik leży na tym
    komputerze i przycisk się nie pojawia."""

    def __init__(self, watek: WatekBazy, rodzic: QWidget, *, nazwa_rodzaju: str) -> None:
        super().__init__("Otwórz plik (pobierz z serwera)", rodzic)
        self._pobieracz = PobieraczPlikow(watek, rodzic) if watek.tryb_zdalny else None
        self._nazwa_rodzaju = nazwa_rodzaju
        self._sciezka: str | Path | None = None
        self.setVisible(False)
        self.clicked.connect(self._otworz)

    def ustaw_plik(self, sciezka: str | Path | None) -> None:
        """Plik serwera, który przycisk ma otworzyć; `None` chowa przycisk."""
        self._sciezka = sciezka
        self.setVisible(self._pobieracz is not None and sciezka is not None)

    def _otworz(self) -> None:
        if self._pobieracz is not None and self._sciezka is not None:
            # Plik pod tą samą ścieżką bywa zapisany od nowa (kolejny zapis tego samego okresu).
            self._pobieracz.otworz(self._sciezka, nazwa_rodzaju=self._nazwa_rodzaju, swiezo=True)


class PanelPlikowSerwera(QWidget):
    """Rząd przycisków „Otwórz” dla plików, które zapis serwera właśnie
    wygenerował (eksporty, wydruki, JPK, UPO): jeden przycisk na plik,
    pobiera go do katalogu podręcznego i otwiera programem systemu. Widoczny
    tylko w trybie zdalnym i tylko po `ustaw_pliki`; na lokalnej bazie pliki
    leżą na tym komputerze, komunikat ekranu podaje ich ścieżki, a panel się
    nie pojawia. W trybie zdalnym komunikat podaje samą nazwę pliku z
    dopiskiem „na serwerze” (`opis_pliku`)."""

    def __init__(self, watek: WatekBazy, rodzic: QWidget, *, nazwa_rodzaju: str) -> None:
        super().__init__(rodzic)
        self._pobieracz = PobieraczPlikow(watek, self) if watek.tryb_zdalny else None
        self._nazwa_rodzaju = nazwa_rodzaju
        self._uklad = QHBoxLayout(self)
        self._uklad.setContentsMargins(0, 0, 0, 0)
        self._przyciski: list[QPushButton] = []
        self.setVisible(False)

    def ustaw_pliki(self, sciezki: Iterable[str | Path]) -> None:
        """Pliki serwera do otwarcia; pusta lista chowa panel."""
        self.wyczysc()
        if self._pobieracz is None:
            return
        for sciezka in sciezki:
            przycisk = QPushButton(f"Otwórz {Path(str(sciezka)).name} (pobierz z serwera)", self)
            # Plik pod tą samą ścieżką bywa zapisany od nowa (kolejny zapis tego samego okresu).
            przycisk.clicked.connect(
                lambda _=False, s=sciezka: self._pobieracz.otworz(
                    s, nazwa_rodzaju=self._nazwa_rodzaju, swiezo=True
                )
            )
            self._uklad.addWidget(przycisk)
            self._przyciski.append(przycisk)
        self.setVisible(bool(self._przyciski))

    def wyczysc(self) -> None:
        for przycisk in self._przyciski:
            self._uklad.removeWidget(przycisk)
            przycisk.setParent(None)
            przycisk.deleteLater()
        self._przyciski.clear()
        self.setVisible(False)
