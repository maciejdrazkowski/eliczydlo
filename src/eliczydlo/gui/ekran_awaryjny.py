"""Ekran awaryjny bazy ("Uszkodzona lub
nieobecna baza przy starcie — GUI startujące na wyjątku z `db.migruj`
umrze bez diagnozy. Ekran awaryjny 'baza niedostępna' z rozpoznaniem
przyczyny i krokami odtworzenia").

Pokazywany zamiast głównego okna, kiedy `watek_bazy.WatekBazy` emituje
`blad_startu` — czyli `core.config.wczytaj`, `core.db.polacz` albo
`core.db.migruj` rzuciły wyjątek zanim jakiekolwiek okno zdążyło się
pokazać. Rozpoznanie przyczyny jest oparte WYŁĄCZNIE o TYP wyjątku
(`isinstance`) — nie o interpretację treści — więc nie jest to reguła
domenowa, tylko wybór, który z gotowych opisów pokazać."""

from __future__ import annotations

import sqlite3

from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QLabel, QPushButton, QTextEdit, QVBoxLayout, QWidget

from eliczydlo.core.config import KonfiguracjaError
from eliczydlo.core.db import ZapisDoProdukcjiWTestachError
from eliczydlo.gui import powloka

_KROKI_ODTWORZENIA = """Baza (dane/eliczydlo.db) jest źródłem prawdy OPERACYJNEJ, ale nie
jedynym: program po każdej zmianie zrzuca stan do plików
tekstowych w dane/eksport/ i to one wchodzą do gita. Kroki odtworzenia:

1. Zamknij tę aplikację i CLI (`python -m eliczydlo`), jeśli działają.
2. Sprawdź, czy plik dane/eliczydlo.db w ogóle istnieje i czy jego
   rozmiar nie jest podejrzanie mały (0 B = najpewniej uszkodzony/pusty).
3. Zrób kopię obecnego pliku bazy PRZED jakąkolwiek naprawą (np.
   dane/eliczydlo.db.uszkodzona-<data>) — nawet uszkodzony plik bywa
   częściowo odzyskiwalny.
4. Jeśli masz świeży backup (core/backup.py, `VACUUM INTO`/rclone) —
   przywróć go jako dane/eliczydlo.db.
5. Jeśli backupu nie ma: baza pusta + migracje (`db.migruj()`) tworzą
   od nowa poprawny schemat, ale dane trzeba odtworzyć RĘCZNIE z plików
   w dane/eksport/ (kpir-<rok>.csv, remanenty.csv, dziennik-zdarzen.jsonl
   i pozostałe) — to jest procedura, nie automat, żeby nie ryzykować
   pomyłki na danych finansowych.
6. Po naprawie sprawdź stan księgi na Pulpicie (CLI: `kpir status`)
   przed dalszą pracą.
"""


def _rozpoznaj_przyczyne(wyjatek: BaseException) -> str:
    if isinstance(wyjatek, KonfiguracjaError):
        return (
            "Nie udało się wczytać config.toml. Program szuka go w górę od "
            "katalogu instalacji, albo pod ścieżką ze zmiennej "
            "środowiskowej ELICZYDLO_CONFIG. Sprawdź, czy uruchamiasz "
            f"aplikację z właściwego miejsca.\n\nSzczegóły: {wyjatek}"
        )
    if isinstance(wyjatek, ZapisDoProdukcjiWTestachError):
        # Nie powinno wystąpić poza testami — bezpiecznik reaguje tylko
        # pod pytest — ale rozpoznanie kosztuje nic, a ukrycie za
        # generycznym opisem niżej byłoby mylące, gdyby jednak wystąpiło.
        return f"Bezpiecznik testowy zablokował otwarcie bazy.\n\nSzczegóły: {wyjatek}"
    if isinstance(wyjatek, sqlite3.DatabaseError):
        return (
            "Plik bazy danych istnieje, ale SQLite odmawia go otworzyć "
            "jako bazę — najpewniej jest uszkodzony (przerwany zapis, "
            "uszkodzenie dysku, plik podmieniony niekompletną kopią).\n\n"
            f"Szczegóły: {wyjatek}"
        )
    if isinstance(wyjatek, sqlite3.OperationalError):
        return (
            "SQLite nie może operować na pliku bazy — sprawdź uprawnienia "
            "do zapisu w katalogu dane/ i czy plik nie jest zablokowany "
            "przez inny proces (np. drugie uruchomienie programu).\n\n"
            f"Szczegóły: {wyjatek}"
        )
    return f"Nierozpoznany błąd startu ({type(wyjatek).__name__}).\n\nSzczegóły: {wyjatek}"


class EkranAwaryjny(QWidget):
    def __init__(self, wyjatek: BaseException, sciezka_log=None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Baza danych niedostępna")

        # Jeden z czterech kanonicznych stanów `powloka.PustyStan`
        # (`STAN_ZABLOKOWANE`, ilustracja `awaria-odzyskiwanie`) —
        # `wytyczne interfejsu`: "assets/stan-awaria-odzyskiwanie.png
        # — wyłącznie awaria startu, kopia i odtworzenie". Kroki
        # odtworzenia zostają OSOBNYM `QTextEdit` niżej (nie w `punkty`
        # tej klasy) — to wielozdaniowa, numerowana procedura, nie
        # jednoakapitowe wypunktowanie, jakie `PustyStan` zna.
        self._stan_awarii = powloka.PustyStan(
            powloka.STAN_ZABLOKOWANE,
            "awaria-odzyskiwanie",
            naglowek="Aplikacja nie może wystartować — baza danych jest niedostępna.",
            opis=_rozpoznaj_przyczyne(wyjatek),
        )
        # `PustyStan` miesza `QHBoxLayout` (ilustracja + kolumna tekstu) z
        # zagnieżdżonym `QVBoxLayout` (nagłówek/opis) — a `sizeHint`
        # policzony PRZED wciśnięciem w układ tego okna zakłada
        # OPTYMISTYCZNĄ, szerszą kolumnę tekstu niż tę, którą faktycznie
        # dostanie obok ilustracji. Skutek zmierzony na tej treści: przy
        # prawdziwej (wąskiej) szerokości kolumny `naglowek`/`opis`
        # potrzebują odpowiednio ~216/~147 px, a `sizeHint` z konstrukcji
        # obiecywał tylko ~330 px na CAŁY `PustyStan` — i tyle właśnie
        # `QLabel` (zawijany, BEZ paska przewijania) dostawał: resztę
        # tekstu po prostu nie rysował, bez wielokropka i bez śladu, że coś
        # zniknęło. `heightForWidth` policzone dla PRAWDZIWEJ, już
        # ustalonej szerokości jest za to dokładne (zmierzone) — stąd
        # korekta w `resizeEvent`, gdzie szerokość jest już znana, zamiast
        # tutaj, gdzie jeszcze nie jest.
        self._stan_awarii.setMinimumHeight(self._stan_awarii.sizeHint().height())

        kroki = QTextEdit()
        kroki.setReadOnly(True)
        kroki.setPlainText(_KROKI_ODTWORZENIA)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._stan_awarii)
        uklad.addWidget(QLabel("Kroki odtworzenia:"))
        uklad.addWidget(kroki)

        if sciezka_log is not None:
            log_info = QLabel(f"Pełny log: {sciezka_log}")
            log_info.setWordWrap(True)
            uklad.addWidget(log_info)

        przycisk_zamknij = QPushButton("Zamknij")
        przycisk_zamknij.setProperty("rola", "glowny")
        przycisk_zamknij.clicked.connect(self.close)
        uklad.addWidget(przycisk_zamknij)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        # `PustyStan` dostaje tu swoją PRAWDZIWĄ szerokość (ustaloną przez
        # ten resize) — dopiero teraz `heightForWidth` jest dokładne
        # (patrz komentarz w `__init__`). Podłoga TYLKO rośnie: obcinanie
        # jej z powrotem przy pomniejszeniu okna nie ma tu żadnej korzyści
        # (tekst wyjątku się nie zmienia w trakcie życia tego widżetu), a
        # migałoby przy drobnych zmianach rozmiaru w tej samej sesji okna.
        potrzebna = self._stan_awarii.heightForWidth(self._stan_awarii.width())
        if potrzebna > self._stan_awarii.minimumHeight():
            self._stan_awarii.setMinimumHeight(potrzebna)
