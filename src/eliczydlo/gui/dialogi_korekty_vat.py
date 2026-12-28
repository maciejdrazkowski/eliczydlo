"""Panel „Korekty odliczenia VAT” na ekranie VAT i JPK: pojazd (art. 86a), zmiana prawa do
odliczenia środka trwałego (art. 91 ust. 7a) i ulga na złe długi (art. 89a).

Panel nic nie liczy i nie decyduje: wysyła napisy z formularza do adaptera
`klienci.polecenia`, czyli tej samej funkcji, którą wołają CLI `korekty-vat` i strona.
Odmowę przepisu (brak podstawy 100 %, zła data, nabywca nieczynny) pokazuje zdanie z usługi.
"""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import rejestr_regul
from eliczydlo.rejestr_vat.model import OPISY_PODSTAW_CZESCIOWEGO
from eliczydlo.uslugi.korekty_vat import ZDANIE_BRAKU_TERMINOW_VAT26, TerminVat26, zdanie_terminu_vat26

_MIEJSCE = "korekty_vat"
_POL_POJAZD = "pojazd"
_POL_ZMIANA = "zmiana"
_POL_ODDANIE = "oddanie"
_POL_ULGA = "ulga"
_POL_PROPORCJA = "proporcja"
_POL_HARMONOGRAM = "harmonogram"
_POL_TERMINY = "terminy"
_POL_VAT26 = "vat26"
_POL_ZRODLO = "zrodlo"
_POL_ZRODLO_LISTA = "zrodlo_lista"
_POL_DANE = "dane_srodka"
_POL_MK = "mk"
_POL_MK_LISTA = "mk_lista"
_POL_DANE_NABYCIE = "dane_srodka_nabycia"


def _udzialy(dzis: date) -> tuple[tuple[int, str], ...]:
    """Udział odliczenia z pojazdu: 50 % z rejestru na dzień (art. 86a), a 100 % to pełne odliczenie."""
    procent = rejestr_regul.procent_tekst(rejestr_regul.VAT_UDZIAL_POJAZDU_MIESZANEGO, dzis)
    return ((int(procent), f"{procent} % VAT"), (100, "100 % VAT"))


_PRAWA = (
    ("pelne", "Pełne (czynności opodatkowane)"),
    ("czesciowe", "Częściowe (proporcja)"),
    ("brak", "Brak (czynności zwolnione albo niepodlegające)"),
)


class PanelKorektVat(QGroupBox):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent: QWidget | None = None) -> None:
        super().__init__("Korekty odliczenia VAT", parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, lambda _entity_id: None)

        # --- pojazd (art. 86a) ---
        self._pojazd_faktura = QLineEdit()
        self._pojazd_faktura.setObjectName("korekty_pojazd_faktura")
        self._pojazd_faktura.setPlaceholderText("numer faktury zakupu")
        self._pojazd_numer = QLineEdit()
        self._pojazd_numer.setObjectName("korekty_pojazd_numer")
        self._pojazd_numer.setPlaceholderText("numer rejestracyjny")
        self._pojazd_numer.setToolTip("Numer rejestracyjny albo VIN pojazdu.")
        self._pojazd_udzial = QComboBox()
        self._pojazd_udzial.setObjectName("korekty_pojazd_udzial")
        for wartosc, napis in _udzialy(date.today()):
            self._pojazd_udzial.addItem(napis, wartosc)
        # Pusta pozycja zamiast domyślnego rodzaju: program nie zgaduje, czy wiersz to nabycie czy wydatek.
        self._pojazd_rodzaj = QComboBox()
        self._pojazd_rodzaj.setObjectName("korekty_pojazd_rodzaj")
        for rodzaj, napis in (
            ("", "rodzaj wiersza: wybierz"),
            ("nabycie", "nabycie pojazdu (zmiana wykorzystania daje korektę art. 90b)"),
            ("wydatek", "wydatek na pojazd, np. paliwo (bez korekty)"),
        ):
            self._pojazd_rodzaj.addItem(napis, rodzaj)
        self._pojazd_przebieg = QCheckBox("ewidencja przebiegu (wyłączne użycie)")
        self._pojazd_przebieg.setObjectName("korekty_pojazd_przebieg")
        self._pojazd_przewoz = QCheckBox("przewóz co najmniej 10 osób")
        self._pojazd_przewoz.setObjectName("korekty_pojazd_przewoz")
        self._pojazd_konstrukcja = QCheckBox("konstrukcja wyklucza użycie prywatne (ust. 9, z zaświadczeniem ust. 10)")
        self._pojazd_konstrukcja.setObjectName("korekty_pojazd_konstrukcja")
        self._pojazd_odprzedaz = QCheckBox("wyłącznie do odprzedaży albo najmu, dzierżawy, leasingu (ust. 5 pkt 1)")
        self._pojazd_odprzedaz.setObjectName("korekty_pojazd_odprzedaz")
        self._pojazd_srodek = QCheckBox("środek trwały")
        self._pojazd_srodek.setObjectName("korekty_pojazd_srodek")
        self._pojazd_szacunek = QLineEdit()
        self._pojazd_szacunek.setObjectName("korekty_pojazd_szacunek")
        self._pojazd_szacunek.setPlaceholderText("np. 0,8 albo 80%; tylko gdy program nie zna proporcji")
        self._pojazd_szacunek.setToolTip(
            "np. 0,8 albo 80%; tylko gdy program nie zna proporcji (bez obrotu roku poprzedniego albo przy np I obok zwolnionej)"
        )
        self._przycisk_pojazd = QPushButton("Zapisz pojazd")
        self._przycisk_pojazd.setObjectName("korekty_pojazd_zapisz")

        # --- zmiana przeznaczenia (art. 91 ust. 7a) ---
        self._zmiana_faktura = QLineEdit()
        self._zmiana_faktura.setObjectName("korekty_zmiana_faktura")
        self._zmiana_faktura.setPlaceholderText("numer faktury zakupu")
        self._zmiana_od = QLineEdit()
        self._zmiana_od.setObjectName("korekty_zmiana_od")
        self._zmiana_od.setPlaceholderText("RRRR-MM-DD")
        self._zmiana_prawo = QComboBox()
        self._zmiana_prawo.setObjectName("korekty_zmiana_prawo")
        for prawo, napis in _PRAWA:
            self._zmiana_prawo.addItem(napis, prawo)
        self._zmiana_podstawa = QComboBox()
        self._zmiana_podstawa.setObjectName("korekty_zmiana_podstawa")
        self._zmiana_podstawa.addItem("podstawa pełnego (pojazd)", "")
        for podstawa, napis in (
            ("ewidencja", "ewidencja przebiegu"),
            ("konstrukcja", "konstrukcja wykluczająca użytek prywatny"),
            ("przewoz10", "przewóz co najmniej 10 osób"),
            ("odprzedaz", "odprzedaż lub najem bez ewidencji"),
        ):
            self._zmiana_podstawa.addItem(napis, podstawa)
        self._zmiana_proporcja = QLineEdit()
        self._zmiana_proporcja.setObjectName("korekty_zmiana_proporcja")
        self._zmiana_proporcja.setPlaceholderText("np. 80 %")
        self._zmiana_proporcja.setToolTip("Tylko przy częściowym odliczeniu, np. 80 %.")
        self._zmiana_rok = QLineEdit()
        self._zmiana_rok.setObjectName("korekty_zmiana_rok_oddania")
        self._zmiana_rok.setPlaceholderText("RRRR, tylko gdy środka nie ma w ewidencji")
        self._zmiana_miesiac = QLineEdit()
        self._zmiana_miesiac.setObjectName("korekty_zmiana_miesiac_oddania")
        prog_korygowania = rejestr_regul.liczba_tekst(rejestr_regul.VAT_PROG_KORYGOWANIA_SRODKA, date.today())
        self._zmiana_miesiac.setPlaceholderText(f"MM, tylko do {prog_korygowania} zł bez ewidencji")
        self._zmiana_vat26 = QLineEdit()
        self._zmiana_vat26.setObjectName("korekty_zmiana_data_vat26")
        self._zmiana_vat26.setPlaceholderText("RRRR-MM-DD")
        self._zmiana_vat26.setToolTip("Tylko pojazd na pełne z ewidencją.")
        self._zmiana_nieruchomosc = QComboBox()
        self._zmiana_nieruchomosc.setObjectName("korekty_zmiana_nieruchomosc")
        self._zmiana_nieruchomosc.addItem("wybierz", "")
        dzis = date.today()
        lata_nieruchomosci = rejestr_regul.liczba_tekst(rejestr_regul.VAT_LATA_KOREKTY_NIERUCHOMOSCI, dzis)
        lata_srodka = rejestr_regul.liczba_tekst(rejestr_regul.VAT_LATA_KOREKTY_SRODKA, dzis)
        self._zmiana_nieruchomosc.addItem(f"tak, {lata_nieruchomosci} lat", "tak")
        self._zmiana_nieruchomosc.addItem(f"nie, {lata_srodka} lat", "nie")
        self._przycisk_zmiana = QPushButton("Zapisz zmianę przeznaczenia")
        self._przycisk_zmiana.setObjectName("korekty_zmiana_zapisz")
        self._przycisk_oddanie = QPushButton("Wyrównaj oddanie do ewidencji")
        self._przycisk_oddanie.setObjectName("korekty_oddanie_popraw")

        # --- źródło proporcji zakupu częściowego (art. 90 ust. 4 i 8; zakupy sprzed migracji 0407) ---
        self._zrodlo_faktura = QLineEdit()
        self._zrodlo_faktura.setObjectName("korekty_zrodlo_faktura")
        self._zrodlo_faktura.setPlaceholderText("numer faktury zakupu z listy")
        self._zrodlo_podstawa = QComboBox()
        self._zrodlo_podstawa.setObjectName("korekty_zrodlo_podstawa")
        self._zrodlo_podstawa.addItem("źródło: wybierz", "")
        for podstawa, napis in OPISY_PODSTAW_CZESCIOWEGO.items():
            self._zrodlo_podstawa.addItem(napis, podstawa)
        self._przycisk_zrodlo = QPushButton("Uzupełnij źródło")
        self._przycisk_zrodlo.setObjectName("korekty_zrodlo_zapisz")
        self._przycisk_zrodlo_lista = QPushButton("Pokaż zakupy bez źródła")
        self._przycisk_zrodlo_lista.setObjectName("korekty_zrodlo_pokaz")

        # --- MK zakupu od dostawcy na metodzie kasowej (P_16 = 1 w XML), wiersz sprzed poprawki bez DokumentZakupu ---
        self._mk_faktura = QLineEdit()
        self._mk_faktura.setObjectName("korekty_mk_faktura")
        self._mk_faktura.setPlaceholderText("numer faktury zakupu z listy")
        self._przycisk_mk = QPushButton("Uzupełnij MK")
        self._przycisk_mk.setObjectName("korekty_mk_zapisz")
        self._przycisk_mk_lista = QPushButton("Pokaż zakupy bez MK")
        self._przycisk_mk_lista.setObjectName("korekty_mk_pokaz")

        # --- dane środka do korekty z proporcji (art. 91 ust. 1-3): ewidencja nie niesie rodzaju, więc wpisuje go człowiek ---
        self._dane_faktura = QLineEdit()
        self._dane_faktura.setObjectName("korekty_dane_faktura")
        self._dane_faktura.setPlaceholderText("numer faktury zakupu")
        self._dane_rok = QLineEdit()
        self._dane_rok.setObjectName("korekty_dane_rok_oddania")
        self._dane_rok.setPlaceholderText("RRRR, tylko gdy środka nie ma w ewidencji")
        self._dane_miesiac = QLineEdit()
        self._dane_miesiac.setObjectName("korekty_dane_miesiac_oddania")
        self._dane_miesiac.setPlaceholderText("MM, tylko przy wartości do progu bez ewidencji")
        self._dane_nieruchomosc = QComboBox()
        self._dane_nieruchomosc.setObjectName("korekty_dane_nieruchomosc")
        self._dane_nieruchomosc.addItem("wybierz", "")
        self._dane_nieruchomosc.addItem(
            f"tak, {rejestr_regul.liczba_tekst(rejestr_regul.VAT_LATA_KOREKTY_NIERUCHOMOSCI, date.today())} lat", "tak"
        )
        self._dane_nieruchomosc.addItem(
            f"nie, {rejestr_regul.liczba_tekst(rejestr_regul.VAT_LATA_KOREKTY_SRODKA, date.today())} lat", "nie"
        )
        self._przycisk_dane = QPushButton("Zapisz dane środka")
        self._przycisk_dane.setObjectName("korekty_dane_zapisz")
        self._dane_nabycie = QLineEdit()
        self._dane_nabycie.setObjectName("korekty_dane_nabycie")
        self._dane_nabycie.setPlaceholderText("id nabycia WNT albo importu z rejestru VAT")
        self._przycisk_dane_nabycie = QPushButton("Zapisz dane środka z nabycia")
        self._przycisk_dane_nabycie.setObjectName("korekty_dane_nabycie_zapisz")

        # --- ulga na złe długi (art. 89a) ---
        self._ulga_faktura = QLineEdit()
        self._ulga_faktura.setObjectName("korekty_ulga_faktura")
        self._ulga_faktura.setPlaceholderText("numer faktury sprzedaży")
        self._przycisk_ulga = QPushButton("Zastosuj ulgę na złe długi")
        self._przycisk_ulga.setObjectName("korekty_ulga_zapisz")

        # --- odczyt: proporcja art. 90 za rok i harmonogram K_44 zmiany przeznaczenia ---
        self._rok_proporcji = QSpinBox()
        self._rok_proporcji.setObjectName("korekty_proporcja_rok")
        self._rok_proporcji.setRange(2000, 2100)
        self._rok_proporcji.setValue(date.today().year)
        self._przycisk_proporcja = QPushButton("Pokaż proporcję art. 90")
        self._przycisk_proporcja.setObjectName("korekty_proporcja_pokaz")
        self._harmonogram_faktura = QLineEdit()
        self._harmonogram_faktura.setObjectName("korekty_harmonogram_faktura")
        self._harmonogram_faktura.setPlaceholderText("numer faktury zakupu")
        self._przycisk_harmonogram = QPushButton("Pokaż harmonogram K_44")
        self._przycisk_harmonogram.setObjectName("korekty_harmonogram_pokaz")
        self._przycisk_terminy = QPushButton("Pokaż terminy VAT-26 pojazdów")
        self._przycisk_terminy.setObjectName("korekty_terminy_pokaz")
        self._vat26_numer = QLineEdit()
        self._vat26_numer.setObjectName("korekty_vat26_numer")
        self._vat26_numer.setPlaceholderText("numer rejestracyjny albo VIN")
        self._vat26_data = QLineEdit()
        self._vat26_data.setObjectName("korekty_vat26_data")
        self._vat26_data.setPlaceholderText("RRRR-MM-DD")
        self._przycisk_vat26 = QPushButton("Odnotuj złożenie VAT-26")
        self._vat26_wyslane: tuple[str, str] = ("", "")
        self._przycisk_vat26.setObjectName("korekty_vat26_odnotuj")

        self._wynik = QLabel()
        self._wynik.setObjectName("korekty_wynik")
        self._wynik.setWordWrap(True)

        # Każdy wiersz mieści się w szerokości ekranu VAT i JPK (stos 928 px przy oknie 1180 px).
        # Minimum wiersza to suma jego widżetów, a lista rozwijana liczy się z najdłuższym napisem,
        # więc wiersz z dwiema takimi listami albo z listą i polami nie mieści się w stosie. Dlatego
        # każda długa lista ma własny wiersz. Cechy pojazdu idą pionowo: pole wyboru nie zawija tekstu,
        # więc w jednym rzędzie minimum to suma długich napisów (ok. 1640 px) zamiast najdłuższego z nich.
        uklad_pojazd = QHBoxLayout()
        uklad_pojazd.addWidget(QLabel("Pojazd, faktura zakupu:"))
        uklad_pojazd.addWidget(self._pojazd_faktura)
        uklad_pojazd.addWidget(self._pojazd_numer)
        uklad_pojazd.addWidget(self._pojazd_udzial)
        uklad_pojazd.addWidget(self._przycisk_pojazd)

        uklad_pojazd_rodzaj = QHBoxLayout()
        uklad_pojazd_rodzaj.addWidget(QLabel("Rodzaj wiersza pojazdu:"))
        uklad_pojazd_rodzaj.addWidget(self._pojazd_rodzaj)

        uklad_pojazd_cechy = QVBoxLayout()
        uklad_pojazd_cechy.addWidget(self._pojazd_przebieg)
        uklad_pojazd_cechy.addWidget(self._pojazd_przewoz)
        uklad_pojazd_cechy.addWidget(self._pojazd_konstrukcja)
        uklad_pojazd_cechy.addWidget(self._pojazd_odprzedaz)
        uklad_pojazd_cechy.addWidget(self._pojazd_srodek)

        uklad_zmiana = QHBoxLayout()
        uklad_zmiana.addWidget(QLabel("Zmiana przeznaczenia, faktura:"))
        uklad_zmiana.addWidget(self._zmiana_faktura)
        uklad_zmiana.addWidget(QLabel("od:"))
        uklad_zmiana.addWidget(self._zmiana_od)

        uklad_zmiana_prawo = QHBoxLayout()
        uklad_zmiana_prawo.addWidget(QLabel("Prawo do odliczenia:"))
        uklad_zmiana_prawo.addWidget(self._zmiana_prawo)

        uklad_zmiana_podstawa = QHBoxLayout()
        uklad_zmiana_podstawa.addWidget(QLabel("Podstawa pełnego odliczenia:"))
        uklad_zmiana_podstawa.addWidget(self._zmiana_podstawa)

        uklad_zmiana_srodek = QHBoxLayout()
        uklad_zmiana_srodek.addWidget(QLabel("Rok oddania (bez ewidencji):"))
        uklad_zmiana_srodek.addWidget(self._zmiana_rok)
        uklad_zmiana_srodek.addWidget(QLabel("Nieruchomość (okres korekty):"))
        uklad_zmiana_srodek.addWidget(self._zmiana_nieruchomosc)

        uklad_zmiana_miesiac = QHBoxLayout()
        uklad_zmiana_miesiac.addWidget(QLabel(f"Miesiąc oddania (do {prog_korygowania} zł, bez ewidencji):"))
        uklad_zmiana_miesiac.addWidget(self._zmiana_miesiac)
        uklad_zmiana_miesiac.addStretch()

        uklad_zmiana_vat26 = QHBoxLayout()
        uklad_zmiana_vat26.addWidget(QLabel("Data złożenia VAT-26 (pojazd na pełne z ewidencją):"))
        uklad_zmiana_vat26.addWidget(self._zmiana_vat26)
        uklad_zmiana_vat26.addStretch()

        uklad_zmiana_proporcja = QHBoxLayout()
        uklad_zmiana_proporcja.addWidget(QLabel("Proporcja (tylko przy częściowym):"))
        uklad_zmiana_proporcja.addWidget(self._zmiana_proporcja)
        # Przyciski w osobnym wierszu: w jednym wierszu z polem zabierały mu prawie całą szerokość,
        # a podpowiedź „np. 80 %” przestawała się mieścić (test_gui_nawigacja_przewijanie, okno 1180 px).
        uklad_zmiana_przyciski = QHBoxLayout()
        uklad_zmiana_przyciski.addWidget(self._przycisk_zmiana)
        uklad_zmiana_przyciski.addWidget(self._przycisk_oddanie)
        uklad_zmiana_przyciski.addStretch()

        uklad_ulga = QHBoxLayout()
        uklad_ulga.addWidget(QLabel("Ulga na złe długi, faktura sprzedaży:"))
        uklad_ulga.addWidget(self._ulga_faktura)
        uklad_ulga.addWidget(self._przycisk_ulga)

        uklad_proporcja = QHBoxLayout()
        uklad_proporcja.addWidget(QLabel("Proporcja, rok:"))
        uklad_proporcja.addWidget(self._rok_proporcji)
        uklad_proporcja.addWidget(self._przycisk_proporcja)

        uklad_harmonogram = QHBoxLayout()
        uklad_harmonogram.addWidget(QLabel("Harmonogram K_44, faktura zakupu:"))
        uklad_harmonogram.addWidget(self._harmonogram_faktura)
        uklad_harmonogram.addWidget(self._przycisk_harmonogram)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_pojazd)
        uklad.addLayout(uklad_pojazd_rodzaj)
        uklad_pojazd_szacunek = QHBoxLayout()
        uklad_pojazd_szacunek.addWidget(QLabel("Szacunek proporcji (art. 90 ust. 8):"))
        uklad_pojazd_szacunek.addWidget(self._pojazd_szacunek)
        uklad.addLayout(uklad_pojazd_szacunek)
        uklad.addLayout(uklad_pojazd_cechy)
        uklad.addLayout(uklad_zmiana)
        uklad.addLayout(uklad_zmiana_prawo)
        uklad.addLayout(uklad_zmiana_podstawa)
        uklad.addLayout(uklad_zmiana_srodek)
        uklad.addLayout(uklad_zmiana_miesiac)
        uklad.addLayout(uklad_zmiana_vat26)
        uklad.addLayout(uklad_zmiana_proporcja)
        uklad.addLayout(uklad_zmiana_przyciski)
        uklad.addLayout(uklad_ulga)
        uklad.addLayout(uklad_proporcja)
        uklad.addLayout(uklad_harmonogram)
        uklad_zrodlo_faktura = QHBoxLayout()
        uklad_zrodlo_faktura.addWidget(QLabel("Zakup bez źródła, faktura:"))
        uklad_zrodlo_faktura.addWidget(self._zrodlo_faktura)
        uklad_zrodlo_faktura.addWidget(self._przycisk_zrodlo)
        uklad.addLayout(uklad_zrodlo_faktura)
        uklad_zrodlo_podstawa = QHBoxLayout()
        uklad_zrodlo_podstawa.addWidget(QLabel("Źródło proporcji:"))
        uklad_zrodlo_podstawa.addWidget(self._zrodlo_podstawa)
        uklad.addLayout(uklad_zrodlo_podstawa)
        uklad_zrodlo_lista = QHBoxLayout()
        uklad_zrodlo_lista.addWidget(self._przycisk_zrodlo_lista)
        uklad.addLayout(uklad_zrodlo_lista)
        uklad_mk_faktura = QHBoxLayout()
        uklad_mk_faktura.addWidget(QLabel("Zakup bez MK, faktura:"))
        uklad_mk_faktura.addWidget(self._mk_faktura)
        uklad_mk_faktura.addWidget(self._przycisk_mk)
        uklad.addLayout(uklad_mk_faktura)
        uklad_mk_lista = QHBoxLayout()
        uklad_mk_lista.addWidget(self._przycisk_mk_lista)
        uklad.addLayout(uklad_mk_lista)
        uklad_dane_faktura = QHBoxLayout()
        uklad_dane_faktura.addWidget(QLabel("Dane środka, faktura zakupu:"))
        uklad_dane_faktura.addWidget(self._dane_faktura)
        uklad_dane_faktura.addWidget(self._przycisk_dane)
        uklad.addLayout(uklad_dane_faktura)
        uklad_dane_rodzaj = QHBoxLayout()
        uklad_dane_rodzaj.addWidget(QLabel("Rok oddania:"))
        uklad_dane_rodzaj.addWidget(self._dane_rok)
        uklad_dane_rodzaj.addWidget(QLabel("Miesiąc:"))
        uklad_dane_rodzaj.addWidget(self._dane_miesiac)
        uklad_dane_rodzaj.addWidget(QLabel("Nieruchomość:"))
        uklad_dane_rodzaj.addWidget(self._dane_nieruchomosc)
        uklad.addLayout(uklad_dane_rodzaj)
        uklad_dane_nabycie = QHBoxLayout()
        uklad_dane_nabycie.addWidget(QLabel("Dane środka z nabycia (WNT albo import), id nabycia:"))
        uklad_dane_nabycie.addWidget(self._dane_nabycie)
        uklad_dane_nabycie.addWidget(self._przycisk_dane_nabycie)
        uklad.addLayout(uklad_dane_nabycie)
        uklad_terminy = QHBoxLayout()
        uklad_terminy.addWidget(self._przycisk_terminy)
        uklad_terminy.addStretch()
        uklad.addLayout(uklad_terminy)
        uklad_vat26 = QHBoxLayout()
        uklad_vat26.addWidget(QLabel("Złożona informacja VAT-26 (pojazd, data):"))
        uklad_vat26.addWidget(self._vat26_numer)
        uklad_vat26.addWidget(self._vat26_data)
        uklad_vat26.addWidget(self._przycisk_vat26)
        uklad_vat26.addStretch()
        uklad.addLayout(uklad_vat26)
        uklad.addWidget(self._wynik)

        self._przycisk_pojazd.clicked.connect(self._zapisz_pojazd)
        self._przycisk_zmiana.clicked.connect(self._zapisz_zmiane)
        self._przycisk_oddanie.clicked.connect(self._popraw_oddanie)
        self._przycisk_ulga.clicked.connect(self._zastosuj_ulge)
        self._przycisk_proporcja.clicked.connect(self._pokaz_proporcje)
        self._przycisk_harmonogram.clicked.connect(self._pokaz_harmonogram)
        self._przycisk_terminy.clicked.connect(self._pokaz_terminy)
        self._przycisk_vat26.clicked.connect(self._odnotuj_vat26)
        self._przycisk_zrodlo.clicked.connect(self._zapisz_zrodlo)
        self._przycisk_zrodlo_lista.clicked.connect(self._pokaz_zrodla)
        self._przycisk_mk.clicked.connect(self._zapisz_mk)
        self._przycisk_mk_lista.clicked.connect(self._pokaz_mk)
        self._przycisk_dane.clicked.connect(self._zapisz_dane_srodka)
        self._przycisk_dane_nabycie.clicked.connect(self._zapisz_dane_srodka_nabycia)
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        for pole in (
            _POL_POJAZD, _POL_ZMIANA, _POL_ODDANIE, _POL_ULGA, _POL_PROPORCJA, _POL_HARMONOGRAM, _POL_TERMINY,
            _POL_ZRODLO, _POL_ZRODLO_LISTA, _POL_DANE, _POL_DANE_NABYCIE, _POL_MK, _POL_MK_LISTA, _POL_VAT26,
        ):
            self._watek.router_bledow.zarejestruj(self._id(pole), self._blad)

    # --- wysyłka: każdy przycisk wola adapter `klienci.polecenia` ---

    def _zapisz_pojazd(self) -> None:
        faktura = self._wskazanie(self._pojazd_faktura.text(), "Numer faktury zakupu")
        if faktura is None:
            return
        self._przycisk_pojazd.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_POJAZD),
            polecenia.wpisz_pojazd_vat,
            faktura_zakupu_id=faktura,
            numer_pojazdu=self._pojazd_numer.text(),
            udzial_procent=int(self._pojazd_udzial.currentData()),
            rodzaj_wiersza=str(self._pojazd_rodzaj.currentData() or ""),
            ewidencja_przebiegu=self._pojazd_przebieg.isChecked(),
            przewoz_10_osob=self._pojazd_przewoz.isChecked(),
            konstrukcja_wyklucza_prywatne=self._pojazd_konstrukcja.isChecked(),
            odprzedaz_najem_bez_ewidencji=self._pojazd_odprzedaz.isChecked(),
            proporcja_szacunkowa_tekst=self._pojazd_szacunek.text(),
            srodek_trwaly=self._pojazd_srodek.isChecked(),
            opis="Zapis pojazdu z korektą odliczenia VAT",
        )

    def _zapisz_zrodlo(self) -> None:
        faktura = self._wskazanie(self._zrodlo_faktura.text(), "Numer faktury zakupu")
        if faktura is None:
            return
        self._przycisk_zrodlo.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_ZRODLO),
            polecenia.uzupelnij_zrodlo_proporcji_vat,
            faktura_zakupu_id=faktura,
            podstawa=str(self._zrodlo_podstawa.currentData() or ""),
            opis="Źródło proporcji zakupu częściowego",
        )

    def _zapisz_dane_srodka(self) -> None:
        faktura = self._wskazanie(self._dane_faktura.text(), "Numer faktury zakupu")
        if faktura is None:
            return
        self._przycisk_dane.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_DANE),
            polecenia.zapisz_dane_srodka_vat,
            faktura_zakupu_id=faktura,
            rok_oddania_tekst=self._dane_rok.text(),
            miesiac_oddania_tekst=self._dane_miesiac.text(),
            nieruchomosc_tekst=str(self._dane_nieruchomosc.currentData() or ""),
            opis="Dane środka do korekty z proporcji",
        )

    def _zapisz_dane_srodka_nabycia(self) -> None:
        if not self._dane_nabycie.text().strip():
            self._wynik.setText("Dane środka z nabycia: podaj id wiersza WNT albo importu towarów z rejestru VAT.")
            return
        self._przycisk_dane_nabycie.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_DANE_NABYCIE),
            polecenia.zapisz_dane_srodka_nabycia_vat,
            nabycie_id=self._dane_nabycie.text(),
            rok_oddania_tekst=self._dane_rok.text(),
            miesiac_oddania_tekst=self._dane_miesiac.text(),
            nieruchomosc_tekst=str(self._dane_nieruchomosc.currentData() or ""),
            opis="Dane środka z nabycia do korekty z proporcji",
        )

    def _zapisz_mk(self) -> None:
        faktura = self._wskazanie(self._mk_faktura.text(), "Numer faktury zakupu")
        if faktura is None:
            return
        self._przycisk_mk.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_MK),
            polecenia.uzupelnij_mk_zakupu_vat,
            faktura_zakupu_id=faktura,
            opis="MK zakupu od dostawcy na metodzie kasowej",
        )

    def _pokaz_mk(self) -> None:
        self._przycisk_mk_lista.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_MK_LISTA),
            polecenia.zdania_zakupow_bez_mk_vat,
            opis="Zakupy od dostawców na metodzie kasowej bez MK",
        )

    def _pokaz_zrodla(self) -> None:
        self._przycisk_zrodlo_lista.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_ZRODLO_LISTA),
            polecenia.zdania_zakupow_bez_zrodla_vat,
            opis="Zakupy bez źródła proporcji",
        )

    def _zapisz_zmiane(self) -> None:
        faktura = self._wskazanie(self._zmiana_faktura.text(), "Numer faktury zakupu")
        if faktura is None:
            return
        self._przycisk_zmiana.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_ZMIANA),
            polecenia.zmiana_przeznaczenia_vat,
            faktura_zakupu_id=faktura,
            data_zmiany_tekst=self._zmiana_od.text(),
            prawo_do_odliczenia=str(self._zmiana_prawo.currentData()),
            proporcja_tekst=self._zmiana_proporcja.text(),
            rok_oddania_tekst=self._zmiana_rok.text(),
            miesiac_oddania_tekst=self._zmiana_miesiac.text(),
            nieruchomosc_tekst=str(self._zmiana_nieruchomosc.currentData() or ""),
            podstawa_pelnego_tekst=str(self._zmiana_podstawa.currentData() or ""),
            data_vat26_tekst=self._zmiana_vat26.text(),
            opis="Zmiana prawa do odliczenia środka trwałego",
        )

    def _popraw_oddanie(self) -> None:
        faktura = self._wskazanie(self._zmiana_faktura.text(), "Numer faktury zakupu")
        if faktura is None:
            return
        self._przycisk_oddanie.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_ODDANIE),
            polecenia.popraw_oddanie_korekty_vat,
            faktura_zakupu_id=faktura,
            rok_oddania_tekst=self._zmiana_rok.text(),
            miesiac_oddania_tekst=self._zmiana_miesiac.text(),
            opis="Wyrównanie oddania korekty do ewidencji",
        )

    def _zastosuj_ulge(self) -> None:
        faktura = self._wskazanie(self._ulga_faktura.text(), "Numer faktury sprzedaży")
        if faktura is None:
            return
        self._przycisk_ulga.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_ULGA),
            polecenia.zastosuj_ulge_zle_dlugi_vat,
            faktura_sprzedazy_id=faktura,
            opis="Ulga na złe długi (art. 89a)",
        )

    def _pokaz_proporcje(self) -> None:
        self._przycisk_proporcja.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_PROPORCJA),
            polecenia.zdania_proporcji_vat,
            self._rok_proporcji.value(),
            opis="Proporcja art. 90 za rok",
        )

    def _pokaz_terminy(self) -> None:
        # Terminy VAT-26 wpisanych pojazdów: odczyt, ta sama usługa co CLI `korekty-vat vat26` i strona.
        self._przycisk_terminy.setEnabled(False)
        self._kontekst.wyslij(self._watek, self._id(_POL_TERMINY), polecenia.terminy_vat26_pojazdow)

    def _odnotuj_vat26(self) -> None:
        # Data złożenia VAT-26 o pojeździe: zapis, ta sama usługa co CLI `korekty-vat odnotuj-vat26` i strona.
        self._przycisk_vat26.setEnabled(False)
        self._vat26_wyslane = (self._vat26_numer.text().strip(), self._vat26_data.text().strip())
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_VAT26),
            polecenia.odnotuj_vat26_pojazdu,
            numer_pojazdu=self._vat26_numer.text(),
            data_zlozenia_tekst=self._vat26_data.text(),
            opis="Odnotowanie złożenia VAT-26 pojazdu",
        )

    def _pokaz_harmonogram(self) -> None:
        faktura = self._wskazanie(self._harmonogram_faktura.text(), "Numer faktury zakupu")
        if faktura is None:
            return
        self._przycisk_harmonogram.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_HARMONOGRAM),
            polecenia.zdania_harmonogramu_vat,
            faktura,
            opis="Harmonogram K_44 zmiany przeznaczenia",
        )

    def _wskazanie(self, tekst: str, pole: str) -> str | None:
        if tekst.strip():
            return tekst.strip()
        self._wynik.setText(f"{pole}: podaj numer z faktury.")
        return None

    # --- wynik i błąd wracają z wątku bazy przez router ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        pole = self._pole(id_polecenia)
        if pole is None or not self._kontekst.przyjmij(id_polecenia):
            return
        self._odblokuj(pole)
        if pole == _POL_POJAZD:
            self._wynik.setText(f"Pojazd zapisany. {wynik}")
        elif pole == _POL_ZRODLO:
            self._wynik.setText(str(wynik))
        elif pole == _POL_MK:
            self._wynik.setText(str(wynik))
        elif pole == _POL_DANE:
            self._wynik.setText(
                f"Dane środka zapisane. Korekta z proporcji wejdzie do K_44 w pierwszym okresie roku po roku, za który się liczy. {wynik}".rstrip()
            )
        elif pole == _POL_DANE_NABYCIE:
            self._wynik.setText(
                f"Dane środka z nabycia zapisane. Korekta z proporcji wejdzie do K_44 w pierwszym okresie roku po roku, za który się liczy. {wynik}".rstrip()
            )
        elif pole == _POL_ZMIANA:
            assert isinstance(wynik, tuple)
            zmiana_id, zdanie_jpk = wynik
            self._wynik.setText(
                f"Zmiana przeznaczenia zapisana (id {zmiana_id}). Korekta idzie do K_44 w JPK. {zdanie_jpk}".rstrip()
            )
        elif pole == _POL_ODDANIE:
            self._wynik.setText("Oddanie korekty wyrównane do ewidencji. Zapisz teraz środek, jeśli jeszcze nie jest w ewidencji.")
        elif pole in (_POL_PROPORCJA, _POL_HARMONOGRAM, _POL_ZRODLO_LISTA, _POL_MK_LISTA):
            assert isinstance(wynik, tuple)
            self._wynik.setText("\n".join(str(zdanie) for zdanie in wynik))
        elif pole == _POL_VAT26:
            # Potwierdzenie z numerem i datą z formularza, tak jak w CLI i na stronie. Zdanie o skutku spóźnienia
            # dopisuje się tylko, gdy usługa je zwróciła; przy złożeniu w terminie zdania nie ma.
            numer, data = self._vat26_wyslane
            potwierdzenie = f"Odnotowano złożenie VAT-26 za pojazd {numer} z {data}."
            self._wynik.setText(f"{potwierdzenie} {wynik}".rstrip())
        elif pole == _POL_TERMINY:
            assert isinstance(wynik, tuple)
            terminy: tuple[TerminVat26, ...] = wynik
            self._wynik.setText(
                "\n".join(zdanie_terminu_vat26(termin) for termin in terminy)
                or ZDANIE_BRAKU_TERMINOW_VAT26
            )
        else:
            assert isinstance(wynik, tuple)
            okres, zdanie_jpk = wynik
            self._wynik.setText(
                f"Ulga zastosowana. Korekta podatku należnego wejdzie do JPK za {okres}. {zdanie_jpk}".rstrip()
            )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        pole = self._pole(id_polecenia)
        if pole is None or not self._kontekst.przyjmij(id_polecenia):
            return
        self._odblokuj(pole)
        self._wynik.setText(f"Odmowa: {wyjatek}")

    def _odblokuj(self, pole: str) -> None:
        if pole == _POL_POJAZD:
            self._przycisk_pojazd.setEnabled(True)
        elif pole == _POL_ZMIANA:
            self._przycisk_zmiana.setEnabled(True)
        elif pole == _POL_ODDANIE:
            self._przycisk_oddanie.setEnabled(True)
        elif pole == _POL_PROPORCJA:
            self._przycisk_proporcja.setEnabled(True)
        elif pole == _POL_HARMONOGRAM:
            self._przycisk_harmonogram.setEnabled(True)
        elif pole == _POL_TERMINY:
            self._przycisk_terminy.setEnabled(True)
        elif pole == _POL_VAT26:
            self._przycisk_vat26.setEnabled(True)
        elif pole == _POL_DANE:
            self._przycisk_dane.setEnabled(True)
        elif pole == _POL_DANE_NABYCIE:
            self._przycisk_dane_nabycie.setEnabled(True)
        elif pole == _POL_ZRODLO:
            self._przycisk_zrodlo.setEnabled(True)
        elif pole == _POL_ZRODLO_LISTA:
            self._przycisk_zrodlo_lista.setEnabled(True)
        elif pole == _POL_MK:
            self._przycisk_mk.setEnabled(True)
        elif pole == _POL_MK_LISTA:
            self._przycisk_mk_lista.setEnabled(True)
        else:
            self._przycisk_ulga.setEnabled(True)

    def _id(self, pole: str) -> tuple[str, str]:
        """Identyfikator zlecenia tego panelu; router przyjmuje jednego właściciela na `id`."""
        return (_MIEJSCE, pole)

    def _pole(self, id_polecenia: object) -> str | None:
        """Pole zlecenia tego panelu albo None, gdy zlecenie jest z innego miejsca."""
        if isinstance(id_polecenia, tuple) and len(id_polecenia) == 2 and id_polecenia[0] == _MIEJSCE:
            return str(id_polecenia[1])
        return None
