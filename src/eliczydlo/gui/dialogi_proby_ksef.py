"""Rozstrzyganie przerwanych wysyłek do KSeF z poziomu ekranu Faktury
sprzedaży — droga, której dotąd nie było w oknie w ogóle, tylko w
wierszu poleceń (`ksef proby`, `ksef rozstrzygnij[-recznie]`).

Przerwana próba wysyłki (wiersz `proba_wysylki_ksef` bez zakończenia —
`ksef.proba`) blokuje wysyłkę swojej faktury, dopóki ktoś jej nie
zamknie: program nie wie, czy dokument doszedł do KSeF, czy nie.
Właściciel firmy pracujący w oknie, bez dostępu do wiersza poleceń, nie
miał dotąd jak tego odblokować.

Warstwa usług (`uslugi.ksef.otwarte_proby/rozstrzygnij_probe
/rozstrzygnij_probe_recznie`) jest już gotowa i niczego tu nie zmienia —
ten moduł tylko woła ją przez wątek roboczy (`gui.polecenia`
planu: wątek interfejsu nigdy nie dotyka bazy).

Dwie klasy:

- `PrzerwaneWysylkiDialog` — lista otwartych prób + dwie akcje na
  zaznaczonej: "Zapytaj KSeF" (`rozstrzygnij_probe` — trzy możliwe
  wyniki: doszła / nie doszła / NIE ROZSTRZYGNIĘTO, i to trzecie nie
  wolno pokazać jako "nie doszła" — `ksef.rozstrzygnij` docstring:
  "błędne nie_doszla powoduje ponowną wysyłkę [...] czyli duplikat w
  rejestrze krajowym") i "Zapisz stan z aplikacji KSeF" (otwiera
  `ZapiszStanRecznieDialog`).

- `ZapiszStanRecznieDialog` — formularz + ostrzeżenie widoczne przez
  cały czas (wzorzec `dialogi_faktury.PotwierdzenieWysylkiDialog`: to
  jest wystarczające "potwierdzenie z ostrzeżeniem" dla operacji
  nieodwracalnej, bez drugiego, zagnieżdżonego okna) — wymaga
  uzasadnienia (puste = odmowa) i numeru KSeF przy "doszła" (puste =
  odmowa), zanim przycisk zatwierdzający cokolwiek zrobi.

## Stan 6 (usługa zewnętrzna niedostępna)

Zasada: dane lokalne zostają
widoczne, wyszarza się WYŁĄCZNIE to, co wymaga sieci. Z trzech poleceń
tego dialogu sieci wymaga TYLKO `_POL_ZAPYTAJ` — `_POL_LISTA` i
`_POL_ZAPISZ_RECZNIE` chodzą po lokalnej bazie.

Stan 6 przychodzi tu **WYNIKIEM, nie wyjątkiem** — i to jest zmierzone,
nie założone. `ksef.rozstrzygnij.rozstrzygnij` łapie KAŻDY wyjątek
rozmowy z KSeF (`except Exception`) i zwraca `wynik="nierozstrzygniete"`,
bo dla warstwy domenowej brak łącza i odpowiedź niejednoznaczna znaczą
dokładnie to samo: „nadal nie wiem", nigdy „nie doszła". Gałąź na
`httpx.TransportError` w `_blad` byłaby tu więc martwym kodem. Ekran
odróżnia oba przypadki po polu `WynikRozstrzygniecia.usluga_nieosiagalna`,
istniejącym właśnie po to — nie po szukaniu nazw klas
wyjątków w wolnym tekście `powod`.

Dwa przypadki, dwa różne następne kroki dla właściciela: „poczekaj, aż
wróci łącze" kontra „KSeF odpowiedział, ale nie o tej fakturze — sprawdź
ją ręcznie".

**„Zapisz stan z aplikacji KSeF" zostaje czynny** — i to nie jest
przeoczenie, tylko sedno. Ręczne rozstrzygnięcie jest dokładnie tą
ścieżką, która istnieje NA WYPADEK, gdy automat nie ma jak zapytać:
właściciel odczytuje stan faktury w przeglądarce, na stronie KSeF, i
przepisuje go tutaj. Wyszarzenie go zabrałoby jedyne wyjście z sytuacji,
w której właśnie się znalazł.

**„Zapytaj KSeF" też zostaje czynny** — świadome odstępstwo od
`screens/faktury_zakup.py`, gdzie przycisk sieciowy gaśnie. Tam gaśnie
PULL, a osobny „Odśwież" niesie gest „spróbuj ponownie". Tutaj ten sam
przycisk JEST gestem ponowienia, a samo zapytanie to odczyt bez skutków
ubocznych (niczego nie zapisuje — patrz `_nierozstrzygniete`). Zgaszenie
go zabrałoby właścicielowi lekarstwo, nie chroniąc go przed niczym.
Zasada „wyszarza się to, co wymaga sieci" celuje w akcje, które
bez sieci zawiodą albo staną się niebezpieczne; ponowienie nieszkodliwego
odczytu nie jest ani jednym, ani drugim.

Zdanie stanu 6 znika dopiero przy NASTĘPNYM zapytaniu (`_zapytaj_ksef`
czyści je na wejściu). Świadomie nie przy odświeżeniu listy ani przy
zmianie zaznaczenia: `_odswiez` biegnie automatycznie zaraz po
nieudanym zapytaniu, a `_ustaw_wiersze` samo woła `_selekcja_zmieniona` —
czyszczenie w którymkolwiek z tych miejsc skasowałoby komunikat ułamek
sekundy po tym, jak się pojawił."""

from __future__ import annotations

import sqlite3

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia, powloka
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.ksef.proba import dostala_duplikat
from eliczydlo.ksef.rozstrzygnij import WynikRozstrzygniecia
from eliczydlo.uslugi.ksef import (
    UzupelnienieKolumny3,
    WynikRozstrzygnieciaProby,
    opis_ksiegi_po_doszlej,
)

_POL_LISTA = "proby_ksef_lista"
_POL_ZAPYTAJ = "proby_ksef_zapytaj"
_POL_ZAPISZ_RECZNIE = "proby_ksef_zapisz_recznie"
_POL_ODRZUC_ZAJETY = "proby_ksef_odrzuc_zajety"

_NAGLOWKI = ("Faktura", "Środowisko", "Rozpoczęto", "Szczegóły błędu")


def akapit_o_ksiedze(kpir: UzupelnienieKolumny3) -> str:
    """Akapit okna po „doszła”: zdania z `opis_ksiegi_po_doszlej`, z odstępem."""
    opis = opis_ksiegi_po_doszlej(kpir)
    return f"\n\n{opis}" if opis else ""


class ZapiszStanRecznieDialog(QDialog):
    """Formularz ręcznego rozstrzygnięcia — droga awaryjna na wypadek,
    gdy KSeF nie odpowiada, a termin goni (`ksef.rozstrzygnij
    .rozstrzygnij_recznie` docstring). Zwraca wynik przez `doszla`,
    `uzasadnienie`, `nr_ksef` po `exec == Accepted`."""

    def __init__(self, numer_faktury: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Zapisz stan z aplikacji KSeF — faktura {numer_faktury}")

        ostrzezenie = powloka.Banner(
            powloka.STAN_ZABLOKOWANE,
            "Co zrobi program",
            "UWAGA: ten zapis wpisuje stan faktury do księgi NA PODSTAWIE TEGO, CO "
            "ZASTAŁEŚ W APLIKACJI KSeF — nie na podstawie odpowiedzi KSeF. Użyj "
            "tylko wtedy, gdy faktycznie sprawdziłeś fakturę samodzielnie po "
            "stronie KSeF. Uzasadnienie jest obowiązkowe — to jedyny ślad, na "
            "jakim ktoś kiedyś odtworzy tę decyzję.",
        )
        ostrzezenie.setObjectName("recznie_ostrzezenie")

        self._radio_doszla = QRadioButton("Faktura DOSZŁA do KSeF")
        self._radio_nie_doszla = QRadioButton("Faktury NIE MA w KSeF")
        self._grupa_wynik = QButtonGroup(self)
        self._grupa_wynik.addButton(self._radio_doszla)
        self._grupa_wynik.addButton(self._radio_nie_doszla)

        self._pole_nr_ksef = QLineEdit()
        self._pole_nr_ksef.setPlaceholderText("Numer KSeF widoczny w aplikacji KSeF")
        self._pole_nr_ksef.setEnabled(False)
        self._etykieta_nr_ksef = QLabel("Numer KSeF:")
        self._etykieta_nr_ksef.setEnabled(False)
        self._radio_doszla.toggled.connect(self._etykieta_nr_ksef.setEnabled)
        self._radio_doszla.toggled.connect(self._pole_nr_ksef.setEnabled)

        self._pole_uzasadnienie = QLineEdit()
        self._pole_uzasadnienie.setPlaceholderText(
            "Co dokładnie sprawdziłeś i gdzie — trafi do dziennika zdarzeń"
        )

        wiersz_nr_ksef = QHBoxLayout()
        wiersz_nr_ksef.addWidget(self._etykieta_nr_ksef)
        wiersz_nr_ksef.addWidget(self._pole_nr_ksef)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przycisk_zapisz = self._przyciski.button(QDialogButtonBox.StandardButton.Ok)
        przycisk_zapisz.setText("Zapisz stan")
        # Rola czerwonego przycisku jest zastrzeżona dla
        # `dialogi.OknoPotwierdzenia`. Ten dialog nie może z niej
        # dziedziczyć: `_przyciski` musi zostać `QDialogButtonBox`
        # (kontrakt testów `test_zapisz_recznie_*`, które szukają guzika
        # przez `dialog._przyciski.button(QDialogButtonBox.StandardButton
        # .Ok)`) — ostrzeżenie powyżej niesie ten sam ciężar co czerwień.
        przycisk_zapisz.setProperty("rola", "glowny")
        self._przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        # Domyślny fokus na "Anuluj" — ten sam bezpiecznik co przy wysyłce
        # faktury (`PotwierdzenieWysylkiDialog`): operacja nieodwracalna
        # (wpis do dziennika i, przy "doszła", zmiana statusu faktury)
        # nie powinna wyzwolić się przypadkowym Enterem.
        self._przyciski.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        self._przyciski.button(QDialogButtonBox.StandardButton.Cancel).setFocus()
        self._przyciski.accepted.connect(self._sprobuj_zatwierdzic)
        self._przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(ostrzezenie)
        uklad.addWidget(self._radio_doszla)
        uklad.addLayout(wiersz_nr_ksef)
        uklad.addWidget(self._radio_nie_doszla)
        uklad.addWidget(QLabel("Uzasadnienie:"))
        uklad.addWidget(self._pole_uzasadnienie)
        uklad.addWidget(self._przyciski)

    def _sprobuj_zatwierdzic(self) -> None:
        """Waliduje PRZED zamknięciem dialogu — puste uzasadnienie albo
        brak numeru KSeF przy "doszła" to odmowa zapisu, okno zostaje
        otwarte, żeby dało się poprawić."""
        if not self._radio_doszla.isChecked() and not self._radio_nie_doszla.isChecked():
            QMessageBox.warning(
                self, "Brak wyboru", "Wybierz, czy faktura doszła do KSeF, czy nie."
            )
            return
        if not self.uzasadnienie():
            QMessageBox.warning(
                self,
                "Brak uzasadnienia",
                "Uzasadnienie jest obowiązkowe — puste pole oznacza odmowę zapisu.",
            )
            return
        if self._radio_doszla.isChecked() and not self.nr_ksef():
            QMessageBox.warning(
                self,
                "Brak numeru KSeF",
                "Uznanie faktury za doszłą wymaga numeru KSeF widocznego w aplikacji KSeF.",
            )
            return
        self.accept()

    def doszla(self) -> bool:
        return self._radio_doszla.isChecked()

    def uzasadnienie(self) -> str:
        return self._pole_uzasadnienie.text().strip()

    def nr_ksef(self) -> str | None:
        """Numer tylko przy „Faktura DOSZŁA”. Pole jest wyłączone przy „NIE MA”, ale może mieć tekst
        wpisany przed zmianą wyboru. Usługa odmawia numeru przy „nie doszła”, więc okno go nie wysyła."""
        if not self._radio_doszla.isChecked():
            return None
        tekst = self._pole_nr_ksef.text().strip()
        return tekst or None


class PrzerwaneWysylkiDialog(QDialog):
    #: Emitowany po KAŻDYM rozstrzygnięciu, które zamknęło próbę
    #: (doszła/nie doszła) — ekran listy faktur nasłuchuje i odświeża
    #: się, tak samo jak
    #: `KreatorFakturyDialog.faktura_wystawiona`.
    rozstrzygnieto = Signal()

    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        parent: QWidget | None = None,
        *,
        http_klient_testowy: object | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        #: Powłoka okna — wiązana LENIWIE, przy pierwszym
        #: zleceniu (patrz `dialogi.PowlokaEkranu`). Od tej pory każde
        #: zlecenie idzie przez `self._kontekst.wyslij(self._watek, ...)`
        #: zamiast `self._watek.wykonaj`, a każda odpowiedź jest
        #: sprawdzana `przyjmij` — inaczej wynik zlecony dla podmiotu A
        #: wpadałby do dialogu otwartego nad podmiotem B. Czwarty argument
        #: (`na_zmiane_podmiotu`) jest tu celowo pominięty — ten dialog
        #: jest MODALNY (`exec`), więc dopóki jest otwarty, użytkownik
        #: nie ma jak sięgnąć do listy podmiotów w nagłówku okna; nie ma
        #: czego czyścić, a podłączanie sygnału do dialogu, który zaraz
        #: dostanie `deleteLater`, dokładałoby połączenie do sprzątania.
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip)
        # Punkt wstrzyknięcia klienta HTTP dla testów — ten sam wzorzec
        # co `KreatorFakturyDialog.__init__`; produkcyjnie zawsze `None`
        # (prawdziwa sieć).
        self._http = http_klient_testowy
        self._proby: list[sqlite3.Row] = []
        #: Stan 6 — KSeF nie odpowiedział na zapytanie o stan próby.
        #: Dotyczy WYŁĄCZNIE `_przycisk_zapytaj`; patrz docstring modułu.
        self._ksef_niedostepny = False

        self.setWindowTitle("Przerwane wysyłki do KSeF")
        self.resize(720, 420)

        self._tabela = QTableWidget(0, len(_NAGLOWKI))
        self._tabela.setHorizontalHeaderLabels(_NAGLOWKI)
        # PRZED trybem per kolumna niżej — `zastosuj_wyglad_tabeli`
        # ustawia tryb WSZYSTKICH sekcji nagłówka na `Interactive`
        # (`powloka.py`), więc wołane po nadpisałoby tryb kolumny "Szczegóły
        # błędu".
        powloka.zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )

        # Stan 6 — zdanie zamiast okna błędu. Osobne od `_etykieta_status`,
        # bo tamta niesie ulotny komunikat „Pytanie KSeF o fakturę …",
        # kasowany przy każdym `_ustaw_zajety`.
        self._etykieta_siec = QLabel()
        self._etykieta_siec.setWordWrap(True)
        self._etykieta_siec.setObjectName("proby_ksef_niedostepny")
        self._etykieta_status = QLabel()
        self._etykieta_status.setObjectName("proby_ksef_status")

        self._przycisk_zapytaj = QPushButton("Zapytaj KSeF")
        self._przycisk_zapytaj.setToolTip(
            "Pyta KSeF, czy faktura z zaznaczonej próby u niego jest. Gdy KSeF nie "
            "odpowie jednoznacznie, próba zostaje otwarta — nic nie jest zapisywane."
        )
        self._przycisk_zapisz_recznie = QPushButton("Zapisz stan z aplikacji KSeF")
        self._przycisk_zajety = QPushButton("Numer zajęty przez inny dokument")
        self._przycisk_zajety.setToolTip(
            "Dla próby, którą KSeF odrzucił kodem 440 (duplikat). Gdy pod numerem faktury jest w KSeF "
            "INNY dokument, faktura zostaje odrzucona i wystawiasz fakturę zastępczą z nowym numerem."
        )
        self._przycisk_zapytaj.setEnabled(False)
        self._przycisk_zapisz_recznie.setEnabled(False)
        self._przycisk_zajety.setEnabled(False)
        self._przycisk_zamknij = QPushButton("Zamknij")

        pasek = QHBoxLayout()
        pasek.addWidget(self._przycisk_zapytaj)
        pasek.addWidget(self._przycisk_zapisz_recznie)
        pasek.addWidget(self._przycisk_zajety)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_zamknij)

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            QLabel(
                "Każda z tych prób blokuje wysyłkę swojej faktury — program nie wie, "
                "czy tamta wysyłka doszła."
            )
        )
        uklad.addWidget(self._tabela)
        uklad.addWidget(self._etykieta_siec)
        uklad.addWidget(self._etykieta_status)
        # PDF odświeżony na serwerze (tryb zdalny): pobranie do katalogu podręcznego i otwarcie.
        self._panel_pdf = PanelPlikowSerwera(watek, self, nazwa_rodzaju="PDF")
        self._panel_pdf.setObjectName("proby_ksef_pdf_serwera")
        uklad.addWidget(self._panel_pdf)
        uklad.addLayout(pasek)

        self._tabela.itemSelectionChanged.connect(self._selekcja_zmieniona)
        self._przycisk_zapytaj.clicked.connect(self._zapytaj_ksef)
        self._przycisk_zapisz_recznie.clicked.connect(self._zapisz_recznie)
        self._przycisk_zajety.clicked.connect(self._odrzuc_numer_zajety)
        self._przycisk_zamknij.clicked.connect(self.accept)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_LISTA, self._blad)
        router.zarejestruj(_POL_ZAPYTAJ, self._blad)
        router.zarejestruj(_POL_ZAPISZ_RECZNIE, self._blad)
        router.zarejestruj(_POL_ODRZUC_ZAJETY, self._blad)
        # Dialog o życiu krótszym niż aplikacja, otwierany wielokrotnie z
        # ekranu (`EkranFakturySprzedazy._otworz_przerwane_wysylki`) z
        # tymi samymi stałymi `_POL_*` — bez wyrejestrowania ponowne
        # otwarcie rzuciłoby `ValueError` (patrz `RouterBledow.zarejestruj`).
        self.finished.connect(self._wyrejestruj_bledy)

        self._odswiez()

    # --- odczyt listy ---

    def _odswiez(self) -> None:
        # ŚWIADOMIE bez czyszczenia stanu 6 — patrz docstring modułu: ta
        # metoda biegnie automatycznie zaraz po nieudanym zapytaniu.
        self._kontekst.wyslij(
            self._watek, _POL_LISTA, polecenia.pobierz_otwarte_proby_ksef
        )

    def _ustaw_wiersze(self, proby: list[sqlite3.Row]) -> None:
        self._proby = proby
        self._tabela.setRowCount(len(proby))
        for wiersz, proba in enumerate(proby):
            self._tabela.setItem(
                wiersz, 0, QTableWidgetItem(f"{proba['numer']} (status: {proba['status_faktury']})")
            )
            self._tabela.setItem(wiersz, 1, QTableWidgetItem(proba["srodowisko"]))
            self._tabela.setItem(wiersz, 2, QTableWidgetItem(proba["rozpoczeto_ts"]))
            self._tabela.setItem(wiersz, 3, QTableWidgetItem(proba["szczegoly"] or ""))
        self._selekcja_zmieniona()

    def _zaznaczona_proba(self) -> sqlite3.Row | None:
        indeksy = self._tabela.selectionModel().selectedRows()
        if not indeksy:
            return None
        return self._proby[indeksy[0].row()]

    def _zaznaczona_duplikat(self) -> bool:
        proba = self._zaznaczona_proba()
        return proba is not None and dostala_duplikat(proba)

    def _selekcja_zmieniona(self) -> None:
        zaznaczono = self._zaznaczona_proba() is not None
        self._przycisk_zapytaj.setEnabled(zaznaczono)
        self._przycisk_zapisz_recznie.setEnabled(zaznaczono)
        self._przycisk_zajety.setEnabled(self._zaznaczona_duplikat())

    # --- akcje ---

    def _zapytaj_ksef(self) -> None:
        proba = self._zaznaczona_proba()
        if proba is None:
            return
        # Jedyne miejsce zdejmujące zdanie stanu 6 — nowe zapytanie jest
        # jawnym gestem właściciela „spróbuj ponownie" (docstring modułu).
        self._wyczysc_ksef_niedostepny()
        self._ustaw_zajety(True, f"Pytanie KSeF o fakturę {proba['numer']}…")
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPYTAJ,
            polecenia.rozstrzygnij_probe_ksef,
            proba["proba_id"],
            opis=f"Zapytanie KSeF o przerwaną wysyłkę faktury {proba['numer']}",
            client=self._http,
        )

    def _zapisz_recznie(self) -> None:
        proba = self._zaznaczona_proba()
        if proba is None:
            return
        formularz = ZapiszStanRecznieDialog(proba["numer"], parent=self)
        if formularz.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True, f"Zapisywanie stanu faktury {proba['numer']}…")
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPISZ_RECZNIE,
            potwierdzone_w_dialogu(self._watek, polecenia.rozstrzygnij_probe_ksef_recznie),
            proba["proba_id"],
            opis=f"Ręczne rozstrzygnięcie przerwanej wysyłki faktury {proba['numer']}",
            doszla=formularz.doszla(),
            uzasadnienie=formularz.uzasadnienie(),
            nr_ksef=formularz.nr_ksef(),
        )

    def _odrzuc_numer_zajety(self) -> None:
        """Próba z 440: pod numerem faktury jest w KSeF inny dokument. Zanim zapis pójdzie, właściciel
        potwierdza to przyciskiem i wpisuje uzasadnienie; program niczego nie zgaduje."""
        proba = self._zaznaczona_proba()
        if proba is None or not dostala_duplikat(proba):
            return
        odpowiedz = QMessageBox.question(
            self,
            "Numer zajęty przez inny dokument",
            f"Odrzucasz fakturę {proba['numer']} jako numer zajęty przez INNY dokument w KSeF.\n\n"
            "Zrób to tylko wtedy, gdy w aplikacji KSeF sprawdziłeś, że pod tym numerem jest inna faktura. "
            "Faktura nie zostanie przyjęta; fakturę zastępczą wystawisz z nowym numerem.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        uzasadnienie, ok = QInputDialog.getText(
            self,
            "Uzasadnienie",
            "Co dokładnie sprawdziłeś w aplikacji KSeF i gdzie (trafi do dziennika zdarzeń):",
        )
        if not ok or not uzasadnienie.strip():
            return
        self._ustaw_zajety(True, f"Odrzucanie numeru faktury {proba['numer']}…")
        self._kontekst.wyslij(
            self._watek,
            _POL_ODRZUC_ZAJETY,
            potwierdzone_w_dialogu(self._watek, polecenia.odrzuc_numer_zajety),
            proba["proba_id"],
            opis=f"Odrzucenie faktury {proba['numer']} jako numer zajęty przez inny dokument",
            uzasadnienie=uzasadnienie.strip(),
        )

    def _ustaw_zajety(self, zajety: bool, komunikat: str = "") -> None:
        # Oba przyciski ŚWIADOMIE bez `self._ksef_niedostepny` — patrz
        # docstring modułu: ponowienie zapytania jest lekarstwem, a ręczne
        # rozstrzygnięcie jedynym wyjściem, gdy automat nie ma jak zapytać.
        self._przycisk_zapytaj.setEnabled(
            not zajety and self._zaznaczona_proba() is not None
        )
        self._przycisk_zapisz_recznie.setEnabled(
            not zajety and self._zaznaczona_proba() is not None
        )
        self._przycisk_zajety.setEnabled(not zajety and self._zaznaczona_duplikat())
        self._etykieta_status.setText(komunikat)

    def _ustaw_ksef_niedostepny(self, powod: str) -> None:
        self._ksef_niedostepny = True
        self._etykieta_siec.setText(powod)

    def _wyczysc_ksef_niedostepny(self) -> None:
        self._ksef_niedostepny = False
        self._etykieta_siec.setText("")

    # --- routing wyników wątku roboczego ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem do interfejsu (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_LISTA:
            self._ustaw_wiersze(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZAPYTAJ:
            self._ustaw_zajety(False)
            self._pokaz_wynik_zapytania(wynik)  # type: ignore[arg-type]
            self._odswiez()
        elif id_polecenia == _POL_ZAPISZ_RECZNIE:
            self._ustaw_zajety(False)
            self._pokaz_wynik_zapisu_recznego(wynik)  # type: ignore[arg-type]
            self._odswiez()
        elif id_polecenia == _POL_ODRZUC_ZAJETY:
            self._ustaw_zajety(False)
            self._pokaz_wynik_odrzucenia_zajetego(wynik)  # type: ignore[arg-type]
            self._odswiez()

    def _akapit_o_wizualizacji(self, wynik: WynikRozstrzygnieciaProby) -> str:
        """Odmowa odświeżenia PDF-u musi być widoczna. Jej skutkiem jest
        wizualizacja, która nadal twierdzi, że faktura nie ma numeru KSeF —
        a to ten plik idzie do kontrahenta."""
        w = wynik.wizualizacja
        if w.zapisano:
            pdf = opis_pliku(w.sciezka, tryb_zdalny=self._watek.tryb_zdalny) if w.sciezka else w.sciezka
            return f"\n\nPDF odświeżony numerem KSeF:\n{pdf}"
        if w.powod_odmowy:
            return f"\n\nUWAGA — PDF NIE ZOSTAŁ ODŚWIEŻONY:\n{w.powod_odmowy}"
        return ""

    def _ustaw_pdf_serwera(self, wynik: WynikRozstrzygnieciaProby) -> None:
        w = wynik.wizualizacja
        self._panel_pdf.ustaw_pliki([w.sciezka] if w.zapisano and w.sciezka else [])

    def _pokaz_wynik_zapytania(self, wynik: WynikRozstrzygnieciaProby) -> None:
        r = wynik.rozstrzygniecie
        self._ustaw_pdf_serwera(wynik)
        #: bliźniak /, ten sam mechanizm — `ostrzezenia_bezpieczenstwa`
        # jedzie w `WynikRozstrzygniecia` od (usunięty stamtąd `print` w
        # `core/sekrety.py`), a CLI je już wypisuje
        # (`__main__.py::_polecenie_ksef_rozstrzygnij`). Zapytanie do KSeF już
        # się WYKONAŁO, więc to OSTRZEŻENIE, nigdy blokada. `_pokaz_wynik_
        # zapisu_recznego` NIE dostaje tego bloku — ta ścieżka nigdy nie
        # uwierzytelnia, `ostrzezenia_bezpieczenstwa` tam zawsze jest puste
        # (patrz `ksef/rozstrzygnij.py::rozstrzygnij_recznie`).
        if r.ostrzezenia_bezpieczenstwa:
            QMessageBox.warning(
                self,
                "Ostrzeżenie o sekretach",
                "\n\n".join(r.ostrzezenia_bezpieczenstwa),
            )
        if r.wynik == "doszla":
            QMessageBox.information(
                self,
                "Faktura jest w KSeF",
                f"Faktura {r.numer} JEST w KSeF — numer {r.nr_ksef}.\n\n{r.powod}\n\n"
                "Próba zamknięta, faktura oznaczona jako przyjęta."
                + self._akapit_o_wizualizacji(wynik)
                + akapit_o_ksiedze(wynik.kpir),
            )
            self.rozstrzygnieto.emit()
        elif r.wynik == "nie_doszla":
            QMessageBox.information(
                self,
                "Faktury nie ma w KSeF",
                f"Faktury {r.numer} NIE MA w KSeF.\n\n{r.powod}\n\n"
                "Próba zamknięta — fakturę można wysłać ponownie.",
            )
            self.rozstrzygnieto.emit()
        elif r.usluga_nieosiagalna:
            # Stan 6 (usługa zewnętrzna niedostępna) — podprzypadek
            # `nierozstrzygniete`, w którym KSeF w ogóle nie odpowiedział.
            # Zdanie na ekranie ZAMIAST okna: dane lokalne zostają
            # widoczne, a modalne okno przesłoniłoby tabelę
            # otwartych prób — czyli dokładnie to, po co właściciel tu
            # przyszedł, i to, z czego ma przepisać numer faktury do
            # ręcznego rozstrzygnięcia. `rozstrzygnieto` celowo NIE
            # emitowane: nic nie zostało zapisane.
            self._ustaw_ksef_niedostepny(
                f"KSeF nie odpowiada — nie udało się zapytać o stan faktury "
                f"{r.numer}. Nic NIE zostało zmienione: próba nadal jest otwarta, "
                "a faktura nadal zablokowana. Lista poniżej pochodzi z lokalnej "
                "bazy i pozostaje aktualna. Spróbuj ponownie, gdy wróci "
                "połączenie, albo — jeśli nie możesz czekać — sprawdź fakturę w "
                "aplikacji KSeF w przeglądarce i użyj „Zapisz stan z aplikacji "
                f"KSeF”, który działa bez sieci.\n\nSzczegóły: {r.powod}"
            )
        else:
            # `nierozstrzygniete` mimo że KSeF ODPOWIEDZIAŁ — NIE WOLNO
            # pokazać jako "nie doszła" (`ksef.rozstrzygnij` docstring:
            # błędne `nie_doszla` daje duplikat w rejestrze krajowym). Nic
            # nie zostało zapisane, próba zostaje otwarta — `rozstrzygnieto`
            # celowo NIE emitowane. Tu okno JEST na miejscu: usługa działa,
            # więc to jednorazowa wiadomość o tej fakturze, nie trwały stan
            # ekranu.
            QMessageBox.warning(
                self,
                "Nie rozstrzygnięto",
                f"NIE ROZSTRZYGNIĘTO stanu faktury {r.numer}.\n\n{r.powod}\n\n"
                "Nic nie zostało zmienione: próba nadal jest otwarta, a faktura "
                "nadal zablokowana. Spróbuj ponownie za chwilę albo, jeśli nie "
                "możesz czekać, sprawdź fakturę w aplikacji KSeF i użyj "
                "„Zapisz stan z aplikacji KSeF”.",
            )

    def _pokaz_wynik_zapisu_recznego(self, wynik: WynikRozstrzygnieciaProby) -> None:
        r = wynik.rozstrzygniecie
        self._ustaw_pdf_serwera(wynik)
        tresc = (
            f"Zapisano ręczne rozstrzygnięcie próby (faktura {r.numer}): "
            + ("faktura JEST w KSeF." if r.wynik == "doszla" else "faktury NIE MA w KSeF.")
            + "\n\nW dzienniku zdarzeń zapisane jako rozstrzygnięcie RĘCZNE — "
            "odróżnialne od zapytania do KSeF."
        )
        if r.wynik == "doszla":
            tresc += f"\nNumer KSeF: {r.nr_ksef}"
            tresc += self._akapit_o_wizualizacji(wynik)
            tresc += akapit_o_ksiedze(wynik.kpir)
        QMessageBox.information(self, "Zapisano", tresc)
        self.rozstrzygnieto.emit()

    def _pokaz_wynik_odrzucenia_zajetego(self, wynik: WynikRozstrzygniecia) -> None:
        uwagi = [
            f"Faktura {wynik.numer} odrzucona: numer jest zajęty przez inny dokument w KSeF.",
            "Próba zamknięta. Wystaw fakturę zastępczą z nowym numerem (zastępuje tę fakturę).",
        ]
        if wynik.storno_nieudane:
            uwagi.append(f"NIE UDAŁO SIĘ zdjąć ujęcia: {wynik.storno_nieudane}")
        if wynik.blad_eksportu:
            uwagi.append(f"Eksport nie przeszedł: {wynik.blad_eksportu}")
        QMessageBox.information(self, "Faktura odrzucona", "\n\n".join(uwagi))
        self.rozstrzygnieto.emit()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        self._ustaw_zajety(False)
        # Stan 6 NIE przychodzi tędy — patrz docstring modułu:
        # `ksef.rozstrzygnij` zamienia awarię łącza na WYNIK
        # `nierozstrzygniete`, więc `_POL_ZAPYTAJ` nie ma jak dostarczyć
        # tu `httpx.TransportError`. Obsługa stanu 6 siedzi w
        # `_pokaz_wynik_zapytania`. Do tej metody trafiają wyłącznie błędy
        # domenowe (np. `KsefError` dla próby już zamkniętej) i one
        # mają prawo do zwykłego okna komunikatu.
        pokaz_blad_domenowy(self, wyjatek)

    def _wyrejestruj_bledy(self) -> None:
        router = self._watek.router_bledow
        router.wyrejestruj(_POL_LISTA)
        router.wyrejestruj(_POL_ZAPYTAJ)
        router.wyrejestruj(_POL_ZAPISZ_RECZNIE)
        router.wyrejestruj(_POL_ODRZUC_ZAJETY)
