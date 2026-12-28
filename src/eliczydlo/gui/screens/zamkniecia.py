"""Ekran „Zamknięcia": zamknięcie miesiąca i zamknięcie
roku — dwie NIEODWRACALNE operacje księgowe w `uslugi.kpir`
(`zamknij_miesiac_i_eksportuj`, `zamknij_rok_i_eksportuj`), dostępne
też z `__main__.py`. Bez tego ekranu funkcja znana tylko z CLI nie
istniałaby dla użytkownika jednoosobowej działalności bez terminala.

Dla spółki z o.o. ekran ma dodatkowo sekcję okresu obrotowego: otwarcie okresu, zamknięcie
z pieczęcią i rozliczenie wyniku na konto 820 albo 801. Sekcja jest widoczna tylko dla ksiąg
handlowych, a przyciski wołają te same funkcje co CLI (`ksiegi okres otworz`, `ksiegi zamknij`,
`ksiegi wynik-rozlicz`).

## Czego ten ekran NIE jest

Nie jest rejestrem zamknięć z manifestem,
hashem per miesiąc, panelem kopii zapasowej i punktu kontrolnego audytu,
ani kreatorem „Rozliczenie miesiąca" (kroki 1-6 mają własne ekrany).
Rejestr wymagałby funkcji i kolumn schematu, których dziś nie ma
(`dane_zamkniec`, `podsumowanie_zamkniecia`, `hash_tresci_miesiaca`,
historia backupów). Ten ekran jest BRAMĄ: lista warunków ze stanem
każdego z osobna, widoczna PRZED kliknięciem, i przycisk, który mutuje
przez adaptery `gui.polecenia.zamknij_miesiac`/`zamknij_rok` — nic więcej.

## Furtka "--mimo-ostrzezen" / "--uzasadnienie"

CLI ma ją (`__main__.py`, `uslugi.rozliczenie.waliduj_gotowosc_miesiaca`).
Okno dostaje ją też, bo blokady OBCHODZALNE (miękkie sygnały typu
„możliwy duplikat dokumentu") nie mają w bazie miejsca na „obejrzałem,
w porządku" — bez furtki taki miesiąc byłby nie do zamknięcia na zawsze
(patrz docstring `waliduj_gotowosc_miesiaca`, rozdział „Furtka"). Furtka
pokazuje się WYŁĄCZNIE wtedy, gdy WSZYSTKIE blokujące problemy są
obchodzalne — ani jednej nieobchodzalnej (`Problem.obchodzalna is
False`) obok. Uzasadnienie jest polem WYMAGANYM
(`ZamknijMimoOstrzezenDialog._sprobuj_zatwierdzic`, wzorem
`dialogi_proby_ksef.ZapiszStanRecznieDialog`) — furtka bez zapisanego
powodu byłaby wyłączoną bramką, nie furtką.

Zamknięcie ROKU furtki nie ma — `uslugi.rozliczenie.waliduj_gotowosc_
roku` pyta wyłącznie o blokady NIEOBCHODZALNE (te już raz obchodzone
zostały rozstrzygnięte przy zamknięciu miesiąca, ślad leży w dzienniku)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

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
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.bez_polaczenia import BannerBezPolaczenia
from eliczydlo.gui.dialogi import OknoPotwierdzenia, PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej
from eliczydlo.gui.polecenia import GotowoscRoku, WierszOkresuObrotowego
from eliczydlo.gui.powloka import (

    STAN_INFORMACJA,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.uklady import PoleWyboruZawijane, napis_zawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.klienci.formularze_remanentu import (
    SpisRemanentu,
    zbierz_spis,
)
from eliczydlo.kpir.model import CiaglaoscRemanentow, PozycjaRemanentu
from eliczydlo.ksiegi.wycena_zobowiazan import Wycena, WynikWyceny
from eliczydlo.ksiegi.zamkniecie import WynikZamknieciaOkresu
from eliczydlo.uslugi.kpir import (

    WynikOtwarciaMiesiaca,
    WynikRemanentu,
    WynikRemanentuKoncowego,
    WynikZamknieciaRokuIEksportu,
)
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.rozliczenie import Problem, StanRozliczenia

_POL_MIESIACE_ROKU = "zamkniecia_miesiace_roku"
_POL_STAN_MIESIACA = "zamkniecia_stan_miesiaca"
_POL_ZAMKNIJ_MIESIAC = "zamkniecia_zamknij_miesiac"
_POL_OTWORZ_MIESIAC = "zamkniecia_otworz_miesiac"
_POL_GOTOWOSC_ROKU = "zamkniecia_gotowosc_roku"
_POL_ZAMKNIJ_ROK = "zamkniecia_zamknij_rok"
_POL_REMANENT_POCZATKOWY = "zamkniecia_remanent_poczatkowy"
_POL_REMANENT_KONCOWY = "zamkniecia_remanent_koncowy"
_POL_OKRESY = "zamkniecia_okresy"
_POL_OTWORZ_OKRES = "zamkniecia_otworz_okres"
_POL_ZAMKNIJ_OKRES = "zamkniecia_zamknij_okres"
_POL_ROZLICZ_WYNIK = "zamkniecia_rozlicz_wynik"
_POL_POPRAW_OKRES = "zamkniecia_popraw_okres"
_POL_USUN_OKRES = "zamkniecia_usun_okres"
_POL_WYCEN_ZOBOWIAZANIA = "zamkniecia_wycen_zobowiazania"
_POL_WYCENY = "zamkniecia_wyceny"
_POL_COFNIJ_WYCENE = "zamkniecia_cofnij_wycene"
#: Odczyty danych ekranu zamknięć (bez zapisu): błąd połączenia przy nich to baner, nie okno błędu.
_ODCZYTY_ZAMKNIEC = frozenset({_POL_GOTOWOSC_ROKU, _POL_OKRESY, _POL_REMANENT_POCZATKOWY, _POL_REMANENT_KONCOWY, _POL_WYCENY})

_NAPIS_BRAK_OKRESU = "— wybierz okres —"
_KONTA_PODZIALU_WYNIKU = (("820 Rozliczenie wyniku finansowego", "820"), ("801 Kapitał zapasowy", "801"))

_KOLUMNY_MIESIAC = ("Krok", "Stan", "Powód blokady")
_KOLUMNY_ROK = ("Warunek", "Stan")


class _PotwierdzZamkniecieMiesiacaDialog(OknoPotwierdzenia):
    """Cienka podklasa
    `dialogi.OknoPotwierdzenia` (czerwony przycisk operacji
    nieodwracalnej), wzorem `zamkniecie_krok7.
    _PotwierdzZamkniecieKroku7Dialog` — nazwa klasy zostaje ta sama, którą
    testy monkeypatchują wprost (`ekran_modul.
    _PotwierdzZamkniecieMiesiacaDialog.exec`), więc `.exec` pozostaje
    podmienialne dokładnie tak samo. Dialog podaje okres i to, że
    cofnięcie nie jest przewidziane — sumy kontrolnej
    NIE pokazuje, bo `hash_tresci_miesiaca` nie istnieje w warstwie
    usług."""

    def __init__(self, okres: str, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            f"Zamknij miesiąc {okres}",
            f"Zamknięcie miesiąca {okres} pieczętuje księgę.",
            (
                "Blokuje dalszą edycję wpisów tego miesiąca. Miesiąc otwiera się z powodem, przyciskiem "
                "„Otwórz miesiąc”, dopóki rok nie jest zamknięty. Bez otwarcia poprawka wymaga storna, nie edycji wpisu."
            ),
            "Zamknij miesiąc",
        )


class _PotwierdzZamkniecieRokuDialog(OknoPotwierdzenia):
    """ten sam powód i ten sam wzorzec co miesiąc wyżej.
    Zamknięcie roku jest nieodwracalne o poziom głębiej: wymaga WSZYSTKICH
    dwunastu miesięcy już zamkniętych, więc cofnięcie oznaczałoby otwarcie
    z powrotem całego roku, czego program w ogóle nie umie."""

    def __init__(self, rok: int, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            f"Zamknij rok {rok}",
            f"Zamknięcie roku {rok} jest NIEODWRACALNE.",
            (
                "Pieczętuje dochód roczny i oba remanenty. Program nie ma "
                "funkcji cofającej zamknięcie roku ani otwierającej z "
                "powrotem żaden z jego miesięcy."
            ),
            "Zamknij rok",
        )


class _PotwierdzZamkniecieOkresuDialog(OknoPotwierdzenia):
    """Potwierdzenie zamknięcia okresu obrotowego spółki: wynik idzie na konto 860, okres dostaje
    pieczęć i przestaje przyjmować dekrety. Pieczęć pokazuje komunikat po odpowiedzi usługi,
    bo powstaje dopiero w wyniku zamknięcia.

    Wynik zapisuje się w `accept`, bo `exec` usuwa okno (`WA_DeleteOnClose`) i nie wolno po nim czytać pól."""

    def __init__(self, etykieta_okresu: str, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            "Zamknij okres obrotowy",
            f"Zamknięcie okresu {etykieta_okresu} jest NIEODWRACALNE.",
            (
                "Przeksięguje wynik na konto 860, pieczętuje okres i blokuje dalsze "
                "dekrety w tym okresie. Program nie ma funkcji cofającej zamknięcie okresu."
            ),
            "Zamknij okres",
        )
        self._zatwierdzona_data: date | None = None
        self._zatwierdzone_bez_daty = False
        # Bez wartości domyślnej: zgadnięta data zatwierdzenia trafiłaby do pieczęci.
        self._pole_zatwierdzenia = PoleDatyBezWartosciPoczatkowej(self)
        self._pole_bez_zatwierdzenia = QCheckBox(
            "Zamknij bez daty zatwierdzenia (tylko okres przed likwidacją albo upadłością)"
        )
        formularz = QFormLayout()
        opis = QLabel(
            "Podaj dzień zatwierdzenia sprawozdania. Do tego dnia zdarzenia dotyczące roku ujmuje się w jego "
            "księgach (art. 54 ust. 1 ustawy o rachunkowości), a zamknięcia nie da się cofnąć. "
            "Jeżeli przed zatwierdzeniem, a po sporządzeniu sprawozdania, dowiesz się o zdarzeniu mającym na nie "
            "istotny wpływ, ujmie się je w tym roku i nie wraca do zamkniętego okresu; po zatwierdzeniu trafia do roku, "
            "w którym je poznałeś."
        )
        opis.setWordWrap(True)
        formularz.addRow(opis)
        formularz.addRow("Dzień zatwierdzenia sprawozdania:", self._pole_zatwierdzenia)
        zdanie_uchwaly = QLabel(
            "Jeśli w dzienniku nie ma uchwały za ten rok, program zapisze tę datę jako uchwałę zatwierdzającą "
            "sprawozdanie, a od niej liczy 15 dni na złożenie sprawozdania w KRS."
        )
        zdanie_uchwaly.setWordWrap(True)
        formularz.addRow(zdanie_uchwaly)
        formularz.addRow(self._pole_bez_zatwierdzenia)
        zdanie_bez = QLabel(
            "Okres przed likwidacją albo przed ogłoszeniem upadłości można zamknąć bez daty, po tym "
            "zaznaczeniu. Program wtedy nie zapisuje uchwały i nie liczy terminu KRS. Źródła prawa rozchodzą się "
            "co do tego, czy taki okres wymaga zatwierdzenia, i decyduje jednostka."
        )
        zdanie_bez.setWordWrap(True)
        formularz.addRow(zdanie_bez)
        # Miejsce: po bannerze, przed rozpychaczem i przyciskami (indeks 3 w układzie `OknoPotwierdzenia`).
        self.uklad.insertLayout(3, formularz)

    def data_zatwierdzenia(self) -> date | None:
        return self._zatwierdzona_data

    def bez_zatwierdzenia(self) -> bool:
        return self._zatwierdzone_bez_daty

    def accept(self) -> None:
        # Dwa wybory naraz albo żadnego nie wysyłają do usługi: odmowa zostaje w oknie.
        data = self._pole_zatwierdzenia.wartosc()
        bez_daty = self._pole_bez_zatwierdzenia.isChecked()
        if (data is None) == (not bez_daty):
            QMessageBox.warning(
                self,
                "Zamknij okres obrotowy",
                "Podaj dzień zatwierdzenia sprawozdania albo zaznacz zamknięcie bez daty (tylko okres przed "
                "likwidacją albo upadłością), nie oba naraz.",
            )
            return
        self._zatwierdzona_data = data
        self._zatwierdzone_bez_daty = bez_daty
        super().accept()


class ZamknijMimoOstrzezenDialog(QDialog):
    """Furtka na blokady WYŁĄCZNIE obchodzalne (patrz docstring modułu).
    Uzasadnienie jest polem WYMAGANYM — `_sprobuj_zatwierdzic` odmawia
    zamknięcia dialogu przez OK, dopóki pole jest puste, wzorem
    `dialogi_proby_ksef.ZapiszStanRecznieDialog`. Zwraca tekst przez
    `uzasadnienie` po `exec == Accepted`."""

    def __init__(
        self, okres: str, problemy: tuple[Problem, ...], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Zamknij miesiąc {okres} mimo ostrzeżeń")

        ostrzezenie = QLabel(
            "<b>Ten miesiąc ma sygnały, których program tylko PODEJRZEWA, "
            "nie WIE — i nie ma gdzie zapisać „obejrzałem, w porządku”.</b><br>"
            "Zamknięcie mimo ostrzeżeń zapisze w dzienniku, wbrew czemu "
            "poszło. Podaj, co dokładnie sprawdziłeś."
        )
        ostrzezenie.setWordWrap(True)

        lista_problemow = QLabel(
            "<br>".join(f"- {p.opis}" for p in problemy)
        )
        lista_problemow.setWordWrap(True)

        self._pole_uzasadnienie = QPlainTextEdit()
        self._pole_uzasadnienie.setPlaceholderText(
            "Co sprawdziłeś i dlaczego to nie są duplikaty — trafi do "
            "dziennika zdarzeń"
        )
        self._pole_uzasadnienie.setFixedHeight(80)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        self._przyciski.button(QDialogButtonBox.StandardButton.Ok).setText(
            "Zamknij mimo ostrzeżeń"
        )
        self._przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        self._przyciski.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        self._przyciski.button(QDialogButtonBox.StandardButton.Cancel).setFocus()
        self._przyciski.accepted.connect(self._sprobuj_zatwierdzic)
        self._przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(ostrzezenie)
        uklad.addWidget(lista_problemow)
        uklad.addWidget(QLabel("Uzasadnienie (wymagane):"))
        uklad.addWidget(self._pole_uzasadnienie)
        uklad.addWidget(self._przyciski)

    def _sprobuj_zatwierdzic(self) -> None:
        if not self.uzasadnienie():
            QMessageBox.warning(
                self,
                "Brak uzasadnienia",
                "Uzasadnienie jest obowiązkowe — puste pole oznacza odmowę "
                "zamknięcia mimo ostrzeżeń. Bez niego ślad w dzienniku nie "
                "mówi, co sprawdziłeś.",
            )
            return
        self.accept()

    def uzasadnienie(self) -> str:
        return self._pole_uzasadnienie.toPlainText().strip()


#: Reguły spisu z natury (w tym odmowa przy niezgodności z arkuszem) mieszkają
#: w `klienci/formularze_remanentu.py` — wspólne dla okna i strony.


_KOLUMNY_POZYCJI_REMANENTU = (
    "Nazwa",
    "Ilość",
    "J.m.",
    "Cena jednostkowa",
    "Wartość (obliczona)",
    "Wartość z arkusza (opcjonalnie)",
)
(
    _INDEKS_REM_NAZWA,
    _INDEKS_REM_ILOSC,
    _INDEKS_REM_JM,
    _INDEKS_REM_CENA,
    _INDEKS_REM_WARTOSC_OBLICZONA,
    _INDEKS_REM_WARTOSC_ARKUSZA,
) = range(6)


#: Szerokość kolumny „Nazwa” w formularzu remanentu. To pole wpisu, więc ma szerokość także przy pustym wierszu.
_SZEROKOSC_NAZWY_REMANENTU = 240


def _nowa_tabela_pozycji_remanentu() -> QTableWidget:
    """Tabela pozycji spisu, wspólny kształt dla remanentu początkowego
    i końcowego — wzorem `kreator_faktury._tabela_pozycji`/`_dodaj_
    pozycje`/`_zbierz_pozycje` (ten sam problem, już raz rozwiązany w
    tym repo). Kolumna „Wartość (obliczona)” jest tylko podglądem —
    liczy się na bieżąco (`_odswiez_wartosc_obliczona` niżej), nie da
    się jej ręcznie wpisać."""
    tabela = QTableWidget(0, len(_KOLUMNY_POZYCJI_REMANENTU))
    tabela.setHorizontalHeaderLabels(_KOLUMNY_POZYCJI_REMANENTU)
    # `zastosuj_wyglad_tabeli` PRZED trybem per kolumna: ustawia `Interactive`
    # na WSZYSTKICH sekcjach nagłówka naraz (`powloka.zastosuj_wyglad_tabeli`),
    # więc tryb kolumny ustawiony wcześniej zostałby nadpisany. Bez tego
    # wywołania tabela traciłaby elidowanie nagłówka i wysokość wiersza,
    # które dostają wszystkie tabele programu.
    zastosuj_wyglad_tabeli(tabela)
    # `zastosuj_wyglad_tabeli` zakłada tabelę TYLKO DO ODCZYTU (jej własny
    # docstring: „widok tabeli nie ma prawa oferować edycji w miejscu") i
    # gasi `EditTriggers` na WSZYSTKICH — ale TA tabela jest formularzem
    # wpisu pozycji spisu (nazwa/ilość/cena wpisywane ręcznie, patrz
    # `_dodaj_wiersz_pozycji_remanentu`), nie widokiem. Bez przywrócenia
    # triggerów użytkownik straciłby możliwość kliknięcia w komórkę i
    # wpisania wartości — testy by tego NIE złapały (wypełniają komórki
    # programowo, `item.setText`, z pominięciem trybu edycji), więc
    # przywracamy jawnie domyślne zachowanie Qt.
    tabela.setEditTriggers(QAbstractItemView.EditTrigger.AllEditTriggers)
    naglowek = tabela.horizontalHeader()
    naglowek.setSectionResizeMode(_INDEKS_REM_NAZWA, QHeaderView.ResizeMode.Interactive)
    naglowek.resizeSection(_INDEKS_REM_NAZWA, _SZEROKOSC_NAZWY_REMANENTU)
    return tabela


def _dodaj_wiersz_pozycji_remanentu(tabela: QTableWidget) -> None:
    wiersz = tabela.rowCount()
    tabela.insertRow(wiersz)
    tabela.setItem(wiersz, _INDEKS_REM_NAZWA, QTableWidgetItem(""))
    tabela.setItem(wiersz, _INDEKS_REM_ILOSC, QTableWidgetItem(""))
    tabela.setItem(wiersz, _INDEKS_REM_JM, QTableWidgetItem("szt."))
    tabela.setItem(wiersz, _INDEKS_REM_CENA, QTableWidgetItem(""))
    item_wartosc = QTableWidgetItem("—")
    item_wartosc.setFlags(item_wartosc.flags() & ~Qt.ItemFlag.ItemIsEditable)
    tabela.setItem(wiersz, _INDEKS_REM_WARTOSC_OBLICZONA, item_wartosc)
    tabela.setItem(wiersz, _INDEKS_REM_WARTOSC_ARKUSZA, QTableWidgetItem(""))


def _usun_zaznaczony_wiersz(tabela: QTableWidget) -> None:
    wiersz = tabela.currentRow()
    if wiersz >= 0:
        tabela.removeRow(wiersz)


def _odswiez_wartosc_obliczona(tabela: QTableWidget, wiersz: int) -> None:
    """Pokazuje `ilość × cena` na bieżąco w kolumnie „Wartość
    (obliczona)”, żeby właściciel widział obie liczby (obliczoną i tę
    przepisaną z arkusza) obok siebie PRZED kliknięciem zapisz, nie
    dopiero po odmowie. Czysty podgląd — walidacja przy zapisie
    (`_zbierz_spis_remanentu`) i tak liczy niezależnie."""
    item_wartosc = tabela.item(wiersz, _INDEKS_REM_WARTOSC_OBLICZONA)
    item_ilosc = tabela.item(wiersz, _INDEKS_REM_ILOSC)
    item_cena = tabela.item(wiersz, _INDEKS_REM_CENA)
    if item_wartosc is None or item_ilosc is None or item_cena is None:
        return
    try:
        ilosc = parsuj_kwote(item_ilosc.text())
        cena = parsuj_kwote(item_cena.text())
    except NieprawidloweDaneError:
        item_wartosc.setText("—")
        return
    item_wartosc.setText(f"{formatuj_kwote(ilosc * cena)} zł")


def _zbierz_spis_remanentu(tabela: QTableWidget, *, spis_pusty: bool) -> SpisRemanentu:
    """Czyta wiersze tabeli i oddaje je wraz ze stanem pola „spis pusty” do
    `klienci.formularze_remanentu.zbierz_spis` (parsowanie przez `core.kwoty.parsuj_kwote`,
    sprawdzenie „wartości z arkusza”, odmowa wiersza bez nazwy i pozycji przy zaznaczonym
    pustym spisie). Odmowę (`NieprawidloweDaneError`) pokazuje dialog."""
    wiersze: list[tuple[str, str, str, str, str]] = []
    for wiersz in range(tabela.rowCount()):
        teksty = []
        for kolumna in (
            _INDEKS_REM_NAZWA,
            _INDEKS_REM_ILOSC,
            _INDEKS_REM_JM,
            _INDEKS_REM_CENA,
            _INDEKS_REM_WARTOSC_ARKUSZA,
        ):
            item = tabela.item(wiersz, kolumna)
            assert item is not None
            teksty.append(item.text())
        wiersze.append((teksty[0], teksty[1], teksty[2], teksty[3], teksty[4]))
    return zbierz_spis(wiersze, spis_pusty=spis_pusty)


def _tytul_odmowy_spisu(blad: NieprawidloweDaneError) -> str:
    return {
        "remanent.niezgodnosc_z_arkuszem": "Niezgodność z arkuszem",
        "remanent.brak_pozycji_spisu": "Brak pozycji",
        "remanent.pozycja_bez_nazwy": "Brak nazwy pozycji",
    }.get(blad.kod, "Nieprawidłowa wartość")


class _PotwierdzRemanentDialog(QDialog):
    """Potwierdzenie zapisu remanentu (druga tura) — ten sam
    wzorzec co `_PotwierdzZamkniecieMiesiacaDialog`/`_PotwierdzZamkniecie
    RokuDialog` wyżej: ostrzeżenie widoczne cały czas, przycisk nazwany
    czynnością, domyślny fokus na „Anuluj”. Remanent (początkowy LUB
    końcowy) jest NIEODWRACALNY dokładnie tak samo jak zamknięcie
    miesiąca/roku — `kpir.model`/`kpir.zamkniecie_roku` nie mają
    funkcji cofającej.

    Treść NAZYWA to, co się zapisuje — dla spisu pustego dosłownie
    „SPIS WYKONANY, NIC NIE BYŁO DO WYMIENIENIA”, nie pustą listę czy
    liczbę zero bez kontekstu: właściciel potwierdza TWIERDZENIE o
    świecie (nic nie było na stanie), nie klika przez pusty formularz."""

    def __init__(
        self,
        tytul: str,
        pozycje: list[PozycjaRemanentu],
        wartosc,
        parent: QWidget | None = None,
        *,
        data_spisu: date | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tytul)

        if pozycje:
            slowo = "pozycja" if len(pozycje) == 1 else "pozycje" if len(pozycje) < 5 else "pozycji"
            tresc = f"<b>{len(pozycje)} {slowo}, łączna wartość {formatuj_kwote(wartosc)} zł.</b>"
        else:
            tresc = (
                "<b>SPIS WYKONANY, NIC NIE BYŁO DO WYMIENIENIA</b> "
                f"(wartość {formatuj_kwote(wartosc)} zł)."
            )
        if data_spisu is not None:
            # Data spisu wchodzi do KPiR jako miesiąc pozycji nr 1, więc użytkownik ma ją zobaczyć przed zapisem.
            tresc += f"<br>Data spisu: {data_spisu.strftime('%d.%m.%Y')}."

        ostrzezenie = QLabel(
            f"{tresc}<br>Zapis jest NIEODWRACALNY — program nie ma funkcji "
            "cofającej zapisany remanent."
        )
        ostrzezenie.setWordWrap(True)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zapisz remanent")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setFocus()
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(ostrzezenie)
        uklad.addWidget(przyciski)


class _RemanentPoczatkowyDialog(QDialog):
    """Formularz remanentu początkowego —
    data spisu + POZYCJE spisu z natury, wzorem `kreator_faktury`.
    Trzy stany, te same co domena (`kpir.model.zapisz_pozycje_
    remanentu`) i CLI (`__main__._polecenie_kpir_remanent`) — ekran nie
    wolno mówić mniej niż CLI, tak samo jak CLI nie wolno mówić mniej
    niż domena:

    * pozycje wpisane w tabeli — itemised;
    * checkbox „Spis wykonany — nic nie było do wymienienia” zaznaczony
      — jawna deklaracja pustego spisu (`[]`), NIGDY domyślna: zaczyna
      odznaczony, a zaznaczenie wyłącza tabelę pozycji (`_synchronizuj_
      stan_pozycji`), więc obu stanów naraz nie da się wpisać;
    * żadne z powyższych — odmowa (`_sprobuj_zatwierdzic`) z sentencją
      nazywającą brak, zamiast cichego zapisu pustego formularza.

    Nie proponuje wartości z remanentu końcowego roku poprzedniego —
    jak dawniej: dwa niezależne spisy, właściciel wpisuje własne dane."""

    def __init__(self, rok: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Remanent początkowy {rok}")
        self._pozycje_wynik: list[PozycjaRemanentu] = []
        self._wartosc_wynik = parsuj_kwote("0")

        self._data_spisu = QDateEdit(QDate(rok, 1, 1))
        self._data_spisu.setCalendarPopup(True)
        # Domena przyjmuje datę w roku remanentu albo 31.12 roku poprzedniego (spis na koniec roku
        # poprzedniego, § 20 ust. 2 rozporządzenia o KPiR). Inna data zostałaby odrzucona przez domenę,
        # więc pole jej nie przyjmuje (zakres dat, a nie komunikat po kliknięciu).
        self._data_spisu.setDateRange(QDate(rok - 1, 12, 31), QDate(rok, 12, 31))

        formularz = QFormLayout()
        formularz.addRow("Data spisu:", self._data_spisu)

        self._tabela_pozycji = _nowa_tabela_pozycji_remanentu()
        self._przycisk_dodaj_pozycje = QPushButton("Dodaj pozycję")
        self._przycisk_usun_pozycje = QPushButton("Usuń zaznaczoną pozycję")
        pasek_pozycji = QHBoxLayout()
        pasek_pozycji.addWidget(self._przycisk_dodaj_pozycje)
        pasek_pozycji.addWidget(self._przycisk_usun_pozycje)
        pasek_pozycji.addStretch()

        self._pole_spis_pusty = PoleWyboruZawijane(
            "Spis wykonany — nic nie było do wymienienia"
        )

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zapisz remanent")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.accepted.connect(self._sprobuj_zatwierdzic)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            napis_zawijany(
                "Remanent początkowy staje się pozycją nr 1 księgi tego roku — "
                "nieodwracalną tak samo jak zamknięcie miesiąca. Spis z natury "
                "wymienia towary, nie samą sumę (§ 21 ust. 2 rozporządzenia DU/2025/1299)."
            )
        )
        uklad.addLayout(formularz)
        uklad.addLayout(pasek_pozycji)
        uklad.addWidget(self._tabela_pozycji)
        uklad.addWidget(self._pole_spis_pusty)
        uklad.addWidget(przyciski)

        self._przycisk_dodaj_pozycje.clicked.connect(
            lambda: _dodaj_wiersz_pozycji_remanentu(self._tabela_pozycji)
        )
        self._przycisk_usun_pozycje.clicked.connect(
            lambda: _usun_zaznaczony_wiersz(self._tabela_pozycji)
        )
        self._tabela_pozycji.itemChanged.connect(self._pozycja_zmieniona)
        self._pole_spis_pusty.toggled.connect(self._synchronizuj_stan_pozycji)

        _dodaj_wiersz_pozycji_remanentu(self._tabela_pozycji)  # pierwsza pozycja od razu

    def _pozycja_zmieniona(self, item: QTableWidgetItem) -> None:
        if item.column() in (_INDEKS_REM_ILOSC, _INDEKS_REM_CENA):
            _odswiez_wartosc_obliczona(self._tabela_pozycji, item.row())

    def _synchronizuj_stan_pozycji(self, zaznaczone: bool) -> None:
        """Zaznaczenie „spis pusty” wyłącza tabelę pozycji, ale wiersze w niej zostają:
        odznaczenie ich nie kasuje. Przy zapisie `zbierz_spis` odmawia, gdy któryś wiersz
        jest wpisany, więc oba stany naraz nie przechodzą."""
        self._tabela_pozycji.setEnabled(not zaznaczone)
        self._przycisk_dodaj_pozycje.setEnabled(not zaznaczone)
        self._przycisk_usun_pozycje.setEnabled(not zaznaczone)

    def _sprobuj_zatwierdzic(self) -> None:
        try:
            spis = _zbierz_spis_remanentu(
                self._tabela_pozycji, spis_pusty=self._pole_spis_pusty.isChecked()
            )
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, _tytul_odmowy_spisu(e), str(e))
            return
        self._pozycje_wynik = spis.pozycje
        self._wartosc_wynik = spis.wartosc
        self.accept()

    def data_spisu(self):
        return self._data_spisu.date().toPython()

    def pozycje(self) -> list[PozycjaRemanentu]:
        """Puste `[]` dla „spis pusty” (jawnie, nie `None` — patrz
        `kpir.model.zapisz_pozycje_remanentu`, trzy stany), niepusta
        lista dla spisu z pozycjami. Wołane WYŁĄCZNIE po `exec ==
        Accepted`, więc `_sprobuj_zatwierdzic` już ustawiła wynik."""
        return self._pozycje_wynik

    def wartosc(self):
        """Wartość spisu z `zbierz_spis` (ta sama suma co `kpir.model.wartosc_spisu`,
        liczona raz w adapterze); `parsuj_kwote("0")` dla „spis pusty”."""
        if self._pole_spis_pusty.isChecked():
            return parsuj_kwote("0")
        return self._wartosc_wynik


class _RemanentKoncowyDialog(QDialog):
    """Formularz remanentu końcowego — POZYCJE
    spisu z natury na 31.12, wzorem `_RemanentPoczatkowyDialog` wyżej
    (ten sam trzystanowy wzorzec, patrz jej docstring). Data nie jest
    polem: `kpir.zamkniecie_roku.zapisz_remanent_koncowy` odmawia
    wszystkiego poza 31.12 tego roku, więc pole wyboru daty byłoby
    ozdobą, która w 364 dniach na 365 kończy się błędem po kliknięciu.

    Odmowa (brak pozycji i brak „spis pusty”) dodatkowo nazywa to, czego
    remanentu początkowego nie musi: spisu na 31.12 nie da się sporządzić
    wstecz, więc brak wyboru dziś nie jest czymś do uzupełnienia jutro
    na TĘ samą datę."""

    def __init__(self, rok: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Remanent końcowy {rok}")
        self._pozycje_wynik: list[PozycjaRemanentu] = []
        self._wartosc_wynik = parsuj_kwote("0")

        formularz = QFormLayout()
        formularz.addRow("Data spisu:", QLabel(f"31.12.{rok} (jedyna dopuszczalna)"))

        self._tabela_pozycji = _nowa_tabela_pozycji_remanentu()
        self._przycisk_dodaj_pozycje = QPushButton("Dodaj pozycję")
        self._przycisk_usun_pozycje = QPushButton("Usuń zaznaczoną pozycję")
        pasek_pozycji = QHBoxLayout()
        pasek_pozycji.addWidget(self._przycisk_dodaj_pozycje)
        pasek_pozycji.addWidget(self._przycisk_usun_pozycje)
        pasek_pozycji.addStretch()

        self._pole_spis_pusty = PoleWyboruZawijane(
            "Spis wykonany — nic nie było do wymienienia"
        )

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zapisz remanent")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.accepted.connect(self._sprobuj_zatwierdzic)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            napis_zawijany(
                "Remanent końcowy koryguje dochód roczny (art. 24 ust. 2 "
                "ustawy o PIT) i jest warunkiem zamknięcia roku. Spis z "
                "natury wymienia towary, nie samą sumę (§ 21 ust. 2 "
                "rozporządzenia DU/2025/1299)."
            )
        )
        uklad.addLayout(formularz)
        uklad.addLayout(pasek_pozycji)
        uklad.addWidget(self._tabela_pozycji)
        uklad.addWidget(self._pole_spis_pusty)
        uklad.addWidget(przyciski)

        self._przycisk_dodaj_pozycje.clicked.connect(
            lambda: _dodaj_wiersz_pozycji_remanentu(self._tabela_pozycji)
        )
        self._przycisk_usun_pozycje.clicked.connect(
            lambda: _usun_zaznaczony_wiersz(self._tabela_pozycji)
        )
        self._tabela_pozycji.itemChanged.connect(self._pozycja_zmieniona)
        self._pole_spis_pusty.toggled.connect(self._synchronizuj_stan_pozycji)

        _dodaj_wiersz_pozycji_remanentu(self._tabela_pozycji)

    def _pozycja_zmieniona(self, item: QTableWidgetItem) -> None:
        """Patrz `_RemanentPoczatkowyDialog._pozycja_zmieniona` — ten sam wzorzec."""
        if item.column() in (_INDEKS_REM_ILOSC, _INDEKS_REM_CENA):
            _odswiez_wartosc_obliczona(self._tabela_pozycji, item.row())

    def _synchronizuj_stan_pozycji(self, zaznaczone: bool) -> None:
        """Patrz `_RemanentPoczatkowyDialog._synchronizuj_stan_pozycji` — ten sam wzorzec."""
        self._tabela_pozycji.setEnabled(not zaznaczone)
        self._przycisk_dodaj_pozycje.setEnabled(not zaznaczone)
        self._przycisk_usun_pozycje.setEnabled(not zaznaczone)

    def _sprobuj_zatwierdzic(self) -> None:
        try:
            spis = _zbierz_spis_remanentu(
                self._tabela_pozycji, spis_pusty=self._pole_spis_pusty.isChecked()
            )
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, _tytul_odmowy_spisu(e), str(e))
            return
        self._pozycje_wynik = spis.pozycje
        self._wartosc_wynik = spis.wartosc
        self.accept()

    def pozycje(self) -> list[PozycjaRemanentu]:
        """Patrz `_RemanentPoczatkowyDialog.pozycje` — ten sam wzorzec."""
        return self._pozycje_wynik

    def wartosc(self):
        """Patrz `_RemanentPoczatkowyDialog.wartosc` — ten sam wzorzec."""
        if self._pole_spis_pusty.isChecked():
            return parsuj_kwote("0")
        return self._wartosc_wynik


def _dopisek_ciaglosci(ciaglosc: CiaglaoscRemanentow) -> str:
    """Zdanie o ciągłości remanentów po zapisie, tym samym tekstem co wiersz poleceń (`kpir.model`).

    Przy niezgodności obie kwoty i różnica. Zgodność i brak danych też są w komunikacie, żeby okno
    nie milczało o tym, co wiersz poleceń wypisuje."""
    if ciaglosc.stan == "niezgodne":
        return "\n\nUWAGA: " + polecenia.tekst_niezgodnosci_ciaglosci(ciaglosc)
    if ciaglosc.stan == "zgodne":
        return f"\n\nCiągłość remanentów {ciaglosc.rok_poprzedni}->{ciaglosc.rok}: zgodna."
    if ciaglosc.stan == "brak_danych":
        return (
            f"\n\nCiągłość remanentów {ciaglosc.rok_poprzedni}->{ciaglosc.rok}: "
            "nie do sprawdzenia jeszcze (brakuje remanentu po jednej ze stron)."
        )
    return ""


class EkranZamkniecia(QWidget):
    def __init__(
        self, cfg: Konfiguracja, watek: WatekBazy, stan: StanAplikacji, parent=None
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._stan = stan
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._stan_miesiaca: StanRozliczenia | None = None
        self._gotowosc_roku: GotowoscRoku | None = None

        # `naglowek_ekranu` zamiast `<h2>`.
        self._naglowek = naglowek_ekranu("Zamknięcia")

        # --- Sekcja: zamknięcie miesiąca ---
        # rola `naglowek-karty` zamiast surowego
        # `<b>...</b>` — ten sam wzorzec podtytułu sekcji co reszta
        # programu (`powloka.py`, `pulpit.py`...), dostaje kolor i rozmiar
        # z arkusza, nie tylko domyślne pogrubienie Qt.
        self._etykieta_miesiac = QLabel("Zamknięcie miesiąca")
        self._etykieta_miesiac.setProperty("rola", "naglowek-karty")
        self._selektor_miesiaca = QComboBox()
        self._selektor_miesiaca.currentTextChanged.connect(self._miesiac_wybrany)

        self._tabela_miesiac = QTableWidget(0, len(_KOLUMNY_MIESIAC))
        self._tabela_miesiac.setHorizontalHeaderLabels(_KOLUMNY_MIESIAC)
        zastosuj_wyglad_tabeli(self._tabela_miesiac)
        # Ta tabela jest listą kroków do PRZECZYTANIA, nie do wybrania —
        # `zastosuj_wyglad_tabeli` włącza zaznaczenie wiersza jako wygląd
        # wspólny, tu wracamy do braku zaznaczenia, jak przed
        # ujednoliceniem wyglądu.
        self._tabela_miesiac.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        naglowek_miesiac = self._tabela_miesiac.horizontalHeader()
        naglowek_miesiac.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_miesiac.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_miesiac.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

        # Rok bez żadnego wpisu KPIR (`_pokaz_miesiace`
        # z pustą listą) nie pokazuje szarego zdania NAD
        # wielką pustą tabelą: ten jeden,
        # PRAWDZIWIE potwierdzony pusty stan dostaje `PustyStan` zamiast
        # tabeli. Stan neutralny/ładowanie/przełączenie podmiotu zawsze
        # wraca do tabeli — `PustyStan` tylko gdy backend faktycznie
        # potwierdził brak miesięcy.
        self._pusty_stan_miesiac = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")
        self._stos_miesiac = QStackedWidget()
        self._stos_miesiac.addWidget(self._tabela_miesiac)
        self._stos_miesiac.addWidget(self._pusty_stan_miesiac)

        self._werdykt_miesiac = QLabel()
        self._werdykt_miesiac.setWordWrap(True)

        self._przycisk_zamknij_miesiac = QPushButton("Zamknij miesiąc")
        self._przycisk_zamknij_miesiac.setEnabled(False)
        self._przycisk_zamknij_miesiac.clicked.connect(self._zamknij_miesiac)

        self._przycisk_otworz_miesiac = QPushButton("Otwórz miesiąc…")
        self._przycisk_otworz_miesiac.setEnabled(False)
        self._przycisk_otworz_miesiac.clicked.connect(self._otworz_miesiac)

        self._przycisk_mimo_ostrzezen = QPushButton("Zamknij mimo ostrzeżeń…")
        self._przycisk_mimo_ostrzezen.setVisible(False)
        self._przycisk_mimo_ostrzezen.clicked.connect(self._zamknij_miesiac_mimo_ostrzezen)

        pasek_miesiac = QHBoxLayout()
        pasek_miesiac.addWidget(QLabel("Miesiąc:"))
        pasek_miesiac.addWidget(self._selektor_miesiaca)
        pasek_miesiac.addStretch()
        pasek_miesiac.addWidget(self._przycisk_mimo_ostrzezen)
        pasek_miesiac.addWidget(self._przycisk_zamknij_miesiac)
        pasek_miesiac.addWidget(self._przycisk_otworz_miesiac)

        # --- Sekcja: zamknięcie roku ---
        # jak wyżej — rola zamiast surowego `<b>`.
        self._etykieta_rok = QLabel("Zamknięcie roku")
        self._etykieta_rok.setProperty("rola", "naglowek-karty")
        self._tabela_rok = QTableWidget(0, len(_KOLUMNY_ROK))
        self._tabela_rok.setHorizontalHeaderLabels(_KOLUMNY_ROK)
        zastosuj_wyglad_tabeli(self._tabela_rok)
        self._tabela_rok.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        naglowek_rok = self._tabela_rok.horizontalHeader()
        naglowek_rok.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_rok.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)

        self._werdykt_rok = QLabel()
        self._werdykt_rok.setWordWrap(True)

        self._przycisk_remanent_poczatkowy = QPushButton("Wpisz remanent początkowy…")
        self._przycisk_remanent_poczatkowy.setEnabled(False)
        self._przycisk_remanent_poczatkowy.clicked.connect(
            self._wpisz_remanent_poczatkowy
        )

        self._przycisk_remanent_koncowy = QPushButton("Wpisz remanent końcowy…")
        self._przycisk_remanent_koncowy.setEnabled(False)
        self._przycisk_remanent_koncowy.clicked.connect(self._wpisz_remanent_koncowy)

        self._przycisk_zamknij_rok = QPushButton("Zamknij rok")
        self._przycisk_zamknij_rok.setEnabled(False)
        self._przycisk_zamknij_rok.clicked.connect(self._zamknij_rok)
        # JEDEN przycisk pierwszorzędny na ekran —
        # zamknięcie roku jest celem końcowym całego ekranu (zamykanie
        # kolejnych miesięcy prowadzi właśnie do niego), więc to on, nie
        # „Zamknij miesiąc" (krok pośredni, powtarzalny dwanaście razy).
        self._przycisk_zamknij_rok.setProperty("rola", "glowny")

        pasek_rok = QHBoxLayout()
        pasek_rok.addWidget(self._przycisk_remanent_poczatkowy)
        pasek_rok.addWidget(self._przycisk_remanent_koncowy)
        pasek_rok.addStretch()
        pasek_rok.addWidget(self._przycisk_zamknij_rok)

        self._przycisk_odswiez = QPushButton("Odśwież")
        self._przycisk_odswiez.clicked.connect(self.odswiez)

        # Wysokość: przy oknie
        # 1180x820 stos ekranów dostaje ~681 px, a suma sekcji tego
        # ekranu mierzy
        # więcej. Zawartość idzie więc w `QScrollArea`, tym samym wzorcem
        # co `podatki.py` (komentarz tamże: "Bez przewijania QFormLayout
        # zgniata rubryki... Zawartość idzie więc w QScrollArea, a nie
        # wprost w widget") — TREŚĆ zostaje w całości, tylko dostępna
        # przewijaniem, gdy okno jest niższe niż suma sekcji.
        uklad_zewnetrzny = QVBoxLayout(self)
        uklad_zewnetrzny.setContentsMargins(0, 0, 0, 0)
        przewijanie = QScrollArea()
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)
        wnetrze = QWidget()
        przewijanie.setWidget(wnetrze)
        uklad_zewnetrzny.addWidget(przewijanie)

        uklad = QVBoxLayout(wnetrze)
        uklad.addWidget(self._naglowek)
        self._banner_polaczenia = BannerBezPolaczenia(
            "Przywróć połączenie i odśwież ekran, a dane zamknięcia wrócą z serwera.",
            parent=self,
        )
        uklad.addWidget(self._banner_polaczenia)
        # Miesiąc i rok to KPiR (`kpir.model`, `kpir.zamkniecie_roku`). Spółka z o.o. ich nie ma: bez
        # chowania tych sekcji przycisk remanentu świeci, a odmowa `wymagaj_ksiege_podatkowej` przychodzi
        # dopiero po wpisaniu spisu i potwierdzeniu. Predykat ten sam co sekcja okresu obrotowego.
        self._ksiegi_handlowe = prowadzi_ksiegi_handlowe(cfg)
        # Czy ostatnie zamknięcie okresu poszło bez daty zatwierdzenia: od tego zależy zdanie w pieczęci.
        self._zamkniecie_bez_daty = False
        self._sekcja_kpir = QWidget()
        uklad_kpir = QVBoxLayout(self._sekcja_kpir)
        uklad_kpir.setContentsMargins(0, 0, 0, 0)
        uklad_kpir.addWidget(self._etykieta_miesiac)
        uklad_kpir.addLayout(pasek_miesiac)
        uklad_kpir.addWidget(self._stos_miesiac)
        uklad_kpir.addWidget(self._werdykt_miesiac)
        uklad_kpir.addWidget(self._etykieta_rok)
        uklad_kpir.addWidget(self._tabela_rok)
        uklad_kpir.addWidget(self._werdykt_rok)
        uklad_kpir.addLayout(pasek_rok)
        uklad.addWidget(self._sekcja_kpir)
        self._sekcja_kpir.setVisible(not self._ksiegi_handlowe)
        uklad.addWidget(self._zbuduj_sekcje_ksiegi())
        # Eksporty zapisane przez serwer (tryb zdalny): pobranie do katalogu podręcznego i otwarcie.
        self._panel_eksportu = PanelPlikowSerwera(watek, self, nazwa_rodzaju="eksport")
        self._panel_eksportu.setObjectName("zamkniecia_eksport_serwera")
        uklad.addWidget(self._panel_eksportu)
        uklad.addWidget(self._przycisk_odswiez)
        uklad.addStretch()

        # wzorem `bank.py`. Rodzic jest `self` (żyje tak
        # długo, jak ekran) — patrz pułapka opisana przy `NakladkaZajetosci`
        # w `powloka.py`.
        self._zaslona = NakladkaZajetosci(self)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_MIESIACE_ROKU, self._blad)
        router.zarejestruj(_POL_STAN_MIESIACA, self._blad)
        router.zarejestruj(_POL_ZAMKNIJ_MIESIAC, self._blad)
        router.zarejestruj(_POL_OTWORZ_MIESIAC, self._blad)
        router.zarejestruj(_POL_GOTOWOSC_ROKU, self._blad)
        router.zarejestruj(_POL_ZAMKNIJ_ROK, self._blad)
        router.zarejestruj(_POL_REMANENT_POCZATKOWY, self._blad)
        router.zarejestruj(_POL_REMANENT_KONCOWY, self._blad)
        router.zarejestruj(_POL_OKRESY, self._blad)
        router.zarejestruj(_POL_OTWORZ_OKRES, self._blad)
        router.zarejestruj(_POL_ZAMKNIJ_OKRES, self._blad)
        router.zarejestruj(_POL_ROZLICZ_WYNIK, self._blad)
        router.zarejestruj(_POL_POPRAW_OKRES, self._blad)
        router.zarejestruj(_POL_USUN_OKRES, self._blad)
        router.zarejestruj(_POL_WYCEN_ZOBOWIAZANIA, self._blad)
        router.zarejestruj(_POL_COFNIJ_WYCENE, self._blad)
        router.zarejestruj(_POL_WYCENY, self._blad)

    # --- pobieranie danych ---

    def odswiez(self) -> None:
        self._ustaw_zajety(True)
        rok = self._stan.rok_podatkowy
        self._kontekst.wyslij(
            self._watek, _POL_MIESIACE_ROKU, polecenia.pobierz_miesiace_roku, rok
        )
        self._kontekst.wyslij(
            self._watek, _POL_GOTOWOSC_ROKU, polecenia.pobierz_gotowosc_roku, rok
        )
        self._kontekst.wyslij(self._watek, _POL_OKRESY, polecenia.pobierz_okresy_obrotowe)

    def _zaladuj_stan_miesiaca(self, okres: str) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_STAN_MIESIACA,
            polecenia.pobierz_stan_rozliczenia_miesiaca,
            okres,
        )

    def _miesiac_wybrany(self, okres: str) -> None:
        if not okres:
            return
        self._zaladuj_stan_miesiaca(okres)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści widok NATYCHMIAST — inaczej pod
        nazwą nowego podmiotu leżałyby przez chwilę zamknięcia
        poprzedniego.

        zlecenie w locie porzucone przez zmianę podmiotu
        NIE dostanie już własnej odpowiedzi — bez jawnego zdjęcia tu,
        zasłona zostałaby zawieszona na zawsze (innych ekranów,
        świadomie NIE powielony)."""
        self._zaslona.ukryj()
        self._stan_miesiaca = None
        self._gotowosc_roku = None
        self._tabela_miesiac.setRowCount(0)
        self._tabela_rok.setRowCount(0)
        self._werdykt_miesiac.setText("")
        self._werdykt_rok.setText("")
        # Przełączenie podmiotu to stan NEUTRALNY, nie potwierdzony pusty —
        # zawsze wraca do tabeli, nigdy do `PustyStan`.
        self._stos_miesiac.setCurrentWidget(self._tabela_miesiac)
        self._selektor_miesiaca.blockSignals(True)
        self._selektor_miesiaca.clear()
        self._selektor_miesiaca.blockSignals(False)
        self._combo_okres.clear()
        self._combo_okres.addItem(_NAPIS_BRAK_OKRESU, None)
        self._wyczysc_pola_okresu()
        self._ustaw_stan_przyciskow()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        # Odpowiedź serwera znaczy, że połączenie wróciło: baner o braku połączenia znika.
        self._banner_polaczenia.hide()
        if id_polecenia == _POL_MIESIACE_ROKU:
            self._pokaz_miesiace(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_STAN_MIESIACA:
            self._ustaw_zajety(False)
            self._pokaz_stan_miesiaca(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZAMKNIJ_MIESIAC:
            self._ustaw_zajety(False)
            self._pokaz_wynik_zamkniecia_miesiaca(wynik)  # type: ignore[arg-type]
            self.odswiez()
        elif id_polecenia == _POL_OTWORZ_MIESIAC:
            self._ustaw_zajety(False)
            if isinstance(wynik, WynikOtwarciaMiesiaca):
                self._pokaz_wynik_otwarcia_miesiaca(wynik)
            self.odswiez()
        elif id_polecenia == _POL_GOTOWOSC_ROKU:
            self._ustaw_zajety(False)
            self._pokaz_gotowosc_roku(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZAMKNIJ_ROK:
            self._ustaw_zajety(False)
            self._pokaz_wynik_zamkniecia_roku(wynik)  # type: ignore[arg-type]
            self.odswiez()
        elif id_polecenia == _POL_REMANENT_POCZATKOWY:
            self._ustaw_zajety(False)
            self._pokaz_wynik_remanentu_poczatkowego(wynik)  # type: ignore[arg-type]
            self.odswiez()
        elif id_polecenia == _POL_REMANENT_KONCOWY:
            self._ustaw_zajety(False)
            self._pokaz_wynik_remanentu_koncowego(wynik)  # type: ignore[arg-type]
            self.odswiez()
        elif id_polecenia == _POL_OKRESY:
            self._pokaz_okresy(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_OTWORZ_OKRES:
            self._ustaw_zajety(False)
            self._pokaz_otwarcie_okresu(wynik)  # type: ignore[arg-type]
            self.odswiez()
        elif id_polecenia == _POL_ZAMKNIJ_OKRES:
            self._ustaw_zajety(False)
            self._pokaz_pieczec_okresu(wynik)  # type: ignore[arg-type]
            self.odswiez()
        elif id_polecenia == _POL_ROZLICZ_WYNIK:
            self._ustaw_zajety(False)
            self._pokaz_rozliczenie_wyniku(wynik)  # type: ignore[arg-type]
            self.odswiez()
        elif id_polecenia == _POL_POPRAW_OKRES:
            self._ustaw_zajety(False)
            self._pokaz_poprawe_okresu()
            self._wyczysc_pola_okresu()
            self.odswiez()
        elif id_polecenia == _POL_USUN_OKRES:
            self._ustaw_zajety(False)
            self._pokaz_usuniecie_okresu()
            self.odswiez()
        elif id_polecenia == _POL_WYCEN_ZOBOWIAZANIA:
            self._ustaw_zajety(False)
            self._pokaz_wycene(wynik)  # type: ignore[arg-type]
            self.odswiez()
            self._odswiez_wyceny()
        elif id_polecenia == _POL_COFNIJ_WYCENE:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Wycena cofnięta",
                f"Wycena {wynik.id} (rozrachunek {wynik.rozrachunek_id}) cofnięta stornem; "  # type: ignore[attr-defined]
                "pozycja jest znowu niewyceniona.",
            )
            self.odswiez()
            self._odswiez_wyceny()
        elif id_polecenia == _POL_WYCENY:
            self._pokaz_wyceny(wynik)  # type: ignore[arg-type]

    def _pokaz_wycene(self, wynik: WynikWyceny) -> None:
        linie = [f"Wycena na dzień bilansowy {wynik.dzien.isoformat()}: pozycji {len(wynik.wyceny)}."]
        for w in wynik.wyceny:
            if w.roznica == 0:
                skutek = "różnicy nie ma, dekretów nie ma"
            else:
                czym = "strata" if w.roznica > 0 else "zysk"
                skutek = (
                    f"{czym} {formatuj_kwote(abs(w.roznica))}, odwrócenie z dnia {w.odwrocenie_dzien.isoformat()}"
                )
            linie.append(
                f"wycena {w.id}, rozrachunek {w.rozrachunek_id}: {w.kwota_waluty} {w.waluta} x {w.kurs} "
                f"= {formatuj_kwote(w.wartosc_bilansowa)} (tabela {w.tabela_nbp}); {skutek}"
            )
        for rozrachunek_id in wynik.juz_wycenione:
            linie.append(f"pominięto rozrachunek {rozrachunek_id}: już wyceniony")
        QMessageBox.information(self, "Wycena zobowiązań walutowych", "\n".join(linie))

    def _pokaz_wynik_zamkniecia_miesiaca(self, sciezki: list[Path]) -> None:
        self._panel_eksportu.ustaw_pliki(sciezki)
        QMessageBox.information(
            self,
            "Miesiąc zamknięty",
            "Zamknięcie zapisane. Wyeksportowano: " + self._opis_plikow(sciezki),
        )

    def _pokaz_wynik_otwarcia_miesiaca(self, wynik: WynikOtwarciaMiesiaca) -> None:
        # Eksport po otwarciu idzie do panelu plików, tak jak po zamknięciu, a użytkownik widzi, że miesiąc jest otwarty.
        self._panel_eksportu.ustaw_pliki(wynik.pliki)
        tekst = "Otwarcie zapisane. Wyeksportowano: " + self._opis_plikow(wynik.pliki)
        for ostrzezenie in wynik.ostrzezenia:
            tekst += "\n\n" + ostrzezenie
        QMessageBox.information(self, "Miesiąc otwarty", tekst)

    def _pokaz_wynik_zamkniecia_roku(self, wynik: WynikZamknieciaRokuIEksportu) -> None:
        self._panel_eksportu.ustaw_pliki(wynik.eksport)
        QMessageBox.information(
            self, "Rok zamknięty", f"Zamknięcie zapisane: rok {wynik.rok}."
        )

    def _pokaz_wynik_remanentu_poczatkowego(self, wynik: WynikRemanentu) -> None:
        self._panel_eksportu.ustaw_pliki(wynik.eksport)
        QMessageBox.information(
            self,
            "Remanent zapisany",
            "Remanent początkowy zapisany jako pozycja nr 1 księgi. "
            "Wyeksportowano: " + self._opis_plikow(wynik.eksport) + _dopisek_ciaglosci(wynik.ciaglosc),
        )

    def _pokaz_wynik_remanentu_koncowego(self, wynik: WynikRemanentuKoncowego) -> None:
        self._panel_eksportu.ustaw_pliki(wynik.eksport)
        QMessageBox.information(
            self,
            "Remanent zapisany",
            "Remanent końcowy zapisany. Wyeksportowano: "
            + self._opis_plikow(wynik.eksport)
            + _dopisek_ciaglosci(wynik.ciaglosc),
        )

    def _opis_plikow(self, sciezki: list[Path]) -> str:
        return ", ".join(opis_pliku(p, tryb_zdalny=self._watek.tryb_zdalny) for p in sciezki)

    def _pokaz_miesiace(self, miesiace: list[str]) -> None:
        self._ustaw_zajety(False)
        biezacy = self._selektor_miesiaca.currentText()
        self._selektor_miesiaca.blockSignals(True)
        self._selektor_miesiaca.clear()
        self._selektor_miesiaca.addItems(miesiace)
        self._selektor_miesiaca.blockSignals(False)
        if not miesiace:
            # Stan „pusty pierwotny" — rok nie ma
            # JESZCZE żadnego wpisu KPIR, nie jest to błąd odczytu. Backend
            # POTWIERDZIŁ brak miesięcy, więc to prawdziwy `PustyStan`, nie
            # tylko zdanie nad wielką pustą tabelą.
            self._stan_miesiaca = None
            self._tabela_miesiac.setRowCount(0)
            self._werdykt_miesiac.setText("")
            self._pusty_stan_miesiac.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                naglowek=(
                    f"Rok {self._stan.rok_podatkowy} nie ma jeszcze żadnych "
                    "wpisów KPIR — nie ma czego zamykać."
                ),
            )
            self._stos_miesiac.setCurrentWidget(self._pusty_stan_miesiac)
            self._ustaw_stan_przyciskow()
            return
        self._stos_miesiac.setCurrentWidget(self._tabela_miesiac)
        # Domyślnie ostatni miesiąc, który już się skończył: zamknięcia nie da się cofnąć, a lista
        # sięga grudnia także wtedy, gdy grudzień jest w przyszłości.
        zakonczone = [m for m in miesiace if m < f"{date.today():%Y-%m}"]
        docelowy = biezacy if biezacy in miesiace else (zakonczone[-1] if zakonczone else miesiace[0])
        indeks = self._selektor_miesiaca.findText(docelowy)
        if indeks >= 0:
            self._selektor_miesiaca.setCurrentIndex(indeks)
        self._zaladuj_stan_miesiaca(docelowy)

    def _pokaz_stan_miesiaca(self, stan: StanRozliczenia) -> None:
        self._stan_miesiaca = stan
        self._tabela_miesiac.setRowCount(len(stan.kroki))
        for wiersz, krok in enumerate(stan.kroki):
            self._tabela_miesiac.setItem(
                wiersz, 0, QTableWidgetItem(f"{krok.numer}. {krok.nazwa}")
            )
            self._tabela_miesiac.setItem(wiersz, 1, QTableWidgetItem(krok.status))
            self._tabela_miesiac.setItem(
                wiersz, 2, QTableWidgetItem(krok.powod_blokady)
            )

        if stan.zamkniety:
            self._werdykt_miesiac.setText(f"Miesiąc {stan.okres} jest już zamknięty.")
        elif stan.poza_zakresem_ksiegi:
            self._werdykt_miesiac.setText(
                "Miesiąc poza zakresem prowadzonej księgi — zamknięcie nie "
                "dotyczy tego okresu."
            )
        elif stan.mozna_zamknac:
            self._werdykt_miesiac.setText("Wszystkie warunki spełnione.")
        else:
            self._werdykt_miesiac.setText(stan.powod_odmowy_zamkniecia)

        self._ustaw_stan_przyciskow()

    def _pokaz_gotowosc_roku(self, gotowosc: GotowoscRoku) -> None:
        self._gotowosc_roku = gotowosc
        wiersze = [
            (
                "Remanent początkowy",
                f"{gotowosc.remanent_poczatkowy_tekst} zł"
                if gotowosc.remanent_poczatkowy_obecny
                else "Brak",
            ),
            (
                "Remanent końcowy",
                f"{gotowosc.remanent_koncowy_tekst} zł"
                if gotowosc.remanent_koncowy_obecny
                else "Brak",
            ),
        ] + [
            (f"Miesiąc {okres}", "Zamknięty" if zamkniety else "Otwarty")
            for okres, zamkniety in gotowosc.miesiace
        ]
        self._tabela_rok.setRowCount(len(wiersze))
        for wiersz, (warunek, stan_tekst) in enumerate(wiersze):
            self._tabela_rok.setItem(wiersz, 0, QTableWidgetItem(warunek))
            self._tabela_rok.setItem(wiersz, 1, QTableWidgetItem(stan_tekst))

        if gotowosc.zamkniety:
            self._werdykt_rok.setText(f"Rok {gotowosc.rok} jest już zamknięty.")
        elif gotowosc.powod_niekompletnosci:
            self._werdykt_rok.setText(gotowosc.powod_niekompletnosci)
        elif gotowosc.powod_niegotowosci:
            self._werdykt_rok.setText(gotowosc.powod_niegotowosci)
        elif gotowosc.mozna_zamknac:
            self._werdykt_rok.setText("Wszystkie warunki spełnione.")

        self._ustaw_stan_przyciskow()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) pokazywałby okno komunikatu opisujące podmiot,
        # który nie jest już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        # Odczyt danych zamknięcia bez połączenia to baner, nie okno błędu. Zapisy zostają oknem.
        if id_polecenia in _ODCZYTY_ZAMKNIEC and self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            return
        pokaz_blad_domenowy(self, wyjatek)

    # --- stan przycisków ---

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        stan = self._stan_miesiaca
        mozna_miesiac = (
            not zajety
            and stan is not None
            and not stan.zamkniety
            and not stan.poza_zakresem_ksiegi
            and stan.mozna_zamknac
        )
        self._przycisk_zamknij_miesiac.setEnabled(mozna_miesiac)
        self._przycisk_zamknij_miesiac.setToolTip(
            "" if mozna_miesiac or stan is None else stan.powod_odmowy_zamkniecia
        )
        # Otwarcie dotyczy tylko zamkniętego miesiąca. Odmowę roku zwraca usługa z powodem.
        self._przycisk_otworz_miesiac.setEnabled(not zajety and stan is not None and stan.zamkniety)

        # Furtka pokazuje się WYŁĄCZNIE, gdy WSZYSTKIE blokujące problemy
        # są obchodzalne — patrz docstring modułu.
        blokujace = (
            tuple(p for p in stan.problemy if p.blokuje_zamkniecie) if stan else ()
        )
        furtka_widoczna = (
            not zajety
            and stan is not None
            and not stan.zamkniety
            and not stan.poza_zakresem_ksiegi
            and not stan.mozna_zamknac
            and bool(blokujace)
            and all(p.obchodzalna for p in blokujace)
        )
        self._przycisk_mimo_ostrzezen.setVisible(furtka_widoczna)
        self._przycisk_mimo_ostrzezen.setEnabled(furtka_widoczna)

        gotowosc = self._gotowosc_roku
        mozna_rok = not zajety and gotowosc is not None and gotowosc.mozna_zamknac
        self._przycisk_zamknij_rok.setEnabled(mozna_rok)
        powod_rok = ""
        if gotowosc is not None and not mozna_rok:
            powod_rok = (
                gotowosc.powod_niekompletnosci
                or gotowosc.powod_niegotowosci
                or ("Rok jest już zamknięty." if gotowosc.zamkniety else "")
            )
        self._przycisk_zamknij_rok.setToolTip(powod_rok)

        # Bramka na formularz remanentu — widoczna PRZED kliknięciem, ta
        # sama zasada co reszta ekranu. Rok zamknięty
        # ma OBA remanenty z definicji (`waliduj_kompletnosc_roku`
        # sprawdza je jako warunek zamknięcia), więc gałąź „już jest" niżej
        # pokrywa też przypadek zamkniętego roku bez osobnego sprawdzenia —
        # nie ma stanu „zamknięty, a remanentu brak".
        mozna_poczatkowy = (
            not zajety
            and gotowosc is not None
            and not gotowosc.remanent_poczatkowy_obecny
            and not gotowosc.remanent_poczatkowy_blokada
        )
        self._przycisk_remanent_poczatkowy.setEnabled(mozna_poczatkowy)
        powod_poczatkowy = ""
        if gotowosc is not None and not mozna_poczatkowy:
            if gotowosc.remanent_poczatkowy_obecny:
                powod_poczatkowy = (
                    f"Remanent początkowy dla roku {gotowosc.rok} już jest zapisany "
                    "— program nie zmienia zapisanego remanentu."
                )
            else:
                powod_poczatkowy = gotowosc.remanent_poczatkowy_blokada
        self._przycisk_remanent_poczatkowy.setToolTip(powod_poczatkowy)

        mozna_koncowy = (
            not zajety
            and gotowosc is not None
            and gotowosc.remanent_poczatkowy_obecny
            and not gotowosc.remanent_koncowy_obecny
            and not gotowosc.remanent_koncowy_blokada
        )
        self._przycisk_remanent_koncowy.setEnabled(mozna_koncowy)
        powod_koncowy = ""
        if gotowosc is not None and not mozna_koncowy:
            if gotowosc.remanent_koncowy_obecny:
                powod_koncowy = (
                    f"Remanent końcowy dla roku {gotowosc.rok} już jest zapisany "
                    "— program nie zmienia zapisanego remanentu."
                )
            elif not gotowosc.remanent_poczatkowy_obecny:
                powod_koncowy = (
                    "Brak remanentu początkowego — musi być wpisany jako pierwszy."
                )
            else:
                powod_koncowy = gotowosc.remanent_koncowy_blokada
        self._przycisk_remanent_koncowy.setToolTip(powod_koncowy)

        self._przycisk_odswiez.setEnabled(not zajety)
        self._selektor_miesiaca.setEnabled(not zajety)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    # --- akcje ---

    def _stan_zgodny_z_selektorem(self, stan: StanRozliczenia) -> bool:
        """`self._stan_miesiaca` bywa przez chwilę nieaktualny względem
        selektora — odpowiedź wciąż w drodze może dotyczyć innego
        miesiąca niż ten, który właściciel już wybrał. Zamknięcie
        jest nieodwracalne, więc przy niezgodności program odmawia,
        zamiast zgadywać, który miesiąc był naprawdę zamierzony."""
        wybrany = self._selektor_miesiaca.currentText()
        if stan.okres == wybrany:
            return True
        QMessageBox.warning(
            self,
            "Dane nieaktualne",
            f"Wybrany jest miesiąc {wybrany}, ale wczytane dane dotyczą "
            f"jeszcze miesiąca {stan.okres}. Odczekaj na odświeżenie "
            "danych i spróbuj ponownie.",
        )
        return False

    def _zamknij_miesiac(self) -> None:
        stan = self._stan_miesiaca
        if stan is None:
            return
        if not self._stan_zgodny_z_selektorem(stan):
            return
        dialog = _PotwierdzZamkniecieMiesiacaDialog(stan.okres, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAMKNIJ_MIESIAC,
            potwierdzone_w_dialogu(self._watek, polecenia.zamknij_miesiac),
            stan.okres,
            opis=f"Zamknięcie miesiąca {stan.okres}.",
        )

    def _otworz_miesiac(self) -> None:
        stan = self._stan_miesiaca
        if stan is None or not stan.zamkniety:
            return
        if not self._stan_zgodny_z_selektorem(stan):
            return
        powod, zatwierdzono = QInputDialog.getText(
            self,
            "Otwórz miesiąc",
            f"Dlaczego otwierasz miesiąc {stan.okres}? Powód trafi do dziennika zdarzeń:",
        )
        if not zatwierdzono:
            return
        if not powod.strip():
            QMessageBox.warning(self, "Otwórz miesiąc", "Podaj powód otwarcia miesiąca.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_OTWORZ_MIESIAC,
            potwierdzone_w_dialogu(self._watek, polecenia.otworz_miesiac),
            stan.okres,
            powod=powod.strip(),
            opis=f"Otwarcie miesiąca {stan.okres}.",
        )

    def _zamknij_miesiac_mimo_ostrzezen(self) -> None:
        stan = self._stan_miesiaca
        if stan is None:
            return
        if not self._stan_zgodny_z_selektorem(stan):
            return
        blokujace = tuple(p for p in stan.problemy if p.blokuje_zamkniecie)
        dialog = ZamknijMimoOstrzezenDialog(stan.okres, blokujace, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        uzasadnienie = dialog.uzasadnienie()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAMKNIJ_MIESIAC,
            potwierdzone_w_dialogu(self._watek, polecenia.zamknij_miesiac),
            stan.okres,
            mimo_ostrzezen=True,
            uzasadnienie=uzasadnienie,
            opis=f"Zamknięcie miesiąca {stan.okres} mimo ostrzeżeń.",
        )

    def _zbuduj_sekcje_ksiegi(self) -> QWidget:
        """Okres obrotowy spółki: zamknięcie z pieczęcią, otwarcie i rozliczenie wyniku.

        Sekcja jest widoczna WYŁĄCZNIE dla ksiąg handlowych, ten sam predykat, którym
        ekran Polityka rachunkowości pyta o tor. Dla KPiR zostaje schowana, nie zastępowana inną treścią."""
        sekcja = QWidget()
        self._sekcja_ksiegi = sekcja
        sekcja.setVisible(self._ksiegi_handlowe)

        self._combo_okres = QComboBox()
        self._combo_okres.addItem(_NAPIS_BRAK_OKRESU, None)
        self._combo_okres.currentIndexChanged.connect(self._wypelnij_z_okresu)
        # Dane wybranego okresu do wypełnienia poprawy; klucz to identyfikator okresu z listy.
        self._wiersze_okresow: dict[int, WierszOkresuObrotowego] = {}
        self._przycisk_wycen = QPushButton("Wyceń zobowiązania walutowe…")
        self._przycisk_wycen.clicked.connect(self._wycen_zobowiazania)
        self._przycisk_cofnij_wycene = QPushButton("Cofnij wycenę…")
        self._przycisk_cofnij_wycene.clicked.connect(self._cofnij_wycene)
        self._przycisk_zamknij_okres = QPushButton("Zamknij okres…")
        self._przycisk_zamknij_okres.clicked.connect(self._zamknij_okres)
        pasek_zamkniecia = QHBoxLayout()
        pasek_zamkniecia.addWidget(QLabel("Okres:"))
        pasek_zamkniecia.addWidget(self._combo_okres)
        pasek_zamkniecia.addStretch()
        pasek_zamkniecia.addWidget(self._przycisk_wycen)
        pasek_zamkniecia.addWidget(self._przycisk_cofnij_wycene)
        pasek_zamkniecia.addWidget(self._przycisk_zamknij_okres)

        self._pole_nazwa_okresu = QLineEdit()
        self._pole_od = PoleDatyBezWartosciPoczatkowej()
        self._pole_do = PoleDatyBezWartosciPoczatkowej()
        self._pole_podstawa_okresu = QLineEdit()
        self._pole_podstawa_okresu.setPlaceholderText("podstawa, gdy okres > 12 miesięcy")
        self._combo_podstawa_zamkniecia = QComboBox()
        self._combo_podstawa_zamkniecia.addItem("— brak —", None)
        for kod, opis in polecenia.PODSTAWY_ZAMKNIECIA_OKRESU.items():
            self._combo_podstawa_zamkniecia.addItem(opis, kod)
        self._combo_podstawa_zamkniecia.setToolTip(
            "Koniec w połowie miesiąca wymaga przyczyny zamknięcia ksiąg (art. 12 ust. 2 pkt 2–6 UoR). "
            "Bez niej okres kończy się ostatniego dnia miesiąca."
        )
        self._pole_pierwszy_po_zmianie = QCheckBox("pierwszy po zmianie roku obrotowego (do 23 miesięcy)")
        self._pole_poczatek_roku = PoleDatyBezWartosciPoczatkowej()
        self._przycisk_wyczysc_poczatek = QPushButton("Wyczyść")
        self._przycisk_wyczysc_poczatek.setToolTip("Bez początku roku obrotowego okres zaczyna się 1 stycznia.")
        self._przycisk_wyczysc_poczatek.clicked.connect(self._wyczysc_poczatek_roku)
        self._przycisk_otworz_okres = QPushButton("Otwórz okres")
        self._przycisk_otworz_okres.clicked.connect(self._otworz_okres)
        pasek_otwarcia = QHBoxLayout()
        pasek_otwarcia.addWidget(QLabel("Nazwa:"))
        pasek_otwarcia.addWidget(self._pole_nazwa_okresu)
        pasek_otwarcia.addWidget(QLabel("Od:"))
        pasek_otwarcia.addWidget(self._pole_od)
        pasek_otwarcia.addWidget(QLabel("Do:"))
        pasek_otwarcia.addWidget(self._pole_do)
        pasek_otwarcia.addWidget(QLabel("Podstawa:"))
        pasek_otwarcia.addWidget(self._pole_podstawa_okresu)
        pasek_otwarcia.addWidget(QLabel("Podstawa zamknięcia ksiąg:"))
        pasek_otwarcia.addWidget(self._combo_podstawa_zamkniecia)
        pasek_otwarcia.addWidget(self._pole_pierwszy_po_zmianie)
        pasek_otwarcia.addWidget(QLabel("Początek roku obrotowego:"))
        pasek_otwarcia.addWidget(self._pole_poczatek_roku)
        pasek_otwarcia.addWidget(self._przycisk_wyczysc_poczatek)
        pasek_otwarcia.addStretch()
        pasek_otwarcia.addWidget(self._przycisk_otworz_okres)

        self._przycisk_popraw_okres = QPushButton("Popraw wybrany okres")
        self._przycisk_popraw_okres.clicked.connect(self._popraw_okres)
        self._przycisk_usun_okres = QPushButton("Usuń wybrany okres…")
        self._przycisk_usun_okres.clicked.connect(self._usun_okres)
        pasek_poprawy = QHBoxLayout()
        pasek_poprawy.addWidget(
            QLabel(
                "Wybór okresu na liście wypełnia pola Otwórz okres jego danymi; poprawa zapisuje to, co w polach. "
                "Pusty początek roku obrotowego to 1 stycznia."
            )
        )
        pasek_poprawy.addStretch()
        pasek_poprawy.addWidget(self._przycisk_popraw_okres)
        pasek_poprawy.addWidget(self._przycisk_usun_okres)

        self._pole_data_uchwaly = PoleDatyBezWartosciPoczatkowej()
        self._combo_konto = QComboBox()
        self._combo_konto.addItem("— wybierz konto —", None)
        for etykieta, konto in _KONTA_PODZIALU_WYNIKU:
            self._combo_konto.addItem(etykieta, konto)
        self._pole_opis_wyniku = QLineEdit()
        self._przycisk_rozlicz_wynik = QPushButton("Rozlicz wynik")
        self._przycisk_rozlicz_wynik.clicked.connect(self._rozlicz_wynik)
        pasek_wyniku = QHBoxLayout()
        pasek_wyniku.addWidget(QLabel("Data uchwały:"))
        pasek_wyniku.addWidget(self._pole_data_uchwaly)
        pasek_wyniku.addWidget(QLabel("Konto:"))
        pasek_wyniku.addWidget(self._combo_konto)
        pasek_wyniku.addWidget(QLabel("Opis:"))
        pasek_wyniku.addWidget(self._pole_opis_wyniku)
        pasek_wyniku.addStretch()
        pasek_wyniku.addWidget(self._przycisk_rozlicz_wynik)

        naglowek = QLabel("Okres obrotowy (księgi handlowe)")
        naglowek.setProperty("rola", "naglowek-karty")
        uklad = QVBoxLayout(sekcja)
        uklad.addWidget(naglowek)
        uklad.addLayout(pasek_zamkniecia)
        uklad.addLayout(pasek_otwarcia)
        uklad.addLayout(pasek_poprawy)
        uklad.addLayout(pasek_wyniku)

        # Wyceny okresu: wiersz wskazuje wycenę do cofnięcia, numeru nie trzeba znać z konsoli.
        self._tabela_wycen = QTableWidget(0, 6)
        self._tabela_wycen.setHorizontalHeaderLabels(
            ["Wycena", "Rozrachunek", "Waluta i kwota", "Kurs NBP", "Różnica", "Odwrócenie"]
        )
        self._tabela_wycen.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_wycen.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_wycen.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela_wycen.setToolTip("Wyceny wybranego okresu. Zaznacz wiersz i cofnij wycenę przyciskiem obok wyceny.")
        self._combo_okres.currentIndexChanged.connect(self._odswiez_wyceny)
        uklad.addWidget(QLabel("Wyceny wybranego okresu:"))
        uklad.addWidget(self._tabela_wycen)
        return sekcja

    def _pokaz_okresy(self, okresy: tuple[WierszOkresuObrotowego, ...]) -> None:
        # Odświeżona lista wraca na „— wybierz okres —” bez sygnału, więc sama nie czyści pól: robi to tutaj.
        byl_wybrany = isinstance(self._combo_okres.currentData(), int)
        self._combo_okres.blockSignals(True)
        self._combo_okres.clear()
        self._combo_okres.addItem(_NAPIS_BRAK_OKRESU, None)
        self._wiersze_okresow = {okres.okres_id: okres for okres in okresy}
        for okres in okresy:
            self._combo_okres.addItem(okres.etykieta, okres.okres_id)
        self._combo_okres.blockSignals(False)
        if byl_wybrany:
            self._wyczysc_pola_okresu()

    def _wypelnij_z_okresu(self, _indeks: int) -> None:
        """Wybór okresu z listy kopiuje jego nazwę, daty, podstawę zamknięcia i pola roku obrotowego do pól poprawy.
        Pole Podstawa (tekst) jest czyszczone, bo lista okresów nie niesie jej wartości. Wybór „— wybierz okres —”
        czyści wszystkie pola okresu, bo nie ma już okresu, do którego należały."""
        self._wyczysc_pola_okresu()
        identyfikator = self._combo_okres.currentData()
        okres = self._wiersze_okresow.get(identyfikator) if isinstance(identyfikator, int) else None
        if okres is None:
            return
        self._pole_nazwa_okresu.setText(okres.nazwa)
        self._pole_od.setDate(QDate(okres.data_od.year, okres.data_od.month, okres.data_od.day))
        self._pole_do.setDate(QDate(okres.data_do.year, okres.data_do.month, okres.data_do.day))
        self._pole_pierwszy_po_zmianie.setChecked(okres.pierwszy_po_zmianie_roku)
        self._combo_podstawa_zamkniecia.setCurrentIndex(
            0 if okres.podstawa_zamkniecia is None else self._combo_podstawa_zamkniecia.findData(okres.podstawa_zamkniecia)
        )
        if okres.poczatek_roku_obrotowego is None:
            self._pole_poczatek_roku.wyczysc_wybor()
        else:
            poczatek = okres.poczatek_roku_obrotowego
            self._pole_poczatek_roku.setDate(QDate(poczatek.year, poczatek.month, poczatek.day))

    def _wyczysc_pola_okresu(self) -> None:
        """Jedno miejsce, które czyści pola okresu obrotowego: nazwę, daty, Podstawę (tekst), podstawę zamknięcia ksiąg,
        flagę i początek roku. Wołane przy zmianie podmiotu, po udanej poprawie i gdy lista wraca na „— wybierz okres —”,
        żeby dane jednej spółki nie zostały w polach drugiej."""
        self._pole_nazwa_okresu.clear()
        self._pole_od.wyczysc_wybor()
        self._pole_do.wyczysc_wybor()
        self._pole_podstawa_okresu.clear()
        self._combo_podstawa_zamkniecia.setCurrentIndex(0)
        self._pole_pierwszy_po_zmianie.setChecked(False)
        self._pole_poczatek_roku.wyczysc_wybor()

    def _wyczysc_poczatek_roku(self) -> None:
        self._pole_poczatek_roku.wyczysc_wybor()

    def _pokaz_otwarcie_okresu(self, okres_id: int) -> None:
        QMessageBox.information(
            self, "Okres otwarty", f"Okres obrotowy otwarty (identyfikator {okres_id})."
        )

    def _pokaz_poprawe_okresu(self) -> None:
        QMessageBox.information(
            self, "Okres poprawiony", "Okres obrotowy poprawiony. Stan przed i po jest w dzienniku zdarzeń."
        )

    def _pokaz_usuniecie_okresu(self) -> None:
        QMessageBox.information(
            self, "Okres usunięty", "Okres obrotowy usunięty. Stan przed usunięciem jest w dzienniku zdarzeń."
        )

    def _pokaz_pieczec_okresu(self, wynik: WynikZamknieciaOkresu) -> None:
        """Pieczęć jest w komunikacie w całości: właściciel ma ją zapisać, zanim ruszy kontrola.

        Zdanie o uchwale zależy od tego, czy zamknięcie szło z datą: z datą data jest w dzienniku jako uchwała i od niej
        liczy się termin KRS; bez daty uchwały nie ma i termin KRS nie biegnie."""
        if self._zamkniecie_bez_daty:
            zdanie_uchwaly = "Zamknięto bez daty zatwierdzenia: program nie zapisał uchwały i nie liczy od niej terminu KRS."
        else:
            zdanie_uchwaly = (
                "Data zatwierdzenia jest w dzienniku zdarzeń jako uchwała zatwierdzająca sprawozdanie; "
                "od niej liczy się 15 dni na złożenie sprawozdania w KRS."
            )
        QMessageBox.information(
            self,
            "Okres zamknięty",
            f"Okres „{wynik.okres.nazwa}” zamknięty.\n"
            f"Wynik finansowy: {formatuj_kwote(wynik.wynik_finansowy)}, "
            "przeksięgowany na konto 860.\n"
            f"Pieczęć: {wynik.suma_kontrolna}\n"
            f"{zdanie_uchwaly}",
        )

    def _pokaz_rozliczenie_wyniku(self, dekret_id: int) -> None:
        QMessageBox.information(
            self, "Wynik rozliczony", f"Wynik przeniesiony z konta 860 dekretem {dekret_id}."
        )

    def _otworz_okres(self) -> None:
        nazwa = self._pole_nazwa_okresu.text().strip()
        data_od = self._pole_od.wartosc()
        data_do = self._pole_do.wartosc()
        if not nazwa or data_od is None or data_do is None:
            QMessageBox.warning(self, "Otwórz okres", "Podaj nazwę okresu i obie jego daty.")
            return
        miesiace = polecenia.liczba_miesiecy_okresu(data_od, data_do)
        # Okresu nie da się potem usunąć ani poprawić, więc literówka w dacie wychodzi dopiero tutaj.
        odpowiedz = QMessageBox.question(
            self,
            "Otwórz okres",
            f"Okres „{nazwa}” obejmuje od {data_od.isoformat()} do {data_do.isoformat()}, "
            f"czyli {miesiace} miesięcy.\n\n"
            "Okres bez dekretów i powiązań można potem poprawić albo usunąć; z dekretami nie. Otworzyć?",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_OTWORZ_OKRES,
            polecenia.otworz_okres_obrotowy,
            nazwa,
            data_od,
            data_do,
            podstawa=self._pole_podstawa_okresu.text().strip() or None,
            pierwszy_po_zmianie_roku=self._pole_pierwszy_po_zmianie.isChecked(),
            poczatek_roku_obrotowego=self._pole_poczatek_roku.wartosc(),
            podstawa_zamkniecia=self._combo_podstawa_zamkniecia.currentData(),
            opis=f"Otwarcie okresu {nazwa}.",
        )

    def _popraw_okres(self) -> None:
        okres_id = self._combo_okres.currentData()
        nazwa = self._pole_nazwa_okresu.text().strip()
        data_od = self._pole_od.wartosc()
        data_do = self._pole_do.wartosc()
        if okres_id is None or not nazwa or data_od is None or data_do is None:
            QMessageBox.warning(
                self, "Popraw okres", "Wybierz okres z listy, a w polach Otwórz okres podaj jego nazwę i obie daty."
            )
            return
        # Pola wypełnione z okresu są pełnym wyborem: zdjęta flaga, wyczyszczony początek i „brak” podstawy zamknięcia idą jako zmiana.
        poczatek = self._pole_poczatek_roku.wartosc()
        podstawa_zamkniecia = self._combo_podstawa_zamkniecia.currentData()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POPRAW_OKRES,
            polecenia.popraw_okres_obrotowy,
            okres_id,
            nazwa,
            data_od,
            data_do,
            podstawa=self._pole_podstawa_okresu.text().strip() or None,
            pierwszy_po_zmianie_roku=self._pole_pierwszy_po_zmianie.isChecked(),
            poczatek_roku_obrotowego=poczatek,
            bez_poczatku_roku_obrotowego=poczatek is None,
            podstawa_zamkniecia=podstawa_zamkniecia,
            bez_podstawy_zamkniecia=podstawa_zamkniecia is None,
            opis=f"Poprawa okresu {okres_id}.",
        )

    def _usun_okres(self) -> None:
        okres_id = self._combo_okres.currentData()
        if okres_id is None:
            QMessageBox.warning(self, "Usuń okres", "Wybierz okres obrotowy z listy.")
            return
        odpowiedz = QMessageBox.question(
            self,
            "Usuń okres",
            f"Okres „{self._combo_okres.currentText()}” zostanie usunięty. Stan przed usunięciem zostanie "
            "w dzienniku zdarzeń. Okres z dekretami albo zamknięty nie zostanie usunięty.\n\nUsunąć?",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_OKRES,
            potwierdzone_w_dialogu(self._watek, polecenia.usun_okres_obrotowy),
            okres_id,
            opis=f"Usunięcie okresu {okres_id}.",
        )

    def _zamknij_okres(self) -> None:
        okres_id = self._combo_okres.currentData()
        if okres_id is None:
            QMessageBox.warning(self, "Zamknij okres", "Wybierz okres obrotowy z listy.")
            return
        dialog = _PotwierdzZamkniecieOkresuDialog(self._combo_okres.currentText(), parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        # Wynik z atrybutów ustawionych w `accept`: po `exec` samo okno może już nie istnieć.
        data_zatwierdzenia = dialog.data_zatwierdzenia()
        bez_zatwierdzenia = dialog.bez_zatwierdzenia()
        if data_zatwierdzenia is None and not bez_zatwierdzenia:
            return
        self._zamkniecie_bez_daty = bez_zatwierdzenia
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAMKNIJ_OKRES,
            potwierdzone_w_dialogu(self._watek, polecenia.zamknij_okres),
            okres_id,
            data_zatwierdzenia=data_zatwierdzenia,
            bez_zatwierdzenia=bez_zatwierdzenia,
            opis=f"Zamknięcie okresu {okres_id}.",
        )

    def _wycen_zobowiazania(self) -> None:
        okres_id = self._combo_okres.currentData()
        if okres_id is None:
            QMessageBox.warning(self, "Wycena zobowiązań walutowych", "Wybierz okres obrotowy z listy.")
            return
        odpowiedz = QMessageBox.question(
            self,
            "Wycena zobowiązań walutowych",
            "Wycena wyceni zobowiązania w walucie otwarte na dzień bilansowy okresu kursem średnim NBP "
            "z tego dnia i zapisze różnicę kursową z dekretem odwracającym pierwszego dnia następnego "
            "okresu. Cofnięcie wyceny jest możliwe stornem. Wycenić?",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WYCEN_ZOBOWIAZANIA,
            potwierdzone_w_dialogu(self._watek, polecenia.wycen_zobowiazania_walutowe),
            okres_id,
            opis=f"Wycena zobowiązań walutowych, okres {okres_id}.",
        )

    def _odswiez_wyceny(self) -> None:
        """Lista wycen wybranego okresu: ta sama funkcja co CLI (`wyceny_zobowiazan`), w tle przez kontekst."""
        okres_id = self._combo_okres.currentData()
        self._tabela_wycen.setRowCount(0)
        if okres_id is None:
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_WYCENY,
            polecenia.wyceny_zobowiazan,
            okres_id,
            opis=f"Odczyt wycen okresu {okres_id}.",
        )

    def _pokaz_wyceny(self, wyceny: tuple[Wycena, ...]) -> None:
        self._tabela_wycen.setRowCount(0)
        for w in wyceny:
            wiersz = self._tabela_wycen.rowCount()
            self._tabela_wycen.insertRow(wiersz)
            kolumny = (
                str(w.id),
                str(w.rozrachunek_id),
                f"{w.waluta} {w.kwota_waluty}",
                str(w.kurs).replace(".", ","),
                f"{w.kierunek_roznicy} {formatuj_kwote(w.kwota_roznicy)} zł",
                w.odwrocenie_dzien.isoformat(),
            )
            for kolumna, tekst_komorki in enumerate(kolumny):
                element = QTableWidgetItem(tekst_komorki)
                element.setData(Qt.ItemDataRole.UserRole, w.id)
                self._tabela_wycen.setItem(wiersz, kolumna, element)

    def _wybrana_wycena_id(self) -> int | None:
        wiersze = self._tabela_wycen.selectionModel().selectedRows()
        if not wiersze:
            return None
        element = self._tabela_wycen.item(wiersze[0].row(), 0)
        return None if element is None else int(element.data(Qt.ItemDataRole.UserRole))

    def _cofnij_wycene(self) -> None:
        wycena_id = self._wybrana_wycena_id()
        if wycena_id is None:
            QMessageBox.warning(
                self,
                "Cofnij wycenę",
                "Zaznacz wycenę na liście wycen wybranego okresu.",
            )
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_COFNIJ_WYCENE,
            potwierdzone_w_dialogu(self._watek, polecenia.cofnij_wycene_zobowiazania),
            wycena_id,
            opis=f"Cofnięcie wyceny {wycena_id}.",
        )

    def _rozlicz_wynik(self) -> None:
        data = self._pole_data_uchwaly.wartosc()
        konto = self._combo_konto.currentData()
        opis = self._pole_opis_wyniku.text().strip()
        if data is None or konto is None or not opis:
            QMessageBox.warning(
                self,
                "Rozlicz wynik",
                "Podaj datę uchwały, konto podziału (820 albo 801) i opis dekretu.",
            )
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ROZLICZ_WYNIK,
            polecenia.rozlicz_wynik_finansowy,
            data,
            konto,
            opis,
            opis=f"Rozliczenie wyniku na konto {konto}.",
        )

    def _zamknij_rok(self) -> None:
        gotowosc = self._gotowosc_roku
        if gotowosc is None:
            return
        dialog = _PotwierdzZamkniecieRokuDialog(gotowosc.rok, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAMKNIJ_ROK,
            potwierdzone_w_dialogu(self._watek, polecenia.zamknij_rok),
            gotowosc.rok,
            opis=f"Zamknięcie roku {gotowosc.rok}.",
        )

    def _wpisz_remanent_poczatkowy(self) -> None:
        gotowosc = self._gotowosc_roku
        if gotowosc is None:
            return
        dialog = _RemanentPoczatkowyDialog(gotowosc.rok, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        # `dialog.wartosc` nie parsuje już tekstu wprost (patrz jej
        # docstring) — po `Accepted` jest bezpieczna do wywołania bez
        # `try`, `_sprobuj_zatwierdzic` dialogu już przepuściła tylko
        # poprawne dane.
        pozycje = dialog.pozycje()
        wartosc = dialog.wartosc()
        potwierdzenie = _PotwierdzRemanentDialog(
            f"Zapisz remanent początkowy {gotowosc.rok}",
            pozycje,
            wartosc,
            parent=self,
            data_spisu=dialog.data_spisu(),
        )
        if potwierdzenie.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_REMANENT_POCZATKOWY,
            polecenia.zapisz_remanent_poczatkowy,
            gotowosc.rok,
            dialog.data_spisu(),
            wartosc,
            pozycje=pozycje,
            opis=f"Remanent początkowy roku {gotowosc.rok}.",
        )

    def _wpisz_remanent_koncowy(self) -> None:
        gotowosc = self._gotowosc_roku
        if gotowosc is None:
            return
        dialog = _RemanentKoncowyDialog(gotowosc.rok, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        pozycje = dialog.pozycje()
        wartosc = dialog.wartosc()
        potwierdzenie = _PotwierdzRemanentDialog(
            f"Zapisz remanent końcowy {gotowosc.rok}", pozycje, wartosc, parent=self
        )
        if potwierdzenie.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_REMANENT_KONCOWY,
            polecenia.zapisz_remanent_koncowy,
            gotowosc.rok,
            date(gotowosc.rok, 12, 31),
            wartosc,
            pozycje=pozycje,
            opis=f"Remanent końcowy roku {gotowosc.rok}.",
        )
