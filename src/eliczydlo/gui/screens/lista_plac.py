"""Ekran „Płace > Lista płac" — listy płac płatnika (spółka i JDG z pracownikami).

Lista za miesiąc należności: utworzenie, pozycje (umowa i brutto), wydruk,
zatwierdzenie i zaksięgowanie. Ekran niczego nie liczy. Pozycje i wydruk czyta z
bazy przez `gui.polecenia` (`pozycje_listy_plac`, `wydruk_listy_plac`); wydruk to
ten sam tekst co w wierszu poleceń. Kwoty w tabeli pozycji formatuje ta sama
funkcja co wydruk (`core.kwoty.formatuj_kwote`), więc liczby na ekranie są równe
liczbom na wydruku.

Odmowy usługi (lista zatwierdzona, zamknięty miesiąc, data rachunku przy
wynagrodzeniu pracownika, zlecenie pod ryczałtem i inne) wracają jako błąd
domenowy z komunikatem. Okno ich nie obchodzi i niczego nie zgaduje.
"""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import (
    Karta,
    KafelekLiczby,
    NakladkaZajetosci,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.uklady import PoleWyboruZawijane, RzadZawijany, uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.place import (
    OPISY_PRZYCZYN_CHOROBY_LISTY,
    STATUS_ROBOCZY,
    STATUS_ZATWIERDZONA,
    ListaPlac,
    PlanPrzeliczeniaListy,
    PozycjaListy,
    UmowaPlacowa,
    WynikEkwiwalentu,
    WynikPrzeliczeniaListy,
    STAN_NIE_ZAKSIEGOWANA,
    WynikNieobecnosci,
    WynikZmiany,
)

_POL_LISTY = "lista_plac_listy"
_POL_UMOWY = "lista_plac_umowy"
_POL_POZYCJE = "lista_plac_pozycje"
_POL_WYDRUK = "lista_plac_wydruk"
_POL_UTWORZ = "lista_plac_utworz"
_POL_DODAJ_POZYCJE = "lista_plac_dodaj_pozycje"
_POL_DODAJ_NIEOBECNOSC = "lista_plac_dodaj_nieobecnosc"
_POL_DODAJ_EWIDENCJE = "lista_plac_dodaj_ewidencje"
_POL_DODAJ_EKWIWALENT = "lista_plac_dodaj_ekwiwalent"
_POL_ZATWIERDZ = "lista_plac_zatwierdz"
_POL_PRZEKAZANIE_PPK = "lista_plac_przekazanie_ppk"
_POL_ZAKSIEGUJ = "lista_plac_zaksieguj"
_POL_USUN_LISTE = "lista_plac_usun_liste"
_POL_USUN_POZYCJE = "lista_plac_usun_pozycje"
_POL_RODZAJ_POZYCJI = "lista_plac_rodzaj_pozycji"
_POL_AUTORSKIE_POZYCJI = "lista_plac_autorskie_pozycji"
_POL_PODSTAWA_CHOROBOWA = "lista_plac_podstawa_chorobowa"
_POL_PRZELICZ_PODGLAD = "lista_plac_przelicz_podglad"
_POL_PRZELICZ_ZATWIERDZ = "lista_plac_przelicz_zatwierdz"
_POL_PRZELICZ_FP = "lista_plac_przelicz_fp_fgsp"

_KOLUMNY_LIST = (
    "Numer",
    "Miesiąc należności",
    "Wypłata",
    "Status",
    "Zatwierdzono",
    "Księgowanie",
)
_KOLUMNY_POZYCJI = (
    "Nr",
    "Osoba",
    "Rodzaj",
    "Kod tytułu",
    "Brutto",
    "Zdrowotna",
    "Zaliczka",
    "Netto",
    "Należność od uczestnika",
    "Koszt pracodawcy",
    "Data rachunku",
)
_RODZAJE = {
    "umowa_o_prace": "Umowa o pracę",
    "umowa_zlecenia": "Umowa zlecenia",
    "umowa_o_dzielo": "Umowa o dzieło",
    "powolanie": "Powołanie (członek zarządu)",
}


def _owin(uklad: QLayout) -> QWidget:
    """Owija poziomy pasek przycisków w `QWidget`, żeby dało się go dodać do `Karta`."""
    pojemnik = QWidget()
    pojemnik.setLayout(uklad)
    return pojemnik


def _data_tekst(dzien: date | None) -> str:
    return "—" if dzien is None else dzien.isoformat()


def _status_tekst(lista: ListaPlac) -> str:
    return "robocza" if lista.status == STATUS_ROBOCZY else "zatwierdzona"


def _opis_listy(lista: ListaPlac) -> str:
    """Numer i miesiąc należności listy, do której dialog dopisuje wpis. Bez tego okno nie pokazuje, czy wpis
    idzie do listy z właściwym miesiącem, a pomyłka z poprzednią listą wychodzi dopiero po zapisie."""
    return f"lista nr {lista.numer or lista.id}, miesiąc należności {lista.miesiac_naleznosci}"


def _tytul_dialogu(tytul: str, opis_listy: str) -> str:
    return f"{tytul}: {opis_listy}" if opis_listy else tytul


class _NowaListaDialog(QDialog):
    """„+ Nowa lista…" — miesiąc należności i data wypłaty. Puste pola nie dostają
    wartości domyślnej: lista bez miesiąca albo daty to odmowa, nie zgadywanie."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Nowa lista płac")
        self._miesiac = QLineEdit()
        self._miesiac.setPlaceholderText("RRRR-MM")
        self._wyplata = QLineEdit()
        self._wyplata.setPlaceholderText("RRRR-MM-DD")
        self._numer = QLineEdit()
        self._numer.setPlaceholderText("nieobowiązkowy, np. 11/2026")
        self._nieobecnosci = QComboBox()
        self._nieobecnosci.addItem("brak: lista bez nieobecności", "brak")
        self._nieobecnosci.addItem("wystepuja: są nieobecności do wpisania przed pozycjami", "wystepuja")

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Miesiąc należności:", self._miesiac)
        uklad_formularza.addRow("Data wypłaty:", self._wyplata)
        uklad_formularza.addRow("Numer listy:", self._numer)
        uklad_formularza.addRow("Nieobecności (331):", self._nieobecnosci)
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
        if not self._miesiac.text().strip():
            brakujace.append("miesiąc należności")
        if not self._wyplata.text().strip():
            brakujace.append("data wypłaty")
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def dane(self) -> dict[str, object]:
        return {
            "miesiac_tekst": self._miesiac.text().strip(),
            "data_wyplaty_tekst": self._wyplata.text().strip(),
            "numer_tekst": self._numer.text().strip(),
            "nieobecnosci": self._nieobecnosci.currentData(),
        }


class _DodajPozycjeDialog(QDialog):
    """„+ Dodaj pozycję…”: umowa z kartoteki i brutto. Data rachunku jest tylko dla
    zlecenia i zarządu (usługa odrzuca ją przy wynagrodzeniu pracownika). Godziny są tylko
    dla zlecenia; usługa odrzuca pole nie na miejscu. Podstawa z etatu nie jest polem pozycji."""

    def __init__(
        self, umowy: tuple[UmowaPlacowa, ...], parent: QWidget | None = None, *, opis_listy: str = ""
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(_tytul_dialogu("Dodaj pozycję listy płac", opis_listy))
        self._umowa = QComboBox()
        self._umowa.addItem("— wybierz —", None)
        for umowa in umowy:
            etykieta = (
                f"{umowa.imie} {umowa.nazwisko} — {umowa.pesel_zamaskowany} — "
                f"{_RODZAJE.get(umowa.rodzaj, umowa.rodzaj)} od {umowa.obowiazuje_od.isoformat()}"
            )
            self._umowa.addItem(etykieta, umowa.id)
        self._brutto = QLineEdit()
        self._brutto.setPlaceholderText("np. 6000,00; brutto obejmuje wynagrodzenie chorobowe wpisane na tej liście")
        self._rachunek = QLineEdit()
        self._rachunek.setPlaceholderText("RRRR-MM-DD, tylko zlecenie i zarząd (nieobowiązkowa)")
        self._godziny = QLineEdit()
        self._godziny.setPlaceholderText("tylko zlecenie: np. 100 (godziny za miesiąc)")
        self._dni = QLineEdit()
        self._dni.setPlaceholderText("tylko umowa o pracę od połowy miesiąca: np. 16 (1-31)")
        self._natura = QLineEdit()
        self._natura.setPlaceholderText("bez samochodu, np. 300,00")
        self._samochod = QComboBox()
        dzis = date.today()
        do_60kw = rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_PRYWATNY_DO_60KW, dzis)
        powyzej_60kw = rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_PRYWATNY_POZOSTALE, dzis)
        self._samochod.addItem("— brak —", None)
        self._samochod.addItem(f"do 60 kW ({do_60kw} zł miesięcznie)", "do_60kw")
        self._samochod.addItem(f"powyżej 60 kW ({powyzej_60kw} zł miesięcznie)", "powyzej_60kw")
        self._samochod.addItem(f"elektryczny albo wodorowy ({do_60kw} zł)", "elektryczny")
        self._samochod_dni = QLineEdit()
        self._samochod_dni.setPlaceholderText("1-30; puste = cały miesiąc")
        self._samochod_odplatnosc = QLineEdit()
        self._samochod_odplatnosc.setPlaceholderText("odpłatność pracownika za prywatny użytek, np. 150,00")
        self._autorskie = QLineEdit()
        self._autorskie.setPlaceholderText("część z praw autorskich (tylko KUP twórcy)")
        self._potwierdz_naleznosc = PoleWyboruZawijane(
            "Płatnik wpłaca zaliczkę z własnych środków (PPK po ustaniu umowy: należność od uczestnika)"
        )

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Umowa:", self._umowa)
        uklad_formularza.addRow("Brutto (zł):", self._brutto)
        uklad_formularza.addRow("Data rachunku:", self._rachunek)
        uklad_formularza.addRow("Godziny zlecenia:", self._godziny)
        uklad_formularza.addRow("Dni przepracowane:", self._dni)
        uklad_formularza.addRow("Świadczenie w naturze (zł):", self._natura)
        uklad_formularza.addRow("Samochód służbowy (tylko pracownik):", self._samochod)
        uklad_formularza.addRow("Dni prywatnego użytku:", self._samochod_dni)
        uklad_formularza.addRow("Odpłatność za samochód (zł):", self._samochod_odplatnosc)
        uklad_formularza.addRow("Część z praw autorskich (zł):", self._autorskie)
        uklad_formularza.addRow("", self._potwierdz_naleznosc)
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
        if self._umowa.currentData() is None:
            brakujace.append("umowa")
        if not self._brutto.text().strip():
            brakujace.append("brutto")
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def dane(self) -> dict[str, object]:
        return {
            "umowa_id": self._umowa.currentData(),
            "brutto_tekst": self._brutto.text().strip(),
            "data_rachunku_tekst": self._rachunek.text().strip() or None,
            "godziny_tekst": self._godziny.text().strip() or None,
            "dni_przepracowane_tekst": self._dni.text().strip() or None,
            "natura_tekst": self._natura.text().strip(),
            "samochod": self._samochod.currentData(),
            "samochod_dni_tekst": self._samochod_dni.text().strip(),
            "samochod_odplatnosc_tekst": self._samochod_odplatnosc.text().strip(),
            "autorskie_tekst": self._autorskie.text().strip(),
            "potwierdz_naleznosc_ppk": self._potwierdz_naleznosc.isChecked(),
        }


class _DodajNieobecnoscDialog(QDialog):
    """„+ Nieobecność (331)…”: umowa z kartoteki, okres choroby, przyczyna i odpowiedzi o czas pracy.
    Okno niczego nie liczy: kwotę i limit dni podaje usługa, a odmowę wraca z komunikatem."""

    def __init__(
        self, umowy: tuple[UmowaPlacowa, ...], parent: QWidget | None = None, *, opis_listy: str = ""
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(_tytul_dialogu("Dodaj wynagrodzenie za czas choroby na liście płac", opis_listy))
        self._umowa = _lista_umow(umowy)
        self._od = QLineEdit()
        self._od.setPlaceholderText("RRRR-MM-DD, pierwszy dzień choroby")
        self._do = QLineEdit()
        self._do.setPlaceholderText("RRRR-MM-DD, ostatni dzień choroby")
        self._przyczyna = QComboBox()
        self._przyczyna.addItem("— wybierz —", None)
        for klucz, opis in OPISY_PRZYCZYN_CHOROBY_LISTY:
            self._przyczyna.addItem(opis, klucz)
        self._czas_pracy = QLineEdit()
        miesiecy = rejestr_regul.liczba_tekst(rejestr_regul.ZASILEK_MIESIECY_PODSTAWY, date.today())
        self._czas_pracy.setPlaceholderText(f"RRRR-MM:tak:KWOTA;RRRR-MM:nie, {miesiecy} miesięcy przed należnością")
        self._podstawa_przejeta = QLineEdit()
        self._podstawa_przejeta.setPlaceholderText("tylko przy kontynuacji bez zapisanej podstawy: podstawa od płatnika, np. 5500,00")
        self._dni_u_innych = QLineEdit()
        self._dni_u_innych.setPlaceholderText(
            "dni wynagrodzenia chorobowego w tym roku u innych płatników oraz u Ciebie "
            "przed rozpoczęciem pracy w programie, 0 gdy żadnych"
        )

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Umowa:", self._umowa)
        uklad_formularza.addRow("Od:", self._od)
        uklad_formularza.addRow("Do:", self._do)
        uklad_formularza.addRow("Przyczyna:", self._przyczyna)
        uklad_formularza.addRow("Odpowiedzi o czas pracy:", self._czas_pracy)
        uklad_formularza.addRow("Dni u innych płatników w roku:", self._dni_u_innych)
        self._zdanie_dni_u_innych = QLabel("Wlicz też dni chorobowego u Ciebie przed rozpoczęciem pracy w programie.")
        self._zdanie_dni_u_innych.setWordWrap(True)
        uklad_formularza.addRow(self._zdanie_dni_u_innych)
        uklad_formularza.addRow("Podstawa przejęta od płatnika:", self._podstawa_przejeta)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        brakujace = _brakujace_pola(
            (
                ("umowa", self._umowa.currentData() is None),
                ("od", not self._od.text().strip()),
                ("do", not self._do.text().strip()),
                ("przyczyna", self._przyczyna.currentData() is None),
                ("odpowiedzi o czas pracy", not self._czas_pracy.text().strip()),
                ("dni u innych płatników w roku", not self._dni_u_innych.text().strip()),
            )
        )
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def dane(self) -> dict[str, object]:
        return {
            "umowa_id": self._umowa.currentData(),
            "okres_od_tekst": self._od.text().strip(),
            "okres_do_tekst": self._do.text().strip(),
            "przyczyna": self._przyczyna.currentData(),
            "czas_pracy_tekst": self._czas_pracy.text().strip(),
            "dni_u_innych_platnikow_tekst": self._dni_u_innych.text().strip(),
            "podstawa_przejeta_tekst": self._podstawa_przejeta.text().strip() or None,
        }


class _DodajEwidencjeDialog(QDialog):
    """„+ Ewidencja czasu pracy…”: godziny przepracowane i wymiar za miesiąc listy (art. 149 § 1 KP)."""

    def __init__(
        self, umowy: tuple[UmowaPlacowa, ...], parent: QWidget | None = None, *, opis_listy: str = ""
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(_tytul_dialogu("Ewidencja czasu pracy na liście płac", opis_listy))
        self._umowa = _lista_umow(umowy)
        self._przepracowane = QLineEdit()
        self._przepracowane.setPlaceholderText("np. 160,00 (0,00, gdy cały miesiąc nieobecny)")
        self._wymiar = QLineEdit()
        self._wymiar.setPlaceholderText("np. 160,00, wymiar czasu pracy z umowy za ten miesiąc")

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Umowa:", self._umowa)
        uklad_formularza.addRow("Godziny przepracowane:", self._przepracowane)
        uklad_formularza.addRow("Wymiar godzin:", self._wymiar)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        brakujace = _brakujace_pola(
            (
                ("umowa", self._umowa.currentData() is None),
                ("godziny przepracowane", not self._przepracowane.text().strip()),
                ("wymiar godzin", not self._wymiar.text().strip()),
            )
        )
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def dane(self) -> dict[str, object]:
        return {
            "umowa_id": self._umowa.currentData(),
            "godziny_przepracowane_tekst": self._przepracowane.text().strip(),
            "godziny_wymiaru_tekst": self._wymiar.text().strip(),
        }


class _PlanPrzeliczeniaDialog(QDialog):
    """„Przelicz listę…”: plan z usługi, przewijany i tylko do odczytu. Okno niczego nie liczy. „Zatwierdź
    przeliczenie” wysyła kod z tego planu; bez zmian jest nieczynne, a plan mówi dlaczego."""

    def __init__(self, plan: PlanPrzeliczeniaListy, parent: QWidget | None = None, *, opis_listy: str = "") -> None:
        super().__init__(parent)
        self.plan = plan
        self.setWindowTitle(_tytul_dialogu("Przelicz listę", opis_listy))
        self.setMinimumSize(720, 480)

        self.tekst_planu = QPlainTextEdit()
        self.tekst_planu.setReadOnly(True)
        self.tekst_planu.setPlainText(plan.tekst)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        self.przycisk_zatwierdz = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        self.przycisk_zatwierdz.setText("Zatwierdź przeliczenie")
        self.przycisk_zatwierdz.setProperty("rola", "glowny")
        self.przycisk_zatwierdz.setEnabled(bool(plan.zmiany))
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self.tekst_planu)
        uklad.addWidget(przyciski)


class _DodajEkwiwalentDialog(QDialog):
    """„+ Ekwiwalent za urlop…”: godziny niewykorzystanego urlopu i miesięczna podstawa z § 15-17 (art. 171 KP)."""

    def __init__(
        self, umowy: tuple[UmowaPlacowa, ...], parent: QWidget | None = None, *, opis_listy: str = ""
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(_tytul_dialogu("Ekwiwalent za niewykorzystany urlop", opis_listy))
        self._umowa = _lista_umow(umowy)
        self._godziny = QLineEdit()
        self._godziny.setPlaceholderText("liczba niewykorzystanych godzin urlopu, np. 40")
        self._podstawa = QLineEdit()
        self._podstawa.setPlaceholderText("np. 6000,00")
        self._podpowiedz = QLabel(
            "Podstawa to kwota za jeden miesiąc: stałe składniki z miesiąca nabycia prawa do ekwiwalentu (miesiąc ustania umowy), plus średnia "
            "miesięczna składników zmiennych z 3 poprzednich miesięcy (§ 16), plus średnia miesięczna składników za "
            "okresy dłuższe z 12 poprzednich miesięcy (§ 17). Nie wpisuj sumy wypłat z kilku miesięcy. Nagrody i "
            "wynagrodzenia jednorazowe z § 6 wyłącza płatnik (§ 14), program ich nie odróżnia."
        )
        self._podpowiedz.setWordWrap(True)
        self._godziny_podpowiedz = QLabel("Przy stopniu niepełnosprawności 2 lub 3 dzień to 7 godzin.")
        self._godziny_podpowiedz.setProperty("rola", "podpis")

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Umowa:", self._umowa)
        uklad_formularza.addRow("Godziny niewykorzystanego urlopu (dzień to 8 godzin):", self._godziny)
        uklad_formularza.addRow("", self._godziny_podpowiedz)
        uklad_formularza.addRow("Miesięczna podstawa (zł):", self._podstawa)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(self._podpowiedz)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        brakujace = _brakujace_pola(
            (
                ("umowa", self._umowa.currentData() is None),
                ("godziny urlopu", not self._godziny.text().strip()),
                ("miesięczna podstawa", not self._podstawa.text().strip()),
            )
        )
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def dane(self) -> dict[str, object]:
        return {
            "umowa_id": self._umowa.currentData(),
            "godziny_tekst": self._godziny.text().strip(),
            "podstawa_miesieczna_tekst": self._podstawa.text().strip(),
        }


def _lista_umow(umowy: tuple[UmowaPlacowa, ...]) -> QComboBox:
    combo = QComboBox()
    combo.addItem("— wybierz —", None)
    for umowa in umowy:
        etykieta = (
            f"{umowa.imie} {umowa.nazwisko} — {umowa.pesel_zamaskowany} — "
            f"{_RODZAJE.get(umowa.rodzaj, umowa.rodzaj)} od {umowa.obowiazuje_od.isoformat()}"
        )
        combo.addItem(etykieta, umowa.id)
    return combo


#: Pierwsza pozycja listy wyboru rodzaju pozycji bez rodzaju. Wybrana, a nie domyślna, odmawia zapisu.
_WYBIERZ_RODZAJ = "— wybierz —"


def _rodzaj_pozycji_tekst(pozycja: PozycjaListy) -> str:
    """Rodzaj z karty pozycji (z chwili naliczenia). Pozycja bez rodzaju (sprzed migracji 0343) pokazuje numer, żeby
    wiadomo było, którą pozycję wpisać poleceniem `place lista pozycja-rodzaj`."""
    if pozycja.rodzaj_umowy is None:
        return f"brak (wpisz), pozycja nr {pozycja.id}"
    return _RODZAJE[pozycja.rodzaj_umowy]


def _brakujace_pola(pola: tuple[tuple[str, bool], ...]) -> list[str]:
    return [etykieta for etykieta, pusty in pola if pusty]


def _pokaz_wynik_nieobecnosci(parent: QWidget, wynik: WynikNieobecnosci) -> None:
    """Komunikat usługi po zapisie nieobecności: ile dni płaci płatnik i ile idzie na zasiłek ZUS (art. 92 § 4)."""
    tekst = (
        f"Dopisano na listę: {wynik.dni_platnika} dni płaci płatnik, "
        f"wynagrodzenie {formatuj_kwote(wynik.kwota)} zł. "
        "Brutto obejmuje wynagrodzenie chorobowe wpisane na tej liście."
    )
    if wynik.dni_zasilku:
        tekst += (
            f"\nPozostałe {wynik.dni_zasilku} dni przekraczają limit roku i idą na zasiłek ZUS "
            "(art. 92 § 4 Kodeksu pracy): wpisz je przez zasiłek ZUS do RSA."
        )
    QMessageBox.information(parent, "Nieobecność na liście płac", tekst)


def _pokaz_wynik_ekwiwalentu(parent: QWidget, wynik: WynikEkwiwalentu) -> None:
    """Komunikat usługi po zapisie ekwiwalentu: godziny, współczynnik i kwota. Program sam dolicza kwotę do brutto
    pozycji tej umowy, więc wpisanie tam brutta z ekwiwalentem zapłaciłoby go dwa razy."""
    QMessageBox.information(
        parent,
        "Ekwiwalent za urlop",
        f"Zapisano ekwiwalent: {wynik.godziny} godz., współczynnik {formatuj_kwote(wynik.wspolczynnik)}, "
        f"kwota {formatuj_kwote(wynik.kwota)} zł.\n"
        "Ta kwota wchodzi do brutto pozycji tej umowy sama. W polu brutto wpisz wynagrodzenie bez ekwiwalentu.",
    )


class EkranListaPlac(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony, na_odswiezenie_kopii=self._pokaz
        )
        self._listy: tuple[ListaPlac, ...] = ()
        # Tekst stanu księgowania każdej listy z usługi (`listy_ze_stanem_ksiegowania`), po id listy.
        self._stany: dict[int, str] = {}
        self._pozycje: tuple[PozycjaListy, ...] = ()
        self._umowy: tuple[UmowaPlacowa, ...] = ()
        #: Odczyty, na które ekran jeszcze czeka. Zasłona znika dopiero, gdy przyjdą
        #: wszystkie (lista, umowy, a przy wybranej liście pozycje i wydruk).
        self._oczekiwane: set[str] = set()
        #: Id listy właśnie utworzonej: po przeładowaniu zaznaczenie ma wrócić na nią, a nie na poprzednią listę.
        self._zaznacz_po_utworzeniu: int | None = None
        self._zajety = False

        self._naglowek = naglowek_ekranu("Płace — Lista płac")

        # zasłona zajętości — rodzic `self`, wzorzec `kartoteka_placowa.py`.
        self._zaslona = NakladkaZajetosci(self)

        self._kafelek_list = KafelekLiczby("List płac", "kartoteki", styl.AKCENT)
        self._kafelek_robocze = KafelekLiczby("Roboczych", "oczekuje", styl.TEKST_DRUGORZEDNY)
        self._kafelek_zatwierdzone = KafelekLiczby("Zatwierdzonych", "sukces", styl.SUKCES)

        self._tabela_list = QTableWidget(0, len(_KOLUMNY_LIST))
        self._tabela_list.setHorizontalHeaderLabels(_KOLUMNY_LIST)
        zastosuj_wyglad_tabeli(self._tabela_list)
        self._tabela_list.setMinimumHeight(200)
        self._tabela_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_list.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self._tabela_list.selectionModel().selectionChanged.connect(self._selekcja_zmieniona)

        self._tabela_pozycji = QTableWidget(0, len(_KOLUMNY_POZYCJI))
        self._tabela_pozycji.setHorizontalHeaderLabels(_KOLUMNY_POZYCJI)
        zastosuj_wyglad_tabeli(self._tabela_pozycji)
        self._tabela_pozycji.setMinimumHeight(200)
        # Jedna pozycja naraz: usunięcie bierze zaznaczony wiersz, a nie bieżący, który przy Ctrl+klik bywa inny.
        self._tabela_pozycji.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_pozycji.selectionModel().selectionChanged.connect(self._odswiez_przyciski)
        self._tabela_pozycji.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )

        self._werdykt_list = QLabel()
        self._werdykt_list.setWordWrap(True)
        self._werdykt_pozycji = QLabel()
        self._werdykt_pozycji.setWordWrap(True)

        self._wydruk = QPlainTextEdit()
        self._wydruk.setReadOnly(True)
        self._wydruk.setPlaceholderText("Wydruk pojawi się po wybraniu listy.")

        self._przycisk_nowa = QPushButton("+ Nowa lista…")
        self._przycisk_nowa.setProperty("rola", "glowny")
        self._przycisk_nowa.clicked.connect(self._nowa_lista)
        self._przycisk_zatwierdz = QPushButton("Zatwierdź listę…")
        self._przycisk_zatwierdz.clicked.connect(self._zatwierdz)
        self._przycisk_przekazanie_ppk = QPushButton("Przekazano PPK…")
        self._przycisk_przekazanie_ppk.clicked.connect(self._przekazanie_ppk)
        self._przycisk_zaksieguj = QPushButton("Zaksięguj listę…")
        self._przycisk_zaksieguj.clicked.connect(self._zaksieguj)
        self._przycisk_pozycja = QPushButton("+ Dodaj pozycję…")
        self._przycisk_pozycja.clicked.connect(self._dodaj_pozycje)
        self._przycisk_nieobecnosc = QPushButton("+ Nieobecność (331)…")
        self._przycisk_nieobecnosc.clicked.connect(self._dodaj_nieobecnosc)
        self._przycisk_ewidencja = QPushButton("+ Ewidencja czasu pracy…")
        self._przycisk_ewidencja.clicked.connect(self._dodaj_ewidencje)
        self._przycisk_ekwiwalent = QPushButton("+ Ekwiwalent za urlop…")
        self._przycisk_ekwiwalent.clicked.connect(self._dodaj_ekwiwalent)
        self._przycisk_usun_liste = QPushButton("Usuń roboczą listę…")
        self._przycisk_usun_liste.clicked.connect(self._usun_liste)
        self._przycisk_usun_pozycje = QPushButton("Usuń pozycję…")
        self._przycisk_usun_pozycje.clicked.connect(self._usun_pozycje)
        self._przycisk_rodzaj_pozycji = QPushButton("Rodzaj umowy pozycji…")
        self._przycisk_rodzaj_pozycji.clicked.connect(self._rodzaj_pozycji)
        self._przycisk_autorskie_pozycji = QPushButton("Brutto z praw autorskich…")
        self._przycisk_autorskie_pozycji.clicked.connect(self._autorskie_pozycji)
        self._przycisk_podstawa_chorobowa = QPushButton("Podstawa chorobowa pozycji…")
        self._przycisk_podstawa_chorobowa.clicked.connect(self._podstawa_chorobowa)
        self._przycisk_przelicz = QPushButton("Przelicz listę…")
        self._przycisk_przelicz.clicked.connect(self._przelicz)
        self._przycisk_przelicz_fp = QPushButton("Przelicz FP i FGŚP…")
        self._przycisk_przelicz_fp.clicked.connect(self._przelicz_fp)

        pasek_list = RzadZawijany()
        pasek_list.addWidget(self._przycisk_nowa)
        pasek_list.addWidget(self._przycisk_zatwierdz)
        pasek_list.addWidget(self._przycisk_przelicz)
        pasek_list.addWidget(self._przycisk_przelicz_fp)
        pasek_list.addWidget(self._przycisk_przekazanie_ppk)
        pasek_list.addWidget(self._przycisk_zaksieguj)
        pasek_list.addWidget(self._przycisk_usun_liste)

        pasek_pozycji = RzadZawijany()
        pasek_pozycji.addWidget(self._przycisk_pozycja)
        pasek_pozycji.addWidget(self._przycisk_ewidencja)
        pasek_pozycji.addWidget(self._przycisk_usun_pozycje)
        pasek_pozycji.addWidget(self._przycisk_rodzaj_pozycji)
        pasek_pozycji.addWidget(self._przycisk_autorskie_pozycji)
        pasek_pozycji.addWidget(self._przycisk_podstawa_chorobowa)
        pasek_pozycji.addWidget(self._przycisk_nieobecnosc)
        pasek_pozycji.addWidget(self._przycisk_ekwiwalent)

        kafelki = QHBoxLayout()
        kafelki.setSpacing(styl.ODSTEP_M)
        for kafelek in (self._kafelek_list, self._kafelek_robocze, self._kafelek_zatwierdzone):
            kafelki.addWidget(kafelek)

        karta_list = Karta("Listy płac")
        karta_list.dodaj(_owin(pasek_list))
        karta_list.dodaj(self._tabela_list)
        karta_list.dodaj(self._werdykt_list)

        karta_pozycji = Karta("Pozycje wybranej listy")
        karta_pozycji.dodaj(_owin(pasek_pozycji))
        karta_pozycji.dodaj(self._tabela_pozycji)
        karta_pozycji.dodaj(self._werdykt_pozycji)

        karta_wydruku = Karta("Wydruk listy")
        karta_wydruku.dodaj(self._wydruk)

        # Ekran bywa wyższy niż okno, więc treść przewija się w pionie.
        uklad_tresci = uklad_przewijany(self)
        uklad_tresci.setSpacing(styl.ODSTEP_L)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addLayout(kafelki)
        uklad_tresci.addWidget(karta_list)
        uklad_tresci.addWidget(karta_pozycji)
        uklad_tresci.addWidget(karta_wydruku)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (
            _POL_LISTY,
            _POL_UMOWY,
            _POL_POZYCJE,
            _POL_WYDRUK,
            _POL_UTWORZ,
            _POL_DODAJ_POZYCJE,
            _POL_DODAJ_NIEOBECNOSC,
            _POL_DODAJ_EWIDENCJE,
            _POL_DODAJ_EKWIWALENT,
            _POL_ZATWIERDZ,
            _POL_PRZEKAZANIE_PPK,
            _POL_ZAKSIEGUJ,
            _POL_USUN_LISTE,
            _POL_USUN_POZYCJE,
            _POL_RODZAJ_POZYCJI,
            _POL_AUTORSKIE_POZYCJI,
            _POL_PODSTAWA_CHOROBOWA,
            _POL_PRZELICZ_PODGLAD,
            _POL_PRZELICZ_ZATWIERDZ,
            _POL_PRZELICZ_FP,
        ):
            router.zarejestruj(id_polecenia, self._blad)

        # Dopiero TERAZ, po `connect`/rejestracji routera — jak w pozostałych ekranach.
        self._pokaz()

    def showEvent(self, zdarzenie) -> None:  # noqa: N802 — nazwa Qt
        super().showEvent(zdarzenie)
        # Umowy i listy czytane przy KAŻDYM pokazaniu: umowa dopisana w kartotece płacowej ma być w
        # „+ Dodaj pozycję” bez restartu. Odczyt z `__init__` zostaje, bo ekran bywa budowany ukryty.
        self._pokaz()

    # --- pobieranie danych ---

    def _pokaz(self) -> None:
        self._oczekiwane = {_POL_LISTY, _POL_UMOWY}
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_LISTY, polecenia.lista_list_plac_ze_stanem)
        self._kontekst.wyslij(self._watek, _POL_UMOWY, polecenia.lista_umow_placowych)

    def _czytaj_wybrana(self) -> None:
        """Pozycje i wydruk wybranej listy. Bez wybranej listy tabele są puste."""
        # Pozycje poprzedniej listy znikają od razu: zaznaczenie wskazuje wiersz w `_pozycje`, a odczyt nowej listy
        # może jeszcze nie wrócić. Stara pozycja nie może wtedy trafić do usunięcia.
        self._pozycje = ()
        self._tabela_pozycji.setRowCount(0)
        lista = self._zaznaczona_lista()
        if lista is None:
            self._werdykt_pozycji.setText("")
            self._wydruk.setPlainText("")
            return
        self._oczekiwane.update({_POL_POZYCJE, _POL_WYDRUK})
        self._kontekst.wyslij(
            self._watek, _POL_POZYCJE, polecenia.pozycje_listy_plac, lista_id=lista.id
        )
        self._kontekst.wyslij(
            self._watek, _POL_WYDRUK, polecenia.wydruk_listy_plac, lista_id=lista.id
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        # Zlecenie w locie z opuszczonego podmiotu nie wróci tutaj (`przyjmij`
        # je odrzuci), więc zasłona zdejmowana jest jawnie, zanim ruszy ponowne
        # wczytanie. Wzorzec: `kartoteka_placowa.py::_podmiot_zmieniony`.
        self._zaslona.ukryj()
        self._oczekiwane.clear()
        self._listy = ()
        self._stany = {}
        self._pozycje = ()
        self._umowy = ()
        self._wyczysc_widoki()
        self._pokaz()

    def _wyczysc_widoki(self) -> None:
        # Czyszczenie tabel zmienia zaznaczenie; sygnały modelu są wyłączone, żeby
        # nie uruchomić odczytu dla listy, której już nie ma.
        model = self._tabela_list.selectionModel()
        model.blockSignals(True)
        self._tabela_list.setRowCount(0)
        model.blockSignals(False)
        self._tabela_pozycji.setRowCount(0)
        self._werdykt_list.setText("")
        self._werdykt_pozycji.setText("")
        self._wydruk.setPlainText("")
        for kafelek in (self._kafelek_list, self._kafelek_robocze, self._kafelek_zatwierdzone):
            kafelek.ustaw_nieznana()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_PRZELICZ_PODGLAD:
            if not self._oczekiwane:
                self._ustaw_zajety(False)
            self._pokaz_przeliczenie(wynik)  # type: ignore[arg-type]
            return
        if id_polecenia == _POL_PRZELICZ_FP:
            QMessageBox.information(
                self, "Przeliczenie FP i FGŚP", f"Dopisano składki FP, FS i FGŚP {wynik} pozycjom listy płac."
            )
            self._pokaz()
            return
        if id_polecenia == _POL_PRZELICZ_ZATWIERDZ:
            zapis: WynikPrzeliczeniaListy = wynik  # type: ignore[assignment]
            tekst = "\n".join((*zapis.linie(), *zapis.uwagi))
            if zapis.uwagi:
                QMessageBox.warning(self, "Przeliczenie listy płac", tekst)
            else:
                QMessageBox.information(self, "Przeliczenie listy płac", tekst)
            self._pokaz()
            return
        if id_polecenia == _POL_LISTY:
            self._pokaz_listy(wynik)  # type: ignore[arg-type]
            self._oczekiwane.discard(_POL_LISTY)
            self._czytaj_wybrana()
        elif id_polecenia == _POL_UMOWY:
            self._umowy = wynik  # type: ignore[assignment]
            self._oczekiwane.discard(_POL_UMOWY)
            self._pokaz_pozycje()
        elif id_polecenia == _POL_POZYCJE:
            self._pozycje = wynik  # type: ignore[assignment]
            self._oczekiwane.discard(_POL_POZYCJE)
            self._pokaz_pozycje()
        elif id_polecenia == _POL_WYDRUK:
            self._wydruk.setPlainText(wynik)  # type: ignore[arg-type]
            self._oczekiwane.discard(_POL_WYDRUK)
        elif id_polecenia in (
            _POL_UTWORZ,
            _POL_DODAJ_POZYCJE,
            _POL_DODAJ_NIEOBECNOSC,
            _POL_DODAJ_EWIDENCJE,
            _POL_DODAJ_EKWIWALENT,
            _POL_ZATWIERDZ,
            _POL_PRZEKAZANIE_PPK,
            _POL_ZAKSIEGUJ,
            _POL_USUN_LISTE,
            _POL_USUN_POZYCJE,
            _POL_RODZAJ_POZYCJI,
            _POL_AUTORSKIE_POZYCJI,
            _POL_PODSTAWA_CHOROBOWA,
        ):
            # Zapis przeładowuje listy, umowy i wybraną listę; zasłona zdejmie się po nich.
            if id_polecenia == _POL_DODAJ_POZYCJE:
                # Uwagi bez odmowy (np. zero wpłat PPK 55+ bez wniosku) wracają w wyniku, więc okno je pokazuje.
                uwagi: tuple[str, ...] = wynik.uwagi  # type: ignore[attr-defined]
                if uwagi:
                    QMessageBox.information(self, "Pozycja listy płac", "\n".join(uwagi))
            if id_polecenia in (_POL_ZATWIERDZ, _POL_USUN_LISTE, _POL_USUN_POZYCJE):
                # Zapis jest zrobiony. Uwagi w wyniku (plik DRA, korekta PIT-11) to ostrzeżenia, a nie odmowa.
                assert isinstance(wynik, WynikZmiany)
                if wynik.uwagi:
                    tytul = "Zatwierdzenie listy płac" if id_polecenia == _POL_ZATWIERDZ else "Plik DRA"
                    QMessageBox.warning(self, tytul, "\n".join(wynik.uwagi))
            if id_polecenia == _POL_DODAJ_NIEOBECNOSC:
                _pokaz_wynik_nieobecnosci(self, wynik)  # type: ignore[arg-type]
            if id_polecenia == _POL_DODAJ_EKWIWALENT:
                _pokaz_wynik_ekwiwalentu(self, wynik)  # type: ignore[arg-type]
            if id_polecenia == _POL_DODAJ_EWIDENCJE:
                QMessageBox.information(
                    self,
                    "Ewidencja czasu pracy",
                    "Ewidencja czasu pracy zapisana na tej liście. Godziny wpisuje płatnik, program ich nie wylicza.",
                )
            if id_polecenia == _POL_UTWORZ and isinstance(wynik, int):
                self._zaznacz_po_utworzeniu = wynik
            self._pokaz()
            return
        if not self._oczekiwane:
            self._ustaw_zajety(False)

    def _pokaz_listy(self, pary: list[tuple[ListaPlac, str]]) -> None:
        listy = tuple(lista for lista, _stan in pary)
        self._stany = {lista.id: stan for lista, stan in pary}
        poprzednia = self._zaznaczona_lista()
        zaznacz_id = self._zaznacz_po_utworzeniu if self._zaznacz_po_utworzeniu is not None else (
            None if poprzednia is None else poprzednia.id
        )
        self._zaznacz_po_utworzeniu = None
        model = self._tabela_list.selectionModel()
        model.blockSignals(True)
        self._listy = listy
        self._tabela_list.setRowCount(len(listy))
        for i, lista in enumerate(listy):
            kolumny = (
                lista.numer or str(lista.id),
                lista.miesiac_naleznosci,
                lista.data_wyplaty.isoformat(),
                _status_tekst(lista),
                _data_tekst(lista.zatwierdzono_dnia),
                self._stany.get(lista.id, "—"),
            )
            for kolumna, tekst in enumerate(kolumny):
                self._tabela_list.setItem(i, kolumna, QTableWidgetItem(tekst))
        # Zaznaczenie wraca na tę samą listę, jeśli nadal istnieje; inaczej pierwsza od góry
        # (lista jest sortowana od najnowszej).
        self._tabela_list.clearSelection()
        wiersz = next((i for i, l in enumerate(listy) if l.id == zaznacz_id), 0)
        if listy:
            self._tabela_list.selectRow(wiersz)
        model.blockSignals(False)

        self._kafelek_list.ustaw(str(len(listy)))
        self._kafelek_robocze.ustaw(str(sum(1 for l in listy if l.status == STATUS_ROBOCZY)))
        self._kafelek_zatwierdzone.ustaw(str(sum(1 for l in listy if l.status == STATUS_ZATWIERDZONA)))
        self._werdykt_list.setText(
            ""
            if listy
            else (
                "Brak list płac. Dodaj listę przyciskiem „+ Nowa lista…”; kwoty liczy program, "
                "a wydruk pochodzi z bazy."
            )
        )
        self._odswiez_przyciski()

    def _osoba_pozycji(self, pozycja: PozycjaListy) -> str:
        umowa = next((u for u in self._umowy if u.id == pozycja.umowa_id), None)
        return f"{umowa.imie} {umowa.nazwisko}" if umowa is not None else f"umowa nr {pozycja.umowa_id}"

    def _pokaz_pozycje(self) -> None:
        """Tabela pozycji wybranej listy. Woła się po odczycie pozycji i po odczycie umów,
        bo nazwisko osoby bierze się z umów: kolejność wyników nie jest gwarantowana."""
        umowy = {u.id: u for u in self._umowy}
        pozycje = self._pozycje
        self._tabela_pozycji.setRowCount(len(pozycje))
        for i, p in enumerate(pozycje):
            umowa = umowy.get(p.umowa_id)
            kolumny = (
                str(p.id),
                self._osoba_pozycji(p),
                _rodzaj_pozycji_tekst(p),
                p.kod_tytulu or "—",
                formatuj_kwote(p.brutto),
                formatuj_kwote(p.zdrowotna),
                formatuj_kwote(p.zaliczka),
                formatuj_kwote(p.netto),
                formatuj_kwote(p.naleznosc_od_uczestnika),
                formatuj_kwote(p.koszt_pracodawcy),
                _data_tekst(p.data_rachunku),
            )
            for kolumna, tekst in enumerate(kolumny):
                self._tabela_pozycji.setItem(i, kolumna, QTableWidgetItem(tekst))
        lista = self._zaznaczona_lista()
        if lista is None or not pozycje:
            tekst = "" if lista is None else "Lista nie ma pozycji. Zatwierdzenie i księgowanie bez pozycji są odmową."
        elif any(p.skladki_fp_fgsp_nieznane for p in pozycje):
            tekst = (
                f"Składki FP, FS i FGŚP na liście nr {lista.numer or lista.id} są wpisane jako 0, bo ustawa budżetowa "
                "nie podaje stawek na ten rok. Koszt pracodawcy ich nie obejmuje. Przycisk „Przelicz FP i FGŚP” je dopisze."
            )
        else:
            tekst = ""
        self._werdykt_pozycji.setText(tekst)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._oczekiwane.clear()
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    # --- selekcja i stan przycisków ---

    def _zaznaczona_lista(self) -> ListaPlac | None:
        indeksy = self._tabela_list.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._listy[wiersz] if wiersz < len(self._listy) else None

    def _zaznaczona_pozycja(self) -> PozycjaListy | None:
        """Pozycja zaznaczona w tabeli. Liczy się tylko wtedy, gdy należy do zaznaczonej listy: pozycje poprzedniej
        listy mogą wisieć w `_pozycje`, dopóki odczyt nowej nie wróci."""
        lista = self._zaznaczona_lista()
        indeksy = self._tabela_pozycji.selectionModel().selectedRows()
        if lista is None or not indeksy:
            return None
        wiersz = indeksy[0].row()
        if wiersz >= len(self._pozycje):
            return None
        pozycja = self._pozycje[wiersz]
        return pozycja if pozycja.lista_plac_id == lista.id else None

    def _selekcja_zmieniona(self) -> None:
        self._odswiez_przyciski()
        self._czytaj_wybrana()

    def _odswiez_przyciski(self) -> None:
        lista = self._zaznaczona_lista()
        wolne = not self._zajety
        robocza = lista is not None and lista.status == STATUS_ROBOCZY
        zatwierdzona = lista is not None and lista.status == STATUS_ZATWIERDZONA
        self._przycisk_nowa.setEnabled(wolne)
        self._przycisk_pozycja.setEnabled(wolne and robocza)
        self._przycisk_nieobecnosc.setEnabled(wolne and robocza)
        self._przycisk_ewidencja.setEnabled(wolne and robocza)
        self._przycisk_ekwiwalent.setEnabled(wolne and robocza)
        self._przycisk_zatwierdz.setEnabled(wolne and robocza)
        self._przycisk_przelicz.setEnabled(wolne and robocza)
        # Przelicz FP i FGŚP tylko dla listy z pozycją bez składek (flaga), nie dla każdej niezaksięgowanej.
        przelicz_fp = False
        if lista is not None:
            ma_flage = any(p.skladki_fp_fgsp_nieznane for p in self._pozycje if p.lista_plac_id == lista.id)
            przelicz_fp = ma_flage and self._stany.get(lista.id) == STAN_NIE_ZAKSIEGOWANA
        self._przycisk_przelicz_fp.setEnabled(wolne and przelicz_fp)
        self._przycisk_usun_liste.setEnabled(wolne and robocza)
        pozycja = self._zaznaczona_pozycja()
        self._przycisk_usun_pozycje.setEnabled(wolne and robocza and pozycja is not None)
        self._przycisk_rodzaj_pozycji.setEnabled(wolne and pozycja is not None)
        self._przycisk_autorskie_pozycji.setEnabled(wolne and pozycja is not None)
        self._przycisk_podstawa_chorobowa.setEnabled(wolne and zatwierdzona and pozycja is not None)
        self._przycisk_przekazanie_ppk.setEnabled(wolne and zatwierdzona and lista is not None)
        # „Zaksięguj” tylko dla zatwierdzonej listy bez wpisu: drugie księgowanie jest odmową.
        self._przycisk_zaksieguj.setEnabled(
            wolne and zatwierdzona and lista is not None and self._stany.get(lista.id) == STAN_NIE_ZAKSIEGOWANA
        )

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._zajety = zajety
        self._odswiez_przyciski()
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    # --- akcje ---

    def _nowa_lista(self) -> None:
        dialog = _NowaListaDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        dane = dialog.dane()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_UTWORZ,
            polecenia.utworz_liste_plac,
            opis=f"Nowa lista płac za {dane['miesiac_tekst']}.",
            **dane,
        )

    def _dodaj_pozycje(self) -> None:
        lista = self._zaznaczona_lista()
        if lista is None or lista.status != STATUS_ROBOCZY:
            return
        dialog = _DodajPozycjeDialog(self._umowy, parent=self, opis_listy=_opis_listy(lista))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ_POZYCJE,
            polecenia.dodaj_pozycje_listy_plac,
            opis=f"Pozycja listy płac nr {lista.numer or lista.id}.",
            lista_id=lista.id,
            **dialog.dane(),
        )

    def _dodaj_nieobecnosc(self) -> None:
        lista = self._zaznaczona_lista()
        if lista is None or lista.status != STATUS_ROBOCZY:
            return
        dialog = _DodajNieobecnoscDialog(self._umowy, parent=self, opis_listy=_opis_listy(lista))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ_NIEOBECNOSC,
            polecenia.dodaj_nieobecnosc_listy_plac,
            opis=f"Nieobecność (331) na liście płac nr {lista.numer or lista.id}.",
            lista_id=lista.id,
            rodzaj=polecenia.RODZAJ_NIEOBECNOSCI_CHOROBA,
            **dialog.dane(),
        )

    def _dodaj_ewidencje(self) -> None:
        lista = self._zaznaczona_lista()
        if lista is None or lista.status != STATUS_ROBOCZY:
            return
        dialog = _DodajEwidencjeDialog(self._umowy, parent=self, opis_listy=_opis_listy(lista))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ_EWIDENCJE,
            polecenia.zapisz_ewidencje_czasu_pracy_listy,
            opis=f"Ewidencja czasu pracy na liście płac nr {lista.numer or lista.id}.",
            lista_id=lista.id,
            **dialog.dane(),
        )

    def _dodaj_ekwiwalent(self) -> None:
        lista = self._zaznaczona_lista()
        if lista is None or lista.status != STATUS_ROBOCZY:
            return
        dialog = _DodajEkwiwalentDialog(self._umowy, parent=self, opis_listy=_opis_listy(lista))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ_EKWIWALENT,
            polecenia.zapisz_ekwiwalent_urlopu_listy,
            opis=f"Ekwiwalent za urlop na liście płac nr {lista.numer or lista.id}.",
            lista_id=lista.id,
            **dialog.dane(),
        )

    def _przelicz(self) -> None:
        """Podgląd przeliczenia roboczej listy. Usługa niczego nie zapisuje; zatwierdzenie idzie z kodem z tego podglądu."""
        lista = self._zaznaczona_lista()
        if lista is None or lista.status != STATUS_ROBOCZY:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PRZELICZ_PODGLAD,
            polecenia.przelicz_liste_plac,
            opis=f"Podgląd przeliczenia listy płac nr {lista.numer or lista.id}.",
            lista_id=lista.id,
        )

    def _przelicz_fp(self) -> None:
        """Dopisuje FP, FS i FGŚP pozycjom bez stawki z ustawy budżetowej. Usługa zapisuje, netto i zaliczka zostają."""
        lista = self._zaznaczona_lista()
        if lista is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PRZELICZ_FP,
            polecenia.przelicz_fp_fgsp_listy,
            opis=f"Przeliczenie FP i FGŚP listy płac nr {lista.numer or lista.id}.",
            lista_id=lista.id,
        )

    def _pokaz_przeliczenie(self, plan: PlanPrzeliczeniaListy) -> None:
        """Plan z usługi w oknie. Zatwierdzenie wysyła kod z tego planu, więc zmiana stanu po podglądzie odmawia."""
        lista = next((l for l in self._listy if l.id == plan.lista_id), None)
        dialog = _PlanPrzeliczeniaDialog(plan, parent=self, opis_listy="" if lista is None else _opis_listy(lista))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PRZELICZ_ZATWIERDZ,
            polecenia.zatwierdz_przeliczenie_listy_plac,
            opis=f"Zatwierdzenie przeliczenia listy płac nr {plan.lista_id}.",
            lista_id=plan.lista_id,
            kod=plan.kod,
        )

    def _zatwierdz(self) -> None:
        lista = self._zaznaczona_lista()
        if lista is None or lista.status != STATUS_ROBOCZY:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Zatwierdzenie listy",
            f"Zatwierdzić listę nr {lista.numer or lista.id} za {lista.miesiac_naleznosci}? "
            "Po zatwierdzeniu pozycje się nie zmienią, a kod tytułu każdej umowy zostanie "
            "przybity z kartoteki na dzień zatwierdzenia.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZATWIERDZ,
            polecenia.zatwierdz_liste_plac,
            opis=f"Zatwierdzenie listy płac nr {lista.numer or lista.id}.",
            lista_id=lista.id,
        )

    def _usun_liste(self) -> None:
        lista = self._zaznaczona_lista()
        if lista is None or lista.status != STATUS_ROBOCZY:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Usunięcie roboczej listy",
            f"Usunąć roboczą listę nr {lista.numer or lista.id} za {lista.miesiac_naleznosci} razem z pozycjami? "
            "Tego nie cofnie program. Zatwierdzonej listy program nie usuwa.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_LISTE,
            polecenia.usun_liste_plac,
            opis=f"Usunięcie roboczej listy płac nr {lista.numer or lista.id}.",
            lista_id=lista.id,
        )

    def _usun_pozycje(self) -> None:
        lista = self._zaznaczona_lista()
        pozycja = self._zaznaczona_pozycja()
        if lista is None or lista.status != STATUS_ROBOCZY or pozycja is None:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Usunięcie pozycji",
            f"Usunąć pozycję nr {pozycja.id} ({self._osoba_pozycji(pozycja)}, "
            f"brutto {formatuj_kwote(pozycja.brutto)} zł) z listy nr {lista.numer or lista.id}? "
            "Późniejsza pozycja tej osoby na tej liście musi zniknąć pierwsza, bo jej KUP i pomniejszenie "
            "liczono z tej pozycji.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_POZYCJE,
            polecenia.usun_pozycje_listy_plac,
            opis=f"Usunięcie pozycji nr {pozycja.id} z listy płac nr {lista.numer or lista.id}.",
            pozycja_id=pozycja.id,
        )

    def _rodzaj_pozycji(self) -> None:
        """Wpisuje albo poprawia rodzaj umowy pozycji. Odmowę (rodzaj z chwili naliczenia, ryczałt) mówi usługa, ta sama co CLI i strona."""
        lista = self._zaznaczona_lista()
        pozycja = self._zaznaczona_pozycja()
        if lista is None or pozycja is None:
            return
        etykiety = {etykieta: kod for kod, etykieta in _RODZAJE.items()}
        wybor, zatwierdzono = QInputDialog.getItem(
            self,
            "Rodzaj umowy pozycji",
            f"Rodzaj umowy pozycji nr {pozycja.id} z dokumentów z chwili naliczenia. Kwot pozycji to nie zmienia.",
            [_WYBIERZ_RODZAJ, *etykiety],
            0,
            False,
        )
        if not zatwierdzono:
            return
        if wybor == _WYBIERZ_RODZAJ:
            QMessageBox.warning(
                self,
                "Rodzaj umowy pozycji",
                f"Wybierz rodzaj umowy pozycji nr {pozycja.id}. Bez wyboru program nic nie zapisuje.",
            )
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_RODZAJ_POZYCJI,
            polecenia.ustaw_rodzaj_pozycji_listy_plac,
            opis=f"Rodzaj umowy pozycji nr {pozycja.id} na liście płac nr {lista.numer or lista.id}.",
            pozycja_id=pozycja.id,
            rodzaj=etykiety[wybor],
        )

    def _autorskie_pozycji(self) -> None:
        """Wpisuje brutto z praw autorskich pozycji z KUP bez tej kwoty (pozycja sprzed migracji 0343). Ta sama usługa co CLI i strona."""
        lista = self._zaznaczona_lista()
        pozycja = self._zaznaczona_pozycja()
        if lista is None or pozycja is None:
            return
        kwota, zatwierdzono = QInputDialog.getText(
            self,
            "Brutto z praw autorskich",
            f"Brutto z praw autorskich pozycji nr {pozycja.id} z dokumentów (zł, z groszami). Kwot wynagrodzenia "
            "pozycji to nie zmienia; nie może być większe od brutto pozycji.",
        )
        if not zatwierdzono:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_AUTORSKIE_POZYCJI,
            polecenia.ustaw_autorskie_pozycji_listy_plac,
            opis=f"Brutto z praw autorskich pozycji nr {pozycja.id} na liście płac nr {lista.numer or lista.id}.",
            pozycja_id=pozycja.id,
            kwota_tekst=kwota,
        )

    def _podstawa_chorobowa(self) -> None:
        """Wpisuje podstawę chorobową pozycji zatwierdzonej listy, która jej nie ma (sprzed migracji 0476). Odmowę (ponad
        limit, niezgodna ze składką) mówi usługa, ta sama co CLI i strona."""
        lista = self._zaznaczona_lista()
        pozycja = self._zaznaczona_pozycja()
        if lista is None or pozycja is None:
            return
        podstawa, zatwierdzono = QInputDialog.getText(
            self,
            "Podstawa chorobowa pozycji",
            f"Podstawa chorobowa pozycji nr {pozycja.id} z dokumentów płatnika (zł, z groszami). Program sprawdzi ją "
            "z podstawą społeczną, limitem 250 % i składką zapisaną przy pozycji; kwot listy nie zmienia.",
        )
        if not zatwierdzono:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PODSTAWA_CHOROBOWA,
            polecenia.ustaw_podstawe_chorobowej_pozycji,
            opis=f"Podstawa chorobowa pozycji nr {pozycja.id} na liście płac nr {lista.numer or lista.id}.",
            pozycja_id=pozycja.id,
            podstawa_tekst=podstawa,
        )

    def _przekazanie_ppk(self) -> None:
        lista = self._zaznaczona_lista()
        if lista is None or lista.status != STATUS_ZATWIERDZONA:
            return
        tekst, zatwierdzono = QInputDialog.getText(
            self,
            "Przekazanie wpłat PPK",
            f"Dzień przekazania wpłat PPK listy nr {lista.numer or lista.id} (RRRR-MM-DD). Przychód PPK "
            "wchodzi do listy z wypłatą w miesiącu przekazania.",
        )
        if not zatwierdzono or not tekst.strip():
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PRZEKAZANIE_PPK,
            polecenia.ustaw_przekazanie_ppk_listy,
            opis=f"Przekazanie wpłat PPK listy płac nr {lista.numer or lista.id}.",
            lista_id=lista.id,
            data_tekst=tekst.strip(),
        )

    def _zaksieguj(self) -> None:
        lista = self._zaznaczona_lista()
        if lista is None or lista.status != STATUS_ZATWIERDZONA or self._stany.get(lista.id) != STAN_NIE_ZAKSIEGOWANA:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Zaksięgowanie listy",
            f"Zaksięgować listę nr {lista.numer or lista.id} za {lista.miesiac_naleznosci}? "
            "Księgowanie tworzy wpis KPiR albo dekret i nie da się go powtórzyć.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAKSIEGUJ,
            polecenia.zaksieguj_liste_plac,
            opis=f"Zaksięgowanie listy płac nr {lista.numer or lista.id}.",
            lista_id=lista.id,
        )
