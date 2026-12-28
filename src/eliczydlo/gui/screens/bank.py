"""Ekran „Rozliczenie miesiąca — Bank", trzeci
zbudowany po Kontroli i Dokumentach — `_problemy_bank` w `uslugi.
rozliczenie` zakłada `cel_nawigacji="Bank"` od dawna, zanim ten ekran
istniał.

## Rozstrzyganie pojedynczej pozycji

Pierwsza wersja tego ekranu świadomie NIE dorobiła przycisku
„Rozstrzygnij" dla `do_przejrzenia` — `bank.dopasowanie` umiało wtedy
tylko POLICZYĆ nierozliczone (`pozycje_nierozliczone`, czysty odczyt) i
dopasować WSZYSTKO naraz (`dopasuj_wszystkie`), bez żadnej funkcji do
ręcznego rozstrzygnięcia JEDNEJ niepewnej pozycji. Wymyślenie przycisku
bez funkcji pod spodem byłoby blokadą z drogą donikąd (ten sam błąd,
któremu poświęcone jest dla dokumentów) — więc zgłoszone
jako zamiast obejścia w GUI.

Warstwa usług ma to dziś: `uslugi.bank.zatwierdz_dopasowanie` (dopasuj
do KONKRETNEJ, wskazanej przez właściciela faktury sprzedaży albo
zakupu) i `uslugi.bank.oznacz_bez_dopasowania` (żaden kandydat nie
pasuje). Ekran dostaje więc DRUGĄ mutację obok „Dopasuj automatycznie":
tabela „Do ręcznego rozstrzygnięcia" (wynik ostatniego automatycznego
dopasowania, ten sam `WierszDoPrzejrzenia`, który wcześniej ginął w
oknie komunikatu) plus przycisk „Rozstrzygnij…" otwierający okno z
TRZEMA równoprawnymi opcjami — dopasuj do sprzedaży, dopasuj do zakupu,
brak dopasowania. Trzecia opcja NIE jest schowana pod „więcej" ani
rezygnacją z okna: to jest pełnoprawna (patrz
docstring `uslugi.bank.oznacz_bez_dopasowania` — bez zapisu pozycja
wracałaby do przejrzenia w nieskończoność), więc ma dokładnie tyle samo
miejsca na ekranie co pozostałe dwie.

Odmowy `bank.pozycja_juz_rozstrzygnieta`/`bank.nieznana_pozycja_wyciagu`
(`eliczydlo.bledy`) przechodzą przez adaptery w
`gui.polecenia` bez zmian — ten ekran łapie je tak samo jak każdy inny
błąd domenowy, przez `router_bledow`/`_blad`/`pokaz_blad_domenowy`.
Pierwsza pozycja rozstrzygnięta w dwóch oknach naraz (albo z CLI w
międzyczasie) jest sytuacją normalną, nie awarią — komunikat, nie
wywrotka.

Lista „Do ręcznego rozstrzygnięcia" pochodzi WYŁĄCZNIE z ostatniego
przebiegu „Dopasuj automatycznie" — `bank.dopasowanie` nie ma dziś
osobnego czystego odczytu samych `do_przejrzenia` (tylko mutujące
`dopasuj_wszystkie` je liczy), więc ekran nie zgaduje tej listy z
niczego innego. Po rozstrzygnięciu jednej pozycji ekran odświeża stan i
listę nierozliczonych (`_pokaz`) oraz zdejmuje wiersz z lokalnej listy
do przejrzenia — nie woła ponownie „Dopasuj automatycznie" tylko po to,
żeby odświeżyć widok (druga mutacja bez powodu).

## Import wyciągów

Wczytanie NOWYCH danych, a nie rozwiązanie pozycji z kroku 2 (`bank_nierozliczona_
pozycja` mówi „bank dopasuj", nie „zaimportuj wyciąg"). Pasek nad tabelą
nierozliczonych ma dwa przyciski: „Importuj wyciąg CSV…" (`polecenia.importuj_csv_wyciagu`,
numer rachunku wpisuje człowiek) i „Importuj wyciąg MT940…" (`polecenia.importuj_mt940_wyciagu`,
rachunek jest w nagłówku pliku). W trybie zdalnym plik idzie bajtami, a serwer zapisuje
kopię oryginału tak jak strona."""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bank.dopasowanie import (
    ParaBezRoznicyKursowej,
    PozycjaNierozliczona,
    WierszDoPrzejrzenia,
    ZaplataBezDatyZlecenia,
    ZaplataBezZnacznikaMpp,
)
from eliczydlo.bank.reguly import (
    RODZAJE_WPLAT_ZATWIERDZANE,
    RODZAJE_WPLAT_ZUS,
    PominietaPozycja,
    PropozycjaWpisu,
    Regula,
)
from eliczydlo.bank.salda import RozjazdSalda
from eliczydlo.bledy import BankError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.uklady import PoleWyboruZawijane, napis_zawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.bank import (
    DecyzjaPropozycji,
    WierszDoPoprawy,
    WynikDopasowania,
    WynikImportu,
    WynikPoprawyRoznicy,
    WynikRozstrzygniecia,
    WynikZatwierdzeniaPropozycji,
    czy_blad_eksportu,
    zdanie_o_mozliwych_duplikatach,
)
from eliczydlo.uslugi.ksiegi_dokumenty import WynikDomkniecia, prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.rozliczenie import Problem, StanRozliczenia, liczebnik

_POL_STAN = "bank_stan"
_POL_NIEROZLICZONE = "bank_nierozliczone"
_POL_DOPASUJ = "bank_dopasuj"
_POL_ROZSTRZYGNIJ = "bank_rozstrzygnij"
_POL_ROZDZIEL = "bank_rozdziel"
_POL_COFNIJ_PRZYPISANIE = "bank_cofnij_przypisanie"
_POL_DOMKNIJ = "bank_domknij_rozrachunki"
_POL_ZALICZKA = "bank_zaliczka_z_wyciagu"
_POL_ROZLICZ = "bank_rozlicz_rozrachunek"
_POL_COFNIJ_ROZLICZENIE = "bank_cofnij_rozliczenie"
_POL_PROPOZYCJE = "bank_propozycje"
_POL_ZATWIERDZ = "bank_zatwierdz_propozycje"
_POL_ODRZUC = "bank_odrzucz_propozycje"
_POL_DECYZJE = "bank_decyzje_propozycji"
_POL_POMINIETE = "bank_pominiete_propozycje"
_POL_COFNIJ = "bank_cofnij_decyzje_propozycji"
_POL_ROZDZIEL_ZAKUPU = "bank_rozdziel_zakupu"
_POL_COFNIJ_ROZDZIAL_ZAKUPU = "bank_cofnij_rozdzial_zakupu"
_POL_COFNIJ_BRAK = "bank_cofnij_brak"
_POL_SALDA = "bank_salda"
_POL_ROZSTRZYGNIJ_SALDA = "bank_rozstrzygnij_salde"
_POL_REGULY = "bank_reguly"
_POL_REGULA_DODAJ = "bank_regula_dodaj"
_POL_REGULA_USUN = "bank_regula_usun"
_POL_IMPORT_CSV = "bank_import_csv"
_POL_IMPORT_MT940 = "bank_import_mt940"
_POL_EKSPORT_WYCIAGOW = "bank_eksport_wyciagow"
_POL_ZAPLATY_BEZ_DATY = "bank_zaplaty_bez_daty"
_POL_DATA_ZLECENIA = "bank_data_zlecenia"
_POL_ROZNICE = "bank_roznice"
_POL_ROZNICA_POPRAW = "bank_roznica_popraw"
_POL_ZNACZNIK_MPP = "bank_znacznik_mpp"
# Rozstrzygnięcia, których wynik niesie ostrzeżenia (`WynikRozstrzygniecia.ostrzezenia`) i pokazuje je okno.
_POL_Z_OSTRZEZENIAMI = frozenset(
    {
        _POL_ROZSTRZYGNIJ,
        _POL_ROZDZIEL,
        _POL_ROZDZIEL_ZAKUPU,
        _POL_COFNIJ_PRZYPISANIE,
        _POL_COFNIJ_ROZDZIAL_ZAKUPU,
        _POL_DATA_ZLECENIA,
        _POL_ZNACZNIK_MPP,
    }
)
_POL_ZAPLATY_BEZ_MPP = "bank_zaplaty_bez_mpp"
_POL_PARY_BEZ_ROZNICY = "bank_pary_bez_roznicy"
_POL_UZUPELNIJ_ROZNICE = "bank_uzupelnij_roznice"
_POL_MPP_ROZSTRZYGNIJ = "bank_mpp_rozstrzygnij"
_POL_MPP_COFNIJ = "bank_mpp_cofnij"
#: Rodzaje rozstrzygnięcia zapłaty poza MPP: etykieta w oknie i wartość, którą przyjmuje usługa (jak CLI i strona).
_RODZAJE_MPP_OKNO: tuple[tuple[str, str], ...] = (
    ("Koszt skorygowany (ta płatność)", "koszt_skorygowany"),
    ("Dostawca rozliczył VAT (cała faktura)", "dostawca_rozliczyl_vat"),
)

_KOLUMNY_PROBLEMOW = ("Priorytet", "Nr dokumentu", "Problem", "Działanie")
_KOLUMNY_NIEROZLICZONE = ("Data waluty", "Kwota", "Opis")
_KOLUMNY_BEZ_DATY = ("Data waluty", "Kwota", "Opis", "Faktura zakupu")
_KOLUMNY_ROZNIC = ("Wiersz", "Faktura", "Data zapłaty", "Pokryte w walucie faktury")
_KOLUMNY_BEZ_MPP = ("Data waluty", "Kwota", "Opis", "Faktura zakupu")
_KOLUMNY_PARY_BEZ_ROZNICY = ("Pozycja", "Data waluty", "Kwota", "Faktura", "Waluta")
_KOLUMNY_DO_PRZEJRZENIA = ("Kwota", "Opis", "Podpowiedź programu")
_KOLUMNY_PROPOZYCJI = ("Data", "Kwota", "Opis", "Propozycja")
_KOLUMNY_DECYZJI = ("Data", "Kwota", "Opis", "Decyzja", "Wpłata")
_KOLUMNY_REGUL = ("Wzorzec", "Rodzaj", "Etykieta")
_KOLUMNY_SALD = ("Wyciąg", "Rachunek", "Różnica")
_RODZAJE_WPLAT_DLG = ("", *RODZAJE_WPLAT_ZATWIERDZANE)
_RODZAJE_REGUL_DLG = ("prowizja", "podatek", "zus")


def _etykieta_propozycji(p: PropozycjaWpisu) -> str:
    okres = p.okres if p.okres is not None else "okres nieznany"
    rodzaj = p.rodzaj_wplaty if p.rodzaj_wplaty is not None else "rodzaj wpłaty do wyboru"
    return f"{p.rodzaj}, {okres}, {rodzaj}"


def _etykieta_decyzji(d: DecyzjaPropozycji) -> str:
    if d.decyzja == "odrzucona":
        return "odrzucona"
    rodzaje = ", ".join(w.rodzaj for w in d.wplaty) or "bez wpłaty"
    return f"zatwierdzona: {rodzaje}, okres {d.okres or 'nieznany'}"


def _etykieta_wplaty_decyzji(d: DecyzjaPropozycji) -> str:
    if not d.wplaty:
        return "brak wpłaty"
    return "; ".join(
        f"wpłata {w.wplata_id} {w.rodzaj} ({'utworzona' if w.utworzona else 'dowiązana'})" for w in d.wplaty
    )


class _DialogZatwierdzeniaPropozycji(QDialog):
    """Zatwierdzenie propozycji wpisu: pokaż twardą cechę i kwotę, pozwól
    POPRAWIĆ okres/rodzaj wpłaty/datę, gdy tytuł był niejednoznaczny. Bez
    poprawiania właściciel nie da się oszukać — pole puste znaczy „z
    propozycji", a program i tak odmówi zapisu wpłaty bez okresu."""

    def __init__(self, propozycja: PropozycjaWpisu, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Zatwierdź propozycję #{propozycja.pozycja_id}")

        opis = QLabel(
            f"{propozycja.rodzaj} — {propozycja.kwota} zł z {propozycja.data_wplaty}\n"
            f"Tytuł: {propozycja.opis}"
        )
        opis.setWordWrap(True)
        etykieta = QLabel(propozycja.uzasadnienie)
        etykieta.setWordWrap(True)

        etykieta_rodzaj = QLabel("Rodzaj wpłaty („z propozycji” = bez korekty):")
        self._rodzaj = QComboBox()
        for r in _RODZAJE_WPLAT_DLG:
            self._rodzaj.addItem(r or "z propozycji")

        etykieta_okres = QLabel("Okres wpłaty RRRR-MM (pusty = z propozycji):")
        self._okres = QLineEdit(propozycja.okres or "")

        etykieta_data = QLabel("Data wpłaty RRRR-MM-DD (pusta = z propozycji):")
        self._data = QLineEdit(propozycja.data_wplaty)

        # Prowizja tylko klasyfikuje: nie tworzy wpłaty, więc korekty są ukryte.
        self._prowizja = propozycja.rodzaj == "prowizja"
        etykieta_prowizja = QLabel(
            "Zatwierdzenie zapisze tylko klasyfikację prowizji: nie tworzy wpłaty ani wpisu w KPiR."
        )
        etykieta_prowizja.setWordWrap(True)
        etykieta_prowizja.setVisible(self._prowizja)
        for korekta in (etykieta_rodzaj, self._rodzaj, etykieta_okres, self._okres, etykieta_data, self._data):
            korekta.setVisible(not self._prowizja)

        # Przelew ZUS: kwota każdego rodzaju składki z przelewu. Suma musi równać się przelewowi, bez wartości domyślnej.
        zus = propozycja.rodzaj == "zus"
        etykieta_kwota = QLabel(
            "Podział przelewu na składki (wymagany; suma kwot musi równać się całemu przelewowi, "
            "puste pole znaczy, że tej składki nie ma w przelewie):"
        )
        etykieta_kwota.setWordWrap(True)
        etykieta_kwota.setVisible(zus)
        self._pola_podzialu: dict[str, QLineEdit] = {}
        for rodzaj in RODZAJE_WPLAT_ZUS:
            pole = QLineEdit("")
            pole.setPlaceholderText("np. 314,96")
            pole.setVisible(zus)
            self._pola_podzialu[rodzaj] = pole

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(opis)
        uklad.addWidget(etykieta)
        uklad.addWidget(etykieta_rodzaj)
        uklad.addWidget(self._rodzaj)
        uklad.addWidget(etykieta_okres)
        uklad.addWidget(self._okres)
        uklad.addWidget(etykieta_data)
        uklad.addWidget(self._data)
        uklad.addWidget(etykieta_prowizja)
        # Przelew ZUS podaje rodzaj w podziale składek, nie w polu rodzaju.
        for rodzajowe in (etykieta_rodzaj, self._rodzaj):
            rodzajowe.setVisible(propozycja.rodzaj == "podatek")
        uklad.addWidget(etykieta_kwota)
        for rodzaj, pole in self._pola_podzialu.items():
            etykieta_pola = QLabel(f"{rodzaj}:")
            etykieta_pola.setVisible(zus)
            uklad.addWidget(etykieta_pola)
            uklad.addWidget(pole)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        okres = self._okres.text().strip()
        if okres and not re.fullmatch(r"\d{4}-\d{2}", okres):
            QMessageBox.warning(self, "Nieprawidłowy okres", "Okres wpisz jako RRRR-MM albo zostaw pusty.")
            return
        data = self._data.text().strip()
        if data and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", data):
            QMessageBox.warning(self, "Nieprawidłowa data", "Datę wpisz jako RRRR-MM-DD albo zostaw pustą.")
            return
        self.accept()

    def korekty(self) -> dict[str, str | dict[str, str] | None]:
        if self._prowizja:
            return {"rodzaj_wplaty": None, "okres": None, "data_wplaty": None, "podzial": None}
        rodzaj = self._rodzaj.currentText()
        return {
            "rodzaj_wplaty": None if rodzaj == "z propozycji" else rodzaj,
            "okres": self._okres.text().strip() or None,
            "data_wplaty": self._data.text().strip() or None,
            "podzial": {rodzaj: pole.text().strip() for rodzaj, pole in self._pola_podzialu.items()},
        }


class _DialogRegulyTytulu(QDialog):
    """Dodanie reguły tytułu: znormalizowany fragment tytułu → rodzaj
    propozycji. Wzorzec jest wymagany; etykieta może zostać pusta."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dodaj regułę tytułu")

        etykieta_wzorca = QLabel("Wzorzec — fragment tytułu przelewu (bez wielkości liter):")
        self._wzorzec = QLineEdit()
        etykieta_rodzaju = QLabel("Rodzaj propozycji:")
        self._rodzaj = QComboBox()
        for r in _RODZAJE_REGUL_DLG:
            self._rodzaj.addItem(r)
        etykieta_nazwy = QLabel("Etykieta (opcjonalna):")
        self._etykieta = QLineEdit()

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(etykieta_wzorca)
        uklad.addWidget(self._wzorzec)
        uklad.addWidget(etykieta_rodzaju)
        uklad.addWidget(self._rodzaj)
        uklad.addWidget(etykieta_nazwy)
        uklad.addWidget(self._etykieta)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._wzorzec.text().strip():
            QMessageBox.warning(self, "Brak wzorca", "Podaj fragment tytułu przelewu.")
            return
        self.accept()

    def wartosci(self) -> tuple[str, str, str]:
        return (
            self._wzorzec.text().strip(),
            self._rodzaj.currentText(),
            self._etykieta.text().strip(),
        )


def _tytul_ostrzezenia(ostrzezenie: str) -> str:
    """Ostrzeżenie o niepowstałym pliku po zapisie idzie pod tytułem rozstrzygnięcia, a regułę różnicy kursowej zostawiamy
    pod „Różnica kursowa”."""
    return "Dopasowanie: do sprawdzenia" if czy_blad_eksportu(ostrzezenie) else "Różnica kursowa"


def _opis_kandydata(wiersz: WierszDoPrzejrzenia) -> str:
    kandydat = wiersz.kandydat
    if kandydat is None:
        return wiersz.powod_braku or "brak propozycji"
    # Id faktury idzie do opisu: pole „id” w oknie przyjmuje id, a nie numer.
    return f"faktura {kandydat.typ} {kandydat.numer} (id {kandydat.faktura_id}, {kandydat.pewnosc}, {kandydat.powod})"


class _DialogRozstrzygniecia(QDialog):
    """Trzy stany wzajemnie wykluczające się, jak `bank rozstrzygnij` w
    CLI: dopasuj do faktury sprzedaży, dopasuj do faktury zakupu, brak
    dopasowania. Trzecia opcja jest w tym oknie RÓWNOPRAWNA z pierwszymi
    dwiema — ten sam rozmiar przycisku, ta sama pozycja w układzie, bez
    dodatkowego kliknięcia „więcej" — bo to jest 
    rezygnacja z decyzji."""

    def __init__(self, wiersz: WierszDoPrzejrzenia, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Rozstrzygnij pozycję wyciągu #{wiersz.pozycja_id}")
        self._wybor: tuple[str, int | None] | None = None
        self._kurs: str | None = None
        self._kwota_waluty: str | None = None
        self._data_zlecenia: str | None = None
        self._mpp: bool | None = None
        # Odpowiedzi zapisuje dopiero `_sprobuj_zaakceptowac`; bez wartości startowej accesor czytany po
        # zaakceptowanym oknie bez tej ścieżki (np. atrapa `exec`) rzucałby AttributeError.
        self._potwierdz_srodek: bool = False
        self._zgoda_na_nadplate: bool = False

        opis = QLabel(f"{formatuj_kwote(wiersz.kwota)} zł — {wiersz.opis}")
        opis.setWordWrap(True)

        etykieta_kandydata = QLabel(
            "Podpowiedź programu: " + _opis_kandydata(wiersz)
            if wiersz.kandydat is not None
            else "Program nie ma żadnej propozycji dla tej pozycji."
        )
        etykieta_kandydata.setWordWrap(True)

        self._rb_sprzedaz = QRadioButton("Dopasuj do faktury SPRZEDAŻY, id:")
        self._pole_sprzedaz = QLineEdit()
        self._pole_sprzedaz.setPlaceholderText("id faktury")

        self._rb_zakup = QRadioButton("Dopasuj do faktury ZAKUPU, id:")
        self._pole_zakup = QLineEdit()
        self._pole_zakup.setPlaceholderText("id faktury")

        self._pole_kurs = QLineEdit()
        self._pole_kurs.setPlaceholderText("np. 4,2500")

        self._pole_kwota_waluty = QLineEdit()
        self._pole_data_zlecenia = QLineEdit()
        self._pole_data_zlecenia.setPlaceholderText("RRRR-MM-DD")
        self._pole_kwota_waluty.setPlaceholderText("np. 90,00")
        # Bez zaznaczenia: nadpłata ponad resztę to decyzja człowieka, nie domyślna wartość.
        self._pole_zgoda_nadplata = PoleWyboruZawijane(
            "Zgoda na nadpłatę: płatność większa niż reszta zostaje przypisana, a raport rozrachunków pokaże kwotę do zwrotu"
        )

        # Bez wstępnego zaznaczenia: odpowiedź o MPP to decyzja człowieka, nie domyślna wartość.
        self._rb_mpp_tak = QRadioButton("Tak, w MPP")
        self._rb_mpp_nie = QRadioButton("Nie, zwykłym przelewem")
        self._pole_srodek = PoleWyboruZawijane(
            "Zapłata za środek trwały przed jego przyjęciem do używania: różnica koryguje cenę nabycia i nie idzie do KPiR"
        )
        grupa_mpp = QButtonGroup(self)
        grupa_mpp.addButton(self._rb_mpp_tak)
        grupa_mpp.addButton(self._rb_mpp_nie)

        self._rb_brak = QRadioButton(
            "Brak dopasowania — żadna faktura nie pasuje tej pozycji"
        )

        grupa = QButtonGroup(self)
        grupa.addButton(self._rb_sprzedaz)
        grupa.addButton(self._rb_zakup)
        grupa.addButton(self._rb_brak)

        # Kandydat z automatu jest tylko podpowiedzią (pozycja niepewna): nie zaznaczam go ani nie wpisuję jego id,
        # żeby jeden Enter nie zapisał dopasowania bez potwierdzenia. Podpowiedź jest w etykiecie nad polami.

        wiersz_sprzedaz = QHBoxLayout()
        wiersz_sprzedaz.addWidget(self._rb_sprzedaz)
        wiersz_sprzedaz.addWidget(self._pole_sprzedaz)

        wiersz_zakup = QHBoxLayout()
        wiersz_zakup.addWidget(self._rb_zakup)
        wiersz_zakup.addWidget(self._pole_zakup)

        wiersz_kurs = QHBoxLayout()
        # Napis zawijany dostaje rozciągnięcie, inaczej cały rząd ucina go do wąskiej kolumny obok pola.
        wiersz_kurs.addWidget(
            napis_zawijany("Kurs NBP z dnia roboczego przed zapłatą (tylko rachunek w walucie faktury, puste przy złotych):"), 1
        )
        wiersz_kurs.addWidget(self._pole_kurs)

        wiersz_kwota = QHBoxLayout()
        wiersz_kwota.addWidget(
            napis_zawijany("Kwota w walucie faktury, którą pokrywa przelew z rachunku w złotych (tylko przy fakturze w walucie obcej; puste przy złotych):"), 1
        )
        wiersz_kwota.addWidget(self._pole_kwota_waluty)

        wiersz_zlecenie = QHBoxLayout()
        wiersz_zlecenie.addWidget(
            napis_zawijany("Przy fakturze zakupu: data zlecenia przelewu, RRRR-MM-DD (puste, gdy nieznana; bez niej koszt nie jest oceniany):"), 1
        )
        wiersz_zlecenie.addWidget(self._pole_data_zlecenia)

        wiersz_mpp = QHBoxLayout()
        wiersz_mpp.addWidget(
            napis_zawijany("Przy fakturze zakupu: zapłacono w MPP? (wymagane, gdy faktura podlega MPP i opis wyciągu tego nie mówi)"), 1
        )
        wiersz_mpp.addWidget(self._rb_mpp_tak)
        wiersz_mpp.addWidget(self._rb_mpp_nie)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(opis)
        uklad.addWidget(etykieta_kandydata)
        uklad.addLayout(wiersz_sprzedaz)
        uklad.addLayout(wiersz_zakup)
        uklad.addLayout(wiersz_kurs)
        uklad.addLayout(wiersz_kwota)
        uklad.addLayout(wiersz_zlecenie)
        uklad.addLayout(wiersz_mpp)
        uklad.addWidget(self._pole_zgoda_nadplata)
        uklad.addWidget(self._pole_srodek)
        uklad.addWidget(self._rb_brak)
        uklad.addWidget(przyciski)

    def _wymagaj_id(self, pole: QLineEdit) -> int | None:
        tekst = pole.text().strip()
        if not tekst.isdigit():
            QMessageBox.warning(
                self, "Nieprawidłowy id", "Podaj dodatnią liczbę całkowitą — id faktury."
            )
            return None
        return int(tekst)

    def _sprobuj_zaakceptowac(self) -> None:
        if self._rb_sprzedaz.isChecked():
            faktura_id = self._wymagaj_id(self._pole_sprzedaz)
            if faktura_id is None:
                return
            self._wybor = ("sprzedaz", faktura_id)
        elif self._rb_zakup.isChecked():
            faktura_id = self._wymagaj_id(self._pole_zakup)
            if faktura_id is None:
                return
            self._wybor = ("zakup", faktura_id)
        elif self._rb_brak.isChecked():
            self._wybor = ("brak", None)
        else:
            QMessageBox.warning(self, "Brak wyboru", "Wybierz jedną z trzech opcji.")
            return
        self._kurs = None if self._rb_brak.isChecked() else (self._pole_kurs.text().strip() or None)
        self._kwota_waluty = (
            None if self._rb_brak.isChecked() else (self._pole_kwota_waluty.text().strip() or None)
        )
        self._data_zlecenia = None if self._rb_brak.isChecked() else (self._pole_data_zlecenia.text().strip() or None)
        self._potwierdz_srodek = self._pole_srodek.isChecked()
        if self._wybor[0] == "zakup" and self._rb_mpp_tak.isChecked():
            self._mpp = True
        elif self._wybor[0] == "zakup" and self._rb_mpp_nie.isChecked():
            self._mpp = False
        else:
            self._mpp = None
        self._zgoda_na_nadplate = not self._rb_brak.isChecked() and self._pole_zgoda_nadplata.isChecked()
        self.accept()

    def wybor(self) -> tuple[str, int | None]:
        assert self._wybor is not None
        return self._wybor

    def kurs(self) -> str | None:
        return self._kurs

    def potwierdz_srodek(self) -> bool:
        return self._potwierdz_srodek

    def kwota_waluty(self) -> str | None:
        return self._kwota_waluty

    def data_zlecenia(self) -> str | None:
        return self._data_zlecenia

    def mpp(self) -> bool | None:
        return self._mpp

    def zgoda_na_nadplate(self) -> bool:
        return self._zgoda_na_nadplate


class _ImportCsvDialog(QDialog):
    """Numer rachunku do wyciągu CSV: pole bez wartości domyślnej. Pusty zostaje pusty, a usługa
    odmawia, gdy eksport nie ma kolumny z numerem rachunku i pola nie podano (ten sam wymóg co CLI
    `bank import-csv --rachunek`)."""

    def __init__(self, plik: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Import wyciągu CSV")

        etykieta_info = QLabel(
            f"Plik: {plik}. Numer rachunku wpisz tylko wtedy, gdy eksport z banku nie ma kolumny z numerem rachunku."
        )
        etykieta_info.setWordWrap(True)

        self._rachunek = QLineEdit()
        self._rachunek.setPlaceholderText("IBAN rachunku własnego (opcjonalnie)")
        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Rachunek:", self._rachunek)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(etykieta_info)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def rachunek(self) -> str | None:
        return self._rachunek.text().strip() or None


class EkranBank(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._stan: StanRozliczenia | None = None
        self._do_przejrzenia: tuple[WierszDoPrzejrzenia, ...] = ()
        self._pozycja_w_trakcie_rozstrzygania: int | None = None
        # Rozdział zapłaty zakupu wysłany albo czekający na odpowiedź o MPP: (id pozycji, przydziały). Pusty, gdy nic nie trwa.
        self._rozdzial_czeka: tuple[int, list[tuple[int, str]], bool] | None = None
        # Uzupełnienie różnicy, które odmowa `bank.roznica_srodek_trwaly` zatrzymała: ponawiane po zgodzie.
        self._uzupelnienie_czeka: dict[str, object] | None = None
        self._propozycje: tuple[PropozycjaWpisu, ...] = ()
        self._pominiete: tuple[PominietaPozycja, ...] = ()
        self._decyzje: tuple[DecyzjaPropozycji, ...] = ()
        self._rozjazdy: tuple[RozjazdSalda, ...] = ()
        self._reguly: tuple[Regula, ...] = ()
        self._zaplaty_bez_daty: tuple[ZaplataBezDatyZlecenia, ...] = ()
        self._zaplaty_bez_mpp: tuple[ZaplataBezZnacznikaMpp, ...] = ()
        self._pary_bez_roznicy: tuple[ParaBezRoznicyKursowej, ...] = ()

        # `naglowek_ekranu` (rola `tytul-ekranu`) zamiast
        # gołego `QLabel` + `<h2>` — stopień/grubość/kolor mają brać się
        # ze `styl.qss`, nie z domyślnej skali HTML Qt.
        self._naglowek = naglowek_ekranu("Rozliczenie miesiąca — Bank (krok 2 z 7)")

        self._pole_okres = QLineEdit()
        self._pole_okres.setPlaceholderText("RRRR-MM")
        self._przycisk_pokaz = QPushButton("Pokaż")
        self._przycisk_pokaz.clicked.connect(self._pokaz)
        self._przycisk_eksport_wyciagow = QPushButton("Eksportuj wyciągi za rok")
        self._przycisk_eksport_wyciagow.clicked.connect(self._eksportuj_wyciagi)
        # Eksport zapisany przez serwer (tryb zdalny): pobranie do katalogu podręcznego i otwarcie.
        self._panel_wyciagow = PanelPlikowSerwera(watek, self, nazwa_rodzaju="wyciągi")
        self._panel_wyciagow.setObjectName("bank_wyciagi_eksport_serwera")

        pasek_okres = QHBoxLayout()
        pasek_okres.addWidget(QLabel("Okres:"))
        pasek_okres.addWidget(self._pole_okres)
        pasek_okres.addWidget(self._przycisk_pokaz)
        pasek_okres.addWidget(self._przycisk_eksport_wyciagow)
        pasek_okres.addStretch()

        # ---: bramka kroku 2 (informacyjna, bez mutacji) ---
        self._tabela_problemow = QTableWidget(0, len(_KOLUMNY_PROBLEMOW))
        self._tabela_problemow.setHorizontalHeaderLabels(_KOLUMNY_PROBLEMOW)
        # Wygląd wspólny dla KAŻDEJ tabeli programu — patrz
        # `powloka.zastosuj_wyglad_tabeli`. Wołane PRZED nadaniem trybów
        # zmiany szerokości poszczególnym kolumnom, bo ustawia domyślny
        # tryb dla całego nagłówka; kolumny niżej go nadpisują.
        zastosuj_wyglad_tabeli(self._tabela_problemow)
        self._tabela_problemow.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        naglowek_problemow = self._tabela_problemow.horizontalHeader()
        naglowek_problemow.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_problemow.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_problemow.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        naglowek_problemow.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._werdykt = QLabel()
        self._werdykt.setWordWrap(True)

        karta_bramka = Karta("Kontrola kroku 2")
        karta_bramka.dodaj(self._tabela_problemow)
        karta_bramka.dodaj(self._werdykt)

        # ---: pozycje nierozliczone + dopasowanie automatyczne ---
        self._tabela_nierozliczone = QTableWidget(0, len(_KOLUMNY_NIEROZLICZONE))
        self._tabela_nierozliczone.setHorizontalHeaderLabels(_KOLUMNY_NIEROZLICZONE)
        zastosuj_wyglad_tabeli(self._tabela_nierozliczone)
        self._tabela_nierozliczone.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        naglowek_nierozliczone = self._tabela_nierozliczone.horizontalHeader()
        naglowek_nierozliczone.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_nierozliczone.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_nierozliczone.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

        self._przycisk_dopasuj = QPushButton("Dopasuj automatycznie")
        self._przycisk_dopasuj.clicked.connect(self._dopasuj)
        # Tor ksiąg handlowych: zamienia dopasowania
        # bankowe na dekrety wpłat i rozliczenia rozrachunków
        # (`uslugi.ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu`, które
        # `wymagaj_ksiegi_handlowe` odmówi jednoosobowej działalności) —
        # widoczny WYŁĄCZNIE dla spółki, tak jak przyciski „Zadekretuj" na
        # ekranach faktur (reguła 4).
        self._ksiegi_handlowe = prowadzi_ksiegi_handlowe(cfg)
        self._przycisk_domknij = QPushButton("Domknij rozrachunki")
        self._przycisk_domknij.clicked.connect(self._domknij_rozrachunki)
        self._przycisk_domknij.setVisible(self._ksiegi_handlowe)
        self._przycisk_zaliczka = QPushButton("Zwrot lub dopłata zaliczki…")
        self._przycisk_zaliczka.clicked.connect(self._zaliczka_z_wyciagu)
        self._przycisk_zaliczka.setVisible(self._ksiegi_handlowe)
        # Rozliczenie rozrachunku ZAPISEM i cofnięcie tego powiązania: te same polecenia co `ksiegi rozrachunki`
        # i strona. Tor ksiąg handlowych, więc tylko dla spółki.
        self._przycisk_rozlicz = QPushButton("Rozlicz rozrachunek…")
        self._przycisk_rozlicz.clicked.connect(self._rozlicz_rozrachunek)
        self._przycisk_rozlicz.setVisible(self._ksiegi_handlowe)
        self._przycisk_cofnij_rozliczenie = QPushButton("Cofnij rozliczenie…")
        self._przycisk_cofnij_rozliczenie.clicked.connect(self._cofnij_rozliczenie)
        self._przycisk_cofnij_rozliczenie.setVisible(self._ksiegi_handlowe)
        self._przycisk_import_csv = QPushButton("Importuj wyciąg CSV…")
        self._przycisk_import_csv.clicked.connect(self._importuj_csv)
        self._przycisk_import_mt940 = QPushButton("Importuj wyciąg MT940…")
        self._przycisk_import_mt940.clicked.connect(self._importuj_mt940)
        self._etykieta_nierozliczone = QLabel()
        self._etykieta_nierozliczone.setWordWrap(True)

        karta_nierozliczone = Karta("Nierozliczone pozycje wyciągu (ten okres)")
        karta_nierozliczone.dodaj(self._tabela_nierozliczone)
        karta_nierozliczone.dodaj(self._etykieta_nierozliczone)
        pasek_nierozliczone = QHBoxLayout()
        pasek_nierozliczone.addWidget(self._przycisk_dopasuj)
        pasek_nierozliczone.addWidget(self._przycisk_domknij)
        pasek_nierozliczone.addWidget(self._przycisk_zaliczka)
        pasek_nierozliczone.addWidget(self._przycisk_rozlicz)
        pasek_nierozliczone.addWidget(self._przycisk_cofnij_rozliczenie)
        pasek_nierozliczone.addWidget(self._przycisk_import_csv)
        pasek_nierozliczone.addWidget(self._przycisk_import_mt940)
        pasek_nierozliczone.addStretch()
        karta_nierozliczone.uklad.addLayout(pasek_nierozliczone)

        # ---: do ręcznego rozstrzygnięcia ---
        self._tabela_do_przejrzenia = QTableWidget(0, len(_KOLUMNY_DO_PRZEJRZENIA))
        self._tabela_do_przejrzenia.setHorizontalHeaderLabels(_KOLUMNY_DO_PRZEJRZENIA)
        zastosuj_wyglad_tabeli(self._tabela_do_przejrzenia)
        naglowek_do_przejrzenia = self._tabela_do_przejrzenia.horizontalHeader()
        naglowek_do_przejrzenia.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_do_przejrzenia.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        naglowek_do_przejrzenia.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._tabela_do_przejrzenia.selectionModel().selectionChanged.connect(
            self._selekcja_do_przejrzenia_zmieniona
        )

        self._przycisk_rozstrzygnij = QPushButton("Rozstrzygnij…")
        self._przycisk_rozstrzygnij.setEnabled(False)
        self._przycisk_rozstrzygnij.clicked.connect(self._rozstrzygnij)
        self._przycisk_rozdziel = QPushButton("Rozdziel wpłatę…")
        self._przycisk_rozdziel.setEnabled(False)
        self._przycisk_rozdziel.clicked.connect(self._rozdziel)
        self._przycisk_cofnij_przypisanie = QPushButton("Cofnij przypisanie…")
        self._przycisk_cofnij_przypisanie.clicked.connect(self._cofnij_przypisanie)
        self._przycisk_cofnij_brak = QPushButton("Cofnij „brak dopasowania”…")
        self._przycisk_cofnij_brak.clicked.connect(self._cofnij_brak)
        self._przycisk_rozdziel_zakupu = QPushButton("Rozdziel zapłatę zakupu…")
        self._przycisk_rozdziel_zakupu.setEnabled(False)
        self._przycisk_rozdziel_zakupu.clicked.connect(self._rozdziel_zakupu)
        self._przycisk_cofnij_rozdzial_zakupu = QPushButton("Cofnij rozdział zakupu…")
        self._przycisk_cofnij_rozdzial_zakupu.clicked.connect(self._cofnij_rozdzial_zakupu)

        self._etykieta_do_przejrzenia = QLabel(
            "Uruchom „Dopasuj automatycznie” powyżej, żeby zobaczyć pozycje "
            "do ręcznego rozstrzygnięcia."
        )
        self._etykieta_do_przejrzenia.setWordWrap(True)

        karta_do_przejrzenia = Karta("Do ręcznego rozstrzygnięcia")
        karta_do_przejrzenia.dodaj(self._etykieta_do_przejrzenia)
        karta_do_przejrzenia.dodaj(self._tabela_do_przejrzenia)
        pasek_do_przejrzenia = QHBoxLayout()
        pasek_do_przejrzenia.addWidget(self._przycisk_rozstrzygnij)
        pasek_do_przejrzenia.addWidget(self._przycisk_rozdziel)
        pasek_do_przejrzenia.addWidget(self._przycisk_rozdziel_zakupu)
        pasek_do_przejrzenia.addWidget(self._przycisk_cofnij_rozdzial_zakupu)
        pasek_do_przejrzenia.addWidget(self._przycisk_cofnij_przypisanie)
        pasek_do_przejrzenia.addWidget(self._przycisk_cofnij_brak)
        pasek_do_przejrzenia.addStretch()
        karta_do_przejrzenia.uklad.addLayout(pasek_do_przejrzenia)

        # ---: zapłaty dopasowane do faktury zakupu bez daty zlecenia przelewu ---
        self._tabela_bez_daty = QTableWidget(0, len(_KOLUMNY_BEZ_DATY))
        self._tabela_bez_daty.setHorizontalHeaderLabels(_KOLUMNY_BEZ_DATY)
        zastosuj_wyglad_tabeli(self._tabela_bez_daty)
        self._tabela_bez_daty.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._tabela_bez_daty.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        naglowek_bez_daty = self._tabela_bez_daty.horizontalHeader()
        naglowek_bez_daty.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_bez_daty.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_bez_daty.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        naglowek_bez_daty.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._tabela_bez_daty.selectionModel().selectionChanged.connect(
            self._selekcja_bez_daty_zmieniona
        )
        self._przycisk_data_zlecenia = QPushButton("Ustaw datę zlecenia…")
        self._przycisk_data_zlecenia.setEnabled(False)
        self._przycisk_data_zlecenia.clicked.connect(self._ustaw_date_zlecenia)
        self._etykieta_bez_daty = QLabel()
        self._etykieta_bez_daty.setWordWrap(True)

        karta_bez_daty = Karta("Zapłaty za faktury zakupu bez daty zlecenia")
        karta_bez_daty.dodaj(self._etykieta_bez_daty)
        karta_bez_daty.dodaj(self._tabela_bez_daty)
        pasek_bez_daty = QHBoxLayout()
        pasek_bez_daty.addWidget(self._przycisk_data_zlecenia)
        pasek_bez_daty.addStretch()
        karta_bez_daty.uklad.addLayout(pasek_bez_daty)

        # ---: zapłaty za faktury zakupu bez znacznika MPP (JPK, art. 108c) ---
        self._tabela_bez_mpp = QTableWidget(0, len(_KOLUMNY_BEZ_MPP))
        self._tabela_bez_mpp.setHorizontalHeaderLabels(_KOLUMNY_BEZ_MPP)
        zastosuj_wyglad_tabeli(self._tabela_bez_mpp)
        self._tabela_bez_mpp.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._tabela_bez_mpp.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        naglowek_bez_mpp = self._tabela_bez_mpp.horizontalHeader()
        naglowek_bez_mpp.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_bez_mpp.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_bez_mpp.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        naglowek_bez_mpp.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._tabela_bez_mpp.selectionModel().selectionChanged.connect(self._selekcja_bez_mpp_zmieniona)
        self._przycisk_znacznik_mpp = QPushButton("Ustaw znacznik MPP…")
        self._przycisk_znacznik_mpp.setEnabled(False)
        self._przycisk_znacznik_mpp.clicked.connect(self._ustaw_znacznik_mpp)
        self._przycisk_mpp_rozstrzygnij = QPushButton("Rozstrzygnij zapłatę poza MPP…")
        self._przycisk_mpp_rozstrzygnij.clicked.connect(self._mpp_rozstrzygnij)
        self._przycisk_mpp_cofnij = QPushButton("Cofnij rozstrzygnięcie MPP…")
        self._przycisk_mpp_cofnij.clicked.connect(self._mpp_cofnij)
        self._etykieta_bez_mpp = QLabel()
        self._etykieta_bez_mpp.setWordWrap(True)

        karta_bez_mpp = Karta("Zapłaty za faktury zakupu bez znacznika MPP")
        karta_bez_mpp.dodaj(self._etykieta_bez_mpp)
        karta_bez_mpp.dodaj(self._tabela_bez_mpp)
        pasek_bez_mpp = QHBoxLayout()
        pasek_bez_mpp.addWidget(self._przycisk_znacznik_mpp)
        pasek_bez_mpp.addWidget(self._przycisk_mpp_rozstrzygnij)
        pasek_bez_mpp.addWidget(self._przycisk_mpp_cofnij)
        pasek_bez_mpp.addStretch()
        karta_bez_mpp.uklad.addLayout(pasek_bez_mpp)

        # ---: pary z automatu w walucie obcej bez różnicy kursowej (art. 24c, tylko KPiR) ---
        self._tabela_pary_bez_roznicy = QTableWidget(0, len(_KOLUMNY_PARY_BEZ_ROZNICY))
        self._tabela_pary_bez_roznicy.setHorizontalHeaderLabels(_KOLUMNY_PARY_BEZ_ROZNICY)
        zastosuj_wyglad_tabeli(self._tabela_pary_bez_roznicy)
        self._tabela_pary_bez_roznicy.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._tabela_pary_bez_roznicy.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        naglowek_pary = self._tabela_pary_bez_roznicy.horizontalHeader()
        for kolumna in range(len(_KOLUMNY_PARY_BEZ_ROZNICY)):
            naglowek_pary.setSectionResizeMode(kolumna, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_pary.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._tabela_pary_bez_roznicy.selectionModel().selectionChanged.connect(
            self._selekcja_pary_bez_roznicy_zmieniona
        )
        self._przycisk_uzupelnij_roznice = QPushButton("Uzupełnij różnicę kursową…")
        self._przycisk_uzupelnij_roznice.setEnabled(False)
        self._przycisk_uzupelnij_roznice.clicked.connect(self._uzupelnij_roznice)
        self._etykieta_pary_bez_roznicy = QLabel()
        self._etykieta_pary_bez_roznicy.setWordWrap(True)

        karta_pary = Karta("Pary z automatu bez różnicy kursowej")
        karta_pary.dodaj(self._etykieta_pary_bez_roznicy)
        karta_pary.dodaj(self._tabela_pary_bez_roznicy)
        pasek_pary = QHBoxLayout()
        pasek_pary.addWidget(self._przycisk_uzupelnij_roznice)
        pasek_pary.addStretch()
        karta_pary.uklad.addLayout(pasek_pary)

        # ---: propozycje wpisów (pozycje bez faktury, migracja 0059) ---
        self._tabela_propozycji = QTableWidget(0, len(_KOLUMNY_PROPOZYCJI))
        self._tabela_propozycji.setHorizontalHeaderLabels(_KOLUMNY_PROPOZYCJI)
        zastosuj_wyglad_tabeli(self._tabela_propozycji)
        naglowek_propozycji = self._tabela_propozycji.horizontalHeader()
        naglowek_propozycji.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_propozycji.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_propozycji.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        naglowek_propozycji.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._tabela_propozycji.selectionModel().selectionChanged.connect(
            self._selekcja_propozycji_zmieniona
        )

        self._przycisk_zatwierdz = QPushButton("Zatwierdź…")
        self._przycisk_zatwierdz.setEnabled(False)
        self._przycisk_zatwierdz.clicked.connect(self._zatwierdz)
        self._przycisk_odrzucz = QPushButton("Odrzuć")
        self._przycisk_odrzucz.setEnabled(False)
        self._przycisk_odrzucz.clicked.connect(self._odrzucz)

        self._etykieta_propozycji = QLabel(
            "Pozycje bez faktury rozpoznane po mikrorachunku podatkowym, rachunku "
            "składkowym albo regule tytułu. Program niczego nie księguje sam — "
            "zatwierdzenie tworzy wpłatę, odrzucenie zdejmuje pozycję z listy."
        )
        self._etykieta_propozycji.setWordWrap(True)

        karta_propozycji = Karta("Propozycje wpisów (pozycje bez faktury)")
        karta_propozycji.dodaj(self._etykieta_propozycji)
        karta_propozycji.dodaj(self._tabela_propozycji)
        pasek_propozycji = QHBoxLayout()
        pasek_propozycji.addWidget(self._przycisk_zatwierdz)
        pasek_propozycji.addWidget(self._przycisk_odrzucz)
        pasek_propozycji.addStretch()
        karta_propozycji.uklad.addLayout(pasek_propozycji)

        # ---: rozstrzygnięte propozycje (do cofnięcia) ---
        self._tabela_decyzji = QTableWidget(0, len(_KOLUMNY_DECYZJI))
        self._tabela_decyzji.setHorizontalHeaderLabels(_KOLUMNY_DECYZJI)
        zastosuj_wyglad_tabeli(self._tabela_decyzji)
        naglowek_decyzji = self._tabela_decyzji.horizontalHeader()
        naglowek_decyzji.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_decyzji.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_decyzji.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        naglowek_decyzji.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        naglowek_decyzji.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self._tabela_decyzji.selectionModel().selectionChanged.connect(
            self._selekcja_decyzji_zmieniona
        )
        self._przycisk_cofnij = QPushButton("Cofnij decyzję…")
        self._przycisk_cofnij.setEnabled(False)
        self._przycisk_cofnij.clicked.connect(self._cofnij)

        karta_decyzji = Karta("Rozstrzygnięte propozycje wpisów")
        karta_decyzji.dodaj(self._tabela_decyzji)
        pasek_decyzji = QHBoxLayout()
        pasek_decyzji.addWidget(self._przycisk_cofnij)
        pasek_decyzji.addStretch()
        karta_decyzji.uklad.addLayout(pasek_decyzji)

        # ---: reguły tytułów ---
        self._tabela_regul = QTableWidget(0, len(_KOLUMNY_REGUL))
        self._tabela_regul.setHorizontalHeaderLabels(_KOLUMNY_REGUL)
        zastosuj_wyglad_tabeli(self._tabela_regul)
        naglowek_regul = self._tabela_regul.horizontalHeader()
        naglowek_regul.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_regul.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_regul.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self._tabela_regul.selectionModel().selectionChanged.connect(
            self._selekcja_regul_zmieniona
        )

        self._przycisk_dodaj_regule = QPushButton("Dodaj regułę…")
        self._przycisk_dodaj_regule.clicked.connect(self._dodaj_regule)
        self._przycisk_usun_regule = QPushButton("Usuń")
        self._przycisk_usun_regule.setEnabled(False)
        self._przycisk_usun_regule.clicked.connect(self._usun_regule)

        karta_regul = Karta("Reguły tytułów (pozycje bez faktury)")
        karta_regul.dodaj(self._tabela_regul)
        pasek_regul = QHBoxLayout()
        pasek_regul.addWidget(self._przycisk_dodaj_regule)
        pasek_regul.addWidget(self._przycisk_usun_regule)
        pasek_regul.addStretch()
        karta_regul.uklad.addLayout(pasek_regul)

        # --- różnice kursowe: kwota w walucie faktury (poprawka wierszy po migracji 0280) ---
        self._wiersze_roznic: tuple[WierszDoPoprawy, ...] = ()
        self._tabela_roznic = QTableWidget(0, len(_KOLUMNY_ROZNIC))
        self._tabela_roznic.setHorizontalHeaderLabels(_KOLUMNY_ROZNIC)
        zastosuj_wyglad_tabeli(self._tabela_roznic)
        self._tabela_roznic.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._tabela_roznic.itemSelectionChanged.connect(self._selekcja_roznic_zmieniona)
        self._przycisk_popraw_roznice = QPushButton("Popraw kwotę…")
        self._przycisk_popraw_roznice.setEnabled(False)
        self._przycisk_popraw_roznice.clicked.connect(self._popraw_roznice)
        karta_roznic = Karta("Różnice kursowe: kwota w walucie faktury")
        karta_roznic.dodaj(self._tabela_roznic)
        pasek_roznic = QHBoxLayout()
        pasek_roznic.addWidget(self._przycisk_popraw_roznice)
        pasek_roznic.addStretch()
        karta_roznic.uklad.addLayout(pasek_roznic)

        # ---: rozjazdy sald wyciągów ---
        self._tabela_sald = QTableWidget(0, len(_KOLUMNY_SALD))
        self._tabela_sald.setHorizontalHeaderLabels(_KOLUMNY_SALD)
        zastosuj_wyglad_tabeli(self._tabela_sald)
        self._tabela_sald.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._tabela_sald.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._tabela_sald.itemSelectionChanged.connect(self._selekcja_sald_zmieniona)
        self._przycisk_rozstrzygnij_salda = QPushButton("Rozstrzygnij…")
        self._przycisk_rozstrzygnij_salda.setEnabled(False)
        self._przycisk_rozstrzygnij_salda.clicked.connect(self._rozstrzygnij_salde)
        naglowek_sald = self._tabela_sald.horizontalHeader()
        naglowek_sald.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_sald.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_sald.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

        self._etykieta_sald = QLabel("Salda zgodne — albo wyciągi bez sald (CSV).")
        self._etykieta_sald.setWordWrap(True)

        karta_sald = Karta("Salda wyciągów (rozjazdy)")
        karta_sald.dodaj(self._tabela_sald)
        karta_sald.dodaj(self._etykieta_sald)
        pasek_sald = QHBoxLayout()
        pasek_sald.addWidget(self._przycisk_rozstrzygnij_salda)
        pasek_sald.addStretch()
        karta_sald.uklad.addLayout(pasek_sald)

        # --- stan 3: pusto, dopóki właściciel nie poda okresu i nie
        # kliknie „Pokaż" — wzorzec
        # 1:1 z `platnosci_miesiaca.py`, jedynym ekranem, który już
        # przeszedł tę bramkę.
        self._pusty_stan = PustyStan(
            STAN_INFORMACJA,
            "pusty-bank",
            "Pierwsze uruchomienie",
            "Brak danych na ekranie „Bank”.",
            "To nie jest pusta tabela. Wpisz okres (RRRR-MM) powyżej i "
            "naciśnij „Pokaż”, żeby zobaczyć kontrolę kroku 2, nierozliczone "
            "pozycje wyciągu i pozycje do ręcznego rozstrzygnięcia.",
        )
        przycisk_pusty_cta = QPushButton("Wpisz okres, aby zacząć")
        przycisk_pusty_cta.clicked.connect(self._pole_okres.setFocus)
        self._pusty_stan.dodaj_przycisk(przycisk_pusty_cta, glowny=True)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(pasek_okres)
        uklad.addWidget(self._panel_wyciagow)
        uklad.addWidget(self._pusty_stan)
        uklad.addWidget(karta_bramka)
        uklad.addWidget(karta_nierozliczone)
        uklad.addWidget(karta_do_przejrzenia)
        uklad.addWidget(karta_bez_daty)
        uklad.addWidget(karta_bez_mpp)
        uklad.addWidget(karta_pary)
        uklad.addWidget(karta_propozycji)
        uklad.addWidget(karta_decyzji)
        uklad.addWidget(karta_regul)
        uklad.addWidget(karta_sald)
        uklad.addWidget(karta_roznic)

        # Rodzic jest `self` (żyje tak długo, jak ekran) — patrz pułapka
        # opisana przy `NakladkaZajetosci` w `powloka.py`.
        self._zaslona = NakladkaZajetosci(self)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (
            _POL_STAN,
            _POL_EKSPORT_WYCIAGOW,
            _POL_NIEROZLICZONE,
            _POL_DOPASUJ,
            _POL_ROZSTRZYGNIJ,
            _POL_ROZDZIEL,
            _POL_COFNIJ_PRZYPISANIE,
            _POL_DOMKNIJ,
            _POL_ZALICZKA,
            _POL_ROZLICZ,
            _POL_COFNIJ_ROZLICZENIE,
            _POL_PROPOZYCJE,
            _POL_POMINIETE,
            _POL_ZATWIERDZ,
            _POL_ODRZUC,
            _POL_DECYZJE,
            _POL_COFNIJ,
            _POL_SALDA,
            _POL_ROZSTRZYGNIJ_SALDA,
            _POL_REGULY,
            _POL_REGULA_DODAJ,
            _POL_REGULA_USUN,
            _POL_ROZNICE,
            _POL_ROZNICA_POPRAW,
            _POL_IMPORT_CSV,
            _POL_IMPORT_MT940,
            _POL_ROZDZIEL_ZAKUPU,
            _POL_COFNIJ_ROZDZIAL_ZAKUPU,
            _POL_COFNIJ_BRAK,
            _POL_ZAPLATY_BEZ_DATY,
            _POL_DATA_ZLECENIA,
            _POL_ZAPLATY_BEZ_MPP,
            _POL_ZNACZNIK_MPP,
            _POL_PARY_BEZ_ROZNICY,
            _POL_UZUPELNIJ_ROZNICE,
            _POL_MPP_ROZSTRZYGNIJ,
            _POL_MPP_COFNIJ,
        ):
            router.zarejestruj(id_polecenia, self._blad)

        self._karty_wynikow = (
            karta_bramka,
            karta_nierozliczone,
            karta_do_przejrzenia,
            karta_bez_daty,
            karta_bez_mpp,
            karta_pary,
            karta_propozycji,
            karta_decyzji,
            karta_regul,
            karta_sald,
            karta_roznic,
        )
        self._pokazano_wyniki(False)

    def _pokazano_wyniki(self, pokazano: bool) -> None:
        self._pusty_stan.setVisible(not pokazano)
        for karta in self._karty_wynikow:
            karta.setVisible(pokazano)

    # --- pobieranie danych ---

    def _okres(self) -> str | None:
        okres = self._pole_okres.text().strip()
        if not okres:
            QMessageBox.warning(self, "Brak danych", "Podaj okres (RRRR-MM).")
            return None
        # Filtr po `substr(data_waluty, 1, 7)` nie znajdzie „2026-1” ani „2026.12”, a ekran napisałby wtedy,
        # że wszystkie pozycje są rozliczone. Format sprawdza się przed pierwszym zapytaniem.
        if re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", okres) is None:
            QMessageBox.warning(self, "Zły okres", f"„{okres}” nie jest okresem RRRR-MM, np. 2026-01.")
            return None
        return okres

    def _pokaz(self) -> None:
        okres = self._okres()
        if okres is None:
            return
        self._pokazano_wyniki(True)
        # Pominięte z poprzedniego okresu nie mogą dopisać się do etykiety nowego, zanim przyjdzie odczyt.
        self._pominiete = ()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_STAN, polecenia.pobierz_stan_rozliczenia_miesiaca, okres
        )
        self._kontekst.wyslij(
            self._watek,
            _POL_NIEROZLICZONE,
            polecenia.pobierz_nierozliczone_pozycje_wyciagu,
            okres,
        )
        self._kontekst.wyslij(
            self._watek,
            _POL_PROPOZYCJE,
            polecenia.pobierz_propozycje_bankowe,
            okres,
        )
        self._kontekst.wyslij(
            self._watek,
            _POL_POMINIETE,
            polecenia.pobierz_pominiete_propozycje_bankowe,
            okres,
        )
        self._kontekst.wyslij(
            self._watek,
            _POL_DECYZJE,
            polecenia.pobierz_decyzje_propozycji_bankowe,
            okres,
        )
        self._kontekst.wyslij(self._watek, _POL_SALDA, polecenia.pobierz_rozjazdy_sald)
        self._kontekst.wyslij(self._watek, _POL_REGULY, polecenia.pobierz_reguly_bankowe)
        self._kontekst.wyslij(self._watek, _POL_ZAPLATY_BEZ_DATY, polecenia.pobierz_zaplaty_bez_daty_zlecenia)
        self._kontekst.wyslij(self._watek, _POL_ZAPLATY_BEZ_MPP, polecenia.pobierz_zaplaty_bez_znacznika_mpp)
        self._kontekst.wyslij(self._watek, _POL_PARY_BEZ_ROZNICY, polecenia.pobierz_pary_bez_roznicy_kursowej)
        self._kontekst.wyslij(self._watek, _POL_ROZNICE, polecenia.wiersze_roznic_do_poprawy)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._stan = None
        self._do_przejrzenia = ()
        self._pozycja_w_trakcie_rozstrzygania = None
        self._rozdzial_czeka = None
        self._propozycje = ()
        self._pominiete = ()
        self._decyzje = ()
        self._rozjazdy = ()
        self._wiersze_roznic = ()
        self._tabela_roznic.setRowCount(0)
        self._reguly = ()
        self._zaplaty_bez_daty = ()
        self._zaplaty_bez_mpp = ()
        self._pary_bez_roznicy = ()
        self._tabela_problemow.setRowCount(0)
        self._tabela_bez_daty.setRowCount(0)
        self._tabela_bez_mpp.setRowCount(0)
        self._tabela_pary_bez_roznicy.setRowCount(0)
        self._tabela_nierozliczone.setRowCount(0)
        self._tabela_do_przejrzenia.setRowCount(0)
        self._tabela_propozycji.setRowCount(0)
        self._tabela_decyzji.setRowCount(0)
        self._tabela_regul.setRowCount(0)
        self._tabela_sald.setRowCount(0)
        self._panel_wyciagow.wyczysc()
        self._werdykt.setText("")
        self._etykieta_sald.setText("Salda zgodne — albo wyciągi bez sald (CSV).")
        self._etykieta_nierozliczone.setText("")
        self._etykieta_do_przejrzenia.setText(
            "Uruchom „Dopasuj automatycznie” powyżej, żeby zobaczyć pozycje "
            "do ręcznego rozstrzygnięcia."
        )
        self._pokazano_wyniki(False)
        # zlecenie w locie w chwili przełączenia podmiotu
        # (`_ustaw_zajety(True)` podniosła `_zaslona`) nigdy nie wróci do
        # TEGO ekranu — `_kontekst.przyjmij` odrzuci jego wynik jako
        # zaległy z opuszczonego podmiotu, więc `_ustaw_zajety(False)` z
        # `_wynik_gotowy`/`_blad` się nie wykona. Bez jawnego `ukryj`
        # tutaj zasłona zostaje NA STAŁE — właściciel widzi „Wczytywanie
        # danych…” nad ekranem, który już dawno przestał czekać. Wzorzec:
        # `ksiegi_dziennik.py._podmiot_zmieniony`.
        self._zaslona.ukryj()
        self._ustaw_stan_przyciskow()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        # Ostrzeżenia rozstrzygnięcia (np. zapłata RR bez wpisu zapisu, plik eksportu, który się nie zapisał)
        # pokazujemy dla każdej z tych operacji zanim widok się odświeży.
        if id_polecenia in _POL_Z_OSTRZEZENIAMI and isinstance(wynik, WynikRozstrzygniecia) and wynik.ostrzezenia:
            QMessageBox.warning(self, "Dopasowanie: do sprawdzenia", "\n".join(wynik.ostrzezenia))
        if id_polecenia == _POL_STAN:
            self._ustaw_zajety(False)
            self._pokaz_stan(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_EKSPORT_WYCIAGOW:
            if wynik is None:
                QMessageBox.information(
                    self,
                    "Nic do eksportu",
                    "Wyciągi za ten rok nie mają pozycji — nic do wyeksportowania.",
                )
            else:
                self._panel_wyciagow.ustaw_pliki([str(wynik)])
                plik = opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)
                QMessageBox.information(self, "Eksport zapisany", f"Zapisano plik: {plik}")
        elif id_polecenia == _POL_NIEROZLICZONE:
            self._ustaw_zajety(False)
            self._pokaz_nierozliczone(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_DOPASUJ:
            self._ustaw_zajety(False)
            self._pokaz_wynik_dopasowania(wynik)  # type: ignore[arg-type]
            self._pokaz()
        elif id_polecenia in (_POL_ROZSTRZYGNIJ, _POL_ROZDZIEL):
            self._ustaw_zajety(False)
            self._po_rozstrzygnieciu()
            # Zatwierdzenie zwraca wynik z uwagami kontroli zakupu; „brak dopasowania” nie zwraca nic.
            if isinstance(wynik, WynikRozstrzygniecia) and wynik.uwagi:
                QMessageBox.information(self, "Uwagi przy dopasowaniu", wynik.uwagi)
        elif id_polecenia == _POL_ROZLICZ:
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Rozliczenie rozrachunku", f"Rozliczenie #{wynik} zapisane.")
            self._pokaz()
        elif id_polecenia == _POL_COFNIJ_ROZLICZENIE:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self, "Cofnięcie rozliczenia", "Rozliczenie cofnięte; zapisy zostały bez zmian."
            )
            self._pokaz()
        elif id_polecenia == _POL_DOMKNIJ:
            self._ustaw_zajety(False)
            self._pokaz_wynik_domkniecia(wynik)  # type: ignore[arg-type]
            self._pokaz()
        elif id_polecenia == _POL_ZALICZKA:
            self._ustaw_zajety(False)
            self._pokaz_wynik_zaliczki(wynik)
            self._pokaz()
        elif id_polecenia == _POL_PROPOZYCJE:
            self._ustaw_zajety(False)
            self._ustaw_propozycje(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_POMINIETE:
            self._ustaw_pominiete(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ROZSTRZYGNIJ_SALDA:
            self._ustaw_zajety(False)
            self._po_rozstrzygnieciu_salda()
        elif id_polecenia == _POL_ROZNICE:
            self._ustaw_zajety(False)
            self._ustaw_roznice(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ROZNICA_POPRAW:
            self._ustaw_zajety(False)
            if isinstance(wynik, WynikPoprawyRoznicy) and not wynik.zmieniono:
                QMessageBox.information(
                    self,
                    "Bez zmiany",
                    "Kwota w walucie faktury, część NBP i wartość płatności są już takie. Nic nie zapisano.",
                )
            elif isinstance(wynik, WynikPoprawyRoznicy):
                # Ostrzeżenie o kwocie do doliczenia do ceny nabycia z nową kwotą pokazujemy przed odświeżeniem widoku.
                for ostrzezenie in wynik.ostrzezenia:
                    QMessageBox.information(self, _tytul_ostrzezenia(ostrzezenie), ostrzezenie)
            self._pokaz()
        elif id_polecenia == _POL_SALDA:
            self._ustaw_zajety(False)
            self._ustaw_salda(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZAPLATY_BEZ_DATY:
            self._ustaw_zajety(False)
            self._ustaw_zaplaty_bez_daty(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_DATA_ZLECENIA:
            self._ustaw_zajety(False)
            self._pokaz()
        elif id_polecenia == _POL_ZAPLATY_BEZ_MPP:
            self._ustaw_zajety(False)
            self._ustaw_zaplaty_bez_mpp(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_PARY_BEZ_ROZNICY:
            self._ustaw_zajety(False)
            self._ustaw_pary_bez_roznicy(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZNACZNIK_MPP:
            self._ustaw_zajety(False)
            self._pokaz()
        elif id_polecenia == _POL_UZUPELNIJ_ROZNICE:
            self._ustaw_zajety(False)
            self._uzupelnienie_czeka = None
            # Ostrzeżenie o kwocie do doliczenia do ceny nabycia pokazujemy, zanim widok się odświeży.
            for ostrzezenie in wynik.ostrzezenia:  # type: ignore[attr-defined]
                QMessageBox.information(self, _tytul_ostrzezenia(ostrzezenie), ostrzezenie)
            self._pokaz()
        elif id_polecenia == _POL_REGULY:
            self._ustaw_zajety(False)
            self._ustaw_reguly(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZATWIERDZ:
            self._ustaw_zajety(False)
            assert isinstance(wynik, WynikZatwierdzeniaPropozycji)
            self._po_decyzji_propozycji(wynik)
        elif id_polecenia == _POL_ODRZUC:
            self._ustaw_zajety(False)
            self._po_decyzji_propozycji(None)
        elif id_polecenia == _POL_DECYZJE:
            self._ustaw_zajety(False)
            self._ustaw_decyzje(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_COFNIJ:
            self._ustaw_zajety(False)
            assert wynik is None or isinstance(wynik, str)
            self._po_cofnieciu(wynik)
        elif id_polecenia == _POL_COFNIJ_PRZYPISANIE:
            self._ustaw_zajety(False)
            self._po_cofnieciu_przypisania()
        elif id_polecenia == _POL_COFNIJ_BRAK:
            self._ustaw_zajety(False)
            self._po_cofnieciu_brak()
        elif id_polecenia == _POL_ROZDZIEL_ZAKUPU:
            self._ustaw_zajety(False)
            self._po_rozdziale_zakupu()
        elif id_polecenia == _POL_COFNIJ_ROZDZIAL_ZAKUPU:
            self._ustaw_zajety(False)
            self._po_cofnieciu_rozdzialu_zakupu()
        elif id_polecenia == _POL_MPP_ROZSTRZYGNIJ:
            self._ustaw_zajety(False)
            self._po_mpp_rozstrzygnieciu()
        elif id_polecenia == _POL_MPP_COFNIJ:
            self._ustaw_zajety(False)
            self._po_mpp_cofnieciu()
        elif id_polecenia == _POL_REGULA_DODAJ:
            self._ustaw_zajety(False)
            self._po_decyzji_reguly("Reguła tytułu dodana.")
        elif id_polecenia == _POL_REGULA_USUN:
            self._ustaw_zajety(False)
            self._po_decyzji_reguly("Reguła tytułu usunięta.")
        elif id_polecenia in (_POL_IMPORT_CSV, _POL_IMPORT_MT940):
            self._ustaw_zajety(False)
            tytul = "Import wyciągu CSV" if id_polecenia == _POL_IMPORT_CSV else "Import wyciągu MT940"
            self._pokaz_wynik_importu(wynik, tytul)  # type: ignore[arg-type]
            self._pokaz()

    def _pokaz_stan(self, stan: StanRozliczenia) -> None:
        self._stan = stan
        problemy: tuple[Problem, ...] = stan.kroki[1].problemy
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
                wiersz,
                3,
                QTableWidgetItem(f"{problem.etykieta_akcji} ({problem.cel_nawigacji})"),
            )

        if not problemy:
            self._werdykt.setText(f"Krok 2 nie znalazł nieprawidłowości w {stan.okres}.")
        else:
            self._werdykt.setText(
                f"Rozwiąż {len(problemy)} "
                + ("problem" if len(problemy) == 1 else "problemy" if len(problemy) < 5 else "problemów")
                + f" kroku 2 — nie blokują zamknięcia {stan.okres}, ale wpłata bez "
                "faktury albo faktura bez wpłaty zostają nierozliczone."
            )

    def _pokaz_nierozliczone(self, pozycje: tuple[PozycjaNierozliczona, ...]) -> None:
        self._tabela_nierozliczone.setRowCount(len(pozycje))
        for wiersz, pozycja in enumerate(pozycje):
            self._tabela_nierozliczone.setItem(
                wiersz, 0, QTableWidgetItem(pozycja.data_waluty.isoformat())
            )
            self._tabela_nierozliczone.setItem(
                wiersz, 1, QTableWidgetItem(f"{formatuj_kwote(pozycja.kwota)} zł")
            )
            self._tabela_nierozliczone.setItem(wiersz, 2, QTableWidgetItem(pozycja.opis))
        okres = self._pole_okres.text().strip()
        if not pozycje:
            self._etykieta_nierozliczone.setText(
                f"Wszystkie pozycje wyciągu {okres} są rozliczone."
                if okres
                else "Wszystkie pozycje wyciągu są rozliczone."
            )
        else:
            self._etykieta_nierozliczone.setText(
                f"{len(pozycje)} "
                + (
                    "pozycja nierozliczona"
                    if len(pozycje) == 1
                    else "pozycje nierozliczone"
                    if len(pozycje) < 5
                    else "pozycji nierozliczonych"
                )
                + " — wpłata albo wydatek bez dopasowanej faktury."
            )

    def _pokaz_wynik_dopasowania(self, wynik: WynikDopasowania) -> None:
        self._ustaw_do_przejrzenia(tuple(wynik.do_przejrzenia))
        QMessageBox.information(
            self,
            "Dopasowanie wyciągu",
            f"Dopasowano automatycznie: {len(wynik.dopasowane_automatycznie)}.\n"
            f"Zostało do ręcznego rozstrzygnięcia: {len(wynik.do_przejrzenia)} "
            "— lista niżej, na ekranie.",
        )
        if wynik.ostrzezenia:
            QMessageBox.warning(self, "Dopasowanie: do sprawdzenia", "\n".join(wynik.ostrzezenia))

    def _ustaw_do_przejrzenia(self, wiersze: tuple[WierszDoPrzejrzenia, ...]) -> None:
        self._do_przejrzenia = wiersze
        self._tabela_do_przejrzenia.setRowCount(len(wiersze))
        for w, wiersz in enumerate(wiersze):
            self._tabela_do_przejrzenia.setItem(
                w, 0, QTableWidgetItem(f"{formatuj_kwote(wiersz.kwota)} zł")
            )
            self._tabela_do_przejrzenia.setItem(w, 1, QTableWidgetItem(wiersz.opis))
            self._tabela_do_przejrzenia.setItem(
                w, 2, QTableWidgetItem(_opis_kandydata(wiersz))
            )
        if wiersze:
            self._etykieta_do_przejrzenia.setText(
                liczebnik(len(wiersze), "pozycja czeka", "pozycje czekają", "pozycji czeka")
                + " na ręczne rozstrzygnięcie. Zaznacz wiersz i kliknij „Rozstrzygnij…”."
            )
        else:
            self._etykieta_do_przejrzenia.setText(
                "Brak pozycji do ręcznego rozstrzygnięcia z ostatniego przebiegu "
                "„Dopasuj automatycznie”."
            )
        self._selekcja_do_przejrzenia_zmieniona()

    def _selekcja_do_przejrzenia_zmieniona(self) -> None:
        indeksy = self._tabela_do_przejrzenia.selectionModel().selectedRows()
        self._przycisk_rozstrzygnij.setEnabled(
            bool(indeksy) and indeksy[0].row() < len(self._do_przejrzenia)
        )
        zaznaczona = bool(indeksy) and indeksy[0].row() < len(self._do_przejrzenia)
        self._przycisk_rozdziel.setEnabled(zaznaczona)
        self._przycisk_rozdziel_zakupu.setEnabled(zaznaczona)


    def _selekcja_propozycji_zmieniona(self) -> None:
        indeksy = self._tabela_propozycji.selectionModel().selectedRows()
        wiersz = bool(indeksy) and indeksy[0].row() < len(self._propozycje)
        self._przycisk_zatwierdz.setEnabled(wiersz)
        self._przycisk_odrzucz.setEnabled(wiersz)

    def _selekcja_decyzji_zmieniona(self) -> None:
        indeksy = self._tabela_decyzji.selectionModel().selectedRows()
        self._przycisk_cofnij.setEnabled(bool(indeksy) and indeksy[0].row() < len(self._decyzje))

    def _selekcja_regul_zmieniona(self) -> None:
        indeksy = self._tabela_regul.selectionModel().selectedRows()
        self._przycisk_usun_regule.setEnabled(
            bool(indeksy) and indeksy[0].row() < len(self._reguly)
        )

    # --- propozycje wpisów i reguły: wyświetlanie ---

    def _ustaw_decyzje(self, decyzje: tuple[DecyzjaPropozycji, ...]) -> None:
        self._decyzje = decyzje
        self._tabela_decyzji.setRowCount(len(decyzje))
        for w, d in enumerate(decyzje):
            self._tabela_decyzji.setItem(w, 0, QTableWidgetItem(d.data))
            self._tabela_decyzji.setItem(w, 1, QTableWidgetItem(f"{formatuj_kwote(d.kwota)} zł"))
            self._tabela_decyzji.setItem(w, 2, QTableWidgetItem(d.opis))
            self._tabela_decyzji.setItem(w, 3, QTableWidgetItem(_etykieta_decyzji(d)))
            self._tabela_decyzji.setItem(w, 4, QTableWidgetItem(_etykieta_wplaty_decyzji(d)))

    def _ustaw_propozycje(self, propozycje: tuple[PropozycjaWpisu, ...]) -> None:
        self._propozycje = propozycje
        self._tabela_propozycji.setRowCount(len(propozycje))
        for w, p in enumerate(propozycje):
            self._tabela_propozycji.setItem(w, 0, QTableWidgetItem(p.data_wplaty))
            self._tabela_propozycji.setItem(
                w, 1, QTableWidgetItem(f"{formatuj_kwote(p.kwota)} zł")
            )
            self._tabela_propozycji.setItem(w, 2, QTableWidgetItem(p.opis))
            self._tabela_propozycji.setItem(w, 3, QTableWidgetItem(_etykieta_propozycji(p)))
        self._odswiez_etykiete_propozycji()
        self._selekcja_propozycji_zmieniona()

    def _ustaw_pominiete(self, pominiete: tuple[PominietaPozycja, ...]) -> None:
        self._pominiete = pominiete
        self._odswiez_etykiete_propozycji()

    def _odswiez_etykiete_propozycji(self) -> None:
        """Etykieta nad tabelą propozycji: liczba propozycji albo brak, a pod spodem pozycje pominięte z powodem."""
        if self._propozycje:
            tekst = (
                liczebnik(len(self._propozycje), "propozycja czeka", "propozycje czekają", "propozycji czeka")
                + " na decyzję. Zaznacz wiersz "
                "i kliknij „Zatwierdź…” albo „Odrzuć”."
            )
        else:
            tekst = (
                "Brak propozycji: pozycje bez faktury nie pasują do mikrorachunku "
                "podatkowego, rachunku składkowego ani żadnej reguły tytułu."
            )
        for m in self._pominiete:
            tekst += (
                f"\nPominięta pozycja #{m.pozycja_id} z {m.data_waluty}, kwota {formatuj_kwote(m.kwota)}: {m.powod}."
            )
        self._etykieta_propozycji.setText(tekst)

    def _ustaw_zaplaty_bez_mpp(self, zaplaty: tuple[ZaplataBezZnacznikaMpp, ...]) -> None:
        self._zaplaty_bez_mpp = zaplaty
        self._tabela_bez_mpp.setRowCount(len(zaplaty))
        for w, z in enumerate(zaplaty):
            self._tabela_bez_mpp.setItem(w, 0, QTableWidgetItem(z.data_waluty.isoformat()))
            self._tabela_bez_mpp.setItem(w, 1, QTableWidgetItem(f"{formatuj_kwote(z.kwota)} zł"))
            self._tabela_bez_mpp.setItem(w, 2, QTableWidgetItem(z.opis))
            self._tabela_bez_mpp.setItem(w, 3, QTableWidgetItem(f"#{z.faktura_zakupu_id}"))
        if zaplaty:
            self._etykieta_bez_mpp.setText(
                f"{len(zaplaty)} zapłat za faktury zakupu bez znacznika MPP. Bez znacznika JPK nie rozstrzyga progu 95 %. "
                "Zaznacz zapłatę i kliknij „Ustaw znacznik MPP…”."
            )
        else:
            self._etykieta_bez_mpp.setText("Wszystkie zapłaty za faktury zakupu mają znacznik MPP.")
        self._selekcja_bez_mpp_zmieniona()

    def _selekcja_bez_mpp_zmieniona(self) -> None:
        indeksy = self._tabela_bez_mpp.selectionModel().selectedRows()
        self._przycisk_znacznik_mpp.setEnabled(bool(indeksy) and indeksy[0].row() < len(self._zaplaty_bez_mpp))

    def _ustaw_pary_bez_roznicy(self, pary: tuple[ParaBezRoznicyKursowej, ...]) -> None:
        self._pary_bez_roznicy = pary
        self._tabela_pary_bez_roznicy.setRowCount(len(pary))
        for w, p in enumerate(pary):
            self._tabela_pary_bez_roznicy.setItem(w, 0, QTableWidgetItem(f"#{p.pozycja_id}"))
            self._tabela_pary_bez_roznicy.setItem(w, 1, QTableWidgetItem(p.data_waluty.isoformat()))
            self._tabela_pary_bez_roznicy.setItem(w, 2, QTableWidgetItem(f"{formatuj_kwote(p.kwota)} {p.waluta_kwoty}"))
            self._tabela_pary_bez_roznicy.setItem(w, 3, QTableWidgetItem(f"{p.typ} {p.numer}"))
            self._tabela_pary_bez_roznicy.setItem(w, 4, QTableWidgetItem(p.waluta))
        if pary:
            self._etykieta_pary_bez_roznicy.setText(
                f"{len(pary)} par z automatu w walucie obcej nie ma wpisu różnicy kursowej (art. 24c). "
                "Zaznacz parę i kliknij „Uzupełnij różnicę kursową…”: kurs NBP albo kwota w walucie faktury."
            )
        else:
            self._etykieta_pary_bez_roznicy.setText("Brak par z automatu bez różnicy kursowej.")
        self._selekcja_pary_bez_roznicy_zmieniona()

    def _selekcja_pary_bez_roznicy_zmieniona(self) -> None:
        indeksy = self._tabela_pary_bez_roznicy.selectionModel().selectedRows()
        self._przycisk_uzupelnij_roznice.setEnabled(bool(indeksy) and indeksy[0].row() < len(self._pary_bez_roznicy))

    def _ustaw_zaplaty_bez_daty(self, zaplaty: tuple[ZaplataBezDatyZlecenia, ...]) -> None:
        self._zaplaty_bez_daty = zaplaty
        self._tabela_bez_daty.setRowCount(len(zaplaty))
        for w, z in enumerate(zaplaty):
            self._tabela_bez_daty.setItem(w, 0, QTableWidgetItem(z.data_waluty.isoformat()))
            self._tabela_bez_daty.setItem(w, 1, QTableWidgetItem(f"{formatuj_kwote(z.kwota)} zł"))
            self._tabela_bez_daty.setItem(w, 2, QTableWidgetItem(z.opis))
            self._tabela_bez_daty.setItem(w, 3, QTableWidgetItem(f"#{z.faktura_zakupu_id}"))
        if zaplaty:
            self._etykieta_bez_daty.setText(
                f"{len(zaplaty)} "
                + (
                    "zapłata czeka"
                    if len(zaplaty) == 1
                    else "zapłaty czekają"
                    if len(zaplaty) < 5
                    else "zapłat czeka"
                )
                + " na datę zlecenia przelewu (faktury powyżej 15 000 zł). Bez niej program nie ocenia rachunku w wykazie ani statusu VAT "
                "dostawcy i nie wylicza kosztu. Zaznacz wiersz i kliknij „Ustaw datę zlecenia…”."
            )
        else:
            self._etykieta_bez_daty.setText("Wszystkie zapłaty za faktury zakupu mają datę zlecenia przelewu.")
        self._selekcja_bez_daty_zmieniona()

    def _selekcja_bez_daty_zmieniona(self) -> None:
        indeksy = self._tabela_bez_daty.selectionModel().selectedRows()
        self._przycisk_data_zlecenia.setEnabled(
            bool(indeksy) and indeksy[0].row() < len(self._zaplaty_bez_daty)
        )

    def _ustaw_reguly(self, reguly: tuple[Regula, ...]) -> None:
        self._reguly = reguly
        self._tabela_regul.setRowCount(len(reguly))
        for w, r in enumerate(reguly):
            self._tabela_regul.setItem(w, 0, QTableWidgetItem(r.wzorzec))
            self._tabela_regul.setItem(w, 1, QTableWidgetItem(r.rodzaj))
            self._tabela_regul.setItem(w, 2, QTableWidgetItem(r.etykieta))
        self._selekcja_regul_zmieniona()

    def _selekcja_sald_zmieniona(self) -> None:
        indeksy = self._tabela_sald.selectionModel().selectedRows()
        self._przycisk_rozstrzygnij_salda.setEnabled(
            bool(indeksy) and indeksy[0].row() < len(self._rozjazdy)
        )

    def _rozstrzygnij_salde(self) -> None:
        indeksy = self._tabela_sald.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._rozjazdy):
            return
        rozjazd = self._rozjazdy[indeksy[0].row()]
        uzasadnienie, zatwierdzono = QInputDialog.getText(
            self,
            "Rozstrzygnij rozjazd sald",
            f"Dlaczego salda wyciągu #{rozjazd.wyciag_id} różnią się od poprzedniego "
            "i co z tym zrobiono? Program nie przepina pozycji, tylko zapisuje tę decyzję.",
        )
        if not zatwierdzono or not uzasadnienie.strip():
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ROZSTRZYGNIJ_SALDA,
            polecenia.rozstrzygnij_rozjazd_salda_bankowy,
            rozjazd.wyciag_id,
            opis=f"Rozstrzygnięcie rozjazdu sald wyciągu #{rozjazd.wyciag_id}.",
            uzasadnienie=uzasadnienie.strip(),
        )

    def _po_rozstrzygnieciu_salda(self) -> None:
        QMessageBox.information(
            self, "Rozjazd sald", "Rozjazd rozstrzygnięty — pozycje nie zostały przepięte."
        )
        self._pokaz()

    def _ustaw_roznice(self, wiersze: tuple[WierszDoPoprawy, ...]) -> None:
        self._wiersze_roznic = wiersze
        self._tabela_roznic.setRowCount(len(wiersze))
        for w, r in enumerate(wiersze):
            rodzaj = "zakupu" if r.typ == "zakup" else "sprzedaży"
            self._tabela_roznic.setItem(w, 0, QTableWidgetItem(f"#{r.roznica_id}"))
            self._tabela_roznic.setItem(
                w, 1, QTableWidgetItem(f"faktura {rodzaj} {r.numer_faktury}, brutto {r.brutto} {r.waluta}")
            )
            self._tabela_roznic.setItem(w, 2, QTableWidgetItem(r.data_platnosci.isoformat()))
            self._tabela_roznic.setItem(w, 3, QTableWidgetItem(f"{r.kwota_waluty} {r.waluta}"))
        self._selekcja_roznic_zmieniona()

    def _selekcja_roznic_zmieniona(self) -> None:
        indeksy = self._tabela_roznic.selectionModel().selectedRows()
        self._przycisk_popraw_roznice.setEnabled(
            bool(indeksy)
            and indeksy[0].row() < len(self._wiersze_roznic)
            and self._wiersze_roznic[indeksy[0].row()].poprawialny
        )

    def _popraw_roznice(self) -> None:
        indeksy = self._tabela_roznic.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._wiersze_roznic):
            return
        wiersz = self._wiersze_roznic[indeksy[0].row()]
        kwota, zatwierdzono = QInputDialog.getText(
            self,
            "Popraw kwotę w walucie faktury",
            f"Ile w walucie faktury {wiersz.numer_faktury} pokrywa ta zapłata z rachunku w złotych? "
            "Wpisz kwotę z przelewu, program jej nie zgaduje.",
        )
        if not zatwierdzono or not kwota.strip():
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ROZNICA_POPRAW,
            polecenia.popraw_kwote_roznicy,
            wiersz.roznica_id,
            kwota_waluty=kwota.strip(),
            opis=f"Poprawka kwoty w walucie faktury, wiersz różnicy #{wiersz.roznica_id}.",
        )

    def _ustaw_salda(self, rozjazdy: tuple[RozjazdSalda, ...]) -> None:
        self._rozjazdy = rozjazdy
        self._tabela_sald.setRowCount(len(rozjazdy))
        for w, r in enumerate(rozjazdy):
            self._tabela_sald.setItem(w, 0, QTableWidgetItem(f"#{r.wyciag_id}"))
            self._tabela_sald.setItem(w, 1, QTableWidgetItem(r.rachunek_wlasny))
            self._tabela_sald.setItem(w, 2, QTableWidgetItem(r.roznica_tekst))
        if rozjazdy:
            self._etykieta_sald.setText("\n\n".join(r.opis for r in rozjazdy))
        else:
            self._etykieta_sald.setText("Salda zgodne — albo wyciągi bez sald (CSV).")

    # --- propozycje wpisów i reguły: akcje ---

    def _ustaw_date_zlecenia(self) -> None:
        indeksy = self._tabela_bez_daty.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._zaplaty_bez_daty):
            return
        zaplata = self._zaplaty_bez_daty[indeksy[0].row()]
        tekst, zatwierdzono = QInputDialog.getText(
            self,
            "Data zlecenia przelewu",
            f"Data zlecenia przelewu za zapłatę #{zaplata.pozycja_id} z {zaplata.data_waluty.isoformat()} "
            "(RRRR-MM-DD, dzień z potwierdzenia banku, nie później niż data waluty):",
        )
        if not zatwierdzono or not tekst.strip():
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DATA_ZLECENIA,
            polecenia.ustaw_date_zlecenia,
            zaplata.pozycja_id,
            opis=f"Data zlecenia przelewu dla pozycji wyciągu #{zaplata.pozycja_id}.",
            data_zlecenia=tekst.strip(),
        )

    def _ustaw_znacznik_mpp(self) -> None:
        indeksy = self._tabela_bez_mpp.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._zaplaty_bez_mpp):
            return
        zaplata = self._zaplaty_bez_mpp[indeksy[0].row()]
        odpowiedz = QMessageBox.question(
            self,
            "Znacznik MPP",
            f"Czy zapłacono za fakturę zakupu #{zaplata.faktura_zakupu_id} w mechanizmie podzielonej płatności "
            f"(MPP)? Zapłata #{zaplata.pozycja_id} z {zaplata.data_waluty.isoformat()}, "
            f"{formatuj_kwote(zaplata.kwota)} zł.\n\nTak: zapłacono w MPP. Nie: zwykłym przelewem. "
            "Anuluj: znacznik zostaje pusty.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
            # Zamknięcie okna klawiszem Esc to rezygnacja, a nie odpowiedź „nie”.
            QMessageBox.StandardButton.Cancel,
        )
        if odpowiedz not in (QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No):
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZNACZNIK_MPP,
            polecenia.ustaw_znacznik_mpp,
            zaplata.pozycja_id,
            opis=f"Znacznik MPP dla pozycji wyciągu #{zaplata.pozycja_id}.",
            zaplata_mpp=odpowiedz == QMessageBox.StandardButton.Yes,
            faktura_id=zaplata.faktura_zakupu_id,
        )

    def _uzupelnij_roznice(self) -> None:
        indeksy = self._tabela_pary_bez_roznicy.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._pary_bez_roznicy):
            return
        para = self._pary_bez_roznicy[indeksy[0].row()]
        tekst, zatwierdzono = QInputDialog.getText(
            self,
            "Różnica kursowa",
            f"Pozycja #{para.pozycja_id} ({para.typ} {para.numer}, {formatuj_kwote(para.kwota)} {para.waluta_kwoty}, "
            f"{para.data_waluty.isoformat()}).\n\n"
            "Przy rachunku w walucie faktury wpisz kurs NBP z ostatniego dnia roboczego przed zapłatą "
            "(np. 4,2500). Przy rachunku w złotych wpisz kwotę w walucie faktury, którą przelew pokrywa "
            "(np. 1000,00). Jedno pole: od tego, jaki jest rachunek, zależy, co program przyjmie.",
        )
        if not zatwierdzono or not tekst.strip():
            return
        wpisane = tekst.strip()
        if para.rachunek_waluta is None:
            # Bez waluty rachunku nie wiadomo, czy wpisana liczba to kurs, czy kwota w walucie faktury.
            QMessageBox.warning(
                self,
                "Brak waluty rachunku",
                "Rachunek tej pozycji nie ma waluty w kartotece, więc program nie wie, co znaczy wpisana liczba. "
                "Ustaw walutę rachunku (`bank rachunek ustaw-walute`), a potem uzupełnij różnicę.",
            )
            return
        rachunek_w_zlotych = para.rachunek_waluta == "PLN"
        self._wyslij_uzupelnienie(
            {
                "pozycja_id": para.pozycja_id,
                "kurs_platnosci": None if rachunek_w_zlotych else wpisane,
                "kwota_waluty": wpisane if rachunek_w_zlotych else None,
            }
        )

    def _wyslij_uzupelnienie(self, argumenty: dict[str, object], *, potwierdz_srodek: bool = False) -> None:
        """Wysyła uzupełnienie różnicy. Argumenty zostają zapamiętane, bo odmowa `bank.roznica_srodek_trwaly`
        ma je ponowić z potwierdzeniem, bez ponownego wpisywania kursu."""
        self._uzupelnienie_czeka = argumenty
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_UZUPELNIJ_ROZNICE,
            polecenia.uzupelnij_roznice_kursowa,
            argumenty["pozycja_id"],
            opis=f"Uzupełnienie różnicy kursowej dla pozycji wyciągu #{argumenty['pozycja_id']}.",
            kurs_platnosci=argumenty["kurs_platnosci"],
            kwota_waluty=argumenty["kwota_waluty"],
            potwierdz_srodek_trwaly=potwierdz_srodek,
        )

    def _zatwierdz(self) -> None:
        indeksy = self._tabela_propozycji.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._propozycje):
            return
        propozycja = self._propozycje[indeksy[0].row()]

        dialog = _DialogZatwierdzeniaPropozycji(propozycja, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        korekty = dialog.korekty()

        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZATWIERDZ,
            polecenia.zatwierdz_propozycje_bankowa,
            propozycja.pozycja_id,
            opis=(
                f"Zatwierdzenie propozycji wpisu #{propozycja.pozycja_id} "
                f"({propozycja.rodzaj})."
            ),
            okres=korekty["okres"],
            rodzaj_wplaty=korekty["rodzaj_wplaty"],
            data_wplaty=korekty["data_wplaty"],
            podzial=korekty["podzial"],
        )

    def _odrzucz(self) -> None:
        indeksy = self._tabela_propozycji.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._propozycje):
            return
        propozycja = self._propozycje[indeksy[0].row()]

        potwierdzenie = QMessageBox.question(
            self,
            "Odrzucić propozycję?",
            f"Odrzucić propozycję {propozycja.rodzaj} — {formatuj_kwote(propozycja.kwota)} zł "
            f"(pozycja #{propozycja.pozycja_id})? Pozycja zniknie z listy propozycji; cofnąć można ten wybór "
            "w „Rozstrzygniętych propozycjach wpisów”.",
        )
        if potwierdzenie != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ODRZUC,
            polecenia.odrzuc_propozycje_bankowa,
            propozycja.pozycja_id,
            opis=f"Odrzucenie propozycji wpisu #{propozycja.pozycja_id}.",
        )

    def _cofnij(self) -> None:
        indeksy = self._tabela_decyzji.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._decyzje):
            return
        decyzja = self._decyzje[indeksy[0].row()]

        potwierdzenie = QMessageBox.question(
            self,
            "Cofnąć decyzję?",
            f"Cofnąć decyzję o pozycji #{decyzja.pozycja_id} ({formatuj_kwote(decyzja.kwota)} zł)? "
            "Pozycja wróci do nierozliczonych. Wpłata utworzona przez zatwierdzenie zostanie usunięta; "
            "wpłata tylko dowiązana zostanie odpięta od pozycji.",
        )
        if potwierdzenie != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_COFNIJ,
            polecenia.cofnij_decyzje_propozycji_bankowa,
            decyzja.pozycja_id,
            opis=f"Cofnięcie decyzji o pozycji wyciągu #{decyzja.pozycja_id}.",
        )

    def _rozdziel_zakupu(self) -> None:
        # Kwoty wpisuje właściciel jako `ID:KWOTA;...`, jak w `bank rozdziel-zakupu`. Sumę i resztę sprawdza usługa,
        # okno tylko zbiera tekst.
        indeksy = self._tabela_do_przejrzenia.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._do_przejrzenia):
            QMessageBox.warning(
                self, "Rozdziel zapłatę zakupu", "Zaznacz wydatek na liście „do przejrzenia”, który chcesz rozdzielić."
            )
            return
        wiersz = self._do_przejrzenia[indeksy[0].row()]
        tekst, wpisano = QInputDialog.getText(
            self,
            "Rozdziel zapłatę zakupu",
            f"Faktury zakupu i kwoty z wydatku #{wiersz.pozycja_id} ({wiersz.kwota} zł), np. 12:1000,00; 13:230,00:",
        )
        if not wpisano:
            return
        przydzialy: list[tuple[int, str]] = []
        for czesc in (c.strip() for c in tekst.split(";")):
            if not czesc:
                continue
            id_txt, dwukropek, kwota = czesc.partition(":")
            if not dwukropek or not id_txt.strip().isdigit():
                QMessageBox.warning(
                    self, "Rozdziel zapłatę zakupu", f"Przydział {czesc!r} ma postać ID:KWOTA, np. 12:1000,00."
                )
                return
            przydzialy.append((int(id_txt), kwota.strip()))
        if not przydzialy:
            QMessageBox.warning(
                self, "Rozdziel zapłatę zakupu", "Podaj przynajmniej jedną fakturę i kwotę, np. 12:1000,00."
            )
            return
        # Nadpłata to decyzja człowieka, jak przy wpłacie: bez zgody usługa odmawia i mówi, co zrobić.
        zgoda = (
            QMessageBox.question(
                self,
                "Zgoda na nadpłatę",
                "Czy przydziały mają zostać przypisane, nawet gdy któryś jest większy niż reszta faktury? "
                "Raport rozrachunków pokaże wtedy kwotę do zwrotu. Bez zgody program odmówi.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )
        self._rozdzial_czeka = (wiersz.pozycja_id, przydzialy, zgoda)
        self._wyslij_rozdzial(None)

    def _wyslij_rozdzial(self, zaplata_mpp: bool | None) -> None:
        # Odpowiedź o MPP idzie tylko z odpowiedzi właściciela; `None` znaczy, że usługa sama odmówi, gdy jest potrzebna.
        if self._rozdzial_czeka is None:
            return
        pozycja_id, przydzialy, zgoda = self._rozdzial_czeka
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ROZDZIEL_ZAKUPU,
            polecenia.rozdziel_zaplate_zakupu,
            pozycja_id,
            opis=f"Rozdział wydatku #{pozycja_id} na {len(przydzialy)} faktur zakupu.",
            przydzialy=przydzialy,
            zaplata_mpp=zaplata_mpp,
            zgoda_na_nadplate=zgoda,
        )

    def _cofnij_rozdzial_zakupu(self) -> None:
        # Id wydatku wpisuje właściciel, bo rozdzielony wydatek nie ma wiersza w „do przejrzenia”.
        pozycja_id, wpisano = QInputDialog.getInt(
            self, "Cofnij rozdział zakupu", "Id wydatku z wyciągu:", 1, 1, 2_000_000_000
        )
        if not wpisano:
            return
        potwierdzenie = QMessageBox.question(
            self,
            "Cofnąć rozdział zakupu?",
            f"Cofnąć rozdział wydatku #{pozycja_id} na faktury zakupu? Faktury wrócą do nieopłaconych.",
        )
        if potwierdzenie != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_COFNIJ_ROZDZIAL_ZAKUPU,
            polecenia.cofnij_rozdzial_zakupu,
            pozycja_id,
            opis=f"Cofnięcie rozdziału wydatku #{pozycja_id}.",
        )

    def _cofnij_brak(self) -> None:
        # Id pozycji wpisuje właściciel, bo pozycja z rozstrzygnięciem „brak dopasowania” nie ma wiersza na tym ekranie.
        pozycja_id, wpisano = QInputDialog.getInt(
            self, "Cofnij „brak dopasowania”", "Id pozycji wyciągu:", 1, 1, 2_000_000_000
        )
        if not wpisano:
            return
        potwierdzenie = QMessageBox.question(
            self,
            "Cofnąć rozstrzygnięcie?",
            f"Cofnąć rozstrzygnięcie „brak dopasowania” pozycji wyciągu #{pozycja_id}? Pozycja wróci do przejrzenia.",
        )
        if potwierdzenie != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_COFNIJ_BRAK,
            polecenia.cofnij_brak_dopasowania,
            pozycja_id,
            opis=f"Cofnięcie rozstrzygnięcia „brak dopasowania” pozycji wyciągu #{pozycja_id}.",
        )

    def _po_cofnieciu_brak(self) -> None:
        QMessageBox.information(
            self,
            "Cofnięcie „brak dopasowania”",
            "Rozstrzygnięcie cofnięte — pozycja wróciła do przejrzenia. Uruchom „Dopasuj automatycznie”, żeby ją zobaczyć na liście.",
        )
        self._pokaz()

    def _po_rozdziale_zakupu(self) -> None:
        # Rozdzielona pozycja znika z lokalnej listy „do przejrzenia”: odświeżenie z bazy tej listy nie zmienia.
        if self._rozdzial_czeka is not None:
            pozycja_id, _, _ = self._rozdzial_czeka
            self._rozdzial_czeka = None
            self._ustaw_do_przejrzenia(tuple(w for w in self._do_przejrzenia if w.pozycja_id != pozycja_id))
        QMessageBox.information(
            self,
            "Rozdział zapłaty zakupu",
            "Zmiana zapisana. Rozdzielony wydatek znika z listy „do przejrzenia”, a po cofnięciu na nią wraca.",
        )
        self._pokaz()

    def _po_cofnieciu_rozdzialu_zakupu(self) -> None:
        QMessageBox.information(
            self,
            "Cofnięcie rozdziału zakupu",
            "Rozdział cofnięty — wydatek wróci do przejrzenia. Uruchom „Dopasuj automatycznie”, żeby go zobaczyć na liście.",
        )
        self._pokaz()

    def _mpp_rozstrzygnij(self) -> None:
        # Id zapłaty, faktury i rodzaj wpisuje właściciel: rozstrzygnięcie dotyczy karty ze Skrzynki, a nie wiersza tej tabeli.
        from datetime import date

        tytul = "Rozstrzygnij zapłatę poza MPP"
        pozycja_id, wpisano = QInputDialog.getInt(self, tytul, "Id zapłaty z wyciągu:", 1, 1, 2_000_000_000)
        if not wpisano:
            return
        faktura_id, wpisano = QInputDialog.getInt(self, tytul, "Id faktury zakupu:", 1, 1, 2_000_000_000)
        if not wpisano:
            return
        etykieta, wybrano = QInputDialog.getItem(
            self, tytul, "Rodzaj:", [e for e, _ in _RODZAJE_MPP_OKNO], 0, False
        )
        if not wybrano:
            return
        rodzaj = dict(_RODZAJE_MPP_OKNO)[etykieta]
        tekst, wpisano = QInputDialog.getText(self, tytul, "Dzień potwierdzenia (RRRR-MM-DD):")
        if not wpisano:
            return
        try:
            dzien = date.fromisoformat(tekst.strip())
        except ValueError:
            QMessageBox.warning(self, tytul, "Data w formacie RRRR-MM-DD.")
            return
        potwierdzenie = QMessageBox.question(
            self,
            "Zapisać rozstrzygnięcie?",
            f"Zapisać rozstrzygnięcie „{etykieta}” dla zapłaty #{pozycja_id} za fakturę #{faktura_id}? "
            "Znacznik MPP się nie zmieni.",
        )
        if potwierdzenie != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_MPP_ROZSTRZYGNIJ,
            polecenia.zapisz_rozstrzygniecie_mpp,
            pozycja_id,
            faktura_id,
            rodzaj=rodzaj,
            data=dzien,
            opis=f"Rozstrzygnięcie zapłaty #{pozycja_id} za fakturę #{faktura_id}.",
        )

    def _mpp_cofnij(self) -> None:
        tytul = "Cofnij rozstrzygnięcie MPP"
        pozycja_id, wpisano = QInputDialog.getInt(self, tytul, "Id zapłaty z wyciągu:", 1, 1, 2_000_000_000)
        if not wpisano:
            return
        faktura_id, wpisano = QInputDialog.getInt(self, tytul, "Id faktury zakupu:", 1, 1, 2_000_000_000)
        if not wpisano:
            return
        etykieta, wybrano = QInputDialog.getItem(
            self, tytul, "Rodzaj:", [e for e, _ in _RODZAJE_MPP_OKNO], 0, False
        )
        if not wybrano:
            return
        rodzaj = dict(_RODZAJE_MPP_OKNO)[etykieta]
        potwierdzenie = QMessageBox.question(
            self,
            "Cofnąć rozstrzygnięcie?",
            f"Cofnąć rozstrzygnięcie „{etykieta}” zapłaty #{pozycja_id} za fakturę #{faktura_id}? "
            "Karta zapłaty poza MPP wróci do Skrzynki.",
        )
        if potwierdzenie != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_MPP_COFNIJ,
            polecenia.cofnij_rozstrzygniecie_mpp,
            pozycja_id,
            faktura_id,
            rodzaj=rodzaj,
            opis=f"Cofnięcie rozstrzygnięcia zapłaty #{pozycja_id} za fakturę #{faktura_id}.",
        )

    def _po_mpp_rozstrzygnieciu(self) -> None:
        QMessageBox.information(
            self,
            "Rozstrzygnięcie zapłaty poza MPP",
            "Rozstrzygnięcie zapisane. Skrzynka pracy pokaże zmianę po ponownym odczycie.",
        )
        self._pokaz()

    def _po_mpp_cofnieciu(self) -> None:
        QMessageBox.information(
            self,
            "Cofnięcie rozstrzygnięcia zapłaty poza MPP",
            "Rozstrzygnięcie cofnięte. Karta zapłaty poza MPP wraca do Skrzynki pracy.",
        )
        self._pokaz()

    def _po_cofnieciu_przypisania(self) -> None:
        QMessageBox.information(
            self,
            "Cofnięcie przypisania",
            "Przypisanie cofnięte — pozycja wróciła do przejrzenia. Uruchom „Dopasuj automatycznie”, żeby ją zobaczyć na liście.",
        )
        self._pokaz()

    def _po_cofnieciu(self, zdanie: str | None) -> None:
        tekst = "Decyzja cofnięta — pozycja wróciła do nierozliczonych."
        QMessageBox.information(
            self,
            "Cofnięcie decyzji",
            tekst if zdanie is None else f"{tekst} {zdanie}",
        )
        self._pokaz()

    def _po_decyzji_propozycji(self, wynik: WynikZatwierdzeniaPropozycji | None) -> None:
        if wynik is not None:
            if wynik.wplaty:
                tekst = "\n".join(
                    f"pozycja #{wynik.pozycja_id}: "
                    f"{'dowiązano istniejącą wpłatę' if w.dowiazana else 'wpłata'} id={w.wplata_id} "
                    f"({w.rodzaj}, {formatuj_kwote(w.kwota)} zł, okres {wynik.okres})."
                    + ("" if w.zdanie is None else f" {w.zdanie}")
                    for w in wynik.wplaty
                )
            else:
                tekst = f"pozycja #{wynik.pozycja_id}: zapisano klasyfikację „{wynik.rodzaj}”."
            QMessageBox.information(self, "Zatwierdzenie propozycji", tekst)
        else:
            QMessageBox.information(
                self,
                "Odrzucenie propozycji",
                "Propozycja odrzucona. Cofnąć ją można w „Rozstrzygniętych propozycjach wpisów”."
            )
        self._pokaz()

    def _dodaj_regule(self) -> None:
        dialog = _DialogRegulyTytulu(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        wzorzec, rodzaj, etykieta = dialog.wartosci()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_REGULA_DODAJ,
            polecenia.dodaj_regule_bankowa,
            opis=f"Dodanie reguły tytułu „{wzorzec}”.",
            wzorzec=wzorzec,
            rodzaj=rodzaj,
            etykieta=etykieta,
        )

    def _usun_regule(self) -> None:
        indeksy = self._tabela_regul.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._reguly):
            return
        regula = self._reguly[indeksy[0].row()]
        potwierdzenie = QMessageBox.question(
            self,
            "Usunąć regułę?",
            f"Usunąć regułę „{regula.etykieta}” (wzorzec: „{regula.wzorzec}”)?",
        )
        if potwierdzenie != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_REGULA_USUN,
            polecenia.usun_regule_bankowa,
            regula.regula_id,
            opis=f"Usunięcie reguły tytułu #{regula.regula_id}.",
        )

    def _po_decyzji_reguly(self, komunikat: str) -> None:
        QMessageBox.information(self, "Reguły tytułów", komunikat)
        self._pokaz()

    def _po_rozstrzygnieciu(self) -> None:
        # Zdejmij rozstrzygniętą pozycję z LOKALNEJ listy „do
        # przejrzenia" (nie ma osobnego czystego odczytu tej listy —
        # patrz docstring modułu) i odśwież stan/nierozliczone (pozycja
        # właśnie przestała nimi być). Bez ponownego „Dopasuj
        # automatycznie": to byłaby druga mutacja bez powodu, tylko po
        # to, żeby odświeżyć widok.
        pozycja_id = self._pozycja_w_trakcie_rozstrzygania
        self._pozycja_w_trakcie_rozstrzygania = None
        if pozycja_id is not None:
            self._ustaw_do_przejrzenia(
                tuple(w for w in self._do_przejrzenia if w.pozycja_id != pozycja_id)
            )
        self._pokaz()

    def _eksportuj_wyciagi(self) -> None:
        # Rok wyciągów to rok z pola Okres (RRRR-MM). Bez okresu nie ma roku, a program nie zgaduje go.
        okres = self._pole_okres.text().strip()
        if len(okres) != 7 or okres[4] != "-" or not (okres[:4].isdigit() and okres[5:].isdigit()):
            QMessageBox.warning(self, "Brak danych", "Podaj okres (RRRR-MM); jego rok wybiera wyciągi do eksportu.")
            return
        rok = int(okres[:4])
        self._kontekst.wyslij(
            self._watek,
            _POL_EKSPORT_WYCIAGOW,
            polecenia.eksportuj_wyciagi,
            rok=rok,
            opis=f"Eksport wyciągów za {rok}",
        )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) pokazywałby okno komunikatu opisujące podmiot,
        # który nie jest już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_UZUPELNIJ_ROZNICE and self._uzupelnienie_czeka is not None:
            czekajace, self._uzupelnienie_czeka = self._uzupelnienie_czeka, None
            if isinstance(wyjatek, BankError) and wyjatek.kod == "bank.roznica_srodek_trwaly":
                # Program nie zgaduje, czy zapłata była za środek przed przyjęciem: pokazuje odmowę i pyta właściciela.
                if self._zapytaj_o_srodek_roznicy(str(wyjatek)):
                    self._wyslij_uzupelnienie(czekajace, potwierdz_srodek=True)
                    return
        if id_polecenia == _POL_ROZDZIEL_ZAKUPU and self._rozdzial_czeka is not None:
            if isinstance(wyjatek, BankError) and wyjatek.kod == "bank.mpp_brak_odpowiedzi":
                # Program nie zgaduje MPP: pytamy właściciela i ponawiamy ten sam rozdział z jego odpowiedzią.
                odpowiedz = self._zapytaj_o_mpp_rozdzialu(str(wyjatek))
                if odpowiedz is not None:
                    self._wyslij_rozdzial(odpowiedz)
                    return
            self._rozdzial_czeka = None
        # Odmowa nic nie zmienia w bazie, więc pozycja zostaje na liście. Zapadka „w trakcie” zostaje
        # wyzerowana, bo inaczej następne udane polecenie zdjęłoby z listy pozycję, której nie dotyczyło.
        self._pozycja_w_trakcie_rozstrzygania = None
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    def _zapytaj_o_srodek_roznicy(self, tekst: str) -> bool:
        """Pytanie o zgodę po odmowie `bank.roznica_srodek_trwaly`. „Nie” zostawia odmowę bez zapisu, a
        domyślny przycisk to „Nie”, więc Enter nie zgadza się za właściciela."""
        pytanie = QMessageBox(self)
        pytanie.setWindowTitle("Zapłata za środek trwały")
        pytanie.setText(
            f"{tekst}\n\nCzy ta zapłata była przed przyjęciem środka trwałego do używania? Jeśli tak, zapisz ją bez wpisu KPiR."
        )
        przycisk_tak = pytanie.addButton("Tak, zapisz bez KPiR", QMessageBox.ButtonRole.YesRole)
        przycisk_nie = pytanie.addButton("Nie", QMessageBox.ButtonRole.NoRole)
        pytanie.setDefaultButton(przycisk_nie)
        pytanie.exec()
        return pytanie.clickedButton() is przycisk_tak

    def _zapytaj_o_mpp_rozdzialu(self, tekst: str) -> bool | None:
        """Pytanie o MPP po odmowie `bank.mpp_brak_odpowiedzi`. `None`, gdy właściciel anuluje: bez wybranej odpowiedzi
        rozdział się nie zapisuje, a przycisk „Anuluj” jest domyślny, więc Enter nie wybiera MPP za niego."""
        pytanie = QMessageBox(self)
        pytanie.setWindowTitle("Rozdział zapłaty zakupu")
        pytanie.setText(
            f"{tekst}\n\nCzy zapłacono w MPP? Odpowiedź dotyczy całego przelewu: „tak” zapisuje się przy każdej "
            "fakturze przelewu, „nie” tylko przy tych, które jej wymagają."
        )
        przycisk_tak = pytanie.addButton("Tak, w MPP", QMessageBox.ButtonRole.YesRole)
        przycisk_nie = pytanie.addButton("Nie, zwykłym przelewem", QMessageBox.ButtonRole.NoRole)
        przycisk_anuluj = pytanie.addButton("Anuluj", QMessageBox.ButtonRole.RejectRole)
        pytanie.setDefaultButton(przycisk_anuluj)
        pytanie.exec()
        klikniety = pytanie.clickedButton()
        if klikniety is przycisk_tak:
            return True
        if klikniety is przycisk_nie:
            return False
        return None

    # --- stan przycisków ---

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        self._przycisk_pokaz.setEnabled(not zajety)
        self._pole_okres.setEnabled(not zajety)
        self._przycisk_dopasuj.setEnabled(not zajety)
        self._przycisk_domknij.setEnabled(not zajety)
        self._przycisk_zaliczka.setEnabled(not zajety)
        self._przycisk_rozlicz.setEnabled(not zajety)
        self._przycisk_cofnij_rozliczenie.setEnabled(not zajety)
        self._przycisk_import_csv.setEnabled(not zajety)
        self._przycisk_import_mt940.setEnabled(not zajety)
        self._przycisk_dodaj_regule.setEnabled(not zajety)
        if zajety:
            self._przycisk_rozstrzygnij.setEnabled(False)
            self._przycisk_rozdziel.setEnabled(False)
            self._przycisk_rozdziel_zakupu.setEnabled(False)
            self._przycisk_rozstrzygnij_salda.setEnabled(False)
            self._przycisk_zatwierdz.setEnabled(False)
            self._przycisk_odrzucz.setEnabled(False)
            self._przycisk_cofnij.setEnabled(False)
            self._przycisk_usun_regule.setEnabled(False)
            self._przycisk_data_zlecenia.setEnabled(False)
        else:
            self._selekcja_do_przejrzenia_zmieniona()
            self._selekcja_bez_daty_zmieniona()
            self._selekcja_propozycji_zmieniona()
            self._selekcja_decyzji_zmieniona()
            self._selekcja_regul_zmieniona()
            self._selekcja_sald_zmieniona()

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    # --- akcje ---

    def _dopasuj(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DOPASUJ,
            polecenia.dopasuj_wyciag_i_eksportuj,
            opis="Dopasowanie automatyczne wyciągu bankowego do faktur.",
        )

    def _importuj_csv(self) -> None:
        """Wyciąg CSV z dysku tego komputera: ta sama usługa co `bank import-csv` i strona.
        W trybie zdalnym plik idzie bajtami do `importuj_csv_wyciagu_z_bajtow`, tak jak podgląd JPK
        w `vat_jpk`: ścieżka laptopa nie dojdzie do serwera."""
        sciezka, _ = QFileDialog.getOpenFileName(self, "Wybierz wyciąg CSV", "", "Wyciąg CSV (*.csv)")
        if not sciezka:
            return
        dialog = _ImportCsvDialog(Path(sciezka).name, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        opis = f"Import wyciągu CSV {Path(sciezka).name}."
        if self._watek.tryb_zdalny:
            bajty = self._czytaj_wyciag(sciezka)
            if bajty is None:
                return
            self._ustaw_zajety(True)
            self._kontekst.wyslij(
                self._watek,
                _POL_IMPORT_CSV,
                polecenia.importuj_csv_wyciagu_z_bajtow,
                Path(sciezka).name,
                bajty,
                rachunek_wlasny=dialog.rachunek(),
                opis=opis,
            )
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IMPORT_CSV,
            polecenia.importuj_csv_wyciagu,
            Path(sciezka),
            rachunek_wlasny=dialog.rachunek(),
            opis=opis,
        )

    def _importuj_mt940(self) -> None:
        """Wyciąg MT940 z dysku tego komputera: ta sama usługa co `bank import-mt940` i strona.
        W trybie zdalnym plik idzie bajtami do `importuj_mt940_z_bajtow`. Rachunku nie pyta,
        bo MT940 niesie go w nagłówku."""
        sciezka, _ = QFileDialog.getOpenFileName(
            self, "Wybierz wyciąg MT940", "", "Wyciąg MT940 (*.mt940 *.sta)"
        )
        if not sciezka:
            return
        opis = f"Import wyciągu MT940 {Path(sciezka).name}."
        if self._watek.tryb_zdalny:
            bajty = self._czytaj_wyciag(sciezka)
            if bajty is None:
                return
            self._ustaw_zajety(True)
            self._kontekst.wyslij(
                self._watek,
                _POL_IMPORT_MT940,
                polecenia.importuj_mt940_z_bajtow,
                Path(sciezka).name,
                bajty,
                opis=opis,
            )
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IMPORT_MT940,
            polecenia.importuj_mt940_wyciagu,
            Path(sciezka),
            opis=opis,
        )

    def _czytaj_wyciag(self, sciezka: str) -> bytes | None:
        """Bajty wyciągu z dysku laptopa do wysyłki zdalnej. Brak odczytu to komunikat, nie wysyłka."""
        try:
            return Path(sciezka).read_bytes()
        except OSError as blad:
            QMessageBox.warning(self, "Nie da się odczytać pliku", str(blad))
            return None

    def _pokaz_wynik_importu(self, wynik: WynikImportu, tytul: str) -> None:
        tresc = (
            f"Pozycji w pliku: {wynik.liczba_pozycji}. Zaimportowane: {len(wynik.zaimportowane)}, "
            f"pominięte duplikaty: {wynik.pominiete_duplikaty}."
        )
        if wynik.mozliwe_duplikaty:
            tresc += f"\n\nUWAGA: {zdanie_o_mozliwych_duplikatach(wynik.mozliwe_duplikaty)}"
        if wynik.ostrzezenie_eksportu:
            tresc += f" OSTRZEŻENIE: {wynik.ostrzezenie_eksportu}"
        QMessageBox.information(self, tytul, tresc)

    def _domknij_rozrachunki(self) -> None:
        """Tor ksiąg handlowych: zamienia dopasowania bankowe na dekrety
        wpłat i rozliczenia rozrachunków (`polecenia
        .domknij_rozrachunki_z_wyciagu` → `uslugi.ksiegi_dokumenty
        .domknij_rozrachunki_z_wyciagu`). Bez zakresu dat —
        jak `ksiegi rozrachunki domknij` w wierszu poleceń, obejmuje CAŁY
        wyciąg, tak samo jak `bank dopasuj` obok."""
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DOMKNIJ,
            polecenia.domknij_rozrachunki_z_wyciagu,
            opis="Domknięcie rozrachunków po dopasowaniu bankowym.",
        )

    def _pytaj_o_id(self, pytanie: str) -> int | None:
        """Numer wpisany przez człowieka. Pusty albo nie dodatni to odmowa, nie domyślne 1.
        Anulowanie zwraca None bez komunikatu."""
        tekst, ok = QInputDialog.getText(self, "Zwrot albo dopłata zaliczki", pytanie)
        if not ok:
            return None
        czysty = tekst.strip()
        if not czysty.isdecimal() or int(czysty) <= 0:
            QMessageBox.warning(
                self, "Zwrot albo dopłata zaliczki", "Podaj numer dodatni, np. 12. Program nie wybiera go za ciebie."
            )
            return None
        return int(czysty)

    def _zaliczka_z_wyciagu(self) -> None:
        """Zwrot nadpłaty zaliczki albo dopłata do niej z pozycji wyciągu: ta sama usługa co
        `ksiegi rozrachunki zaliczka-z-wyciagu` i strona. Pozycja zwrotu nie ma dopasowania
        bankowego, więc lista nierozliczonych jej nie pokazuje; numery podaje się wprost."""
        pozycja = self._pytaj_o_id("Id pozycji wyciągu (kwota ujemna to zwrot):")
        if pozycja is None:
            return
        faktura = self._pytaj_o_id("Id faktury zaliczkowej ZAL albo jej korekty:")
        if faktura is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZALICZKA,
            polecenia.ksieguj_ruch_zaliczki_z_wyciagu,
            opis=f"Zwrot albo dopłata zaliczki: pozycja wyciągu #{pozycja}, faktura #{faktura}.",
            pozycja_id=pozycja,
            faktura_id=faktura,
        )

    def _pokaz_wynik_zaliczki(self, wynik) -> None:
        rodzaj = "zwrot nadpłaty" if wynik.rodzaj == "zwrot" else "dopłata"
        QMessageBox.information(
            self,
            "Zwrot albo dopłata zaliczki",
            f"Pozycja #{wynik.pozycja_id}: {rodzaj} {wynik.kwota} zł na zaliczkę #{wynik.faktura_id}, "
            f"dekret {wynik.dekret_id}.",
        )

    def _pokaz_wynik_domkniecia(self, wynik: WynikDomkniecia) -> None:
        tresc = f"Domknięto rozrachunków: {len(wynik.domkniete)}."
        for pominieta in wynik.pominiete:
            tresc += f"\nPozycja {pominieta.pozycja_id} pominięta: {pominieta.powod}"
        QMessageBox.information(self, "Domknięcie rozrachunków", tresc)

    def _rozdziel(self) -> None:
        """Rozdział wybranej wpłaty na kilka faktur sprzedaży w złotych; wypłatę rozdziela `_rozdziel_zakupu`.
        Kwoty wpisuje człowiek jako `ID:KWOTA;...`, jak w `bank rozdziel` i na stronie. Sumę i resztę sprawdza
        usługa, okno zbiera tekst i zgodę na nadpłatę."""
        indeksy = self._tabela_do_przejrzenia.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._do_przejrzenia):
            return
        wiersz = self._do_przejrzenia[indeksy[0].row()]
        tekst, ok = QInputDialog.getText(
            self,
            "Rozdziel wpłatę",
            f"Faktury sprzedaży i kwoty z wpłaty #{wiersz.pozycja_id} ({wiersz.kwota} zł), np. 12:1230,00; 13:100,00:",
        )
        if not ok:
            return
        przydzialy: list[tuple[int, str]] = []
        for para in (czesc.strip() for czesc in tekst.split(";") if czesc.strip()):
            id_txt, dwukropek, kwota = para.partition(":")
            if not dwukropek or not id_txt.strip().isdigit():
                QMessageBox.warning(self, "Rozdziel wpłatę", f"Przydział {para!r} ma postać ID:KWOTA, np. 12:1230,00.")
                return
            przydzialy.append((int(id_txt), kwota.strip()))
        if not przydzialy:
            return
        # Nadpłata to decyzja człowieka: bez tej zgody usługa odmawia i mówi, co zrobić.
        zgoda = (
            QMessageBox.question(
                self,
                "Zgoda na nadpłatę",
                "Czy przydziały mają zostać przypisane, nawet gdy któryś jest większy niż reszta faktury? "
                "Raport rozrachunków pokaże wtedy kwotę do zwrotu. Bez zgody program odmówi.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )
        self._pozycja_w_trakcie_rozstrzygania = wiersz.pozycja_id
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ROZDZIEL,
            polecenia.rozdziel_wplate,
            wiersz.pozycja_id,
            opis=f"Rozdział wpłaty #{wiersz.pozycja_id} na {len(przydzialy)} faktur sprzedaży.",
            przydzialy=przydzialy,
            zgoda_na_nadplate=zgoda,
        )

    def _cofnij_przypisanie(self) -> None:
        """Cofnięcie przypisania pozycji wyciągu do faktury: numer pozycji z okna, ta sama usługa co CLI i strona.
        Id wpisuje właściciel, bo przypisana pozycja nie ma wiersza na tym ekranie. Potwierdzenie przed zapisem,
        bo cofnięcie zmienia też KPiR (storno różnicy kursowej)."""
        pozycja, ok = QInputDialog.getInt(
            self, "Cofnij przypisanie", "Id pozycji wyciągu, której przypisanie cofasz:", 1, 1, 2147483647
        )
        if not ok:
            return
        potwierdzenie = QMessageBox.question(
            self,
            "Cofnąć przypisanie?",
            f"Cofnąć przypisanie pozycji wyciągu #{pozycja} do faktury? Pozycja wróci do przejrzenia. "
            "Różnica kursowa z KPiR dostanie storno w miesiącu pierwotnego wpisu.",
        )
        if potwierdzenie != QMessageBox.StandardButton.Yes:
            return
        # Cofnięcie nie zdejmuje żadnej pozycji z listy „do przejrzenia”, więc nie może zostać zapadki
        # po poprzedniej, odrzuconej operacji (`_po_rozstrzygnieciu` zdjąłby z listy tamtą pozycję).
        self._pozycja_w_trakcie_rozstrzygania = None
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_COFNIJ_PRZYPISANIE,
            polecenia.cofnij_przypisanie,
            pozycja,
            opis=f"Cofnięcie przypisania pozycji wyciągu #{pozycja} do faktury.",
        )

    def _rozlicz_rozrachunek(self) -> None:
        """Rozliczenie rozrachunku zapisem wpłaty, bez domykania z wyciągu. Numery podaje się wprost, tak jak w
        `ksiegi rozrachunki rozlicz`; kwota pusta znaczy "ile się da", jak w usłudze."""
        rozrachunek, ok = QInputDialog.getInt(
            self, "Rozlicz rozrachunek", "Id rozrachunku (naleznosci albo zobowiazania):", 1, 1, 2147483647
        )
        if not ok:
            return
        zapis, ok = QInputDialog.getInt(
            self, "Rozlicz rozrachunek", "Id zapisu rozliczającego (wpłata z księg):", 1, 1, 2147483647
        )
        if not ok:
            return
        # Pozycja wyciągu to dowód zapłaty z banku: bez niej domknięcie z wyciągu zaksięguje tę wpłatę drugi raz.
        pozycja, ok = QInputDialog.getText(
            self, "Rozlicz rozrachunek", "Id pozycji wyciągu (puste: zapłata nie szła przez bank):"
        )
        if not ok:
            return
        pozycja_tekst = pozycja.strip()
        if pozycja_tekst and (not pozycja_tekst.isdecimal() or int(pozycja_tekst) <= 0):
            QMessageBox.warning(self, "Rozlicz rozrachunek", "Id pozycji wyciągu to dodatnia liczba albo puste pole.")
            return
        kwota, ok = QInputDialog.getText(
            self, "Rozlicz rozrachunek", "Kwota (puste: ile się da):"
        )
        if not ok:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ROZLICZ,
            polecenia.rozlicz_rozrachunek,
            opis=f"Rozliczenie rozrachunku #{rozrachunek} zapisem #{zapis}.",
            rozrachunek_id=rozrachunek,
            zapis_id=zapis,
            kwota=kwota.strip() or None,
            wyciag_pozycja_id=int(pozycja_tekst) if pozycja_tekst else None,
        )

    def _cofnij_rozliczenie(self) -> None:
        """Cofnięcie powiązania rozliczenia. Zapisy zostają (jak `ksiegi rozrachunki cofnij`)."""
        rozliczenie, ok = QInputDialog.getInt(
            self, "Cofnij rozliczenie", "Id rozliczenia, którego powiązanie cofasz:", 1, 1, 2147483647
        )
        if not ok:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_COFNIJ_ROZLICZENIE,
            polecenia.cofnij_rozliczenie,
            opis=f"Cofnięcie rozliczenia #{rozliczenie}.",
            rozliczenie_id=rozliczenie,
        )

    def _rozstrzygnij(self) -> None:
        indeksy = self._tabela_do_przejrzenia.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._do_przejrzenia):
            return
        wiersz = self._do_przejrzenia[indeksy[0].row()]

        dialog = _DialogRozstrzygniecia(wiersz, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        typ, faktura_id = dialog.wybor()

        self._pozycja_w_trakcie_rozstrzygania = wiersz.pozycja_id
        self._ustaw_zajety(True)
        if typ == "brak":
            self._kontekst.wyslij(
                self._watek,
                _POL_ROZSTRZYGNIJ,
                polecenia.oznacz_bez_dopasowania,
                wiersz.pozycja_id,
                opis=f"Rozstrzygnięcie pozycji wyciągu #{wiersz.pozycja_id}: brak dopasowania.",
            )
        else:
            assert faktura_id is not None
            self._kontekst.wyslij(
                self._watek,
                _POL_ROZSTRZYGNIJ,
                polecenia.zatwierdz_dopasowanie,
                wiersz.pozycja_id,
                opis=(
                    f"Rozstrzygnięcie pozycji wyciągu #{wiersz.pozycja_id}: "
                    f"dopasowanie ręczne do faktury {typ} id={faktura_id}."
                ),
                faktura_id=faktura_id,
                typ=typ,
                kurs_platnosci=dialog.kurs(),
                zaplata_mpp=dialog.mpp(),
                kwota_waluty=dialog.kwota_waluty(),
                data_zlecenia=dialog.data_zlecenia(),
                zgoda_na_nadplate=dialog.zgoda_na_nadplate(),
                potwierdz_srodek_trwaly=dialog.potwierdz_srodek(),
            )
