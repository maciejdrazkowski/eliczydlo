"""Ekran „Kartoteki > Profile ubezpieczeniowe" nad warstwą usług
(`uslugi/podatki.py`, „Profile ubezpieczeniowe", i
`podatki/ubezpieczenie.py` pod spodem); te same zapisy ma CLI
(`podatki profil-ubezpieczonego`, `okres-ubezpieczenia`, `ulga-skladkowa`).

## Trzy osobne czynności, nie jedna rozbita na trzy

Czy `zapisz_profil_ubezpieczonego`/
`zapisz_okres_ubezpieczenia`/`zapisz_ulge_skladkowa` to trzy osobne
czynności? Odpowiedź z samego kształtu danych: `ubezpieczony` (osoba) istnieje
NIEZALEŻNIE od tego, czy ma choćby jeden `okres_ubezpieczenia` —
`zapisz_profil_ubezpieczonego` nie przyjmuje żadnych danych okresu i
zwraca `id` osoby, z którym `zapisz_okres_ubezpieczenia` woła się
OSOBNO, w osobnym kliknięciu, czasem dnie później. Podobnie okres
istnieje niezależnie od tego, czy ma ulgę — `zapisz_ulge_skladkowa`
przyjmuje `okres_ubezpieczenia_id` JUŻ ISTNIEJĄCEGO okresu. To jest
hierarchia (osoba -> okres -> ulga), nie jeden formularz — więc trzy
przyciski, trzy dialogi, trzy adaptery, nigdy jeden pod etykietą
drugiego. Dokładnie ta sama zasada, którą udowodniło testem na dwa
wiersze dla „Dodaj profil" / „Zaplanuj zmianę".

Podstawa z etatu (art. 9 ust. 1a) to kartoteka OSOBY, nie okresu: zmienia się
co rok, więc ma własną tabelę („Podstawa z etatu”) i własny dialog, a okres jej
nie niesie. Zapis przechodzi przez `zapisz_podstawe_etatu`, tak jak w CLI.

## Brak „edytuj" — świadome ograniczenie

`podatki/ubezpieczenie.py` ma WYŁĄCZNIE trzy funkcje zapisu (`zapisz_
ubezpieczonego`, `zapisz_okres`, `zapisz_ulge`) — żadna nie edytuje
istniejącego wiersza, żadna „zmien_”/„edytuj_” nie istnieje dla żadnej
z trzech encji tej kartoteki. Ten ekran nie ma przycisku
„Edytuj profil" i nie udaje edycji ponownym `zapisz_*`.

## `kod_tytulu` jest polem WOLNOTEKSTOWYM, nie listą wyboru

Inaczej niż `forma_opodatkowania`/`status_vat`/`czestotliwosc_jpk` w
ekranie 21, `kod_tytulu` NIE jest zbiorem zamkniętym — `podatki.kody_
tytulu` ma świadomie MAŁY słownik (dwa kody z opisem, reszta akceptowana
bez opisu — `opis` zwraca `None`, nigdy błąd) i `podatki.ubezpieczenie
.zapisz_okres` normalizuje DOWOLNY sześciocyfrowy zapis. Rozwijana lista
tutaj zawężałaby właściciela do dwóch kodów z rozporządzenia, które ma
kilkadziesiąt pozycji — pole tekstowe, walidacja formatu po stronie
usług (`ValueError` nienormalizowalnego zapisu przechodzi przez router
bez zmian).

`rola` (`ROLE`), `podstawa_zdrowotnej` (`PODSTAWY_ZDROWOTNEJ`),
`zakres_skladek` (`SKLADKI`, WIELOKROTNEGO wyboru — lista zaznaczalna,
nie pojedynczy `QComboBox`) i `rodzaj` ulgi (`RODZAJE_ULG`) SĄ zbiorami
zamkniętymi w `podatki/ubezpieczenie.py` — te cztery idą jako listy
wyboru, zgodnie z tym samym podziałem."""

from __future__ import annotations

import re
from datetime import date

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej
from eliczydlo.gui.dialogi_ubezpieczenie import (
    PodstawaEtatuDialog,
    TEKST_POTWIERDZENIA_KOREKTY,
    ZamknijPodstaweEtatuDialog,
)
from eliczydlo.gui.powloka import (
    Karta,
    KafelekLiczby,
    NakladkaZajetosci,
    PustyStan,
    STAN_INFORMACJA,
    STAN_NIEZNANY,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.uklady import RzadZawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.podatki import OkresUbezpieczenia, ProfilUbezpieczonego, UlgaSkladkowa, WpisHistorii

_POL_DANE = "profile_ubezpieczeniowe_dane"
_POL_DODAJ_PROFIL = "profile_ubezpieczeniowe_dodaj_profil"
_POL_DODAJ_OKRES = "profile_ubezpieczeniowe_dodaj_okres"
_POL_DODAJ_ULGE = "profile_ubezpieczeniowe_dodaj_ulge"
_POL_SKLADKA_RECZNA = "profile_ubezpieczeniowe_skladka_reczna"
_POL_ZAMKNIJ_OKRES = "profile_ubezpieczeniowe_zamknij_okres"
_POL_POPRAW_PODSTAWE = "profile_ubezpieczeniowe_popraw_podstawe_okresu"
_POL_USUN_ULGE = "profile_ubezpieczeniowe_usun_ulge"
_POL_USUN_OKRES = "profile_ubezpieczeniowe_usun_okres"
_POL_MZP = "profile_ubezpieczeniowe_podstawa_mzp"
_POL_DODAJ_PODSTAWE = "profile_ubezpieczeniowe_dodaj_podstawe_etatu"
_POL_ZAMKNIJ_PODSTAWE_ETATU = "profile_ubezpieczeniowe_zamknij_podstawe_etatu"
_POL_HISTORIA = "profile_ubezpieczeniowe_historia"
_POL_DEZAKTYWUJ_OSOBE = "profile_ubezpieczeniowe_dezaktywuj_osobe"
_POL_PRZYWROC_OSOBE = "profile_ubezpieczeniowe_przywroc_osobe"
_POL_POPRAW_OSOBE = "profile_ubezpieczeniowe_popraw_osobe"
_POL_POPRAW_PODSTAWE_ETATU = "profile_ubezpieczeniowe_popraw_podstawe_etatu"
_POL_USUN_PODSTAWE_ETATU = "profile_ubezpieczeniowe_usun_podstawe_etatu"

_KOLUMNY_OSOBY = ("Imię", "Nazwisko", "PESEL", "Rola", "Aktywny")
_KOLUMNY_OKRESY = (
    "Kod tytułu",
    "Opis",
    "Zakres składek",
    "Podstawa zdrowotnej",
    "Podstawa deklarowana",
    "Obowiązuje od",
    "Obowiązuje do",
    "Bieżący",
)
_KOLUMNY_ULGI = ("Rodzaj", "Obowiązuje od", "Obowiązuje do", "Podstawa prawna")
_KOLUMNY_PODSTAW = ("Miesiąc od", "Miesiąc do", "Kwota za miesiąc (zł)")

# Stan 3
#: dwóch tabel ZALEŻNYCH od zaznaczenia w tabeli wyżej. Ich pustka ma tu
#: DWIE różne przyczyny, a bez zdania wygląda tak samo: albo nic nie jest
#: zaznaczone (te dwa zdania), albo zaznaczone jest, tylko nie ma pod nim
#: wierszy („Ta osoba nie ma jeszcze…" / „Ten okres nie ma jeszcze…"
#: w `_wypelnij_okresy`/`_wypelnij_ulgi`).  rysuje
#: hierarchię osoba -> okres -> ulga, więc gołą ramką NIE wolno mówić
#: „sprawdzone i puste" o czymś, czego właściciel jeszcze nie wybrał.
_ZDANIE_OKRESY_BEZ_ZAZNACZENIA = (
    "Zaznacz osobę w tabeli „Ubezpieczeni”, żeby zobaczyć jej okresy "
    "ubezpieczenia."
)
_ZDANIE_ULGI_BEZ_ZAZNACZENIA = (
    "Zaznacz okres w tabeli „Okresy ubezpieczenia” wyżej, żeby zobaczyć "
    "jego ulgi i preferencje."
)
_ZDANIE_PODSTAWY_BEZ_ZAZNACZENIA = (
    "Zaznacz osobę w tabeli „Ubezpieczeni”, żeby zobaczyć jej podstawę z etatu."
)

#: Stan 3 po przełączeniu podmiotu. Ten ekran NIE jest odświeżany kaskadą
#: `okno_glowne.py::_odswiez_dane` (sprawdzone: nie ma go na tamtej
#: liście) i `_podmiot_zmieniony` niczego nie zleca — dane nowego podmiotu
#: przyjdą dopiero po kliknięciu „Pokaż". Pułapka: napisać tu „Brak
#: profili" znaczyłoby „sprawdzone i puste" o czymś, czego program nawet
#: nie próbował odczytać.
_ZDANIE_PO_ZMIANIE_PODMIOTU = (
    "Podmiot został przełączony — kliknij „Pokaż”, żeby wczytać profile "
    "ubezpieczeniowe nowego podmiotu."
)

#: Rola „pracownik" kryje każdą osobę zgłaszaną przez płatnika (pracownik,
#: zleceniobiorca, członek zarządu z powołania) — rodzaj stosunku niesie
#: `umowa_placowa.rodzaj`, nie rola (migracja 0073). Etykieta „Pracownik"
#: kłamałaby o zleceniobiorcy i nieodpłatnym zarządzie.
#: Cztery zbiory zamknięte `podatki.ubezpieczenie.{ROLE,PODSTAWY_
#: ZDROWOTNEJ,SKLADKI,RODZAJE_ULG}` — (wartość zapisywana, etykieta).
#: `kod_tytulu` CELOWO nie jest tutaj (patrz docstring modułu).
_ROLE: tuple[tuple[str, str], ...] = (
    ("wlasciciel", "Właściciel"),
    ("osoba_wspolpracujaca", "Osoba współpracująca"),
    ("pracownik", "Osoba zgłaszana przez płatnika"),
)
_PODSTAWY_ZDROWOTNEJ: tuple[tuple[str, str], ...] = (
    ("dochod", "Dochód"),
    ("przychod", "Przychód"),
    ("ryczalt", "Ryczałt"),
)
_SKLADKI: tuple[tuple[str, str], ...] = (
    ("emerytalne", "Emerytalne"),
    ("rentowe", "Rentowe"),
    ("wypadkowe", "Wypadkowe"),
    ("chorobowe", "Chorobowe"),
    ("zdrowotne", "Zdrowotne"),
)
_RODZAJE_ULG: tuple[tuple[str, str], ...] = (
    ("ulga_na_start", "Ulga na start"),
    ("preferencyjne_skladki", "Preferencyjne składki"),
    ("maly_zus_plus", "Mały ZUS Plus"),
    ("wakacje_skladkowe", "Wakacje składkowe (art. 17a)"),
)
#: Pierwsza pozycja to brak odpowiedzi i jest domyślna: bez tego formularz zapisałby „nie”
#: bez świadomego wyboru właściciela.
_ODPOWIEDZI_PRACODAWCA: tuple[tuple[str, str], ...] = (
    ("", "Nie wybrano"),
    ("nie", "Nie"),
    ("tak", "Tak"),
)


def _wypelnij_combo(combo: QComboBox, wartosci: tuple[tuple[str, str], ...]) -> None:
    for wartosc, etykieta in wartosci:
        combo.addItem(etykieta, userData=wartosc)


def _etykieta_roli(rola: str) -> str:
    for wartosc, etykieta in _ROLE:
        if wartosc == rola:
            return etykieta
    return rola


# Kafelek KPI współdzielony
#: — była tu prywatna kopia, patrz `screens/kontrahenci.py` dla tego
#: samego usunięcia i uzasadnienia.


def _owin(uklad: RzadZawijany) -> QWidget:
    """Owija poziomy pasek kontrolek w `QWidget`, żeby dało się go dodać
    do `Karta.dodaj` — patrz `screens/kontrahenci._owin`, ten sam powód."""
    pojemnik = QWidget()
    pojemnik.setLayout(uklad)
    return pojemnik


_BRAK_DATY_KONCA = "Podaj datę końca albo zaznacz „Bez daty końca (okres otwarty)”."
_BRAK_DATY_POCZATKU = "Wybierz datę początku obowiązywania."


class _DataOpcjonalnaWidget(QWidget):
    """`QDateEdit` + potwierdzenie „Bez daty końca (okres otwarty)" —
    para pól powtórzona w dwóch dialogach niżej (okres, ulga), bo oba
    mają `obowiazuje_do: date | None`. Bez wartości domyślnej: ani okres bezterminowy, ani
    jednodniowy nie powstaje bez wyboru. `wybrano()` mówi, czy człowiek zmienił datę albo zaznaczył brak końca."""

    def __init__(self, poczatkowa: QDate, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._data = QDateEdit(poczatkowa)
        self._data.setCalendarPopup(True)
        self._zmieniona = False
        self._data.dateChanged.connect(self._zapamietaj_zmiane)
        self._otwarty = QCheckBox("Bez daty końca (okres otwarty)")
        self._otwarty.toggled.connect(lambda zaznaczony: self._data.setEnabled(not zaznaczony))

        uklad = QHBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(self._data)
        uklad.addWidget(self._otwarty)

    def _zapamietaj_zmiane(self) -> None:
        self._zmieniona = True

    def wybrano(self) -> bool:
        return self._zmieniona or self._otwarty.isChecked()

    def wartosc_tekst(self) -> str | None:
        return None if self._otwarty.isChecked() else self._data.date().toString("yyyy-MM-dd")


class _ProfilUbezpieczonegoDialog(QDialog):
    """„+ Dodaj profil ubezpieczonego" — zakłada TYLKO osobę,
    bez okresu; PESEL wpisany tutaj nigdy nie wraca z powrotem do okna
    (patrz `ProfilUbezpieczonego.pesel_zamaskowany`)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dodaj profil ubezpieczonego")

        self._imie = QLineEdit()
        self._nazwisko = QLineEdit()
        self._pesel = QLineEdit()
        self._pesel.setPlaceholderText("11 cyfr")
        self._rola = QComboBox()
        _wypelnij_combo(self._rola, _ROLE)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Imię:", self._imie)
        uklad_formularza.addRow("Nazwisko:", self._nazwisko)
        uklad_formularza.addRow("PESEL:", self._pesel)
        uklad_formularza.addRow("Rola:", self._rola)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        brakujace = []
        if not self._imie.text().strip():
            brakujace.append("imię")
        if not self._nazwisko.text().strip():
            brakujace.append("nazwisko")
        if not self._pesel.text().strip():
            brakujace.append("PESEL")
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def imie(self) -> str:
        return self._imie.text().strip()

    def nazwisko(self) -> str:
        return self._nazwisko.text().strip()

    def pesel(self) -> str:
        return self._pesel.text().strip()

    def rola(self) -> str:
        return str(self._rola.currentData())


class _OkresUbezpieczeniaDialog(QDialog):
    """„+ Dodaj okres ubezpieczenia" — dla JUŻ istniejącej
    osoby (`ubezpieczony_id` przekazane z zewnątrz, nie zbierane tutaj).
    `kod_tytulu` wolnotekstowy, `zakres_skladek` lista zaznaczalna
    WIELOKROTNEGO wyboru — patrz docstring modułu."""

    def __init__(self, opis_osoby: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Dodaj okres ubezpieczenia — {opis_osoby}")

        self._kod_tytulu = QLineEdit()
        self._kod_tytulu.setPlaceholderText("np. 05 70 00")

        self._lista_skladek = QListWidget()
        self._lista_skladek.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        for wartosc, etykieta in _SKLADKI:
            pozycja = QListWidgetItem(etykieta)
            pozycja.setData(Qt.ItemDataRole.UserRole, wartosc)
            pozycja.setFlags(pozycja.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            pozycja.setCheckState(Qt.CheckState.Unchecked)
            self._lista_skladek.addItem(pozycja)

        self._podstawa_zdrowotnej = QComboBox()
        _wypelnij_combo(self._podstawa_zdrowotnej, _PODSTAWY_ZDROWOTNEJ)

        self._podstawa_deklarowana = QLineEdit()
        self._podstawa_deklarowana.setPlaceholderText("np. 5652,00; puste = bez deklaracji")

        self._obowiazuje_od = PoleDatyBezWartosciPoczatkowej()
        self._obowiazuje_do = _DataOpcjonalnaWidget(QDate.currentDate())

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Kod tytułu ubezpieczenia:", self._kod_tytulu)
        uklad_formularza.addRow("Podstawa deklarowana:", self._podstawa_deklarowana)
        uklad_formularza.addRow("Zakres składek:", self._lista_skladek)
        uklad_formularza.addRow("Podstawa składki zdrowotnej:", self._podstawa_zdrowotnej)
        uklad_formularza.addRow("Obowiązuje od:", self._obowiazuje_od)
        uklad_formularza.addRow("Obowiązuje do:", self._obowiazuje_do)


        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._obowiazuje_od.wybrano():
            QMessageBox.warning(self, "Brak danych", _BRAK_DATY_POCZATKU)
            return
        if not self._kod_tytulu.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj kod tytułu ubezpieczenia.")
            return
        if not self.zakres_skladek():
            QMessageBox.warning(
                self, "Brak danych", "Zaznacz przynajmniej jeden rodzaj składki."
            )
            return
        if not self._obowiazuje_do.wybrano():
            QMessageBox.warning(self, "Brak danych", _BRAK_DATY_KONCA)
            return
        self.accept()

    def kod_tytulu(self) -> str:
        return self._kod_tytulu.text().strip()

    def podstawa_deklarowana(self) -> str:
        """Zawartość pola bez spacji brzegowych; pusty napis znaczy
        „bez deklaracji" — kwotę zweryfikuje warstwa domenowa."""
        return self._podstawa_deklarowana.text().strip()

    def zakres_skladek(self) -> tuple[str, ...]:
        wybrane = []
        for i in range(self._lista_skladek.count()):
            pozycja = self._lista_skladek.item(i)
            if pozycja.checkState() == Qt.CheckState.Checked:
                wybrane.append(str(pozycja.data(Qt.ItemDataRole.UserRole)))
        return tuple(wybrane)

    def podstawa_zdrowotnej(self) -> str:
        return str(self._podstawa_zdrowotnej.currentData())

    def obowiazuje_od_tekst(self) -> str:
        wybrana = self._obowiazuje_od.wartosc()
        # Dialog nie zamyka się bez daty początku (`_sprobuj_zaakceptowac`), więc tu data zawsze jest.
        assert wybrana is not None
        return wybrana.isoformat()

    def obowiazuje_do_tekst(self) -> str | None:
        return self._obowiazuje_do.wartosc_tekst()


class _UlgaDialog(QDialog):
    """„+ Dodaj ulgę" — dla JUŻ istniejącego okresu
    (`okres_ubezpieczenia_id` przekazane z zewnątrz)."""

    def __init__(self, opis_okresu: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Dodaj ulgę składkową — {opis_okresu}")

        self._rodzaj = QComboBox()
        _wypelnij_combo(self._rodzaj, _RODZAJE_ULG)
        self._byly_pracodawca = QComboBox()
        _wypelnij_combo(self._byly_pracodawca, _ODPOWIEDZI_PRACODAWCA)
        self._obowiazuje_od = PoleDatyBezWartosciPoczatkowej()
        self._obowiazuje_do = _DataOpcjonalnaWidget(QDate.currentDate())
        self._podstawa_prawna = QLineEdit()
        self._podstawa_prawna.setPlaceholderText("np. art. 18 ust. 1 ustawy — Prawo przedsiębiorców")

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Rodzaj:", self._rodzaj)
        uklad_formularza.addRow("Na rzecz byłego pracodawcy:", self._byly_pracodawca)
        uklad_formularza.addRow("Obowiązuje od:", self._obowiazuje_od)
        uklad_formularza.addRow("Obowiązuje do:", self._obowiazuje_do)
        uklad_formularza.addRow("Podstawa prawna:", self._podstawa_prawna)
        self._potwierdzenie_korekty = QCheckBox(TEKST_POTWIERDZENIA_KOREKTY)
        uklad_formularza.addRow("", self._potwierdzenie_korekty)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._obowiazuje_od.wybrano():
            QMessageBox.warning(self, "Brak danych", _BRAK_DATY_POCZATKU)
            return
        if not self._podstawa_prawna.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj podstawę prawną.")
            return
        if not self._obowiazuje_do.wybrano():
            QMessageBox.warning(self, "Brak danych", _BRAK_DATY_KONCA)
            return
        self.accept()

    def rodzaj(self) -> str:
        return str(self._rodzaj.currentData())

    def potwierdzam_korekte_dra(self) -> bool:
        return self._potwierdzenie_korekty.isChecked()

    def byly_pracodawca(self) -> bool | None:
        odpowiedz = str(self._byly_pracodawca.currentData())
        return None if not odpowiedz else odpowiedz == "tak"

    def obowiazuje_od_tekst(self) -> str:
        wybrana = self._obowiazuje_od.wartosc()
        # Dialog nie zamyka się bez daty początku (`_sprobuj_zaakceptowac`), więc tu data zawsze jest.
        assert wybrana is not None
        return wybrana.isoformat()

    def obowiazuje_do_tekst(self) -> str | None:
        return self._obowiazuje_do.wartosc_tekst()

    def podstawa_prawna(self) -> str:
        return self._podstawa_prawna.text().strip()


class _SkladkaRecznaDialog(QDialog):
    """„+ Składki za miesiąc": suma czterech składników za pierwszy niepełny
    miesiąc, który program odmawia (art. 18 ust. 9 u.s.u.s.). Walidację i
    zakres robi usługa; dialog tylko zbiera tekst."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Składki za miesiąc wpisane ręcznie")

        self._miesiac = QLineEdit()
        self._miesiac.setPlaceholderText("RRRR-MM, np. 2026-07")
        self._kwota = QLineEdit()
        self._kwota.setPlaceholderText("suma czterech składników, np. 1234,56")
        self._potwierdzenie_korekty = QCheckBox(TEKST_POTWIERDZENIA_KOREKTY)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Miesiąc:", self._miesiac)
        uklad_formularza.addRow("Suma składek (zł):", self._kwota)
        uklad_formularza.addRow("", self._potwierdzenie_korekty)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._miesiac.text().strip() or not self._kwota.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj miesiąc i sumę składek.")
            return
        self.accept()

    def miesiac(self) -> str:
        return self._miesiac.text().strip()

    def kwota(self) -> str:
        return self._kwota.text().strip()

    def potwierdzam_korekte_dra(self) -> bool:
        return self._potwierdzenie_korekty.isChecked()


class _ZamknijOkresDialog(QDialog):
    """„Zamknij okres”: ostatni dzień okresu, który trwa. Ustanie obowiązku liczy się od dnia po nim."""

    def __init__(self, opis_okresu: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zamknij okres ubezpieczenia")
        self._do = QLineEdit()
        self._do.setPlaceholderText("RRRR-MM-DD, ostatni dzień okresu")
        self._potwierdzenie_korekty = QCheckBox(TEKST_POTWIERDZENIA_KOREKTY)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Okres:", QLabel(opis_okresu))
        uklad_formularza.addRow("Ostatni dzień:", self._do)
        uklad_formularza.addRow("", self._potwierdzenie_korekty)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._do.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj ostatni dzień okresu.")
            return
        self.accept()

    def do_tekst(self) -> str:
        return self._do.text().strip()

    def potwierdzam_korekte_dra(self) -> bool:
        return self._potwierdzenie_korekty.isChecked()


class _PodstawaOkresuDialog(QDialog):
    """„Popraw podstawę okresu”: pole pokazuje obecną podstawę. Pusta podstawa usuwa deklarację, więc przy
    zadeklarowanej podstawie wymaga zaznaczenia „Usuń zadeklarowaną podstawę”; samo OK jej nie kasuje."""

    def __init__(self, opis_okresu: str, obecna_podstawa: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Popraw podstawę okresu")
        self._ma_deklaracje = bool(obecna_podstawa)
        self._podstawa = QLineEdit(obecna_podstawa)
        self._podstawa.setPlaceholderText("np. 5652,00")
        self._potwierdzenie_korekty = QCheckBox(TEKST_POTWIERDZENIA_KOREKTY)
        self._usun_deklaracje = QCheckBox("Usuń zadeklarowaną podstawę (pole puste)")
        self._usun_deklaracje.setVisible(self._ma_deklaracje)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Okres:", QLabel(opis_okresu))
        uklad_formularza.addRow("Podstawa deklarowana (zł):", self._podstawa)
        uklad_formularza.addRow("", self._usun_deklaracje)
        uklad_formularza.addRow("", self._potwierdzenie_korekty)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if self._ma_deklaracje and not self.podstawa() and not self._usun_deklaracje.isChecked():
            QMessageBox.warning(
                self,
                "Brak podstawy",
                "Okres ma zadeklarowaną podstawę. Wpisz nową kwotę albo zaznacz „Usuń zadeklarowaną podstawę”.",
            )
            return
        self.accept()

    def podstawa(self) -> str:
        return self._podstawa.text().strip()

    def potwierdzam_korekte_dra(self) -> bool:
        return self._potwierdzenie_korekty.isChecked()


class _PoprawPodstaweEtatuDialog(QDialog):
    """„Popraw podstawę z etatu”: miesiące od–do i kwota za miesiąc okna. Rozliczone miesiące, które przelicza stary
    albo nowy zakres, zmienia tylko potwierdzenie korekty DRA."""

    def __init__(self, opis_okna: str, miesiac_od: str, miesiac_do: str, kwota: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Popraw podstawę z etatu")
        self._miesiac_od = QLineEdit(miesiac_od)
        self._miesiac_od.setPlaceholderText("RRRR-MM")
        self._miesiac_do = QLineEdit(miesiac_do)
        self._miesiac_do.setPlaceholderText("RRRR-MM, ostatni miesiąc włącznie")
        self._trwa = QCheckBox("Okno trwa (bez końca)")
        self._trwa.setChecked(not miesiac_do)
        self._miesiac_do.setEnabled(not self._trwa.isChecked())
        self._trwa.toggled.connect(lambda zaznaczony: self._miesiac_do.setEnabled(not zaznaczony))
        self._kwota = QLineEdit(kwota)
        self._potwierdzenie_korekty = QCheckBox(TEKST_POTWIERDZENIA_KOREKTY)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Okno:", QLabel(opis_okna))
        uklad_formularza.addRow("Miesiąc od:", self._miesiac_od)
        uklad_formularza.addRow("Miesiąc do:", self._miesiac_do)
        uklad_formularza.addRow("", self._trwa)
        uklad_formularza.addRow("Kwota za miesiąc (zł):", self._kwota)
        uklad_formularza.addRow("", self._potwierdzenie_korekty)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._miesiac_od.text().strip() or not self._kwota.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj miesiąc początku i kwotę.")
            return
        if not self._trwa.isChecked() and not self._miesiac_do.text().strip():
            QMessageBox.warning(
                self, "Brak danych", "Podaj miesiąc końca albo zaznacz „Okno trwa (bez końca)”."
            )
            return
        self.accept()

    def miesiac_od(self) -> str:
        return self._miesiac_od.text().strip()

    def miesiac_do(self) -> str | None:
        return None if self._trwa.isChecked() else self._miesiac_do.text().strip()

    def kwota(self) -> str:
        return self._kwota.text().strip()

    def potwierdzam_korekte_dra(self) -> bool:
        return self._potwierdzenie_korekty.isChecked()


class _UsunPodstaweEtatuDialog(QDialog):
    """„Usuń podstawę z etatu”: okno wpisane przez pomyłkę. Rozliczone miesiące okna zmienia tylko potwierdzenie korekty DRA."""

    def __init__(self, opis_okna: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Usuń podstawę z etatu")
        self._potwierdzenie_korekty = QCheckBox(TEKST_POTWIERDZENIA_KOREKTY)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Okno:", QLabel(opis_okna))
        uklad_formularza.addRow("", self._potwierdzenie_korekty)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def potwierdzam_korekte_dra(self) -> bool:
        return self._potwierdzenie_korekty.isChecked()


class _PoprawOsobeDialog(QDialog):
    """„Popraw dane osoby”: literówka w imieniu albo nazwisku. PESEL i okresy zostają."""

    def __init__(self, imie: str, nazwisko: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Popraw imię i nazwisko")
        self._imie = QLineEdit(imie)
        self._nazwisko = QLineEdit(nazwisko)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Imię:", self._imie)
        uklad_formularza.addRow("Nazwisko:", self._nazwisko)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._imie.text().strip() or not self._nazwisko.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj imię i nazwisko.")
            return
        self.accept()

    def imie(self) -> str:
        return self._imie.text().strip()

    def nazwisko(self) -> str:
        return self._nazwisko.text().strip()


class _UsunUlgeDialog(QDialog):
    """„Usuń ulgę”: błędnie zapisany wpis. Rozliczone miesiące, które ulga pokrywa, zmienia tylko z potwierdzeniem korekty DRA."""

    def __init__(self, opis_ulgi: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Usuń ulgę składkową")
        self._potwierdzenie_korekty = QCheckBox(TEKST_POTWIERDZENIA_KOREKTY)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Ulga:", QLabel(opis_ulgi))
        uklad_formularza.addRow("", self._potwierdzenie_korekty)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def potwierdzam_korekte_dra(self) -> bool:
        return self._potwierdzenie_korekty.isChecked()


class _UsunOkresDialog(QDialog):
    """„Usuń okres”: okres wpisany przez pomyłkę. Okres z ulgami odmawia; rozliczone miesiące, które okres obejmuje,
    zmienia tylko z potwierdzeniem korekty DRA."""

    def __init__(self, opis_okresu: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Usuń okres ubezpieczenia")
        self._potwierdzenie_korekty = QCheckBox(TEKST_POTWIERDZENIA_KOREKTY)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Okres:", QLabel(opis_okresu))
        uklad_formularza.addRow("", self._potwierdzenie_korekty)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def potwierdzam_korekte_dra(self) -> bool:
        return self._potwierdzenie_korekty.isChecked()


class _PodstawaMzpDialog(QDialog):
    """„Podstawa Małego ZUS Plus na rok”: podstawa wyliczona wzorem art. 18c albo zatwierdzona przez właściciela."""

    def __init__(self, opis_osoby: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Podstawa Małego ZUS Plus na rok")
        self._rok = QLineEdit()
        self._rok.setPlaceholderText("RRRR, np. 2027")
        self._kwota = QLineEdit()
        self._kwota.setPlaceholderText("np. 4000,00")
        self._potwierdzenie_korekty = QCheckBox(TEKST_POTWIERDZENIA_KOREKTY)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Osoba:", QLabel(opis_osoby))
        uklad_formularza.addRow("Rok:", self._rok)
        uklad_formularza.addRow("Podstawa na rok (zł):", self._kwota)
        uklad_formularza.addRow("", self._potwierdzenie_korekty)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._rok.text().strip() or not self._kwota.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj rok i podstawę na rok.")
            return
        # Rok wchodzi do usługi jako liczba. Zapis z dopiskiem albo kropką odrzuca dialog, zanim ekran
        # zablokuje się zleceniem, i dialog zostaje otwarty z wpisanymi danymi.
        if not re.fullmatch(r"[0-9]{4}", self._rok.text().strip()):
            QMessageBox.warning(self, "Zły rok", "Rok podaj czterema cyframi, np. 2027 (bez „r.”).")
            return
        self.accept()

    def rok(self) -> int:
        return int(self._rok.text().strip())

    def kwota(self) -> str:
        return self._kwota.text().strip()

    def potwierdzam_korekte_dra(self) -> bool:
        return self._potwierdzenie_korekty.isChecked()


class EkranProfileUbezpieczeniowe(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony, na_odswiezenie_kopii=self._pokaz
        )
        self._profile: tuple[ProfilUbezpieczonego, ...] = ()
        # Zajętość dla przycisków osoby: zaznaczenie może przyjść z sygnału w trakcie zlecenia, więc stan trzyma ekran.
        self._zajety = False

        self._naglowek = naglowek_ekranu("Kartoteki — Profile ubezpieczeniowe")

        # zasłona zajętości — rodzic `self` (żyje tak
        # długo jak ekran), wzorzec `bank.py::NakladkaZajetosci`.
        self._zaslona = NakladkaZajetosci(self)

        # Kafelki KPI — cztery liczby, które ten ekran i tak już liczy z
        # `self._profile` (patrz `_odswiez_kafelki`), wyniesione nad
        # tabele.
        self._kafelek_osoby = KafelekLiczby("Ubezpieczonych", "kartoteki", styl.AKCENT)
        self._kafelek_aktywni = KafelekLiczby("Aktywnych", "sukces", styl.SUKCES)
        self._kafelek_bez_okresu = KafelekLiczby(
            "Bez okresu ubezpieczenia", "ostrzezenie", styl.OSTRZEZENIE
        )
        self._kafelek_okresy_otwarte = KafelekLiczby(
            "Okresów otwartych (wszyscy)", "oczekuje", styl.TEKST_DRUGORZEDNY
        )

        self._pole_na_dzien = QDateEdit(QDate.currentDate())
        self._pole_na_dzien.setCalendarPopup(True)
        self._przycisk_pokaz = QPushButton("Pokaż")
        self._przycisk_pokaz.clicked.connect(self._pokaz)

        pasek_na_dzien = QHBoxLayout()
        pasek_na_dzien.addWidget(QLabel("Widok na dzień:"))
        pasek_na_dzien.addWidget(self._pole_na_dzien)
        pasek_na_dzien.addWidget(self._przycisk_pokaz)
        pasek_na_dzien.addStretch()

        # ---: osoby ubezpieczone ---
        self._tabela_osoby = QTableWidget(0, len(_KOLUMNY_OSOBY))
        self._tabela_osoby.setHorizontalHeaderLabels(_KOLUMNY_OSOBY)
        zastosuj_wyglad_tabeli(self._tabela_osoby)
        self._tabela_osoby.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_osoby.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self._tabela_osoby.selectionModel().selectionChanged.connect(
            self._selekcja_osoby_zmieniona
        )
        # `_werdykt_osoby` NIE trafia już do układu (patrz `_pusty_osoby`
        # niżej) — zostaje jako WARUNEK CZEKANIA testów tego ekranu
        # (`_pokaz_i_czekaj` czeka, aż przestanie być pusta), więc jego
        # `.setText` MUSI zostać wywoływane dokładnie tam, gdzie
        # dziś, mimo że sam label nie jest już renderowany.
        self._werdykt_osoby = QLabel()
        self._werdykt_osoby.setWordWrap(True)
        # Stan pusty
        # (czy to „jeszcze nie pokazano", czy to „pokazano i nic nie ma")
        # zastępuje tabelę `_pusty_osoby`, nie zdaniem pod nią.
        self._pusty_osoby = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")
        self._stos_osoby = QStackedWidget()
        self._stos_osoby.addWidget(self._tabela_osoby)
        self._stos_osoby.addWidget(self._pusty_osoby)
        self._przycisk_dodaj_profil = QPushButton("+ Dodaj profil ubezpieczonego…")
        self._przycisk_dodaj_profil.setProperty("rola", "glowny")
        self._przycisk_dodaj_profil.clicked.connect(self._dodaj_profil)
        self._przycisk_historia = QPushButton("Pokaż pełną historię…")
        self._przycisk_historia.setEnabled(False)
        self._przycisk_historia.clicked.connect(self._pokaz_historie)
        self._przycisk_dezaktywuj = QPushButton("Dezaktywuj osobę…")
        self._przycisk_dezaktywuj.setEnabled(False)
        self._przycisk_dezaktywuj.clicked.connect(self._dezaktywuj_osobe)
        self._przycisk_popraw_osobe = QPushButton("Popraw dane…")
        self._przycisk_popraw_osobe.setEnabled(False)
        self._przycisk_popraw_osobe.clicked.connect(self._popraw_osobe)
        self._przycisk_przywroc = QPushButton("Przywróć osobę…")
        self._przycisk_przywroc.setEnabled(False)
        self._przycisk_przywroc.clicked.connect(self._przywroc_osobe)

        karta_osoby = Karta("Ubezpieczeni")
        karta_osoby.dodaj(self._stos_osoby)
        pasek_osoby = RzadZawijany()
        pasek_osoby.addWidget(self._przycisk_dodaj_profil)
        pasek_osoby.addWidget(self._przycisk_historia)
        pasek_osoby.addWidget(self._przycisk_dezaktywuj)
        pasek_osoby.addWidget(self._przycisk_przywroc)
        pasek_osoby.addWidget(self._przycisk_popraw_osobe)
        pasek_osoby.addStretch()
        karta_osoby.dodaj(_owin(pasek_osoby))

        # ---: podstawa z etatu osoby zaznaczonej wyżej (kartoteka podstaw, nie okres) ---
        self._tabela_podstawy = QTableWidget(0, len(_KOLUMNY_PODSTAW))
        self._tabela_podstawy.setHorizontalHeaderLabels(_KOLUMNY_PODSTAW)
        self._tabela_podstawy.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._tabela_podstawy.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._tabela_podstawy.itemSelectionChanged.connect(self._ustaw_stan_podstawy_etatu)
        zastosuj_wyglad_tabeli(self._tabela_podstawy)
        self._przycisk_popraw_podstawe_etatu = QPushButton("Popraw podstawę z etatu…")
        self._przycisk_popraw_podstawe_etatu.setEnabled(False)
        self._przycisk_popraw_podstawe_etatu.clicked.connect(self._popraw_podstawe_etatu)
        self._przycisk_usun_podstawe = QPushButton("Usuń podstawę z etatu…")
        self._przycisk_usun_podstawe.setEnabled(False)
        self._przycisk_usun_podstawe.clicked.connect(self._usun_podstawe_etatu)
        self._przycisk_dodaj_podstawe = QPushButton("+ Podstawa z etatu…")
        self._przycisk_dodaj_podstawe.setEnabled(False)
        self._przycisk_dodaj_podstawe.clicked.connect(self._dodaj_podstawe_etatu)
        self._przycisk_zamknij_podstawe = QPushButton("Zamknij podstawę z etatu…")
        self._przycisk_zamknij_podstawe.setEnabled(False)
        self._przycisk_zamknij_podstawe.clicked.connect(self._zamknij_podstawe_etatu)
        self._werdykt_podstawy = QLabel()
        self._werdykt_podstawy.setWordWrap(True)

        karta_podstawy = Karta("Podstawa z etatu (zaznaczonej osoby, zbieg tytułów)")
        karta_podstawy.dodaj(self._tabela_podstawy)
        karta_podstawy.dodaj(self._werdykt_podstawy)
        self._przycisk_mzp = QPushButton("+ Podstawa Małego ZUS Plus na rok…")
        self._przycisk_mzp.clicked.connect(self._zapisz_podstawe_mzp)
        pasek_podstawy = RzadZawijany()
        pasek_podstawy.addWidget(self._przycisk_mzp)
        pasek_podstawy.addWidget(self._przycisk_dodaj_podstawe)
        pasek_podstawy.addWidget(self._przycisk_zamknij_podstawe)
        pasek_podstawy.addWidget(self._przycisk_popraw_podstawe_etatu)
        pasek_podstawy.addWidget(self._przycisk_usun_podstawe)
        pasek_podstawy.addStretch()
        karta_podstawy.dodaj(_owin(pasek_podstawy))

        # ---: okresy ubezpieczenia osoby zaznaczonej wyżej ---
        self._tabela_okresy = QTableWidget(0, len(_KOLUMNY_OKRESY))
        self._tabela_okresy.setHorizontalHeaderLabels(_KOLUMNY_OKRESY)
        zastosuj_wyglad_tabeli(self._tabela_okresy)
        self._tabela_okresy.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_okresy.selectionModel().selectionChanged.connect(
            self._selekcja_okresu_zmieniona
        )
        self._przycisk_dodaj_okres = QPushButton("+ Dodaj okres ubezpieczenia…")
        self._przycisk_dodaj_okres.setEnabled(False)
        self._przycisk_dodaj_okres.clicked.connect(self._dodaj_okres)
        self._przycisk_skladka_reczna = QPushButton("+ Składki za miesiąc…")
        self._przycisk_skladka_reczna.clicked.connect(self._dodaj_skladke_reczna)
        self._werdykt_okresy = QLabel()
        self._werdykt_okresy.setWordWrap(True)

        karta_okresy = Karta("Okresy ubezpieczenia (zaznaczonej osoby)")
        karta_okresy.dodaj(self._tabela_okresy)
        karta_okresy.dodaj(self._werdykt_okresy)
        self._przycisk_zamknij_okres = QPushButton("Zamknij okres…")
        self._przycisk_zamknij_okres.clicked.connect(self._zamknij_okres)
        self._przycisk_usun_okres = QPushButton("Usuń okres…")
        self._przycisk_usun_okres.setEnabled(False)
        self._przycisk_usun_okres.clicked.connect(self._usun_okres)
        self._przycisk_popraw_podstawe = QPushButton("Popraw podstawę okresu…")
        self._przycisk_popraw_podstawe.clicked.connect(self._popraw_podstawe_okresu)
        pasek_okresy = RzadZawijany()
        pasek_okresy.addWidget(self._przycisk_zamknij_okres)
        pasek_okresy.addWidget(self._przycisk_usun_okres)
        pasek_okresy.addWidget(self._przycisk_popraw_podstawe)
        pasek_okresy.addWidget(self._przycisk_dodaj_okres)
        pasek_okresy.addWidget(self._przycisk_skladka_reczna)
        pasek_okresy.addStretch()
        karta_okresy.dodaj(_owin(pasek_okresy))

        # ---: ulgi zaznaczonego okresu ---
        self._tabela_ulgi = QTableWidget(0, len(_KOLUMNY_ULGI))
        self._tabela_ulgi.setHorizontalHeaderLabels(_KOLUMNY_ULGI)
        zastosuj_wyglad_tabeli(self._tabela_ulgi)
        # „Usuń ulgę…” zależy od zaznaczonego wiersza ulgi, a nie od samego okresu.
        self._tabela_ulgi.itemSelectionChanged.connect(self._stan_usun_ulge)
        self._przycisk_dodaj_ulge = QPushButton("+ Dodaj ulgę…")
        self._przycisk_dodaj_ulge.setEnabled(False)
        self._przycisk_dodaj_ulge.clicked.connect(self._dodaj_ulge)
        self._przycisk_usun_ulge = QPushButton("Usuń ulgę…")
        self._przycisk_usun_ulge.setEnabled(False)
        self._przycisk_usun_ulge.clicked.connect(self._usun_ulge)
        self._werdykt_ulgi = QLabel()
        self._werdykt_ulgi.setWordWrap(True)

        karta_ulgi = Karta("Ulgi i preferencje (zaznaczonego okresu)")
        karta_ulgi.dodaj(self._tabela_ulgi)
        karta_ulgi.dodaj(self._werdykt_ulgi)
        pasek_ulgi = RzadZawijany()
        pasek_ulgi.addWidget(self._przycisk_dodaj_ulge)
        pasek_ulgi.addWidget(self._przycisk_usun_ulge)
        pasek_ulgi.addStretch()
        karta_ulgi.dodaj(_owin(pasek_ulgi))

        kafelki = RzadZawijany()
        kafelki.setSpacing(styl.ODSTEP_M)
        for kafelek in (
            self._kafelek_osoby,
            self._kafelek_aktywni,
            self._kafelek_bez_okresu,
            self._kafelek_okresy_otwarte,
        ):
            kafelki.addWidget(kafelek)

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.setSpacing(styl.ODSTEP_L)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addLayout(kafelki)
        uklad_tresci.addLayout(pasek_na_dzien)
        uklad_tresci.addWidget(karta_osoby)
        uklad_tresci.addWidget(karta_podstawy)
        uklad_tresci.addWidget(karta_okresy)
        uklad_tresci.addWidget(karta_ulgi)

        # Obszar przewijania — patrz `screens/kontrahenci.py`, ten sam
        # powód: trzy karty ze swoimi tabelami razem przerastają
        # `1180 × 820`.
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
            _POL_DANE,
            _POL_DODAJ_PROFIL,
            _POL_DODAJ_OKRES,
            _POL_DODAJ_ULGE,
            _POL_SKLADKA_RECZNA,
            _POL_DODAJ_PODSTAWE,
            _POL_ZAMKNIJ_OKRES,
            _POL_POPRAW_PODSTAWE,
            _POL_MZP,
            _POL_USUN_ULGE,
            _POL_USUN_OKRES,
            _POL_DEZAKTYWUJ_OSOBE,
            _POL_PRZYWROC_OSOBE,
            _POL_POPRAW_OSOBE,
            _POL_POPRAW_PODSTAWE_ETATU,
            _POL_USUN_PODSTAWE_ETATU,
            _POL_ZAMKNIJ_PODSTAWE_ETATU,
            _POL_HISTORIA,
        ):
            router.zarejestruj(id_polecenia, self._blad)

        # Dopiero TERAZ, po `connect`/rejestracji routera — patrz.
        self._pokaz()

    # --- pobieranie danych ---

    def _pokaz(self) -> None:
        na_dzien = date.fromisoformat(self._pole_na_dzien.date().toString("yyyy-MM-dd"))
        self._ustaw_zajety(True)
        # Stan 1 (Ładowanie) zostaje tu NIENAZWANY i to jest świadome:
        # pilnuje go `_ustaw_zajety` (wyłączone przyciski i pole daty), a
        # zdania „Wczytywanie profili…" tu nie ma.
        # Odnotowane, żeby następny czytelnik nie wziął braku tego zdania
        # za przeoczenie: `_werdykt_osoby` jest dziś WARUNKIEM CZEKANIA
        # testów tego ekranu (`_pokaz_i_czekaj` czeka, aż przestanie być
        # pusta), więc dopisanie zdania przy ZLECANIU wymaga najpierw
        # przepisania tamtego warunku na sygnał wątku.
        self._kontekst.wyslij(
            self._watek,
            _POL_DANE,
            polecenia.pobierz_dane_profili_ubezpieczeniowych,
            na_dzien=na_dzien,
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści trzy tabele NATYCHMIAST i pisze w
        każdej zdanie mówiące, CZEGO brakuje — nie zostawia trzech gołych
        ramek. Trzy różne zdania, bo
        trzy różne przyczyny pustki: górna tabela czeka na kliknięcie
        „Pokaż" (ten ekran nie jest w kaskadzie `_odswiez_dane`), dwie
        niższe czekają na zaznaczenie w tabeli wyżej.

        metoda woła `_ustaw_stan_
        przyciskow` niżej, NIE `_ustaw_zajety(False)` — zlecenie w
        locie z opuszczonego podmiotu (np. klik „Pokaż” tuż przed
        przełączeniem) nigdy nie wróci na ten ekran (`_kontekst.przyjmij`
        odrzuci je jako zaległe), więc bez jawnego `ukryj` tutaj
        zasłona zostałaby stanem NA STAŁE. Wzorzec: `bank.py::
        _podmiot_zmieniony`."""
        self._zaslona.ukryj()
        self._profile = ()
        self._tabela_osoby.setRowCount(0)
        self._tabela_okresy.setRowCount(0)
        self._tabela_ulgi.setRowCount(0)
        self._tabela_podstawy.setRowCount(0)
        self._werdykt_podstawy.setText(_ZDANIE_PODSTAWY_BEZ_ZAZNACZENIA)
        self._werdykt_osoby.setText(_ZDANIE_PO_ZMIANIE_PODMIOTU)
        self._pusty_osoby.ustaw(
            STAN_INFORMACJA, "pusty-dokumenty", naglowek=_ZDANIE_PO_ZMIANIE_PODMIOTU
        )
        self._stos_osoby.setCurrentWidget(self._pusty_osoby)
        self._werdykt_okresy.setText(_ZDANIE_OKRESY_BEZ_ZAZNACZENIA)
        self._werdykt_ulgi.setText(_ZDANIE_ULGI_BEZ_ZAZNACZENIA)
        for kafelek in (
            self._kafelek_osoby,
            self._kafelek_aktywni,
            self._kafelek_bez_okresu,
            self._kafelek_okresy_otwarte,
        ):
            kafelek.ustaw_nieznana()
        self._ustaw_stan_przyciskow()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_DANE:
            self._ustaw_zajety(False)
            self._pokaz_dane(wynik)  # type: ignore[arg-type]
        elif id_polecenia in (
            _POL_ZAMKNIJ_OKRES,
            _POL_POPRAW_PODSTAWE,
            _POL_MZP,
            _POL_USUN_ULGE,
            _POL_USUN_OKRES,
            _POL_DEZAKTYWUJ_OSOBE,
            _POL_PRZYWROC_OSOBE,
            _POL_POPRAW_OSOBE,
            _POL_POPRAW_PODSTAWE_ETATU,
            _POL_USUN_PODSTAWE_ETATU,
            _POL_ZAMKNIJ_PODSTAWE_ETATU,
            _POL_DODAJ_ULGE,
            _POL_DODAJ_PODSTAWE,
        ):
            # Wynik to komunikat z usługi: przy zmianie z korektą DRA wymienia miesiące do korekty.
            self._ustaw_zajety(False)
            self._pokaz()
            QMessageBox.information(self, "Zapisano", str(wynik))
        elif id_polecenia in (
            _POL_DODAJ_PROFIL,
            _POL_DODAJ_OKRES,
            _POL_SKLADKA_RECZNA,
        ):
            self._ustaw_zajety(False)
            self._pokaz()
        elif id_polecenia == _POL_HISTORIA:
            self._ustaw_zajety(False)
            self._pokaz_historie_wynik(wynik)  # type: ignore[arg-type]

    def _pokaz_dane(self, profile: tuple[ProfilUbezpieczonego, ...]) -> None:
        # Zaznaczenie zapamiętane PRZED przebudową — po `id`, nie po
        # indeksie wiersza (`lista_ubezpieczonych` sortuje po nazwisku,
        # nowa osoba może wsunąć się w środek). Bez tego „Dodaj okres…"/
        # „Dodaj ulgę…” gubiłyby zaznaczenie po każdym własnym
        # odświeżeniu — właściciel musiałby ponownie klikać osobę i
        # okres PO KAŻDYM dodaniu kolejnego okresu/ulgi tej samej osobie.
        _osoba_przed = self._zaznaczona_osoba()
        _okres_przed = self._zaznaczony_okres()
        zaznaczona_osoba_id = _osoba_przed.id if _osoba_przed is not None else None
        zaznaczony_okres_id = _okres_przed.id if _okres_przed is not None else None

        self._profile = profile
        self._tabela_osoby.setRowCount(len(profile))
        for wiersz, osoba in enumerate(profile):
            self._tabela_osoby.setItem(wiersz, 0, QTableWidgetItem(osoba.imie))
            self._tabela_osoby.setItem(wiersz, 1, QTableWidgetItem(osoba.nazwisko))
            self._tabela_osoby.setItem(wiersz, 2, QTableWidgetItem(osoba.pesel_zamaskowany))
            self._tabela_osoby.setItem(wiersz, 3, QTableWidgetItem(_etykieta_roli(osoba.rola)))
            self._tabela_osoby.setItem(
                wiersz, 4, QTableWidgetItem("Tak" if osoba.aktywny else "Nie")
            )

        if not profile:
            _tekst_pusty = (
                "Brak profili ubezpieczeniowych. Program nie zna kodu tytułu "
                "ubezpieczenia ani okresu podlegania i odmówi wyliczenia "
                "składki, dopóki nie dodasz profilu."
            )
            # Zdanie musi trafić do `_werdykt_osoby` (warunek czekania
            # testów, patrz komentarz przy jego konstrukcji) I do
            # `_pusty_osoby` (co realnie widzi właściciel).
            self._werdykt_osoby.setText(_tekst_pusty)
            self._pusty_osoby.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                naglowek="Brak profili ubezpieczeniowych",
                opis=(
                    "Program nie zna kodu tytułu ubezpieczenia ani okresu "
                    "podlegania i odmówi wyliczenia składki, dopóki nie "
                    "dodasz profilu."
                ),
            )
            self._stos_osoby.setCurrentWidget(self._pusty_osoby)
        else:
            self._werdykt_osoby.setText("")
            self._stos_osoby.setCurrentWidget(self._tabela_osoby)

        self._odswiez_kafelki(profile)

        # Zaznaczenie odtwarzane WPROST, nie przez sygnał `selectionChanged`
        # — `QTableWidget.selectRow` na wierszu, który już był zaznaczony
        # (typowy przypadek: „Dodaj okres…”/„Dodaj ulgę…” dla TEJ SAMEJ
        # osoby, gdzie indeks 0 zostaje indeksem 0), nie emituje sygnału,
        # bo Qt pomija emisję, gdy nowe zaznaczenie jest identyczne ze
        # starym. Poleganie na samym sygnale zostawiłoby `_tabela_okresy`/
        # `_tabela_ulgi` z DANYMI SPRZED odświeżenia mimo poprawnego
        # `self._profile` — mutacja, która by to złapała: przywrócenie
        # samego `selectRow` bez jawnego wywołania niżej zostawiłoby
        # dane sprzed odświeżenia, mimo poprawnego zapisu w bazie.
        wiersz_osoby = None
        if zaznaczona_osoba_id is not None:
            for wiersz, osoba in enumerate(profile):
                if osoba.id == zaznaczona_osoba_id:
                    wiersz_osoby = wiersz
                    break

        if wiersz_osoby is not None:
            self._tabela_osoby.blockSignals(True)
            self._tabela_osoby.selectRow(wiersz_osoby)
            self._tabela_osoby.blockSignals(False)
            self._przycisk_historia.setEnabled(True)
            self._wypelnij_okresy(profile[wiersz_osoby], zaznacz_okres_id=zaznaczony_okres_id)
        else:
            self._tabela_osoby.clearSelection()
            self._przycisk_historia.setEnabled(False)
            self._wypelnij_okresy(None)
        self._ustaw_przyciski_osoby()

    def _odswiez_kafelki(self, profile: tuple[ProfilUbezpieczonego, ...]) -> None:
        aktywni = sum(1 for o in profile if o.aktywny)
        bez_okresu = sum(1 for o in profile if not o.okresy)
        okresy_otwarte = sum(
            1 for o in profile for okres in o.okresy if okres.obowiazuje_do is None
        )
        self._kafelek_osoby.ustaw(str(len(profile)))
        self._kafelek_aktywni.ustaw(str(aktywni))
        self._kafelek_bez_okresu.ustaw(str(bez_okresu))
        self._kafelek_okresy_otwarte.ustaw(str(okresy_otwarte))

    def _pokaz_historie_wynik(self, historia: tuple[WpisHistorii, ...]) -> None:
        if not historia:
            QMessageBox.information(
                self, "Historia profilu", "Brak wpisów historii dla tej osoby."
            )
            return
        tresc = []
        for wpis in historia:
            linia = f"{wpis.ts}  {wpis.operacja}"
            if wpis.dane_po:
                linia += f"\n    {wpis.dane_po}"
            tresc.append(linia)
        QMessageBox.information(self, "Historia profilu", "\n\n".join(tresc))

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) pokazywałby okno komunikatu opisujące podmiot,
        # który nie jest już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    # --- selekcja i stan przycisków ---

    def _zaznaczona_osoba(self) -> ProfilUbezpieczonego | None:
        indeksy = self._tabela_osoby.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._profile[wiersz] if wiersz < len(self._profile) else None

    def _zaznaczony_okres(self) -> OkresUbezpieczenia | None:
        osoba = self._zaznaczona_osoba()
        if osoba is None:
            return None
        indeksy = self._tabela_okresy.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return osoba.okresy[wiersz] if wiersz < len(osoba.okresy) else None

    def _selekcja_osoby_zmieniona(self) -> None:
        """Podłączone pod sygnał `selectionChanged` tabeli osób — klik
        właściciela, nie odświeżenie po mutacji (to idzie przez
        `_pokaz_dane` -> `_wypelnij_okresy` WPROST, patrz tamten
        docstring)."""
        osoba = self._zaznaczona_osoba()
        self._przycisk_historia.setEnabled(osoba is not None)
        self._przycisk_mzp.setEnabled(osoba is not None)
        self._ustaw_przyciski_osoby()
        self._wypelnij_okresy(osoba)

    def _selekcja_okresu_zmieniona(self) -> None:
        """Podłączone pod sygnał `selectionChanged` tabeli okresów —
        klik właściciela, ten sam podział co `_selekcja_osoby_zmieniona`
        wyżej."""
        self._wypelnij_ulgi(self._zaznaczony_okres())

    def _wypelnij_okresy(
        self, osoba: ProfilUbezpieczonego | None, *, zaznacz_okres_id: int | None = None
    ) -> None:
        """Przemalowanie tabeli okresów dla `osoba` — wołane WPROST
        (z `_pokaz_dane` po odświeżeniu i z `_selekcja_osoby_zmieniona`
        po kliku), nigdy pośrednio przez sam sygnał `selectRow`, bo Qt
        nie emituje `selectionChanged`, gdy nowe zaznaczenie jest
        identyczne ze starym (patrz `_pokaz_dane`)."""
        self._wypelnij_podstawy(osoba)
        self._przycisk_dodaj_okres.setEnabled(osoba is not None)
        self._tabela_okresy.setRowCount(0)
        if osoba is None:
            self._werdykt_okresy.setText(_ZDANIE_OKRESY_BEZ_ZAZNACZENIA)
            self._wypelnij_ulgi(None)
            return
        self._tabela_okresy.setRowCount(len(osoba.okresy))
        for wiersz, okres in enumerate(osoba.okresy):
            self._tabela_okresy.setItem(wiersz, 0, QTableWidgetItem(okres.kod_tytulu))
            self._tabela_okresy.setItem(wiersz, 1, QTableWidgetItem(okres.kod_tytulu_opis))
            self._tabela_okresy.setItem(
                wiersz, 2, QTableWidgetItem(", ".join(okres.zakres_skladek))
            )
            self._tabela_okresy.setItem(
                wiersz, 3, QTableWidgetItem(okres.podstawa_zdrowotnej)
            )
            self._tabela_okresy.setItem(
                wiersz, 4, QTableWidgetItem(okres.podstawa_deklarowana_tekst)
            )
            self._tabela_okresy.setItem(
                wiersz, 5, QTableWidgetItem(okres.obowiazuje_od.isoformat())
            )
            self._tabela_okresy.setItem(
                wiersz,
                6,
                QTableWidgetItem(okres.obowiazuje_do.isoformat() if okres.obowiazuje_do else "nadal"),
            )
            self._tabela_okresy.setItem(
                wiersz, 7, QTableWidgetItem("Bieżący" if okres.biezacy else "")
            )

        if not osoba.okresy:
            # Stan 3 z zaznaczoną osobą — inna przyczyna pustki niż brak
            # zaznaczenia wyżej, więc inne zdanie, i takie, które PROWADZI
            # DO AKCJI, a nie „0 wyników”. Skutek nazwany wprost, bo jest dotkliwy:
            # bez okresu `podatki.ubezpieczenie.obowiazujacy_okres` nie ma
            # czego zwrócić i wyliczenie składki odmawia.
            self._werdykt_okresy.setText(
                "Ta osoba nie ma jeszcze żadnego okresu ubezpieczenia — dodaj go "
                "przyciskiem „+ Dodaj okres ubezpieczenia…”, inaczej program nie zna "
                "kodu tytułu i odmówi wyliczenia składki za ten miesiąc."
            )
        else:
            self._werdykt_okresy.setText("")

        wiersz_okresu = None
        if zaznacz_okres_id is not None:
            for wiersz, okres in enumerate(osoba.okresy):
                if okres.id == zaznacz_okres_id:
                    wiersz_okresu = wiersz
                    break

        if wiersz_okresu is not None:
            self._tabela_okresy.blockSignals(True)
            self._tabela_okresy.selectRow(wiersz_okresu)
            self._tabela_okresy.blockSignals(False)
            self._wypelnij_ulgi(osoba.okresy[wiersz_okresu])
        else:
            self._tabela_okresy.clearSelection()
            self._wypelnij_ulgi(None)

    def _wypelnij_podstawy(self, osoba: ProfilUbezpieczonego | None) -> None:
        """Przemalowanie kartoteki podstaw z etatu zaznaczonej osoby. Podstawa jest
        przypisana do osoby i miesięcy, a nie do okresu, więc zaznaczenie okresu
        jej nie zmienia."""
        self._przycisk_dodaj_podstawe.setEnabled(osoba is not None)
        self._tabela_podstawy.setRowCount(0)
        if osoba is None:
            self._werdykt_podstawy.setText(_ZDANIE_PODSTAWY_BEZ_ZAZNACZENIA)
            return
        self._tabela_podstawy.setRowCount(len(osoba.podstawy_etatu))
        for wiersz, podstawa in enumerate(osoba.podstawy_etatu):
            self._tabela_podstawy.setItem(wiersz, 0, QTableWidgetItem(podstawa.miesiac_od))
            self._tabela_podstawy.setItem(
                wiersz, 1, QTableWidgetItem(podstawa.miesiac_do or "nadal")
            )
            self._tabela_podstawy.setItem(wiersz, 2, QTableWidgetItem(podstawa.kwota_tekst))
        if not osoba.podstawy_etatu:
            self._werdykt_podstawy.setText(
                "Ta osoba nie ma jeszcze podstawy z etatu. Zbieg tytułów (składki "
                "z działalności tylko zdrowotne) odmawia wyliczenia za każdy miesiąc "
                "bez podstawy."
            )
        else:
            self._werdykt_podstawy.setText("")

    def _wypelnij_ulgi(self, okres: OkresUbezpieczenia | None) -> None:
        """Przemalowanie tabeli ulg dla `okres` — sam liść hierarchii,
        nie ma czego dalej odtwarzać po nim."""
        self._przycisk_dodaj_ulge.setEnabled(okres is not None)
        # Przebudowa tabeli zdejmuje zaznaczenie ulgi, więc „Usuń ulgę…” gaśnie do kliknięcia wiersza.
        self._przycisk_usun_ulge.setEnabled(False)
        self._przycisk_zamknij_okres.setEnabled(okres is not None)
        self._przycisk_usun_okres.setEnabled(okres is not None)
        self._przycisk_popraw_podstawe.setEnabled(okres is not None)
        self._tabela_ulgi.setRowCount(0)
        if okres is None:
            self._werdykt_ulgi.setText(_ZDANIE_ULGI_BEZ_ZAZNACZENIA)
            return
        self._tabela_ulgi.setRowCount(len(okres.ulgi))
        for wiersz, ulga in enumerate(okres.ulgi):
            for kolumna, wartosc in enumerate(
                (
                    ulga.rodzaj,
                    ulga.obowiazuje_od.isoformat(),
                    ulga.obowiazuje_do.isoformat() if ulga.obowiazuje_do else "nadal",
                    ulga.podstawa_prawna,
                )
            ):
                self._tabela_ulgi.setItem(wiersz, kolumna, QTableWidgetItem(wartosc))
        if not okres.ulgi:
            self._werdykt_ulgi.setText(
                "Ten okres nie ma jeszcze żadnej ulgi ani preferencji."
            )
        else:
            self._werdykt_ulgi.setText("")

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        # CELOWO nie woła `_selekcja_osoby_zmieniona`/`_wypelnij_okresy`
        # — te przemalowują tabele OD ZERA z `self._profile`, które w
        # chwili `_ustaw_zajety(False)` (wołane TUŻ PRZED `_pokaz_dane`
        # w `_wynik_gotowy`) jest jeszcze STARE. Pełne przemalowanie tu
        # kasowałoby zaznaczenie okresu, które `_pokaz_dane` ma za
        # moment odtworzyć z NOWYCH danych — mutacja, która by to
        # złapała: przywrócenie wołania `_selekcja_osoby_zmieniona`
        # tutaj powoduje zniknięcie właśnie dodanej ulgi z tabeli mimo
        # poprawnego zapisu w bazie. Tu WYŁĄCZNIE stan przycisków,
        # nigdy zawartość ani zaznaczenie tabel.
        self._zajety = zajety
        self._przycisk_pokaz.setEnabled(not zajety)
        self._pole_na_dzien.setEnabled(not zajety)
        self._przycisk_dodaj_profil.setEnabled(not zajety)
        if zajety:
            self._przycisk_historia.setEnabled(False)
            self._przycisk_dodaj_okres.setEnabled(False)
            self._przycisk_dodaj_ulge.setEnabled(False)
            self._przycisk_usun_ulge.setEnabled(False)
            self._przycisk_skladka_reczna.setEnabled(False)
            self._przycisk_dodaj_podstawe.setEnabled(False)
            self._przycisk_mzp.setEnabled(False)
            self._przycisk_zamknij_okres.setEnabled(False)
            self._przycisk_usun_okres.setEnabled(False)
            self._przycisk_popraw_podstawe.setEnabled(False)
            self._przycisk_popraw_podstawe_etatu.setEnabled(False)
            self._przycisk_usun_podstawe.setEnabled(False)
        else:
            osoba = self._zaznaczona_osoba()
            self._przycisk_historia.setEnabled(osoba is not None)
            self._przycisk_dodaj_okres.setEnabled(osoba is not None)
            self._przycisk_dodaj_ulge.setEnabled(self._zaznaczony_okres() is not None)
            self._przycisk_usun_ulge.setEnabled(self._zaznaczona_ulga() is not None)
            self._przycisk_skladka_reczna.setEnabled(True)
            self._przycisk_dodaj_podstawe.setEnabled(osoba is not None)
            self._przycisk_mzp.setEnabled(osoba is not None)
            self._przycisk_zamknij_okres.setEnabled(self._zaznaczony_okres() is not None)
            self._ustaw_stan_podstawy_etatu()
            self._przycisk_usun_okres.setEnabled(self._zaznaczony_okres() is not None)
            self._przycisk_popraw_podstawe.setEnabled(self._zaznaczony_okres() is not None)
        self._ustaw_przyciski_osoby()

    def _ustaw_przyciski_osoby(self) -> None:
        """Trzy przyciski zależne od zaznaczonej osoby: „Dezaktywuj osobę…” przy aktywnej, „Przywróć osobę…”
        przy nieaktywnej, „Zamknij podstawę z etatu…” przy każdej. Bez zaznaczenia albo w trakcie zajętości wszystkie
        wyłączone. Wołane po każdej zmianie zaznaczenia i po odtworzeniu tabeli, żeby nie został stan poprzedniej osoby."""
        osoba = self._zaznaczona_osoba()
        if osoba is None or self._zajety:
            self._przycisk_dezaktywuj.setEnabled(False)
            self._przycisk_przywroc.setEnabled(False)
            self._przycisk_popraw_osobe.setEnabled(False)
            self._przycisk_zamknij_podstawe.setEnabled(False)
            return
        self._przycisk_dezaktywuj.setEnabled(osoba.aktywny)
        self._przycisk_przywroc.setEnabled(not osoba.aktywny)
        self._przycisk_popraw_osobe.setEnabled(True)
        self._przycisk_zamknij_podstawe.setEnabled(True)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    # --- akcje ---

    def _dodaj_profil(self) -> None:
        dialog = _ProfilUbezpieczonegoDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ_PROFIL,
            polecenia.zapisz_profil_ubezpieczonego,
            opis=f"Założenie profilu ubezpieczonego {dialog.imie()} {dialog.nazwisko()}.",
            imie=dialog.imie(),
            nazwisko=dialog.nazwisko(),
            pesel=dialog.pesel(),
            rola=dialog.rola(),
        )

    def _dodaj_okres(self) -> None:
        osoba = self._zaznaczona_osoba()
        if osoba is None:
            return
        dialog = _OkresUbezpieczeniaDialog(f"{osoba.imie} {osoba.nazwisko}", parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ_OKRES,
            polecenia.zapisz_okres_ubezpieczenia,
            opis=f"Dodanie okresu ubezpieczenia dla {osoba.imie} {osoba.nazwisko}.",
            ubezpieczony_id=osoba.id,
            kod_tytulu=dialog.kod_tytulu(),
            obowiazuje_od_tekst=dialog.obowiazuje_od_tekst(),
            obowiazuje_do_tekst=dialog.obowiazuje_do_tekst(),
            zakres_skladek=dialog.zakres_skladek(),
            podstawa_zdrowotnej=dialog.podstawa_zdrowotnej(),
            podstawa_deklarowana=dialog.podstawa_deklarowana() or None,
        )

    def _dodaj_ulge(self) -> None:
        okres = self._zaznaczony_okres()
        if okres is None:
            return
        dialog = _UlgaDialog(okres.kod_tytulu, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ_ULGE,
            polecenia.zapisz_ulge_skladkowa,
            opis=f"Dodanie ulgi składkowej do okresu #{okres.id}.",
            okres_ubezpieczenia_id=okres.id,
            rodzaj=dialog.rodzaj(),
            obowiazuje_od_tekst=dialog.obowiazuje_od_tekst(),
            obowiazuje_do_tekst=dialog.obowiazuje_do_tekst(),
            podstawa_prawna=dialog.podstawa_prawna(),
            byly_pracodawca=dialog.byly_pracodawca(),
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _dodaj_podstawe_etatu(self) -> None:
        osoba = self._zaznaczona_osoba()
        if osoba is None:
            return
        dialog = PodstawaEtatuDialog(f"{osoba.imie} {osoba.nazwisko}", parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ_PODSTAWE,
            polecenia.zapisz_podstawe_etatu,
            opis=f"Podstawa z etatu dla {osoba.imie} {osoba.nazwisko} od {dialog.miesiac_od()}.",
            ubezpieczony_id=osoba.id,
            miesiac_od=dialog.miesiac_od(),
            miesiac_do=dialog.miesiac_do(),
            kwota_tekst=dialog.kwota(),
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _dodaj_skladke_reczna(self) -> None:
        dialog = _SkladkaRecznaDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_SKLADKA_RECZNA,
            polecenia.zapisz_skladke_reczna,
            opis=f"Składki społeczne za {dialog.miesiac()} wpisane ręcznie.",
            miesiac=dialog.miesiac(),
            kwota_tekst=dialog.kwota(),
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _zamknij_okres(self) -> None:
        okres = self._zaznaczony_okres()
        if okres is None:
            return
        dialog = _ZamknijOkresDialog(
            f"{okres.kod_tytulu}, od {okres.obowiazuje_od.isoformat()}", parent=self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAMKNIJ_OKRES,
            polecenia.zamknij_okres_ubezpieczenia,
            opis=f"Zamknięcie okresu #{okres.id} na dzień {dialog.do_tekst()}.",
            okres_id=okres.id,
            obowiazuje_do_tekst=dialog.do_tekst(),
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _zaznaczona_podstawa_etatu(self):
        """Okno podstawy z etatu zaznaczone w tabeli; bez zaznaczenia `None`."""
        osoba = self._zaznaczona_osoba()
        wiersz = self._tabela_podstawy.currentRow()
        if osoba is None or not 0 <= wiersz < len(osoba.podstawy_etatu):
            return None
        return osoba.podstawy_etatu[wiersz]

    def _ustaw_stan_podstawy_etatu(self) -> None:
        """Przyciski „Popraw…” i „Usuń…” działają tylko przy zaznaczonym oknie i bez zajętości."""
        aktywne = not self._zajety and self._zaznaczona_podstawa_etatu() is not None
        self._przycisk_popraw_podstawe_etatu.setEnabled(aktywne)
        self._przycisk_usun_podstawe.setEnabled(aktywne)

    def _popraw_podstawe_etatu(self) -> None:
        okno = self._zaznaczona_podstawa_etatu()
        if okno is None:
            return
        dialog = _PoprawPodstaweEtatuDialog(
            f"od {okno.miesiac_od} do {okno.miesiac_do or 'nadal'}",
            miesiac_od=okno.miesiac_od,
            miesiac_do=okno.miesiac_do or "",
            kwota=okno.kwota_tekst,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POPRAW_PODSTAWE_ETATU,
            polecenia.popraw_podstawe_etatu,
            opis=f"Poprawka podstawy z etatu nr {okno.id}.",
            okno_id=okno.id,
            miesiac_od=dialog.miesiac_od(),
            miesiac_do=dialog.miesiac_do(),
            kwota_tekst=dialog.kwota(),
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _usun_podstawe_etatu(self) -> None:
        okno = self._zaznaczona_podstawa_etatu()
        if okno is None:
            return
        dialog = _UsunPodstaweEtatuDialog(
            f"od {okno.miesiac_od} do {okno.miesiac_do or 'nadal'}, {okno.kwota_tekst} zł", parent=self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_PODSTAWE_ETATU,
            polecenia.usun_podstawe_etatu,
            opis=f"Usunięcie podstawy z etatu nr {okno.id}.",
            okno_id=okno.id,
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _zaznaczona_ulga(self) -> UlgaSkladkowa | None:
        """Ulga zaznaczona w tabeli ulg zaznaczonego okresu; bez zaznaczonego wiersza `None`."""
        okres = self._zaznaczony_okres()
        wiersz = self._tabela_ulgi.currentRow()
        if okres is None or not 0 <= wiersz < len(okres.ulgi):
            return None
        return okres.ulgi[wiersz]

    def _stan_usun_ulge(self) -> None:
        """Podpięte pod zmianę zaznaczenia tabeli ulg; w trakcie zlecenia przycisk zostaje wyłączony."""
        self._przycisk_usun_ulge.setEnabled(not self._zajety and self._zaznaczona_ulga() is not None)

    def _usun_okres(self) -> None:
        okres = self._zaznaczony_okres()
        if okres is None:
            return
        dialog = _UsunOkresDialog(
            f"nr {okres.id}: {okres.kod_tytulu}, od {okres.obowiazuje_od.isoformat()}", parent=self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_OKRES,
            polecenia.usun_okres_ubezpieczenia,
            opis=f"Usunięcie okresu ubezpieczenia nr {okres.id}.",
            okres_id=okres.id,
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _usun_ulge(self) -> None:
        ulga = self._zaznaczona_ulga()
        if ulga is None:
            return
        dialog = _UsunUlgeDialog(
            f"nr {ulga.id}: {ulga.rodzaj}, od {ulga.obowiazuje_od.isoformat()}", parent=self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_ULGE,
            polecenia.usun_ulge_skladkowa,
            opis=f"Usunięcie ulgi składkowej nr {ulga.id}.",
            ulga_id=ulga.id,
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _popraw_podstawe_okresu(self) -> None:
        okres = self._zaznaczony_okres()
        if okres is None:
            return
        # Pole otwiera się z obecną podstawą (już sformatowaną w modelu), bez zgadywania kwoty na ekranie.
        obecna = "" if okres.podstawa_deklarowana is None else okres.podstawa_deklarowana_tekst
        dialog = _PodstawaOkresuDialog(
            f"{okres.kod_tytulu}, od {okres.obowiazuje_od.isoformat()}", obecna_podstawa=obecna, parent=self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POPRAW_PODSTAWE,
            polecenia.popraw_podstawe_okresu,
            opis=f"Poprawa podstawy okresu #{okres.id}.",
            okres_id=okres.id,
            podstawa_tekst=dialog.podstawa(),
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _zapisz_podstawe_mzp(self) -> None:
        osoba = self._zaznaczona_osoba()
        if osoba is None:
            return
        dialog = _PodstawaMzpDialog(f"{osoba.imie} {osoba.nazwisko}", parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_MZP,
            polecenia.zapisz_podstawe_mzp,
            opis=f"Podstawa Małego ZUS Plus dla {osoba.imie} {osoba.nazwisko} na {dialog.rok()}.",
            ubezpieczony_id=osoba.id,
            rok=dialog.rok(),
            kwota_tekst=dialog.kwota(),
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _dezaktywuj_osobe(self) -> None:
        osoba = self._zaznaczona_osoba()
        if osoba is None:
            return
        # Dezaktywacja wyłącza osobę z wyliczeń, więc domyślny wybór to „Nie”.
        odpowiedz = QMessageBox.question(
            self,
            "Dezaktywuj osobę",
            f"Dezaktywować {osoba.imie} {osoba.nazwisko}? Zmienia tylko wskazanie „aktywny”; dla właściciela "
            "zaliczka PIT, DRA, składki i wspólnik przestają ją wybierać. Program odmówi, gdy jej okres, "
            "okno z etatu, okres wspólnika albo umowa płacowa trwa, albo gdy ma rozliczone miesiące.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DEZAKTYWUJ_OSOBE,
            polecenia.dezaktywuj_osobe_ubezpieczenia,
            opis=f"Dezaktywacja osoby {osoba.imie} {osoba.nazwisko}.",
            ubezpieczony_id=osoba.id,
        )

    def _zamknij_podstawe_etatu(self) -> None:
        osoba = self._zaznaczona_osoba()
        if osoba is None:
            return
        # Program nie zgaduje końca okna: ostatni miesiąc podaje właściciel.
        dialog = ZamknijPodstaweEtatuDialog(f"{osoba.imie} {osoba.nazwisko}", parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAMKNIJ_PODSTAWE_ETATU,
            polecenia.zamknij_podstawe_etatu,
            opis=f"Zamknięcie podstawy z etatu {osoba.imie} {osoba.nazwisko} na {dialog.miesiac_tekst()}.",
            ubezpieczony_id=osoba.id,
            miesiac_do=dialog.miesiac_tekst(),
            potwierdzam_korekte_dra=dialog.potwierdzam_korekte_dra(),
        )

    def _popraw_osobe(self) -> None:
        osoba = self._zaznaczona_osoba()
        if osoba is None:
            return
        dialog = _PoprawOsobeDialog(osoba.imie, osoba.nazwisko, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POPRAW_OSOBE,
            polecenia.popraw_osobe_ubezpieczenia,
            opis=f"Poprawka danych osoby nr {osoba.id}.",
            ubezpieczony_id=osoba.id,
            imie=dialog.imie(),
            nazwisko=dialog.nazwisko(),
        )

    def _przywroc_osobe(self) -> None:
        osoba = self._zaznaczona_osoba()
        if osoba is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PRZYWROC_OSOBE,
            polecenia.przywroc_osobe_ubezpieczenia,
            opis=f"Przywrócenie osoby {osoba.imie} {osoba.nazwisko}.",
            ubezpieczony_id=osoba.id,
        )

    def _pokaz_historie(self) -> None:
        osoba = self._zaznaczona_osoba()
        if osoba is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_HISTORIA,
            polecenia.pobierz_historie_ubezpieczenia,
            osoba.id,
        )
