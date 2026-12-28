"""Ekran „Rozliczenie miesiąca — Kontrola" —
pierwszy z pięciu ekranów procesu rozliczenia miesiąca, jedyny mutujący.

## Czego ten ekran NIE jest

Nie ma na nim czterech kafli liczbowych
(„Kompletność dokumentów"/„Duplikaty"/„Daty, NIP i kwoty"/„VAT i KPiR"),
panelu porównania duplikatu, kart „Pozostałe blokery z ekranu Bank" i
paska siedmiu chevronów. Każdy z tych elementów wymaga adaptera, którego
dziś nie istnieje — leżą pod innymi funkcjami
usług (`uslugi.dokumenty.mozliwe_duplikaty_okresu`, `porownaj_duplikat`
DO DOPISANIA, `oznacz_duplikat`/`oznacz_nie_duplikat` DO DOPISANIA,
`uslugi.bank.nierozliczone_pozycje`), które nie są gotowe.
Ten ekran jest BRAMĄ krok 3: lista problemów tego
kroku (`StanRozliczenia.kroki[2].problemy` — dokładnie to samo pole,
którego pilnuje `uslugi.rozliczenie.oznacz_kontrole_zakonczona`), stan
tekstowy i jeden przycisk mutujący — dokładnie ten sam wzorzec „bramy",
który sprawdził się przy `gui/screens/zamkniecia.py`).

## Bramka przycisku = dokładnie warunek funkcji, nic więcej

`_ustaw_stan_przyciskow` gestuje „Oznacz kontrolę jako zakończoną"
wyłącznie warunkiem `not stan.kroki[2].problemy` — TYM SAMYM, który
sprawdza `oznacz_kontrole_zakonczona` (`RozliczenieError`, kod `rozliczenie.kontrola_niegotowa`).
Świadomie NIE dodaje własnego warunku „miesiąc zamknięty" ani „poza
zakresem księgi" — funkcja usługowa ich nie sprawdza (dziś wolno
oznaczyć kontrolę zakończoną nawet dla miesiąca już zamkniętego, bo to
tylko ślad w dzienniku, nie zapis do księgi), więc okno nie ma prawa być
w tym względzie surowsze niż CLI. Ta sama zasada obowiązuje
dla remanentu: sprawdzenie należy do warstwy domenowej, a okno
je tylko pokazuje — nie wynajduje własnego."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.rozliczenie import Problem, StanRozliczenia

_POL_STAN = "kontrola_miesiaca_stan"
_POL_ZAKONCZ = "kontrola_miesiaca_zakoncz"

_KOLUMNY = ("Priorytet", "Nr dokumentu", "Problem", "Działanie")


class EkranKontrolaMiesiaca(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._stan: StanRozliczenia | None = None

        self._naglowek = naglowek_ekranu("Rozliczenie miesiąca — Kontrola (krok 3 z 7)")

        self._pole_okres = QLineEdit()
        self._pole_okres.setPlaceholderText("RRRR-MM")
        self._przycisk_pokaz = QPushButton("Pokaż")
        self._przycisk_pokaz.clicked.connect(self._pokaz)

        pasek_okres = QHBoxLayout()
        pasek_okres.addWidget(QLabel("Okres:"))
        pasek_okres.addWidget(self._pole_okres)
        pasek_okres.addWidget(self._przycisk_pokaz)
        pasek_okres.addStretch()

        self._tabela_problemow = QTableWidget(0, len(_KOLUMNY))
        self._tabela_problemow.setHorizontalHeaderLabels(_KOLUMNY)
        self._tabela_problemow.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tabela_problemow.verticalHeader().setVisible(False)
        # Naprawa: `zastosuj_wyglad_tabeli` ustawia WSZYSTKIE
        # kolumny na `Interactive` i `SelectionMode` na `SingleSelection`
        # (`powloka.py`) — wołane PO trybach per kolumna/`NoSelection`
        # niżej kasowałoby oba z powrotem. Wzorzec `ksiegi_dziennik.py
        # :148-153`: najpierw wygląd, potem nadpisania, które MAJĄ wygrać.
        # Naprawa : `NoSelection` PIERWOTNIE stał PRZED tym
        # wywołaniem (przeoczone w — poprawiono wtedy tylko tryby
        # kolumn, nie SelectionMode) i był cofany z powrotem na
        # `SingleSelection`. Wzorzec `zamkniecie_krok7.py:270-274`.
        zastosuj_wyglad_tabeli(self._tabela_problemow)
        self._tabela_problemow.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        naglowek_tabeli = self._tabela_problemow.horizontalHeader()
        naglowek_tabeli.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_tabeli.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_tabeli.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        naglowek_tabeli.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)

        self._werdykt = QLabel()
        self._werdykt.setWordWrap(True)

        self._przycisk_zakoncz = QPushButton("Oznacz kontrolę jako zakończoną")
        self._przycisk_zakoncz.setEnabled(False)
        self._przycisk_zakoncz.clicked.connect(self._zakoncz_kontrole)

        # Karta „Kontrola — lista kontrolna" —
        # grupuje tabelę problemów, werdykt i przycisk mutujący pod jednym
        # tytułem, zamiast trzech osobnych elementów na gołym płótnie.
        self._karta_kontrola = Karta("Kontrola — lista kontrolna")
        self._karta_kontrola.dodaj(self._tabela_problemow, 1)
        self._karta_kontrola.dodaj(self._werdykt)
        self._karta_kontrola.dodaj(self._przycisk_zakoncz)

        # Stan 3:
        # zanim użytkownik wpisze okres i naciśnie „Pokaż" ani razu, ekran
        # pokazuje wyjaśnienie zamiast gołej, pustej tabeli — patrz
        # `powloka.PustyStan`.
        self._pusty_stan = PustyStan(
            STAN_INFORMACJA,
            "pusty-dokumenty",
            "Pierwsze uruchomienie",
            "Brak danych na ekranie „Kontrola”.",
            "To nie jest pusta tabela. Wpisz okres (RRRR-MM) powyżej i "
            "naciśnij „Pokaż”, żeby zobaczyć listę problemów blokujących "
            "zamknięcie i wysyłkę okresu.",
        )
        przycisk_pusty_cta = QPushButton("Wpisz okres, aby zacząć")
        przycisk_pusty_cta.clicked.connect(self._pole_okres.setFocus)
        self._pusty_stan.dodaj_przycisk(przycisk_pusty_cta, glowny=True)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(pasek_okres)
        uklad.addWidget(self._pusty_stan)
        uklad.addWidget(self._karta_kontrola, 1)
        uklad.addStretch()

        # Zasłona zajętości — zakrywa kontrolki
        # tego ekranu na czas zlecenia, tak samo jak na sąsiednich
        # ekranach procesu. Rodzicem jest `self`, widget trwały tak długo,
        # jak sam ekran — nie tymczasowy kontener, więc bez pułapki
        # „C++ object already deleted".
        self._zajetosc = NakladkaZajetosci(self)

        self._pokazano_wyniki(False)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_STAN, self._blad)
        router.zarejestruj(_POL_ZAKONCZ, self._blad)

    def _pokazano_wyniki(self, pokazano: bool) -> None:
        """Przełącza między `PustyStan` (nic jeszcze nie wczytano) a kartą
        z wynikami. Wołane przy pierwszej próbie odczytu i przy powrocie do
        stanu pierwotnego (zmiana podmiotu)."""
        self._pusty_stan.setVisible(not pokazano)
        self._karta_kontrola.setVisible(pokazano)

    # --- pobieranie danych ---

    def _okres(self) -> str | None:
        okres = self._pole_okres.text().strip()
        if not okres:
            QMessageBox.warning(self, "Brak danych", "Podaj okres (RRRR-MM).")
            return None
        return okres

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka programu wchodzi do pola okresu. Nic nie czyta: odczyt zleca `odswiez`."""
        self._pole_okres.setText(okres)

    def odswiez(self) -> None:
        if self._pole_okres.text().strip():
            self._pokaz()

    def _pokaz(self) -> None:
        okres = self._okres()
        if okres is None:
            return
        # Klik na „Pokaż" jest pierwszym działaniem właściciela na tym
        # ekranie — od tej chwili wynik (nawet błąd) idzie do karty, nie do
        # `PustyStan`, które opisuje wyłącznie stan SPRZED jakiejkolwiek
        # próby.
        self._pokazano_wyniki(True)
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_STAN, polecenia.pobierz_stan_rozliczenia_miesiaca, okres
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści widok NATYCHMIAST — wzorzec z pozostałych ekranów,
        patrz `zamkniecia.py`/`centrum_backup.py`."""
        self._stan = None
        self._tabela_problemow.setRowCount(0)
        self._werdykt.setText("")
        # Naprawa: odpowiedź w locie po zmianie podmiotu ginie w
        # `PowlokaEkranu` (rewizja się zmieniła, `_wynik_gotowy` ją
        # odrzuca) — nic już nie zdejmie zasłony za nas, trzeba tu.
        self._ustaw_zajety(False)
        self._pokazano_wyniki(False)
        self._ustaw_stan_przyciskow()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_STAN:
            self._pokaz_stan(wynik)  # type: ignore[arg-type]
            # Przyciski liczą się z `_stan`, a ten ustawia dopiero `_pokaz_stan`.
            self._ustaw_zajety(False)
        elif id_polecenia == _POL_ZAKONCZ:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self, "Kontrola zakończona", "Zapisano w dzienniku zdarzeń."
            )
            self._pokaz()

    def _pokaz_stan(self, stan: StanRozliczenia) -> None:
        self._stan = stan
        problemy: tuple[Problem, ...] = stan.kroki[2].problemy
        self._tabela_problemow.setRowCount(len(problemy))
        for wiersz, problem in enumerate(problemy):
            self._tabela_problemow.setItem(
                wiersz, 0, QTableWidgetItem(problem.priorytet)
            )
            self._tabela_problemow.setItem(
                wiersz, 1, QTableWidgetItem(problem.numer_dokumentu)
            )
            self._tabela_problemow.setItem(wiersz, 2, QTableWidgetItem(problem.opis))
            self._tabela_problemow.setItem(
                wiersz, 3, QTableWidgetItem(problem.etykieta_akcji)
            )

        if not problemy:
            self._werdykt.setText(f"Kontrola nie znalazła nieprawidłowości w {stan.okres}.")
        else:
            self._werdykt.setText(
                f"Rozwiąż {len(problemy)} "
                + ("problem" if len(problemy) == 1 else "problemy" if len(problemy) < 5 else "problemów")
                + ", aby zakończyć kontrolę."
            )

        self._ustaw_stan_przyciskow()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) nadpisywałby ten baner opisem stanu, który nie
        # dotyczy podmiotu widocznego już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if id_polecenia == _POL_STAN:
            # Stan 5: tabela i
            # werdykt sprzed TEGO zlecenia nie mogą zostać widoczne jako
            # aktualne — pusta tabela + brak zdania wyglądałaby dokładnie
            # jak stan 3 ("Kontrola nie znalazła nieprawidłowości"), czyli
            # twierdzenie ODWROTNE od prawdy ("stan nieznany, nie
            # potwierdzony jako czysty"). Krok 3 rozstrzyga, czy miesiąc
            # wolno zamknąć — pomylenie tych dwóch stanów tutaj czytałoby
            # się jak "nic nie blokuje", kiedy program po prostu nie wie.
            self._stan = None
            self._tabela_problemow.setRowCount(0)
            self._werdykt.setText(
                "Błąd odczytu — stan kontroli miesiąca jest nieznany, nie "
                "potwierdzony jako czysty. Napraw przyczynę błędu poniżej i "
                "naciśnij „Pokaż” ponownie."
            )
            self._ustaw_stan_przyciskow()
        pokaz_blad_domenowy(self, wyjatek)

    # --- stan przycisków ---

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        stan = self._stan
        mozna_zakonczyc = not zajety and stan is not None and not stan.kroki[2].problemy
        self._przycisk_zakoncz.setEnabled(mozna_zakonczyc)
        self._przycisk_zakoncz.setToolTip(
            ""
            if mozna_zakonczyc or stan is None
            else f"Rozwiąż {len(stan.kroki[2].problemy)} problemów, aby zakończyć kontrolę."
        )
        self._przycisk_pokaz.setEnabled(not zajety)
        self._pole_okres.setEnabled(not zajety)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zajetosc.pokaz("Wczytywanie…")
        else:
            self._zajetosc.ukryj()

    # --- akcje ---

    def _zakoncz_kontrole(self) -> None:
        stan = self._stan
        if stan is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAKONCZ,
            polecenia.oznacz_kontrole_zakonczona,
            stan.okres,
            opis=f"Oznaczenie kontroli miesiąca {stan.okres} jako zakończonej.",
        )
