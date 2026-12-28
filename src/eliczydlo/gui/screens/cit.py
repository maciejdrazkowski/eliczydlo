"""Ekran „Podatki i deklaracje > Podatek CIT" — widoczny WYŁĄCZNIE dla
podmiotu prowadzącego księgi handlowe (tor księgowy).

Trzy zakładki nad `uslugi.cit` (warstwa usług miała komplet 14 funkcji
domenowych od dawna — CLI korzystało z nich w całości, okno nie miało
żadnego ekranu): **Profil** (kartoteka podatkowa spółki i jej historia),
**Różnice** (ewidencja różnic okresu obrotowego wybranego z listy, dodawanie i usuwanie korekt) i
**Zaliczka** (zaliczka CIT narastająco do wskazanego miesiąca oraz
zestawienie roczne — dane do CIT-8).

## Ekran nie liczy niczego sam

Wszystkie kwoty, stawki i statusy przychodzą JUŻ SFORMATOWANE napisami
z `gui.polecenia` (`DaneProfiluCit`, `WierszHistoriiCit`, `DaneRoznicCit`,
`DaneZaliczkiCit`, `DaneEwidencjiRocznejCit`) — dokładnie tak, jak
`screens/sprawozdanie.py`. Stawka (9%/19%) jest napisem policzonym w
`podatki.rejestr_regul` przez `uslugi.cit.zaliczka`/`ewidencja_roczna`,
nie liczbą wpisaną tutaj. Reguła 3 testu architektury
(`test_architektura.py`) pilnuje, żeby w `gui/**` nie było importu
`decimal` ani stawek podatkowych — ten plik go nie ma.

## Miesiąc zaliczki i okres zestawienia BEZ wartości domyślnej

Pole „Miesiąc (RRRR-MM)" startuje puste, bez podpowiedzi konkretnego
miesiąca — program nie zgaduje, za który miesiąc liczyć zobowiązanie,
które idzie do urzędu (reguła 5 AGENTS.md). Przycisk „Policz zaliczkę"
jest zablokowany, dopóki pole jest puste. Okres obrotowy zaliczki NIE
jest wybierany na ekranie: adapter `polecenia.policz_zaliczke_cit`
rozwiązuje go Z MIESIĄCA, tą samą drogą co `uslugi.rozliczenie`
— okno nie ma prawa mieć własnej
odpowiedzi na pytanie, do którego roku podatkowego miesiąc należy.

Lista „Okres obrotowy" nad zestawieniem rocznym startuje na pozycji
„— wybierz okres obrotowy —" i dopóki właściciel nie wybierze, przycisk
„Pobierz zestawienie roczne" jest wyłączony. Do tej poprawki adapter
brał okres „ostatni" (`max` po `data_od`), czyli okno wybierało rok
podatkowy CIT-8 za właściciela. Wzorzec ten sam, co
`PoleDatyBezWartosciPoczatkowej` w kreatorze faktury.

## Brak kartoteki podatkowej jest zdaniem, nie wyjątkiem

Spółka bez kartoteki (`cit profil ustal`) miała w tym ekranie jedyną
drogę „kliknij i przeczytaj wyjątek". Zakładka „Zaliczka" wyszarza obie
akcje i pisze to samo zdanie z dosłownym poleceniem naprawczym, co
zakładka „Profil". Kartotekę ustala przycisk „Ustal kartotekę…” w zakładce Profil: dzień, status,
zaliczki i podstawę wpisuje człowiek, bez wartości domyślnych. Zapis idzie przez
`polecenia.ustal_profil_cit`, tę samą funkcję co CLI `cit profil ustal`.

## Zestawienie roczne jako plik

Zakładka „Zaliczka" pokazuje zestawienie roczne (dane do CIT-8) i zapisuje
jego wydruk przyciskiem obok wyboru okresu. Wydruk idzie przez tę samą
funkcję co CLI `cit roczne --wydruk`. Plik nie jest zeznaniem CIT-8: program
nie wytwarza deklaracji, tylko dane, z których właściciel ją wypełnia."""

from __future__ import annotations

import functools
from datetime import date

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.dialogi_cit8 import PanelCit8
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.polecenia import (
    DaneEwidencjiRocznejCit,
    DanePotwierdzeniaStawkiCit,
    DaneProfiluCit,
    DaneRoznicCit,
    DaneZaliczkiCit,
    WierszEwidencjiCit,
    WierszHistoriiCit,
    WierszOkresuObrotowego,
    WierszRoznicyCit,
)
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    NakladkaZajetosci,
    PanelSzczegolow,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.uklady import PoleWyboruZawijane, RzadZawijany, uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.podatki import WynikZapisuWplaty, ZaliczkaCitBezOkresu

_POL_PROFIL = "cit_profil"
_POL_HISTORIA = "cit_historia"
_POL_ROZNICE = "cit_roznice"
_POL_ZALICZKA = "cit_zaliczka"
_POL_ROCZNE = "cit_roczne"
_POL_WYDRUK_ROCZNE = "cit_wydruk_roczne"
_POL_OKRESY = "cit_okresy"
_POL_PROFIL_USTAL = "cit_profil_ustal"
_POL_ROZNICA_DODAJ = "cit_roznica_dodaj"
_POL_ROZNICA_USUN = "cit_roznica_usun"
_POL_ROZNICA_UZUPELNIJ = "cit_roznica_uzupelnij"
_POL_NKUP_SAMOCHODU = "cit_nkup_samochodu"
_POL_ZLE_DLUGI_LISTA = "cit_zle_dlugi_lista"
_POL_ZLE_DLUGI = "cit_zle_dlugi"
_POL_STAWKA = "cit_stawka"
_POL_ART38AE = "cit_art38ae"
_POL_KURS_38AE = "cit_kurs_art38ae"
_POL_ZALICZKI_BEZ_OKRESU = "cit_zaliczki_bez_okresu"
_POL_WSKAZ_OKRES = "cit_wskaz_okres_wplaty"
_POL_OKRESY_WPLATY_CIT = "cit_okresy_wplaty"
_POL_ZAPIS_WPLATY_CIT = "cit_zapis_wplaty"

#: Pytania o warunki stawki 9%, w kolejności z art. 19 ust. 1 pkt 2 i 1a–1c. Klucz
#: to nazwa argumentu adaptera `polecenia.potwierdz_stawke_cit`.
_PYTANIA_STAWKI = (
    ("ust_1a", "Wyłączenie z ust. 1a:"),
    ("ust_1c", "Wyłączenie z ust. 1c:"),
    ("zyski_kapitalowe", "Zyski kapitałowe:"),
)

#: Pierwsza pozycja listy okresów obrotowych — stan „nikt nie wybrał".
#: Ten sam kształt, co `PoleDatyBezWartosciPoczatkowej` w kreatorze
#: faktury: lista startuje BEZ wartości początkowej, bo rok podatkowy,
# za który liczy się zestawienie do CIT-8, jest 
#: nie „ostatnim otwartym okresem" wybranym przez okno (reguła 5).
_NAPIS_OKRES_PUSTY = "— wybierz okres obrotowy —"

#: Pierwsza pozycja każdej listy wyboru: stan „nikt nie wybrał”, bez wartości domyślnej.
_NAPIS_WYBIERZ = "— wybierz —"

_NAGLOWKI_HISTORIA = (
    "Obowiązuje od",
    "Obowiązuje do",
    "Status podatnika",
    "Częstotliwość zaliczek",
    "Podstawa",
)
#: „Nr” to `WierszRoznicyCit.id`, „Brakuje” to `czego_brakuje`. Okno pokazuje te pola, nie liczy ich.
_NAGLOWKI_ROZNICE = (
    "Nr",
    "Ujęto",
    "Kwota",
    "Kierunek",
    "Rodzaj",
    "Opis",
    "Podstawa prawna",
    "Brakuje",
)
#: „Opis” jest jedyną kolumną, która rośnie z oknem. „Nr” i „Brakuje” mają stałą szerokość, żeby przy oknie
#: 1180 px zostawiły opisowi resztę, a nie ściskały go krótkie kolumny.
_KOLUMNA_NR_ROZNIC = 0
_KOLUMNA_OPIS_ROZNIC = 5
_KOLUMNA_BRAKUJE_ROZNIC = 7
_SZEROKOSC_NR_ROZNIC = 64
_SZEROKOSC_BRAKUJE_ROZNIC = 120
_NAGLOWKI_ROCZNE = ("Pozycja", "Tytuł", "Kwota")
_NAGLOWKI_ZALICZKI_BEZ_OKRESU = ("Nr wpłaty", "Data wpłaty", "Za miesiąc", "Kwota")

_ZALICZKI_BEZ_OKRESU_OPIS = (
    "Zaliczka za miesiąc, w którym zmienił się okres obrotowy, stoi, dopóki nie wskażesz, do którego okresu "
    "należy. Program nie wybiera okresu sam."
)
_ZALICZKI_BEZ_OKRESU_CZYTANIE = "Czytanie zaliczek czekających na okres…"
_ZALICZKI_BEZ_OKRESU_PUSTE = "Nie ma zaliczek CIT czekających na wskazanie okresu."
_ZALICZKI_BEZ_OKRESU_WYBIERZ = "Zaznacz wpłatę w tabeli i wybierz jej okres obrotowy."
_ZALICZKI_BEZ_OKRESU_NIE_WCZYTANE = "Lista nie została wczytana, więc nie widać, czy są zaliczki do wskazania."

_ZAKRES = (
    "Kartoteka podatkowa, ewidencja różnic, zaliczka narastająco i "
    "zestawienie danych do CIT-8. To NIE jest deklaracja CIT-8 — program "
    "nie generuje pliku deklaracji, tylko zestawienie, z którego "
    "właściciel ją wypełnia (wydruk CSV zostaje w wierszu poleceń, "
    "`cit roczne --wydruk`)."
)

def _procent_stawki(klucz: str) -> str:
    """Stawka CIT z rejestru reguł na dzisiaj, jako procent w zdaniu: „9”, „19”."""
    return rejestr_regul.procent_tekst(klucz, date.today())


def _wybierz_z_listy(rodzic: QWidget, tytul: str, pytanie: str, wybory: dict[str, str]) -> str | None:
    """Wybór z listy bez wartości domyślnej: lista startuje na „— wybierz —”, więc żadna pozycja
    nie jest wybrana za człowieka. Anulowanie albo zostawienie „— wybierz —” daje `None`."""
    napisy = [_NAPIS_WYBIERZ, *wybory.values()]
    wybrany, zatwierdzono = QInputDialog.getItem(rodzic, tytul, pytanie, napisy, 0, False)
    if not zatwierdzono or wybrany == _NAPIS_WYBIERZ:
        return None
    return next(klucz for klucz, napis in wybory.items() if napis == wybrany)


def _brak_profilu() -> str:
    return (
        "Spółka nie ma jeszcze zapisanej kartoteki podatkowej. Bez niej "
        f"program nie wie, czy dochód liczyć stawką {_procent_stawki(rejestr_regul.CIT_STAWKA_OBNIZONA)}% czy "
        f"{_procent_stawki(rejestr_regul.CIT_STAWKA_PODSTAWOWA)}% — zakłada ją "
        "polecenie `cit profil ustal`."
    )

_BRAK_OKRESU_ROZNICE = (
    "Nie ma żadnego okresu obrotowego, więc nie ma ewidencji różnic do "
    "pokazania. Okres zakłada polecenie `ksiegi okres otworz`."
)
#: Gdy okresy są, ale żaden nie jest wybrany na liście: program nie wybiera go sam.
_WYBIERZ_OKRES_ROZNICE = (
    "Wybierz okres obrotowy z listy, żeby zobaczyć jego ewidencję różnic. "
    "Korekta zapisze się w wybranym okresie."
)

_ROZNICE_PUSTE = (
    "Ewidencja różnic tego okresu jest pusta — dochód podatkowy równa "
    "się wynikowi rachunkowemu (poza różnicą amortyzacyjną, liczoną z "
    "kartotek środków trwałych)."
)


def _nowa_tabela(naglowki: tuple[str, ...], kolumna_rozciagliwa: int | None) -> QTableWidget:
    """Każda kolumna ma szerokość swojej treści, z górną granicą z `zastosuj_wyglad_tabeli`.
    Kolumna `kolumna_rozciagliwa` (jeśli jest) zabiera resztę panelu: opis albo tytuł, który może
    być długi. Kwoty i daty nie są rozciągane, żeby nie zwijały się do wielokropka."""
    tabela = QTableWidget(0, len(naglowki))
    tabela.setHorizontalHeaderLabels(naglowki)
    zastosuj_wyglad_tabeli(tabela)
    naglowek = tabela.horizontalHeader()
    for kolumna in range(len(naglowki)):
        naglowek.setSectionResizeMode(
            kolumna,
            QHeaderView.ResizeMode.Stretch
            if kolumna == kolumna_rozciagliwa
            else QHeaderView.ResizeMode.ResizeToContents,
        )
    return tabela


def _wypelnij_historia(tabela: QTableWidget, wiersze: tuple[WierszHistoriiCit, ...]) -> None:
    tabela.setRowCount(len(wiersze))
    for numer, w in enumerate(wiersze):
        for kolumna, wartosc in enumerate(
            (
                w.obowiazuje_od,
                w.obowiazuje_do,
                w.status_podatnika,
                w.czestotliwosc_zaliczek,
                w.podstawa,
            )
        ):
            tabela.setItem(numer, kolumna, QTableWidgetItem(wartosc))


def _wypelnij_roznice(tabela: QTableWidget, wiersze: tuple[WierszRoznicyCit, ...]) -> None:
    tabela.setRowCount(len(wiersze))
    for numer, w in enumerate(wiersze):
        for kolumna, wartosc in enumerate(
            (
                str(w.id),
                w.data_ujecia,
                w.kwota,
                w.kierunek,
                w.rodzaj,
                w.opis,
                w.podstawa_prawna,
                w.czego_brakuje,
            )
        ):
            tabela.setItem(numer, kolumna, QTableWidgetItem(wartosc))


def _wypelnij_roczne(tabela: QTableWidget, wiersze: tuple[WierszEwidencjiCit, ...]) -> None:
    tabela.setRowCount(len(wiersze))
    for numer, w in enumerate(wiersze):
        for kolumna, wartosc in enumerate((w.pozycja, w.tytul, w.kwota)):
            tabela.setItem(numer, kolumna, QTableWidgetItem(wartosc))


class EkranCit(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._oczekujace_profil: set[str] = set()
        #: Czy spółka MA kartotekę podatkową. `None` znaczy „jeszcze nie
        #: pytaliśmy" i jest stanem innym niż `False` („pytaliśmy, nie
        #: ma") — przycisk wyszarzany na `None` mówiłby o braku, którego
        #: program nie sprawdził (reguła 3).
        self._profil_obecny: bool | None = None
        #: Wiersze ewidencji w kolejności tabeli; usunięcie bierze id z zaznaczonego wiersza.
        self._wiersze_roznic: tuple[WierszRoznicyCit, ...] = ()

        self._naglowek = naglowek_ekranu("Podatek CIT")
        self._etykieta_zakres = QLabel(_ZAKRES)
        self._etykieta_zakres.setProperty("rola", "podpis")
        self._etykieta_zakres.setWordWrap(True)

        self._zakladki = QTabWidget()
        self._zakladki.addTab(self._zbuduj_profil(), "Profil")
        self._zakladki.addTab(self._zbuduj_roznice(), "Różnice")
        self._widok_zaliczka = self._zbuduj_zaliczka()
        self._zakladki.addTab(self._widok_zaliczka, "Zaliczka")

        # Ekran jest wyższy niż okno, więc przewija się w pionie; treść zawija rzędy, zamiast je rozciągać.
        uklad = uklad_przewijany(self)
        self._panel_cit8 = PanelCit8(cfg, watek)
        uklad.addWidget(self._panel_cit8)
        uklad.setContentsMargins(
            styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL
        )
        uklad.setSpacing(styl.ODSTEP_M)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._etykieta_zakres)
        uklad.addWidget(self._zakladki, 1)

        self._zaslona = NakladkaZajetosci(self)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        for polecenie in (
            _POL_PROFIL,
            _POL_HISTORIA,
            _POL_ROZNICE,
            _POL_ZALICZKA,
            _POL_ROCZNE,
            _POL_WYDRUK_ROCZNE,
            _POL_OKRESY,
            _POL_PROFIL_USTAL,
            _POL_ROZNICA_DODAJ,
            _POL_ROZNICA_USUN,
            _POL_ROZNICA_UZUPELNIJ,
            _POL_ART38AE,
            _POL_KURS_38AE,
            _POL_NKUP_SAMOCHODU,
            _POL_ZLE_DLUGI_LISTA,
            _POL_ZLE_DLUGI,
            _POL_STAWKA,
            _POL_ZALICZKI_BEZ_OKRESU,
            _POL_WSKAZ_OKRES,
            _POL_ZAPIS_WPLATY_CIT,
        ):
            self._watek.router_bledow.zarejestruj(polecenie, self._blad)

    def showEvent(self, zdarzenie) -> None:  # noqa: N802, nazwa Qt
        # Kartoteka i okresy czytane przy KAŻDYM pokazaniu ekranu: okres otwarty w Księgach albo kartoteka
        # ustalona gdzie indziej nie mogą zostać pod starym stanem. Konstrukcja okna tego nie czyta, bo ekran
        # bywa budowany ukryty, a zlecenie kolejki płaci się dopiero przy wejściu na niego.
        super().showEvent(zdarzenie)
        self.odswiez_profil()
        self.odswiez_okresy()
        self.odswiez_roznice()
        self.odswiez_zaliczki_bez_okresu()

    # --- zakładka Profil ------------------------------------------------

    def _zbuduj_profil(self) -> QWidget:
        self._panel_profil = PanelSzczegolow()
        self._pusty_profil = PustyStan(
            stan=STAN_INFORMACJA,
            ilustracja="pusty-dokumenty",
            naglowek="Brak kartoteki podatkowej",
            opis=_brak_profilu(),
        )
        self._stos_profil = QStackedWidget()
        self._stos_profil.addWidget(self._panel_profil)
        self._stos_profil.addWidget(self._pusty_profil)

        self._tabela_historia = _nowa_tabela(_NAGLOWKI_HISTORIA, kolumna_rozciagliwa=None)

        self._przycisk_odswiez_profil = QPushButton("Odśwież")
        self._przycisk_odswiez_profil.clicked.connect(self.odswiez_profil)
        self._profil_id: int | None = None
        self._przycisk_ustal_profil = QPushButton("Ustal kartotekę…")
        self._przycisk_ustal_profil.clicked.connect(self._ustal_kartoteke)
        self._etykieta_profil_stan = QLabel("")
        self._etykieta_profil_stan.setProperty("rola", "podpis")
        self._etykieta_profil_stan.setWordWrap(True)
        self._przycisk_art38ae = QPushButton("Działalność z art. 38ae…")
        self._przycisk_art38ae.setEnabled(False)
        self._przycisk_art38ae.clicked.connect(self._ustaw_art38ae)

        naglowek_karty = QHBoxLayout()
        tytul = QLabel("Kartoteka podatkowa (dziś)")
        tytul.setProperty("rola", "naglowek-karty")
        naglowek_karty.addWidget(tytul)
        naglowek_karty.addStretch(1)
        naglowek_karty.addWidget(self._przycisk_ustal_profil)
        naglowek_karty.addWidget(self._przycisk_art38ae)
        naglowek_karty.addWidget(self._przycisk_odswiez_profil)

        karta_kartoteka = Karta()
        karta_kartoteka.uklad.addLayout(naglowek_karty)
        karta_kartoteka.dodaj(self._stos_profil)
        karta_kartoteka.dodaj(self._etykieta_profil_stan)

        karta_historia = Karta("Historia kartotek")
        karta_historia.dodaj(self._tabela_historia, 1)

        widok = QWidget()
        uklad = QVBoxLayout(widok)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.setSpacing(styl.ODSTEP_L)
        uklad.addWidget(karta_kartoteka)
        uklad.addWidget(karta_historia, 1)
        return widok

    def odswiez_profil(self) -> None:
        self._przycisk_odswiez_profil.setEnabled(False)
        self._zaslona.pokaz("Wczytywanie kartoteki podatkowej…")
        self._oczekujace_profil = {_POL_PROFIL, _POL_HISTORIA}
        self._kontekst.wyslij(self._watek, _POL_PROFIL, polecenia.pobierz_profil_cit)
        self._kontekst.wyslij(self._watek, _POL_HISTORIA, polecenia.pobierz_historie_cit)

    def _pokaz_profil(self, dane: DaneProfiluCit | None) -> None:
        self._profil_obecny = dane is not None
        self._ustaw_stan_przyciskow_zaliczki()
        if dane is None:
            self._profil_id = None
            self._przycisk_art38ae.setEnabled(False)
            self._stos_profil.setCurrentWidget(self._pusty_profil)
            return
        self._profil_id = dane.id
        self._przycisk_art38ae.setEnabled(True)
        self._panel_profil.ustaw(
            [
                ("Obowiązuje od", dane.obowiazuje_od),
                ("Status podatnika", dane.status_podatnika),
                ("Częstotliwość zaliczek", dane.czestotliwosc_zaliczek),
                ("Podstawa", dane.podstawa),
                ("Działalność z art. 38ae ust. 4 pkt 1", dane.dzialalnosc_38ae),
            ]
        )
        self._stos_profil.setCurrentWidget(self._panel_profil)

    def _ustal_kartoteke(self) -> None:
        """Kartoteka od wskazanego dnia. Każdą odpowiedź wpisuje człowiek, bez wartości domyślnej:
        dzień, status, częstotliwość zaliczek i podstawa. Ta sama funkcja co CLI `cit profil ustal`
        i strona; odmowa usługi (np. brak podstawy) wraca pod przyciskiem."""
        od, zatwierdzono = QInputDialog.getText(self, "Kartoteka podatkowa CIT", "Obowiązuje od (RRRR-MM-DD):")
        if not zatwierdzono or not od.strip():
            return
        status = _wybierz_z_listy(self, "Kartoteka podatkowa CIT", "Status podatnika:", polecenia.WYBORY_STATUSU_CIT)
        if status is None:
            return
        zaliczki = _wybierz_z_listy(
            self, "Kartoteka podatkowa CIT", "Częstotliwość zaliczek:", polecenia.WYBORY_ZALICZEK_CIT
        )
        if zaliczki is None:
            return
        podstawa, zatwierdzono = QInputDialog.getText(
            self, "Kartoteka podatkowa CIT", "Podstawa statusu (skąd wiadomo, że spółka ma ten status):"
        )
        if not zatwierdzono:
            return
        self._przycisk_ustal_profil.setEnabled(False)
        self._etykieta_profil_stan.setText("")
        self._zaslona.pokaz("Zapisywanie kartoteki podatkowej…")
        polecenie = functools.partial(
            polecenia.ustal_profil_cit,
            obowiazuje_od_tekst=od.strip(),
            status_podatnika=status,
            czestotliwosc_zaliczek=zaliczki,
            podstawa=podstawa,
        )
        self._kontekst.wyslij(self._watek, _POL_PROFIL_USTAL, polecenie, opis="Kartoteka podatkowa CIT")

    def _ustaw_art38ae(self) -> None:
        """Odpowiedź „tak” albo „nie” o działalności z art. 38ae ust. 4 pkt 1 wpisuje człowiek.
        Ta sama funkcja co CLI `cit art38ae odpowiedz` i strona."""
        if self._profil_id is None:
            return
        wybor = _wybierz_z_listy(
            self,
            "Działalność z art. 38ae",
            "Czy spółka prowadzi działalność z art. 38ae ust. 4 pkt 1 (wydobycie gazu lub ropy, "
            "produkcja paliw ciekłych, obrót gazem, paliwami lub ropa, przesył lub dystrybucja energii)?",
            {"nie": "nie", "tak": "tak"},
        )
        if wybor is None:
            return
        odpowiedz = wybor
        self._zaslona.pokaz("Zapisywanie odpowiedzi o art. 38ae…")
        polecenie = functools.partial(
            polecenia.ustaw_dzialalnosc_art38ae_cit,
            profil_id=self._profil_id,
            odpowiedz=odpowiedz,
        )
        self._kontekst.wyslij(
            self._watek,
            _POL_ART38AE,
            polecenie,
            opis=f"Działalność z art. 38ae, kartoteka {self._profil_id}",
        )

    def _pokaz_historie(self, wiersze: tuple[WierszHistoriiCit, ...]) -> None:
        _wypelnij_historia(self._tabela_historia, wiersze)

    # --- zakładka Różnice ------------------------------------------------

    def _zbuduj_roznice(self) -> QWidget:
        self._etykieta_okres_roznice = QLabel("Okres obrotowy: —")
        # Okres wybiera właściciel z listy: program nie zgaduje okresu, więc pozycja „nie wybrano”
        # jest pierwsza i bez niej nie ma odczytu ani korekty.
        self._lista_okresow_roznice = QComboBox()
        self._lista_okresow_roznice.addItem(_NAPIS_OKRES_PUSTY, None)
        self._lista_okresow_roznice.currentIndexChanged.connect(self._okres_roznice_zmieniony)
        self._tabela_roznice = _nowa_tabela(_NAGLOWKI_ROZNICE, kolumna_rozciagliwa=_KOLUMNA_OPIS_ROZNIC)
        naglowek_roznic = self._tabela_roznice.horizontalHeader()
        naglowek_roznic.resizeSection(_KOLUMNA_NR_ROZNIC, _SZEROKOSC_NR_ROZNIC)
        naglowek_roznic.resizeSection(_KOLUMNA_BRAKUJE_ROZNIC, _SZEROKOSC_BRAKUJE_ROZNIC)
        self._pusty_roznice = PustyStan(
            stan=STAN_INFORMACJA,
            ilustracja="pusty-dokumenty",
            naglowek="Nie ma żadnego okresu obrotowego",
            opis=_BRAK_OKRESU_ROZNICE,
        )
        self._stos_roznice = QStackedWidget()
        self._stos_roznice.addWidget(self._tabela_roznice)
        self._stos_roznice.addWidget(self._pusty_roznice)

        self._etykieta_roznice_puste = QLabel(_ROZNICE_PUSTE)
        self._etykieta_roznice_puste.setProperty("rola", "podpis")
        self._etykieta_roznice_puste.setWordWrap(True)
        self._etykieta_roznice_puste.setVisible(False)

        self._przycisk_odswiez_roznice = QPushButton("Odśwież")
        self._przycisk_odswiez_roznice.clicked.connect(self.odswiez_roznice)

        naglowek_karty = QHBoxLayout()
        tytul = QLabel("Ewidencja różnic")
        tytul.setProperty("rola", "naglowek-karty")
        naglowek_karty.addWidget(tytul)
        self._przycisk_uzupelnij_roznice = QPushButton("Uzupełnij odpowiedź…")
        self._przycisk_uzupelnij_roznice.setEnabled(False)
        self._przycisk_uzupelnij_roznice.clicked.connect(self._uzupelnij_roznice)
        self._przycisk_usun_roznice = QPushButton("Usuń zaznaczoną korektę…")
        self._przycisk_usun_roznice.setEnabled(False)
        self._przycisk_usun_roznice.clicked.connect(self._usun_roznice)
        self._tabela_roznice.itemSelectionChanged.connect(self._ustaw_stan_usuwania)
        naglowek_karty.addStretch(1)
        naglowek_karty.addWidget(self._przycisk_uzupelnij_roznice)
        naglowek_karty.addWidget(self._przycisk_usun_roznice)
        naglowek_karty.addWidget(self._przycisk_odswiez_roznice)

        karta = Karta()
        wiersz_okresu = QHBoxLayout()
        wiersz_okresu.addWidget(QLabel("Okres obrotowy:"))
        wiersz_okresu.addWidget(self._lista_okresow_roznice, 1)

        karta.uklad.addLayout(naglowek_karty)
        karta.uklad.addLayout(wiersz_okresu)
        karta.dodaj(self._etykieta_okres_roznice)
        karta.dodaj(self._stos_roznice, 1)
        karta.dodaj(self._etykieta_roznice_puste)

        widok = QWidget()
        self._widok_roznice = widok
        uklad = QVBoxLayout(widok)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.setSpacing(styl.ODSTEP_L)
        uklad.addWidget(karta, 1)
        uklad.addWidget(self._zbuduj_korekte())
        uklad.addWidget(self._zbuduj_zle_dlugi())
        return widok

    def _zbuduj_zle_dlugi(self) -> Karta:
        """Ulga z art. 18f CIT: program wskazuje rozrachunki, człowiek potwierdza warunki i wpisuje."""
        self._etykieta_zle_dlugi = QLabel("")
        self._etykieta_zle_dlugi.setProperty("rola", "podpis")
        self._etykieta_zle_dlugi.setWordWrap(True)
        self._pole_zle_dlugi = QLineEdit()
        self._pole_zle_dlugi.setPlaceholderText("numer rozrachunku")
        self._pole_zle_dlugi.textChanged.connect(self._ustaw_stan_zle_dlugi)
        self._potwierdzenie_zle_dlugi = PoleWyboruZawijane(
            "Potwierdzam warunki z art. 18f ust. 9, 10 i 18 ustawy o CIT"
        )
        self._potwierdzenie_zle_dlugi.toggled.connect(self._ustaw_stan_zle_dlugi)
        self._pole_koszt_zle_dlugi = QLineEdit()
        self._pole_koszt_zle_dlugi.setPlaceholderText(
            "koszt z faktury zakupu w złotych, np. 1000,00 (dla dłużnika; puste dla należności)"
        )
        self._pole_zlozenie_zle_dlugi = QLineEdit()
        self._pole_zlozenie_zle_dlugi.setPlaceholderText(
            "dzień złożenia zeznania RRRR-MM-DD (tylko gdy wpłata po końcu okresu)"
        )
        self._przycisk_zle_dlugi = QPushButton("Ujmij korektę z art. 18f")
        self._przycisk_zle_dlugi.setEnabled(False)
        self._przycisk_zle_dlugi.clicked.connect(self._ujmij_zly_dlug)
        self._przycisk_odswiez_zle_dlugi = QPushButton("Odśwież")
        self._przycisk_odswiez_zle_dlugi.clicked.connect(self.odswiez_zle_dlugi)
        self._etykieta_zle_dlugi_stan = QLabel("")
        self._etykieta_zle_dlugi_stan.setProperty("rola", "podpis")
        self._etykieta_zle_dlugi_stan.setWordWrap(True)

        wiersz_przycisk = QHBoxLayout()
        wiersz_przycisk.addWidget(self._przycisk_odswiez_zle_dlugi)
        wiersz_przycisk.addStretch(1)
        wiersz_przycisk.addWidget(self._przycisk_zle_dlugi)

        karta = Karta("Ulga na złe długi (art. 18f CIT)")
        karta.dodaj(self._etykieta_zle_dlugi)
        karta.dodaj(self._pole_zle_dlugi)
        karta.dodaj(self._potwierdzenie_zle_dlugi)
        karta.dodaj(self._pole_koszt_zle_dlugi)
        karta.dodaj(self._pole_zlozenie_zle_dlugi)
        karta.uklad.addLayout(wiersz_przycisk)
        karta.dodaj(self._etykieta_zle_dlugi_stan)
        return karta

    def odswiez_zle_dlugi(self) -> None:
        # Bez nakładki: lista ulgi ładuje się razem z ewidencją i nie może zasłonić jej własnego ładowania.
        self._przycisk_odswiez_zle_dlugi.setEnabled(False)
        self._kontekst.wyslij(
            self._watek, _POL_ZLE_DLUGI_LISTA, polecenia.pobierz_kandydatow_zlych_dlugow
        )

    def _pokaz_zle_dlugi(self, kandydaci: object) -> None:
        self._przycisk_odswiez_zle_dlugi.setEnabled(True)
        lista = list(kandydaci)  # type: ignore[call-overload]
        if not lista:
            self._etykieta_zle_dlugi.setText("Brak rozrachunków, przy których ulga czeka na wpis.")
        else:
            self._etykieta_zle_dlugi.setText(
                "\n".join(
                    f"rozrachunek {k.rozrachunek_id}: {k.rodzaj}, NIP {k.kontrahent_nip}, "
                    f"{polecenia.kwota_zlego_dlugu_tekst(k)}, 90. dzień {k.dzien_90.isoformat()}, etap {k.etap}"
                    for k in lista
                )
            )
        self._ustaw_stan_zle_dlugi()

    def _ustaw_stan_zle_dlugi(self, *_: object) -> None:
        self._przycisk_zle_dlugi.setEnabled(
            self._pole_zle_dlugi.text().strip().isdigit()
            and self._potwierdzenie_zle_dlugi.isChecked()
        )

    @staticmethod
    def _zlozenie_z_pola(napis: str) -> date | None:
        """Dzień złożenia zeznania z pola; pusty albo zły napis to brak, a usługa odmawia, gdy go potrzebuje."""
        try:
            return date.fromisoformat(napis.strip())
        except ValueError:
            return None

    def _ujmij_zly_dlug(self) -> None:
        self._przycisk_zle_dlugi.setEnabled(False)
        self._zaslona.pokaz("Ujmowanie ulgi z art. 18f…")
        polecenie = functools.partial(
            polecenia.ujmij_zly_dlug,
            rozrachunek_id=int(self._pole_zle_dlugi.text().strip()),
            potwierdzam_warunki=self._potwierdzenie_zle_dlugi.isChecked(),
            koszt_tekst=self._pole_koszt_zle_dlugi.text(),
            zlozenie_zeznania=self._zlozenie_z_pola(self._pole_zlozenie_zle_dlugi.text()),
        )
        self._kontekst.wyslij(
            self._watek, _POL_ZLE_DLUGI, polecenie, opis="Ulga na złe długi (art. 18f)"
        )

    def _zbuduj_korekte(self) -> Karta:
        self._etykieta_okres_korekty = QLabel("")
        self._etykieta_okres_korekty.setProperty("rola", "podpis")
        self._etykieta_okres_korekty.setWordWrap(True)

        self._wybor_rodzaju = QComboBox()
        self._wybor_rodzaju.addItem(_NAPIS_WYBIERZ, None)
        for rodzaj, napis in polecenia.WYBORY_RODZAJU_ROZNICY_CIT.items():
            self._wybor_rodzaju.addItem(napis, rodzaj)
        self._wybor_rodzaju.currentIndexChanged.connect(self._rodzaj_zmieniony)

        self._pole_roznica_data = QLineEdit()
        self._pole_roznica_data.setPlaceholderText("RRRR-MM-DD")
        self._pole_roznica_kwota = QLineEdit()
        self._pole_roznica_kwota.setPlaceholderText("np. 1769,70")
        self._pole_dra = QLineEdit()
        self._pole_dra.setPlaceholderText("RRRR-MM")
        self._wybor_charakteru = QComboBox()
        self._wybor_charakteru.addItem("— bez —", "")
        self._wybor_charakteru.addItem("trwale zwolniony (K_1)", "trwaly")
        self._wybor_charakteru.addItem("niepodlegający w roku bieżącym (K_2)", "przejsciowy")
        self._pole_rok_ujecia = QLineEdit()
        self._pole_rok_ujecia.setPlaceholderText("RRRR (koszt ujęty w księgach lat ubiegłych, K_6)")
        self._pole_roznica_opis = QLineEdit()
        self._pole_roznica_podstawa = QLineEdit()
        self._pole_dekret_odpisu = QLineEdit()
        self._pole_dekret_odpisu.setPlaceholderText("np. 123 (tylko nkup z odpisu samochodu)")
        self._potwierdzenie_inny_koszt = PoleWyboruZawijane("To inny koszt niż limit odpisu samochodu")
        self._potwierdzenie_inny_koszt.setToolTip(
            "Nkup bez numeru dekretu w okresie z odpisem samochodu osobowego: zaznacz, gdy to inny koszt. "
            "Z numerem dekretu odpisu pole zostaje puste, bo wpis jest wtedy limitem."
        )
        self._pola_korekty = (
            self._pole_roznica_data,
            self._pole_roznica_kwota,
            self._pole_dra,
            self._pole_roznica_opis,
            self._pole_roznica_podstawa,
            self._pole_rok_ujecia,
            self._pole_dekret_odpisu,
        )
        for pole in self._pola_korekty:
            pole.textChanged.connect(self._pola_korekty_zmienione)

        wiersz_rodzaj = QHBoxLayout()
        wiersz_rodzaj.addWidget(QLabel("Rodzaj:"))
        wiersz_rodzaj.addWidget(self._wybor_rodzaju, 1)

        wiersz_dane = QHBoxLayout()
        for etykieta, pole in (
            ("Data ujęcia:", self._pole_roznica_data),
            ("Kwota (zł):", self._pole_roznica_kwota),
            ("DRA (tylko nkup składek płatnika):", self._pole_dra),
        ):
            wiersz_dane.addWidget(QLabel(etykieta))
            wiersz_dane.addWidget(pole, 1)

        wiersz_opis = RzadZawijany()
        for etykieta, kontrolka in (
            ("Opis:", self._pole_roznica_opis),
            ("Podstawa prawna:", self._pole_roznica_podstawa),
            ("Charakter przychodu niepodatkowego:", self._wybor_charakteru),
            ("Rok ujęcia w księgach (K_6):", self._pole_rok_ujecia),
            ("Numer dekretu odpisu:", self._pole_dekret_odpisu),
        ):
            wiersz_opis.addWidget(QLabel(etykieta))
            wiersz_opis.addWidget(kontrolka, 1)

        self._przycisk_dodaj_roznice = QPushButton("Ujmij korektę")
        self._przycisk_dodaj_roznice.setEnabled(False)
        self._przycisk_dodaj_roznice.clicked.connect(self._ujmij_korekte)
        wiersz_przycisk = QHBoxLayout()
        wiersz_przycisk.addStretch(1)
        wiersz_przycisk.addWidget(self._przycisk_dodaj_roznice)
        self._przycisk_nkup_samochodu = QPushButton("Nkup z limitu samochodu…")
        self._przycisk_nkup_samochodu.setEnabled(False)
        self._przycisk_nkup_samochodu.clicked.connect(self._ujmij_nkup_samochodu)
        wiersz_przycisk.addWidget(self._przycisk_nkup_samochodu)

        self._etykieta_roznica_stan = QLabel("")
        self._etykieta_roznica_stan.setProperty("rola", "podpis")
        self._etykieta_roznica_stan.setWordWrap(True)

        karta = Karta("Korekta dochodu podatkowego (ręcznie)")
        karta.dodaj(self._etykieta_okres_korekty)
        karta.uklad.addLayout(wiersz_rodzaj)
        karta.uklad.addLayout(wiersz_dane)
        karta.uklad.addLayout(wiersz_opis)
        karta.dodaj(self._potwierdzenie_inny_koszt)
        karta.uklad.addLayout(wiersz_przycisk)
        karta.dodaj(self._etykieta_roznica_stan)
        return karta

    def _rodzaj_zmieniony(self, _indeks: int) -> None:
        self._ustaw_stan_korekty()

    def _pola_korekty_zmienione(self, _tekst: str) -> None:
        self._ustaw_stan_korekty()

    def _wybrany_rodzaju(self) -> str | None:
        klucz = self._wybor_rodzaju.currentData()
        return klucz if isinstance(klucz, str) else None

    def _ustaw_stan_korekty(self) -> None:
        """Przycisk działa przy znanym okresie, wybranym rodzaju i wypełnionych polach. Pustego pola nie
        uzupełnia program: data, kwota i podstawa trafiają do ewidencji. DRA nie jest wymagane: puste przy
        nkup to nkup bez DRA, a nie brak danych. Brak treści w polu to brak przycisku, a nie domyślna wartość."""
        rodzaj = self._wybrany_rodzaju()
        okres = self._okres_roznice_id is not None
        self._pole_dra.setEnabled(rodzaj == "nkup")
        self._pole_dekret_odpisu.setEnabled(rodzaj == "nkup")
        self._potwierdzenie_inny_koszt.setVisible(rodzaj == "nkup")
        if rodzaj != "nkup":
            # Schowane pole nie może zostać zaznaczone, bo usługa odmówiłaby potwierdzenia przy innym rodzaju.
            self._potwierdzenie_inny_koszt.setChecked(False)
        pola = [self._pole_roznica_data, self._pole_roznica_kwota, self._pole_roznica_opis, self._pole_roznica_podstawa]
        wypelnione = all(pole.text().strip() for pole in pola)
        self._przycisk_dodaj_roznice.setEnabled(okres and rodzaj is not None and wypelnione)
        self._przycisk_nkup_samochodu.setEnabled(okres)

    def _ustaw_stan_usuwania(self) -> None:
        wiersz = self._tabela_roznice.currentRow()
        zaznaczony = 0 <= wiersz < len(self._wiersze_roznic)
        self._przycisk_usun_roznice.setEnabled(zaznaczony)
        self._przycisk_uzupelnij_roznice.setEnabled(zaznaczony and bool(self._wiersze_roznic[wiersz].czego_brakuje))

    def _ujmij_nkup_samochodu(self) -> None:
        """Pola kosztu samochodu pytane po kolei: leasing (pkt 49a) wymaga danych samochodu,
        używanie (pkt 51) tylko kwoty. Odmowę usługi pokazuje okno przez router błędów."""
        okres_id = self._okres_roznice_id
        if okres_id is None:
            return
        rodzaj, ok = QInputDialog.getItem(
            self, "Nkup z limitu samochodu", "Rodzaj kosztu", ["leasing", "uzywanie"], 0, False
        )
        if not ok:
            return
        odpowiedzi: dict[str, str] = {"naped": "", "emisja_co2_tekst": "", "wartosc_tekst": "", "czesc_tekst": ""}
        pytania = [("data_tekst", "Data ujęcia (RRRR-MM-DD)"), ("kwota_tekst", "Koszt: netto z VAT nieodliczonym (zł)"),
                   ("opis", "Opis")]
        if rodzaj == "leasing":
            pytania += [("wartosc_tekst", "Wartość samochodu z VAT nieodliczonym (zł)"),
                        ("czesc_tekst", "Część opłaty objęta limitem (zł)")]
        for klucz, pytanie in pytania:
            tekst, ok = QInputDialog.getText(self, "Nkup z limitu samochodu", pytanie)
            if not ok:
                return
            odpowiedzi[klucz] = tekst.strip()
        if rodzaj == "leasing":
            naped, ok = QInputDialog.getItem(
                self, "Nkup z limitu samochodu", "Rodzaj napędu",
                ["spalinowy", "elektryczny", "wodorowy"], 0, False,
            )
            if not ok:
                return
            odpowiedzi["naped"] = naped
            co2, ok = QInputDialog.getText(
                self, "Nkup z limitu samochodu", "Emisja CO2 silnika w g/km (spalinowy)"
            )
            if not ok:
                return
            odpowiedzi["emisja_co2_tekst"] = co2.strip()
        self._przycisk_nkup_samochodu.setEnabled(False)
        self._zaslona.pokaz("Ujmowanie nkup z limitu…")
        polecenie = functools.partial(
            polecenia.ujmij_koszt_samochodu,
            okres_obrotowy_id=okres_id,
            rodzaj=rodzaj,
            kwota_tekst=odpowiedzi["kwota_tekst"],
            data_tekst=odpowiedzi["data_tekst"],
            opis=odpowiedzi["opis"],
            naped=odpowiedzi["naped"] or None,
            emisja_co2_tekst=odpowiedzi["emisja_co2_tekst"],
            wartosc_tekst=odpowiedzi["wartosc_tekst"],
            czesc_tekst=odpowiedzi["czesc_tekst"],
        )
        self._kontekst.wyslij(
            self._watek, _POL_NKUP_SAMOCHODU, polecenie, opis=f"Nkup z limitu samochodu ({rodzaj})"
        )

    def _ujmij_korekte(self) -> None:
        okres_id = self._okres_roznice_id
        rodzaj = self._wybrany_rodzaju()
        if okres_id is None or rodzaj is None:
            return
        rok_tekst = self._pole_rok_ujecia.text().strip()
        if rok_tekst and not rok_tekst.isdigit():
            QMessageBox.warning(self, "Korekta dochodu", "Rok ujęcia w księgach ma postać RRRR.")
            return
        # Numer dekretu wiąże się tylko z nkup, tak jak DRA: przy innym rodzaju pole jest wyłączone i nie idzie.
        dekret_tekst = self._pole_dekret_odpisu.text().strip() if rodzaj == "nkup" else ""
        if dekret_tekst and not (dekret_tekst.isascii() and dekret_tekst.isdigit() and int(dekret_tekst) > 0):
            QMessageBox.warning(self, "Korekta dochodu", "Numer dekretu odpisu ma być liczbą dodatnią albo pusty.")
            return
        dekret_id = int(dekret_tekst) if dekret_tekst else None
        self._przycisk_dodaj_roznice.setEnabled(False)
        self._zaslona.pokaz("Ujmowanie korekty…")
        # `opis` w `wyslij` to etykieta operacji, a `opis` korekty idzie do adaptera. Adapter
        # wiążemy przez `partial`, żeby oba opisy nie zderzyły się na jednym argumencie.
        polecenie = functools.partial(
            polecenia.dodaj_roznice_cit,
            okres_obrotowy_id=okres_id,
            data_tekst=self._pole_roznica_data.text().strip(),
            rodzaj=rodzaj,
            kwota_tekst=self._pole_roznica_kwota.text().strip(),
            opis=self._pole_roznica_opis.text().strip(),
            podstawa_prawna=self._pole_roznica_podstawa.text().strip(),
            dra=self._pole_dra.text().strip() if rodzaj == "nkup" else "",
            dzisiaj=date.today(),
            charakter=str(self._wybor_charakteru.currentData() or "") or None,
            rok_ujecia_w_ksiegach=int(rok_tekst) if rok_tekst else None,
            dekret_id=dekret_id,
            inny_koszt_niz_limit_samochodu=self._potwierdzenie_inny_koszt.isChecked(),
        )
        self._kontekst.wyslij(
            self._watek, _POL_ROZNICA_DODAJ, polecenie, opis=f"Korekta dochodu: {rodzaj}"
        )

    def _pokaz_korekte(self, id_roznicy: object) -> None:
        dra = self._pole_dra.text().strip()
        if self._wybrany_rodzaju() == "nkup" and dra:
            tekst = f"Ujęto nkup (różnica nr {id_roznicy}) i związano go z DRA {dra}."
        elif self._wybrany_rodzaju() == "nkup":
            tekst = f"Ujęto nkup (różnica nr {id_roznicy})."
        else:
            tekst = f"Ujęto korektę (różnica nr {id_roznicy})."
        self._etykieta_roznica_stan.setText(tekst)
        for pole in self._pola_korekty:
            pole.clear()
        self._wybor_rodzaju.setCurrentIndex(0)
        self._wybor_charakteru.setCurrentIndex(0)
        self._potwierdzenie_inny_koszt.setChecked(False)
        self._ustaw_stan_korekty()
        self.odswiez_roznice()

    def _uzupelnij_roznice(self) -> None:
        """Odpowiedź na wpis sprzed migracji 0336: charakter przychodu, rok ujęcia kosztu albo koszt nieujęty, jedna wartość.
        Ta sama funkcja co CLI `cit roznica uzupelnij` i strona. Po zapisie odpowiedzi nie podmienia się, więc
        pytanie idzie przed zapisem; odmowa wraca pod przyciskiem."""
        wiersz = self._tabela_roznice.currentRow()
        if not 0 <= wiersz < len(self._wiersze_roznic):
            return
        korekta = self._wiersze_roznic[wiersz]
        if not korekta.czego_brakuje:
            return
        charakter = ""
        rok = ""
        nieujety = False
        if korekta.czego_brakuje == "charakter":
            wybor = _wybierz_z_listy(
                self,
                "Charakter przychodu niepodatkowego",
                f"Korekta nr {korekta.id} ({korekta.kwota} zł). Czy przychód jest trwale zwolniony (K_1), "
                "czy niepodlegający opodatkowaniu w roku bieżącym (K_2)?",
                {"trwaly": "trwale zwolniony (K_1)", "przejsciowy": "niepodlegający opodatkowaniu w roku bieżącym (K_2)"},
            )
            if wybor is None:
                return
            charakter = wybor
        else:
            wybor = _wybierz_z_listy(
                self,
                "Koszt spoza ksiąg",
                f"Korekta nr {korekta.id} ({korekta.kwota} zł). Czy koszt jest ujęty w księgach lat ubiegłych (K_6), "
                "czy nieujęty w księgach tego okresu (K_8)?",
                {"rok": "ujęty w księgach lat ubiegłych (K_6), podam rok", "nieujety": "nieujęty w księgach (K_8)"},
            )
            if wybor is None:
                return
            if wybor == "nieujety":
                nieujety = True
            else:
                tekst, zatwierdzono = QInputDialog.getText(
                    self, "Rok ujęcia w księgach", f"Korekta nr {korekta.id} ({korekta.kwota} zł). Rok ujęcia kosztu w księgach lat ubiegłych (RRRR):"
                )
                if not zatwierdzono:
                    return
                rok = tekst.strip()
        odpowiedz = QMessageBox.question(
            self,
            "Zapisać odpowiedź?",
            "Odpowiedzi nie da się później podmienić. Zapis zmienia tylko ten wpis i zostaje w dzienniku.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._przycisk_uzupelnij_roznice.setEnabled(False)
        self._zaslona.pokaz("Zapisywanie odpowiedzi…")
        polecenie = functools.partial(
            polecenia.uzupelnij_roznice_cit,
            roznica_id=korekta.id,
            charakter_tekst=charakter,
            rok_tekst=rok,
            nieujety_w_ksiegach=nieujety,
        )
        self._kontekst.wyslij(
            self._watek, _POL_ROZNICA_UZUPELNIJ, polecenie, opis=f"Odpowiedź na korektę nr {korekta.id}"
        )

    def _usun_roznice(self) -> None:
        """Usunięcie zaznaczonej korekty po pytaniu z domyślną odpowiedzią „Nie”. Ta sama funkcja co CLI
        `cit roznica usun` i strona; odmowa wraca pod przyciskiem."""
        wiersz = self._tabela_roznice.currentRow()
        if not 0 <= wiersz < len(self._wiersze_roznic):
            return
        korekta = self._wiersze_roznic[wiersz]
        odpowiedz = QMessageBox.question(
            self,
            "Usunąć korektę?",
            f"Korekta nr {korekta.id} ({korekta.rodzaj}, {korekta.kwota} zł, ujęta {korekta.data_ujecia}) "
            "zniknie z ewidencji różnic, a dochód podatkowy okresu policzy się bez niej.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._przycisk_usun_roznice.setEnabled(False)
        self._zaslona.pokaz("Usuwanie korekty…")
        polecenie = functools.partial(polecenia.usun_roznice_cit, roznica_id=korekta.id)
        self._kontekst.wyslij(
            self._watek, _POL_ROZNICA_USUN, polecenie, opis=f"Usunięcie korekty nr {korekta.id}"
        )

    def odswiez_roznice(self) -> None:
        self._przycisk_odswiez_roznice.setEnabled(False)
        self._zaslona.pokaz("Wczytywanie ewidencji różnic…")
        polecenie = functools.partial(
            polecenia.pobierz_roznice_cit, okres_obrotowy_id=self._okres_roznice_id
        )
        self._kontekst.wyslij(self._watek, _POL_ROZNICE, polecenie)
        self.odswiez_zle_dlugi()

    def _pokaz_roznice(self, dane: DaneRoznicCit) -> None:
        self._wiersze_roznic = dane.wiersze
        self._ustaw_stan_korekty()
        if not dane.okres_nazwa:
            wybierz = self._lista_okresow_roznice.count() > 1
            self._etykieta_okres_korekty.setText(
                _WYBIERZ_OKRES_ROZNICE
                if wybierz
                else "Korekta wymaga okresu obrotowego: zakłada go polecenie `ksiegi okres otworz`."
            )
            # Gdy okresy są, a żaden nie wybrany, pusty stan nie może mówić, że okresu nie ma.
            self._pusty_roznice.ustaw(
                stan=STAN_INFORMACJA,
                ilustracja="pusty-dokumenty",
                naglowek="Nie wybrano okresu obrotowego" if wybierz else "Nie ma żadnego okresu obrotowego",
                opis=_WYBIERZ_OKRES_ROZNICE if wybierz else _BRAK_OKRESU_ROZNICE,
            )
            self._etykieta_okres_roznice.setText("Okres obrotowy: —")
            self._etykieta_roznice_puste.setVisible(False)
            self._stos_roznice.setCurrentWidget(self._pusty_roznice)
            self._ustaw_stan_usuwania()
            return
        self._etykieta_okres_korekty.setText(
            f"Korekty wiążą się z okresem obrotowym: {dane.okres_nazwa}"
        )
        self._etykieta_okres_roznice.setText(f"Okres obrotowy: {dane.okres_nazwa}")
        _wypelnij_roznice(self._tabela_roznice, dane.wiersze)
        self._etykieta_roznice_puste.setVisible(not dane.wiersze)
        self._stos_roznice.setCurrentWidget(self._tabela_roznice)

    # --- zakładka Zaliczka ------------------------------------------------

    def _zbuduj_zaliczka(self) -> QWidget:
        self._pole_miesiac = QLineEdit()
        self._pole_miesiac.setPlaceholderText("RRRR-MM")
        self._pole_miesiac.textChanged.connect(self._miesiac_zmieniony)

        self._przycisk_zaliczka = QPushButton("Policz zaliczkę")
        self._przycisk_zaliczka.setEnabled(False)
        self._przycisk_zaliczka.clicked.connect(self._policz_zaliczke)

        wiersz_miesiac = QHBoxLayout()
        etykieta_miesiac = QLabel("Miesiąc (RRRR-MM):")
        wiersz_miesiac.addWidget(etykieta_miesiac)
        wiersz_miesiac.addWidget(self._pole_miesiac, 1)
        wiersz_miesiac.addWidget(self._przycisk_zaliczka)

        # Stan pusty zakładki: spółka bez
        # kartoteki podatkowej klikała „Policz zaliczkę" i dostawała
        # WYJĄTEK z warstwy usług (odmowa `podatki.profil_cit_nieustalony`), bez
        # drogi wyjścia w oknie. Teraz dostaje to samo zdanie, co
        # zakładka „Profil", z dosłownym poleceniem naprawczym — a
        # przyciski są wyszarzone z tym zdaniem w podpowiedzi.
        self._etykieta_brak_profilu = QLabel(_brak_profilu())
        self._etykieta_brak_profilu.setProperty("rola", "podpis")
        self._etykieta_brak_profilu.setWordWrap(True)
        self._etykieta_brak_profilu.setVisible(False)

        self._panel_zaliczka = PanelSzczegolow()

        karta_zaliczka = Karta("Zaliczka narastająco")
        karta_zaliczka.uklad.addLayout(wiersz_miesiac)
        karta_zaliczka.dodaj(self._etykieta_brak_profilu)
        karta_zaliczka.dodaj(self._panel_zaliczka)

        # Okres obrotowy zestawienia rocznego BEZ wartości początkowej —
        # patrz `_NAPIS_OKRES_PUSTY`. `userData` pozycji niesie
        # `okres_id`, który idzie wprost do adaptera; pozycja pusta niesie
        # `None`, więc „nie wybrano" jest tu odpowiedzią, a nie brakiem
        # do zapełnienia ostatnim okresem.
        self._lista_okresow = QComboBox()
        self._lista_okresow.addItem(_NAPIS_OKRES_PUSTY, None)
        self._lista_okresow.currentIndexChanged.connect(self._okres_zmieniony)

        self._przycisk_roczne = QPushButton("Pobierz zestawienie roczne")
        self._przycisk_roczne.setEnabled(False)
        self._przycisk_roczne.clicked.connect(self._pobierz_roczne)
        self._przycisk_wydruk_roczne = QPushButton("Zapisz wydruk zestawienia (.md)")
        self._przycisk_wydruk_roczne.setObjectName("cit_wydruk_roczne_przycisk")
        self._przycisk_wydruk_roczne.setEnabled(False)
        self._przycisk_wydruk_roczne.clicked.connect(self._zapisz_wydruk_roczne)
        self._panel_roczne = PanelSzczegolow()
        self._tabela_roczne = _nowa_tabela(_NAGLOWKI_ROCZNE, kolumna_rozciagliwa=1)

        naglowek_roczne = RzadZawijany()
        tytul_roczne = QLabel("Zestawienie roczne (dane do CIT-8)")
        tytul_roczne.setProperty("rola", "naglowek-karty")
        naglowek_roczne.addWidget(tytul_roczne)
        naglowek_roczne.addWidget(QLabel("Okres obrotowy:"))
        naglowek_roczne.addWidget(self._lista_okresow, 1)
        naglowek_roczne.addWidget(self._przycisk_roczne)
        naglowek_roczne.addWidget(self._przycisk_wydruk_roczne)

        etykieta_roczne_zakres = QLabel(
            "To NIE jest deklaracja CIT-8 — program nie wytwarza pliku "
            "deklaracji, tylko dane, z których właściciel ją wypełnia."
        )
        etykieta_roczne_zakres.setProperty("rola", "podpis")
        etykieta_roczne_zakres.setWordWrap(True)

        karta_roczne = Karta()
        karta_roczne.uklad.addLayout(naglowek_roczne)
        karta_roczne.dodaj(etykieta_roczne_zakres)
        karta_roczne.dodaj(self._panel_roczne)
        karta_roczne.dodaj(self._tabela_roczne, 1)

        widok = QWidget()
        uklad = QVBoxLayout(widok)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.setSpacing(styl.ODSTEP_L)
        uklad.addWidget(karta_zaliczka)
        uklad.addWidget(self._zbuduj_zaliczki_bez_okresu())
        uklad.addWidget(self._zbuduj_formularz_wplaty_cit())
        uklad.addWidget(self._zbuduj_stawke())
        uklad.addWidget(karta_roczne, 1)
        return widok

    def _zbuduj_stawke(self) -> Karta:
        """Warunki stawki 9%. Program nie zgaduje odpowiedzi: dopóki któreś z trzech
        pytań nie ma wyboru albo nie wybrano okresu, przycisk nie działa."""
        self._wybory_stawki: dict[str, QComboBox] = {}
        wiersz_pytania = RzadZawijany()
        for klucz, etykieta in _PYTANIA_STAWKI:
            pole = QComboBox()
            pole.addItem("— wybierz —", None)
            pole.addItem("nie", False)
            pole.addItem("tak", True)
            pole.currentIndexChanged.connect(self._stawka_zmieniona)
            self._wybory_stawki[klucz] = pole
            wiersz_pytania.addWidget(QLabel(etykieta))
            wiersz_pytania.addWidget(pole, 1)

        self._przycisk_stawka = QPushButton("Potwierdź warunki")
        self._przycisk_stawka.setEnabled(False)
        self._przycisk_stawka.clicked.connect(self._potwierdz_stawke)
        wiersz_przycisk = QHBoxLayout()
        wiersz_przycisk.addStretch(1)
        wiersz_przycisk.addWidget(self._przycisk_stawka)

        self._etykieta_stawka = QLabel("")
        self._etykieta_stawka.setProperty("rola", "podpis")
        self._etykieta_stawka.setWordWrap(True)

        opis = QLabel(
            f"Stawka {_procent_stawki(rejestr_regul.CIT_STAWKA_OBNIZONA)}% przysługuje, gdy nie ma wyłączeń z ust. 1a i 1c ani zysków "
            "kapitałowych, a przychód roku mieści się w limicie. Bez potwierdzenia "
            f"program nie liczy stawki {_procent_stawki(rejestr_regul.CIT_STAWKA_OBNIZONA)}%."
        )
        opis.setProperty("rola", "podpis")
        opis.setWordWrap(True)

        karta = Karta(f"Warunki stawki {_procent_stawki(rejestr_regul.CIT_STAWKA_OBNIZONA)}%")
        karta.dodaj(opis)
        karta.uklad.addLayout(wiersz_pytania)
        karta.uklad.addLayout(wiersz_przycisk)
        karta.dodaj(self._etykieta_stawka)

        self._przycisk_kurs_38ae = QPushButton("Pobierz kurs NBP do progu art. 38ae")
        self._przycisk_kurs_38ae.setEnabled(False)
        self._przycisk_kurs_38ae.clicked.connect(self._pobierz_kurs_38ae)
        self._etykieta_kurs_38ae = QLabel("")
        self._etykieta_kurs_38ae.setProperty("rola", "podpis")
        self._etykieta_kurs_38ae.setWordWrap(True)
        wiersz_kursu = QHBoxLayout()
        wiersz_kursu.addStretch(1)
        wiersz_kursu.addWidget(self._przycisk_kurs_38ae)
        karta.uklad.addLayout(wiersz_kursu)
        karta.dodaj(self._etykieta_kurs_38ae)
        return karta

    def _stawka_zmieniona(self, _indeks: int) -> None:
        self._ustaw_stan_stawki()

    def _ustaw_stan_stawki(self, zajety: bool = False) -> None:
        wybrane = all(pole.currentData() is not None for pole in self._wybory_stawki.values())
        self._przycisk_stawka.setEnabled(
            not zajety and wybrane and self._wybrany_okres_id() is not None
        )

    def _potwierdz_stawke(self) -> None:
        okres_id = self._wybrany_okres_id()
        if okres_id is None:
            return
        odpowiedzi = {
            klucz: pole.currentData() is True for klucz, pole in self._wybory_stawki.items()
        }
        self._ustaw_stan_stawki(zajety=True)
        self._zaslona.pokaz(f"Zapisywanie warunków stawki {_procent_stawki(rejestr_regul.CIT_STAWKA_OBNIZONA)}% i kursu NBP…")
        polecenie = functools.partial(
            polecenia.potwierdz_stawke_cit,
            okres_id=okres_id,
            ust_1a=odpowiedzi["ust_1a"],
            ust_1c=odpowiedzi["ust_1c"],
            zyski_kapitalowe=odpowiedzi["zyski_kapitalowe"],
        )
        self._kontekst.wyslij(
            self._watek, _POL_STAWKA, polecenie, opis=f"Warunki stawki {_procent_stawki(rejestr_regul.CIT_STAWKA_OBNIZONA)}% okresu {okres_id}"
        )

    def _odczytaj_stawke(self) -> None:
        okres_id = self._wybrany_okres_id()
        if okres_id is None:
            self._etykieta_stawka.setText("")
            return
        polecenie = functools.partial(polecenia.pobierz_potwierdzenie_stawki_cit, okres_id=okres_id)
        self._kontekst.wyslij(self._watek, _POL_STAWKA, polecenie)

    def _pokaz_stawke(self, dane: DanePotwierdzeniaStawkiCit | None) -> None:
        if dane is None:
            self._etykieta_stawka.setText(
                f"Okres nie ma potwierdzenia warunków stawki {_procent_stawki(rejestr_regul.CIT_STAWKA_OBNIZONA)}%. Bez niego program nie liczy stawki {_procent_stawki(rejestr_regul.CIT_STAWKA_OBNIZONA)}%."
            )
            return
        self._etykieta_stawka.setText(
            f"Potwierdzone: ust. 1a {'tak' if dane.ust_1a else 'nie'}, ust. 1c "
            f"{'tak' if dane.ust_1c else 'nie'}, zyski kapitałowe "
            f"{'tak' if dane.zyski_kapitalowe else 'nie'}. Kurs EUR z dnia "
            f"{dane.dzien_kursu}: {dane.kurs} (tabela {dane.tabela})."
        )

    def _pobierz_kurs_38ae(self) -> None:
        okres_id = self._wybrany_okres_id()
        if okres_id is None:
            return
        self._przycisk_kurs_38ae.setEnabled(False)
        self._zaslona.pokaz("Pobieranie kursu NBP…")
        polecenie = functools.partial(polecenia.zapisz_kurs_roku_art38ae_cit, okres_id=okres_id)
        self._kontekst.wyslij(
            self._watek,
            _POL_KURS_38AE,
            polecenie,
            opis=f"Kurs NBP do progu art. 38ae okresu {okres_id}",
        )

    def _miesiac_zmieniony(self, tekst: str) -> None:
        self._ustaw_stan_przyciskow_zaliczki()

    def _wyczysc_warunki_stawki(self) -> None:
        """Odpowiedzi o warunkach stawki 9% i napis kursu art. 38ae należą do okresu albo podmiotu, który je
        potwierdził. Po zmianie okresu zostawałyby pod innym rokiem, a „Potwierdź warunki” zapisałby je dla niego."""
        for pole in self._wybory_stawki.values():
            pole.setCurrentIndex(0)
        self._etykieta_kurs_38ae.setText("")
        self._etykieta_stawka.setText("")

    def _okres_zmieniony(self, numer: int) -> None:
        self._wyczysc_warunki_stawki()
        self._ustaw_stan_przyciskow_zaliczki()
        self._ustaw_stan_stawki()
        self._przycisk_kurs_38ae.setEnabled(self._wybrany_okres_id() is not None)
        self._odczytaj_stawke()

    @property
    def _okres_roznice_id(self) -> int | None:
        """Okres wybrany na liście Różnic. Formularz korekty i odczyt wiążą się z nim; `None`, dopóki
        właściciel nie wybierze okresu, więc formularz jest wyłączony."""
        dane = self._lista_okresow_roznice.currentData()
        return dane if isinstance(dane, int) else None

    def _okres_roznice_zmieniony(self, _numer: int) -> None:
        self._ustaw_stan_korekty()
        self.odswiez_roznice()

    def _wybrany_okres_id(self) -> int | None:
        dane = self._lista_okresow.currentData()
        return dane if isinstance(dane, int) else None

    def _ustaw_stan_przyciskow_zaliczki(self, zajety: bool = False) -> None:
        """Obie akcje zakładki „Zaliczka" naraz — jedna reguła, jedno
        miejsce.

        Bez kartoteki podatkowej (`_profil_obecny is False`) obie
        odmówiłyby w warstwie usług, więc ekran wyszarza je Z POWODEM,
        zamiast pozwolić kliknąć i pokazać wyjątek. `None` (nie
        pytaliśmy) NIE wyszarza niczego — to nie jest stwierdzony brak."""
        brak_profilu = self._profil_obecny is False
        powod = _brak_profilu() if brak_profilu else ""

        wolno_zaliczke = (
            not zajety and not brak_profilu and bool(self._pole_miesiac.text().strip())
        )
        self._przycisk_zaliczka.setEnabled(wolno_zaliczke)
        self._przycisk_zaliczka.setToolTip(powod)

        wolno_roczne = (
            not zajety and not brak_profilu and self._wybrany_okres_id() is not None
        )
        self._przycisk_roczne.setEnabled(wolno_roczne)
        self._przycisk_roczne.setToolTip(powod)
        self._przycisk_wydruk_roczne.setEnabled(wolno_roczne)
        self._przycisk_wydruk_roczne.setToolTip(powod)

        self._etykieta_brak_profilu.setVisible(brak_profilu)

    def odswiez_okresy(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_OKRESY, polecenia.pobierz_okresy_obrotowe)

    def _pokaz_okresy(self, wiersze: tuple[WierszOkresuObrotowego, ...]) -> None:
        wybrany = self._wybrany_okres_id()
        wybrany_roznice = self._okres_roznice_id
        for lista, okres_id in (
            (self._lista_okresow, wybrany),
            (self._lista_okresow_roznice, wybrany_roznice),
        ):
            lista.blockSignals(True)
            lista.clear()
            lista.addItem(_NAPIS_OKRES_PUSTY, None)
            for w in wiersze:
                lista.addItem(w.etykieta, w.okres_id)
            if okres_id is not None:
                numer = lista.findData(okres_id)
                if numer >= 0:
                    lista.setCurrentIndex(numer)
            lista.blockSignals(False)
        self._ustaw_stan_przyciskow_zaliczki()

    def _zbuduj_zaliczki_bez_okresu(self) -> Karta:
        """Zaliczki CIT za miesiąc dzielący granicę okresów, które czekają na wskazanie okresu. Lista i wskazanie
        idą przez te same funkcje co strona (`cit/zaliczka/okres`) i CLI `podatki wplata uzupelnij-okres`."""
        self._zaliczki_bez_okresu: tuple[ZaliczkaCitBezOkresu, ...] = ()
        self._wplata_okres_w_toku: int | None = None
        self._etykieta_zaliczki_bez_okresu = QLabel(_ZALICZKI_BEZ_OKRESU_CZYTANIE)
        self._etykieta_zaliczki_bez_okresu.setProperty("rola", "podpis")
        self._etykieta_zaliczki_bez_okresu.setWordWrap(True)
        self._tabela_zaliczek_bez_okresu = _nowa_tabela(_NAGLOWKI_ZALICZKI_BEZ_OKRESU, kolumna_rozciagliwa=None)
        self._tabela_zaliczek_bez_okresu.itemSelectionChanged.connect(self._zaliczka_zaznaczona)

        # Okres wybiera właściciel z listy tej wpłaty; pozycja „nie wybrano” jest pierwsza.
        self._lista_okresow_zaliczki = QComboBox()
        self._lista_okresow_zaliczki.addItem(_NAPIS_WYBIERZ, None)
        self._lista_okresow_zaliczki.currentIndexChanged.connect(self._ustaw_stan_wskazania_okresu)
        self._przycisk_wskaz_okres = QPushButton("Wskaż okres zaznaczonej wpłaty")
        self._przycisk_wskaz_okres.setEnabled(False)
        self._przycisk_wskaz_okres.clicked.connect(self._wskaz_okres_zaliczki)
        wiersz_okres = QHBoxLayout()
        wiersz_okres.addWidget(QLabel("Okres obrotowy:"))
        wiersz_okres.addWidget(self._lista_okresow_zaliczki, 1)
        wiersz_okres.addWidget(self._przycisk_wskaz_okres)

        opis = QLabel(_ZALICZKI_BEZ_OKRESU_OPIS)
        opis.setProperty("rola", "podpis")
        opis.setWordWrap(True)

        karta = Karta("Zaliczki CIT czekające na okres obrotowy")
        karta.dodaj(opis)
        karta.dodaj(self._etykieta_zaliczki_bez_okresu)
        karta.dodaj(self._tabela_zaliczek_bez_okresu, 1)
        karta.uklad.addLayout(wiersz_okres)
        return karta

    def _zbuduj_formularz_wplaty_cit(self) -> Karta:
        """Wpłata zaliczki CIT z ekranu CIT. Okres obrotowy pokazuje się tylko dla miesiąca, który dzieli granicę
        okresów; lista okresów przychodzi z adaptera, a zapis idzie tą samą funkcją co strona i CLI."""
        self._pole_okres_obrotowy_wplaty_cit = QComboBox()
        self._pole_okres_obrotowy_wplaty_cit.addItem("— bez wskazania —", None)
        self._pole_okres_obrotowy_wplaty_cit.setCurrentIndex(0)
        self._pole_okres_obrotowy_wplaty_cit.setVisible(False)
        self._etykieta_okres_obrotowy_wplaty_cit = QLabel("Okres obrotowy:")
        self._etykieta_okres_obrotowy_wplaty_cit.setVisible(False)

        self._pole_data_wplaty_cit = QLineEdit()
        self._pole_data_wplaty_cit.setPlaceholderText("RRRR-MM-DD (dzień przelewu)")
        self._pole_miesiac_wplaty_cit = QLineEdit()
        self._pole_miesiac_wplaty_cit.setPlaceholderText("RRRR-MM (za jaki miesiąc)")
        self._pole_miesiac_wplaty_cit.editingFinished.connect(
            lambda: self._odswiez_formularz_wplaty_cit(self._pole_miesiac_wplaty_cit.text().strip())
        )
        self._pole_kwota_wplaty_cit = QLineEdit()
        self._pole_kwota_wplaty_cit.setPlaceholderText("np. 1900,00")
        # Ta sama treść co na ekranie Podatki: po złożonym zeznaniu usługa odmawia bez tego potwierdzenia.
        self._potwierdzenie_zlozonego_wplaty = QCheckBox(
            "Wpłata jest przed złożeniem zeznania, a wpisuję ją z prawdziwą datą po potwierdzeniu "
            "(tej wpłaty nie da się potem usunąć)"
        )
        self._potwierdzenie_zlozonego_wplaty.setObjectName("wplata_cit_zlozone_bez_tej_wplaty")
        self._przycisk_zapisz_wplate_cit = QPushButton("Zapisz wpłatę zaliczki")
        self._przycisk_zapisz_wplate_cit.clicked.connect(self._zapisz_wplate_cit)

        formularz = QFormLayout()
        formularz.addRow("Data przelewu:", self._pole_data_wplaty_cit)
        formularz.addRow("Za okres:", self._pole_miesiac_wplaty_cit)
        formularz.addRow("Kwota:", self._pole_kwota_wplaty_cit)
        formularz.addRow("", self._potwierdzenie_zlozonego_wplaty)

        wiersz_okres = QHBoxLayout()
        wiersz_okres.addWidget(self._etykieta_okres_obrotowy_wplaty_cit)
        wiersz_okres.addWidget(self._pole_okres_obrotowy_wplaty_cit, 1)

        karta = Karta("Wpłata zaliczki CIT")
        karta.uklad.addLayout(formularz)
        karta.uklad.addLayout(wiersz_okres)
        karta.dodaj(self._przycisk_zapisz_wplate_cit)
        return karta

    def _zapisz_wplate_cit(self) -> None:
        """Zapis zaliczki CIT tą samą usługą co strona i CLI. Okres obrotowy idzie z listy, pusty wybór to
        brak wskazania, który usługa odrzuci, gdy miesiąc dzieli granicę okresów."""
        miesiac = self._pole_miesiac_wplaty_cit.text().strip()
        # Przycisk czeka na wynik: drugi klik w tym czasie zapisałby drugą zaliczkę.
        self._przycisk_zapisz_wplate_cit.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPIS_WPLATY_CIT,
            polecenia.zapisz_wplate,
            "zaliczka_cit",
            self._pole_data_wplaty_cit.text(),
            miesiac,
            self._pole_kwota_wplaty_cit.text(),
            "",
            opis=f"Zapis zaliczki CIT za {miesiac}",
            okres_obrotowy_id=self._pole_okres_obrotowy_wplaty_cit.currentData(),
            zlozone_bez_tej_wplaty=self._potwierdzenie_zlozonego_wplaty.isChecked(),
        )

    def _odswiez_formularz_wplaty_cit(self, miesiac: str) -> None:
        """Pokazuje wybór okresu tylko dla miesiąca z dwoma okresami; w pozostałych przypadkach pole jest ukryte."""
        self._kontekst.wyslij(
            self._watek, _POL_OKRESY_WPLATY_CIT, polecenia.okresy_zaliczki_cit_miesiaca, miesiac
        )

    def _pokaz_okresy_wplaty_cit(self, okresy: tuple[WierszOkresuObrotowego, ...]) -> None:
        self._pole_okres_obrotowy_wplaty_cit.clear()
        self._pole_okres_obrotowy_wplaty_cit.addItem("— bez wskazania —", None)
        for okres in okresy:
            self._pole_okres_obrotowy_wplaty_cit.addItem(okres.etykieta, okres.okres_id)
        self._pole_okres_obrotowy_wplaty_cit.setCurrentIndex(0)
        widoczne = bool(okresy)
        self._pole_okres_obrotowy_wplaty_cit.setVisible(widoczne)
        self._etykieta_okres_obrotowy_wplaty_cit.setVisible(widoczne)

    def odswiez_zaliczki_bez_okresu(self) -> None:
        self._wyczysc_zaliczki_bez_okresu(_ZALICZKI_BEZ_OKRESU_CZYTANIE)
        self._kontekst.wyslij(self._watek, _POL_ZALICZKI_BEZ_OKRESU, polecenia.zaliczki_cit_bez_okresu)

    def _wyczysc_zaliczki_bez_okresu(self, opis: str) -> None:
        """Lista należy do PODMIOTU i do chwili odpowiedzi nie pokazuje cudzych wpłat: puste tabela i wybór
        z opisem „czytam”, a nie „nic nie ma”, bo odpowiedź jeszcze nie przyszła."""
        self._zaliczki_bez_okresu = ()
        self._tabela_zaliczek_bez_okresu.setRowCount(0)
        self._etykieta_zaliczki_bez_okresu.setText(opis)
        self._zaliczka_zaznaczona()

    def _pokaz_zaliczki_bez_okresu(self, wiersze: tuple[ZaliczkaCitBezOkresu, ...]) -> None:
        self._zaliczki_bez_okresu = wiersze
        self._tabela_zaliczek_bez_okresu.setRowCount(len(wiersze))
        for numer, z in enumerate(wiersze):
            for kolumna, wartosc in enumerate((str(z.id), z.data_wplaty, z.okres, z.kwota)):
                self._tabela_zaliczek_bez_okresu.setItem(numer, kolumna, QTableWidgetItem(wartosc))
        self._etykieta_zaliczki_bez_okresu.setText(_ZALICZKI_BEZ_OKRESU_WYBIERZ if wiersze else _ZALICZKI_BEZ_OKRESU_PUSTE)
        self._zaliczka_zaznaczona()

    def _zaliczka_zaznaczona(self) -> None:
        """Okresy do wyboru są okresami miesiąca tej wpłaty, więc przy każdej zmianie wiersza lista zaczyna od „— wybierz —”."""
        self._lista_okresow_zaliczki.clear()
        self._lista_okresow_zaliczki.addItem(_NAPIS_WYBIERZ, None)
        wiersz = self._tabela_zaliczek_bez_okresu.currentRow()
        if 0 <= wiersz < len(self._zaliczki_bez_okresu):
            for numer, opis in self._zaliczki_bez_okresu[wiersz].okresy:
                self._lista_okresow_zaliczki.addItem(opis, numer)
        self._ustaw_stan_wskazania_okresu()

    def _ustaw_stan_wskazania_okresu(self, *_: object) -> None:
        zaznaczona = self._tabela_zaliczek_bez_okresu.currentRow() >= 0
        okres_wybrany = isinstance(self._lista_okresow_zaliczki.currentData(), int)
        self._przycisk_wskaz_okres.setEnabled(zaznaczona and okres_wybrany)

    def _wskaz_okres_zaliczki(self) -> None:
        wiersz = self._tabela_zaliczek_bez_okresu.currentRow()
        numer = self._lista_okresow_zaliczki.currentData()
        if wiersz < 0 or not isinstance(numer, int):
            return
        zaliczka = self._zaliczki_bez_okresu[wiersz]
        self._wplata_okres_w_toku = zaliczka.id
        self._przycisk_wskaz_okres.setEnabled(False)
        self._zaslona.pokaz("Wskazywanie okresu zaliczki CIT…")
        self._kontekst.wyslij(
            self._watek,
            _POL_WSKAZ_OKRES,
            polecenia.ustal_okres_wplaty_cit,
            zaliczka.id,
            numer,
            opis=f"Wskazanie okresu zaliczki CIT (wpłata id {zaliczka.id})",
        )

    def _policz_zaliczke(self) -> None:
        # Wynik poprzedniego miesiąca znika przed zleceniem, także gdy program odmówi:
        # inaczej zostaje pod polem nowego miesiąca jako liczba, której nikt nie policzył.
        self._panel_zaliczka.wyczysc()
        miesiac = self._pole_miesiac.text().strip()
        if not miesiac:
            return
        self._przycisk_zaliczka.setEnabled(False)
        self._zaslona.pokaz("Liczenie zaliczki…")
        self._kontekst.wyslij(
            self._watek, _POL_ZALICZKA, polecenia.policz_zaliczke_cit, miesiac=miesiac
        )

    def _pokaz_zaliczke(self, dane: DaneZaliczkiCit) -> None:
        self._panel_zaliczka.ustaw(
            [
                ("Miesiąc", dane.miesiac),
                ("Status podatnika", dane.status_podatnika),
                ("Stawka", dane.stawka),
                ("Wynik rachunkowy", dane.wynik_rachunkowy),
                ("Suma korekt", dane.suma_korekt),
                ("Dochód podatkowy", dane.dochod),
                ("Odliczona strata z lat ubiegłych", dane.odliczona_strata),
                ("Podstawa opodatkowania", dane.podstawa),
                ("Podatek narastająco", dane.podatek_narastajaco),
                ("Zaliczki zapłacone", dane.zaplacono),
                ("DO ZAPŁATY", dane.do_zaplaty),
                ("Miesiące bez odpisu w księgach", dane.miesiace_do_zaksiegowania),
                ("Wersja reguł CIT", dane.wersja_regul),
            ]
        )

    def _zapisz_wydruk_roczne(self) -> None:
        okres_id = self._wybrany_okres_id()
        if okres_id is None:
            return
        self._przycisk_wydruk_roczne.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_WYDRUK_ROCZNE,
            polecenia.zapisz_wydruk_ewidencji_rocznej_cit,
            okres_id=okres_id,
            opis="Wydruk zestawienia rocznego CIT",
        )

    def _pobierz_roczne(self) -> None:
        okres_id = self._wybrany_okres_id()
        if okres_id is None:
            return
        self._przycisk_roczne.setEnabled(False)
        self._zaslona.pokaz("Wczytywanie zestawienia rocznego…")
        self._kontekst.wyslij(
            self._watek,
            _POL_ROCZNE,
            polecenia.pobierz_ewidencje_roczna_cit,
            okres_id=okres_id,
        )

    def _pokaz_roczne(self, dane: DaneEwidencjiRocznejCit) -> None:
        self._panel_roczne.ustaw(
            [
                ("Okres obrotowy", dane.okres_nazwa),
                ("Status podatnika", dane.status_podatnika),
                ("Częstotliwość zaliczek", dane.czestotliwosc_zaliczek),
                ("Podstawa statusu", dane.podstawa_statusu),
                ("Stawka", dane.stawka),
                ("Dochód podatkowy", dane.dochod),
                ("Podstawa opodatkowania", dane.podstawa_opodatkowania),
                ("Podatek należny", dane.podatek_nalezny),
                ("Zaliczki zapłacone", dane.zaliczki_zaplacone),
                ("Dopłata", dane.do_zaplaty),
                ("Nadpłata", dane.nadplata),
                ("Strata podatkowa", dane.strata_podatkowa),
                ("Wersja reguł CIT", dane.wersja_regul),
            ]
        )
        _wypelnij_roczne(self._tabela_roczne, dane.wiersze)

    # --- powłoka ----------------------------------------------------------

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._oczekujace_profil.clear()
        self._panel_profil.wyczysc()
        self._stos_profil.setCurrentWidget(self._pusty_profil)
        self._tabela_historia.setRowCount(0)
        self._etykieta_okres_roznice.setText("Okres obrotowy: —")
        self._wyczysc_warunki_stawki()
        # Lista okresów należy do PODMIOTU: po przełączeniu wraca do „nie wybrano” przed
        # przeliczeniem przycisków korekty, bo ten czyta wybrany okres z listy.
        self._lista_okresow_roznice.blockSignals(True)
        self._lista_okresow_roznice.clear()
        self._lista_okresow_roznice.addItem(_NAPIS_OKRES_PUSTY, None)
        self._lista_okresow_roznice.blockSignals(False)
        self._etykieta_roznica_stan.setText("")
        self._etykieta_okres_korekty.setText("")
        self._etykieta_profil_stan.setText("")
        self._przycisk_ustal_profil.setEnabled(True)
        for pole in self._pola_korekty:
            pole.clear()
        self._wybor_rodzaju.setCurrentIndex(0)
        self._wybor_charakteru.setCurrentIndex(0)
        self._potwierdzenie_inny_koszt.setChecked(False)
        self._wiersze_roznic = ()
        self._ustaw_stan_korekty()
        self._ustaw_stan_usuwania()
        self._tabela_roznice.setRowCount(0)
        self._etykieta_roznice_puste.setVisible(False)
        self._stos_roznice.setCurrentWidget(self._tabela_roznice)
        self._pole_miesiac.clear()
        self._panel_zaliczka.wyczysc()
        self._panel_roczne.wyczysc()
        self._tabela_roczne.setRowCount(0)
        # Lista okresów należy do PODMIOTU, nie do ekranu — po
        # przełączeniu wraca do stanu „nikt nie wybrał", a nie zostaje
        # z identyfikatorami okresów obrotowych cudzej spółki.
        self._lista_okresow.blockSignals(True)
        self._lista_okresow.clear()
        self._lista_okresow.addItem(_NAPIS_OKRES_PUSTY, None)
        self._lista_okresow.blockSignals(False)
        # Formularz wpłaty należy do spółki: dane wpisane dla poprzedniej nie mogą pójść z zapisem nowej.
        self._pole_data_wplaty_cit.clear()
        self._pole_miesiac_wplaty_cit.clear()
        self._pole_kwota_wplaty_cit.clear()
        self._potwierdzenie_zlozonego_wplaty.setChecked(False)
        self._pole_okres_obrotowy_wplaty_cit.clear()
        self._pole_okres_obrotowy_wplaty_cit.addItem("— bez wskazania —", None)
        self._pole_okres_obrotowy_wplaty_cit.setCurrentIndex(0)
        self._pole_okres_obrotowy_wplaty_cit.setVisible(False)
        self._etykieta_okres_obrotowy_wplaty_cit.setVisible(False)
        self._przycisk_zapisz_wplate_cit.setEnabled(True)
        self._profil_obecny = None
        self._przycisk_odswiez_profil.setEnabled(True)
        self._przycisk_odswiez_roznice.setEnabled(True)
        self._wyczysc_zaliczki_bez_okresu(_ZALICZKI_BEZ_OKRESU_CZYTANIE)
        self._ustaw_stan_przyciskow_zaliczki()
        # Pola ulgi z art. 18f należą do podmiotu: numer rozrachunku, potwierdzenie, koszt i dzień zeznania
        # nie mogą trafić do korekty cudzej spółki.
        self._pole_zle_dlugi.clear()
        self._potwierdzenie_zle_dlugi.setChecked(False)
        self._pole_koszt_zle_dlugi.clear()
        self._pole_zlozenie_zle_dlugi.clear()
        self._zaslona.ukryj()

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_PROFIL:
            self._oczekujace_profil.discard(_POL_PROFIL)
            self._pokaz_profil(wynik)  # type: ignore[arg-type]
            if not self._oczekujace_profil:
                self._przycisk_odswiez_profil.setEnabled(True)
                self._zaslona.ukryj()
        elif id_polecenia == _POL_HISTORIA:
            self._oczekujace_profil.discard(_POL_HISTORIA)
            self._pokaz_historie(wynik)  # type: ignore[arg-type]
            if not self._oczekujace_profil:
                self._przycisk_odswiez_profil.setEnabled(True)
                self._zaslona.ukryj()
        elif id_polecenia == _POL_ROZNICE:
            self._przycisk_odswiez_roznice.setEnabled(True)
            self._zaslona.ukryj()
            self._pokaz_roznice(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZALICZKA:
            self._ustaw_stan_przyciskow_zaliczki()
            self._zaslona.ukryj()
            self._pokaz_zaliczke(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ROCZNE:
            self._ustaw_stan_przyciskow_zaliczki()
            self._zaslona.ukryj()
            self._pokaz_roczne(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_WYDRUK_ROCZNE:
            self._ustaw_stan_przyciskow_zaliczki()
            QMessageBox.information(self, "Zapisano", f"Wydruk zestawienia rocznego zapisany: {wynik}")
        elif id_polecenia == _POL_OKRESY:
            self._pokaz_okresy(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZALICZKI_BEZ_OKRESU:
            self._pokaz_zaliczki_bez_okresu(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_OKRESY_WPLATY_CIT and isinstance(wynik, tuple):
            self._pokaz_okresy_wplaty_cit(wynik)
        elif id_polecenia == _POL_ZAPIS_WPLATY_CIT:
            self._zaslona.ukryj()
            self._przycisk_zapisz_wplate_cit.setEnabled(True)
            assert isinstance(wynik, WynikZapisuWplaty)
            self._pole_kwota_wplaty_cit.clear()
            self._potwierdzenie_zlozonego_wplaty.setChecked(False)
            QMessageBox.information(self, "Zapisano wpłatę", wynik.zdanie or "Zapisano wpłatę zaliczki CIT.")
        elif id_polecenia == _POL_WSKAZ_OKRES:
            self._zaslona.ukryj()
            self._ustaw_stan_wskazania_okresu()
            # Przeliczone kwoty zaliczki sprzed wskazania są nieaktualne: czyści się, zanim właściciel policzy je znowu.
            self._panel_zaliczka.wyczysc()
            QMessageBox.information(
                self,
                "Okres ustalony",
                f"Wskazano okres obrotowy zaliczki CIT wpłaty nr {self._wplata_okres_w_toku}. "
                "Policz zaliczkę ponownie, żeby zobaczyć przeliczone kwoty.",
            )
            self.odswiez_zaliczki_bez_okresu()
        elif id_polecenia == _POL_STAWKA:
            self._zaslona.ukryj()
            self._ustaw_stan_stawki()
            self._pokaz_stawke(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ROZNICA_DODAJ:
            self._zaslona.ukryj()
            self._pokaz_korekte(wynik)
        elif id_polecenia == _POL_ROZNICA_USUN:
            self._zaslona.ukryj()
            self._etykieta_roznica_stan.setText("Korekta usunięta z ewidencji różnic.")
            self.odswiez_roznice()
        elif id_polecenia == _POL_ROZNICA_UZUPELNIJ:
            self._zaslona.ukryj()
            self._etykieta_roznica_stan.setText("Odpowiedź zapisana w ewidencji różnic.")
            self.odswiez_roznice()
        elif id_polecenia == _POL_PROFIL_USTAL:
            self._zaslona.ukryj()
            self._przycisk_ustal_profil.setEnabled(True)
            self._etykieta_profil_stan.setText(
                f"Kartoteka podatkowa zapisana (nr {wynik}). Poprzednia, jeśli była, została zamknięta "
                "dniem poprzedzającym."
            )
            self.odswiez_profil()
        elif id_polecenia == _POL_ART38AE:
            self._zaslona.ukryj()
            self.odswiez_profil()
        elif id_polecenia == _POL_KURS_38AE:
            self._zaslona.ukryj()
            self._przycisk_kurs_38ae.setEnabled(True)
            self._etykieta_kurs_38ae.setText(
                f"Kurs EUR {wynik.kurs} z dnia {wynik.dzien_kursu} "  # type: ignore[attr-defined]
                f"(tabela {wynik.tabela}, publikacja {wynik.data_publikacji})."  # type: ignore[attr-defined]
            )
        elif id_polecenia == _POL_NKUP_SAMOCHODU:
            self._zaslona.ukryj()
            self._etykieta_roznica_stan.setText(f"Ujęto nkup z limitu samochodu (różnica nr {wynik}).")
            self._ustaw_stan_korekty()
            self.odswiez_roznice()
        elif id_polecenia == _POL_ZLE_DLUGI_LISTA:
            self._pokaz_zle_dlugi(wynik)
        elif id_polecenia == _POL_ZLE_DLUGI:
            self._zaslona.ukryj()
            self._etykieta_zle_dlugi_stan.setText(f"Ujęto korektę z art. 18f (różnica nr {wynik}).")
            self._pole_zle_dlugi.clear()
            self._potwierdzenie_zle_dlugi.setChecked(False)
            self._pole_koszt_zle_dlugi.clear()
            self._pole_zlozenie_zle_dlugi.clear()
            # Ujęta korekta jest już w ewidencji różnic, więc przy wybranym okresie ta ewidencja czyta się od nowa.
            # `odswiez_roznice` odświeża też karty z art. 18f; bez okresu zostaje samo odświeżenie tych kart.
            if self._okres_roznice_id is not None:
                self.odswiez_roznice()
            else:
                self.odswiez_zle_dlugi()

    def _odmowa_pod_przyciskiem(self, id_polecenia: object, wyjatek: BaseException) -> None:
        """Odmowa usługi zostaje pod przyciskiem, który ją wywołał, a nie w oknie zasłaniającym
        formularz. Przycisk wraca do stanu sprzed wywołania; zapisu nie ma."""
        self._zaslona.ukryj()
        if id_polecenia == _POL_PROFIL_USTAL:
            self._przycisk_ustal_profil.setEnabled(True)
            self._etykieta_profil_stan.setText(f"Odmowa: {wyjatek}")
            return
        self._ustaw_stan_korekty()
        self._ustaw_stan_usuwania()
        self._etykieta_roznica_stan.setText(f"Odmowa: {wyjatek}")

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia in (
            _POL_PROFIL_USTAL, _POL_ROZNICA_DODAJ, _POL_ROZNICA_USUN, _POL_ROZNICA_UZUPELNIJ, _POL_NKUP_SAMOCHODU
        ):
            self._odmowa_pod_przyciskiem(id_polecenia, wyjatek)
            return
        if id_polecenia == _POL_ZLE_DLUGI:
            self._ustaw_stan_zle_dlugi()
        if id_polecenia in (_POL_ZLE_DLUGI, _POL_ZLE_DLUGI_LISTA):
            self._przycisk_odswiez_zle_dlugi.setEnabled(True)
        self._zaslona.ukryj()
        if id_polecenia in (_POL_PROFIL, _POL_HISTORIA):
            self._oczekujace_profil.discard(id_polecenia)
            self._przycisk_odswiez_profil.setEnabled(True)
        elif id_polecenia == _POL_ROZNICE:
            self._przycisk_odswiez_roznice.setEnabled(True)
        elif id_polecenia == _POL_STAWKA:
            self._zaslona.ukryj()
            self._ustaw_stan_stawki()
        elif id_polecenia == _POL_KURS_38AE:
            self._przycisk_kurs_38ae.setEnabled(True)
        elif id_polecenia in (_POL_ZALICZKA, _POL_ROCZNE, _POL_WYDRUK_ROCZNE, _POL_OKRESY):
            self._ustaw_stan_przyciskow_zaliczki()
        elif id_polecenia == _POL_ZALICZKI_BEZ_OKRESU:
            self._etykieta_zaliczki_bez_okresu.setText(_ZALICZKI_BEZ_OKRESU_NIE_WCZYTANE)
        elif id_polecenia == _POL_WSKAZ_OKRES:
            self._ustaw_stan_wskazania_okresu()
        elif id_polecenia == _POL_ZAPIS_WPLATY_CIT:
            self._zaslona.ukryj()
            self._przycisk_zapisz_wplate_cit.setEnabled(True)
        pokaz_blad_domenowy(self, wyjatek)
