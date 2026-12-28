"""Ekran „Podatki > Ryczałt": ewidencja przychodów ryczałtowca i JPK_EWP(4).

Ta sama droga usługowa co strona (`/ryczalt`) i CLI `ryczalt`: okno woła
funkcje z `klienci/polecenia.py`, a wątek bazy dokłada `cfg`, `conn` i
`kontekst`. Odmowa usługi (punkt poza wersją, zła kwota, okres bez wpisów)
wraca jako wyjątek domenowy i pokazuje się w oknie komunikatu.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy, potwierdz_nieodwracalne
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.powloka import (
    Karta,
    NakladkaZajetosci,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.uslugi import okres as uslugi_okres
from eliczydlo.gui.uklady import RzadZawijany, napis_zawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.ryczalt import (
    EwidencjaRyczaltu,
    Pit28Ryczaltu,
    PrzychodRyczaltu,
    RozliczenieZdrowotnejRyczaltu,
    SkladkaZdrowotnaRyczaltu,
    WynikJpkEwp,
    TEKST_SKLADKI_SPOLECZNE_W_ZALICZCE,
    ZaliczkaKwartalnaRyczaltu,
    ZaliczkaRyczaltu,
    ZeznaniePit28Xml,
    etykieta_najmu,
    punkty_do_wyboru,
    tekst_korekty,
    tekst_pit28,
    tekst_zeznania_pit28,
)

_POL_LISTA = "ryczalt_ewidencja"
_POL_DODAJ = "ryczalt_dodaj_przychod"
_POL_PRZYCHOD_ROKU = "ryczalt_przychod_roku"
_POL_JPK = "ryczalt_jpk_ewp"
_POL_KORYGUJ = "ryczalt_korekta"
_POL_NAJEM = "ryczalt_najem_ustaw"
_POL_KONTRAHENT = "ryczalt_kontrahent"
_POL_ZALICZKA = "ryczalt_zaliczka"
_POL_ZDROWOTNA = "ryczalt_zdrowotna"
_POL_ROCZNA = "ryczalt_zdrowotna_roczna"
_POL_KWARTALNA = "ryczalt_zaliczka_kwartalna"
_POL_PIT28 = "ryczalt_pit28"
_POL_PIT28_XML = "ryczalt_pit28_xml"

_KOLUMNY = (
    "Nr",
    "Data uzyskania",
    "Wpisano",
    "Punkt",
    "Najem (art. 6 ust. 1a)",
    "Stawka",
    "Kwota",
    "Numer dowodu",
    "Korekta wpisu",
)


def _owin(uklad: QLayout) -> QWidget:
    """Owija poziomy pasek przycisków w `QWidget`, żeby dało się go dodać do `Karta.dodaj`."""
    pojemnik = QWidget()
    pojemnik.setLayout(uklad)
    return pojemnik


class _PrzychodDialog(QDialog):
    """Formularz przychodu: te same pola co CLI `ryczalt przychod dodaj` i strona."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dopisz przychód ryczałtowca")

        self._data = QLineEdit()
        self._data.setPlaceholderText("RRRR-MM-DD")
        self._kwota = QLineEdit()
        self._kwota.setPlaceholderText("1234,56")
        self._punkt = QComboBox()
        self._punkt.addItem("wybierz punkt", "")
        for punkt, etykieta in punkty_do_wyboru():
            self._punkt.addItem(etykieta, punkt)
        self._dowod = QLineEdit()
        self._wpis_inny, self._data_wpisu = _pole_daty_wpisu()
        self._podmiot = QCheckBox("Przychód od podmiotu powiązanego (wymagane dla punktu 1b)")
        self._najem = QComboBox()
        self._najem.addItem("wybierz dla punktu 4", None)
        self._najem.addItem("nie, działalność (lit. b-g)", False)
        self._najem.addItem("tak, najem prywatny", True)
        self._mimo = QCheckBox("Wpisz mimo to (drugi wpis tej samej faktury: ten sam numer, punkt i data)")

        formularz = QFormLayout()
        formularz.addRow("Data uzyskania przychodu", self._data)
        formularz.addRow("Kwota (zł)", self._kwota)
        formularz.addRow("Punkt art. 12 ust. 1", self._punkt)
        formularz.addRow("Numer dowodu (np. faktury)", self._dowod)
        formularz.addRow(self._wpis_inny, self._data_wpisu)
        formularz.addRow(self._podmiot)
        formularz.addRow("Najem prywatny (art. 6 ust. 1a): wymagane dla punktu 4", self._najem)
        formularz.addRow(self._mimo)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def data(self) -> date | None:
        return _data_z_tekstu(self._data)

    def kwota(self) -> str:
        return self._kwota.text().strip()

    def punkt(self) -> str:
        return str(self._punkt.currentData())

    def dowod(self) -> str:
        return self._dowod.text().strip()

    def data_wpisu(self) -> date | None:
        return _data_wpisu_z_pola(self._wpis_inny, self._data_wpisu)

    def podmiot_powiazany(self) -> bool:
        return self._podmiot.isChecked()

    def najem_prywatny(self) -> bool | None:
        wartosc = self._najem.currentData()
        return None if wartosc is None else bool(wartosc)

    def mimo_powtorzenia(self) -> bool:
        return self._mimo.isChecked()


class _MiesiacDialog(QDialog):
    """Miesiąc RRRR-MM dla zaliczki i składki zdrowotnej; format sprawdza usługa."""

    def __init__(self, tytul: str, parent: QWidget | None = None, *, miesiac: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle(tytul)
        self._miesiac = QLineEdit(miesiac)
        self._miesiac.setPlaceholderText("2026-03")

        formularz = QFormLayout()
        formularz.addRow("Miesiąc (RRRR-MM)", self._miesiac)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def miesiac(self) -> str:
        return self._miesiac.text().strip()


class _PitDialog(QDialog):
    """Rok dla wydruku PIT-28 z ewidencji ryczałtu."""

    def __init__(self, rok: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Wydruk PIT-28")
        self._rok = QLineEdit(str(rok))

        formularz = QFormLayout()
        formularz.addRow("Rok", self._rok)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def rok(self) -> str:
        return self._rok.text().strip()


class _RocznaDialog(QDialog):
    """Rok i liczba miesięcy podlegania ubezpieczeniu dla rocznej składki zdrowotnej."""

    def __init__(self, rok: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Roczna składka zdrowotna ryczałtu")
        self._rok = QLineEdit(str(rok))
        self._miesiace = QLineEdit()
        self._miesiace.setPlaceholderText("12")

        formularz = QFormLayout()
        formularz.addRow("Rok", self._rok)
        formularz.addRow("Miesiące podlegania ubezpieczeniu (1 do 12)", self._miesiace)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def rok(self) -> str:
        return self._rok.text().strip()

    def miesiace(self) -> str:
        return self._miesiace.text().strip()


class _KwartalnaDialog(QDialog):
    """Rok, kwartał i kurs euro dla zaliczki za kwartał (art. 21 ust. 1a i 1b). Kurs jest wpisywany
    przez człowieka: program go nie pobiera."""

    def __init__(self, rok: int, parent: QWidget | None = None, *, miesiac: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle("Zaliczka ryczałtu za kwartał")
        self._rok = QLineEdit(str(rok))
        self._kwartal = QComboBox()
        for nr in (1, 2, 3, 4):
            self._kwartal.addItem(str(nr), nr)
        # Kwartał z miesiąca ekranu, nie zawsze pierwszy: człowiek widzi ten, który ogląda.
        if miesiac[5:7].isdigit():
            self._kwartal.setCurrentIndex((int(miesiac[5:7]) - 1) // 3)
        self._kurs = QLineEdit()
        self._kurs.setPlaceholderText("4,3770")

        formularz = QFormLayout()
        formularz.addRow("Rok", self._rok)
        formularz.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        formularz.addRow("Kwartał", self._kwartal)
        formularz.addRow(
            napis_zawijany("Kurs NBP euro z pierwszego dnia roboczego października roku poprzedniego (puste, gdy działalność zaczęła się w tym roku albo kurs jest potwierdzony na rok)"),
            self._kurs,
        )

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def rok(self) -> str:
        return self._rok.text().strip()

    def kwartal(self) -> int:
        return int(self._kwartal.currentData())

    def kurs_euro(self) -> str:
        return self._kurs.text().strip()


class _NajemDialog(QDialog):
    """Cecha najmu starego wpisu punktu 4: nr z kolumny „Nr” i odpowiedź tak albo nie, bez wartości domyślnej."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Cecha najmu wpisu punktu 4")

        self._nr = QLineEdit()
        self._nr.setPlaceholderText("np. 12")
        self._najem = QComboBox()
        self._najem.addItem("wybierz", None)
        self._najem.addItem("nie, działalność (lit. b-g)", False)
        self._najem.addItem("tak, najem prywatny", True)

        formularz = QFormLayout()
        formularz.addRow("Nr wpisu punktu 4 (kolumna Nr)", self._nr)
        formularz.addRow("Najem prywatny (art. 6 ust. 1a)", self._najem)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def nr(self) -> str:
        return self._nr.text().strip()

    def najem_prywatny(self) -> bool | None:
        wartosc = self._najem.currentData()
        return None if wartosc is None else bool(wartosc)


class _KontrahentDialog(QDialog):
    """Dane kontrahenta wpisu do JPK_EWP (kolumny 5-7): nr z kolumny „Nr”, numer KSeF, kraj i identyfikator albo
    zaznaczenie dowodu bez kontrahenta. Puste pola nie dostają wartości domyślnej: odmawia usługa."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dane kontrahenta wpisu ewidencji")

        self._nr = QLineEdit()
        self._nr.setPlaceholderText("np. 12")
        self._nr_ksef = QLineEdit()
        self._nr_ksef.setPlaceholderText("tylko faktura w KSeF")
        self._kraj = QLineEdit()
        self._kraj.setPlaceholderText("np. PL")
        self._identyfikator = QLineEdit()
        self._identyfikator.setPlaceholderText("NIP albo identyfikator podatkowy")
        self._bez = QCheckBox("Dowód wewnętrzny albo raport fiskalny (bez kontrahenta)")

        formularz = QFormLayout()
        formularz.addRow("Nr wpisu (kolumna Nr)", self._nr)
        formularz.addRow("Numer KSeF", self._nr_ksef)
        formularz.addRow("Kod kraju kontrahenta", self._kraj)
        formularz.addRow("Identyfikator kontrahenta", self._identyfikator)
        formularz.addRow("", self._bez)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def nr(self) -> str:
        return self._nr.text().strip()

    def nr_ksef(self) -> str | None:
        return self._nr_ksef.text().strip() or None

    def kraj(self) -> str | None:
        return self._kraj.text().strip() or None

    def identyfikator(self) -> str | None:
        return self._identyfikator.text().strip() or None

    def bez_kontrahenta(self) -> bool:
        return self._bez.isChecked()


class _KorektaDialog(QDialog):
    """Korekta wpisu: nr wpisu z kolumny „Nr”, kwota dodatnia (program zapisze ją ze znakiem minus)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Skoryguj wpis ryczałtu")

        self._nr = QLineEdit()
        self._nr.setPlaceholderText("np. 12")
        self._kwota = QLineEdit()
        self._kwota.setPlaceholderText("1234,56")
        self._data = QLineEdit()
        self._data.setPlaceholderText("RRRR-MM-DD")
        self._dowod = QLineEdit()
        self._wpis_inny, self._data_wpisu = _pole_daty_wpisu()

        formularz = QFormLayout()
        formularz.addRow("Nr wpisu korygowanego (kolumna Nr)", self._nr)
        formularz.addRow("Kwota korekty (zł, dodatnia)", self._kwota)
        formularz.addRow("Data uzyskania korekty", self._data)
        formularz.addRow("Numer dowodu korekty", self._dowod)
        formularz.addRow(self._wpis_inny, self._data_wpisu)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def nr(self) -> str:
        return self._nr.text().strip()

    def kwota(self) -> str:
        return self._kwota.text().strip()

    def data(self) -> date | None:
        return _data_z_tekstu(self._data)

    def dowod(self) -> str:
        return self._dowod.text().strip()

    def data_wpisu(self) -> date | None:
        return _data_wpisu_z_pola(self._wpis_inny, self._data_wpisu)


class _OkresJpkDialog(QDialog):
    """Okres JPK_EWP(4): początek i koniec, obie daty włącznie."""

    def __init__(self, rok: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"JPK_EWP(4) za {rok} r.")

        # Domyślny okres to rok z nagłówka: od 1 stycznia, do końca roku albo dziś, jeśli rok trwa.
        dzisiaj = QDate.currentDate()
        koniec_roku = QDate(rok, 12, 31)
        self._od = QDateEdit(QDate(rok, 1, 1))
        self._od.setCalendarPopup(True)
        self._do = QDateEdit(koniec_roku if koniec_roku < dzisiaj else dzisiaj)
        self._do.setCalendarPopup(True)
        self._pierwsze = QCheckBox("Pierwsze złożenie (CelZlozenia 1): tylko za pełny, zakończony rok z obowiązkiem")
        self._korekta = QCheckBox("Korekta (CelZlozenia 2): tylko za rok z pierwszym plikiem w dzienniku")

        formularz = QFormLayout()
        formularz.addRow("Początek okresu", self._od)
        formularz.addRow("Koniec okresu", self._do)
        formularz.addRow(self._pierwsze)
        formularz.addRow(self._korekta)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def od(self) -> date:
        return _data_z_pola(self._od)

    def do(self) -> date:
        return _data_z_pola(self._do)

    def pierwsze_zlozenie(self) -> bool:
        return self._pierwsze.isChecked()

    def korekta(self) -> bool:
        return self._korekta.isChecked()


def _data_z_tekstu(pole: QLineEdit) -> date | None:
    """Data RRRR-MM-DD z pola tekstowego. Pusta albo zła data to `None`: okno nie podstawia dzisiejszej
    daty za człowieka, a wołający odmawia z komunikatem."""
    try:
        return date.fromisoformat(pole.text().strip())
    except ValueError:
        return None


def _data_z_pola(pole: QDateEdit) -> date:
    """`QDate.toPython()` w stubach PySide6 to `object` (jedna sygnatura dla QDate, QDateTime
    i QTime). `assert` zawęża to do `date` w runtime, tak jak w `gui/kreator_faktury.py`."""
    wynik = pole.date().toPython()
    assert isinstance(wynik, date)
    return wynik


def tekst_jpk_zapisany(plik: WynikJpkEwp, *, miejsce: str) -> str:
    """Komunikat po zapisie pliku: wiersze, suma i CelZlozenia, żeby użytkownik widział,
    czy plik jest pierwszym złożeniem, czy na żądanie. `miejsce` to `opis_pliku`: w oknie
    zdalnym nazwa z dopiskiem „na serwerze”. Program niczego nie wysyła."""
    return (
        f"Plik {miejsce}: wierszy {plik.liczba_wierszy}, suma przychodów "
        f"{formatuj_kwote(plik.suma)}, CelZlozenia {plik.cel_zlozenia}. "
        "Plik nie został wysłany do urzędu."
    )


def tekst_zaliczki(zaliczka: ZaliczkaRyczaltu) -> str:
    """Komunikat o zaliczce: przychód ewidencji, odliczenie składki i zaliczka za miesiąc."""
    udzial = rejestr_regul.procent_tekst(
        rejestr_regul.RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL, date.fromisoformat(f"{zaliczka.miesiac}-01")
    )
    return (
        f"Za {zaliczka.miesiac}: przychód ewidencji {formatuj_kwote(zaliczka.przychod)} zł, "
        f"odliczenie {udzial} % składki zdrowotnej {formatuj_kwote(zaliczka.odliczenie_zdrowotnej)} zł, "
        f"zaliczka {formatuj_kwote(zaliczka.zaliczka)} zł. {TEKST_SKLADKI_SPOLECZNE_W_ZALICZCE}"
    )


def tekst_skladki(skladka: SkladkaZdrowotnaRyczaltu) -> str:
    """Składka zdrowotna za miesiąc z przychodami narastająco do końca miesiąca (art. 81 ust. 2f)."""
    tekst = (
        f"Składka zdrowotna za {skladka.miesiac}: {formatuj_kwote(skladka.skladka)} zł "
        f"(przychody narastająco {formatuj_kwote(skladka.przychod_narastajaco)} zł)."
    )
    if skladka.powod:
        tekst += f" Powód: {skladka.powod}."
    return tekst


def tekst_rocznej(roczna: RozliczenieZdrowotnejRyczaltu) -> str:
    """Roczna składka i dopłata względem wpłat roku; ujemna dopłata to nadpłata."""
    return (
        f"Za {roczna.rok}: przychód {formatuj_kwote(roczna.przychod_roku)} zł, składka roczna "
        f"{formatuj_kwote(roczna.skladka_roczna)} zł, zapłacono w roku {formatuj_kwote(roczna.zaplacona)} zł, "
        f"dopłata {formatuj_kwote(roczna.doplata)} zł (ujemna oznacza nadpłatę)."
    )


def tekst_kwartalnej(kwartalna: ZaliczkaKwartalnaRyczaltu) -> str:
    """Zaliczka za kwartał z terminem, podstawą prawa do wpłat kwartalnych i tytułem przelewu (PPE)."""
    return (
        f"Za {kwartalna.rok} r., kwartał {kwartalna.kwartal}: zaliczka {formatuj_kwote(kwartalna.zaliczka)} zł, "
        f"termin {kwartalna.termin.isoformat()}.\nPodstawa wpłat kwartalnych: {kwartalna.podstawa}.\n"
        f"Tytuł przelewu: {kwartalna.tytul_przelewu}.\n{TEKST_SKLADKI_SPOLECZNE_W_ZALICZCE}"
    )


def _pole_daty_wpisu() -> tuple[QCheckBox, QDateEdit]:
    """Domyślnie data wpisu to dziś. Zaznaczenie pozwala podać inną (wpis zaległy)."""
    wpis_inny = QCheckBox("Data wpisu inna niż dziś (wpis zaległy)")
    data_wpisu = QDateEdit(QDate.currentDate())
    data_wpisu.setCalendarPopup(True)
    data_wpisu.setEnabled(False)
    wpis_inny.toggled.connect(data_wpisu.setEnabled)
    return wpis_inny, data_wpisu


def _data_wpisu_z_pola(wpis_inny: QCheckBox, data_wpisu: QDateEdit) -> date | None:
    return _data_z_pola(data_wpisu) if wpis_inny.isChecked() else None


class EkranRyczalt(QWidget):
    """Rok ewidencji bierze się z nagłówka (`int(self._okres_miesiaca[:4])`), jak na ekranie Podatki.
    Dane ćciągane są w `odswiez`, które woła `OknoGlowne._odswiez_dane`. Konstruktor
    niczego nie zleca: wtedy powłoka okna jeszcze nie jest podpięta i wątek dostałby prywatną."""

    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, stan: StanAplikacji, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._okres_miesiaca = uslugi_okres.miesiac_startowy(cfg, date.today())
        self._watek = watek
        self._stan = stan
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._rok = int(self._okres_miesiaca[:4])
        #: Wpisy z ostatniej listy ewidencji, po numerze. Korekta bierze wpis stąd, a nie z przepisanego numeru.
        self._wpisy: dict[int, PrzychodRyczaltu] = {}

        self._naglowek = naglowek_ekranu("Podatki — Ryczałt od przychodów ewidencjonowanych")
        self._zaslona = NakladkaZajetosci(self)

        self._tabela = QTableWidget(0, len(_KOLUMNY))
        self._tabela.setHorizontalHeaderLabels(list(_KOLUMNY))
        zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)

        self._suma = QLabel()
        self._suma.setWordWrap(True)

        self._przycisk_przychod = QPushButton("+ Dopisz przychód…")
        self._przycisk_przychod.setProperty("rola", "glowny")
        self._przycisk_przychod.clicked.connect(self._dopisz_przychod)
        self._przycisk_korekta = QPushButton("Skoryguj wpis…")
        self._przycisk_korekta.clicked.connect(self._skoryguj)
        self._przycisk_najem = QPushButton("Cecha najmu wpisu…")
        self._przycisk_najem.clicked.connect(self._najem)
        self._przycisk_kontrahent = QPushButton("Dane kontrahenta wpisu…")
        self._przycisk_kontrahent.clicked.connect(self._kontrahent)
        self._przycisk_jpk = QPushButton("JPK_EWP(4)…")
        self._przycisk_jpk.clicked.connect(self._jpk_ewp)
        self._przycisk_zaliczka = QPushButton("Zaliczka za miesiąc…")
        self._przycisk_zaliczka.clicked.connect(self._zaliczka)
        self._przycisk_zdrowotna = QPushButton("Składka zdrowotna…")
        self._przycisk_zdrowotna.clicked.connect(self._zdrowotna)
        self._przycisk_roczna = QPushButton("Roczna składka zdrowotna…")
        self._przycisk_roczna.clicked.connect(self._zdrowotna_roczna)
        self._przycisk_kwartalna = QPushButton("Zaliczka za kwartał…")
        self._przycisk_kwartalna.clicked.connect(self._zaliczka_kwartalna)
        self._przycisk_pit28 = QPushButton("Wydruk PIT-28…")
        self._przycisk_pit28.clicked.connect(self._pit28)
        self._przycisk_pit28_xml = QPushButton("Zeznanie PIT-28 (XML)…")
        self._przycisk_pit28_xml.clicked.connect(self._pit28_xml)
        self._przycisk_przychod_roku = QPushButton("Potwierdź kompletność roku…")
        self._przycisk_przychod_roku.clicked.connect(self._potwierdz_przychod_roku)

        # Jedenaście przycisków z długimi napisami zawija się w kilka linii, zamiast żądać szerokości okna.
        pasek_akcji = RzadZawijany()
        pasek_akcji.addWidget(self._przycisk_przychod)
        pasek_akcji.addWidget(self._przycisk_korekta)
        pasek_akcji.addWidget(self._przycisk_najem)
        pasek_akcji.addWidget(self._przycisk_kontrahent)
        pasek_akcji.addWidget(self._przycisk_jpk)
        pasek_akcji.addWidget(self._przycisk_zaliczka)
        pasek_akcji.addWidget(self._przycisk_zdrowotna)
        pasek_akcji.addWidget(self._przycisk_roczna)
        pasek_akcji.addWidget(self._przycisk_kwartalna)
        pasek_akcji.addWidget(self._przycisk_pit28)
        pasek_akcji.addWidget(self._przycisk_pit28_xml)
        pasek_akcji.addWidget(self._przycisk_przychod_roku)
        pasek_akcji.addStretch()

        self._panel_jpk = PanelPlikowSerwera(watek, self, nazwa_rodzaju="JPK_EWP(4)")
        self._panel_pit28_xml = PanelPlikowSerwera(watek, self, nazwa_rodzaju="zeznanie PIT-28")

        karta = Karta(f"Ewidencja {self._rok}")
        self.tytul_karty = karta.tytul
        karta.dodaj(_owin(pasek_akcji))
        karta.dodaj(self._tabela)
        karta.dodaj(self._suma)
        karta.dodaj(self._panel_jpk)
        karta.dodaj(self._panel_pit28_xml)

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addWidget(karta)

        przewijanie = QScrollArea()
        przewijanie.setWidget(tresc)
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(przewijanie)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (
            _POL_LISTA,
            _POL_DODAJ,
            _POL_KORYGUJ,
            _POL_NAJEM,
            _POL_KONTRAHENT,
            _POL_JPK,
            _POL_ZALICZKA,
            _POL_ZDROWOTNA,
            _POL_ROCZNA,
            _POL_KWARTALNA,
            _POL_PIT28,
            _POL_PIT28_XML,
            _POL_PRZYCHOD_ROKU,
        ):
            router.zarejestruj(id_polecenia, self._blad)

    # --- pobieranie danych ---

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka okna. Zapisuje go i zaznacza ekran do odświeżenia;
        odczyt robi `odswiez`, który okno woła na widocznym ekranie."""
        self._okres_miesiaca = okres
        self._rok = int(okres[:4])

    def odswiez(self) -> None:
        """Wołane przez `OknoGlowne._odswiez_dane` po starcie i po zmianie roku w nagłówku."""
        self._rok = int(self._okres_miesiaca[:4])
        self._wpisy = {}
        if self.tytul_karty is not None:
            self.tytul_karty.setText(f"Ewidencja {self._rok}")
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_LISTA, polecenia.pobierz_ewidencje_ryczalt, self._rok)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._zaslona.ukryj()
        self._wpisy = {}
        self._tabela.setRowCount(0)
        self._suma.clear()
        self.odswiez()

    def _pokaz_dane(self, ewidencja: EwidencjaRyczaltu) -> None:
        self._wpisy = {w.id: w for w in ewidencja.wiersze}
        self._tabela.setRowCount(len(ewidencja.wiersze))
        for i, w in enumerate(ewidencja.wiersze):
            kolumny = (
                str(w.id),
                w.data_uzyskania.isoformat(),
                w.data_wpisu.isoformat(),
                w.punkt,
                etykieta_najmu(w),
                f"{w.stawka_procent} %",
                formatuj_kwote(w.kwota),
                w.numer_dowodu,
                "" if w.korygowany_id is None else f"nr {w.korygowany_id}",
            )
            for kolumna, tekst in enumerate(kolumny):
                self._tabela.setItem(i, kolumna, QTableWidgetItem(tekst))
        self._suma.setText(
            f"Wpisów: {len(ewidencja.wiersze)}. Suma przychodów {self._rok}: {formatuj_kwote(ewidencja.suma)}."
        )
        self._ustaw_zajety(False)

    # --- polecenia ---

    def _dopisz_przychod(self) -> None:
        dialog = _PrzychodDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        data_uzyskania = dialog.data()
        if data_uzyskania is None:
            QMessageBox.warning(self, "Dopisz przychód", "Podaj datę uzyskania przychodu w formacie RRRR-MM-DD.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ,
            polecenia.dodaj_przychod_ryczalt,
            data_uzyskania=data_uzyskania,
            kwota=dialog.kwota(),
            punkt=dialog.punkt(),
            numer_dowodu=dialog.dowod(),
            data_wpisu=dialog.data_wpisu(),
            podmiot_powiazany=dialog.podmiot_powiazany(),
            najem_prywatny=dialog.najem_prywatny(),
            mimo_powtorzenia=dialog.mimo_powtorzenia(),
        )

    def _potwierdz_przychod_roku(self) -> None:
        odpowiedz = QMessageBox.question(
            self,
            "Potwierdź kompletność ewidencji",
            f"Potwierdzasz, że ewidencja ryczałtu za {self._rok} r. ma cały przychód z działalności, "
            "także za miesiące przed pierwszym wpisem? Program sam tego nie sprawdza.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PRZYCHOD_ROKU,
            polecenia.potwierdz_przychod_roku_ryczalt,
            rok=self._rok,
        )

    def _zaliczka(self) -> None:
        dialog = _MiesiacDialog("Zaliczka ryczałtu za miesiąc", parent=self, miesiac=self._okres_miesiaca)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZALICZKA,
            polecenia.zaliczka_ryczalt_miesiaca,
            miesiac=dialog.miesiac(),
        )

    def _zdrowotna(self) -> None:
        dialog = _MiesiacDialog("Składka zdrowotna ryczałtu za miesiąc", parent=self, miesiac=self._okres_miesiaca)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZDROWOTNA,
            polecenia.skladka_zdrowotna_ryczalt_miesiaca,
            miesiac=dialog.miesiac(),
        )

    def _zaliczka_kwartalna(self) -> None:
        dialog = _KwartalnaDialog(self._rok, parent=self, miesiac=self._okres_miesiaca)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            rok = int(dialog.rok())
        except ValueError:
            QMessageBox.warning(self, "Brak danych", "Rok musi być liczbą całkowitą.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KWARTALNA,
            polecenia.zaliczka_kwartalna_ryczalt,
            rok=rok,
            kwartal=dialog.kwartal(),
            kurs_euro=dialog.kurs_euro(),
        )

    def _zdrowotna_roczna(self) -> None:
        dialog = _RocznaDialog(self._rok, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            rok = int(dialog.rok())
            miesiace = int(dialog.miesiace())
        except ValueError:
            QMessageBox.warning(self, "Brak danych", "Rok i liczba miesięcy muszą być liczbami całkowitymi.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ROCZNA,
            polecenia.rozliczenie_zdrowotnej_ryczalt_roku,
            rok=rok,
            miesiace=miesiace,
        )

    def _pit28(self) -> None:
        self._wyslij_pit28(_POL_PIT28, polecenia.pit28_ryczalt_roku)

    def _pit28_xml(self) -> None:
        self._wyslij_pit28(_POL_PIT28_XML, polecenia.zeznanie_pit28_ryczalt_xml)

    def _wyslij_pit28(self, id_polecenia: str, polecenie: Callable[..., object]) -> None:
        dialog = _PitDialog(self._rok, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            rok = int(dialog.rok())
        except ValueError:
            QMessageBox.warning(self, "Brak danych", "Rok musi być liczbą całkowitą.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, id_polecenia, polecenie, rok=rok)

    def _skoryguj(self) -> None:
        dialog = _KorektaDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            nr = int(dialog.nr())
        except ValueError:
            QMessageBox.warning(self, "Skoryguj wpis", "Nr wpisu musi być liczbą z kolumny „Nr”.")
            return
        wpis = self._wpisy.get(nr)
        if wpis is None:
            QMessageBox.warning(
                self,
                "Skoryguj wpis",
                f"Nr {nr} nie ma w ewidencji {self._rok} r. wyświetlonej na tym ekranie. Wybierz numer z kolumny „Nr”.",
            )
            return
        data_uzyskania = dialog.data()
        if data_uzyskania is None:
            QMessageBox.warning(self, "Skoryguj wpis", "Podaj datę uzyskania korekty w formacie RRRR-MM-DD.")
            return
        # Korekta zostaje w dzienniku, więc pytanie pokazuje, którego wpisu dotyczy, zanim cokolwiek pójdzie do usługi.
        if not potwierdz_nieodwracalne(
            self,
            f"Skorygować wpis nr {nr}?",
            podtytul="Korekta to nowy wiersz z kwotą ujemną. Wpis pierwotny zostaje bez zmian, a korekty nie da się cofnąć.",
            skutki=(
                f"Wpis nr {nr}: data uzyskania {wpis.data_uzyskania.isoformat()}, dowód {wpis.numer_dowodu}, "
                f"kwota {formatuj_kwote(wpis.kwota)} zł, stawka {wpis.stawka_procent} %. "
                f"Korekta na kwotę {dialog.kwota()} zł zapisze się ze znakiem minus."
            ),
        ):
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KORYGUJ,
            polecenia.skoryguj_przychod_ryczalt,
            id_wpisu=nr,
            kwota=dialog.kwota(),
            numer_dowodu=dialog.dowod(),
            data_uzyskania=data_uzyskania,
            data_wpisu=dialog.data_wpisu(),
        )

    def _najem(self) -> None:
        dialog = _NajemDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            nr = int(dialog.nr())
        except ValueError:
            QMessageBox.warning(self, "Cecha najmu", "Nr wpisu musi być liczbą z kolumny „Nr”.")
            return
        najem = dialog.najem_prywatny()
        if najem is None:
            QMessageBox.warning(self, "Cecha najmu", "Wybierz, czy to najem prywatny, czy działalność.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_NAJEM,
            polecenia.ustaw_najem_prywatny_ryczalt,
            id_wpisu=nr,
            najem_prywatny=najem,
        )

    def _kontrahent(self) -> None:
        dialog = _KontrahentDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            nr = int(dialog.nr())
        except ValueError:
            QMessageBox.warning(self, "Dane kontrahenta", "Nr wpisu musi być liczbą z kolumny „Nr”.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KONTRAHENT,
            polecenia.ustaw_dane_kontrahenta_ryczalt,
            id_wpisu=nr,
            nr_ksef=dialog.nr_ksef(),
            kraj=dialog.kraj(),
            identyfikator=dialog.identyfikator(),
            bez_kontrahenta=dialog.bez_kontrahenta(),
        )

    def _jpk_ewp(self) -> None:
        dialog = _OkresJpkDialog(self._rok, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_JPK,
            polecenia.zapisz_jpk_ewp,
            od=dialog.od(),
            do=dialog.do(),
            pierwsze_zlozenie=dialog.pierwsze_zlozenie(),
            korekta=dialog.korekta(),
        )

    # --- odpowiedzi ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_LISTA:
            self._pokaz_dane(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_DODAJ:
            wpis: PrzychodRyczaltu = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Zapisano przychód",
                f"Zapisano wpis nr {wpis.id}: punkt {wpis.punkt}, stawka {wpis.stawka_procent} %, "
                f"kwota {formatuj_kwote(wpis.kwota)}.",
            )
            self.odswiez()
        elif id_polecenia == _POL_PRZYCHOD_ROKU:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self, "Potwierdzono", f"Potwierdzono kompletność ewidencji ryczałtu za {self._rok} r."
            )
            self.odswiez()
        elif id_polecenia == _POL_KORYGUJ:
            korekty: tuple[PrzychodRyczaltu, ...] = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Zapisano korektę", tekst_korekty(korekty))
            self.odswiez()
        elif id_polecenia == _POL_NAJEM:
            wpis_najem: PrzychodRyczaltu = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Cecha najmu ustalona",
                f"Wpis nr {wpis_najem.id} (punkt {wpis_najem.punkt}): {etykieta_najmu(wpis_najem)}. "
                "Od tej cechy zależy odliczenie składki, zaliczka i próg składki zdrowotnej.",
            )
            self.odswiez()
        elif id_polecenia == _POL_KONTRAHENT:
            wpis_kontrahenta: PrzychodRyczaltu = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            opis = (
                "dowód bez kontrahenta."
                if wpis_kontrahenta.bez_kontrahenta
                else f"kontrahent {wpis_kontrahenta.kontrahent_kraj} {wpis_kontrahenta.kontrahent_id}."
            )
            QMessageBox.information(
                self, "Dane kontrahenta zapisane", f"Wpis nr {wpis_kontrahenta.id}: {opis}"
            )
            self.odswiez()
        elif id_polecenia == _POL_JPK:
            plik: WynikJpkEwp = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            self._panel_jpk.ustaw_pliki([plik.sciezka])
            QMessageBox.information(
                self, "JPK_EWP(4) zapisany", tekst_jpk_zapisany(plik, miejsce=self._opis(plik.sciezka))
            )
        elif id_polecenia == _POL_ZALICZKA:
            zaliczka: ZaliczkaRyczaltu = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Zaliczka ryczałtu", tekst_zaliczki(zaliczka))
        elif id_polecenia == _POL_ZDROWOTNA:
            skladka: SkladkaZdrowotnaRyczaltu = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Składka zdrowotna ryczałtu", tekst_skladki(skladka))
        elif id_polecenia == _POL_ROCZNA:
            roczna: RozliczenieZdrowotnejRyczaltu = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Roczna składka zdrowotna", tekst_rocznej(roczna))
        elif id_polecenia == _POL_KWARTALNA:
            kwartalna: ZaliczkaKwartalnaRyczaltu = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Zaliczka ryczałtu za kwartał", tekst_kwartalnej(kwartalna))
        elif id_polecenia == _POL_PIT28:
            pit28: Pit28Ryczaltu = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Wydruk PIT-28", tekst_pit28(pit28))
        elif id_polecenia == _POL_PIT28_XML:
            zeznanie: ZeznaniePit28Xml = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            self._panel_pit28_xml.ustaw_pliki([zeznanie.sciezka])
            QMessageBox.information(
                self,
                "Zeznanie PIT-28 zapisane",
                tekst_zeznania_pit28(zeznanie, miejsce=self._opis(zeznanie.sciezka)),
            )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    def _opis(self, sciezka: Path) -> str:
        """Plik wyniku w komunikacie: na zdalnym oknie nazwa z dopiskiem „na serwerze”, bo ścieżka serwera
        nic na laptopie nie mówi (`opis_pliku`)."""
        return opis_pliku(sciezka, tryb_zdalny=self._watek.tryb_zdalny)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_przychod.setEnabled(not zajety)
        self._przycisk_korekta.setEnabled(not zajety)
        self._przycisk_najem.setEnabled(not zajety)
        self._przycisk_kontrahent.setEnabled(not zajety)
        self._przycisk_jpk.setEnabled(not zajety)
        self._przycisk_zaliczka.setEnabled(not zajety)
        self._przycisk_zdrowotna.setEnabled(not zajety)
        self._przycisk_roczna.setEnabled(not zajety)
        self._przycisk_kwartalna.setEnabled(not zajety)
        self._przycisk_pit28.setEnabled(not zajety)
        self._przycisk_pit28_xml.setEnabled(not zajety)
        if zajety:
            self._zaslona.pokaz("Trwa operacja…")
        else:
            self._zaslona.ukryj()
