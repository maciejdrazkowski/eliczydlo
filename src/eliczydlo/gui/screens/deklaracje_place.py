"""Ekran „Płace > PIT-4R i PIT-11" — roczne deklaracje płatnika i informacje PIT-11.

Czynności: zapis XML PIT-4R z wydrukiem kontrolnym, odnotowanie złożenia z wybranego
pliku, adres zamieszkania i kod urzędu do PIT-11, wystawienie informacji PIT-11.
Ekran niczego nie liczy: pliki, wydruki i stan osób czyta przez `gui.polecenia`
(adaptery `klienci/polecenia.py`), a odmowy usługi wracają jako błąd domenowy.
Rok podaje użytkownik; program nie wybiera roku za niego. PIT-4R i PIT-11 składa
płatnik sam, więc ekran nie wysyła niczego do urzędu.
"""

from __future__ import annotations

import shutil
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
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

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import (
    formatuj_kwote,
    formatuj_kwote_z_odstepem,
    kwota_groszy,
    parsuj_kwote,
    parsuj_udzial_procent,
)
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy, potwierdz_nieodwracalne
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, PobieraczPlikow, opis_pliku
from eliczydlo.gui.powloka import (
    Karta,
    KafelekLiczby,
    NakladkaZajetosci,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.uklady import RzadZawijany, uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import PlikZLaptopa, potwierdzone_w_dialogu
from eliczydlo.uslugi.dywidenda import StanRyczaltu, WpisWspolnika, WynikDywidendy, WynikOdsetek
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi import rezydencja as uslugi_rezydencja
from eliczydlo.podatki.pcc import KIERUNKI, POZYCZKA_DLA_WSPOLNIKA
from eliczydlo.uslugi.pozyczka_wspolnika import WynikPozyczkiWspolnika
from eliczydlo.uslugi.rezydencja import OSOBY as OSOBY_REZYDENCJI, Rezydencja, ZDANIE_BRAK_REZYDENCJI
from eliczydlo.uslugi.place import PlikPit4R, PlikPit8ar, WierszPit11, WynikWystawieniaPit11

if TYPE_CHECKING:
    # Tylko adnotacje: reguła 3 zakazuje `decimal` w `gui/**` w czasie działania.
    from decimal import Decimal

_POL_STAN = "deklaracje_place_stan"
_POL_ZAPISZ = "deklaracje_place_zapisz_pit4r"
_POL_ODNOTUJ = "deklaracje_place_odnotuj_pit4r"
_POL_ADRES = "deklaracje_place_adres_pit11"
_POL_ADRES_STAN = "deklaracje_place_adres_pit11_stan"
_POL_WYSTAW = "deklaracje_place_wystaw_pit11"
_POL_WNIOSEK = "deklaracje_place_wniosek_pit11"
_POL_DYWIDENDA = "deklaracje_place_dywidenda"
_POL_RYCZALT = "deklaracje_place_stan_ryczaltu_dywidendy"
_POL_ODSETKI = "deklaracje_place_odsetki_wspolnika"
_POL_WPISY = "deklaracje_place_wyplaty_wspolnikow"
_ZYSK_SPOZA_RYCZALTU = "(zysk sprzed ryczałtu, bez pomniejszenia)"
_POL_USUN_WYPLATE = "deklaracje_place_usun_wyplate"
_POL_POZYCZKA = "deklaracje_place_pozyczka_wspolnika"
_POL_LISTA_POZYCZEK = "deklaracje_place_lista_pozyczek"
_POL_USUN_POZYCZKE = "deklaracje_place_usun_pozyczke"
_POL_REZYDENCJA = "deklaracje_place_rezydencja_odbiorcy"
_POL_LISTA_REZYDENCJI = "deklaracje_place_lista_rezydencji"
_POL_IFT = "deklaracje_place_zestawienie_ift"
#: Pozycja pusta na liście osób rezydencji: od osoby zależy formularz, więc program nie wybiera jej za ciebie.
_BEZ_WYBORU_OSOBY = "(bez wyboru)"
_POL_WPISZ_PIT8AR = "deklaracje_place_wpisz_pit8ar"
_POL_ZAPISZ_PIT8AR = "deklaracje_place_zapisz_pit8ar"
_POL_USUN_PIT8AR = "deklaracje_place_usun_pit8ar"
_POL_COFNIJ_DYWIDENDE = "deklaracje_place_cofnij_dywidende"
_POL_WPIS_DYWIDENDY = "deklaracje_place_wpis_dywidendy"
_POL_PRZYCHODY_PIT8AR = "deklaracje_place_przychody_pit8ar"
_POL_PLIK_PIT11 = "deklaracje_place_plik_pit11"

_KOLUMNY_PIT11 = ("Osoba", "PESEL", "Adres zamieszkania", "Urząd skarbowy", "Informacja wydana")
_KOLUMNY_PIT8AR = ("Wiersz", "Miesiąc", "Kwota (zł)")

_UWAGA_ROK = "Podaj rok podatkowy, np. 2026. Program nie wybiera roku za ciebie."


def _owin(uklad: QLayout) -> QWidget:
    """Owija poziomy pasek przycisków w `QWidget`, żeby dało się go dodać do `Karta`."""
    pojemnik = QWidget()
    pojemnik.setLayout(uklad)
    return pojemnik


def _rok_z_pola(tekst: str) -> int | None:
    """Rok z pola; pusty albo cudzy napis to brak roku, nie zgadywanie."""
    czysty = tekst.strip()
    return int(czysty) if czysty.isdigit() else None


class _AdresDialog(QDialog):
    """„Adres do PIT-11": PESEL, miejscowość, kod pocztowy i kod urzędu są obowiązkowe.
    Reszta adresu jest opcjonalna; usługa i tak waliduje dane przed zapisem. Dialog pokazuje zapisany adres (`stan`):
    pole zostawione bez zmian wraca z zapisu, a pole wyczyszczone na pusto idzie jako pusty tekst i kasuje wartość."""

    _WYMAGANE = ("PESEL", "miejscowość", "kod pocztowy", "kod urzędu")
    _OPCJONALNE = ("województwo", "powiat", "gmina", "ulica", "nr domu", "nr lokalu")
    #: Etykieta pola dialogu → klucz adresu z `uslugi.place.adres_podatnika_stan`.
    _KLUCZE_STANU = {
        "miejscowość": "miejscowosc",
        "kod pocztowy": "kod_pocztowy",
        "kod urzędu": "kod_urzedu",
        "województwo": "wojewodztwo",
        "powiat": "powiat",
        "gmina": "gmina",
        "ulica": "ulica",
        "nr domu": "nr_domu",
        "nr lokalu": "nr_lokalu",
    }

    def __init__(self, parent: QWidget | None = None, *, pesel: str = "", stan: dict[str, str] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Adres do PIT-11")
        self._pola: dict[str, QLineEdit] = {}
        formularz = QFormLayout()
        for etykieta in (*self._WYMAGANE, *self._OPCJONALNE):
            pole = QLineEdit()
            self._pola[etykieta] = pole
            napis = etykieta[:1].upper() + etykieta[1:]
            formularz.addRow(napis + ("" if etykieta in self._OPCJONALNE else " *"), pole)
        if pesel:
            # PESEL wybrany przed oknem: adres należy do tej osoby, więc pola nie zmienia się w oknie.
            self._pola["PESEL"].setText(pesel)
            self._pola["PESEL"].setReadOnly(True)
        if stan:
            for etykieta, klucz in self._KLUCZE_STANU.items():
                self._pola[etykieta].setText(stan.get(klucz, ""))
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._zatwierdz)
        przyciski.rejected.connect(self.reject)
        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def _zatwierdz(self) -> None:
        braki = [e for e in self._WYMAGANE if not self._pola[e].text().strip()]
        if braki:
            QMessageBox.warning(self, "Adres do PIT-11", "Uzupełnij: " + ", ".join(braki) + ".")
            return
        self.accept()

    def dane(self) -> dict[str, str]:
        return {
            "pesel": self._pola["PESEL"].text().strip(),
            "miejscowosc": self._pola["miejscowość"].text().strip(),
            "kod_pocztowy": self._pola["kod pocztowy"].text().strip(),
            "kod_urzedu": self._pola["kod urzędu"].text().strip(),
            "wojewodztwo": self._pola["województwo"].text().strip(),
            "powiat": self._pola["powiat"].text().strip(),
            "gmina": self._pola["gmina"].text().strip(),
            "ulica": self._pola["ulica"].text().strip(),
            "nr_domu": self._pola["nr domu"].text().strip(),
            "nr_lokalu": self._pola["nr lokalu"].text().strip(),
        }


class EkranDeklaracjePlace(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._pobieracz = PobieraczPlikow(watek, self) if watek.tryb_zdalny else None
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._stan: tuple[WierszPit11, ...] = ()
        self._zajety = False
        # Wypłata czekająca na odczyt kartoteki CIT i wybór podziału (tylko dla spółki na ryczałcie).
        self._wpis_dywidendy: dict[str, Any] | None = None
        # Wpis PIT-8AR czeka na odczyt kwot za ten wiersz i miesiąc: przy istniejącej kwocie okno pyta, zanim ją zastąpi.
        self._wpis_pit8ar: dict[str, Any] | None = None
        # Rok, którego dotyczy tabela PIT-8AR i ostatni odczyt; ustawia go odczyt stanu albo wpis.
        self._rok_pit8ar: int | None = None
        # PESEL osoby, której adres wczytuje się do okna PIT-11.
        self._pesel_adresu = ""
        # Usunięcie wpisu PIT-8AR czeka na odczyt kwot, żeby pokazać kwotę przed zgodą.
        self._usun_pit8ar_wpis: dict[str, Any] | None = None
        # Usunięcie pożyczki zaczyna się od listy: po jej odczycie wspólnik wybiera wiersz.
        self._usun_pozyczke_oczekuje = False

        self._naglowek = naglowek_ekranu("Płace — PIT-4R i PIT-11")

        # zasłona zajętości — rodzic `self`, wzorzec `lista_plac.py`.
        self._zaslona = NakladkaZajetosci(self)

        self._kafelek_osoby = KafelekLiczby("Osób z wypłatami", "kartoteki", styl.AKCENT)
        self._kafelek_bez_adresu = KafelekLiczby("Bez adresu lub urzędu", "oczekuje", styl.TEKST_DRUGORZEDNY)
        self._kafelek_wydane = KafelekLiczby("Informacji wydanych", "sukces", styl.SUKCES)

        self._pole_rok = QLineEdit()
        self._pole_rok.setPlaceholderText("RRRR, np. 2026")
        self._pole_rok.setMaximumWidth(140)
        self._przycisk_rok = QPushButton("Pokaż rok")
        self._przycisk_rok.clicked.connect(self._pokaz_rok)
        self._werdykt_roku = QLabel(_UWAGA_ROK)
        self._werdykt_roku.setWordWrap(True)

        self._tabela_pit11 = QTableWidget(0, len(_KOLUMNY_PIT11))
        self._tabela_pit11.setHorizontalHeaderLabels(_KOLUMNY_PIT11)
        zastosuj_wyglad_tabeli(self._tabela_pit11)
        self._tabela_pit11.setMinimumHeight(200)
        # Zaznaczony wiersz to osoba, dla której przycisk zapisze PIT-11, więc zaznaczenie jest pojedyncze i całe.
        self._tabela_pit11.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_pit11.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_pit11.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)

        self._przycisk_zapisz = QPushButton("Zapisz PIT-4R…")
        self._przycisk_zapisz.setProperty("rola", "glowny")
        self._przycisk_zapisz.clicked.connect(self._zapisz_pit4r)
        self._przycisk_odnotuj = QPushButton("Odnotuj złożenie PIT-4R…")
        self._przycisk_odnotuj.clicked.connect(self._odnotuj_pit4r)
        self._przycisk_adres = QPushButton("Adres do PIT-11…")
        self._przycisk_adres.clicked.connect(self._ustaw_adres)
        self._przycisk_wystaw = QPushButton("Wystaw PIT-11…")
        self._przycisk_wystaw.clicked.connect(self._wystaw_pit11)
        self._przycisk_korekta_pit11 = QPushButton("Korekta PIT-11…")
        self._przycisk_korekta_pit11.clicked.connect(self._koryguj_pit11)
        self._przycisk_wniosek = QPushButton("Wniosek o PIT-11…")
        self._przycisk_wniosek.clicked.connect(self._wniosek_pit11)
        self._przycisk_plik_pit11 = QPushButton("Zapisz PIT-11…")
        self._przycisk_plik_pit11.clicked.connect(self._zapisz_plik_pit11)
        self._przycisk_dywidenda = QPushButton("Dywidenda…")
        self._przycisk_dywidenda.clicked.connect(self._dywidenda)
        self._przycisk_cofnij_dywidende = QPushButton("Cofnij dywidendę…")
        self._przycisk_cofnij_dywidende.clicked.connect(self._cofnij_dywidende)
        self._przycisk_odsetki = QPushButton("Odsetki od pożyczki wspólnika…")
        self._przycisk_odsetki.clicked.connect(self._odsetki_wspolnika)
        self._przycisk_wyplaty = QPushButton("Wypłaty wspólnikom…")
        self._przycisk_wyplaty.clicked.connect(self._lista_wyplat)
        self._przycisk_usun_wyplate = QPushButton("Usuń wpis wypłaty…")
        self._przycisk_usun_wyplate.clicked.connect(self._usun_wyplate)
        self._przycisk_pozyczka = QPushButton("Pożyczka z wspólnikiem…")
        self._przycisk_pozyczka.clicked.connect(self._pozyczka_wspolnika)
        self._przycisk_lista_pozyczek = QPushButton("Pożyczki z wspólnikiem: lista…")
        self._przycisk_lista_pozyczek.clicked.connect(self._lista_pozyczek)
        self._przycisk_usun_pozyczke = QPushButton("Usuń pożyczkę z wspólnikiem…")
        self._przycisk_usun_pozyczke.clicked.connect(self._usun_pozyczke)
        self._przycisk_rezydencja = QPushButton("Rezydencja odbiorcy…")
        self._przycisk_rezydencja.clicked.connect(self._rezydencja_odbiorcy)
        self._przycisk_lista_rezydencji = QPushButton("Lista rezydencji…")
        self._przycisk_lista_rezydencji.clicked.connect(self._lista_rezydencji)
        self._przycisk_ift = QPushButton("Zestawienie IFT…")
        self._przycisk_ift.clicked.connect(self._zestawienie_ift)
        self._przycisk_wpisz_pit8ar = QPushButton("Wpisz przychód PIT-8AR…")
        self._przycisk_wpisz_pit8ar.clicked.connect(self._wpisz_pit8ar)
        self._przycisk_usun_pit8ar = QPushButton("Usuń wpis PIT-8AR…")
        self._przycisk_usun_pit8ar.clicked.connect(self._usun_pit8ar)
        self._przycisk_zapisz_pit8ar = QPushButton("Zapisz PIT-8AR…")
        self._przycisk_zapisz_pit8ar.clicked.connect(self._zapisz_pit8ar)
        self._terminowosc_pit8ar = QLineEdit()
        self._pole_rok.textChanged.connect(self._rok_zmieniony)
        self._terminowosc_pit8ar.setPlaceholderText("np. 03:tak,04:nie; tylko za miesiące bez zapisanej wpłaty PIT-8AR")
        self._werdykt_pit8ar = QLabel()
        self._werdykt_pit8ar.setWordWrap(True)
        self._wydruk_pit8ar = QPlainTextEdit()
        self._wydruk_pit8ar.setReadOnly(True)
        self._wydruk_pit8ar.setPlaceholderText("Wydruk kontrolny PIT-8AR pojawi się po zapisie.")
        self._podpis_pit8ar = QLabel()
        self._podpis_pit8ar.setWordWrap(True)
        self._tabela_pit8ar = QTableWidget(0, 3)
        self._tabela_pit8ar.setHorizontalHeaderLabels(_KOLUMNY_PIT8AR)
        zastosuj_wyglad_tabeli(self._tabela_pit8ar)
        self._tabela_pit8ar.setMinimumHeight(200)
        self._tabela_pit8ar.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        # Pliki, które zapis serwera wygenerował: w trybie zdalnym przycisk je pobiera, lokalnie panel się nie pokazuje.
        self._panel_pit4r = PanelPlikowSerwera(watek, self, nazwa_rodzaju="PIT-4R")
        self._panel_pit8ar = PanelPlikowSerwera(watek, self, nazwa_rodzaju="PIT-8AR")
        self._panel_pit11 = PanelPlikowSerwera(watek, self, nazwa_rodzaju="PIT-11")

        pasek_pit4r = QHBoxLayout()
        pasek_pit4r.addWidget(self._przycisk_zapisz)
        pasek_pit4r.addWidget(self._przycisk_odnotuj)
        pasek_pit4r.addStretch()

        pasek_pit8ar = RzadZawijany()
        pasek_pit8ar.addWidget(self._przycisk_wpisz_pit8ar)
        pasek_pit8ar.addWidget(self._przycisk_usun_pit8ar)
        pasek_pit8ar.addWidget(self._przycisk_zapisz_pit8ar)
        pasek_pit8ar.addWidget(QLabel("Wpłacono w terminie (MM:tak,MM:nie):"))
        pasek_pit8ar.addWidget(self._terminowosc_pit8ar)

        pasek_pit11 = RzadZawijany()
        pasek_pit11.addWidget(self._przycisk_adres)
        pasek_pit11.addWidget(self._przycisk_wystaw)
        pasek_pit11.addWidget(self._przycisk_korekta_pit11)
        pasek_pit11.addWidget(self._przycisk_wniosek)
        pasek_pit11.addWidget(self._przycisk_plik_pit11)

        pasek_roku = QHBoxLayout()
        pasek_roku.addWidget(self._pole_rok)
        pasek_roku.addWidget(self._przycisk_rok)
        pasek_roku.addStretch()

        self._wydruk = QPlainTextEdit()
        self._wydruk.setReadOnly(True)
        self._wydruk.setPlaceholderText("Wydruk kontrolny PIT-4R pojawi się po zapisie.")
        self._werdykt_wyniku = QLabel()
        self._werdykt_wyniku.setWordWrap(True)

        kafelki = QHBoxLayout()
        kafelki.setSpacing(styl.ODSTEP_M)
        for kafelek in (self._kafelek_osoby, self._kafelek_bez_adresu, self._kafelek_wydane):
            kafelki.addWidget(kafelek)

        karta_roku = Karta("Rok podatkowy")
        karta_roku.dodaj(_owin(pasek_roku))
        karta_roku.dodaj(self._werdykt_roku)

        karta_pit4r = Karta("PIT-4R (płatnik)")
        karta_pit4r.dodaj(_owin(pasek_pit4r))
        karta_pit4r.dodaj(self._werdykt_wyniku)
        karta_pit4r.dodaj(self._panel_pit4r)
        karta_pit4r.dodaj(self._wydruk)

        karta_pit8ar = Karta("PIT-8AR (płatnik, wiersze 6 i 14–17)")
        karta_pit8ar.dodaj(_owin(pasek_pit8ar))
        karta_pit8ar.dodaj(self._podpis_pit8ar)
        karta_pit8ar.dodaj(self._tabela_pit8ar)
        karta_pit8ar.dodaj(self._werdykt_pit8ar)
        karta_pit8ar.dodaj(self._panel_pit8ar)
        karta_pit8ar.dodaj(self._wydruk_pit8ar)

        karta_pit11 = Karta("PIT-11 (osoby z wypłatami)")
        karta_pit11.dodaj(self._tabela_pit11)
        karta_pit11.dodaj(_owin(pasek_pit11))
        karta_pit11.dodaj(self._panel_pit11)

        pasek_wspolnika = RzadZawijany()
        pasek_wspolnika.addWidget(self._przycisk_dywidenda)
        pasek_wspolnika.addWidget(self._przycisk_cofnij_dywidende)
        pasek_wspolnika.addWidget(self._przycisk_odsetki)
        pasek_wspolnika.addWidget(self._przycisk_pozyczka)
        pasek_wspolnika.addWidget(self._przycisk_lista_pozyczek)
        pasek_wspolnika.addWidget(self._przycisk_usun_pozyczke)
        pasek_wspolnika.addWidget(self._przycisk_wyplaty)
        pasek_wspolnika.addWidget(self._przycisk_usun_wyplate)

        # Rezydencja i IFT dotyczą też JDG: zleceniobiorca bez wspólników idzie tą samą usługą co wspólnik spółki.
        pasek_rezydencji = QHBoxLayout()
        pasek_rezydencji.addWidget(self._przycisk_rezydencja)
        pasek_rezydencji.addWidget(self._przycisk_lista_rezydencji)
        pasek_rezydencji.addWidget(self._przycisk_ift)
        pasek_rezydencji.addStretch()
        self._karta_rezydencji = Karta("Rezydencja odbiorcy i IFT")
        self._karta_rezydencji.dodaj(_owin(pasek_rezydencji))

        # Dywidenda i pożyczka ze wspólnikiem dotyczą tylko spółki z o.o.; u JDG karta by kusiła do czynności, która zawsze kończy się odmową.
        self._karta_wspolnika = Karta("Spółka i wspólnik")
        self._karta_wspolnika.dodaj(_owin(pasek_wspolnika))
        self._karta_wspolnika.setVisible(prowadzi_ksiegi_handlowe(cfg))

        # Ekran bywa wyższy niż okno, więc treść przewija się w pionie.
        uklad_tresci = uklad_przewijany(self)
        uklad_tresci.setSpacing(styl.ODSTEP_L)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addWidget(karta_roku)
        uklad_tresci.addLayout(kafelki)
        uklad_tresci.addWidget(karta_pit4r)
        uklad_tresci.addWidget(karta_pit8ar)
        uklad_tresci.addWidget(karta_pit11)
        uklad_tresci.addWidget(self._karta_rezydencji)
        uklad_tresci.addWidget(self._karta_wspolnika)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (
            _POL_STAN,
            _POL_ZAPISZ,
            _POL_ODNOTUJ,
            _POL_ADRES_STAN,
            _POL_ADRES,
            _POL_WYSTAW,
            _POL_WNIOSEK,
            _POL_RYCZALT,
            _POL_DYWIDENDA,
            _POL_COFNIJ_DYWIDENDE,
            _POL_WPIS_DYWIDENDY,
            _POL_ODSETKI,
            _POL_WPISY,
            _POL_USUN_WYPLATE,
            _POL_POZYCZKA,
            _POL_LISTA_POZYCZEK,
            _POL_USUN_POZYCZKE,
            _POL_REZYDENCJA,
            _POL_LISTA_REZYDENCJI,
            _POL_IFT,
            _POL_WPISZ_PIT8AR,
            _POL_USUN_PIT8AR,
            _POL_ZAPISZ_PIT8AR,
            _POL_PRZYCHODY_PIT8AR,
            _POL_PLIK_PIT11,
        ):
            router.zarejestruj(id_polecenia, self._blad)

        self._odswiez_przyciski()

    # --- rok i odczyt stanu ---

    def _rok_zmieniony(self, _tekst: str) -> None:
        # Odpowiedzi „MM:tak/nie” dotyczą roku, dla którego je wpisano. Po zmianie roku nie mogą trafić do zapisu
        # innego roku, więc pole się czyści i program znów pyta o każdy miesiąc.
        self._terminowosc_pit8ar.clear()

    def _rok_albo_komunikat(self) -> int | None:
        rok = _rok_z_pola(self._pole_rok.text())
        if rok is None:
            self._werdykt_roku.setText(_UWAGA_ROK)
        return rok

    def _pokaz_rok(self) -> None:
        if self._rok_albo_komunikat() is None:
            self._czysc_widoki()
            return
        self._czytaj_stan()

    def _czytaj_stan(self) -> None:
        rok = self._rok_albo_komunikat()
        if rok is None:
            return
        self._rok_pit8ar = rok
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_STAN,
            polecenia.lista_pit11,
            opis=f"PIT-11: stan roku {rok}.",
            rok=rok,
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        # Zlecenie w locie z opuszczonego podmiotu nie wróci tutaj (`przyjmij`
        # je odrzuci), więc zasłona zdejmowana jest jawnie. Wzorzec: `lista_plac.py`.
        self._zaslona.ukryj()
        self._zajety = False
        # Wpis PIT-8AR z poprzedniej firmy czeka na odczyt kwot i zapisałby się w nowej przy najbliższym
        # odczycie roku, więc przełączenie podmiotu zeruje go razem z rokiem, którego dotyczył.
        self._wpis_pit8ar = None
        self._rok_pit8ar = None
        self._usun_pit8ar_wpis = None
        self._usun_pozyczke_oczekuje = False
        self._czysc_widoki()
        self._odswiez_przyciski()

    def _czysc_widoki(self) -> None:
        self._stan = ()
        self._tabela_pit11.setRowCount(0)
        self._tabela_pit8ar.setRowCount(0)
        self._podpis_pit8ar.setText("")
        self._werdykt_wyniku.setText("")
        self._wydruk.setPlainText("")
        self._terminowosc_pit8ar.clear()
        self._panel_pit4r.wyczysc()
        self._panel_pit8ar.wyczysc()
        self._panel_pit11.wyczysc()
        for kafelek in (self._kafelek_osoby, self._kafelek_bez_adresu, self._kafelek_wydane):
            kafelek.ustaw_nieznana()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if id_polecenia == _POL_STAN:
            self._pokaz_stan(wynik)  # type: ignore[arg-type]
            self._czytaj_przychody_pit8ar()
        elif id_polecenia == _POL_ZAPISZ:
            self._pokaz_zapis_pit4r(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ODNOTUJ:
            self._werdykt_wyniku.setText(f"Odnotowano złożenie PIT-4R (wpis rejestru nr {wynik}).")
        elif id_polecenia == _POL_ADRES_STAN:
            self._pokaz_adres(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ADRES:
            self._werdykt_wyniku.setText("Zapisano adres zamieszkania i kod urzędu skarbowego do PIT-11.")
            self._czytaj_stan()
        elif id_polecenia == _POL_WYSTAW:
            self._pokaz_wystawione(wynik)  # type: ignore[arg-type]
            self._czytaj_stan()
        elif id_polecenia == _POL_WNIOSEK:
            self._pokaz_wniosek(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_RYCZALT:
            self._pokaz_ryczalt_dywidendy(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_COFNIJ_DYWIDENDE:
            self._werdykt_wyniku.setText(
                "Dywidenda cofnięta: wpis usunięty, zapis w dzienniku. Wypłata znika z PIT-8AR i IFT-1R."
            )
        elif id_polecenia == _POL_WPIS_DYWIDENDY:
            self._potwierdz_cofniecie(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_DYWIDENDA:
            self._pokaz_dywidende(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ODSETKI:
            self._pokaz_odsetki(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_WPISY:
            self._pokaz_wpisy(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_USUN_WYPLATE:
            self._werdykt_wyniku.setText(
                f"Usunięto wpis {wynik.id} ({wynik.tabela}): {wynik.wspolnik}. Ślad usunięcia jest w dzienniku."  # type: ignore[attr-defined]
            )
        elif id_polecenia == _POL_POZYCZKA:
            self._pokaz_pozyczke(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_LISTA_POZYCZEK:
            if self._usun_pozyczke_oczekuje:
                self._usun_pozyczke_oczekuje = False
                self._wybierz_pozyczke_do_usuniecia(wynik)  # type: ignore[arg-type]
            else:
                self._pokaz_liste_pozyczek(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_USUN_POZYCZKE:
            self._werdykt_wyniku.setText(
                "Usunięto pożyczkę z wspólnikiem. Stan sprzed usunięcia zostaje w dzienniku zdarzeń."
            )
        elif id_polecenia == _POL_REZYDENCJA:
            self._pokaz_rezydencje(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_LISTA_REZYDENCJI:
            # Pusta lista mówi to samo co CLI, a nie pustym polem, które wygląda na przycisk bez działania.
            self._pokaz_linie(wynik or (ZDANIE_BRAK_REZYDENCJI,))  # type: ignore[arg-type]
        elif id_polecenia == _POL_IFT:
            self._pokaz_linie(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_PRZYCHODY_PIT8AR:
            self._przychody_pit8ar_odczytane(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_WPISZ_PIT8AR:
            self._werdykt_pit8ar.setText("Przychód PIT-8AR zapisany. Zapisz PIT-8AR, gdy wpiszesz wszystkie kwoty za rok.")
            self._czytaj_przychody_pit8ar()
        elif id_polecenia == _POL_USUN_PIT8AR:
            self._werdykt_pit8ar.setText(
                "Ręczny wpis PIT-8AR usunięty. Zapisz PIT-8AR ponownie, gdy kwoty za rok są już kompletne."
            )
            self._czytaj_przychody_pit8ar()
        elif id_polecenia == _POL_ZAPISZ_PIT8AR:
            self._pokaz_zapis_pit8ar(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_PLIK_PIT11:
            self._pokaz_plik_pit11(Path(str(wynik)))

    def _pokaz_wniosek(self, termin: date) -> None:
        self._werdykt_wyniku.setText(
            f"Wniosek o PIT-11 zapisany. Informacja do {termin.strftime('%d.%m.%Y')} (urząd i podatnik)."
        )

    def _pokaz_dywidende(self, wynik: WynikDywidendy) -> None:
        wpis = self._wpis_dywidendy
        assert wpis is not None, "wynik dywidendy bez wpisu"
        okres = f" {wynik.okres_opis}" if wynik.okres_opis else ""
        ostrzezenia = "".join(f" UWAGA: {tekst}" for tekst in wynik.ostrzezenia)
        self._werdykt_wyniku.setText(
            f"Zapisano wypłatę ({wynik.rodzaj}) za rok obrotowy {wpis['rok_obrotowy']}, wpis nr {wynik.id}: "
            f"podatek 19 % {wynik.pit} zł, wpłata do "
            f"{wynik.termin_wplaty.strftime('%d.%m.%Y')}, PIT-8AR do "
            f"{wynik.termin_pit8ar.strftime('%d.%m.%Y')}.{okres}{ostrzezenia}"
        )

    def _pokaz_odsetki(self, wynik: WynikOdsetek) -> None:
        ostrzezenia = "".join(f" UWAGA: {tekst}" for tekst in wynik.ostrzezenia)
        self._werdykt_wyniku.setText(
            f"Zapisano odsetki od pożyczki wspólnika: podatek 19 % {wynik.pit} zł, wpłata do "
            f"{wynik.termin_wplaty.strftime('%d.%m.%Y')}, PIT-8AR do {wynik.termin_pit8ar.strftime('%d.%m.%Y')}."
            f"{ostrzezenia}"
        )

    def _pokaz_pozyczke(self, wynik: WynikPozyczkiWspolnika) -> None:
        self._werdykt_wyniku.setText(
            f"Zapisano pożyczkę z {wynik.data.strftime('%d.%m.%Y')}, {wynik.kwota} zł. "
            f"{wynik.komunikat}"
        )

    def _pokaz_rezydencje(self, wynik: Rezydencja) -> None:
        self._werdykt_wyniku.setText(
            f"Zapisano rezydencję odbiorcy {wynik.odbiorca}: osoba {wynik.osoba}, kraj {wynik.kraj}. "
            f"{uslugi_rezydencja.opis_certyfikatu(wynik)}."
        )

    def _pokaz_linie(self, linie: tuple[str, ...]) -> None:
        self._werdykt_wyniku.setText("\n".join(linie))

    def _pokaz_stan(self, stan: tuple[WierszPit11, ...]) -> None:
        self._stan = stan
        self._tabela_pit11.setRowCount(len(stan))
        for i, w in enumerate(stan):
            kolumny = (
                f"{w.imie} {w.nazwisko}",
                w.pesel_zamaskowany,
                "wpisany" if w.adres_wpisany else "brak",
                w.kod_urzedu or "brak",
                "tak" if w.wydana else "nie",
            )
            for kolumna, tekst in enumerate(kolumny):
                self._tabela_pit11.setItem(i, kolumna, QTableWidgetItem(tekst))
        self._kafelek_osoby.ustaw(str(len(stan)))
        self._kafelek_bez_adresu.ustaw(
            str(sum(1 for w in stan if not w.adres_wpisany or not w.kod_urzedu))
        )
        self._kafelek_wydane.ustaw(str(sum(1 for w in stan if w.wydana)))
        self._werdykt_roku.setText(
            "Brak osób z zatwierdzonymi wypłatami w tym roku." if not stan else ""
        )

    def _pokaz_zapis_pit4r(self, plik: PlikPit4R) -> None:
        tryb = self._watek.tryb_zdalny
        self._werdykt_wyniku.setText(
            f"Zapisano PIT-4R za {plik.rok} r.: {opis_pliku(plik.sciezka, tryb_zdalny=tryb)}\nSHA-256: {plik.sha256}"
        )
        self._panel_pit4r.ustaw_pliki([plik.sciezka])
        self._wydruk.setPlainText(plik.wydruk)

    def _pokaz_zapis_pit8ar(self, plik: PlikPit8ar) -> None:
        tryb = self._watek.tryb_zdalny
        self._werdykt_pit8ar.setText(
            f"Zapisano PIT-8AR za {plik.rok} r.: {opis_pliku(plik.sciezka, tryb_zdalny=tryb)}\nSHA-256: {plik.sha256}"
        )
        self._panel_pit8ar.ustaw_pliki([plik.sciezka])
        self._wydruk_pit8ar.setPlainText(plik.wydruk)

    def _pokaz_wystawione(self, wystawienie: WynikWystawieniaPit11) -> None:
        tryb = self._watek.tryb_zdalny
        linie = [f"Wystawiono PIT-11: {len(wystawienie.wyniki)} plik(ów)."]
        linie.extend(
            f"{opis_pliku(w.sciezka, tryb_zdalny=tryb)}, SHA-256 {w.sha256}" for w in wystawienie.wyniki
        )
        linie.extend(
            f"Pominięto {w.imie} {w.nazwisko} (PESEL {w.pesel_zamaskowany}): informacja już wydana."
            for w in wystawienie.pominiete
        )
        linie.extend(
            f"Nie wystawiono PIT-11 dla {z.imie} {z.nazwisko} (PESEL {z.pesel_zamaskowany}): {z.powod}"
            for z in wystawienie.zablokowane
        )
        linie.append("Informację wysyła płatnik do urzędu i podatnika; wysyłkę odnotuj ręcznie.")
        self._werdykt_wyniku.setText("\n".join(linie))
        self._panel_pit11.ustaw_pliki([w.sciezka for w in wystawienie.wyniki])

    def _przychody_pit8ar_odczytane(self, wpisy: dict[tuple[int, int], Decimal]) -> None:
        rok = self._rok_pit8ar
        assert rok is not None, "odczyt PIT-8AR bez roku"
        self._podpis_pit8ar.setText(
            f"Wpisane kwoty PIT-8AR za {rok} r." if wpisy else f"Brak wpisanych kwot PIT-8AR za {rok} r."
        )
        self._tabela_pit8ar.setRowCount(len(wpisy))
        for i, ((wiersz, miesiac), kwota) in enumerate(wpisy.items()):
            for kolumna, tekst in enumerate((str(wiersz), str(miesiac), formatuj_kwote(kwota))):
                self._tabela_pit8ar.setItem(i, kolumna, QTableWidgetItem(tekst))
        usuwany = self._usun_pit8ar_wpis
        if usuwany is not None:
            self._usun_pit8ar_wpis = None
            self._potwierdz_usuniecie_pit8ar(usuwany, wpisy)
            return
        oczekuje = self._wpis_pit8ar
        if oczekuje is None:
            return
        self._wpis_pit8ar = None
        self._decyduj_o_wpisie_pit8ar(oczekuje, wpisy)

    def _decyduj_o_wpisie_pit8ar(self, wpis: dict[str, Any], wpisy: dict[tuple[int, int], Decimal]) -> None:
        """Zapis przychodu idzie dalej tylko przy braku kwoty za ten wiersz i miesiąc albo po zgodzie.

        Ponowny wpis zastępuje kwotę w bazie bez śladu, więc okno pokazuje starą i nową kwotę i pyta."""
        wiersz, miesiac, nowa = wpis["wiersz"], wpis["miesiac"], wpis["kwota"]
        stara = wpisy.get((wiersz, miesiac))
        if stara is not None and stara != nowa:
            odpowiedz = QMessageBox.question(
                self,
                "Wpisz przychód PIT-8AR",
                f"Za wiersz {wiersz} i miesiąc {miesiac} wpisano już {formatuj_kwote(stara)} zł. "
                f"Zastąpić ją kwotą {formatuj_kwote(nowa)} zł?",
            )
            if odpowiedz != QMessageBox.StandardButton.Yes:
                self._werdykt_pit8ar.setText(
                    f"Wpis nie zmieniony: za wiersz {wiersz} i miesiąc {miesiac} zostaje "
                    f"{formatuj_kwote(stara)} zł."
                )
                return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WPISZ_PIT8AR,
            polecenia.wpisz_przychod_pit8ar,
            opis=f"Przychód PIT-8AR za {wpis['rok']} r.",
            rok=wpis["rok"],
            wiersz=wiersz,
            miesiac=miesiac,
            kwota=nowa,
        )

    def _potwierdz_usuniecie_pit8ar(self, wpis: dict[str, Any], wpisy: dict[tuple[int, int], Decimal]) -> None:
        """Usunięcie wpisu idzie dalej tylko po zgodzie z kwotą na ekranie. Bez kwoty za ten wiersz i miesiąc
        nie wysyła nic."""
        rok, wiersz, miesiac = wpis["rok"], wpis["wiersz"], wpis["miesiac"]
        kwota = wpisy.get((wiersz, miesiac))
        if kwota is None:
            self._werdykt_pit8ar.setText(
                f"Za wiersz {wiersz} i miesiąc {miesiac} nie ma wpisanej kwoty PIT-8AR za {rok} r. Nic nie usunięto."
            )
            return
        kwota_tekst = formatuj_kwote_z_odstepem(kwota)
        if not potwierdz_nieodwracalne(
            self,
            "Usuń wpis PIT-8AR",
            f"Wiersz {wiersz}, miesiąc {miesiac}, za {rok} r.",
            skutki=(
                f"Ręczny wpis przychodu {kwota_tekst} zł za wiersz {wiersz} i miesiąc {miesiac} zostanie usunięty. "
                "Jeśli za ten miesiąc jest zapis odsetek albo dywidendy, zostaje on, a PIT-8AR bierze z niego kwotę."
            ),
            napis_potwierdzenia="Usuń wpis",
        ):
            self._werdykt_pit8ar.setText(f"Wpis za wiersz {wiersz} i miesiąc {miesiac} zostaje bez zmian.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_PIT8AR,
            polecenia.usun_przychod_pit8ar,
            opis=f"Usunięcie wpisu PIT-8AR za {rok} r.",
            rok=rok,
            wiersz=wiersz,
            miesiac=miesiac,
        )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._wpis_pit8ar = None
        self._usun_pit8ar_wpis = None
        self._usun_pozyczke_oczekuje = False
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    # --- stan przycisków i zasłona ---

    def _odswiez_przyciski(self) -> None:
        wolne = not self._zajety
        self._przycisk_rok.setEnabled(wolne)
        self._przycisk_zapisz.setEnabled(wolne)
        self._przycisk_odnotuj.setEnabled(wolne)
        self._przycisk_adres.setEnabled(wolne)
        self._przycisk_wystaw.setEnabled(wolne)
        self._przycisk_korekta_pit11.setEnabled(wolne)
        self._przycisk_wniosek.setEnabled(wolne)
        self._przycisk_plik_pit11.setEnabled(wolne)
        self._przycisk_dywidenda.setEnabled(wolne)
        self._przycisk_cofnij_dywidende.setEnabled(wolne)
        self._przycisk_odsetki.setEnabled(wolne)
        self._przycisk_pozyczka.setEnabled(wolne)
        self._przycisk_lista_pozyczek.setEnabled(wolne)
        self._przycisk_usun_pozyczke.setEnabled(wolne)
        self._przycisk_rezydencja.setEnabled(wolne)
        self._przycisk_lista_rezydencji.setEnabled(wolne)
        self._przycisk_ift.setEnabled(wolne)
        self._przycisk_wyplaty.setEnabled(wolne)
        self._przycisk_usun_wyplate.setEnabled(wolne)
        self._przycisk_wpisz_pit8ar.setEnabled(wolne)
        self._przycisk_usun_pit8ar.setEnabled(wolne)
        self._przycisk_zapisz_pit8ar.setEnabled(wolne)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._zajety = zajety
        self._odswiez_przyciski()
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    # --- akcje ---

    def _zapisz_pit4r(self) -> None:
        rok = self._rok_albo_komunikat()
        if rok is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPISZ,
            polecenia.zapisz_pit4r,
            opis=f"PIT-4R za {rok} r.",
            rok=rok,
        )

    def _wpisz_pit8ar(self) -> None:
        rok = self._rok_albo_komunikat()
        if rok is None:
            return
        wiersz, ok = QInputDialog.getText(
            self, "Wpisz przychód PIT-8AR", "Wiersz wzoru (6, 14, 15, 16 albo 17):"
        )
        if not ok:
            return
        miesiac, ok = QInputDialog.getText(self, "Wpisz przychód PIT-8AR", "Miesiąc wypłaty (1-12):")
        if not ok:
            return
        kwota, ok = QInputDialog.getText(
            self, "Wpisz przychód PIT-8AR", "Kwota przychodu w zł (np. 126,32):"
        )
        if not ok:
            return
        if not (wiersz.strip().isdigit() and miesiac.strip().isdigit()):
            QMessageBox.warning(self, "Wpisz przychód PIT-8AR", "Wiersz i miesiąc to liczby całkowite.")
            return
        try:
            kwota_zl = parsuj_kwote(kwota)
        except NieprawidloweDaneError as blad:
            QMessageBox.warning(self, "Wpisz przychód PIT-8AR", str(blad))
            return
        # Najpierw odczyt wpisanych kwot, bo ponowny wpis zastępuje poprzedni po cichu.
        self._wpis_pit8ar = {"rok": rok, "wiersz": int(wiersz), "miesiac": int(miesiac), "kwota": kwota_zl}
        self._rok_pit8ar = rok
        self._czytaj_przychody_pit8ar()

    def _czytaj_przychody_pit8ar(self) -> None:
        rok = self._rok_pit8ar
        assert rok is not None, "odczyt PIT-8AR bez roku"
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PRZYCHODY_PIT8AR,
            polecenia.przychody_pit8ar,
            opis=f"Wpisane kwoty PIT-8AR za {rok} r.",
            rok=rok,
        )

    def _usun_pit8ar(self) -> None:
        rok = self._rok_albo_komunikat()
        if rok is None:
            return
        wiersz, ok = QInputDialog.getText(self, "Usuń wpis PIT-8AR", "Wiersz wzoru (np. 14 albo 17):")
        if not ok:
            return
        miesiac, ok = QInputDialog.getText(self, "Usuń wpis PIT-8AR", "Miesiąc wypłaty (1-12):")
        if not ok:
            return
        if not (wiersz.strip().isdigit() and miesiac.strip().isdigit()):
            QMessageBox.warning(self, "Usuń wpis PIT-8AR", "Wiersz i miesiąc to liczby całkowite.")
            return
        # Najpierw odczyt kwot, bo bez nich zgoda nie miałaby czego pokazać.
        self._rok_pit8ar = rok
        self._usun_pit8ar_wpis = {"rok": rok, "wiersz": int(wiersz), "miesiac": int(miesiac)}
        self._czytaj_przychody_pit8ar()

    def _zapisz_pit8ar(self) -> None:
        rok = self._rok_albo_komunikat()
        if rok is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPISZ_PIT8AR,
            polecenia.zapisz_pit8ar,
            opis=f"PIT-8AR za {rok} r.",
            rok=rok,
            terminowosc=self._terminowosc_pit8ar.text().strip(),
        )

    def _odnotuj_pit4r(self) -> None:
        rok = self._rok_albo_komunikat()
        if rok is None:
            return
        sciezka, _ = QFileDialog.getOpenFileName(self, "Plik XML PIT-4R", "", "XML (*.xml)")
        if not sciezka:
            return
        zlozono, ok = QInputDialog.getText(
            self, "Odnotowanie PIT-4R", "Kiedy złożono (RRRR-MM-DD GG:MM):"
        )
        if not ok:
            return
        if not zlozono.strip():
            QMessageBox.warning(self, "Odnotowanie PIT-4R", "Uzupełnij: kiedy złożono.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ODNOTUJ,
            polecenia.odnotuj_pit4r,
            opis=f"Odnotowanie złożenia PIT-4R za {rok} r.",
            rok=rok,
            # Serwer nie widzi dysku laptopa: w trybie zdalnym idą bajty pliku, jak w dialogu DRA i RCA.
            plik=PlikZLaptopa(Path(sciezka)) if self._watek.tryb_zdalny else Path(sciezka),
            zlozono=zlozono.strip(),
        )

    def _ustaw_adres(self) -> None:
        if self._rok_albo_komunikat() is None:
            return
        pesel, ok = QInputDialog.getText(self, "Adres do PIT-11", "PESEL osoby w kartotece:")
        if not ok or not pesel.strip():
            return
        # Najpierw odczyt zapisanego adresu: pusty formularz nie może skasować zapisanych pól.
        self._pesel_adresu = pesel.strip()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ADRES_STAN,
            polecenia.adres_podatnika_stan,
            opis="Odczyt zapisanego adresu do PIT-11.",
            pesel_tekst=self._pesel_adresu,
        )

    def _pokaz_adres(self, stan: dict[str, str]) -> None:
        dialog = _AdresDialog(parent=self, pesel=self._pesel_adresu, stan=stan)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._ustaw_zajety(False)
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ADRES,
            polecenia.ustaw_adres_pit11,
            opis="Adres do PIT-11.",
            **dialog.dane(),
        )

    def _zapisz_plik_pit11(self) -> None:
        rok = self._rok_albo_komunikat()
        if rok is None:
            return
        wiersz = self._tabela_pit11.currentRow()
        if not 0 <= wiersz < len(self._stan):
            QMessageBox.warning(self, "Zapisz PIT-11", "Zaznacz osobę w tabeli PIT-11.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PLIK_PIT11,
            polecenia.plik_pit11,
            opis=f"PIT-11 za {rok} r. do zapisu",
            rok=rok,
            ubezpieczony_id=self._stan[wiersz].ubezpieczony_id,
        )

    def _pokaz_plik_pit11(self, sciezka: Path) -> None:
        # Serwer zwraca ścieżkę swojego pliku. W trybie zdalnym bajty ściąga pobieracz, jak pliki serwera.
        cel, _ = QFileDialog.getSaveFileName(self, "Zapisz PIT-11", sciezka.name, "XML (*.xml)")
        if not cel:
            return

        def kopiuj(zrodlo: Path) -> None:
            shutil.copyfile(zrodlo, cel)
            self._werdykt_wyniku.setText(f"Zapisano PIT-11: {cel}")

        if self._pobieracz is not None:
            self._pobieracz.pobierz(sciezka, kopiuj)
        else:
            kopiuj(sciezka)

    def _wniosek_pit11(self) -> None:
        rok = self._rok_albo_komunikat()
        if rok is None:
            return
        pesel, ok = QInputDialog.getText(self, "Wniosek o PIT-11", "PESEL pracownika:")
        if not ok:
            return
        if not pesel.strip():
            QMessageBox.warning(self, "Wniosek o PIT-11", "Uzupełnij: PESEL pracownika.")
            return
        tekst, ok = QInputDialog.getText(
            self, "Wniosek o PIT-11", "Data złożenia wniosku na piśmie (RRRR-MM-DD):"
        )
        if not ok:
            return
        try:
            data_wniosku = date.fromisoformat(tekst.strip())
        except ValueError:
            QMessageBox.warning(self, "Wniosek o PIT-11", "Data w formacie RRRR-MM-DD, np. 2027-03-03.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WNIOSEK,
            polecenia.zapisz_wniosek_pit11,
            opis=f"Wniosek o PIT-11 za {rok} r.",
            rok=rok,
            pesel=pesel.strip(),
            data_wniosku=data_wniosku,
        )

    def _cofnij_dywidende(self) -> None:
        tekst, ok = QInputDialog.getText(
            self, "Cofnij dywidendę", "Numer wpisu dywidendy (z zapisu, np. nr 7):"
        )
        if not ok:
            return
        if not tekst.strip().isdigit():
            QMessageBox.warning(self, "Cofnij dywidendę", "Podaj numer wpisu dywidendy z zapisu, np. 7.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WPIS_DYWIDENDY,
            polecenia.wpis_dywidendy,
            opis=f"Odczyt dywidendy nr {tekst.strip()}",
            dywidenda_id=int(tekst),
        )

    def _potwierdz_cofniecie(self, wpis: WpisWspolnika) -> None:
        odpowiedz = QMessageBox.question(
            self,
            "Cofnij dywidendę",
            f"Cofnąć wpis nr {wpis.id}: wspólnik {wpis.wspolnik}, kwota {wpis.kwota} zł, "
            f"wypłata {wpis.data_wyplaty.strftime('%d.%m.%Y')}?\n"
            "Wpis zniknie z PIT-8AR i IFT-1R, a cofnięcie zostanie w dzienniku.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_COFNIJ_DYWIDENDE,
            polecenia.cofnij_dywidende,
            opis=f"Cofnięcie dywidendy nr {wpis.id}",
            dywidenda_id=wpis.id,
        )

    def _dywidenda(self) -> None:
        # Rok obrotowy pyta samo okno: karta „Rok podatkowy” służy PIT-4R, PIT-8AR i PIT-11, a dywidendę wypłaca się w innym roku.
        pola = (
            ("Rok, w którym kończy się rok obrotowy (RRRR):", "rok_obrotowy"),
            ("Rodzaj (dywidenda albo zaliczka):", "rodzaj"),
            ("Wspólnik:", "wspolnik"),
            ("Dzień uchwały (RRRR-MM-DD):", "uchwala"),
            ("Dzień dywidendy (RRRR-MM-DD, tylko dywidenda; pusty = brak):", "dzien"),
            ("Kwota wypłaty (zł):", "kwota"),
            ("Dzień wypłaty z uchwały (RRRR-MM-DD; pusty = odmowa):", "wyplata"),
            ("Zysk, od którego liczy się zaliczkę (zł; pusty = brak):", "podstawa"),
        )
        wpisane: dict[str, str] = {}
        for etykieta, klucz in pola:
            tekst, ok = QInputDialog.getText(self, "Dywidenda", etykieta)
            if not ok:
                return
            wpisane[klucz] = tekst
        rok_obrotowy = wpisane["rok_obrotowy"].strip()
        if not (rok_obrotowy.isdigit() and len(rok_obrotowy) == 4):
            QMessageBox.warning(
                self, "Dywidenda",
                "Rok, w którym kończy się rok obrotowy: podaj cztery cyfry, np. 2026. Program nie wybiera roku za ciebie."
            )
            return
        try:
            uchwala = date.fromisoformat(wpisane["uchwala"].strip())
            dzien = None if not wpisane["dzien"].strip() else date.fromisoformat(wpisane["dzien"].strip())
            wyplata = None if not wpisane["wyplata"].strip() else date.fromisoformat(wpisane["wyplata"].strip())
            kwota = parsuj_kwote(wpisane["kwota"])
            podstawa = None if not wpisane["podstawa"].strip() else parsuj_kwote(wpisane["podstawa"])
        except (ValueError, NieprawidloweDaneError) as blad:
            QMessageBox.warning(self, "Dywidenda", f"Popraw pole: {blad}")
            return
        self._wpis_dywidendy = {
            "rodzaj": wpisane["rodzaj"].strip(),
            "wspolnik": wpisane["wspolnik"],
            "rok_obrotowy": int(rok_obrotowy),
            "uchwala": uchwala,
            "dzien_dywidendy": dzien,
            "kwota": kwota,
            "data_wyplaty": wyplata,
            "podstawa_zaliczki": podstawa,
        }
        if wyplata is None:
            # Bez daty wypłaty nie ma kartoteki CIT na dzień wypłaty; usługa odmówi brakiem daty.
            self._zapisz_dywidende(podzial_id=None, udzial=None)
            return
        # Pola podziału i udziału pokazuje się tylko przy ryczałcie, a o tym decyduje kartoteka czytana z usługi.
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_RYCZALT,
            polecenia.stan_ryczaltu_dywidendy,
            opis=f"Kartoteka CIT na dzień wypłaty {wyplata.isoformat()}.",
            na_dzien=wyplata,
            rok=uchwala.year,
        )

    def _pokaz_ryczalt_dywidendy(self, stan: StanRyczaltu) -> None:
        # Zaliczka nie ma podziału zysku, więc pytanie o źródło zysku dotyczy tylko dywidendy.
        zaliczka = self._wpis_dywidendy is not None and self._wpis_dywidendy["rodzaj"] == "zaliczka"
        if not stan.pola_podzialu or zaliczka:
            self._zapisz_dywidende(podzial_id=None, udzial=None)
            return
        # Lista: bez wyboru, potem podziały z ryczałtu, na końcu zysk sprzed ryczałtu. Program nie zgaduje źródła zysku.
        opisy = ["(bez wyboru)"] + [
            f"nr {p.id}, uchwała {p.data.isoformat()}, zysk {formatuj_kwote(kwota_groszy(p.kwota_grosze))} zł"
            for p in stan.podzialy
        ] + [_ZYSK_SPOZA_RYCZALTU]
        wybor, ok = QInputDialog.getItem(
            self, "Dywidenda", "Podział zysku z ryczałtu albo zysk spoza ryczałtu:", opisy, 0, False
        )
        if not ok:
            return
        if wybor == _ZYSK_SPOZA_RYCZALTU:
            self._zapisz_dywidende(podzial_id=None, udzial=None, zysk_spoza_ryczaltu=True)
            return
        indeks = opisy.index(wybor)
        if indeks == 0:
            self._zapisz_dywidende(podzial_id=None, udzial=None)
            return
        podzial_id = stan.podzialy[indeks - 1].id
        udzial_tekst, ok = QInputDialog.getText(
            self, "Dywidenda", "Udział wspólnika w zysku z podziału (%, np. 100; pusty = brak):"
        )
        if not ok:
            return
        try:
            udzial = None if not udzial_tekst.strip() else parsuj_udzial_procent(udzial_tekst)
        except NieprawidloweDaneError as blad:
            QMessageBox.warning(self, "Dywidenda", f"Popraw pole: {blad}")
            return
        self._zapisz_dywidende(podzial_id=podzial_id, udzial=udzial)

    def _zapisz_dywidende(
        self, *, podzial_id: int | None, udzial: Any, zysk_spoza_ryczaltu: bool = False
    ) -> None:
        wpis = self._wpis_dywidendy
        assert wpis is not None, "dywidenda zapisywana bez wpisanej wypłaty"
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DYWIDENDA,
            polecenia.zapisz_dywidende,
            opis=f"Dywidenda za {wpis['rok_obrotowy']} r.",
            rodzaj=wpis["rodzaj"],
            wspolnik=wpis["wspolnik"],
            rok_obrotowy=wpis["rok_obrotowy"],
            uchwala=wpis["uchwala"],
            dzien_dywidendy=wpis["dzien_dywidendy"],
            kwota=wpis["kwota"],
            data_wyplaty=wpis["data_wyplaty"],
            podstawa_zaliczki=wpis["podstawa_zaliczki"],
            podzial_id=podzial_id,
            udzial=udzial,
            zysk_spoza_ryczaltu=zysk_spoza_ryczaltu,
        )

    def _odsetki_wspolnika(self) -> None:
        pola = (
            ("Wspólnik:", "wspolnik"),
            ("Kwota odsetek (zł):", "kwota"),
            ("Dzień wypłaty odsetek (RRRR-MM-DD; pusty = odmowa):", "wyplata"),
            ("Druga wypłata tego samego dnia i kwoty (wpisz tak; pusty = nie):", "druga"),
        )
        wpisane: dict[str, str] = {}
        for etykieta, klucz in pola:
            tekst, ok = QInputDialog.getText(self, "Odsetki od pożyczki wspólnika", etykieta)
            if not ok:
                return
            wpisane[klucz] = tekst
        druga = wpisane["druga"].strip().lower()
        if druga not in ("", "tak", "nie"):
            QMessageBox.warning(
                self, "Odsetki od pożyczki wspólnika", "Popraw pole: w „Druga wypłata” wpisz tak albo zostaw puste."
            )
            return
        try:
            wyplata = None if not wpisane["wyplata"].strip() else date.fromisoformat(wpisane["wyplata"].strip())
            kwota = parsuj_kwote(wpisane["kwota"])
        except (ValueError, NieprawidloweDaneError) as blad:
            QMessageBox.warning(self, "Odsetki od pożyczki wspólnika", f"Popraw pole: {blad}")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ODSETKI,
            polecenia.zapisz_odsetki_wspolnika,
            opis="Odsetki od pożyczki wspólnika",
            wspolnik=wpisane["wspolnik"],
            kwota=kwota,
            data_wyplaty=wyplata,
            druga_wyplata=druga == "tak",
        )

    def _lista_wyplat(self) -> None:
        rok = self._rok_albo_komunikat()
        if rok is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WPISY,
            polecenia.wpisy_wspolnikow,
            opis=f"Wypłaty wspólnikom za {rok} r.",
            rok=rok,
        )

    def _pokaz_wpisy(self, wpisy: tuple[WpisWspolnika, ...]) -> None:
        if not wpisy:
            self._werdykt_wyniku.setText("Brak wypłat wspólnikom z datą w tym roku.")
            return
        wiersze = [
            f"{w.tabela} nr {w.id}: wypłata {w.data_wyplaty.isoformat()}, {w.rodzaj}, {w.wspolnik}, "
            f"kwota {w.kwota:.2f} zł, podatek {w.pit:.2f} zł, wpłata do {w.termin_wplaty.isoformat()}"
            for w in wpisy
        ]
        QMessageBox.information(self, "Wypłaty wspólnikom", "\n".join(wiersze))

    def _usun_wyplate(self) -> None:
        wybor, ok = QInputDialog.getItem(
            self, "Usuń wpis wypłaty", "Rejestr:", ["dywidenda", "odsetki"], 0, False
        )
        if not ok:
            return
        numer_tekst, ok = QInputDialog.getText(
            self, "Usuń wpis wypłaty", "Numer wpisu (z listy wypłat, w tym roku):"
        )
        if not ok:
            return
        try:
            numer = int(numer_tekst.strip())
        except ValueError:
            QMessageBox.warning(self, "Usuń wpis wypłaty", "Popraw pole: podaj numer wpisu, np. 3.")
            return
        potwierdzenie = QMessageBox.question(
            self,
            "Usuń wpis wypłaty",
            f"Usunąć wpis {numer} ({wybor})? Zostaje ślad w dzienniku zdarzeń.",
        )
        if potwierdzenie != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_WYPLATE,
            polecenia.usun_wpis_wspolnika,
            opis=f"Usunięcie wpisu {numer} ({wybor}).",
            tabela=wybor,
            wpis_id=numer,
        )

    def _pozyczka_wspolnika(self) -> None:
        opisy = list(KIERUNKI.values())
        wybor, ok = QInputDialog.getItem(self, "Pożyczka z wspólnikiem", "Kto pożycza:", opisy, 0, False)
        if not ok:
            return
        kierunek = list(KIERUNKI)[opisy.index(wybor)]
        oprocentowana: bool | None = None
        if kierunek == POZYCZKA_DLA_WSPOLNIKA:
            # Bez domyślnej odpowiedzi: od niej zależy, czy pożyczka podlega PCC, a program nie zgaduje.
            odpowiedz, ok = QInputDialog.getText(
                self, "Pożyczka z wspólnikiem", "Czy pożyczka jest oprocentowana, czyli odpłatna (tak albo nie):"
            )
            if not ok:
                return
            odpowiedz = odpowiedz.strip().lower()
            if odpowiedz not in ("tak", "nie"):
                QMessageBox.warning(self, "Pożyczka z wspólnikiem", "Popraw pole: wpisz tak albo nie.")
                return
            oprocentowana = odpowiedz == "tak"
        pola = (
            ("Wspólnik:", "wspolnik"),
            ("Dzień umowy (RRRR-MM-DD):", "data"),
            ("Kwota pożyczki (zł):", "kwota"),
        )
        wpisane: dict[str, str] = {}
        for etykieta, klucz in pola:
            tekst, ok = QInputDialog.getText(self, "Pożyczka z wspólnikiem", etykieta)
            if not ok:
                return
            wpisane[klucz] = tekst
        try:
            data = date.fromisoformat(wpisane["data"].strip())
            kwota = parsuj_kwote(wpisane["kwota"])
        except (ValueError, NieprawidloweDaneError) as blad:
            QMessageBox.warning(self, "Pożyczka z wspólnikiem", f"Popraw pole: {blad}")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POZYCZKA,
            polecenia.zapisz_pozyczke_wspolnika,
            opis="Pożyczka z wspólnikiem",
            kierunek=kierunek,
            wspolnik=wpisane["wspolnik"],
            data=data,
            kwota=kwota,
            oprocentowana=oprocentowana,
        )

    def _lista_pozyczek(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_LISTA_POZYCZEK,
            polecenia.lista_pozyczek_wspolnika,
            opis="Lista pożyczek z wspólnikiem",
        )

    def _pokaz_liste_pozyczek(self, wpisy: tuple) -> None:
        if not wpisy:
            QMessageBox.information(self, "Pożyczki z wspólnikiem", "Brak zapisanych pożyczek.")
            return
        QMessageBox.information(
            self,
            "Pożyczki z wspólnikiem",
            "\n".join(
                f"nr {w.id}: {w.kierunek}, wspólnik {w.wspolnik}, z {w.data.strftime('%d.%m.%Y')}, "
                f"{w.kwota:.2f} zł"
                for w in wpisy
            ),
        )

    def _usun_pozyczke(self) -> None:
        # Wiersz wybiera się z listy zapisanych pożyczek, a nie wpisuje z pamięci numer.
        self._usun_pozyczke_oczekuje = True
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_LISTA_POZYCZEK,
            polecenia.lista_pozyczek_wspolnika,
            opis="Lista pożyczek z wspólnikiem do usunięcia",
        )

    def _wybierz_pozyczke_do_usuniecia(self, wpisy: tuple) -> None:
        if not wpisy:
            QMessageBox.information(self, "Usunięcie pożyczki", "Brak zapisanych pożyczek.")
            return
        opisy = [
            f"nr {w.id}, {KIERUNKI[w.kierunek]}, wspólnik {w.wspolnik}, z {w.data.strftime('%d.%m.%Y')}, "
            f"{formatuj_kwote_z_odstepem(w.kwota)} zł"
            for w in wpisy
        ]
        wybor, ok = QInputDialog.getItem(
            self, "Usunięcie pożyczki", "Pożyczka do usunięcia:", opisy, 0, False
        )
        if not ok:
            return
        wpis = wpisy[opisy.index(wybor)]
        kwota_tekst = formatuj_kwote_z_odstepem(wpis.kwota)
        if not potwierdz_nieodwracalne(
            self,
            "Usunięcie pożyczki",
            f"Pożyczka nr {wpis.id}, {KIERUNKI[wpis.kierunek]}, wspólnik {wpis.wspolnik}, "
            f"z {wpis.data.strftime('%d.%m.%Y')}, "
            f"{kwota_tekst} zł.",
            skutki=(
                f"Wiersz pożyczki nr {wpis.id} ({wpis.wspolnik}, {kwota_tekst} zł) zniknie z rejestru. "
                "Dziennik zachowa jego stan sprzed usunięcia."
            ),
            napis_potwierdzenia="Usuń pożyczkę",
        ):
            self._werdykt_wyniku.setText(f"Pożyczka nr {wpis.id} zostaje bez zmian.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_POZYCZKE,
            potwierdzone_w_dialogu(self._watek, polecenia.usun_pozyczke_wspolnika),
            opis=f"Usunięcie pożyczki nr {wpis.id}.",
            wpis_id=wpis.id,
        )

    def _rezydencja_odbiorcy(self) -> None:
        pola = (
            ("Odbiorca (nazwa jak przy wypłacie):", "odbiorca"),
            ("Kraj rezydencji podatkowej (kod ISO, np. PL albo DE):", "kraj"),
            ("Certyfikat rezydencji: data wystawienia (RRRR-MM-DD; pusty = brak):", "cert_data"),
            ("Certyfikat rezydencji: ważny do (RRRR-MM-DD; pusty = brak):", "cert_wazny_do"),
            ("Numer osoby z kartoteki płacowej, jeśli wypłaty idą z umowy (pusty = brak):", "ubezpieczony_id"),
        )
        wpisane: dict[str, str] = {}
        for etykieta, klucz in pola:
            tekst, ok = QInputDialog.getText(self, "Rezydencja odbiorcy", etykieta)
            if not ok:
                return
            wpisane[klucz] = tekst
        opisy = [_BEZ_WYBORU_OSOBY, *OSOBY_REZYDENCJI]
        wybor, ok = QInputDialog.getItem(self, "Rezydencja odbiorcy", "Osoba:", opisy, 0, False)
        if not ok:
            return
        if wybor == _BEZ_WYBORU_OSOBY:
            QMessageBox.warning(self, "Rezydencja odbiorcy", "Wybierz osobę: fizyczna albo prawna.")
            return
        powiazanie, ok = QInputDialog.getItem(
            self, "Rezydencja odbiorcy", "Powiązanie z kartoteką płacową:", ["zostaw", "zdejmij"], 0, False
        )
        if not ok:
            return
        try:
            cert_data = None if not wpisane["cert_data"].strip() else date.fromisoformat(wpisane["cert_data"].strip())
            cert_wazny_do = (
                None if not wpisane["cert_wazny_do"].strip() else date.fromisoformat(wpisane["cert_wazny_do"].strip())
            )
            ubezpieczony_tekst = wpisane["ubezpieczony_id"].strip()
            if ubezpieczony_tekst and not ubezpieczony_tekst.isdigit():
                raise ValueError("numer osoby z kartoteki to liczba, np. 3")
            ubezpieczony_id = int(ubezpieczony_tekst) if ubezpieczony_tekst else None
        except ValueError as blad:
            QMessageBox.warning(self, "Rezydencja odbiorcy", f"Popraw pole: {blad}")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_REZYDENCJA,
            polecenia.zapisz_rezydencje_odbiorcy,
            opis=f"Rezydencja odbiorcy {wpisane['odbiorca'].strip()}",
            odbiorca=wpisane["odbiorca"],
            osoba=wybor,
            kraj=wpisane["kraj"],
            cert_data=cert_data,
            cert_wazny_do=cert_wazny_do,
            ubezpieczony_id=ubezpieczony_id,
            odlacz=powiazanie == "zdejmij",
        )

    def _lista_rezydencji(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_LISTA_REZYDENCJI,
            polecenia.lista_rezydencji_odbiorcow,
            opis="Lista rezydencji odbiorców",
        )

    def _zestawienie_ift(self) -> None:
        rok = self._rok_albo_komunikat()
        if rok is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IFT,
            polecenia.zestawienie_ift1r,
            opis=f"Zestawienie IFT za {rok} r.",
            rok=rok,
        )

    def _koryguj_pit11(self) -> None:
        rok = self._rok_albo_komunikat()
        if rok is None:
            return
        pesel, ok = QInputDialog.getText(self, "Korekta PIT-11", "PESEL osoby, której informację korygujesz:")
        if not ok or not pesel.strip():
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WYSTAW,
            polecenia.wystaw_pit11,
            opis=f"Korekta PIT-11 za {rok} r.",
            rok=rok,
            pesel=pesel.strip(),
            korekta=True,
        )

    def _wystaw_pit11(self) -> None:
        rok = self._rok_albo_komunikat()
        if rok is None:
            return
        pesel, ok = QInputDialog.getText(
            self, "Wystaw PIT-11", "PESEL jednej osoby (pusty = wszystkie osoby z wypłatami):"
        )
        if not ok:
            return
        zakres = f"osoby o PESEL {pesel.strip()}" if pesel.strip() else "wszystkich osób z wypłatami"
        odpowiedz = QMessageBox.question(
            self,
            "Wystawienie PIT-11",
            f"Wystawić PIT-11 za {rok} r. dla {zakres}? Partia z jednym brakiem adresu "
            "albo urzędu nie wychodzi w całości. Osoba z pozycją bez rodzaju umowy albo dziełem z prawami "
            "autorskimi zostanie pominięta i wymieniona w wyniku.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WYSTAW,
            polecenia.wystaw_pit11,
            opis=f"PIT-11 za {rok} r.",
            rok=rok,
            pesel=pesel.strip() or None,
        )
