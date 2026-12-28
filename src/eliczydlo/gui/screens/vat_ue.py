"""Ekran „VAT-UE” — informacja podsumowująca i korekta VAT-UEK za miesiąc.

Ekran niczego nie liczy: stan, generowanie pliku, odnotowanie złożenia, flaga
pośrednika, nabycie WNT, import towarów i dowód wywozu idą przez `polecenia.*`
(te same funkcje co CLI i strona „/vat-ue”). Każde wywołanie biegnie w wątku bazy (`WatekBazy`), a wynik
wraca sygnałem. Program niczego nie wysyła do urzędu.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import cast

from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QMessageBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import (
    Karta,
    NakladkaZajetosci,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.uklady import PoleWyboruZawijane, napis_zawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.podatki import rejestr_regul
from eliczydlo.rejestr_vat.nabycie import WynikNabycia
from eliczydlo.uslugi.vat_ue import ListaCallOff, WpisInformacji, WynikInformacji

_POL_STAN = "vat_ue_stan"
_POL_GENERUJ = "vat_ue_generuj"
_POL_ODNOTUJ = "vat_ue_odnotuj"
_POL_WNT = "vat_ue_wnt"
_POL_IMPORT = "vat_ue_import"
_POL_DOWOD = "vat_ue_dowod"
_POL_STAWKA = "vat_ue_stawka_krajowa"
_POL_POZYCJE = "vat_ue_pozycje_wywozu"
_POL_ODLICZENIE = "vat_ue_odliczenie_nabycia"
_POL_KOREKTA_NABYCIA = "vat_ue_korekta_nabycia"
_POL_WYCOFANIE_NABYCIA = "vat_ue_wycofanie_nabycia"
_POL_WYCOFANIE_DOWODU = "vat_ue_wycofanie_dowodu"
_POL_USUN_NABYCIE = "vat_ue_usun_nabycie"
_POL_OPIS_NABYCIA = "vat_ue_opis_nabycia"
_POL_OPIS_DOWODU = "vat_ue_opis_dowodu"
_POL_ODNOTUJ_CALL_OFF = "vat_ue_odnotuj_call_off"
_POL_LISTA_CALL_OFF = "vat_ue_lista_call_off"

RODZAJE = ("VAT-UE", "VAT-UEK")
_KOLUMNY_WPISOW = ("Rodzaj", "SHA-256", "Złożono")
_INDEKS_RODZAJ, _INDEKS_SHA, _INDEKS_ZLOZONO = range(3)


#: Dymek pola daty zapłaty: od niej zależy okres odliczenia przy metodzie kasowej (art. 86 ust. 10e).
_DYMEK_ZAPLATY = (
    "Przy metodzie kasowej VAT program odlicza, gdy zapłata jest w kwartale obowiązku albo wcześniej "
    "(art. 86 ust. 10e). Podaj dzień, w którym zapłacono całość; zapłatę w częściach rozlicz poza programem. "
    "Puste pole to brak daty zapłaty."
)


def _ustaw_pole_zaplaty(formularz: _Formularz) -> None:
    """Podpowiedź i dymek nieobowiązkowej daty zapłaty w formularzu, który ją ma."""
    pole = formularz.pola["data_zaplaty"]
    pole.setPlaceholderText("RRRR-MM-DD")
    pole.setToolTip(_DYMEK_ZAPLATY)


def _odliczenia(dzis: date) -> tuple[tuple[str, str | None], ...]:
    """Wybór prawa do odliczenia: etykieta w oknie i wartość dla `uslugi.towary_ue`. Pusty wybór to odmowa zapisu.
    Udział pojazdu mieszanego z rejestru na dzień."""
    udzial = rejestr_regul.procent_tekst(rejestr_regul.VAT_UDZIAL_POJAZDU_MIESZANEGO, dzis)
    return (
        ("wybierz prawo", None),
        ("pełne", "pelne"),
        (f"pojazd {udzial} % (art. 86a)", "pojazd-50"),
        ("proporcja z art. 90", "proporcja-art90"),
        ("brak prawa (art. 88)", "brak"),
    )


@dataclass
class _Formularz:
    """Formularz wierszy: pole tekstowe na każdą pozycję oraz wybory stawki i rodzaju dowodu."""

    widget: QWidget
    uklad: QFormLayout
    pola: dict[str, QLineEdit]
    stawka: QComboBox
    rodzaj: QComboBox
    odliczenie: QComboBox
    srodek: QComboBox
    #: Przy korekcie nabycia: czy przyczyna istniała od wystawienia (okres korekty zależy od tego).
    #: Pole powstaje w każdym formularzu; czyta je tylko korekta.
    przyczyna: QComboBox
    #: Potwierdzenie korekty JPK dla okresu, który ma złożony JPK (wpis z niego odmawia bez tego).
    potwierdzenie: QCheckBox
    #: Proporcja szacunkowa (art. 90 ust. 8), tylko przy formularzu z prawem do odliczenia.
    proporcja_szacunkowa: QLineEdit | None = None

    def tekst_proporcji(self) -> str | None:
        """Wpisana proporcja szacunkowa; `None`, gdy pole jest puste albo formularz go nie ma."""
        if self.proporcja_szacunkowa is None:
            return None
        return self.proporcja_szacunkowa.text().strip() or None


def _formularz(
    pola: tuple[tuple[str, str], ...],
    *,
    stawka: bool = False,
    rodzaj: bool = False,
    odliczenie: bool = False,
    srodek: bool = False,
    przyczyna: bool = False,
    potwierdzenie_jpk: bool = False,
) -> _Formularz:
    """Wiersze formularza; wybór stawki albo rodzaju dowodu dokładany tylko, gdy formularz go potrzebuje."""
    widget = QWidget()
    uklad = QFormLayout(widget)
    edycje: dict[str, QLineEdit] = {}
    for etykieta, nazwa in pola:
        edycja = QLineEdit()
        uklad.addRow(QLabel(etykieta), edycja)
        edycje[nazwa] = edycja
    wybor_stawki = QComboBox()
    dzis = date.today()
    # Pusty wybór na początku: stawki towaru nie zgaduje program, a pustą odrzuca usługa.
    wybor_stawki.addItems(
        [
            "",
            rejestr_regul.procent_tekst(rejestr_regul.VAT_STAWKA_PODSTAWOWA, dzis),
            rejestr_regul.procent_tekst(rejestr_regul.VAT_STAWKA_OBNIZONA_8, dzis),
            rejestr_regul.procent_tekst(rejestr_regul.VAT_STAWKA_OBNIZONA_5, dzis),
        ]
    )
    wybor_rodzaju = QComboBox()
    wybor_rodzaju.addItems(["WDT", "EKS"])
    wybor_odliczenia = QComboBox()
    for etykieta, wartosc in _odliczenia(dzis):
        wybor_odliczenia.addItem(etykieta, wartosc)
    if stawka:
        uklad.addRow(QLabel("Stawka VAT (%)"), wybor_stawki)
    if rodzaj:
        uklad.addRow(QLabel("Rodzaj dowodu"), wybor_rodzaju)
    edycja_proporcji: QLineEdit | None = None
    if odliczenie:
        uklad.addRow(QLabel("Prawo do odliczenia VAT"), wybor_odliczenia)
        # Gdy program nie zna proporcji z art. 90, podatnik podaje szacunkową (art. 90 ust. 8). Puste to brak.
        edycja_proporcji = QLineEdit()
        edycja_proporcji.setPlaceholderText("np. 0,6, gdy program nie zna proporcji z art. 90")
        uklad.addRow(QLabel("Proporcja szacunkowa (art. 90 ust. 8), ułamek"), edycja_proporcji)
    # Bez domyślnego wyboru: środek trwały decyduje, czy nabycie idzie do K_40/K_41, czy do K_42/K_43.
    wybor_srodka = QComboBox()
    wybor_srodka.addItem("wybierz", None)
    wybor_srodka.addItem("tak: K_40/K_41", "tak")
    wybor_srodka.addItem("nie: K_42/K_43", "nie")
    if srodek:
        uklad.addRow(QLabel("Środek trwały"), wybor_srodka)
    # Przy korekcie nabycia odpowiedź decyduje o okresie, więc bez domyślnego wyboru.
    wybor_przyczyny = QComboBox()
    wybor_przyczyny.addItem("wybierz", None)
    wybor_przyczyny.addItem("tak: przyczyna istniała od wystawienia nabycia (okres nabycia)", "tak")
    wybor_przyczyny.addItem("nie: przyczyna powstała później (podaj jej datę)", "nie")
    if przyczyna:
        uklad.addRow(QLabel("Przyczyna obniżenia od wystawienia"), wybor_przyczyny)
    # Wpis do okresu ze złożonym JPK przechodzi tylko po tym potwierdzeniu (odmowa z kodem bez niego).
    potwierdzenie = PoleWyboruZawijane("Za okres złożono JPK: potwierdzam korektę ewidencji poza programem (art. 109 ust. 3e)")
    if potwierdzenie_jpk:
        uklad.addRow(potwierdzenie)
    return _Formularz(
        potwierdzenie=potwierdzenie,
        przyczyna=wybor_przyczyny,
        srodek=wybor_srodka,
        widget=widget,
        uklad=uklad,
        pola=edycje,
        stawka=wybor_stawki,
        rodzaj=wybor_rodzaju,
        odliczenie=wybor_odliczenia,
        proporcja_szacunkowa=edycja_proporcji,
    )


def _kontener(uklad: QHBoxLayout) -> QWidget:
    """Pasek poziomy jako widget, bo karta przyjmuje widgety, nie układy."""
    kontener = QWidget()
    kontener.setLayout(uklad)
    return kontener


class EkranVatUe(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)

        self._naglowek = naglowek_ekranu("VAT-UE")

        # --- okres i stan ---
        self._okres = QLineEdit()
        self._okres.setPlaceholderText("RRRR-MM")
        self._przycisk_stan = QPushButton("Pokaż stan")
        self._przycisk_stan.clicked.connect(self.pokaz_stan)
        pasek = QHBoxLayout()
        pasek.addWidget(QLabel("Miesiąc"))
        pasek.addWidget(self._okres)
        pasek.addWidget(self._przycisk_stan)
        pasek.addStretch()

        self._tabela = QTableWidget(0, len(_KOLUMNY_WPISOW))
        self._tabela.setHorizontalHeaderLabels(_KOLUMNY_WPISOW)
        self._tabela.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tabela.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._tabela.verticalHeader().setVisible(False)
        zastosuj_wyglad_tabeli(self._tabela)
        # Po `zastosuj_wyglad_tabeli`, bo ten ustawia tryb WSZYSTKICH sekcji na Interactive.
        self._tabela.horizontalHeader().setSectionResizeMode(_INDEKS_SHA, QHeaderView.ResizeMode.ResizeToContents)
        self._karta_stan = Karta("Informacje za wybrany miesiąc")
        self._karta_stan.dodaj(_kontener(pasek))
        self._karta_stan.dodaj(self._tabela, 1)

        # --- generowanie ---
        self._rodzaj = QComboBox()
        self._rodzaj.addItems(list(RODZAJE))
        self._przycisk_generuj = QPushButton("Wygeneruj i sprawdź XSD")
        self._przycisk_generuj.clicked.connect(self.generuj)
        pasek_generuj = QHBoxLayout()
        pasek_generuj.addWidget(QLabel("Rodzaj"))
        pasek_generuj.addWidget(self._rodzaj)
        pasek_generuj.addWidget(self._przycisk_generuj)
        pasek_generuj.addStretch()
        self._karta_generuj = Karta("Generowanie pliku")
        self._karta_generuj.dodaj(napis_zawijany(
            "Plik XML powstaje po walidacji XSD. Program niczego nie wysyła: "
            "składa się go w e-formularzu MF albo w e-Urzędzie Skarbowym."
        ))
        self._karta_generuj.dodaj(_kontener(pasek_generuj))

        # --- odnotowanie złożenia ---
        self._sha = QLineEdit()
        self._sha.setObjectName("vat_ue_sha")
        self._sha.setPlaceholderText("SHA-256 z wydruku")
        self._sha.setToolTip("SHA-256 z wydruku kontrolnego.")
        self._zlozono = QLineEdit()
        self._zlozono.setPlaceholderText("RRRR-MM-DD")
        self._identyfikator = QLineEdit()
        self._identyfikator.setObjectName("vat_ue_identyfikator")
        self._identyfikator.setPlaceholderText("numer z UPO")
        self._identyfikator.setToolTip("Identyfikator z UPO po złożeniu. Pole nieobowiązkowe.")
        self._przycisk_odnotuj = QPushButton("Odnotuj złożenie")
        self._przycisk_odnotuj.clicked.connect(self.odnotuj)
        pasek_odnotuj = QHBoxLayout()
        for etykieta, pole in (("SHA-256", self._sha), ("Złożono", self._zlozono), ("Id", self._identyfikator)):
            pasek_odnotuj.addWidget(QLabel(etykieta))
            pasek_odnotuj.addWidget(pole)
        pasek_odnotuj.addWidget(self._przycisk_odnotuj)
        self._przycisk_call_off = QPushButton("Odnotuj korektę call-off")
        self._przycisk_call_off.clicked.connect(self.odnotuj_call_off)
        pasek_call_off = QHBoxLayout()
        pasek_call_off.addWidget(self._przycisk_call_off)
        self._karta_odnotuj = Karta("Odnotowanie złożenia")
        self._karta_odnotuj.dodaj(_kontener(pasek_odnotuj))
        self._karta_odnotuj.dodaj(_kontener(pasek_call_off))

        # --- nabycia i dowody (rejestr VAT, VAT-UE grupa 2) ---
        self._wnt = _formularz(
            (
                ("Numer faktury dostawcy", "dowod"),
                ("Nazwa dostawcy", "dostawca"),
                ("Kraj dostawcy (ISO)", "kraj"),
                ("Numer VAT UE dostawcy", "nr_vat"),
                ("Data dostawy (RRRR-MM-DD)", "data_dostawy"),
                ("Data wystawienia (RRRR-MM-DD)", "data_wystawienia"),
                ("Waluta faktury (ISO)", "waluta"),
                ("Netto w walucie faktury", "kwota"),
                ("Kurs NBP (poza PLN)", "kurs"),
                ("Numer tabeli NBP", "tabela"),
                ("Data zapłaty całości (metoda kasowa)", "data_zaplaty"),
            ),
            stawka=True,
            odliczenie=True,
            srodek=True,
            potwierdzenie_jpk=True,
        )
        _ustaw_pole_zaplaty(self._wnt)
        self._przycisk_wnt = QPushButton("Zapisz WNT")
        self._przycisk_wnt.clicked.connect(self.zapisz_wnt)
        self._wnt.uklad.addRow(self._przycisk_wnt)
        self._karta_wnt = Karta("Nabycie WNT z UE")
        self._karta_wnt.dodaj(self._wnt.widget)

        self._import = _formularz(
            (
                ("Numer zgłoszenia celnego", "dowod"),
                ("Nazwa dostawcy spoza UE", "dostawca"),
                ("Data dopuszczenia (RRRR-MM-DD)", "data_dopuszczenia"),
                ("Podstawa w złotych z dokumentu celnego", "kwota"),
                ("Data zapłaty całości (metoda kasowa)", "data_zaplaty"),
            ),
            stawka=True,
            odliczenie=True,
            srodek=True,
            potwierdzenie_jpk=True,
        )
        _ustaw_pole_zaplaty(self._import)
        self._przycisk_import = QPushButton("Zapisz import")
        self._przycisk_import.clicked.connect(self.zapisz_import)
        self._import.uklad.addRow(self._przycisk_import)
        self._karta_import = Karta("Import towarów (art. 33a)")
        self._karta_import.dodaj(self._import.widget)

        self._dowod = _formularz(
            (
                ("Id faktury sprzedaży", "faktura"),
                ("Data otrzymania dowodu (RRRR-MM-DD)", "data_otrzymania"),
                ("Dokument (CMR, MRN)", "dokument"),
            ),
            rodzaj=True,
        )
        self._przycisk_dowod = QPushButton("Zapisz dowód")
        self._przycisk_dowod.clicked.connect(self.zapisz_dowod)
        self._dowod.uklad.addRow(self._przycisk_dowod)
        self._karta_dowod = Karta("Dowód wywozu (stawka 0 %)")
        self._karta_dowod.dodaj(self._dowod.widget)

        self._stawka_krajowa = _formularz(
            (
                ("Id faktury sprzedaży", "faktura"),
                ("Stawki pozycji (ID=stawka, np. 12=23 13=5)", "stawki_pozycji"),
            ),
            stawka=True,
        )
        # Pusty wybór odmawia zapisu w `nabycie.zapisz_stawke_krajowa`: program nie zgaduje, czy cena jest netto.
        self._cena_stawki = QComboBox()
        self._cena_stawki.addItems(["", "netto", "brutto"])
        self._stawka_krajowa.uklad.addRow("Cena pozycji", self._cena_stawki)
        self._przycisk_stawka = QPushButton("Zapisz stawkę")
        self._przycisk_stawka.clicked.connect(self.zapisz_stawke_krajowa)
        self._stawka_krajowa.uklad.addRow(self._przycisk_stawka)
        self._przycisk_pozycje = QPushButton("Pokaż pozycje faktury")
        self._przycisk_pozycje.clicked.connect(self.pokaz_pozycje_wywozu)
        self._stawka_krajowa.uklad.addRow(self._przycisk_pozycje)
        self._karta_stawka = Karta("Stawka krajowa (dostawa bez dowodu w terminie)")
        self._karta_stawka.dodaj(self._stawka_krajowa.widget)

        self._odliczenie_nabycia = _formularz(
            (("Id nabycia z komunikatu odmowy JPK", "nabycie"), ("Data zapłaty całości (metoda kasowa)", "data_zaplaty")),
            odliczenie=True,
            srodek=True,
        )
        _ustaw_pole_zaplaty(self._odliczenie_nabycia)
        self._przycisk_odliczenie = QPushButton("Zapisz prawo do odliczenia")
        self._przycisk_odliczenie.clicked.connect(self.ustaw_odliczenie)
        self._odliczenie_nabycia.uklad.addRow(self._przycisk_odliczenie)
        self._karta_odliczenie = Karta("Prawo do odliczenia nabycia zapisanego bez niego")
        self._karta_odliczenie.dodaj(self._odliczenie_nabycia.widget)

        self._korekta_nabycia = _formularz(
            (
                ("Id nabycia pierwotnego", "nabycie"),
                ("Numer noty korygującej", "dowod"),
                ("Data noty (RRRR-MM-DD)", "data"),
                ("Kwota zmniejszenia netto w walucie", "kwota"),
                ("Data przyczyny (RRRR-MM-DD, przy „nie”)", "data_przyczyny"),
            ),
            przyczyna=True,
            potwierdzenie_jpk=True,
        )
        self._przycisk_korekta = QPushButton("Zapisz korektę nabycia")
        self._przycisk_korekta.clicked.connect(self.zapisz_korekte_nabycia)
        self._korekta_nabycia.uklad.addRow(self._przycisk_korekta)
        self._karta_korekta = Karta("Korekta nabycia z UE (zmniejszenie podstawy w okresie przyczyny)")
        self._karta_korekta.dodaj(self._korekta_nabycia.widget)

        self._wycofanie_nabycia = _formularz((
            ("Id nabycia z komunikatu", "nabycie"),
            ("Uzasadnienie (dlaczego wpis był błędny)", "uzasadnienie"),
        ))
        self._przycisk_wycofanie_nabycia = QPushButton("Wycofaj nabycie")
        self._przycisk_wycofanie_nabycia.clicked.connect(self.wycofaj_nabycie)
        self._wycofanie_nabycia.uklad.addRow(self._przycisk_wycofanie_nabycia)
        self._wycofanie_dowodu = _formularz((
            ("Id faktury sprzedaży", "faktura"),
            ("Uzasadnienie (dlaczego dowód był błędny)", "uzasadnienie"),
        ))
        self._przycisk_wycofanie_dowodu = QPushButton("Wycofaj dowód")
        self._przycisk_wycofanie_dowodu.clicked.connect(self.wycofaj_dowod)
        self._wycofanie_dowodu.uklad.addRow(self._przycisk_wycofanie_dowodu)
        self._karta_wycofanie = Karta("Wycofanie wpisu z błędem (zostaje ślad w dzienniku)")
        self._karta_wycofanie.dodaj(self._wycofanie_nabycia.widget)
        self._karta_wycofanie.dodaj(self._wycofanie_dowodu.widget)
        # Usunięcie nabycia zapisanego z numerem spoza XSD (C083#5): odmowa, gdy za okres złożono VAT-UE albo JPK.
        self._usun_nabycie = _formularz((("Id nabycia z komunikatu odmowy VAT-UE", "nabycie"),))
        self._przycisk_usun_nabycie = QPushButton("Usuń nabycie")
        self._przycisk_usun_nabycie.clicked.connect(self.usun_nabycie)
        self._usun_nabycie.uklad.addRow(self._przycisk_usun_nabycie)
        self._karta_usun_nabycie = Karta("Usuń nabycie z UE (okres bez złożonego VAT-UE i JPK)")
        self._karta_usun_nabycie.dodaj(self._usun_nabycie.widget)

        # --- wynik ---
        self._wynik = QPlainTextEdit()
        self._wynik.setReadOnly(True)
        self._wynik.setPlaceholderText("Tu pojawi się wydruk kontrolny albo komunikat o odmowie.")
        self._karta_wynik = Karta("Wynik")
        self._karta_wynik.dodaj(self._wynik, 1)

        # Dziesięć kart nie mieści się na ekranie: bez przewijania ekran wymuszałby wysokość całego okna.
        uklad_zewnetrzny = QVBoxLayout(self)
        uklad_zewnetrzny.setContentsMargins(0, 0, 0, 0)
        przewijanie = QScrollArea()
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)
        przewijanie.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)
        wnetrze = QWidget()
        przewijanie.setWidget(wnetrze)
        uklad_zewnetrzny.addWidget(przewijanie)

        uklad = QVBoxLayout(wnetrze)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._karta_stan, 1)
        uklad.addWidget(self._karta_generuj)
        uklad.addWidget(self._karta_odnotuj)
        uklad.addWidget(self._karta_wnt)
        uklad.addWidget(self._karta_import)
        uklad.addWidget(self._karta_dowod)
        uklad.addWidget(self._karta_stawka)
        uklad.addWidget(self._karta_odliczenie)
        uklad.addWidget(self._karta_korekta)
        uklad.addWidget(self._karta_wycofanie)
        uklad.addWidget(self._karta_usun_nabycie)
        uklad.addWidget(self._karta_wynik, 1)

        self._zajetosc = NakladkaZajetosci(self)
        # Id i uzasadnienie zapamiętane przed pytaniem: kasuje się dokładnie ten rekord, który opisano.
        self._oczekujace_id: int | None = None
        self._oczekujace_uzasadnienie = ""

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for pol in (
            _POL_STAN,
            _POL_GENERUJ,
            _POL_ODNOTUJ,
            _POL_ODNOTUJ_CALL_OFF,
            _POL_LISTA_CALL_OFF,
            _POL_WNT,
            _POL_IMPORT,
            _POL_DOWOD,
            _POL_STAWKA,
            _POL_POZYCJE,
            _POL_ODLICZENIE,
            _POL_KOREKTA_NABYCIA,
            _POL_WYCOFANIE_NABYCIA,
            _POL_WYCOFANIE_DOWODU,
            _POL_USUN_NABYCIE,
            _POL_OPIS_NABYCIA,
            _POL_OPIS_DOWODU,
        ):
            router.zarejestruj(pol, self._blad)

    # --- zlecenia ---

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka programu wchodzi do pola okresu. Nic nie czyta: odczyt zleca `odswiez`.

        Zmieniony miesiąc zrzuca wynik poprzedniego: wydruk, tabelę wpisów i pola odnotowania. Bez tego
        pod nowym miesiącem zostaje wydruk i SHA starego."""
        if okres != self._okres.text().strip():
            self._wynik.setPlainText("")
            self._tabela.setRowCount(0)
            self._sha.setText("")
            self._zlozono.setText("")
            self._identyfikator.setText("")
        self._okres.setText(okres)

    def odswiez(self) -> None:
        if self._okres.text().strip():
            self.pokaz_stan()

    def pokaz_stan(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_STAN, polecenia.pobierz_informacje_vat_ue, self._okres.text().strip())

    def generuj(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_GENERUJ,
            polecenia.zapisz_vat_ue,
            self._okres.text().strip(),
            self._rodzaj.currentText(),
            opis="Generowanie VAT-UE",
        )

    def odnotuj(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ODNOTUJ,
            polecenia.odnotuj_zlozenie_vat_ue,
            self._okres.text().strip(),
            self._sha.text().strip(),
            self._zlozono.text().strip(),
            identyfikator=self._identyfikator.text().strip() or None,
            opis="Odnotowanie złożenia",
        )

    def odnotuj_call_off(self) -> None:
        # Najpierw lista pozycji z rejestru, którą widać w pytaniu; dopiero po Tak idzie odnotowanie z jej kodem.
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_LISTA_CALL_OFF,
            polecenia.pobierz_lista_call_off_vat_ue,
            self._okres.text().strip(),
        )

    def _potwierdz_call_off(self, lista: ListaCallOff) -> None:
        if not lista.pozycje:
            self._ustaw_zajety(False)
            self._wynik.setPlainText(
                f"Pozycje call-off za {lista.okres} są zgodne ze złożoną informacją: nie ma czego odnotowywać."
            )
            return
        odpowiedz = QMessageBox.question(
            self,
            "Potwierdzenie",
            f"Czy korekta pozycji call-off za {lista.okres} została złożona poza programem?\n\n"
            + "\n".join(f"- {opis}" for opis in lista.opisy()),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            self._ustaw_zajety(False)
            self._wynik.setPlainText("Nic nie zmieniono.")
            return
        self._ustaw_zajety(True)
        # Potwierdzenie z dialogu i kod listy idą w tym samym wywołaniu: serwer odmówi, gdy rejestr zmienił się od listy.
        self._kontekst.wyslij(
            self._watek,
            _POL_ODNOTUJ_CALL_OFF,
            potwierdzone_w_dialogu(self._watek, polecenia.odnotuj_korekte_call_off_vat_ue),
            lista.okres,
            kod=lista.kod,
            opis="Odnotowanie korekty call-off",
        )

    def zapisz_wnt(self) -> None:
        f = self._wnt.pola
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WNT,
            polecenia.zapisz_wnt_ue,
            f["dowod"].text().strip(),
            f["dostawca"].text().strip(),
            f["kraj"].text().strip(),
            f["nr_vat"].text().strip(),
            f["data_dostawy"].text().strip(),
            f["data_wystawienia"].text().strip(),
            f["waluta"].text().strip(),
            f["kwota"].text().strip(),
            self._wnt.stawka.currentText(),
            f["kurs"].text().strip() or None,
            f["tabela"].text().strip() or None,
            self._wnt.odliczenie.currentData(),
            proporcja_szacunkowa=self._wnt.tekst_proporcji(),
            srodek_trwaly=self._wnt.srodek.currentData(),
            potwierdzono_korekte_jpk=self._wnt.potwierdzenie.isChecked(),
            data_zaplaty=f["data_zaplaty"].text().strip() or None,
            opis="Nabycie WNT",
        )

    def zapisz_import(self) -> None:
        f = self._import.pola
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IMPORT,
            polecenia.zapisz_import_ue,
            f["dowod"].text().strip(),
            f["dostawca"].text().strip(),
            f["data_dopuszczenia"].text().strip(),
            f["kwota"].text().strip(),
            self._import.stawka.currentText(),
            self._import.odliczenie.currentData(),
            proporcja_szacunkowa=self._import.tekst_proporcji(),
            srodek_trwaly=self._import.srodek.currentData(),
            potwierdzono_korekte_jpk=self._import.potwierdzenie.isChecked(),
            data_zaplaty=f["data_zaplaty"].text().strip() or None,
            opis="Import towarów",
        )

    def zapisz_dowod(self) -> None:
        f = self._dowod.pola
        tekst = f["faktura"].text().strip()
        if not tekst.isdigit():
            self._wynik.setPlainText("Podaj numer id faktury sprzedaży (liczbę) przed zapisem dowodu wywozu.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DOWOD,
            polecenia.zapisz_dowod_wdt_ue,
            int(tekst),
            self._dowod.rodzaj.currentText(),
            f["data_otrzymania"].text().strip(),
            f["dokument"].text().strip(),
            opis="Dowód wywozu",
        )

    def zapisz_stawke_krajowa(self) -> None:
        tekst = self._stawka_krajowa.pola["faktura"].text().strip()
        if not tekst.isdigit():
            self._wynik.setPlainText("Podaj numer id faktury sprzedaży (liczbę) przed zapisem stawki krajowej.")
            return
        # Pole pozycji ma pierwszeństwo; puste pole znaczy skrót: jedna stawka z listy dla całej faktury.
        stawki_pozycji = self._stawka_krajowa.pola["stawki_pozycji"].text().strip()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_STAWKA,
            polecenia.zapisz_stawke_krajowa_ue,
            int(tekst),
            None if stawki_pozycji else self._stawka_krajowa.stawka.currentText(),
            stawki_pozycji=stawki_pozycji or None,
            cena=self._cena_stawki.currentText() or None,
            opis="Stawka krajowa",
        )

    def pokaz_pozycje_wywozu(self) -> None:
        tekst = self._stawka_krajowa.pola["faktura"].text().strip()
        if not tekst.isdigit():
            self._wynik.setPlainText("Podaj numer id faktury sprzedaży (liczbę), żeby pokazać jej pozycje.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POZYCJE,
            polecenia.pozycje_wywozu_ue,
            int(tekst),
            opis="Pozycje faktury",
        )

    # --- wyniki ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if id_polecenia == _POL_STAN:
            self._pokaz_stan(cast(tuple[WpisInformacji, ...], wynik))
        elif id_polecenia == _POL_GENERUJ:
            self._wynik.setPlainText(polecenia.wydruk_kontrolny_vat_ue(cast(WynikInformacji, wynik)))
            self._odswiez_stan()
        elif id_polecenia == _POL_ODNOTUJ:
            self._wynik.setPlainText(f"Odnotowano złożenie (wpis {wynik}).")
            self._odswiez_stan()
        elif id_polecenia == _POL_LISTA_CALL_OFF:
            self._potwierdz_call_off(cast(ListaCallOff, wynik))
        elif id_polecenia == _POL_ODNOTUJ_CALL_OFF:
            opisy = cast(tuple[str, ...], wynik)
            self._wynik.setPlainText("\n".join([f"Odnotowano korektę call-off. Zmienione pozycje: {len(opisy)}.", *opisy]))
            self._odswiez_stan()
        elif id_polecenia == _POL_WNT:
            w = cast(WynikNabycia, wynik)
            self._wnt.potwierdzenie.setChecked(False)
            self._wnt.pola["data_zaplaty"].clear()
            self._wynik.setPlainText(
                f"WNT zapisany w okresie {w.okres}: podstawa {w.netto_pln} zł, VAT {w.podatek_pln} zł, "
                f"{w.opis_odliczenia}. Id nabycia: {w.id}.{w.uwaga_jpk}"
            )
        elif id_polecenia == _POL_IMPORT:
            w = cast(WynikNabycia, wynik)
            self._import.potwierdzenie.setChecked(False)
            self._import.pola["data_zaplaty"].clear()
            self._wynik.setPlainText(
                f"Import zapisany w okresie {w.okres}: podstawa {w.netto_pln} zł, VAT {w.podatek_pln} zł, "
                f"{w.opis_odliczenia}. Id nabycia: {w.id}.{w.uwaga_jpk}"
            )
        elif id_polecenia == _POL_DOWOD:
            self._wynik.setPlainText(f"Dowód wywozu zapisany (id {wynik}).")
        elif id_polecenia == _POL_STAWKA:
            self._wynik.setPlainText("Stawka krajowa zapisana.")
        elif id_polecenia == _POL_POZYCJE:
            self._wynik.setPlainText(cast(str, wynik))
        elif id_polecenia == _POL_ODLICZENIE:
            self._odliczenie_nabycia.pola["data_zaplaty"].clear()
            self._wynik.setPlainText(f"Prawo do odliczenia zapisane.{cast(str, wynik)}")
        elif id_polecenia == _POL_KOREKTA_NABYCIA:
            w = cast(WynikNabycia, wynik)
            self._korekta_nabycia.potwierdzenie.setChecked(False)
            self._wynik.setPlainText(
                f"Korekta zapisana w okresie {w.okres}: netto {w.netto_pln} zł, VAT {w.podatek_pln} zł, "
                f"{w.opis_odliczenia}.{w.uwaga_jpk}"
            )
        elif id_polecenia in (_POL_WYCOFANIE_NABYCIA, _POL_WYCOFANIE_DOWODU):
            self._wynik.setPlainText(cast(str, wynik))
        elif id_polecenia == _POL_USUN_NABYCIE:
            self._wynik.setPlainText(f"Nabycie usunięte z okresu {wynik}. Wygeneruj VAT-UE za ten okres ponownie.")
        elif id_polecenia == _POL_OPIS_NABYCIA:
            self._potwierdz(
                f"Usunąć nabycie id={self._oczekujace_id}? Zapis idzie do dziennika, a VAT-UE za okres trzeba "
                f"wygenerować ponownie: {cast(str, wynik)}.",
                _POL_USUN_NABYCIE,
            )
        elif id_polecenia == _POL_OPIS_DOWODU:
            self._potwierdz(
                f"Wycofać dowód wywozu faktury id={self._oczekujace_id}? Dostawa wróci do stanu bez dowodu: "
                f"{cast(str, wynik)}.",
                _POL_WYCOFANIE_DOWODU,
            )

    def ustaw_odliczenie(self) -> None:
        tekst = self._odliczenie_nabycia.pola["nabycie"].text().strip()
        if not tekst.isdigit():
            self._wynik.setPlainText("Podaj id nabycia (liczbę) z komunikatu odmowy przed zapisem prawa do odliczenia.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ODLICZENIE,
            polecenia.ustaw_odliczenie_nabycia_ue,
            int(tekst),
            self._odliczenie_nabycia.odliczenie.currentData(),
            proporcja_szacunkowa=self._odliczenie_nabycia.tekst_proporcji(),
            srodek_trwaly=self._odliczenie_nabycia.srodek.currentData(),
            data_zaplaty=self._odliczenie_nabycia.pola["data_zaplaty"].text().strip() or None,
            opis="Prawo do odliczenia nabycia",
        )

    def wycofaj_nabycie(self) -> None:
        f = self._wycofanie_nabycia.pola
        tekst = f["nabycie"].text().strip()
        if not tekst.isdigit():
            self._wynik.setPlainText("Podaj id nabycia (liczbę) z komunikatu przed wycofaniem wpisu.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WYCOFANIE_NABYCIA,
            polecenia.wycofaj_nabycie_ue,
            int(tekst),
            f["uzasadnienie"].text().strip(),
            opis="Wycofanie nabycia",
        )

    def zapisz_korekte_nabycia(self) -> None:
        f = self._korekta_nabycia.pola
        tekst = f["nabycie"].text().strip()
        if not tekst.isdigit():
            self._wynik.setPlainText("Podaj id nabycia pierwotnego (liczbę) przed zapisem korekty.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KOREKTA_NABYCIA,
            polecenia.zapisz_korekte_nabycia_ue,
            int(tekst),
            f["dowod"].text().strip(),
            f["data"].text().strip(),
            f["kwota"].text().strip(),
            przyczyna_od_wystawienia=self._korekta_nabycia.przyczyna.currentData(),
            data_przyczyny=f["data_przyczyny"].text().strip() or None,
            potwierdzono_korekte_jpk=self._korekta_nabycia.potwierdzenie.isChecked(),
            opis="Korekta nabycia z UE",
        )

    def usun_nabycie(self) -> None:
        tekst = self._usun_nabycie.pola["nabycie"].text().strip()
        if not tekst.isdigit():
            self._wynik.setPlainText("Podaj id nabycia (liczbę), które chcesz usunąć.")
            return
        self._oczekujace_id = int(tekst)
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_OPIS_NABYCIA,
            polecenia.opis_nabycia_do_potwierdzenia_ue,
            self._oczekujace_id,
            opis="Opis nabycia przed usunięciem",
        )

    def wycofaj_dowod(self) -> None:
        f = self._wycofanie_dowodu.pola
        tekst = f["faktura"].text().strip()
        if not tekst.isdigit():
            self._wynik.setPlainText("Podaj id faktury sprzedaży (liczbę) przed wycofaniem dowodu wywozu.")
            return
        self._oczekujace_id = int(tekst)
        self._oczekujace_uzasadnienie = f["uzasadnienie"].text().strip()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_OPIS_DOWODU,
            polecenia.opis_dowodu_do_potwierdzenia_ue,
            self._oczekujace_id,
            opis="Opis dowodu przed wycofaniem",
        )

    def _pokaz_stan(self, wpisy: tuple[WpisInformacji, ...]) -> None:
        self._tabela.setRowCount(len(wpisy))
        for wiersz, w in enumerate(wpisy):
            self._tabela.setItem(wiersz, _INDEKS_RODZAJ, QTableWidgetItem(w.rodzaj))
            self._tabela.setItem(wiersz, _INDEKS_SHA, QTableWidgetItem(w.sha256))
            napis = "odrzucone" if w.odrzucone else ("tak" if w.zlozono else "NIE")
            self._tabela.setItem(wiersz, _INDEKS_ZLOZONO, QTableWidgetItem(napis))
        if not wpisy:
            self._wynik.setPlainText("Za ten miesiąc nie wygenerowano jeszcze informacji VAT-UE ani VAT-UEK.")

    def _odswiez_stan(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_STAN, polecenia.pobierz_informacje_vat_ue, self._okres.text().strip())

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._oczekujace_id = None
        self._ustaw_zajety(False)
        self._wynik.setPlainText(str(wyjatek))
        pokaz_blad_domenowy(self, wyjatek)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._oczekujace_id = None
        self._tabela.setRowCount(0)
        self._wynik.setPlainText("")
        # Data zapłaty należy do jednego podmiotu: po zmianie firmy nie może trafić do jego zapisu.
        for formularz in (self._wnt, self._import, self._odliczenie_nabycia):
            formularz.pola["data_zaplaty"].clear()

    def _potwierdz(self, pytanie: str, id_zapisu: object) -> None:
        odpowiedz = QMessageBox.question(
            self,
            "Potwierdzenie",
            pytanie,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            self._oczekujace_id = None
            self._ustaw_zajety(False)
            self._wynik.setPlainText("Nic nie zmieniono.")
            return
        id_rekordu = self._oczekujace_id
        uzasadnienie = self._oczekujace_uzasadnienie
        self._oczekujace_id = None
        if id_rekordu is None:
            self._ustaw_zajety(False)
            self._wynik.setPlainText("Nic nie zmieniono: wybór zmienił się w trakcie pytania.")
            return
        self._ustaw_zajety(True)
        # Każda droga zleca polecenie z `potwierdzone_w_dialogu` w tym samym wywołaniu `wyslij`, bo tylko
        # wtedy wątek zdalny dostaje potwierdzenie (bez niego odmawia przed połączeniem).
        if id_zapisu == _POL_WYCOFANIE_DOWODU:
            self._kontekst.wyslij(
                self._watek,
                id_zapisu,
                potwierdzone_w_dialogu(self._watek, polecenia.wycofaj_dowod_ue),
                id_rekordu,
                uzasadnienie,
                opis="Wycofanie dowodu wywozu",
            )
            return
        self._kontekst.wyslij(
            self._watek,
            id_zapisu,
            potwierdzone_w_dialogu(self._watek, polecenia.usun_nabycie_ue),
            id_rekordu,
            opis="Usunięcie nabycia z UE",
        )

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_stan.setEnabled(not zajety)
        self._przycisk_generuj.setEnabled(not zajety)
        self._przycisk_odnotuj.setEnabled(not zajety)
        self._przycisk_call_off.setEnabled(not zajety)
        self._przycisk_wnt.setEnabled(not zajety)
        self._przycisk_import.setEnabled(not zajety)
        self._przycisk_dowod.setEnabled(not zajety)
        self._przycisk_stawka.setEnabled(not zajety)
        self._przycisk_pozycje.setEnabled(not zajety)
        self._przycisk_odliczenie.setEnabled(not zajety)
        self._przycisk_korekta.setEnabled(not zajety)
        self._przycisk_usun_nabycie.setEnabled(not zajety)
        # Wycofania wpisu z ostrzeżeniem o korekcie: drugie kliknięcie w trakcie pracy kończyłoby się odmową,
        # która zastąpiłaby ostrzeżenie o korekcie.
        self._przycisk_wycofanie_nabycia.setEnabled(not zajety)
        self._przycisk_wycofanie_dowodu.setEnabled(not zajety)
        if zajety:
            self._zajetosc.pokaz("Przetwarzanie…")
        else:
            self._zajetosc.ukryj()
