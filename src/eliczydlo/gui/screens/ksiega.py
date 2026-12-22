"""Ekran Księga: tabela 19 kolumn,
filtr po miesiącu, sumy narastająco, eksport. TYLKO DO ODCZYTU — patrz
`gui.model_ksiegi.ModelKsiegi` (żadna komórka nie ma `Qt.ItemIsEditable`,
w żadnym miesiącu, otwartym też).

Filtrowanie po miesiącu jest operacją PREZENTACJI (które już pobrane
wiersze pokazać), nie nowym zapytaniem do bazy — `ustaw_wiersze`
dostaje WSZYSTKIE wiersze roku naraz (z `kpir.widok.wiersze_roku`,
wołane przez wątek roboczy) i ten widget filtruje listę w pamięci, więc
sumy narastająco pozostają poprawne (liczone dla CAŁEGO roku w
`kpir.widok`, niezależnie od tego, który miesiąc jest akurat pokazany).

## Stany puste i błąd odczytu

Szare zdanie nad WIELKĄ pustą tabelą (19 kolumn nagłówka, zero wierszy)
nie wystarcza — pusta tabela ma być ZASTĄPIONA wyjaśnieniem, nie tylko
opisana obok. Stan 3 (rok bez ani jednego wpisu)
przełącza `self._stos` (`QStackedWidget`) na ilustrowany
`gui.powloka.PustyStan`, wzorem `screens/ksiegi_dziennik.py`; zdanie
stanu trafia do `PustyStan.naglowek` (jedyny publiczny getter tej klasy).

Stan 5 (błąd odczytu) NIE dostaje bitmapy — zasada interfejsu
pozwala na ilustrację WYŁĄCZNIE w czterech sytuacjach (pusty stan, awaria
startu, usługa niedostępna, bezpiecznie zamknięty okres) i „nie udało się
wczytać księgi" nie jest żadną z nich — ten sam wybór co
`screens/platnosci_miesiaca.py::_blad` i `screens/ksiegi_dziennik.py::
_blad`. Tabela (pusta, wyzerowana) zostaje widoczna w `self._stos`, a
zdanie „NIE WIADOMO …" niesie osobna etykieta `self._etykieta_stan`.

Panel szczegółów zaznaczonego wiersza (`PanelSzczegolow`) i trzy kafle
roku (`_Kafel`, wzorem `wyliczenia_miesiaca._KartaPozycji`) pokazują
WYŁĄCZNIE liczby realnie policzone
z wierszy KPIR (liczba zapisów, przychód i koszty narastająco NA KONIEC
roku) — żadnej liczby wstawionej tylko dla układu.

## Szerokość w stanie 3

Przy oknie 1180 px kolumna tekstu `PustyStan` dostawałaby ~120 px
(karta z tabelą i karta „Szczegóły" dzielą `srodek` w
proporcji 3:2, a `PustyStan` w środku dzieli SWOJĄ szerokość jeszcze raz
z ilustracją), więc „Brak wpisów w KPIR za rok 2031." łamałoby się na
cztery linie po 1-2 słowa, a pusty panel szczegółów obok
(„Wybierz wiersz księgi…") zabierałby ~310 px bez żadnej treści.

Dlatego `self._karta_szczegolow` znika CAŁKIEM w stanie 3
(`_aktualizuj_widocznosc`) — nie ma czego pokazywać, skoro wiersza do
wybrania nie ma wcale — więc `PustyStan` dostaje pełną szerokość
`srodek`, nie 3/5. `PustyStan.ustaw` dostaje też `opis` (fakt z
docstringu wyżej: TYLKO DO ODCZYTU, wiersze przychodzą z zaksięgowanych
dokumentów) i przycisk „Przejdź do pierwszego kroku" — wzorem
`screens/pulpit.py` (identyczny tekst przycisku, identyczna zasada:
`PustyStan.ustaw` nie dotyka `_przyciski`, więc przycisk dodaje się
RAZ w `__init__`, nie przy każdej odświeżce). Przycisk emituje `self.
krok_wybrany` (`Signal(str)`, ładunek `"dokumenty"`) zamiast wywoływać
nawigację samemu — ekran nie zna `OknoGlowne`; sygnał podłącza
`okno_glowne.py` (tak samo jak dla `_ekran_pulpit`)."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QInputDialog, QMessageBox
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import styl
from eliczydlo.gui.model_ksiegi import ModelKsiegi
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    PanelSzczegolow,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.bledy import nazwa_bledu
from eliczydlo.gui.uklady import PoleWyboruZawijane, RzadZawijany
from eliczydlo.kpir.widok import WierszKpir

_WSZYSTKIE_MIESIACE = "(wszystkie miesiące)"

_BRAK = "—"

_SZCZEGOLY_PUSTO = "Wybierz wiersz księgi, aby zobaczyć jego szczegóły."

# (re-weryfikacja): stan 3 dostawał tylko `naglowek` —
#: `PustyStan.ustaw` NIE scala pól, więc `opis`/`plakietka` trzeba
#: podawać w KAŻDYM wywołaniu `_aktualizuj_widocznosc`, inaczej by
#: znikały przy każdej odświeżce. Treść wzorem `pulpit.py` (ten sam
#: fakt: księga nie przyjmuje wpisów ręcznie — TYLKO DO ODCZYTU, patrz
#: docstring modułu — wiersze przychodzą z zaksięgowanych dokumentów).
_PLAKIETKA_PUSTO = "Pierwsze uruchomienie"
_OPIS_PUSTO = (
    "Ten ekran nie przyjmuje wpisów ręcznie (KPiR jest TYLKO DO ODCZYTU) "
    "— wiersze pojawiają się dopiero z zaksięgowanych dokumentów. Zacznij "
    "od kroku 1: Dokumenty."
)


class _Kafel(QGroupBox):
    """Jedna liczba roku pod tytułem — wzorem
    `wyliczenia_miesiaca._KartaPozycji`. Wartość ustawia WOŁAJĄCY, ta
    klasa zna wyłącznie swój kształt."""

    def __init__(self, tytul: str, parent=None) -> None:
        super().__init__(tytul, parent)
        self._wartosc = QLabel(_BRAK)
        uklad = QVBoxLayout(self)
        uklad.addWidget(self._wartosc)

    def ustaw(self, tekst: str) -> None:
        self._wartosc.setText(tekst)


def _szczegoly_wiersza(wiersz: WierszKpir) -> list[tuple[str, str]]:
    """Panel prawy — WSZYSTKIE pola `WierszKpir` warte pokazania osobno,
    nie tylko te, które mieszczą się w kolumnie tabeli. Żadnej wartości
    nie liczy — `formatuj_kwote` to samo formatowanie, którego już
    używa `ModelKsiegi._wartosc_komorki`."""
    return [
        ("Lp.", str(wiersz.lp)),
        ("Miesiąc", wiersz.miesiac),
        ("Zamknięty", "Tak" if wiersz.zamkniety else "Nie"),
        ("Data zdarzenia", wiersz.data_zdarzenia),
        ("Nr KSeF", wiersz.kol3_nr_ksef or _BRAK),
        ("Nr dowodu", wiersz.kol4_nr_dowodu or _BRAK),
        ("Kraj/NIP kontrahenta", wiersz.kol5_id_podatkowy_kraj or _BRAK),
        ("Kontrahent", wiersz.kol6_nazwa or _BRAK),
        ("Adres kontrahenta", wiersz.kol7_adres or _BRAK),
        ("Opis zdarzenia", wiersz.kol8_opis),
        ("Wartość sprzedanych towarów", f"{formatuj_kwote(wiersz.kol9_wartosc_sprzedanych_towarow)} zł"),
        ("Pozostałe przychody", f"{formatuj_kwote(wiersz.kol10_pozostale_przychody)} zł"),
        ("Razem przychód", f"{formatuj_kwote(wiersz.kol11_razem_przychod)} zł"),
        ("Zakup towarów", f"{formatuj_kwote(wiersz.kol12_zakup_towarow)} zł"),
        ("Koszty uboczne zakupu", f"{formatuj_kwote(wiersz.kol13_koszty_uboczne_zakupu)} zł"),
        ("Wynagrodzenia", f"{formatuj_kwote(wiersz.kol14_wynagrodzenia)} zł"),
        ("w tym w naturze", f"{formatuj_kwote(wiersz.wynagrodzenie_natura)} zł"),
        ("Pozostałe wydatki", f"{formatuj_kwote(wiersz.kol15_pozostale_wydatki)} zł"),
        ("Razem wydatki", f"{formatuj_kwote(wiersz.kol16_razem_wydatki)} zł"),
        ("Koszty B+R", f"{formatuj_kwote(wiersz.kol18_koszty_br)} zł"),
        ("Uwagi", wiersz.kol19_uwagi or _BRAK),
        ("Przychód narastająco", f"{formatuj_kwote(wiersz.przychod_narastajaco)} zł"),
        ("Koszty narastająco", f"{formatuj_kwote(wiersz.koszty_narastajaco)} zł"),
    ]


class _PrzychodDialog(QDialog):
    """Ręczny przychód KPiR bez faktury (sprzedaż bez faktury, przychód z raportu kasy).

    Wszystkie pola startują puste: datę, kwotę i numer dowodu wpisuje człowiek.
    Dialog niczego nie wylicza; kwotę parsuje usługa."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zaksięguj przychód bez faktury")
        self._data = QLineEdit()
        self._data.setPlaceholderText("RRRR-MM-DD")
        self._nip = QLineEdit()
        self._opis = QLineEdit()
        self._kwota = QLineEdit()
        self._kwota.setPlaceholderText("1234,56")
        self._dowod = QLineEdit()
        self._potwierdz_9a = PoleWyboruZawijane(
            "Zakres usług nie pokrywa się z obowiązkami pracowniczymi (art. 9a ust. 3 ustawy o PIT)"
        )

        formularz = QFormLayout()
        formularz.addRow("Data zdarzenia", self._data)
        formularz.addRow("NIP kontrahenta (opcjonalnie)", self._nip)
        formularz.addRow("Opis zdarzenia", self._opis)
        formularz.addRow("Kwota netto (zł)", self._kwota)
        formularz.addRow("Numer dowodu", self._dowod)
        formularz.addRow(self._potwierdz_9a)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._zatwierdz)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def _zatwierdz(self) -> None:
        pola = (
            ("data zdarzenia", self._data),
            ("opis", self._opis),
            ("kwota", self._kwota),
            ("numer dowodu", self._dowod),
        )
        brak = [etykieta for etykieta, pole in pola if not pole.text().strip()]
        if brak:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brak) + ".")
            return
        try:
            date.fromisoformat(self._data.text().strip())
        except ValueError:
            QMessageBox.warning(self, "Zła data", "Datę wpisz w formie RRRR-MM-DD.")
            return
        self.accept()

    def wartosci(self) -> dict[str, object]:
        return {
            "data_zdarzenia": date.fromisoformat(self._data.text().strip()),
            "nip_kontrahenta": self._nip.text().strip(),
            "opis": self._opis.text().strip(),
            "kwota": self._kwota.text().strip(),
            "nr_dowodu": self._dowod.text().strip(),
            "potwierdzono_9a": self._potwierdz_9a.isChecked(),
        }


class EkranKsiega(QWidget):
    #: Wynagrodzenie w naturze wpisu (id wpisu, kwota z dialogu). Zapis robi `okno_glowne`
    #: przez `polecenia.ustaw_wynagrodzenie_natura`, bo ekran nie zna `WatekBazy`.
    natura_zadana = Signal(int, str)
    #: Przychód bez faktury z dialogu: słownik argumentów `uslugi` adaptera, bez `cfg`, `conn` i `kontekst`.
    przychod_zadany = Signal(object)
    #: Korekta kosztu o VAT po utracie zwolnienia za rok (id roku). Zapis robi `okno_glowne`
    #: przez `polecenia.korekta_vat_po_utracie`, tą samą funkcją co CLI i strona.
    korekta_vat_zadana = Signal(int)
    _wybrany: WierszKpir | None = None

    # „Przejdź do pierwszego kroku" w stanie 3 emituje
    #: KLUCZ ekranu, tym samym wzorcem co `screens.pulpit.EkranPulpit.
    #: krok_wybrany` (`okno_glowne._pokaz_ekran` łączy go bez pytania,
    #: nieznany klucz jest po prostu cichy) — nie własny, nienazwany
    #: mechanizm. Podłączone w `okno_glowne.py:818`
    #: (`self._ekran_ksiega.krok_wybrany.connect(self._pokaz_ekran)`,
    #: lustro linii dla `_ekran_pulpit`).
    krok_wybrany = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._wszystkie_wiersze: tuple[WierszKpir, ...] = ()
        self._rok: int | None = None

        self._model = ModelKsiegi()
        self._tabela = QTableView()
        self._tabela.setModel(self._model)
        zastosuj_wyglad_tabeli(self._tabela)
        self._dopasuj_naglowki()
        self._tabela.selectionModel().selectionChanged.connect(
            self._zaznaczenie_zmieniona
        )

        self._filtr_miesiaca = QComboBox()
        self._filtr_miesiaca.addItem(_WSZYSTKIE_MIESIACE)
        self._filtr_miesiaca.currentTextChanged.connect(self._zastosuj_filtr)

        self._przycisk_eksport = QPushButton("Eksportuj do CSV")
        self._przycisk_przychod = QPushButton("Zaksięguj przychód…")
        self._przycisk_przychod.clicked.connect(self._zadaj_przychod)
        self._przycisk_wydruk = QPushButton("Drukuj KPiR…")
        self._przycisk_eksport_zamkniec = QPushButton("Eksportuj zamknięcia")
        self._przycisk_natura = QPushButton("Wynagrodzenie w naturze…")
        self._przycisk_natura.setEnabled(False)
        self._przycisk_natura.clicked.connect(self._zadaj_nature)
        self._przycisk_korekta_vat = QPushButton("Korekta VAT po utracie zwolnienia…")
        self._przycisk_korekta_vat.setToolTip(
            "Zmniejsza koszty o VAT odliczony przed utratą zwolnienia z VAT (art. 113 ust. 5 VAT). "
            "Wpis trafi do KPiR w miesiącu po utracie zwolnienia i zmniejszy koszty roku, do którego należy ten miesiąc."
        )
        self._przycisk_korekta_vat.clicked.connect(self._zadaj_korekte_vat)

        # `naglowek_ekranu` (rola `tytul-ekranu`) zamiast
        # `<h2>` — tekst zmienia się w biegu (rok/błąd), więc konstruktor
        # zostaje pusty i dalsze `.setText` dostają CZYSTY napis, bez
        # znaczników (`naglowek_ekranu` sam ustawia `Qt.TextFormat.PlainText`).
        self._etykieta_naglowek = naglowek_ekranu()

        # Trzy kafle roku — TYLKO liczby realnie wyliczalne z wierszy
        # KPIR (patrz `_aktualizuj_kafle_roku`), zero liczb wstawionych
        # dla układu.
        self._kafel_zapisy = _Kafel("Zapisów w roku")
        self._kafel_przychod = _Kafel("Przychód narastająco")
        self._kafel_koszty = _Kafel("Koszty narastająco")
        pasek_kafli = QHBoxLayout()
        pasek_kafli.addWidget(self._kafel_zapisy)
        pasek_kafli.addWidget(self._kafel_przychod)
        pasek_kafli.addWidget(self._kafel_koszty)

        # Stan 3 (rok bez ani jednego wpisu) — patrz docstring modułu,
        # sekcja „Redesign — weryfikacja bram ". `_filtr_miesiaca`
        # wypełnia się WYŁĄCZNIE miesiącami obecnymi w `wiersze` (patrz
        # `ustaw_wiersze` niżej), więc wybranie miesiąca z listy nigdy
        # nie daje zera wierszy — ten filtr nie potrafi wytworzyć stanu 4
        # (pusto PO filtrze).
        self._pusty_stan = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")
        # przycisk główny, wzorem `pulpit.py`/`dokumenty.py`
        # — dodany RAZ tutaj, bo `PustyStan.ustaw` (wołane co odświeżkę
        # z `_aktualizuj_widocznosc`) nie dotyka `_przyciski`, tylko
        # tekstów.
        self._przycisk_pierwszy_krok = QPushButton("Przejdź do pierwszego kroku")
        self._przycisk_pierwszy_krok.clicked.connect(
            lambda: self.krok_wybrany.emit("dokumenty")
        )
        self._pusty_stan.dodaj_przycisk(self._przycisk_pierwszy_krok, glowny=True)

        self._stos = QStackedWidget()
        self._stos.addWidget(self._tabela)
        self._stos.addWidget(self._pusty_stan)

        # Stan 5 (błąd odczytu) — zdanie osobne od `_pusty_stan`, patrz
        # docstring modułu. Zawsze obecna w układzie, pusty tekst poza
        # błędem.
        self._etykieta_stan = QLabel()
        self._etykieta_stan.setWordWrap(True)
        self._etykieta_stan.setVisible(False)

        # Osiem elementów z długimi napisami nie mieści się w jednej linii, więc rząd zawija się.
        pasek = RzadZawijany()
        pasek.addWidget(QLabel("Miesiąc:"))
        pasek.addWidget(self._filtr_miesiaca)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_przychod)
        pasek.addWidget(self._przycisk_natura)
        pasek.addWidget(self._przycisk_korekta_vat)
        pasek.addWidget(self._przycisk_wydruk)
        pasek.addWidget(self._przycisk_eksport_zamkniec)
        pasek.addWidget(self._przycisk_eksport)
        self._pasek_akcji = pasek

        # Szerokość (pomiar potwierdzony testem
        # `test_ksiega_miesci_sie_w_budzecie_szerokosci`
        # pod `QT_QPA_PLATFORM=offscreen` — czyli DOKŁADNIE tak, jak liczy
        # cały pakiet testów GUI): `minimumSizeHint` ekranu urósł 804 -> 1000
        # i aż do 1279 pod offscreen —
        # winowajcy TRZEJ, nie jeden:
        #   1. `PustyStan` ma STAŁĄ ilustrację (~390 px, `Fixed` w poziomie)
        #      plus przycisk „Przejdź do pierwszego kroku” (tekst się nie
        #      zawija);
        #   2. `pasek_kafli` — trzy `_Kafel` (`QGroupBox`) z tytułami typu
        #      „Przychód narastająco”: tytuł `QGroupBox` NIE daje się
        #      eliptować ani zawinąć, więc jego naturalna szerokość (zależna
        #      od metryk czcionki — pod offscreen inna niż na żywym oknie)
        #      wchodzi wprost do `minimumSizeHint` w CAŁOŚCI;
        #   3. `pasek` (filtr miesiąca + „Eksportuj do CSV”) — z tego samego
        #      powodu, choć mniej dotkliwie.
        # `QHBoxLayout`/`QVBoxLayout` liczą `minimumSizeHint` z SUMY (poziom)
        # albo MAKSIMUM (pion) minimów WSZYSTKICH widocznych dzieci — wagi
        # 3:2 `self._srodek` rządzą tylko podziałem miejsca PONAD te minima,
        # węższa/schowana karta szczegółów nic tu nie daje.
        #
        # Naprawa: JEDNA `QScrollArea` (ten sam trik co 
        # `podatki.py`) na WSZYSTKICH trzech elementach razem (`pasek_kafli`,
        # `pasek`, `self._etykieta_stan`, `self._stos` — patrz `_tresc`
        # niżej), nie tylko na stosie: samą ramkę ma minimum rzędu ramki
        # przewijania, a `setWidgetResizable(True)` i tak daje treści PEŁNĄ
        # dostępną szerokość w praktyce (realny budżet stosu, ~900 px, jest
        # i tak większy niż naturalna treść) — poziomy scroll to WYŁĄCZNIE
        # awaryjna siatka bezpieczeństwa na oknie węższym niż dziś ktokolwiek
        # testuje, nie normalny widok.
        _tresc = QWidget()
        _uklad_tresci = QVBoxLayout(_tresc)
        _uklad_tresci.setContentsMargins(0, 0, 0, 0)
        _uklad_tresci.addLayout(pasek_kafli)
        _uklad_tresci.addLayout(pasek)
        _uklad_tresci.addWidget(self._etykieta_stan)
        _uklad_tresci.addWidget(self._stos, 1)

        self._przewijanie_stosu = QScrollArea()
        self._przewijanie_stosu.setWidgetResizable(True)
        self._przewijanie_stosu.setFrameShape(QScrollArea.Shape.NoFrame)
        self._przewijanie_stosu.setWidget(_tresc)

        karta_ksiegi = Karta()
        karta_ksiegi.dodaj(self._etykieta_naglowek)
        karta_ksiegi.dodaj(self._przewijanie_stosu, 1)

        self._szczegoly = PanelSzczegolow()
        self._szczegoly_pusto = QLabel(_SZCZEGOLY_PUSTO)
        self._szczegoly_pusto.setProperty("rola", "podpis")
        self._szczegoly_pusto.setWordWrap(True)

        self._karta_szczegolow = Karta("Szczegóły wybranego wiersza")
        self._karta_szczegolow.dodaj(self._szczegoly_pusto)
        self._karta_szczegolow.dodaj(self._szczegoly)
        self._karta_szczegolow.uklad.addStretch(1)

        self._srodek = QHBoxLayout()
        self._srodek.setSpacing(styl.ODSTEP_L)
        self._srodek.addWidget(karta_ksiegi, 3)
        self._srodek.addWidget(self._karta_szczegolow, 2)

        uklad = QVBoxLayout(self)
        uklad.addLayout(self._srodek, 1)

        self._ustaw_szczegoly(None)

    @property
    def przycisk_eksport(self) -> QPushButton:
        """Ekspozycja przycisku dla `okno_glowne` — podłączenie do
        polecenia eksportu (wątek roboczy) zostaje poza tym widgetem,
        żeby ekran nie znał `WatekBazy`."""
        return self._przycisk_eksport

    @property
    def przycisk_wydruk(self) -> QPushButton:
        """Wydruk PDF księgi za rok; podłączenie do `polecenia.drukuj_ksiege` robi `okno_glowne`."""
        return self._przycisk_wydruk

    @property
    def przycisk_eksport_zamkniec(self) -> QPushButton:
        """Re-eksport zamknięć miesięcy; podłączenie do `polecenia.eksportuj_zamkniecia` robi `okno_glowne`."""
        return self._przycisk_eksport_zamkniec

    def dodaj_do_paska(self, widget: QWidget) -> None:
        """Dokłada widget przed przyciskiem eksportu. Ekran nie zna
        `WatekBazy`, więc panel pobierania pliku eksportu z serwera
        buduje `okno_glowne` i podaje go tutaj."""
        # `RzadZawijany` nie ma `insertWidget`: przycisk eksportu jest ostatni, więc zdejmujemy go,
        # dokładamy widget i wracamy z przyciskiem na koniec.
        eksport = self._pasek_akcji.takeAt(self._pasek_akcji.count() - 1)
        assert eksport is not None
        self._pasek_akcji.addWidget(widget)
        self._pasek_akcji.addItem(eksport)

    def ustaw_wiersze(self, rok: int, wiersze: tuple[WierszKpir, ...]) -> None:
        self._wszystkie_wiersze = wiersze
        self._rok = rok
        self._etykieta_naglowek.setText(f"Księga — rok {rok}")
        self._etykieta_stan.setText("")
        self._etykieta_stan.setVisible(False)
        self._aktualizuj_kafle_roku(wiersze)

        wybrany = self._filtr_miesiaca.currentText()
        self._filtr_miesiaca.blockSignals(True)
        self._filtr_miesiaca.clear()
        self._filtr_miesiaca.addItem(_WSZYSTKIE_MIESIACE)
        miesiace = sorted({w.miesiac for w in wiersze})
        self._filtr_miesiaca.addItems(miesiace)
        indeks = self._filtr_miesiaca.findText(wybrany)
        self._filtr_miesiaca.setCurrentIndex(indeks if indeks >= 0 else 0)
        self._filtr_miesiaca.blockSignals(False)

        self._zastosuj_filtr(self._filtr_miesiaca.currentText())

    def _zastosuj_filtr(self, miesiac: str) -> None:
        if not miesiac or miesiac == _WSZYSTKIE_MIESIACE:
            widoczne = self._wszystkie_wiersze
        else:
            widoczne = tuple(w for w in self._wszystkie_wiersze if w.miesiac == miesiac)
        self._model.ustaw_wiersze(widoczne)
        self._ustaw_szczegoly(None)
        self._aktualizuj_widocznosc(widoczne)

    def pokaz_blad(self, wyjatek: BaseException) -> None:
        """Stan 5 —
        wołane z `OknoGlowne._blad`, gdy `pobierz_wiersze_ksiegi` wróci
        wyjątkiem zamiast wynikiem. Wzorzec: `EkranPulpit.pokaz_blad`,
        wołany z tego samego miejsca.

        Luka, którą to zamyka: okno
        komunikatu znika po kliknięciu OK, a ekran zostawał z tabelą
        sprzed błędu albo z pustą — czyli „nie udało się wczytać księgi"
        wyglądało dokładnie tak samo jak „sprawdzone, rok bez wpisów".
        W księdze podatkowej to najgorsze możliwe pomylenie: pusta KPiR
        za rok, w którym wpisy były, to obraz zerowego przychodu.

        Dlatego tabela jest CZYSZCZONA, a nie zostawiana z poprzednią
        treścią: wiersze sprzed błędu opisują stan sprzed odczytu, który
        się nie udał, a nagłówek nad nimi mówiłby o roku, którego nie
        wczytano. „NIE WIADOMO" jest tu celowo innym zdaniem niż „Brak
        wpisów …" ze stanu 3 — pierwsze znaczy „dane nieznane", drugie
        „sprawdzone i puste". Bitmapy tu nie ma — patrz docstring modułu,
        sekcja „Redesign — weryfikacja bram "."""
        self._wszystkie_wiersze = ()
        self._model.ustaw_wiersze(())
        self._etykieta_naglowek.setText("Księga — błąd wczytywania danych")
        self._aktualizuj_kafle_roku(())
        self._ustaw_szczegoly(None)
        # Filtr miesiąca opisywałby miesiące z nieudanego odczytu —
        # zostaje sama pozycja neutralna, żeby nie sugerował, że wiadomo,
        # które miesiące rok zawiera.
        self._filtr_miesiaca.blockSignals(True)
        self._filtr_miesiaca.clear()
        self._filtr_miesiaca.addItem(_WSZYSTKIE_MIESIACE)
        self._filtr_miesiaca.setCurrentIndex(0)
        self._filtr_miesiaca.blockSignals(False)
        self._etykieta_stan.setText(
            f"NIE WIADOMO — nie udało się wczytać księgi ({nazwa_bledu(wyjatek)}). "
            "To NIE znaczy, że rok jest bez wpisów. Treść błędu: patrz okno "
            "komunikatu. Odśwież ekran, aby spróbować ponownie."
        )
        self._etykieta_stan.setVisible(True)
        # gdyby błąd nadszedł zaraz PO roku bez wpisów, karta
        # szczegółów byłaby wciąż schowana z `_aktualizuj_widocznosc` —
        # stan 5 zawsze pokazuje tabelę (pustą) obok panelu, nigdy samą
        # ilustrację, więc wraca widoczna.
        self._karta_szczegolow.setVisible(True)
        self._stos.setCurrentWidget(self._tabela)

    def _aktualizuj_widocznosc(self, widoczne: tuple[WierszKpir, ...]) -> None:
        # Rok bez ani jednego wpisu (stan 3, "pusty pierwotny") — jedyny
        # sposób, w jaki ta tabela może być pusta, skoro filtr nie
        # potrafi wytworzyć stanu 4 (patrz `ustaw_wiersze`). Zdanie
        # prowadzi do akcji (wystaw fakturę / zaksięguj koszt), nie
        # zostawia gołej tabeli — teraz przez `PustyStan`, który
        # ZASTĘPUJE tabelę, a nie stoi obok niej.
        #
        # (re-weryfikacja): karta „Szczegóły" obok, pusta,
        # zabierała ~310 px, a `PustyStan` w pozostałych ~3/5 szerokości
        # zwężał własną kolumnę tekstu do ~120 px — zdanie łamało się na
        # cztery linie po 1-2 słowa. Panel szczegółów nie ma o czym
        # mówić, gdy wiersza do wybrania nie ma wcale (`_ustaw_szczegoly
        # (None)` w `_zastosuj_filtr` to i tak już czyści), więc w stanie
        # 3 znika CAŁKIEM — `PustyStan` dostaje pełną szerokość `srodek`.
        if widoczne:
            self._karta_szczegolow.setVisible(True)
            self._stos.setCurrentWidget(self._tabela)
            return
        self._karta_szczegolow.setVisible(False)
        self._pusty_stan.ustaw(
            STAN_INFORMACJA,
            "pusty-dokumenty",
            plakietka=_PLAKIETKA_PUSTO,
            naglowek=f"Brak wpisów w KPIR za rok {self._rok}.",
            opis=_OPIS_PUSTO,
        )
        self._stos.setCurrentWidget(self._pusty_stan)

    def _aktualizuj_kafle_roku(self, wiersze: tuple[WierszKpir, ...]) -> None:
        """Trzy liczby roku — CAŁEGO roku, nie przefiltrowanego widoku
        (ta sama zasada co sumy narastająco w kolumnach tabeli, patrz
        docstring modułu, akapit o filtrowaniu). Wołane WYŁĄCZNIE z
        `ustaw_wiersze`/`pokaz_blad`, nigdy z `_zastosuj_filtr`."""
        self._kafel_zapisy.ustaw(str(len(wiersze)))
        if wiersze:
            ostatni = max(wiersze, key=lambda w: w.lp)
            self._kafel_przychod.ustaw(f"{formatuj_kwote(ostatni.przychod_narastajaco)} zł")
            self._kafel_koszty.ustaw(f"{formatuj_kwote(ostatni.koszty_narastajaco)} zł")
        else:
            self._kafel_przychod.ustaw(_BRAK)
            self._kafel_koszty.ustaw(_BRAK)

    def _zadaj_przychod(self) -> None:
        dialog = _PrzychodDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.przychod_zadany.emit(dialog.wartosci())

    def _zadaj_nature(self) -> None:
        wiersz = self._wybrany
        if wiersz is None:
            return
        kwota, zatwierdzono = QInputDialog.getText(
            self,
            "Wynagrodzenie w naturze",
            f"Wynagrodzenie w naturze z kolumny 14 wpisu {wiersz.lp} (koszt w innej kolumnie), zł:",
        )
        if zatwierdzono and kwota.strip():
            self.natura_zadana.emit(wiersz.id, kwota.strip())

    def _zadaj_korekte_vat(self) -> None:
        if self._rok is None:
            return
        # Wpis trafia do KPiR i nie ma przeksięgowania, więc przed zapisem pytamy.
        odpowiedz = QMessageBox.question(
            self,
            "Korekta VAT po utracie zwolnienia",
            "Zapisać korektę kosztu o VAT? Wpis trafi do KPiR w miesiącu po utracie zwolnienia i zmniejszy "
            "koszty roku, do którego należy ten miesiąc. Drugi wpis za ten sam miesiąc zostanie odrzucony.",
        )
        if odpowiedz == QMessageBox.StandardButton.Yes:
            self.korekta_vat_zadana.emit(self._rok)

    def _zaznaczenie_zmieniona(self, *_args: object) -> None:
        indeksy = self._tabela.selectionModel().selectedRows()
        if not indeksy:
            self._ustaw_szczegoly(None)
            return
        self._ustaw_szczegoly(self._model.wiersz(indeksy[0].row()))

    def _ustaw_szczegoly(self, wiersz: WierszKpir | None) -> None:
        self._wybrany = wiersz
        # Wynagrodzenie w naturze ma sens tylko przy wpisie, który niesie kolumnę 14.
        self._przycisk_natura.setEnabled(wiersz is not None and wiersz.kol14_wynagrodzenia != 0)
        if wiersz is None:
            self._szczegoly.wyczysc()
            self._szczegoly.setVisible(False)
            self._szczegoly_pusto.setVisible(True)
            return
        self._szczegoly_pusto.setVisible(False)
        self._szczegoly.setVisible(True)
        self._szczegoly.ustaw(_szczegoly_wiersza(wiersz))

    def _dopasuj_naglowki(self) -> None:
        """Nagłówek wyrównany do lewej i obcinany na KOŃCU (nigdy na
        początku): wyśrodkowany nagłówek
        obcina się po obu stronach i traci początek słowa. Szerokość
        każdej kolumny liczona z krótkiego nagłówka
        (`ModelKsiegi.headerData`, `Qt.DisplayRole`), więc mieści się w
        całości niezależnie od danych w komórkach."""
        naglowek = self._tabela.horizontalHeader()
        naglowek.setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        naglowek.setTextElideMode(Qt.TextElideMode.ElideRight)

        metryki = QFontMetrics(naglowek.font())
        _ZAPAS_PX = 24  # margines + miejsce na strzałkę sortowania
        for kolumna in range(self._model.columnCount()):
            tekst = self._model.headerData(
                kolumna, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole
            )
            self._tabela.setColumnWidth(
                kolumna, metryki.horizontalAdvance(str(tekst)) + _ZAPAS_PX
            )
