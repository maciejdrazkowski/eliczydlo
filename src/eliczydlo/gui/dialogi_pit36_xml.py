"""Panel „Zeznanie PIT-36 (skala podatkowa)” na ekranie Podatki i jego dialog danych.

Przycisk „Plik XML PIT-36 za rok” woła `polecenia.zapisz_xml_pit36` na wątku
roboczym, czyli tę samą funkcję co CLI `podatki pit36-xml --rok`. Okno niczego
nie liczy: wydruk pokazuje tekst usługi (`polecenia.wydruk_kontrolny_xml_pit36`).
Dane zeznania (adres zamieszkania, małżonek) wpisuje `DialogDanePit36` i zapisuje
je `polecenia.zapisz_dane_pit36`, czyli ta sama funkcja co CLI `podatki
pit36-dane ustaw`. Forma skali i rola JDG pilnuje usługa; jej odmowa wraca
wyjątkiem domenowym i zostaje pod przyciskiem."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PrzyciskPlikuSerwera
from eliczydlo.gui.powloka import zastosuj_wyglad_tabeli
from eliczydlo.gui.stan_aplikacji import dolna_granica_roku
from eliczydlo.gui.uklady import RzadZawijany
from eliczydlo.gui.watek_bazy import WatekBazy

if TYPE_CHECKING:
    from decimal import Decimal

    from eliczydlo.podatki.pit36_ulgi import Dziecko, UlgiZeznania
    from eliczydlo.uslugi.podatki import ZeznaniePit36Xml

_POL_XML_PIT36 = "podatki_pit36_xml"
_POL_DANE_PIT36 = "podatki_pit36_dane"
_POL_POLA_PIT36 = "podatki_pola_pit36"
_POL_WYDRUK_PIT36 = "podatki_pit36_wydruk"
_POL_ULGI_LISTA = "podatki_pit36_ulgi_lista"
_POL_ULGA_DODAJ = "podatki_pit36_ulga_dodaj"
_POL_ULGA_USUN = "podatki_pit36_ulga_usun"
_POL_PROG_KOREKTY = "podatki_pit36_prog_korekty"
#: Napis pola uzasadnienia przed odpowiedzią usługi o próg z art. 81 § 2b OP.
_NAPIS_UZASADNIENIA_BEZ_PROGU = "Uzasadnienie korekty (przy nadpłacie ponad próg z art. 81 § 2b OP)"

_ZDANIE_ULGI_PUSTE = (
    "Ulgi za wybrany rok: dzieci do ulgi na dzieci, wpłaty na IKZE, darowizny i internet. "
    "Brak wpisu oznacza brak ulgi."
)
_NAZWY_RODZAJOW_ULGI = {"dziecko": "Dziecko", "ikze": "IKZE", "darowizna": "Darowizna", "internet": "Internet"}
#: Rodzaje w kolejności listy wyboru; klucz to `rodzaj` z `polecenia.dodaj_ulge_pit36`.
_RODZAJE_ULGI: tuple[tuple[str, str], ...] = (
    ("dziecko", "Dziecko do ulgi na dzieci (art. 27f)"),
    ("ikze", "Wpłata na IKZE (art. 26 ust. 1 pkt 2b)"),
    ("darowizna", "Darowizna (art. 26 ust. 1 pkt 9)"),
    ("internet", "Wydatki na internet (art. 26 ust. 1 pkt 6a)"),
)
#: Pola dialogu dla każdego rodzaju; nazwy to parametry `polecenia.dodaj_ulge_pit36`.
_POLA_ULGI: dict[str, tuple[str, ...]] = {
    "dziecko": (
        "imie", "nazwisko", "data_urodzenia", "pesel", "miesiace", "odlicza", "samotnie_wychowuje", "ma_orzeczenie",
        "pelnoletnie_ust6",
    ),
    "ikze": ("data_wplaty", "kwota"),
    "darowizna": ("rodzaj_darowizny", "nazwa", "identyfikator", "kraj", "kwota"),
    "internet": ("wydatki", "rok_pierwszego"),
}
_ETYKIETY_POL_ULGI: dict[str, str] = {
    "imie": "Imię dziecka",
    "nazwisko": "Nazwisko dziecka",
    "data_urodzenia": "Data urodzenia dziecka (RRRR-MM-DD)",
    "pesel": "PESEL dziecka (puste, gdy brak)",
    "miesiace": "Miesiące ulgi w roku (od 1 do 12)",
    "odlicza": "Ulgę odlicza",
    "samotnie_wychowuje": "Podatnik samotnie wychowuje dziecko (art. 6 ust. 4c)",
    "ma_orzeczenie": "Dziecko ma orzeczenie (art. 26 ust. 7d)",
    "pelnoletnie_ust6": (
        "Dziecko pełnoletnie (art. 27f ust. 6): pkt 2 – zasiłek pielęgnacyjny albo renta socjalna; pkt 3 – uczy się "
        "do 25. roku życia, a dochody i przychody dziecka nie przekraczają 12-krotności renty socjalnej (art. 6 ust. 4e)"
    ),
    "data_wplaty": "Data wpłaty na IKZE (RRRR-MM-DD)",
    "kwota": "Kwota (zł, z groszami)",
    "rodzaj_darowizny": "Rodzaj darowizny",
    "nazwa": "Nazwa obdarowanego",
    "identyfikator": "KRS albo NIP obdarowanego",
    "kraj": "Kraj obdarowanego (dwie wielkie litery, np. PL)",
    "wydatki": "Wydatki na internet w roku (zł)",
    "rok_pierwszego": "Rok pierwszego odliczenia",
}
#: Pola o zamkniętym zbiorze wartości; pierwsza pozycja to puste „wybierz”, nie wartość domyślna.
_WYBORY_ULGI: dict[str, tuple[tuple[str, str], ...]] = {
    "odlicza": (("podatnik", "podatnik"), ("malzonek", "małżonek")),
    "samotnie_wychowuje": (("tak", "tak"), ("nie", "nie")),
    "ma_orzeczenie": (("tak", "tak"), ("nie", "nie")),
    "pelnoletnie_ust6": (
        ("nie", "nie"),
        ("pkt2", "pkt 2: zasiłek pielęgnacyjny albo renta socjalna"),
        ("pkt3", "pkt 3: uczy się do 25. roku życia, dochód do progu z ust. 4e"),
    ),
    "rodzaj_darowizny": (
        ("pozytku", "pozytku"),
        ("kultu", "kultu"),
        ("krwiodawstwa", "krwiodawstwa"),
        ("ksztalcenia", "kształcenia"),
        ("odbudowy", "odbudowa Pałacu Saskiego, Pałacu Brühla i kamienic przy Królewskiej"),
        ("odrebna", "odrębna ustawa"),
    ),
}

_ZDANIE_PUSTE = (
    "Plik powstaje po kliknięciu: program zapisuje zeznanie PIT-36 za wybrany rok "
    "jako XML wzoru z CRD, sprawdza go schematem XSD i pokazuje wydruk kontrolny. "
    "Przed pierwszym plikiem wpisz dane zeznania (adres, małżonek przy wspólnym rozliczeniu)."
)

_ZDANIE_NIEAKTUALNE = (
    "Wpłaty się zmieniły: plik XML i wydruk są nieaktualne. Zapisz plik ponownie."
)

#: Pola adresu i małżonka w kolejności formularza; klucze to parametry usługi.
_POLA_ADRESU: tuple[tuple[str, str], ...] = (
    ("wojewodztwo", "Województwo"),
    ("powiat", "Powiat"),
    ("gmina", "Gmina"),
    ("miejscowosc", "Miejscowość"),
    ("kod_pocztowy", "Kod pocztowy"),
    ("ulica", "Ulica (puste, gdy brak)"),
    ("nr_domu", "Nr domu"),
    ("nr_lokalu", "Nr lokalu (puste, gdy brak)"),
)
_POLA_MALZONKA: tuple[tuple[str, str], ...] = (
    ("malzonek_nip", "NIP małżonka"),
    ("malzonek_imie", "Imię małżonka"),
    ("malzonek_nazwisko", "Nazwisko małżonka"),
    ("malzonek_data_urodzenia", "Data urodzenia małżonka (RRRR-MM-DD)"),
    ("malzonek_przychod", "Przychód małżonka ze stosunku pracy (zł)"),
    ("malzonek_koszty", "Koszty uzyskania małżonka (zł)"),
    ("malzonek_zaliczka", "Zaliczka pobrana przez płatnika małżonka (zł, pełne złote)"),
    ("malzonek_skladki_spoleczne", "Składki na ubezpieczenia społeczne małżonka (zł, z groszami)"),
)
#: Sposób zaliczek małżonka (`podatki.zaliczki_sposob`). Pusty wybór nie jest wartością: zostawia zapisaną
#: wcześniej, a gdy jej nie ma, zeznanie odmawia. Nie ma wyboru domyślnego.
_SPOSOBY_MALZONKA: tuple[tuple[str, str], ...] = (
    ("", "bez zmiany (zostaje zapisana wartość)"),
    ("miesieczne", "miesięczne (bez pozycji w zeznaniu)"),
    ("kwartalne", "kwartalne (pozycja P_53)"),
    ("uproszczone", "uproszczone (pozycja P_55)"),
)


#: Pola dochodu małżonka rozliczającego się osobno; klucze to parametry usługi (bez wartości domyślnej).
_POLA_MALZONKA_OSOBNO: tuple[tuple[str, str], ...] = (
    ("malzonek_osobno_dochod", "Dochód małżonka osobno przed składkami (zł, z groszami)"),
    ("malzonek_osobno_skladki_spoleczne", "Składki społeczne małżonka osobno (zł, z groszami)"),
)
#: Stan cywilny za rok; pierwsza pozycja to „bez zmiany”, czyli zostaje zapisana wartość.
_STANY_CYWILNE_OPCJE: tuple[tuple[str, str], ...] = (
    ("malzenstwo_caly_rok", "w małżeństwie przez cały rok"),
    ("slub_w_trakcie_roku", "ślub w trakcie roku"),
    ("inny", "inny"),
)


class DialogDanePit36(QDialog):
    """Formularz danych zeznania PIT-36. Puste pola małżonka znaczą rozliczenie
    indywidualne; częściowo wypełnione pola odrzuca usługa, nie dialog."""

    def __init__(self, rok: int, parent: QWidget | None = None, *, zapisane: dict[str, str] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Dane zeznania PIT-36 za {rok}")
        self._zapisane = zapisane or {}
        self._pola: dict[str, QLineEdit] = {}

        formularz = QFormLayout()
        for klucz, etykieta in _POLA_ADRESU:
            formularz.addRow(etykieta, self._pole(klucz))
        formularz.addRow(QLabel("Małżonek przy wspólnym rozliczeniu (wszystkie pola puste = rozliczenie indywidualne):"))
        for klucz, etykieta in _POLA_MALZONKA:
            formularz.addRow(etykieta, self._pole(klucz))
        self._sposob = QComboBox()
        self._sposob.setObjectName("pit36_dane_malzonek_sposob_zaliczek")
        for wartosc, etykieta in _SPOSOBY_MALZONKA:
            self._sposob.addItem(etykieta, wartosc)
        self._sposob.setCurrentIndex(max(self._sposob.findData(self._zapisane.get("malzonek_sposob_zaliczek", "")), 0))
        formularz.addRow("Sposób wpłacania zaliczek małżonka", self._sposob)
        self._stan = QComboBox()
        self._stan.setObjectName("pit36_dane_stan_cywilny")
        self._stan.addItem("bez zmiany (zostaje zapisana wartość)", "")
        for wartosc, etykieta in _STANY_CYWILNE_OPCJE:
            self._stan.addItem(etykieta, wartosc)
        self._stan.setCurrentIndex(max(self._stan.findData(self._zapisane.get("stan_cywilny", "")), 0))
        formularz.addRow("Stan cywilny za rok (ulga na dzieci go wymaga)", self._stan)
        formularz.addRow(QLabel("Małżonek rozliczający się osobno (wszystkie pola puste = bez zmiany):"))
        for klucz, etykieta in _POLA_MALZONKA_OSOBNO:
            formularz.addRow(etykieta, self._pole(klucz))
        self._usun_osobno = QCheckBox("Usuń zapisany dochód małżonka rozliczającego się osobno")
        self._usun_osobno.setObjectName("pit36_dane_usun_malzonka_osobno")
        formularz.addRow(self._usun_osobno)
        self._usun_osobno.toggled.connect(self._przy_usunieciu_osobno)

        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def _pole(self, klucz: str) -> QLineEdit:
        pole = QLineEdit(self._zapisane.get(klucz, ""))
        pole.setObjectName(f"pit36_dane_{klucz}")
        self._pola[klucz] = pole
        return pole

    def _przy_usunieciu_osobno(self, usun: bool) -> None:
        """Usunięcie dochodu osobno kasuje też jego pola: usługa odmawia, gdy usunięcie idzie razem z wartościami,
        więc pola wysyłają się puste. Odznaczenie przywraca zapisane wartości."""
        for klucz, _etykieta in _POLA_MALZONKA_OSOBNO:
            pole = self._pola[klucz]
            pole.setText("" if usun else self._zapisane.get(klucz, ""))
            pole.setEnabled(not usun)

    def wartosci(self) -> dict[str, str]:
        """Wpisane napisy (bez spacji na brzegach) pod nazwami parametrów usługi."""
        wartosci = {klucz: pole.text().strip() for klucz, pole in self._pola.items()}
        wartosci["malzonek_sposob_zaliczek"] = self._sposob.currentData() or ""
        wartosci["stan_cywilny"] = self._stan.currentData() or ""
        wartosci["usun_malzonka_osobno"] = "tak" if self._usun_osobno.isChecked() else ""
        return wartosci


def _tekst_pola(pole: QWidget) -> str:
    if isinstance(pole, QComboBox):
        wartosc = pole.currentData()
        return wartosc if isinstance(wartosc, str) else ""
    return pole.text().strip() if isinstance(pole, QLineEdit) else ""


_ODPOWIEDZI_PELNOLETNIE_OKNO: dict[int, str] = {0: "nie", 2: "pkt 2", 3: "pkt 3"}


def _opis_pelnoletnie_okno(d: Dziecko) -> str:
    """`, pełnoletnie: …` przy dziecku z odpowiedzią o pełnoletnim uczącym się; bez odpowiedzi nic nie dopisuje."""
    if d.pelnoletnie_ust6 is None:
        return ""
    return f", pełnoletnie: {_ODPOWIEDZI_PELNOLETNIE_OKNO[d.pelnoletnie_ust6]}"


def _wiersze_ulg(ulgi: UlgiZeznania) -> list[tuple[str, int | None, str]]:
    """Wiersze karty ulg: rodzaj, numer wpisu (internet go nie ma) i opis z danych usługi."""
    wiersze: list[tuple[str, int | None, str]] = [
        (
            "dziecko",
            d.id,
            f"{d.imie} {d.nazwisko}, ur. {d.data_urodzenia.isoformat()}, miesięcy {d.miesiace}, "
            f"odlicza: {d.odlicza}{_opis_pelnoletnie_okno(d)}",
        )
        for d in ulgi.dzieci
    ]
    wiersze += [("ikze", w.id, f"{w.data_wplaty.isoformat()}, {w.kwota} zł") for w in ulgi.ikze]
    wiersze += [("darowizna", d.id, f"{d.rodzaj}, {d.nazwa_obdarowanego}, {d.kwota} zł") for d in ulgi.darowizny]
    if ulgi.internet is not None:
        wiersze.append(
            (
                "internet",
                None,
                f"{ulgi.internet.wydatki} zł, od roku {ulgi.internet.rok_pierwszego_odliczenia}",
            )
        )
    return wiersze


class DialogUlgaPit36(QDialog):
    """Dodanie jednej ulgi do zeznania PIT-36 za rok. Rodzaj pokazuje swoje pola, a żadne
    pole nie ma wartości domyślnej: pusty albo zły wpis odrzuca usługa, dialog niczego nie dopisuje."""

    def __init__(self, rok: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Dodaj ulgę do zeznania PIT-36 za {rok}")
        self._rodzaj = QComboBox()
        self._rodzaj.setObjectName("pit36_ulga_rodzaj")
        self._rodzaj.addItem("(wybierz rodzaj)", None)
        for klucz, etykieta in _RODZAJE_ULGI:
            self._rodzaj.addItem(etykieta, klucz)
        self._pola: dict[str, QWidget] = {}

        self._formularz = QFormLayout()
        self._formularz.addRow("Rodzaj ulgi", self._rodzaj)
        for klucz, etykieta in _ETYKIETY_POL_ULGI.items():
            self._formularz.addRow(etykieta, self._pole(klucz))

        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(self._formularz)
        uklad.addWidget(przyciski)
        self._rodzaj.currentIndexChanged.connect(lambda _indeks: self._pokaz_pola())
        self._pokaz_pola()

    def _pole(self, klucz: str) -> QWidget:
        if klucz in _WYBORY_ULGI:
            wybor = QComboBox()
            wybor.addItem("(wybierz)", None)
            for wartosc, opis in _WYBORY_ULGI[klucz]:
                wybor.addItem(opis, wartosc)
            wybor.setObjectName(f"pit36_ulga_{klucz}")
            self._pola[klucz] = wybor
            return wybor
        pole = QLineEdit()
        pole.setObjectName(f"pit36_ulga_{klucz}")
        self._pola[klucz] = pole
        return pole

    def rodzaj(self) -> str | None:
        wartosc = self._rodzaj.currentData()
        return wartosc if isinstance(wartosc, str) else None

    def _pokaz_pola(self) -> None:
        widoczne = _POLA_ULGI.get(self.rodzaj() or "", ())
        for klucz, pole in self._pola.items():
            pokaz = klucz in widoczne
            pole.setVisible(pokaz)
            etykieta = self._formularz.labelForField(pole)
            if etykieta is not None:
                etykieta.setVisible(pokaz)

    def wartosci(self) -> dict[str, str]:
        """Pola wybranego rodzaju pod nazwami parametrów `polecenia.dodaj_ulge_pit36`, bez spacji
        na brzegach. Pole bez wyboru daje pusty napis, a odmowa zostaje po stronie usługi."""
        return {klucz: _tekst_pola(self._pola[klucz]) for klucz in _POLA_ULGI.get(self.rodzaj() or "", ())}


class PanelXmlPit36(QGroupBox):
    """Grupa „Zeznanie PIT-36 (skala podatkowa)”: rok, przycisk pliku XML,
    przycisk danych zeznania, komunikat (sukces albo odmowa), ścieżka i wydruk."""

    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        rok_domyslny: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Zeznanie PIT-36 (skala podatkowa)", parent)
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, lambda _entity_id: self.wyczysc())
        self._selektor_rok = QSpinBox()
        self._selektor_rok.setRange(dolna_granica_roku(rok_domyslny), 2100)
        self._selektor_rok.setValue(rok_domyslny)
        self._przycisk = QPushButton("Plik XML PIT-36 za rok")
        self._przycisk.setObjectName("pit36_xml_przycisk")
        self._przycisk_dane = QPushButton("Dane zeznania PIT-36…")
        self._przycisk_dane.setObjectName("pit36_dane_przycisk")
        self._przycisk_wydruk = QPushButton("Wydruk PIT-36 (.md)")
        self._przycisk_wydruk.setObjectName("pit36_wydruk_przycisk")
        # Korekta złożonego zeznania (CelZlozenia 2). Uzasadnienie wymagane przy nadpłacie ponad próg;
        # usługa to sprawdza.
        self._korekta = QCheckBox("Korekta złożonego zeznania")
        self._korekta.setObjectName("pit36_xml_korekta")
        self._uzasadnienie = QLineEdit()
        self._uzasadnienie.setObjectName("pit36_xml_uzasadnienie")
        self._uzasadnienie.setPlaceholderText(_NAPIS_UZASADNIENIA_BEZ_PROGU)

        # Rząd zawija elementy na wąskim oknie, zamiast rozpychać panel do sumy ich szerokości.
        uklad_akcji = RzadZawijany()
        uklad_akcji.addWidget(QLabel("Rok:"))
        uklad_akcji.addWidget(self._selektor_rok)
        uklad_akcji.addWidget(self._przycisk_dane)
        uklad_akcji.addWidget(self._korekta)
        uklad_akcji.addWidget(self._uzasadnienie)
        uklad_akcji.addWidget(self._przycisk)
        uklad_akcji.addWidget(self._przycisk_wydruk)
        uklad_akcji.addStretch()

        self._komunikat = QLabel(_ZDANIE_PUSTE)
        self._komunikat.setWordWrap(True)
        self._komunikat.setObjectName("pit36_komunikat")
        self._komunikat.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self._karta_ulg = QGroupBox("Ulgi i odliczenia za rok (załącznik PIT/O)")
        self._karta_ulg.setObjectName("pit36_ulgi_karta")
        self._tabela_ulg = QTableWidget(0, 3)
        self._tabela_ulg.setObjectName("pit36_ulgi_tabela")
        self._tabela_ulg.setHorizontalHeaderLabels(["Rodzaj", "Nr", "Szczegóły"])
        zastosuj_wyglad_tabeli(self._tabela_ulg)
        self._tabela_ulg.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        # W przewijaniu ekranu tabela bez minimum ściska się do kilku pikseli, gdy okno jest niskie.
        self._tabela_ulg.setMinimumHeight(200)
        self._tabela_ulg.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela_ulg.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_ulg.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._przycisk_ulga_dodaj = QPushButton("Dodaj ulgę…")
        self._przycisk_ulga_dodaj.setObjectName("pit36_ulga_dodaj_przycisk")
        self._przycisk_ulga_usun = QPushButton("Usuń zaznaczoną ulgę")
        self._przycisk_ulga_usun.setObjectName("pit36_ulga_usun_przycisk")
        self._komunikat_ulg = QLabel(_ZDANIE_ULGI_PUSTE)
        self._komunikat_ulg.setWordWrap(True)
        self._komunikat_ulg.setObjectName("pit36_ulgi_komunikat")
        uklad_ulg = QVBoxLayout(self._karta_ulg)
        uklad_ulg.addWidget(self._tabela_ulg)
        uklad_przyciskow_ulg = QHBoxLayout()
        uklad_przyciskow_ulg.addWidget(self._przycisk_ulga_dodaj)
        uklad_przyciskow_ulg.addWidget(self._przycisk_ulga_usun)
        uklad_przyciskow_ulg.addStretch()
        uklad_ulg.addLayout(uklad_przyciskow_ulg)
        uklad_ulg.addWidget(self._komunikat_ulg)

        self._wydruk = QPlainTextEdit()
        self._wydruk.setObjectName("pit36_wydruk")
        self._wydruk.setReadOnly(True)
        self._wydruk.setMinimumHeight(160)

        self._otworz_plik = PrzyciskPlikuSerwera(watek, self, nazwa_rodzaju="plik XML PIT-36")
        self._otworz_plik.setObjectName("pit36_otworz_plik")

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_akcji)
        uklad.addWidget(self._komunikat)
        uklad.addWidget(self._karta_ulg)
        uklad.addWidget(self._otworz_plik)
        uklad.addWidget(self._wydruk)
        self._pokaz_wynik(False)

        self._przycisk.clicked.connect(self._zapisz_plik)
        self._przycisk_wydruk.clicked.connect(self._zapisz_wydruk)
        self._przycisk_dane.clicked.connect(self._zapisz_dane)
        self._przycisk_ulga_dodaj.clicked.connect(self._dodaj_ulge)
        self._przycisk_ulga_usun.clicked.connect(self._usun_ulge)
        self._selektor_rok.valueChanged.connect(lambda _rok: self._zmieniono_rok())
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.wynik_gotowy.connect(self._wynik_progu)
        self._watek.router_bledow.zarejestruj(_POL_XML_PIT36, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_DANE_PIT36, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_POLA_PIT36, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_WYDRUK_PIT36, self._blad_wydruku)
        for id_polecenia in (_POL_ULGI_LISTA, _POL_ULGA_DODAJ, _POL_ULGA_USUN):
            self._watek.router_bledow.zarejestruj(id_polecenia, self._blad_ulg)

    def uniewaznij(self) -> None:
        """Zmiana ewidencji wpłat: wydruk i ścieżka pliku nie odpowiadają już kwotom, więc znikają.
        Ulgi zostają, bo ich zmiana nie zmienia wpłat."""
        self._komunikat.setText(_ZDANIE_NIEAKTUALNE)
        self._pokaz_wynik(False)

    def wyczysc(self) -> None:
        """Stan jak po zbudowaniu, też po przełączeniu podmiotu: wydruk jednej firmy
        nie może wisieć pod nazwą drugiej."""
        self._komunikat.setText(_ZDANIE_PUSTE)
        self._wydruk.clear()
        self._pokaz_wynik(False)
        self._przycisk.setEnabled(True)
        self._przycisk_wydruk.setEnabled(True)
        self._przycisk_dane.setEnabled(True)
        self._tabela_ulg.setRowCount(0)
        self._komunikat_ulg.setText(_ZDANIE_ULGI_PUSTE)
        self._przycisk_ulga_dodaj.setEnabled(True)
        self._przycisk_ulga_usun.setEnabled(True)

    def odswiez(self) -> None:
        """Zleca odczyt ulg za rok ze spinera i progu korekty. Wołane z `EkranPodatki.odswiez`, a nie z
        konstruktora: pierwsze zlecenie ma iść z ekranu wpiętego w okno (`PowlokaEkranu`)."""
        self._odswiez_ulgi()
        self._kontekst.wyslij(self._watek, _POL_PROG_KOREKTY, polecenia.pobierz_prog_uzasadnienia_korekty)

    def _wynik_progu(self, id_polecenia: object, prog: Decimal) -> None:
        if id_polecenia != _POL_PROG_KOREKTY or not self._kontekst.przyjmij(id_polecenia):
            return
        self._uzasadnienie.setPlaceholderText(
            f"Uzasadnienie korekty (przy nadpłacie ponad {formatuj_kwote(prog)} zł)"
        )

    def _pokaz_wynik(self, widoczny: bool) -> None:
        # Przycisk pobrania nie idzie tutaj: jego widoczność ustawia tylko `ustaw_plik` (tryb zdalny, z plikiem).
        self._wydruk.setVisible(widoczny)
        if not widoczny:
            self._otworz_plik.ustaw_plik(None)

    def _uniewaznij_wynik(self, komunikat: str) -> None:
        """Zmiana danych, ulg albo roku czyni wydruk i plik XML nieaktualnymi: panel je czyści, żeby
        stare kwoty nie wisiały pod aktualnym zeznaniem."""
        self._wydruk.clear()
        self._pokaz_wynik(False)
        self._komunikat.setText(komunikat)

    def _zmieniono_rok(self) -> None:
        self._uniewaznij_wynik(_ZDANIE_PUSTE)
        self._odswiez_ulgi()

    def _zapisz_plik(self) -> None:
        rok = self._selektor_rok.value()
        self._przycisk.setEnabled(False)
        self._otworz_plik.ustaw_plik(None)
        self._kontekst.wyslij(
            self._watek,
            _POL_XML_PIT36,
            polecenia.zapisz_xml_pit36,
            rok,
            opis=f"Plik XML zeznania PIT-36 za {rok}",
            cel_zlozenia=2 if self._korekta.isChecked() else 1,
            uzasadnienie=self._uzasadnienie.text().strip() or None,
        )

    def _zapisz_wydruk(self) -> None:
        rok = self._selektor_rok.value()
        self._przycisk_wydruk.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_WYDRUK_PIT36,
            polecenia.zapisz_wydruk_pit36,
            rok,
            opis=f"Wydruk PIT-36 za {rok}",
        )

    def _zapisz_dane(self) -> None:
        # Zapis zastępuje cały wiersz roku, więc formularz zaczyna od danych, które już są w bazie.
        self._rok_danych = self._selektor_rok.value()
        self._przycisk_dane.setEnabled(False)
        self._kontekst.wyslij(self._watek, _POL_POLA_PIT36, polecenia.pola_danych_pit36, self._rok_danych)

    def _pokaz_formularz_danych(self, zapisane: dict[str, str]) -> None:
        self._przycisk_dane.setEnabled(True)
        rok = self._rok_danych
        dialog = DialogDanePit36(rok, parent=self, zapisane=zapisane)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._przycisk_dane.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_DANE_PIT36,
            polecenia.zapisz_dane_pit36,
            rok,
            opis=f"Dane zeznania PIT-36 za {rok}",
            **dialog.wartosci(),
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if id_polecenia in (_POL_ULGI_LISTA, _POL_ULGA_DODAJ, _POL_ULGA_USUN):
            self._wynik_ulg(id_polecenia, wynik)
            return
        if id_polecenia == _POL_POLA_PIT36:
            if self._kontekst.przyjmij(id_polecenia):
                self._pokaz_formularz_danych(wynik)  # type: ignore[arg-type]
            return
        if id_polecenia == _POL_DANE_PIT36:
            if not self._kontekst.przyjmij(id_polecenia):
                return
            self._przycisk_dane.setEnabled(True)
            self._uniewaznij_wynik(
                "Dane zeznania PIT-36 zapisane. Plik XML i wydruk za rok trzeba zapisać od nowa."
            )
            return
        if id_polecenia == _POL_WYDRUK_PIT36:
            if not self._kontekst.przyjmij(id_polecenia):
                return
            self._przycisk_wydruk.setEnabled(True)
            self._wydruk.clear()
            self._komunikat.setText(f"Wydruk PIT-36 zapisany: {wynik}")
            self._pokaz_wynik(False)
            # W trybie zdalnym wydruk leży na serwerze: przycisk go pobiera i otwiera (lokalnie się nie pojawia).
            self._otworz_plik.ustaw_plik(wynik)  # type: ignore[arg-type]
            return
        if id_polecenia != _POL_XML_PIT36:
            return
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk.setEnabled(True)
        zeznanie: ZeznaniePit36Xml = wynik  # type: ignore[assignment]
        self._komunikat.setText("Plik zapisany i zwalidowany schematem XSD. Sprawdź wydruk poniżej.")
        self._otworz_plik.ustaw_plik(zeznanie.sciezka)
        self._wydruk.setPlainText(polecenia.wydruk_kontrolny_xml_pit36(zeznanie))
        self._pokaz_wynik(True)

    def _blad_wydruku(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_wydruk.setEnabled(True)
        self._komunikat.setText(f"Nie zapisano wydruku. {wyjatek}")
        pokaz_blad_domenowy(self, wyjatek)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk.setEnabled(True)
        self._przycisk_dane.setEnabled(True)
        # Notatki usługi (np. o poprzednim pliku zmienionym na „.nieaktualny”).
        notatki = "".join(f" {n}" for n in getattr(wyjatek, "__notes__", ()))
        self._komunikat.setText(f"Nie zapisano. {wyjatek}{notatki}")
        self._otworz_plik.ustaw_plik(None)
        self._wydruk.clear()
        self._pokaz_wynik(False)
        pokaz_blad_domenowy(self, wyjatek)

    def _odswiez_ulgi(self) -> None:
        self._kontekst.wyslij(
            self._watek,
            _POL_ULGI_LISTA,
            polecenia.pokaz_ulgi_pit36,
            self._selektor_rok.value(),
            opis=f"Ulgi PIT-36 za {self._selektor_rok.value()}",
        )

    def _dodaj_ulge(self) -> None:
        rok = self._selektor_rok.value()
        dialog = DialogUlgaPit36(rok, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        rodzaj = dialog.rodzaj()
        if rodzaj is None:
            QMessageBox.warning(self, "Brak rodzaju", "Wybierz rodzaj ulgi.")
            return
        self._przycisk_ulga_dodaj.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_ULGA_DODAJ,
            polecenia.dodaj_ulge_pit36,
            rok,
            rodzaj,
            opis=f"Ulga PIT-36 ({rodzaj}) za {rok}",
            **dialog.wartosci(),
        )

    def _usun_ulge(self) -> None:
        wiersz = self._tabela_ulg.currentRow()
        if wiersz < 0:
            QMessageBox.warning(self, "Nic nie zaznaczono", "Zaznacz w tabeli ulgę do usunięcia.")
            return
        element = self._tabela_ulg.item(wiersz, 0)
        if element is None:
            return
        rodzaj, id_wpisu = element.data(Qt.ItemDataRole.UserRole)
        odpowiedz = QMessageBox.question(
            self,
            "Usunąć ulgę?",
            "Usunięcie wpisu zmieni wyliczenie zeznania PIT-36 i załącznika PIT/O. Usunąć?",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._przycisk_ulga_usun.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_ULGA_USUN,
            polecenia.usun_ulge_pit36,
            self._selektor_rok.value(),
            rodzaj,
            id_wpisu,
            opis=f"Usunięcie ulgi PIT-36 ({rodzaj})",
        )

    def _wynik_ulg(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        rok = self._selektor_rok.value()
        if id_polecenia == _POL_ULGI_LISTA:
            self._pokaz_ulgi(wynik)  # type: ignore[arg-type]
            return
        self._przycisk_ulga_dodaj.setEnabled(True)
        self._przycisk_ulga_usun.setEnabled(True)
        if id_polecenia == _POL_ULGA_DODAJ:
            self._komunikat_ulg.setText(f"Zapisano ulgę za {rok}.")
        else:
            self._komunikat_ulg.setText(f"Usunięto wpis ulgi za {rok}.")
        self._uniewaznij_wynik(f"Zmieniono ulgi za {rok}: wydruk i plik XML są nieaktualne, zapisz plik od nowa.")
        self._odswiez_ulgi()

    def _pokaz_ulgi(self, ulgi: UlgiZeznania) -> None:
        wiersze = _wiersze_ulg(ulgi)
        self._tabela_ulg.setRowCount(len(wiersze))
        for indeks, (rodzaj, id_wpisu, opis) in enumerate(wiersze):
            nazwa = QTableWidgetItem(_NAZWY_RODZAJOW_ULGI[rodzaj])
            nazwa.setData(Qt.ItemDataRole.UserRole, (rodzaj, id_wpisu))
            self._tabela_ulg.setItem(indeks, 0, nazwa)
            self._tabela_ulg.setItem(indeks, 1, QTableWidgetItem("brak" if id_wpisu is None else str(id_wpisu)))
            self._tabela_ulg.setItem(indeks, 2, QTableWidgetItem(opis))
        rok = self._selektor_rok.value()
        if wiersze:
            self._komunikat_ulg.setText(f"Wpisanych ulg za {rok}: {len(wiersze)}.")
        else:
            self._komunikat_ulg.setText(f"Brak wpisanych ulg za {rok}. Brak wpisu oznacza brak ulgi.")

    def _blad_ulg(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_ulga_dodaj.setEnabled(True)
        self._przycisk_ulga_usun.setEnabled(True)
        prefiks = {
            _POL_ULGI_LISTA: "Nie wczytano ulg.",
            _POL_ULGA_DODAJ: "Nie zapisano ulgi.",
            _POL_ULGA_USUN: "Nie usunięto ulgi.",
        }[str(id_polecenia)]
        self._komunikat_ulg.setText(f"{prefiks} {wyjatek}")
        pokaz_blad_domenowy(self, wyjatek)
