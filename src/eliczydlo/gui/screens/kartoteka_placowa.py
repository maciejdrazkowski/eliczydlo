"""Ekran „Kartoteki > Osoby i umowy" — kartoteka płacowa płatnika.

Osoby zgłaszane przez płatnika (pracownik, zleceniobiorca, członek zarządu),
ich umowy i stopa wypadkowa płatnika. Ekran niczego nie liczy: lista, dodanie
umowy, zakończenie i dodanie stopy idą przez `gui.polecenia` do
`uslugi/place.py`. Odmowy usługi (kod niezgodny z rodzajem, nakładanie się
umów, powołanie w jednoosobowej działalności, zły PESEL) wracają jako błąd
domenowy z komunikatem, bez zgadywania.

Tor OBA: płatnikiem bywa jednoosobowa działalność i spółka. Odmowę powołania
dla JDG daje usługa, więc okno nie filtruje rodzajów umów po formie prawnej.

PESEL: w formularzu tylko do wysłania; w tabeli wyłącznie zamaskowany.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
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
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import (
    Karta,
    KafelekLiczby,
    NakladkaZajetosci,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.place import StopaWypadkowa, UmowaPlacowa

_POL_UMOWY = "kartoteka_placowa_umowy"
_POL_STOPY = "kartoteka_placowa_stopy"
_POL_DODAJ_UMOWE = "kartoteka_placowa_dodaj_umowe"
_POL_ZAKONCZ_UMOWE = "kartoteka_placowa_zakoncz_umowe"
_POL_DODAJ_STOPE = "kartoteka_placowa_dodaj_stope"

_KOLUMNY_UMOW = (
    "Osoba",
    "PESEL",
    "Rodzaj",
    "Od",
    "Do",
    "Kod tytułu",
    "Zakres składek",
    "KUP",
    "PIT-2",
    "PPK",
)
_KOLUMNY_STOP = ("Od", "Do", "Stopa", "Źródło")

#: Wartość pozycji „— wybierz —". Każde pole formularza musi mieć jawny wybór,
#: a nie domyślną wartość, której program by zgadywał.
_WYBIERZ = "__wybierz__"

_RODZAJE: tuple[tuple[str, str], ...] = (
    ("umowa_o_prace", "Umowa o pracę"),
    ("umowa_zlecenia", "Umowa zlecenia"),
    ("powolanie", "Powołanie (członek zarządu)"),
)
_ODPLATNOSC: tuple[tuple[str, str], ...] = (("tak", "Tak, wypłacana"), ("nie", "Nie, nieodpłatna"))
_KODY: tuple[tuple[str, str], ...] = (
    ("011000", "011000 — umowa o pracę"),
    ("041100", "041100 — umowa zlecenia"),
    ("225000", "225000 — powołanie z wynagrodzeniem"),
    ("", "brak — powołanie nieodpłatne"),
)
_KUP: tuple[tuple[str, str], ...] = (
    ("podstawowe", "Podstawowe"),
    ("podwyzszone", "Podwyższone"),
    ("procent20", "20% (zlecenie)"),
    ("brak", "Brak"),
)
_PIT2: tuple[tuple[str, str], ...] = (("tak", "Tak"), ("nie", "Nie"))
_PPK: tuple[tuple[str, str], ...] = (
    ("nie_uczestniczy", "Nie uczestniczy"),
    ("uczestniczy", "Uczestniczy"),
)


def _owin(uklad: QHBoxLayout) -> QWidget:
    """Owija poziomy pasek kontrolek w `QWidget`, żeby dało się go dodać
    do `Karta.dodaj` — patrz `screens/rachunki_bankowe._owin`, ten sam powód."""
    pojemnik = QWidget()
    pojemnik.setLayout(uklad)
    return pojemnik


def _combo(wartosci: tuple[tuple[str, str], ...]) -> QComboBox:
    combo = QComboBox()
    combo.addItem("— wybierz —", userData=_WYBIERZ)
    for wartosc, etykieta in wartosci:
        combo.addItem(etykieta, userData=wartosc)
    return combo


def _wybrane(combo: QComboBox) -> str | None:
    wartosc = combo.currentData()
    return None if wartosc == _WYBIERZ else wartosc


def _etykieta(wartosci: tuple[tuple[str, str], ...], klucz: str) -> str:
    return dict(wartosci).get(klucz, klucz)


class _DodajUmoweDialog(QDialog):
    """„+ Dodaj umowę…" — osoba i jej umowa w jednej czynności, te same pola co
    CLI `place umowa dodaj`. Walidacja tutaj to tylko obecność wyboru; kod
    tytułu, PESEL, nakładanie i odmowy rodzaju sprawdza usługa."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dodaj umowę płacową")

        self._imie = QLineEdit()
        self._nazwisko = QLineEdit()
        self._pesel = QLineEdit()
        self._pesel.setPlaceholderText("11 cyfr — po zapisie na ekranie zamaskowany")
        self._od = QLineEdit()
        self._od.setPlaceholderText("RRRR-MM-DD")
        self._do = QLineEdit()
        self._do.setPlaceholderText("RRRR-MM-DD — puste, gdy umowa trwa")
        self._rodzaj = _combo(_RODZAJE)
        self._odplatnosc = _combo(_ODPLATNOSC)
        self._kod = _combo(_KODY)
        self._kup = _combo(_KUP)
        self._pit2 = _combo(_PIT2)
        self._ppk = _combo(_PPK)
        self._chorobowe = QCheckBox("Dobrowolne chorobowe (tylko umowa zlecenia)")

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Imię:", self._imie)
        uklad_formularza.addRow("Nazwisko:", self._nazwisko)
        uklad_formularza.addRow("PESEL:", self._pesel)
        uklad_formularza.addRow("Rodzaj umowy:", self._rodzaj)
        uklad_formularza.addRow("Odpłatność:", self._odplatnosc)
        uklad_formularza.addRow("Kod tytułu:", self._kod)
        uklad_formularza.addRow("Obowiązuje od:", self._od)
        uklad_formularza.addRow("Obowiązuje do:", self._do)
        uklad_formularza.addRow("KUP:", self._kup)
        uklad_formularza.addRow("PIT-2:", self._pit2)
        uklad_formularza.addRow("PPK:", self._ppk)
        uklad_formularza.addRow("", self._chorobowe)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        brakujace: list[str] = []
        if not self._imie.text().strip():
            brakujace.append("imię")
        if not self._nazwisko.text().strip():
            brakujace.append("nazwisko")
        if not self._pesel.text().strip():
            brakujace.append("PESEL")
        if not self._od.text().strip():
            brakujace.append("data początku")
        for etykieta, combo in (
            ("rodzaj umowy", self._rodzaj),
            ("odpłatność", self._odplatnosc),
            ("kod tytułu", self._kod),
            ("KUP", self._kup),
            ("PIT-2", self._pit2),
            ("PPK", self._ppk),
        ):
            if _wybrane(combo) is None:
                brakujace.append(etykieta)
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def dane(self) -> dict[str, object]:
        return {
            "imie": self._imie.text().strip(),
            "nazwisko": self._nazwisko.text().strip(),
            "pesel": self._pesel.text(),
            "rodzaj": _wybrane(self._rodzaj),
            "obowiazuje_od_tekst": self._od.text().strip(),
            "obowiazuje_do_tekst": self._do.text().strip() or None,
            "wynagradzany": _wybrane(self._odplatnosc) == "tak",
            # Pusty kod to świadome „brak" (nieodpłatne powołanie); usługa
            # odrzuca kod, który nie pasuje do rodzaju.
            "kod_tytulu": _wybrane(self._kod),
            "kup": _wybrane(self._kup),
            "pit2": _wybrane(self._pit2) == "tak",
            "ppk": _wybrane(self._ppk),
            "dobrowolne_chorobowe": self._chorobowe.isChecked(),
        }


class _ZakonczUmoweDialog(QDialog):
    """Jedna data: ostatni dzień umowy. Historia i składki z okresu zostają."""

    def __init__(self, osoba: str, od: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zakończ umowę")
        etykieta_info = QLabel(
            f"Umowa {osoba} obowiązuje od {od}. Podaj ostatni dzień umowy; "
            "wpis zostaje w kartotece z historią, a składki z okresu nie zmieniają się."
        )
        etykieta_info.setWordWrap(True)
        self._do = QLineEdit()
        self._do.setPlaceholderText("RRRR-MM-DD")

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Obowiązuje do:", self._do)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(etykieta_info)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._do.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj datę końca umowy.")
            return
        self.accept()

    def data(self) -> str:
        return self._do.text().strip()


class _DodajStopeDialog(QDialog):
    """„+ Dodaj stopę wypadkową…" — stopa bez źródła nie trafia do programu,
    więc źródło jest obowiązkowe (pilnuje też usługa)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dodaj stopę wypadkową")
        self._od = QLineEdit()
        self._od.setPlaceholderText("RRRR-MM-DD")
        self._do = QLineEdit()
        self._do.setPlaceholderText("RRRR-MM-DD — puste, gdy obowiązuje dalej")
        self._stopa = QLineEdit()
        self._stopa.setPlaceholderText("np. 1,67")
        self._podstawa = QLineEdit()
        self._podstawa.setPlaceholderText("informacja ZUS albo przepis")

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Obowiązuje od:", self._od)
        uklad_formularza.addRow("Obowiązuje do:", self._do)
        uklad_formularza.addRow("Stopa (%):", self._stopa)
        uklad_formularza.addRow("Źródło stopy:", self._podstawa)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        brakujace: list[str] = []
        if not self._od.text().strip():
            brakujace.append("data początku")
        if not self._stopa.text().strip():
            brakujace.append("stopa")
        if not self._podstawa.text().strip():
            brakujace.append("źródło stopy")
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def dane(self) -> dict[str, object]:
        return {
            "obowiazuje_od_tekst": self._od.text().strip(),
            "obowiazuje_do_tekst": self._do.text().strip() or None,
            "stopa_tekst": self._stopa.text().strip(),
            "podstawa": self._podstawa.text().strip(),
        }


class EkranKartotekaPlacowa(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._umowy: tuple[UmowaPlacowa, ...] = ()
        self._stopy: tuple[StopaWypadkowa, ...] = ()
        #: Odczyty, na które ekran jeszcze czeka. Zasłona znika dopiero, gdy
        #: przyjdą OBA (umowy i stopy), a nie pierwszy z nich.
        self._oczekiwane: set[str] = set()

        self._naglowek = naglowek_ekranu("Kartoteki — Osoby i umowy")

        # zasłona zajętości — rodzic `self`, wzorzec `rachunki_bankowe.py`.
        self._zaslona = NakladkaZajetosci(self)

        self._kafelek_umow = KafelekLiczby("Umów w kartotece", "kartoteki", styl.AKCENT)
        self._kafelek_otwarte = KafelekLiczby("Umów otwartych", "sukces", styl.SUKCES)
        self._kafelek_stopy = KafelekLiczby(
            "Stóp wypadkowych", "oczekuje", styl.TEKST_DRUGORZEDNY
        )

        self._tabela_umow = QTableWidget(0, len(_KOLUMNY_UMOW))
        self._tabela_umow.setHorizontalHeaderLabels(_KOLUMNY_UMOW)
        zastosuj_wyglad_tabeli(self._tabela_umow)
        self._tabela_umow.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_umow.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self._tabela_umow.selectionModel().selectionChanged.connect(self._selekcja_zmieniona)

        self._tabela_stop = QTableWidget(0, len(_KOLUMNY_STOP))
        self._tabela_stop.setHorizontalHeaderLabels(_KOLUMNY_STOP)
        zastosuj_wyglad_tabeli(self._tabela_stop)
        self._tabela_stop.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.Stretch
        )

        self._werdykt_umow = QLabel()
        self._werdykt_umow.setWordWrap(True)
        self._werdykt_stop = QLabel()
        self._werdykt_stop.setWordWrap(True)

        self._przycisk_dodaj_umowe = QPushButton("+ Dodaj umowę…")
        self._przycisk_dodaj_umowe.setProperty("rola", "glowny")
        self._przycisk_dodaj_umowe.clicked.connect(self._dodaj_umowe)
        self._przycisk_zakoncz = QPushButton("Zakończ umowę…")
        self._przycisk_zakoncz.setEnabled(False)
        self._przycisk_zakoncz.clicked.connect(self._zakoncz_umowe)
        self._przycisk_dodaj_stope = QPushButton("+ Dodaj stopę wypadkową…")
        self._przycisk_dodaj_stope.clicked.connect(self._dodaj_stope)

        pasek_umow = QHBoxLayout()
        pasek_umow.addWidget(self._przycisk_dodaj_umowe)
        pasek_umow.addWidget(self._przycisk_zakoncz)
        pasek_umow.addStretch()

        pasek_stop = QHBoxLayout()
        pasek_stop.addWidget(self._przycisk_dodaj_stope)
        pasek_stop.addStretch()

        kafelki = QHBoxLayout()
        kafelki.setSpacing(styl.ODSTEP_M)
        for kafelek in (self._kafelek_umow, self._kafelek_otwarte, self._kafelek_stopy):
            kafelki.addWidget(kafelek)

        karta_umow = Karta("Osoby i umowy płacowe")
        karta_umow.dodaj(_owin(pasek_umow))
        karta_umow.dodaj(self._tabela_umow)
        karta_umow.dodaj(self._werdykt_umow)

        karta_stop = Karta("Stopa wypadkowa płatnika")
        karta_stop.dodaj(_owin(pasek_stop))
        karta_stop.dodaj(self._tabela_stop)
        karta_stop.dodaj(self._werdykt_stop)

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.setSpacing(styl.ODSTEP_L)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addLayout(kafelki)
        uklad_tresci.addWidget(karta_umow)
        uklad_tresci.addWidget(karta_stop)

        # Obszar przewijania, jak w `rachunki_bankowe.py`: dwie karty z tabelami
        # razem mogą przerosnąć 1180 × 820.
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
            _POL_UMOWY,
            _POL_STOPY,
            _POL_DODAJ_UMOWE,
            _POL_ZAKONCZ_UMOWE,
            _POL_DODAJ_STOPE,
        ):
            router.zarejestruj(id_polecenia, self._blad)

        # Dopiero TERAZ, po `connect`/rejestracji routera — jak w pozostałych ekranach.
        self._pokaz()

    # --- pobieranie danych ---

    def _pokaz(self) -> None:
        self._oczekiwane = {_POL_UMOWY, _POL_STOPY}
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_UMOWY, polecenia.lista_umow_placowych)
        self._kontekst.wyslij(self._watek, _POL_STOPY, polecenia.lista_stop_wypadkowych)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        # Zlecenie w locie z opuszczonego podmiotu nie wróci tutaj (`przyjmij`
        # je odrzuci), więc zasłona zdejmowana jest jawnie, zanim ruszy ponowne
        # wczytanie. Wzorzec: `rachunki_bankowe.py::_podmiot_zmieniony`.
        self._zaslona.ukryj()
        self._oczekiwane.clear()
        self._umowy = ()
        self._stopy = ()
        self._tabela_umow.setRowCount(0)
        self._tabela_stop.setRowCount(0)
        self._werdykt_umow.setText("")
        self._werdykt_stop.setText("")
        for kafelek in (self._kafelek_umow, self._kafelek_otwarte, self._kafelek_stopy):
            kafelek.ustaw_nieznana()
        self._pokaz()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_UMOWY:
            self._pokaz_umowy(wynik)  # type: ignore[arg-type]
            self._oczekiwane.discard(_POL_UMOWY)
        elif id_polecenia == _POL_STOPY:
            self._pokaz_stopy(wynik)  # type: ignore[arg-type]
            self._oczekiwane.discard(_POL_STOPY)
        elif id_polecenia in (_POL_DODAJ_UMOWE, _POL_ZAKONCZ_UMOWE, _POL_DODAJ_STOPE):
            # Zapis przeładowuje oba odczyty; zasłona zdejmie się po nich.
            self._pokaz()
            return
        if not self._oczekiwane:
            self._ustaw_zajety(False)

    def _pokaz_umowy(self, umowy: tuple[UmowaPlacowa, ...]) -> None:
        self._umowy = umowy
        self._tabela_umow.setRowCount(len(umowy))
        for i, u in enumerate(umowy):
            kolumny = (
                f"{u.imie} {u.nazwisko}",
                u.pesel_zamaskowany,
                _etykieta(_RODZAJE, u.rodzaj),
                u.obowiazuje_od.isoformat(),
                u.obowiazuje_do.isoformat() if u.obowiazuje_do else "trwa",
                u.kod_tytulu or "—",
                ", ".join(u.zakres) or "—",
                _etykieta(_KUP, u.kup),
                "tak" if u.pit2 else "nie",
                _etykieta(_PPK, u.ppk),
            )
            for kolumna, tekst in enumerate(kolumny):
                self._tabela_umow.setItem(i, kolumna, QTableWidgetItem(tekst))
        self._kafelek_umow.ustaw(str(len(umowy)))
        self._kafelek_otwarte.ustaw(str(sum(1 for u in umowy if u.obowiazuje_do is None)))
        self._werdykt_umow.setText(
            ""
            if umowy
            else (
                "Brak umów płacowych w kartotece. Dodaj osobę przyciskiem „+ Dodaj umowę…”; "
                "PESEL trafia do bazy, a na ekranie zostaje zamaskowany."
            )
        )
        self._selekcja_zmieniona()

    def _pokaz_stopy(self, stopy: tuple[StopaWypadkowa, ...]) -> None:
        self._stopy = stopy
        self._tabela_stop.setRowCount(len(stopy))
        for i, s in enumerate(stopy):
            kolumny = (
                s.obowiazuje_od.isoformat(),
                s.obowiazuje_do.isoformat() if s.obowiazuje_do else "trwa",
                f"{s.stopa.replace('.', ',')} %",
                s.podstawa,
            )
            for kolumna, tekst in enumerate(kolumny):
                self._tabela_stop.setItem(i, kolumna, QTableWidgetItem(tekst))
        self._kafelek_stopy.ustaw(str(len(stopy)))
        self._werdykt_stop.setText(
            ""
            if stopy
            else (
                "Brak wpisanej stopy wypadkowej. Stopa bez źródła nie trafia do programu: "
                "dodaj ją z informacją ZUS albo przepisem."
            )
        )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._oczekiwane.clear()
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    # --- selekcja i stan przycisków ---

    def _zaznaczona_umowa(self) -> UmowaPlacowa | None:
        indeksy = self._tabela_umow.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._umowy[wiersz] if wiersz < len(self._umowy) else None

    def _selekcja_zmieniona(self) -> None:
        u = self._zaznaczona_umowa()
        # „Zakończ umowę…" tylko dla umowy otwartej: zakończona ma już datę
        # końca i usługa by ją odrzuciła. Bramka widoczna przed kliknięciem.
        mozna_zakonczyc = u is not None and u.obowiazuje_do is None
        self._przycisk_zakoncz.setEnabled(mozna_zakonczyc)
        if u is None or mozna_zakonczyc:
            self._przycisk_zakoncz.setToolTip("")
        else:
            self._przycisk_zakoncz.setToolTip("Ta umowa ma już datę końca.")

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_dodaj_umowe.setEnabled(not zajety)
        self._przycisk_dodaj_stope.setEnabled(not zajety)
        if zajety:
            self._przycisk_zakoncz.setEnabled(False)
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._selekcja_zmieniona()
            self._zaslona.ukryj()

    # --- akcje ---

    def _dodaj_umowe(self) -> None:
        dialog = _DodajUmoweDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        dane = dialog.dane()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ_UMOWE,
            polecenia.zapisz_umowe_placowa,
            opis=f"Dodanie umowy płacowej: {dane['imie']} {dane['nazwisko']}.",
            **dane,
        )

    def _zakoncz_umowe(self) -> None:
        u = self._zaznaczona_umowa()
        if u is None or u.obowiazuje_do is not None:
            return
        dialog = _ZakonczUmoweDialog(
            f"{u.imie} {u.nazwisko}", u.obowiazuje_od.isoformat(), parent=self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAKONCZ_UMOWE,
            polecenia.zakoncz_umowe_placowa,
            opis=f"Zakończenie umowy płacowej nr {u.id}.",
            umowa_id=u.id,
            obowiazuje_do_tekst=dialog.data(),
        )

    def _dodaj_stope(self) -> None:
        dialog = _DodajStopeDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ_STOPE,
            polecenia.zapisz_stope_wypadkowa,
            opis="Dodanie stopy wypadkowej płatnika.",
            **dialog.dane(),
        )
