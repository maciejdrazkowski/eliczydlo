"""Panel „DRA i RCA płatnika” na ekranie Podatki, obok panelu DRA właściciela.

Każdy przycisk woła adapter z `gui/polecenia` (ten sam, co CLI i strona):
wymóg (`wymog_dra_rca_platnika`), podgląd DRA z osobami (`podglad_dra_kedu`), plik KEDU z osobami
(`zapisz_dra_rca_kedu` z SHA-256 podglądu),
odnotowanie złożenia, wpłata składek (`zaplac_skladki_platnika`, czyli `place
wplata`), nkup spółki (`ujmij_nkup_skladek_spolki`) i kod QR składek na rachunek
ZUS (`zapisz_kod_qr_przelewu` z `RODZAJ_QR_SKLADEK_PLATNIKA`), zasiłek ZUS do ZUSRSA (kody 311, 312, 313,
314, 319, 327; `dodaj_nieobecnosc_zus_rsa`, ta sama usługa co `place zasilek-zus dodaj`). Okno niczego nie
liczy: pokazuje zdanie wymogu, wydruk, kwoty i komunikaty usługi.

Dla spółki albo JDG bez osób zgłoszonych w miesiącu wymóg mówi, że DRA nie jest
wymagana, i podaje powód z usługi; przyciski pliku są wtedy wyłączone."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PrzyciskPlikuSerwera, opis_pliku
from eliczydlo.gui.watek_zdalny import PlikZLaptopa
from eliczydlo.gui.powloka import zastosuj_wyglad_tabeli
from eliczydlo.gui.uklady import RzadZawijany, napis_zawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.place import (
    WpisNieobecnosci,
    WynikWnioskuWyrownania,
    WynikWplatyPlatnika,
    WynikZasilkuZus,
    WynikZmiany,
)
from eliczydlo.uslugi.przelew_qr import KodPrzelewu
from eliczydlo.uslugi.wynagrodzenie_platnika import WynikZlozeniaDra
from eliczydlo.uslugi.zus import PlikDraKedu, PlikDraRcaKedu, WymogDraRca

_POL_WYMOG = "dra_rca_wymog"
_POL_PODGLAD = "dra_rca_podglad"
_POL_PLIK = "dra_rca_plik"
_POL_ODNOTUJ = "dra_rca_odnotuj"
_POL_UJETO_RECZNIE = "dra_rca_ujeto_recznie"
_POL_BRAK_WYPLAT = "dra_rca_brak_wyplat"
_POL_WPLATA = "dra_rca_wplata"
_POL_NKUP = "dra_rca_nkup"
_POL_QR = "dra_rca_qr"
_POL_UMOWY = "dra_rca_umowy"
_POL_ZASILEK = "dra_rca_zasilek"
_POL_KOREKTA_ZASILKU = "dra_rca_korekta_zasilku"
_POL_WNIOSEK = "dra_rca_wniosek_wyrownania"
_POL_NIEOBECNOSCI = "dra_rca_nieobecnosci"
_POL_USUN_NIEOBECNOSC = "dra_rca_usun_nieobecnosc"
_POLECENIA = (
    _POL_WYMOG,
    _POL_PODGLAD,
    _POL_PLIK,
    _POL_ODNOTUJ,
    _POL_UJETO_RECZNIE,
    _POL_BRAK_WYPLAT,
    _POL_WPLATA,
    _POL_NKUP,
    _POL_QR,
    _POL_UMOWY,
    _POL_ZASILEK,
    _POL_KOREKTA_ZASILKU,
    _POL_WNIOSEK,
    _POL_NIEOBECNOSCI,
    _POL_USUN_NIEOBECNOSC,
)

_KOLUMNY_NIEOBECNOSCI = ("Osoba", "Kod", "Okres", "Wpis", "Usuwanie")

_ZDANIE_PUSTE = (
    "Najpierw sprawdź wymóg dla wybranego miesiąca, potem pokaż DRA: program liczy sumy i niczego nie zapisuje. "
    "Plik KEDU zapisujesz z pokazanego wydruku (ZUSDRA, a ZUSRCA i ZUSRSA, gdy są osoby i nieobecności), "
    "a zmiana danych od podglądu odmawia zapisu."
)


class PanelDraRcaPlatnika(QGroupBox):
    """Grupa „DRA i RCA płatnika” z wymogiem, plikiem KEDU, odnotowaniem, wpłatą
    składek, nkupem spółki i kodem QR składek. Każdy wynik to wynik usługi."""

    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        miejsce: str,
        parent: QWidget | None = None,
        okres: str | None = None,
    ) -> None:
        super().__init__("DRA i RCA płatnika (KEDU 5.7) z osobami zgłoszonymi", parent)
        self._watek = watek
        self._miejsce = miejsce
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, lambda _entity_id: self.wyczysc())
        self.ostatni_plik: PlikDraRcaKedu | None = None
        self._okres_pliku = ""
        self._wysylany: tuple[str, str] = ("", "")
        self._podglad_sha256 = ""

        self._pole_okres = QLineEdit(
            okres if okres is not None else QDate.currentDate().addMonths(-1).toString("yyyy-MM")
        )
        self._pole_okres.setObjectName("dra_rca_okres")
        self._pole_okres.setToolTip("Miesiąc deklaracji w formacie RRRR-MM.")
        self._przycisk_wymogu = QPushButton("Sprawdź wymóg DRA i RCA")
        self._przycisk_wymogu.setObjectName("dra_rca_wymog_przycisk")

        self._pole_stanowisk = QLineEdit()
        self._pole_stanowisk.setObjectName("dra_rca_stanowiska_fep")
        self._pole_stanowisk.setToolTip(
            "VIII.02: liczba stanowisk w szczególnych warunkach. Wymagana, gdy są pracownicy z FEP; pusta, gdy nie ma."
        )

        uklad_okresu = QHBoxLayout()
        uklad_okresu.addWidget(QLabel("Miesiąc (RRRR-MM):"))
        uklad_okresu.addWidget(self._pole_okres)
        uklad_okresu.addWidget(QLabel("Stanowiska FEP (VIII.02):"))
        uklad_okresu.addWidget(self._pole_stanowisk)
        uklad_okresu.addWidget(self._przycisk_wymogu)
        uklad_okresu.addStretch()

        self._wymog = QLabel()
        self._wymog.setObjectName("dra_rca_wymog")
        self._wymog.setWordWrap(True)
        self._wymog.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        # --- plik KEDU ---
        self._przycisk = QPushButton("Pokaż DRA i RCA płatnika za miesiąc")
        self._przycisk.setObjectName("dra_rca_przycisk")
        self._przycisk.setEnabled(False)
        self._przycisk_zapisu = QPushButton("Zapisz plik DRA i RCA płatnika")
        self._przycisk_zapisu.setObjectName("dra_rca_zapisz")
        self._przycisk_zapisu.setEnabled(False)

        uklad_pliku = QHBoxLayout()
        uklad_pliku.addWidget(self._przycisk)
        uklad_pliku.addWidget(self._przycisk_zapisu)
        uklad_pliku.addStretch()

        self._komunikat = QLabel(_ZDANIE_PUSTE)
        self._komunikat.setWordWrap(True)
        self._komunikat.setObjectName("dra_rca_komunikat")
        self._komunikat.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self._sciezka = QLabel()
        self._sciezka.setObjectName("dra_rca_sciezka")
        self._sciezka.setWordWrap(True)
        self._sciezka.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._sha256 = QLabel()
        self._sha256.setObjectName("dra_rca_sha256")
        self._sha256.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self._otworz_plik = PrzyciskPlikuSerwera(watek, self, nazwa_rodzaju="plik DRA i RCA płatnika")
        self._otworz_plik.setObjectName("dra_rca_otworz_plik")

        self._wydruk = QPlainTextEdit()
        self._wydruk.setObjectName("dra_rca_wydruk")
        self._wydruk.setReadOnly(True)
        self._wydruk.setMinimumHeight(160)

        self._pole_zlozono = QLineEdit()
        self._pole_zlozono.setObjectName("dra_rca_zlozono")
        self._pole_zlozono.setPlaceholderText("RRRR-MM-DD, wymagane")
        self._pole_zlozono.setToolTip("Data złożenia (RRRR-MM-DD). Wpisuje ją użytkownik, program jej nie podpowiada.")
        self._pole_identyfikator = QLineEdit()
        self._pole_identyfikator.setObjectName("dra_rca_identyfikator")
        self._pole_identyfikator.setPlaceholderText("identyfikator (opcjonalnie)")
        self._przycisk_odnotuj = QPushButton("Odnotuj złożenie tego pliku")
        self._przycisk_odnotuj.setObjectName("dra_rca_odnotuj")
        self._przycisk_odnotuj.setEnabled(False)
        self._wynik_odnotowania = QLabel()
        self._wynik_odnotowania.setObjectName("dra_rca_wynik_odnotowania")
        self._wynik_odnotowania.setWordWrap(True)

        self._pasek_odnotowania = QWidget()
        uklad_odnotowania = QHBoxLayout(self._pasek_odnotowania)
        uklad_odnotowania.setContentsMargins(0, 0, 0, 0)
        uklad_odnotowania.addWidget(QLabel("Złożono:"))
        uklad_odnotowania.addWidget(self._pole_zlozono)
        uklad_odnotowania.addWidget(self._pole_identyfikator)
        uklad_odnotowania.addWidget(self._przycisk_odnotuj)
        uklad_odnotowania.addStretch()

        # Ujęcie ręczne nie zależy od pliku w tej sesji: wynagrodzenie z wcześniejszej sesji czeka w Skrzynce,
        # a pasek odnotowania ukrywa się bez pliku, więc przycisk stoi poza nim.
        self._przycisk_ujeto = QPushButton("Oznacz wynagrodzenie jako ujęte ręcznie")
        self._przycisk_ujeto.setObjectName("dra_ujeto_recznie_przycisk")
        self._wynik_ujeto = QLabel()
        self._wynik_ujeto.setWordWrap(True)
        uklad_ujeto = QHBoxLayout()
        uklad_ujeto.addWidget(self._przycisk_ujeto)
        uklad_ujeto.addWidget(self._wynik_ujeto)
        uklad_ujeto.addStretch()

        # Potwierdzenie braku wypłat w miesiącu DRA (JDG z umową bez wypłaty): ta sama usługa co CLI.
        self._przycisk_brak_wyplat = QPushButton("Potwierdź: w tym miesiącu nie było wypłat")
        self._przycisk_brak_wyplat.setObjectName("dra_rca_brak_wyplat")
        self._wynik_brak_wyplat = QLabel()
        self._wynik_brak_wyplat.setWordWrap(True)
        uklad_brak_wyplat = QHBoxLayout()
        uklad_brak_wyplat.addWidget(self._przycisk_brak_wyplat)
        uklad_brak_wyplat.addWidget(self._wynik_brak_wyplat)
        uklad_brak_wyplat.addStretch()

        # --- wpłata składek płatnika ---
        self._pole_data_wplaty = QLineEdit()
        self._pole_data_wplaty.setObjectName("dra_rca_data_wplaty")
        self._pole_data_wplaty.setToolTip("Data wpłaty (RRRR-MM-DD).")
        self._pole_kwota_wplaty = QLineEdit()
        self._pole_kwota_wplaty.setObjectName("dra_rca_kwota_wplaty")
        self._pole_kwota_wplaty.setPlaceholderText("np. 3815,67")
        self._pole_kwota_wplaty.setToolTip("Kwota wpłaty składek płatnika w złotych.")
        self._pole_uwagi_wplaty = QLineEdit()
        self._pole_uwagi_wplaty.setObjectName("dra_rca_uwagi_wplaty")
        self._pole_uwagi_wplaty.setPlaceholderText("uwagi")
        self._pole_uwagi_wplaty.setToolTip("Uwagi do wpłaty. Pole nieobowiązkowe.")
        self._pole_plik_wplaty = QLineEdit()
        self._pole_plik_wplaty.setObjectName("dra_rca_plik_wplaty")
        self._pole_plik_wplaty.setPlaceholderText("plik")
        self._pole_plik_wplaty.setToolTip("Plik potwierdzenia przelewu, nieobowiązkowy. Wybierz go przyciskiem obok.")
        self._przycisk_plik_wplaty = QPushButton("Wybierz…")
        self._przycisk_plik_wplaty.setObjectName("dra_rca_plik_wplaty_wybierz")
        self._przycisk_wplaty = QPushButton("Zapisz wpłatę składek płatnika")
        self._przycisk_wplaty.setObjectName("dra_rca_wplata")
        self._wynik_wplaty = QLabel()
        self._wynik_wplaty.setObjectName("dra_rca_wynik_wplaty")
        self._wynik_wplaty.setWordWrap(True)

        uklad_wplaty = RzadZawijany()
        uklad_wplaty.addWidget(QLabel("Data wpłaty:"))
        uklad_wplaty.addWidget(self._pole_data_wplaty)
        uklad_wplaty.addWidget(QLabel("Kwota (zł):"))
        uklad_wplaty.addWidget(self._pole_kwota_wplaty)
        uklad_wplaty.addWidget(QLabel("Uwagi:"))
        uklad_wplaty.addWidget(self._pole_uwagi_wplaty)
        uklad_wplaty.addWidget(QLabel("Potwierdzenie:"))
        uklad_wplaty.addWidget(self._pole_plik_wplaty)
        uklad_wplaty.addWidget(self._przycisk_plik_wplaty)
        uklad_wplaty.addWidget(self._przycisk_wplaty)
        uklad_wplaty.addStretch()

        # --- zasiłek ZUS do ZUSRSA: pracownik, kod, miesiąc choroby, okres, pola art. 30a/32/34 ---
        self._zasilek_umowa = QComboBox()
        self._zasilek_umowa.setObjectName("dra_rca_zasilek_umowa")
        self._zasilek_miesiac = QLineEdit(polecenia.miesiac_naleznosci_dla_dra(self._pole_okres.text()))
        self._zasilek_miesiac.setObjectName("dra_rca_zasilek_miesiac")
        self._zasilek_miesiac.setToolTip(
            "Miesiąc choroby (RRRR-MM): zasiłek z ZUS idzie do RSA za ten miesiąc. Przy zasiłku płatnika wpisz miesiąc "
            "należności listy."
        )
        self._zasilek_od = QLineEdit()
        self._zasilek_od.setObjectName("dra_rca_zasilek_od")
        self._zasilek_od.setPlaceholderText("od (RRRR-MM-DD)")
        self._zasilek_do = QLineEdit()
        self._zasilek_do.setObjectName("dra_rca_zasilek_do")
        self._zasilek_do.setPlaceholderText("do (RRRR-MM-DD)")
        self._zasilek_kod = QComboBox()
        self._zasilek_kod.setObjectName("dra_rca_zasilek_kod")
        for kod, opis in polecenia.OPISY_KODOW_ZASILKU_ZUS:
            self._zasilek_kod.addItem(opis, kod)
        self._zasilek_wariant = QComboBox()
        self._zasilek_wariant.setObjectName("dra_rca_zasilek_wariant")
        self._zasilek_wariant.addItem("wariant: nie dotyczy", None)
        self._zasilek_wariant.addItem("standard (art. 31 ust. 1-2)", "standard")
        stopa_30a = rejestr_regul.procent_tekst(rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_ART_30A, date.today())
        self._zasilek_wariant.addItem(f"wniosek art. 30a: {stopa_30a} %", "art_30a")
        self._zasilek_rodzaj = QComboBox()
        self._zasilek_rodzaj.setObjectName("dra_rca_zasilek_rodzaj")
        self._zasilek_rodzaj.addItem("opieka (312): nie dotyczy", None)
        for rodzaj, opis in polecenia.OPISY_RODZAJOW_OPIEKI:
            self._zasilek_rodzaj.addItem(opis, rodzaj)
        self._zasilek_inni = QComboBox()
        self._zasilek_inni.setObjectName("dra_rca_zasilek_inni")
        self._zasilek_inni.addItem("inni członkowie (art. 34): nie dotyczy", None)
        self._zasilek_inni.addItem("nie", False)
        self._zasilek_inni.addItem("tak", True)
        self._zasilek_dziecko = QComboBox()
        self._zasilek_dziecko.setObjectName("dra_rca_zasilek_dziecko")
        wiek_dziecka = rejestr_regul.liczba_tekst(rejestr_regul.ZASILEK_OPIEKA_CHORE_DZIECKO_WIEK_LAT, date.today())
        self._zasilek_dziecko.addItem(f"chore dziecko do {wiek_dziecka} lat (art. 34 zdanie drugie): nie dotyczy", None)
        self._zasilek_dziecko.addItem("nie", False)
        self._zasilek_dziecko.addItem("tak", True)
        self._zasilek_wniosek30a = QLineEdit()
        self._zasilek_wniosek30a.setObjectName("dra_rca_zasilek_wniosek30a")
        self._zasilek_wniosek30a.setPlaceholderText("wniosek art. 30a złożony w terminie: data (RRRR-MM-DD)")
        self._zasilek_porod = QLineEdit()
        self._zasilek_porod.setObjectName("dra_rca_zasilek_porod")
        self._zasilek_porod.setPlaceholderText("data porodu, tylko wariant art. 30a: RRRR-MM-DD")
        self._zasilek_przypadek = QComboBox()
        self._zasilek_przypadek.setObjectName("dra_rca_zasilek_przypadek")
        self._zasilek_przypadek.addItem("przypadek art. 31: nie dotyczy", None)
        for przypadek, opis in polecenia.OPISY_PRZYPADKOW_ART_31:
            self._zasilek_przypadek.addItem(opis, przypadek)
        # Brak wyboru to brak odpowiedzi: przy podwyższeniu usługa odmawia, nie zakłada „nie”.
        self._zasilek_bezrobotny = QComboBox()
        self._zasilek_bezrobotny.setObjectName("dra_rca_zasilek_bezrobotny")
        self._zasilek_bezrobotny.addItem("zasiłek dla bezrobotnych (art. 17c ust. 6): wybierz", None)
        self._zasilek_bezrobotny.addItem("nie", False)
        self._zasilek_bezrobotny.addItem("tak", True)
        self._zasilek_kwota_bezrobotny = QLineEdit()
        self._zasilek_kwota_bezrobotny.setObjectName("dra_rca_zasilek_kwota_bezrobotny")
        self._zasilek_kwota_bezrobotny.setPlaceholderText("kwota zasiłku po zaliczce na PIT, tylko przy „tak”")
        self._zasilek_przyczyna = QComboBox()
        self._zasilek_przyczyna.setObjectName("dra_rca_zasilek_przyczyna")
        self._zasilek_przyczyna.addItem("przyczyna art. 11 ust. 2 (tylko 313): wybierz", None)
        for przyczyna, opis in polecenia.OPISY_PRZYCZYN_ART_11_2:
            self._zasilek_przyczyna.addItem(opis, przyczyna)
        self._zasilek_podstawa_przejeta = QLineEdit()
        self._zasilek_podstawa_przejeta.setObjectName("dra_rca_zasilek_podstawa_przejeta")
        self._zasilek_podstawa_przejeta.setPlaceholderText("tylko przy kontynuacji bez zapisanej podstawy: podstawa od płatnika, np. 5500,00")
        self._zasilek_czas_pracy = QLineEdit()
        self._zasilek_czas_pracy.setObjectName("dra_rca_zasilek_czas_pracy")
        miesiecy = rejestr_regul.liczba_tekst(rejestr_regul.ZASILEK_MIESIECY_PODSTAWY, date.today())
        self._zasilek_czas_pracy.setPlaceholderText(
            f"{miesiecy} miesięcy: RRRR-MM:tak:KWOTA albo RRRR-MM:nie[:KWOTA], przy zasiłku płatnika"
        )
        # Pola art. 31 ust. 3f-4a: bez wartości domyślnej. Puste albo brak odpowiedzi przy 319 to odmowa; wyrównanie bez wniosku to brak wyrównania.
        self._zasilek_dni_czesci = QLineEdit()
        self._zasilek_dni_czesci.setObjectName("dra_rca_zasilek_dni_czesci")
        self._zasilek_dni_czesci.setPlaceholderText("319: dni w części drugiego rodzica (art. 31 ust. 3f), 0 gdy żaden")
        self._zasilek_wymiar = QLineEdit()
        self._zasilek_wymiar.setObjectName("dra_rca_zasilek_wymiar")
        self._zasilek_wymiar.setPlaceholderText("319: wymiar czasu pracy, ułamek etatu, np. 0,5 (art. 31 ust. 4a)")
        self._zasilek_nie_wykorzystano = QComboBox()
        self._zasilek_nie_wykorzystano.setObjectName("dra_rca_zasilek_nie_wykorzystano")
        self._zasilek_nie_wykorzystano.addItem("brak odpowiedzi: wybierz (319)", None)
        self._zasilek_nie_wykorzystano.addItem("nie wykorzystano ani dnia urlopu rodzicielskiego w 1. roku: tak", True)
        self._zasilek_nie_wykorzystano.addItem("wykorzystano co najmniej jeden dzień: nie", False)
        self._zasilek_wyrownanie = QComboBox()
        self._zasilek_wyrownanie.setObjectName("dra_rca_zasilek_wyrownanie")
        self._zasilek_wyrownanie.addItem("bez wniosku o wyrównanie do 100 % (311 z art. 30a)", None)
        self._zasilek_wyrownanie.addItem("wniosek o wyrównanie: tak", True)
        self._zasilek_wyrownanie.addItem("bez wyrównania: nie", False)
        self._przycisk_zasilku = QPushButton("Dopisz zasiłek ZUS")
        self._przycisk_zasilku.setObjectName("dra_rca_zasilek")
        self._wynik_zasilku = QLabel()
        self._wynik_zasilku.setObjectName("dra_rca_wynik_zasilku")
        self._wynik_zasilku.setWordWrap(True)
        # --- wniosek o wyrównanie do 100 % bez nowego zasiłku 311: ta sama usługa co CLI `place zasilek-zus wniosek-wyrownania` ---
        self._wniosek_miesiac = QLineEdit(polecenia.miesiac_listy_dla_dra(self._pole_okres.text()))
        self._wniosek_miesiac.setObjectName("dra_rca_wniosek_miesiac")
        self._wniosek_miesiac.setToolTip("Miesiąc należności listy (RRRR-MM), na którą wchodzi wyrównanie.")
        self._wniosek_porod = QLineEdit()
        self._wniosek_porod.setObjectName("dra_rca_wniosek_porod")
        self._wniosek_porod.setPlaceholderText("data porodu (RRRR-MM-DD)")
        self._przycisk_wniosku = QPushButton("Złóż wniosek o wyrównanie do 100 %")
        self._przycisk_wniosku.setObjectName("dra_rca_wniosek_wyrownania")
        self._wynik_wniosku = QLabel()
        self._wynik_wniosku.setObjectName("dra_rca_wynik_wniosku")
        self._wynik_wniosku.setWordWrap(True)

        # --- nieobecności, które DRA za miesiąc niesie: wpis listy (331) albo zasiłek (313) ---
        self._nieobecnosci: tuple[WpisNieobecnosci, ...] = ()
        self._usuwany: WpisNieobecnosci | None = None
        #: Miesiąc choroby zasiłku, który właśnie się dopisuje: pole mogło się zmienić, zanim przyszedł wynik.
        self._miesiac_dopisywanego = ""
        self._dopisany_zasilek: int | None = None
        self._tabela_nieobecnosci = QTableWidget(0, len(_KOLUMNY_NIEOBECNOSCI))
        self._tabela_nieobecnosci.setObjectName("dra_rca_nieobecnosci_tabela")
        self._tabela_nieobecnosci.setHorizontalHeaderLabels(_KOLUMNY_NIEOBECNOSCI)
        zastosuj_wyglad_tabeli(self._tabela_nieobecnosci)
        # W przewijaniu ekranu tabela bez minimum ściska się do kilku pikseli, gdy okno jest niskie.
        self._tabela_nieobecnosci.setMinimumHeight(200)
        self._tabela_nieobecnosci.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_nieobecnosci.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._przycisk_usun_nieobecnosc = QPushButton("Usuń zaznaczoną nieobecność")
        self._przycisk_usun_nieobecnosc.setObjectName("dra_rca_usun_nieobecnosc")
        self._przycisk_usun_nieobecnosc.setEnabled(False)
        self._wynik_nieobecnosci = QLabel()
        self._wynik_nieobecnosci.setObjectName("dra_rca_wynik_nieobecnosci")
        self._wynik_nieobecnosci.setWordWrap(True)

        # Długa pozycja listy nie żąda szerokości całego rzędu: lista trzyma ok. 20 znaków, reszta się skraca.
        for wybor in (
            self._zasilek_umowa,
            self._zasilek_kod,
            self._zasilek_wariant,
            self._zasilek_rodzaj,
            self._zasilek_inni,
            self._zasilek_dziecko,
            self._zasilek_przypadek,
            self._zasilek_bezrobotny,
            self._zasilek_przyczyna,
            self._zasilek_nie_wykorzystano,
            self._zasilek_wyrownanie,
        ):
            wybor.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            wybor.setMinimumContentsLength(20)
        uklad_zasilku = RzadZawijany()
        uklad_zasilku.addWidget(QLabel("Pracownik:"))
        uklad_zasilku.addWidget(self._zasilek_umowa)
        uklad_zasilku.addWidget(QLabel("Miesiąc choroby (RRRR-MM):"))
        uklad_zasilku.addWidget(self._zasilek_miesiac)
        uklad_zasilku.addWidget(QLabel("Od:"))
        uklad_zasilku.addWidget(self._zasilek_od)
        uklad_zasilku.addWidget(QLabel("Do:"))
        uklad_zasilku.addWidget(self._zasilek_do)
        uklad_zasilku.addWidget(self._zasilek_kod)
        uklad_zasilku.addWidget(self._zasilek_wariant)
        uklad_zasilku.addWidget(self._zasilek_rodzaj)
        uklad_zasilku.addWidget(self._zasilek_inni)
        uklad_zasilku.addWidget(self._zasilek_dziecko)
        uklad_zasilku.addWidget(self._zasilek_wniosek30a)
        uklad_zasilku.addWidget(self._zasilek_porod)
        uklad_zasilku.addWidget(self._zasilek_przypadek)
        uklad_zasilku.addWidget(self._zasilek_bezrobotny)
        uklad_zasilku.addWidget(self._zasilek_kwota_bezrobotny)
        uklad_zasilku.addWidget(self._zasilek_przyczyna)
        uklad_zasilku.addWidget(self._zasilek_czas_pracy)
        uklad_zasilku.addWidget(self._zasilek_podstawa_przejeta)
        uklad_zasilku.addWidget(self._zasilek_dni_czesci)
        uklad_zasilku.addWidget(self._zasilek_wymiar)
        uklad_zasilku.addWidget(self._zasilek_nie_wykorzystano)
        uklad_zasilku.addWidget(self._zasilek_wyrownanie)
        uklad_zasilku.addWidget(self._przycisk_zasilku)
        uklad_zasilku.addStretch()

        # --- nkup spółki i kod QR składek ---
        self._przycisk_nkup = QPushButton("Ujmij nkup składek spółki")
        self._przycisk_nkup.setObjectName("dra_rca_nkup")
        self._wynik_nkupu = QLabel()
        self._wynik_nkupu.setObjectName("dra_rca_wynik_nkupu")
        self._wynik_nkupu.setWordWrap(True)
        self._przycisk_qr = QPushButton("Kod QR składek na rachunek ZUS")
        self._przycisk_qr.setObjectName("dra_rca_qr")
        self._wynik_qr = QLabel()
        self._wynik_qr.setObjectName("dra_rca_wynik_qr")
        self._wynik_qr.setWordWrap(True)
        self._wynik_qr.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_okresu)
        uklad.addWidget(self._wymog)
        uklad.addLayout(uklad_pliku)
        uklad.addLayout(uklad_ujeto)
        uklad.addLayout(uklad_brak_wyplat)
        uklad.addWidget(self._komunikat)
        uklad.addWidget(self._sciezka)
        uklad.addWidget(self._sha256)
        uklad.addWidget(self._otworz_plik)
        uklad.addWidget(self._wydruk)
        uklad.addWidget(self._pasek_odnotowania)
        uklad.addWidget(self._wynik_odnotowania)
        uklad.addLayout(uklad_wplaty)
        uklad.addWidget(self._wynik_wplaty)
        uklad.addWidget(self._tabela_nieobecnosci)
        uklad.addWidget(self._przycisk_usun_nieobecnosc)
        uklad.addWidget(self._wynik_nieobecnosci)
        uklad.addLayout(uklad_zasilku)
        uklad.addWidget(self._wynik_zasilku)
        uklad_wniosku = RzadZawijany()
        uklad_wniosku.addWidget(napis_zawijany("Wniosek o wyrównanie (pracownik z pola zasiłku, bez nowego zasiłku 311):"))
        uklad_wniosku.addWidget(QLabel("Miesiąc należności (RRRR-MM):"))
        uklad_wniosku.addWidget(self._wniosek_miesiac)
        uklad_wniosku.addWidget(self._wniosek_porod)
        uklad_wniosku.addWidget(self._przycisk_wniosku)
        uklad_wniosku.addStretch()
        uklad.addLayout(uklad_wniosku)
        uklad.addWidget(self._wynik_wniosku)
        uklad.addWidget(self._przycisk_nkup)
        uklad.addWidget(self._wynik_nkupu)
        uklad.addWidget(self._przycisk_qr)
        uklad.addWidget(self._wynik_qr)
        self._pokaz_wynik(False)

        self._przycisk_wymogu.clicked.connect(self._sprawdz_wymog)
        self._przycisk.clicked.connect(self._pokaz_plik)
        self._przycisk_zapisu.clicked.connect(self._zapisz_plik)
        self._pole_okres.textChanged.connect(self._pola_zmienione)
        self._pole_stanowisk.textChanged.connect(self._pola_zmienione)
        self._przycisk_odnotuj.clicked.connect(self._odnotuj)
        self._przycisk_ujeto.clicked.connect(self._ujmij_reczne)
        self._przycisk_brak_wyplat.clicked.connect(self._potwierdz_brak_wyplat)
        self._przycisk_wplaty.clicked.connect(self._zaplac)
        self._przycisk_plik_wplaty.clicked.connect(self._wybierz_plik_wplaty)
        self._przycisk_zasilku.clicked.connect(self._dopisz_zasilek)
        # Odpowiedzi zasiłku należą do jednej osoby i jednej niezdolności, więc po zmianie pracownika nie mogą zostać.
        self._zasilek_umowa.currentIndexChanged.connect(lambda _indeks: self._wyczysc_pola_zasilku_osoby())
        self._przycisk_wniosku.clicked.connect(self._zloz_wniosek)
        self._przycisk_usun_nieobecnosc.clicked.connect(self._usun_nieobecnosc)
        self._tabela_nieobecnosci.selectionModel().selectionChanged.connect(self._odswiez_usuwanie)
        self._przycisk_nkup.clicked.connect(self._ujmij_nkup)
        self._przycisk_qr.clicked.connect(self._kod_qr)
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        for pole in _POLECENIA:
            self._watek.router_bledow.zarejestruj(self._id(pole), self._blad)
        self._odswiez_umowy()

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc ekranu wchodzi do pola deklaracji. Nic nie czyta."""
        self._pole_okres.setText(okres)

    def _wyczysc_pola_zasilku_osoby(self) -> None:
        """Po zmianie pracownika kwoty i odpowiedzi poprzedniej osoby znikają. Nie woła się po udanym dopisaniu zasiłku:
        data porodu musi zostać, bo `uslugi.place._sprawdz_wniosek_przy_311` odmawia zasiłku 311 po wniosku o wyrównanie."""
        for pole in (
            self._zasilek_podstawa_przejeta,
            self._zasilek_czas_pracy,
            self._zasilek_dni_czesci,
            self._zasilek_wymiar,
            self._zasilek_porod,
            self._zasilek_wniosek30a,
            self._zasilek_kwota_bezrobotny,
        ):
            pole.clear()
        for wybor in (
            self._zasilek_wariant,
            self._zasilek_rodzaj,
            self._zasilek_inni,
            self._zasilek_dziecko,
            self._zasilek_przypadek,
            self._zasilek_bezrobotny,
            self._zasilek_przyczyna,
            self._zasilek_nie_wykorzystano,
            self._zasilek_wyrownanie,
        ):
            wybor.setCurrentIndex(0)

    def wyczysc(self) -> None:
        """Stan jak tuż po zbudowaniu — też po przełączeniu podmiotu."""
        self.ostatni_plik = None
        self._okres_pliku = ""
        self._wymog.clear()
        self._komunikat.setText(_ZDANIE_PUSTE)
        self._wynik_odnotowania.clear()
        self._pole_zlozono.clear()
        self._pole_identyfikator.clear()
        self._wynik_ujeto.clear()
        self._przycisk_ujeto.setEnabled(True)
        self._wynik_brak_wyplat.clear()
        self._przycisk_brak_wyplat.setEnabled(True)
        self._wynik_wplaty.clear()
        self._wynik_zasilku.clear()
        self._wynik_wniosku.clear()
        self._zasilek_podstawa_przejeta.clear()
        self._wynik_nieobecnosci.clear()
        self._tabela_nieobecnosci.setRowCount(0)
        self._nieobecnosci = ()
        self._usuwany = None
        self._dopisany_zasilek = None
        self._przycisk_usun_nieobecnosc.setEnabled(False)
        self._wynik_nkupu.clear()
        self._wynik_qr.clear()
        self._pokaz_wynik(False)
        self._przycisk.setEnabled(False)
        self._przycisk_zapisu.setEnabled(False)
        self._wysylany = ("", "")
        self._podglad_sha256 = ""
        self._przycisk_wymogu.setEnabled(True)
        self._przycisk_wplaty.setEnabled(True)
        self._przycisk_zasilku.setEnabled(True)
        self._przycisk_wniosku.setEnabled(True)
        self._przycisk_nkup.setEnabled(True)
        self._przycisk_qr.setEnabled(True)
        self._odswiez_umowy()

    def showEvent(self, zdarzenie: QShowEvent) -> None:
        """Wpis 331 dodaje ekran listy płac, a zasiłek i usunięcie zmieniają ten panel, więc przy każdym
        pokazaniu panelu lista nieobecności czyta się od nowa, bez klikania „Sprawdź wymóg DRA i RCA”."""
        super().showEvent(zdarzenie)
        self._odswiez_nieobecnosci()

    def _pokaz_wynik(self, widoczny: bool) -> None:
        self._sciezka.setVisible(widoczny)
        self._sha256.setVisible(widoczny)
        self._wydruk.setVisible(widoczny)
        self._pasek_odnotowania.setVisible(widoczny)
        self._przycisk_odnotuj.setEnabled(widoczny and self.ostatni_plik is not None)
        if not widoczny:
            self._otworz_plik.ustaw_plik(None)

    def _okres(self) -> str:
        return self._pole_okres.text().strip()

    def _id(self, pole: str) -> tuple[str, str]:
        """Identyfikator zlecenia tego miejsca. Panel na Podatkach i na ekranie Płace stoją w
        jednym oknie, a router przyjmuje jednego właściciela na `id`, więc każde miejsce ma własne."""
        return (self._miejsce, pole)

    def _pole(self, id_polecenia: object) -> str | None:
        """Pole zlecenia tego panelu albo None, gdy zlecenie jest z drugiego miejsca."""
        if (
            isinstance(id_polecenia, tuple)
            and len(id_polecenia) == 2
            and id_polecenia[0] == self._miejsce
            and id_polecenia[1] in _POLECENIA
        ):
            return id_polecenia[1]
        return None

    def _odswiez_umowy(self) -> None:
        """Lista pracowników do zasiłku z kartoteki płacowej (czytanie na wątku bazy)."""
        self._kontekst.wyslij(
            self._watek, self._id(_POL_UMOWY), polecenia.lista_umow_placowych, opis="Lista pracowników do zasiłku ZUS"
        )

    def _sprawdz_wymog(self) -> None:
        okres = self._okres()
        try:
            self._zasilek_miesiac.setText(polecenia.miesiac_naleznosci_dla_dra(okres))
            self._wniosek_miesiac.setText(polecenia.miesiac_listy_dla_dra(okres))
        except NieprawidloweDaneError:
            pass  # zły okres pokaże odmowę wymogu niżej; miesiące zasiłku i wniosku zostają takie, jakie były
        self._przycisk_wymogu.setEnabled(False)
        self._kontekst.wyslij(
            self._watek, self._id(_POL_WYMOG), polecenia.wymog_dra_rca_platnika, okres, opis=f"Wymóg DRA i RCA za {okres}"
        )
        self._odswiez_nieobecnosci()

    def _odswiez_nieobecnosci(self) -> None:
        """Lista nieobecności, które DRA za miesiąc niesie (czytanie na wątku bazy). Odświeża się
        przy pokazaniu panelu, po dopisaniu zasiłku i po usunięciu wpisu; bez „Sprawdź wymóg”."""
        okres = self._okres()
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_NIEOBECNOSCI),
            polecenia.nieobecnosci_miesiaca_dra,
            okres,
            opis=f"Nieobecności DRA za {okres}",
        )

    def _zaznaczona_nieobecnosc(self) -> WpisNieobecnosci | None:
        indeksy = self._tabela_nieobecnosci.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._nieobecnosci[wiersz] if wiersz < len(self._nieobecnosci) else None

    def _odswiez_usuwanie(self) -> None:
        wpis = self._zaznaczona_nieobecnosc()
        self._przycisk_usun_nieobecnosc.setEnabled(wpis is not None and wpis.usuwalny)

    def _pokaz_nieobecnosci(self, wpisy: tuple[WpisNieobecnosci, ...]) -> None:
        self._nieobecnosci = wpisy
        self._tabela_nieobecnosci.setRowCount(len(wpisy))
        for wiersz, wpis in enumerate(wpisy):
            usuwanie = "do usunięcia" if wpis.usuwalny else f"nie: {wpis.powod}"
            komorki = (
                wpis.osoba,
                wpis.kod,
                f"{wpis.okres_od.isoformat()} – {wpis.okres_do.isoformat()}",
                wpis.opis,
                usuwanie,
            )
            for kolumna, tekst in enumerate(komorki):
                self._tabela_nieobecnosci.setItem(wiersz, kolumna, QTableWidgetItem(tekst))
        self._odswiez_usuwanie()

    def _usun_nieobecnosc(self) -> None:
        """Usuwa wpis tylko, gdy usługa go wpuszcza (`usuwalny`); odmowę usługi pokazuje komunikat."""
        wpis = self._zaznaczona_nieobecnosc()
        if wpis is None or not wpis.usuwalny:
            return
        self._usuwany = wpis
        self._przycisk_usun_nieobecnosc.setEnabled(False)
        self._wynik_nieobecnosci.clear()
        adapter: Callable[..., object]
        if wpis.zrodlo == "wniosek":
            adapter, argument = polecenia.usun_wniosek_wyrownania, {"wniosek_id": wpis.id}
        elif wpis.zrodlo == "lista":
            adapter, argument = polecenia.usun_nieobecnosc_listy_plac, {"nieobecnosc_id": wpis.id}
        else:
            adapter, argument = polecenia.usun_nieobecnosc_zus_rsa, {"nieobecnosc_id": wpis.id}
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_USUN_NIEOBECNOSC),
            adapter,
            opis=f"Usunięcie nieobecności: {wpis.osoba}, {wpis.opis}",
            **argument,
        )

    def _biezace(self) -> tuple[str, str]:
        """Miesiąc i VIII.02 z formularza w tej chwili."""
        return self._okres(), self._pole_stanowisk.text().strip()

    def _pola_zmienione(self) -> None:
        """Zmiana miesiąca albo VIII.02 po podglądzie unieważnia go: zapis idzie tylko z tym, co pokazano."""
        if not self._przycisk_zapisu.isEnabled():
            return
        self._przycisk_zapisu.setEnabled(False)
        self._podglad_sha256 = ""
        self._komunikat.setText("Zmieniono pola po podglądzie. Pokaż DRA jeszcze raz, żeby zapisać plik.")

    def _pokaz_plik(self) -> None:
        okres, stanowiska = self._biezace()
        self._wysylany = (okres, stanowiska)
        self._przycisk.setEnabled(False)
        self._przycisk_zapisu.setEnabled(False)
        self._podglad_sha256 = ""
        self.ostatni_plik = None
        self._otworz_plik.ustaw_plik(None)
        self._przycisk_odnotuj.setEnabled(False)
        self._wynik_odnotowania.clear()
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_PODGLAD),
            polecenia.podglad_dra_rca_kedu,
            okres,
            stanowiska_fep_tekst=stanowiska,
            opis=f"Podgląd DRA i RCA płatnika za {okres}",
        )

    def _zapisz_plik(self) -> None:
        okres, stanowiska = self._wysylany
        sha256 = self._podglad_sha256
        self._przycisk.setEnabled(False)
        self._przycisk_zapisu.setEnabled(False)
        self._podglad_sha256 = ""
        self.ostatni_plik = None
        self._otworz_plik.ustaw_plik(None)
        self._przycisk_odnotuj.setEnabled(False)
        self._wynik_odnotowania.clear()
        self._pole_zlozono.clear()
        self._pole_identyfikator.clear()
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_PLIK),
            polecenia.zapisz_dra_rca_kedu,
            okres,
            stanowiska_fep_tekst=stanowiska,
            oczekiwany_sha256=sha256,
            opis=f"Plik DRA i RCA płatnika za {okres}",
        )

    def _ujmij_reczne(self) -> None:
        self._przycisk_ujeto.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_UJETO_RECZNIE),
            polecenia.oznacz_wynagrodzenie_ujete_recznie,
            okres=self._okres(),
            opis=f"Oznaczenie wynagrodzenia za {self._okres()} jako ujętego ręcznie",
        )

    def _potwierdz_brak_wyplat(self) -> None:
        self._przycisk_brak_wyplat.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_BRAK_WYPLAT),
            polecenia.potwierdz_brak_wyplat_zus,
            okres=self._okres(),
            opis=f"Potwierdzenie braku wypłat za {self._okres()}",
        )

    def _odnotuj(self) -> None:
        if self.ostatni_plik is None:
            return
        self._przycisk_odnotuj.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_ODNOTUJ),
            polecenia.odnotuj_zlozenie_dra_rca_kedu,
            self._okres_pliku,
            opis=f"Odnotowanie złożenia DRA i RCA za {self._okres_pliku}",
            zlozono=self._pole_zlozono.text().strip(),
            identyfikator=self._pole_identyfikator.text().strip() or None,
            oczekiwany_sha256=self.ostatni_plik.sha256,
        )

    def _zaplac(self) -> None:
        okres = self._okres()
        self._przycisk_wplaty.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_WPLATA),
            polecenia.zaplac_skladki_platnika,
            okres=okres,
            opis=f"Wpłata składek płatnika za {okres}",
            data_tekst=self._pole_data_wplaty.text().strip(),
            kwota_tekst=self._pole_kwota_wplaty.text().strip(),
            uwagi=self._pole_uwagi_wplaty.text().strip() or None,
            plik=self._plik_wplaty(),
        )

    def _plik_wplaty(self) -> Path | PlikZLaptopa | None:
        tekst = self._pole_plik_wplaty.text().strip()
        if not tekst:
            return None
        # Serwer nie widzi dysku laptopa: w trybie zdalnym idą bajty pliku.
        return PlikZLaptopa(Path(tekst)) if self._watek.tryb_zdalny else Path(tekst)

    def _wybierz_plik_wplaty(self) -> None:
        sciezka, _ = QFileDialog.getOpenFileName(self, "Potwierdzenie przelewu składek płatnika", "", "Wszystkie pliki (*)")
        if sciezka:
            self._pole_plik_wplaty.setText(sciezka)

    def _dopisz_zasilek(self) -> None:
        umowa_id = self._zasilek_umowa.currentData()
        if umowa_id is None:
            self._wynik_zasilku.setText("Wybierz pracownika z listy.")
            return
        miesiac = self._zasilek_miesiac.text().strip()
        self._miesiac_dopisywanego = miesiac
        self._dopisany_zasilek = None
        self._przycisk_zasilku.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_ZASILEK),
            polecenia.dodaj_nieobecnosc_zus_rsa,
            opis=f"Zasiłek ZUS za {miesiac}",
            umowa_id=umowa_id,
            miesiac_naleznosci=miesiac,
            kod_swiadczenia=self._zasilek_kod.currentData(),
            okres_od_tekst=self._zasilek_od.text().strip(),
            okres_do_tekst=self._zasilek_do.text().strip(),
            rodzaj_opieki=self._zasilek_rodzaj.currentData(),
            inni_czlonkowie_moga_opiekowac=self._zasilek_inni.currentData(),
            wariant_wniosku=self._zasilek_wariant.currentData(),
            dziecko_do_2_lat=self._zasilek_dziecko.currentData(),
            wniosek_30a_data_tekst=self._zasilek_wniosek30a.text().strip(),
            data_porodu_tekst=self._zasilek_porod.text().strip(),
            przypadek_art_31=self._zasilek_przypadek.currentData(),
            pobiera_zasilek_dla_bezrobotnych=self._zasilek_bezrobotny.currentData(),
            kwota_zasilku_bezrobotnego_tekst=self._zasilek_kwota_bezrobotny.text().strip(),
            przyczyna_100=self._zasilek_przyczyna.currentData(),
            czas_pracy_tekst=self._zasilek_czas_pracy.text().strip() or None,
            podstawa_przejeta_tekst=self._zasilek_podstawa_przejeta.text().strip() or None,
            dni_czesci_drugiego_rodzica_tekst=self._zasilek_dni_czesci.text().strip() or None,
            wymiar_pracy_tekst=self._zasilek_wymiar.text().strip() or None,
            nie_wykorzystano_urlopu_rodzicielskiego=self._zasilek_nie_wykorzystano.currentData(),
            wyrownanie_do_100=self._zasilek_wyrownanie.currentData(),
        )

    def _zloz_wniosek(self) -> None:
        umowa_id = self._zasilek_umowa.currentData()
        if umowa_id is None:
            self._wynik_wniosku.setText("Wybierz pracownika z listy.")
            return
        miesiac = self._wniosek_miesiac.text().strip()
        self._przycisk_wniosku.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_WNIOSEK),
            polecenia.zloz_wniosek_wyrownania_macierzynskiego,
            opis=f"Wniosek o wyrównanie do 100 % za {miesiac}",
            umowa_id=umowa_id,
            miesiac_naleznosci=miesiac,
            data_porodu_tekst=self._wniosek_porod.text().strip(),
        )

    def _ujmij_nkup(self) -> None:
        okres = self._okres()
        self._przycisk_nkup.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_NKUP),
            polecenia.ujmij_nkup_skladek_spolki,
            okres=okres,
            opis=f"Nkup składek płatnika za {okres}",
            dzisiaj=date.today(),
        )

    def _kod_qr(self) -> None:
        okres = self._okres()
        self._przycisk_qr.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_QR),
            polecenia.zapisz_kod_qr_przelewu,
            okres,
            polecenia.RODZAJ_QR_SKLADEK_PLATNIKA,
            opis=f"Kod QR składek płatnika za {okres}",
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        pole = self._pole(id_polecenia)
        if pole is None or not self._kontekst.przyjmij(id_polecenia):
            return
        if pole == _POL_WYMOG:
            assert isinstance(wynik, WymogDraRca)
            self._przycisk_wymogu.setEnabled(True)
            self._wymog.setText(wynik.zdanie)
            self._przycisk.setEnabled(wynik.wymagana)
        elif pole == _POL_PLIK:
            assert isinstance(wynik, PlikDraRcaKedu)
            self._przycisk.setEnabled(True)
            self._przycisk_zapisu.setEnabled(False)
            self.ostatni_plik = wynik
            self._okres_pliku = wynik.okres
            self._komunikat.setText(
                "Plik zapisany i zwalidowany schematem XSD KEDU 5.7. Sprawdź wydruk kontrolny poniżej."
            )
            plik = opis_pliku(wynik.sciezka, tryb_zdalny=self._watek.tryb_zdalny)
            self._sciezka.setText(f"Plik: {plik}")
            self._otworz_plik.ustaw_plik(wynik.sciezka)
            self._sha256.setText(f"SHA-256: {wynik.sha256}")
            self._wydruk.setPlainText(polecenia.wydruk_kontrolny_dra_kedu(wynik))
            self._pokaz_wynik(True)
        elif pole == _POL_PODGLAD:
            assert isinstance(wynik, (PlikDraKedu, PlikDraRcaKedu))
            self._przycisk.setEnabled(True)
            self._podglad_sha256 = wynik.sha256
            self._przycisk_zapisu.setEnabled(self._biezace() == self._wysylany)
            self._komunikat.setText(
                "Podgląd nie zapisuje pliku. Sprawdź wydruk; „Zapisz plik” zapisze dokładnie to, co widać."
            )
            self._sciezka.clear()
            self._sha256.setText(f"SHA-256 podglądu: {wynik.sha256}")
            self._wydruk.setPlainText(polecenia.wydruk_kontrolny_dra_kedu(wynik, zapisano=False))
            self._pokaz_wynik(True)
            self._pasek_odnotowania.setVisible(False)
        elif pole == _POL_ODNOTUJ:
            assert isinstance(wynik, WynikZlozeniaDra)
            self._wynik_odnotowania.setText(wynik.zdanie)
        elif pole == _POL_UJETO_RECZNIE:
            assert isinstance(wynik, str)
            self._przycisk_ujeto.setEnabled(True)
            self._wynik_ujeto.setText(wynik)
        elif pole == _POL_BRAK_WYPLAT:
            self._przycisk_brak_wyplat.setEnabled(True)
            self._wynik_brak_wyplat.setText("Zapisano w dzienniku, że nie było wypłat.")
        elif pole == _POL_WPLATA:
            assert isinstance(wynik, WynikWplatyPlatnika)
            self._przycisk_wplaty.setEnabled(True)
            self._wynik_wplaty.setText(wynik.komunikat)
            # Zapamiętana kwota zostawiona w polu dałaby drugi zapis przy kolejnym kliknięciu.
            self._pole_kwota_wplaty.clear()
            self._pole_uwagi_wplaty.clear()
            self._pole_plik_wplaty.clear()
        elif pole == _POL_NKUP:
            self._przycisk_nkup.setEnabled(True)
            self._wynik_nkupu.setText(f"Nkup składek płatnika ujęty (różnica podatkowa #{wynik}).")
        elif pole == _POL_NIEOBECNOSCI:
            assert isinstance(wynik, tuple)
            self._pokaz_nieobecnosci(wynik)
        elif pole == _POL_USUN_NIEOBECNOSC:
            usuniety, self._usuwany = self._usuwany, None
            if usuniety is not None:
                zdanie = "Cofnięto wniosek" if usuniety.zrodlo == "wniosek" else "Usunięto nieobecność"
                sprawdzenie = f" {usuniety.po_usunieciu}" if usuniety.po_usunieciu else ""
                linie = [f"{zdanie}: {usuniety.osoba}, {usuniety.opis}.{sprawdzenie}"]
                # Zapis jest zrobiony; plik DRA, którego nazwy nie udało się zmienić, to ostrzeżenie w wyniku.
                if isinstance(wynik, WynikZmiany):
                    linie.extend(wynik.uwagi)
                self._wynik_nieobecnosci.setText("\n".join(linie))
            self._odswiez_nieobecnosci()
        elif pole == _POL_UMOWY:
            assert isinstance(wynik, list)
            self._zasilek_umowa.clear()
            self._zasilek_umowa.addItem("— wybierz —", None)
            for umowa in wynik:
                self._zasilek_umowa.addItem(f"{umowa.imie} {umowa.nazwisko} — {umowa.pesel_zamaskowany}", umowa.id)
        elif pole == _POL_WNIOSEK:
            assert isinstance(wynik, WynikWnioskuWyrownania)
            self._przycisk_wniosku.setEnabled(True)
            self._wynik_wniosku.setText("\n".join([wynik.komunikat, *wynik.uwagi]))
            self._odswiez_nieobecnosci()
        elif pole == _POL_ZASILEK:
            assert isinstance(wynik, WynikZasilkuZus)
            self._przycisk_zasilku.setEnabled(True)
            self._wynik_zasilku.setText("\n".join([f"Dopisano zasiłek ZUS nr {wynik.id}.", *wynik.uwagi]))
            # Podstawa przejęta obowiązuje tylko dopisaną niezdolność; kolejna kontynuacja podaje ją od nowa.
            self._zasilek_podstawa_przejeta.clear()
            self._odswiez_nieobecnosci()
            # DRA za miesiąc choroby może być już złożona: wtedy wpis mówi, co skorygować. Ten miesiąc bywa inny niż
            # miesiąc deklaracji panelu, więc idzie osobny odczyt.
            self._dopisany_zasilek = wynik.id
            self._kontekst.wyslij(
                self._watek,
                self._id(_POL_KOREKTA_ZASILKU),
                polecenia.nieobecnosci_miesiaca_dra,
                self._miesiac_dopisywanego,
                opis=f"Korekta DRA za {self._miesiac_dopisywanego}",
            )
        elif pole == _POL_KOREKTA_ZASILKU:
            assert isinstance(wynik, tuple)
            for wpis in wynik:
                if wpis.zrodlo == "zus" and wpis.id == self._dopisany_zasilek and wpis.korekta:
                    self._wynik_zasilku.setText(f"{self._wynik_zasilku.text()} KOREKTA: {wpis.korekta}")
        else:
            assert isinstance(wynik, KodPrzelewu)
            self._przycisk_qr.setEnabled(True)
            self._wynik_qr.setText(polecenia.wydruk_kod_qr_przelewu(wynik))

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        pole = self._pole(id_polecenia)
        if pole is None or not self._kontekst.przyjmij(id_polecenia):
            return
        notatki = "".join(f" {n}" for n in getattr(wyjatek, "__notes__", ()))
        tekst = f"{wyjatek}{notatki}"
        if pole == _POL_WYMOG:
            self._przycisk_wymogu.setEnabled(True)
            self._wymog.setText(f"Wymóg nie sprawdzony. {tekst}")
        elif pole == _POL_PLIK:
            self._przycisk.setEnabled(True)
            self.ostatni_plik = None
            self._okres_pliku = ""
            self._przycisk_zapisu.setEnabled(False)
            self._podglad_sha256 = ""
            self._komunikat.setText(f"Plik DRA i RCA płatnika nie powstał. {tekst}")
            self._pokaz_wynik(False)
        elif pole == _POL_PODGLAD:
            self._przycisk.setEnabled(True)
            self._przycisk_zapisu.setEnabled(False)
            self._podglad_sha256 = ""
            self._komunikat.setText(f"Podgląd DRA i RCA płatnika nie powstał. {tekst}")
            self._pokaz_wynik(False)
        elif pole == _POL_ODNOTUJ:
            self._przycisk_odnotuj.setEnabled(self.ostatni_plik is not None)
            self._wynik_odnotowania.setText(f"Wpis nie powstał. {tekst}")
        elif pole == _POL_UJETO_RECZNIE:
            self._przycisk_ujeto.setEnabled(True)
            self._wynik_ujeto.setText(f"Oznaczenie nie zapisane. {tekst}")
        elif pole == _POL_BRAK_WYPLAT:
            self._przycisk_brak_wyplat.setEnabled(True)
            self._wynik_brak_wyplat.setText(f"Potwierdzenie nie zapisane. {tekst}")
        elif pole == _POL_WPLATA:
            self._przycisk_wplaty.setEnabled(True)
            self._wynik_wplaty.setText(f"Wpłata nie zapisana. {tekst}")
        elif pole == _POL_NKUP:
            self._przycisk_nkup.setEnabled(True)
            self._wynik_nkupu.setText(f"Nkup nie ujęty. {tekst}")
        elif pole == _POL_KOREKTA_ZASILKU:
            self._wynik_zasilku.setText(
                f"{self._wynik_zasilku.text()} Nie sprawdzono, czy złożona DRA wymaga korekty. {tekst}"
            )
        elif pole == _POL_NIEOBECNOSCI:
            self._pokaz_nieobecnosci(())
            self._wynik_nieobecnosci.setText(f"Nieobecności nie wczytane. {tekst}")
        elif pole == _POL_USUN_NIEOBECNOSC:
            self._usuwany = None
            self._wynik_nieobecnosci.setText(f"Nieobecność nie usunięta. {tekst}")
            self._odswiez_usuwanie()
        elif pole == _POL_UMOWY:
            self._wynik_zasilku.setText(f"Lista pracowników nie wczytana. {tekst}")
        elif pole == _POL_WNIOSEK:
            self._przycisk_wniosku.setEnabled(True)
            self._wynik_wniosku.setText(f"Wniosek nie złożony. {tekst}")
        elif pole == _POL_ZASILEK:
            self._przycisk_zasilku.setEnabled(True)
            self._wynik_zasilku.setText(f"Zasiłek nie dopisany. {tekst}")
        else:
            self._przycisk_qr.setEnabled(True)
            self._wynik_qr.setText(f"Kod QR nie powstał. {tekst}")
        pokaz_blad_domenowy(self, wyjatek)
