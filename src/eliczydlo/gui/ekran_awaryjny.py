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

import logging
import os
import sqlite3
from datetime import date
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (

    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import (
    nazwa_bledu,
    BazaError,
    BladProgramuError,
    KonfiguracjaError,
    OknoError,
)
from eliczydlo.core import kontekst as core_kontekst
from eliczydlo.core.config import FORMY_PRAWNE, ZMIENNA_SRODOWISKOWA_CONFIG
from eliczydlo.gui import powloka
from eliczydlo.gui.logowanie import LOGGER_NAZWA
from eliczydlo.klienci import polecenia as klienci_polecenia
from eliczydlo.uslugi import inicjacja, rejestr_podmiotow

_KROKI_ODTWORZENIA = """Baza (dane/eliczydlo.db) jest źródłem prawdy OPERACYJNEJ, ale nie
jedynym: program po każdej zmianie zrzuca stan do plików
tekstowych w dane/eksport/. Kroki odtworzenia:

1. Zamknij tę aplikację i CLI (`python -m eliczydlo`), jeśli działają.
2. Sprawdź, czy plik dane/eliczydlo.db w ogóle istnieje i czy jego
   rozmiar nie jest podejrzanie mały (0 B = najpewniej uszkodzony/pusty).
3. Zrób kopię obecnego pliku bazy PRZED jakąkolwiek naprawą (np.
   dane/eliczydlo.db.uszkodzona-<data>) — nawet uszkodzony plik bywa
   częściowo odzyskiwalny. Skopiuj razem z nim pliki o tej samej nazwie
   z końcówką -wal i -shm, jeśli są: ostatnie zapisy mogą być tylko tam.
4. Jeśli masz świeży backup (core/backup.py, `VACUUM INTO`/rclone) —
   przywróć go jako dane/eliczydlo.db, a stare dane/eliczydlo.db-wal
   i dane/eliczydlo.db-shm usuń dopiero po zrobieniu ich kopii.
   Zostawione obok kopii zapasowej mogą ją uszkodzić.
5. Jeśli backupu nie ma: baza pusta + migracje (`db.migruj()`) tworzą
   od nowa poprawny schemat, ale dane trzeba odtworzyć RĘCZNIE z plików
   w dane/eksport/ (kpir-<rok>.csv, remanenty.csv, dziennik-zdarzen.jsonl
   i pozostałe) — to jest procedura, nie automat, żeby nie ryzykować
   pomyłki na danych finansowych.
   Program nie założy pustej bazy, dopóki katalog eksportu (dane/eksport/)
   nie jest pusty albo w katalogu kopii leżą kopie eliczydlo-*.db. Dopiero
   świadoma decyzja daje jednorazową furtkę: ustaw
   ELICZYDLO_ZALOZ_NOWA_BAZE_MIMO_SLADOW=1 tylko przy tym jednym uruchomieniu.
6. Po naprawie sprawdź stan księgi na Pulpicie (CLI: `kpir status`)
   przed dalszą pracą.
"""


_KROK_NIE_PRZYWRACAJ_KOPII = "Wykonaj to, co mówi opis wyżej. Nie przywracaj kopii."


_KROKI_PIERWSZEGO_STARTU = """Bez config.toml program nie wie, która firma i która baza mają być otwarte.
Zacznij od jednej z dróg powyżej:

1. „Załóż nowy podmiot…”: formularz pyta o formę prawną (JDG, spółka z o.o.
   albo spółka cywilna), NIP, nazwę i datę rozpoczęcia działalności. Żadne pole
   nie ma wartości domyślnej. Gdy zmienna ELICZYDLO_CONFIG nie wskazuje pliku
   config.toml, najpierw może pokazać się pytanie o pusty katalog. Potem program
   wypisze pola do uzupełnienia w config.toml i czynności, których nie wykona za
   ciebie. Po założeniu kliknij „Uruchom program z tym configiem”.
2. „Wskaż istniejący config.toml…”: użyj pliku przeniesionego z innego
   komputera razem z katalogiem danych. Wskazanie działa tylko na to uruchomienie;
   na stałe program otwiera config ze zmiennej ELICZYDLO_CONFIG.

Jeśli program już tu działał, nie zakładaj nowego podmiotu: sprawdź ścieżkę
w „Szczegółach” powyżej i przywróć config.toml.
"""


_KROKI_BLEDNEGO_CONFIGU = """Błąd jest w config.toml, a nie w bazie. Nie ruszaj bazy i nie przywracaj kopii.

1. Otwórz plik wskazany w „Szczegółach” powyżej.
2. Popraw miejsce, które podaje komunikat (np. cudzysłów, nawias, wartość pola).
3. Uruchom program ponownie.
"""


_KROKI_PRACY_ZDALNEJ = """Okno pracuje na kopii ksiąg pobranej z serwera i tym razem jej nie ma.
Co sprawdzić:

1. Czy komputer ma połączenie z siecią.
2. Czy klucz ssh jest dodany poleceniem ssh-add (okno nie pyta o hasło) i czy
   `ssh <host z config.toml [zdalny]>` łączy się z serwerem.
3. Czy w config.toml sekcja [zdalny] ma wszystkie cztery klucze: ssh, host,
   polecenie, katalog_kopii.
4. Czy program na serwerze i okno pochodzą z tego samego wydania (ta sama
   kompilacja; numer z `eliczydlo --version` tego nie rozstrzyga). Komunikat
   o rozjeździe prosi o aktualizację obu stron.
5. Kopia zapisuje się w katalogu_kopii przy pierwszym udanym połączeniu;
   dopiero z nią okno startuje bez sieci, tylko do odczytu.
"""


#: Opisy form w formularzu nowego podmiotu. Pozycje idzie z `FORMY_PRAWNE`,
#: więc forma znana configowi nie znika z okna.
_OPISY_FORM = {
    "jdg": "jdg: jednoosobowa działalność (KPiR)",
    "sp_zoo": "sp_zoo: spółka z o.o. (pełne księgi)",
    "sp_cywilna": "sp_cywilna: spółka cywilna (KPiR, PIT płacą wspólnicy)",
}


#: Kody odmowy `core.config.wczytaj`, gdy plik ustawień NIE ISTNIEJE. Zepsuty plik
#: (`konfiguracja.zly_toml`) i inne odmowy configu mają własny ekran bez dróg
#: pierwszego startu: błąd jest w pliku, który trzeba poprawić.
_KODY_BRAKU_USTAWIEN = frozenset(
    {"konfiguracja.brak_pliku", "konfiguracja.plik_config_nie_istnieje"}
)


def _brak_ustawien(wyjatek: BaseException) -> bool:
    return isinstance(wyjatek, KonfiguracjaError) and wyjatek.kod in _KODY_BRAKU_USTAWIEN


def _naglowek_startu(wyjatek: BaseException) -> str:
    if isinstance(wyjatek, OknoError):
        return "Aplikacja nie może wystartować — brak kopii ksiąg z serwera."
    if _brak_ustawien(wyjatek):
        return "Aplikacja nie może wystartować — program nie ma jeszcze ustawień."
    if isinstance(wyjatek, KonfiguracjaError):
        return "Aplikacja nie może wystartować — config.toml zawiera błąd."
    return "Aplikacja nie może wystartować — baza danych jest niedostępna."


def _uszkodzenie_w_lancuchu(wyjatek: BaseException) -> bool:
    """Czy w łańcuchu przyczyn jest uszkodzenie bazy: `sqlite3.DatabaseError` poza `OperationalError`.

    `OperationalError` to zablokowana albo pełna baza, nie uszkodzony plik. Łańcuch idzie do końca, bo
    zrzut opakowuje błąd SQLite w `BackupError`, a ten ponownie w `BazaError`."""
    biezacy: BaseException | None = wyjatek
    while biezacy is not None:
        if isinstance(biezacy, sqlite3.DatabaseError) and not isinstance(biezacy, sqlite3.OperationalError):
            return True
        biezacy = biezacy.__cause__
    return False


def _nie_przywracaj_kopii(wyjatek: BaseException) -> bool:
    """Baza nowsza, zajęta, z nieudanym zrzutem albo nieudaną migracją nie jest uszkodzona: kopia nadpisałaby
    zdrowe dane. Brak pliku bazy (`baza.zniknieta`) to inna sytuacja: tam kopia ma sens.

    Częściowa migracja daje kroki odtworzenia, bo zrzut sprzed przebiegu jest w katalogu zrzutów. Zrzut przed
    migracją daje kroki tylko przy uszkodzeniu bazy w całym łańcuchu przyczyn; każdy inny powód to zakaz."""
    if isinstance(wyjatek, BazaError):
        if wyjatek.kod == "baza.zniknieta":
            return False
        if wyjatek.kod == "baza.migracja_czesciowa":
            return False
        if wyjatek.kod == "baza.zrzut_przed_migracja":
            return not _uszkodzenie_w_lancuchu(wyjatek)
        return True
    return isinstance(wyjatek, sqlite3.OperationalError)


def _kroki_startu(wyjatek: BaseException) -> tuple[str, str]:
    """Etykieta i treść kroków pod opisem. Brak configu, błędny config i niedostępna
    baza to różne sytuacje, więc różne procedury."""
    if isinstance(wyjatek, OknoError):
        return "Co sprawdzić:", _KROKI_PRACY_ZDALNEJ
    if _brak_ustawien(wyjatek):
        return "Jak zacząć:", _KROKI_PIERWSZEGO_STARTU
    if isinstance(wyjatek, KonfiguracjaError):
        return "Co poprawić:", _KROKI_BLEDNEGO_CONFIGU
    if _nie_przywracaj_kopii(wyjatek):
        return "Co zrobić:", _KROK_NIE_PRZYWRACAJ_KOPII
    return "Kroki odtworzenia:", _KROKI_ODTWORZENIA


def _wiersz_pliku(wyjatek: BaseException, sciezka_config: Path | None) -> str:
    """Ścieżka configu do szczegółów. Odmowa `zly_toml` niesie ją już w komunikacie,
    więc wtedy nie jest powtarzana."""
    if sciezka_config is None or str(sciezka_config) in str(wyjatek):
        return ""
    return f"\n\nPlik: {sciezka_config}"


def _rozpoznaj_przyczyne(wyjatek: BaseException, sciezka_config: Path | None = None) -> str:
    if isinstance(wyjatek, OknoError):
        return (
            "Okno pracuje na kopii ksiąg z serwera i nie mogło jej przygotować: "
            "bez połączenia nie ma z czego czytać.\n\n"
            f"Szczegóły: {wyjatek}"
        )
    if _brak_ustawien(wyjatek):
        return (
            "Program nie znalazł pliku config.toml, więc nie wie jeszcze, która "
            "firma i jaka baza mają być otwarte. Plik powstaje przy założeniu "
            "podmiotu albo wskazuje się istniejący."
            f"\n\nSzczegóły: {wyjatek}"
        )
    if isinstance(wyjatek, KonfiguracjaError):
        return (
            f"Nie udało się wczytać config.toml.{_wiersz_pliku(wyjatek, sciezka_config)}"
            f"\n\nSzczegóły: {wyjatek}"
        )
    if isinstance(wyjatek, BazaError):
        # Odmowy bazy (brak pliku, baza nowsza niż program, baza innego podmiotu) mówią same, co się stało.
        return f"Program nie otworzył bazy danych.\n\nSzczegóły: {wyjatek}"
    # `OperationalError` jest podklasą `DatabaseError`: zablokowana baza to nie uszkodzony plik.
    if isinstance(wyjatek, sqlite3.OperationalError):
        return (
            "SQLite nie może operować na pliku bazy — sprawdź uprawnienia "
            "do zapisu w katalogu dane/ i czy plik nie jest zablokowany "
            "przez inny proces (np. drugie uruchomienie programu).\n\n"
            f"Szczegóły: {wyjatek}"
        )
    if isinstance(wyjatek, sqlite3.DatabaseError):
        return (
            "Plik bazy danych istnieje, ale SQLite odmawia go otworzyć "
            "jako bazę — najpewniej jest uszkodzony (przerwany zapis, "
            "uszkodzenie dysku, plik podmieniony niekompletną kopią).\n\n"
            f"Szczegóły: {wyjatek}"
        )
    return f"Nierozpoznany błąd startu ({nazwa_bledu(wyjatek)}).\n\nSzczegóły: {wyjatek}"


def _katalog_wyznaczony_zmienna() -> Path | None:
    """Katalog, w którym następny start poszuka configu: rodzic pliku ze
    zmiennej `ELICZYDLO_CONFIG`, gdy ten plik nazywa się `config.toml` (tak
    nazywa go `zaloz_podmiot`). Inna nazwa albo brak zmiennej: `None`, a
    katalog wskazuje użytkownik."""
    wartosc = os.environ.get(ZMIENNA_SRODOWISKOWA_CONFIG)
    if not wartosc:
        return None
    sciezka = Path(wartosc)
    return sciezka.parent if sciezka.name == "config.toml" else None


def _opis_wyniku_zalozenia(wynik: inicjacja.WynikZalozenia) -> str:
    """To samo, co drukuje `eliczydlo podmiot zaloz`: co powstało i co zostaje
    człowiekowi. Lista czynności jest na ekranie, bo „gotowe” nie jest."""
    wiersze = [
        f"Podmiot założony: {wynik.entity_id}, {wynik.nazwa}",
        f"  forma prawna: {wynik.forma_prawna}",
        f"  katalog: {wynik.katalog}",
        f"  config: {wynik.plik_config}",
        f"  baza: {wynik.sciezka_bazy}",
        f"  migracje zastosowane: {len(wynik.migracje)}",
    ]
    if wynik.braki_konfiguracji:
        wiersze.append("\nPOLA DO UZUPEŁNIENIA w config.toml:")
        wiersze.extend(f"  {pole}" for pole in wynik.braki_konfiguracji)
    wiersze.append("\nCZYNNOŚCI, KTÓRYCH PROGRAM NIE WYKONA ZA CIEBIE:")
    wiersze.extend(
        f"  {numer}. {czynnosc}"
        for numer, czynnosc in enumerate(wynik.czynnosci_wlasciciela, start=1)
    )
    return "\n".join(wiersze)


class DialogNowegoPodmiotu(QDialog):
    """Formularz do adaptera `klienci.polecenia.zaloz_podmiot` (usługa `uslugi.inicjacja`), tej samej co
    `eliczydlo podmiot zaloz` (reguła 4: okno niczego nie liczy). Pola jak
    opcje polecenia i bez wartości domyślnych (reguła 5): forma prawna,
    NIP, nazwa i data rozpoczęcia są do wpisania, katalog jest wskazany
    zmienną `ELICZYDLO_CONFIG` albo wybrany przez użytkownika.

    Odmowa usługi zostaje w tym oknie jako tekst; nic nie powstaje na dysku,
    bo usługa odmawia przed pierwszym zapisem."""

    def __init__(self, katalog: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Załóż nowy podmiot")
        self.katalog = katalog
        self.wynik: inicjacja.WynikZalozenia | None = None

        self.forma = QComboBox()
        self.forma.addItem("(wybierz formę prawną)", None)
        for forma in FORMY_PRAWNE:
            self.forma.addItem(_OPISY_FORM.get(forma, forma), forma)
        self.nip = QLineEdit()
        self.nazwa = QLineEdit()
        self.data_rozpoczecia = QLineEdit()
        self.data_rozpoczecia.setPlaceholderText("RRRR-MM-DD")
        self.komunikat = QLabel("")
        self.komunikat.setWordWrap(True)
        self.komunikat.setProperty("rola", "blad")

        formularz = QFormLayout()
        formularz.addRow("Forma prawna", self.forma)
        formularz.addRow("NIP", self.nip)
        formularz.addRow("Nazwa", self.nazwa)
        formularz.addRow("Data rozpoczęcia działalności", self.data_rozpoczecia)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Załóż")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.accepted.connect(self.zaloz)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(QLabel(f"Katalog nowego podmiotu (musi być pusty): {katalog}"))
        uklad.addLayout(formularz)
        uklad.addWidget(self.komunikat)
        uklad.addWidget(przyciski)

    def zaloz(self) -> None:
        """Wołane przyciskiem „Załóż”: parsuje pola tak jak CLI i oddaje całą
        robotę usłudze."""
        try:
            data_rozpoczecia = date.fromisoformat(self.data_rozpoczecia.text().strip())
        except ValueError:
            self.komunikat.setText(
                f"Data rozpoczęcia {self.data_rozpoczecia.text()!r} nie jest datą w formacie RRRR-MM-DD."
            )
            return
        try:
            nip = inicjacja.normalizuj_nip(self.nip.text())
            wynik = klienci_polecenia.zaloz_podmiot(
                self.katalog,
                kontekst=core_kontekst.Kontekst.nowy(
                    entity_id=nip, source="gui", reason="podmiot zaloz"
                ),
                nip=nip,
                nazwa=self.nazwa.text(),
                data_rozpoczecia=data_rozpoczecia,
                forma_prawna=self.forma.currentData(),
            )
        except (BladProgramuError, OSError) as e:
            # Odmowa usługi (także config, którego TOML nie przeszedł) i błąd systemu plików
            # zostają w oknie jako tekst; wyjątek poza tą parą zabiłby okno przy kliknięciu.
            self.komunikat.setText(str(e))
            return
        logging.getLogger(LOGGER_NAZWA).info(
            "Założono podmiot %s, config: %s", wynik.entity_id, wynik.plik_config
        )
        self.wynik = wynik
        self.accept()


class EkranAwaryjny(QWidget):
    #: Plik configu, z którym okno ma spróbować wystartować: wskazany przez
    #: użytkownika albo świeżo założony. Ekran niczego nie wczytuje sam; robi to
    #: `aplikacja.uruchom`, to samo `core.config.wczytaj` co przy zwykłym starcie.
    config_wskazany = Signal(object)

    def __init__(
        self,
        wyjatek: BaseException,
        sciezka_log=None,
        parent=None,
        *,
        sciezka_config: Path | None = None,
    ) -> None:
        super().__init__(parent)
        if _brak_ustawien(wyjatek):
            self.setWindowTitle("Brak ustawień programu")
        elif isinstance(wyjatek, KonfiguracjaError):
            self.setWindowTitle("Błąd w config.toml")
        else:
            self.setWindowTitle("Baza danych niedostępna")

        # Jeden z czterech kanonicznych stanów `powloka.PustyStan`
        # (`STAN_ZABLOKOWANE`, ilustracja `awaria-odzyskiwanie`) —
        # ta ilustracja służy wyłącznie awarii startu, kopii i
        # odtworzeniu (`gui/zasoby.py`). Kroki
        # odtworzenia zostają OSOBNYM `QTextEdit` niżej (nie w `punkty`
        # tej klasy) — to wielozdaniowa, numerowana procedura, nie
        # jednoakapitowe wypunktowanie, jakie `PustyStan` zna.
        self._stan_awarii = powloka.PustyStan(
            powloka.STAN_ZABLOKOWANE,
            "awaria-odzyskiwanie",
            naglowek=_naglowek_startu(wyjatek),
            # Ścieżkę podaje wołający: odmowa z `wczytaj` jej nie niesie, a błąd
            # z otwartego już configu (np. brak `[baza]`) pojawia się później.
            opis=_rozpoznaj_przyczyne(wyjatek, sciezka_config),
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

        etykieta_krokow, tekst_krokow = _kroki_startu(wyjatek)
        kroki = QTextEdit()
        kroki.setReadOnly(True)
        kroki.setPlainText(tekst_krokow)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._stan_awarii)
        if _brak_ustawien(wyjatek):
            self._dodaj_drogi_pierwszego_uruchomienia(uklad)
        uklad.addWidget(QLabel(etykieta_krokow))
        uklad.addWidget(kroki)

        if sciezka_log is not None:
            log_info = QLabel(f"Pełny log: {sciezka_log}")
            log_info.setWordWrap(True)
            uklad.addWidget(log_info)

        przycisk_zamknij = QPushButton("Zamknij")
        przycisk_zamknij.setProperty("rola", "glowny")
        przycisk_zamknij.clicked.connect(self.close)
        uklad.addWidget(przycisk_zamknij)

    def _dodaj_drogi_pierwszego_uruchomienia(self, uklad: QVBoxLayout) -> None:
        """Brak configu to zwykle pierwsze uruchomienie, więc ekran daje dwie
        drogi zamiast samego opisu."""
        uklad.addWidget(QLabel("Pierwsze uruchomienie: wybierz jedną z dróg."))
        self.przycisk_wskaz = QPushButton("Wskaż istniejący config.toml…")
        self.przycisk_wskaz.clicked.connect(self._wskaz_config)
        self.przycisk_nowy = QPushButton("Załóż nowy podmiot…")
        self.przycisk_nowy.clicked.connect(self._zaloz_podmiot)
        uklad.addWidget(self.przycisk_wskaz)
        uklad.addWidget(self.przycisk_nowy)
        self.komunikat = QLabel("")
        self.komunikat.setWordWrap(True)
        uklad.addWidget(self.komunikat)
        self.wynik_zalozenia = QTextEdit()
        self.wynik_zalozenia.setReadOnly(True)
        self.wynik_zalozenia.setVisible(False)
        uklad.addWidget(self.wynik_zalozenia)
        self.przycisk_uruchom = QPushButton("Uruchom program z tym configiem")
        self.przycisk_uruchom.setVisible(False)
        uklad.addWidget(self.przycisk_uruchom)

    def pokaz_komunikat(self, tekst: str) -> None:
        self.komunikat.setText(tekst)

    def _wskaz_config(self) -> None:
        sciezka, _filtr = QFileDialog.getOpenFileName(
            self, "Wskaż config.toml", "", "config.toml (*.toml)"
        )
        if sciezka:
            self.config_wskazany.emit(Path(sciezka))

    def _zaloz_podmiot(self) -> None:
        katalog = _katalog_wyznaczony_zmienna()
        if katalog is None:
            wybrany = QFileDialog.getExistingDirectory(self, "Pusty katalog nowego podmiotu")
            if not wybrany:
                return
            katalog = Path(wybrany)
        dialog = DialogNowegoPodmiotu(katalog, self)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.wynik is None:
            return
        wynik = dialog.wynik
        self.wynik_zalozenia.setPlainText(_opis_wyniku_zalozenia(wynik))
        self.wynik_zalozenia.setVisible(True)
        self.przycisk_uruchom.setVisible(True)
        self.przycisk_nowy.setEnabled(False)
        self.przycisk_uruchom.clicked.connect(
            lambda: self.config_wskazany.emit(wynik.plik_config)
        )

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
