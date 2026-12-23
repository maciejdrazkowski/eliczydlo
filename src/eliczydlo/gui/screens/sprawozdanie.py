"""Ekran „Księgowość > Sprawozdanie finansowe" — widoczny WYŁĄCZNIE dla
podmiotu prowadzącego księgi handlowe (tor księgowy).

Bilans i rachunek zysków i strat wybranego okresu obrotowego, na jego
ostatni dzień, oraz przycisk zapisujący ten sam wydruk do
`20_BIEZACE/{rok}/sprawozdanie/`, co CLI `ksiegi sprawozdanie --wydruk`
(`uslugi.ksiegi.eksportuj_sprawozdanie`).

## Ekran nie liczy niczego sam

Wszystkie kwoty (aktywa, pasywa, RZiS, wynik netto, wynik z sald, sumy
kontrolne) przychodzą JUŻ SFORMATOWANE z `gui.polecenia.DaneSprawozdania`
— napisami, nie `Decimal`. Werdykt „aktywa = pasywa" jest polem
`zgadza_sie` policzonym w `ksiegi.sprawozdanie.Sprawozdanie`, ekran go
tylko pokazuje. Reguła 3 testu architektury (`test_architektura.py`)
pilnuje, żeby w `gui/**` nie było importu `decimal` ani stawek
podatkowych — ten plik go nie ma.

## Wybór okresu

Lista zaczyna od najnowszego okresu. Księgi nowego roku otwiera się w styczniu, a sprawozdanie za rok
zakończony robi się później, więc okres trzeba móc wskazać. Bilans, progi, zatrudnienie, podpis, teksty
i pliki dotyczą zawsze okresu z listy.

## Niezgodność jest treścią, nie błędem

`Sprawozdanie.zgadza_sie` NIE jest wołane przez `sprawdz` — sprawozdanie,
które się nie domyka, jest dowodem, że coś ominęło zatwierdzenie dekretu
albo że plik mapowania konto → pozycja jest niepełny, i właśnie po to się
je robi. Ekran pokazuje więc werdykt pod tabelami, a nie podnosi wyjątek
zamiast widoku (ta sama zasada, co przy `ksiegi_obroty_salda.py`).

## Poza zakresem — napisane na ekranie, nie przemilczane

Ten ekran pokazuje i drukuje bilans oraz rachunek zysków i strat.
e-Sprawozdanie XML (plik wzoru MF dla KRS, załączniki nr 4 i 5) zapisuje
przycisk „Plik e-Sprawozdania XML”; zdanie o tym stoi pod tytułem ekranu."""

from __future__ import annotations

from collections import deque
from datetime import date

from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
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
from eliczydlo.gui.dialogi_sprawozdanie import (
    PodpisDialog,
    TekstySprawozdaniaDialog,
    StatusRokuDialog,
    ZatrudnienieDialog,
)
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.polecenia import (
    DaneProgowSprawozdania,
    DaneSprawozdania,
    WierszOkresuObrotowego,
    WierszSprawozdania,
    WynikXmlSprawozdania,
)
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.uklady import RzadZawijany, uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy

_POL_SPRAWOZDANIE = "ksiegi_sprawozdanie"
_POL_OKRESY = "sprawozdanie.okresy"
_POL_DZIEN_DOKUMENTACJI = "ksiegi_sprawozdanie_dzien_dokumentacji"
_POL_EKSPORT = "ksiegi_sprawozdanie_eksport"
_POL_DOKUMENTACJA = "ksiegi_sprawozdanie_dokumentacja_polityki"
_POL_PROGI = "ksiegi_sprawozdanie_progi"
_POL_ZATRUDNIENIE = "ksiegi_sprawozdanie_zatrudnienie"
_POL_STATUS_ROKU = "ksiegi_sprawozdanie_status_roku"
_POL_PODPIS = "ksiegi_sprawozdanie_podpis"
_POL_XML = "ksiegi_sprawozdanie_xml"
_POL_TEKSTY = "ksiegi_sprawozdanie_teksty"
_POL_POLA_PODPISU = "ksiegi_sprawozdanie_pola_podpisu"
_POL_POLA_TEKSTOW = "ksiegi_sprawozdanie_pola_tekstow"

_NAGLOWKI = ("Pozycja", "Tytuł", "Kwota", "Rok poprzedni")

_ZAKRES = (
    "Bilans i rachunek zysków i strat na podstawie ksiąg. Plik e-Sprawozdania "
    "XML (załączniki nr 4 i 5, wzór MF) zapisuje przycisk „Plik e-Sprawozdania XML”."
)

_BRAK_OKRESU = (
    "Nie ma żadnego okresu obrotowego, więc nie ma czego sporządzić. Okres "
    "zakłada polecenie `ksiegi okres otworz`."
)

_ZGODNE = "Aktywa = pasywa — sprawozdanie się domyka."

_NIEZGODNE = (
    "Sprawozdanie SIĘ NIE DOMYKA. To nie jest stan do poprawienia wpisem: "
    "albo kwota trafiła do ksiąg z pominięciem zatwierdzenia dekretu, albo "
    "plik mapowania konto → pozycja jest niepełny. Więcej szczegółów pokaże "
    "wiersz poleceń programu."
)


def _wypelnij(tabela: QTableWidget, wiersze: tuple[WierszSprawozdania, ...]) -> None:
    tabela.setRowCount(len(wiersze))
    for numer, wiersz in enumerate(wiersze):
        for kolumna, wartosc in enumerate(
            (wiersz.pozycja, wiersz.tytul, wiersz.kwota, wiersz.kwota_poprzedni)
        ):
            tabela.setItem(numer, kolumna, QTableWidgetItem(wartosc))


def _nowa_tabela() -> QTableWidget:
    tabela = QTableWidget(0, len(_NAGLOWKI))
    tabela.setHorizontalHeaderLabels(_NAGLOWKI)
    zastosuj_wyglad_tabeli(tabela)
    tabela.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    tabela.setColumnWidth(0, 70)
    tabela.setColumnWidth(2, 110)
    tabela.setColumnWidth(3, 110)
    return tabela


def _karta_tabeli(tytul: str, tabela: QTableWidget) -> Karta:
    karta = Karta(tytul)
    karta.dodaj(tabela, 1)
    return karta


class EkranSprawozdanie(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._dane: DaneSprawozdania | None = None
        #: Dzień dokumentacji polityki z ostatniego okresu. Niezależny od sprawozdania, więc
        #: przycisk działa też, gdy bilans odmawia.
        self._dzien_dokumentacji: date | None = None

        self._naglowek = naglowek_ekranu("Sprawozdanie finansowe")
        self._etykieta_zakres = QLabel(_ZAKRES)
        self._etykieta_zakres.setProperty("rola", "podpis")
        self._etykieta_zakres.setWordWrap(True)

        self._wybor_okresu = QComboBox()
        self._wybor_okresu.setObjectName("sprawozdanie_okres")
        self._wybor_okresu.currentIndexChanged.connect(self._okres_zmieniony)
        self._etykieta_okres = QLabel("Okres obrotowy: —")
        self._etykieta_okres.setWordWrap(True)
        self._etykieta_polityka = QLabel("")
        self._etykieta_polityka.setProperty("rola", "podpis")
        self._etykieta_polityka.setWordWrap(True)
        #: Powód odmowy wczytania, nad tabelami, tuż pod wyborem okresu. Pod tabelami odmowa była widoczna dopiero
        #: po przewinięciu, a pusta tabela nie mówi, dlaczego jest pusta.
        self._etykieta_odmowy = QLabel("")
        self._etykieta_odmowy.setObjectName("sprawozdanie_odmowa")
        self._etykieta_odmowy.setWordWrap(True)

        self._tabela_aktywa = _nowa_tabela()
        self._tabela_pasywa = _nowa_tabela()
        self._tabela_rzis = _nowa_tabela()

        self._tresc = QWidget()
        uklad_tresci = QVBoxLayout(self._tresc)
        uklad_tresci.setContentsMargins(0, 0, 0, 0)
        uklad_tresci.setSpacing(styl.ODSTEP_L)
        uklad_tresci.addWidget(_karta_tabeli("Aktywa", self._tabela_aktywa))
        uklad_tresci.addWidget(_karta_tabeli("Pasywa", self._tabela_pasywa))
        uklad_tresci.addWidget(
            _karta_tabeli("Rachunek zysków i strat", self._tabela_rzis)
        )

        self._przewijanie = QScrollArea()
        self._przewijanie.setWidget(self._tresc)
        self._przewijanie.setWidgetResizable(True)
        self._przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        self._pusty_stan = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")

        self._stos = QStackedWidget()
        self._stos.addWidget(self._przewijanie)
        self._stos.addWidget(self._pusty_stan)

        self._etykieta_wynik = QLabel("")
        self._etykieta_wynik.setWordWrap(True)
        self._etykieta_stan = QLabel("")
        self._etykieta_stan.setProperty("rola", "podpis")
        self._etykieta_stan.setWordWrap(True)
        self._etykieta_werdykt = QLabel("")
        self._etykieta_werdykt.setObjectName("sprawozdanie_werdykt")
        self._etykieta_werdykt.setWordWrap(True)

        self._przycisk_odswiez = QPushButton("Odśwież")
        self._przycisk_odswiez.clicked.connect(self._odswiez_reczne)
        self._przycisk_eksport = QPushButton("Eksportuj")
        self._przycisk_eksport.clicked.connect(self._eksportuj)
        self._przycisk_dokumentacja = QPushButton("Dokumentacja polityki")
        self._przycisk_dokumentacja.setEnabled(False)
        self._przycisk_dokumentacja.clicked.connect(self._wydruk_dokumentacji)
        self._przycisk_xml = QPushButton("Plik e-Sprawozdania XML")
        self._przycisk_xml.clicked.connect(self._eksportuj_xml)
        self._przycisk_teksty = QPushButton("Teksty e-Sprawozdania…")
        self._przycisk_teksty.clicked.connect(self._wpisz_teksty)
        self._ustaw_wydruki(False)

        self._kurs_eur = QLineEdit()
        self._kurs_eur.setObjectName("sprawozdanie_kurs_eur")
        self._kurs_eur.setPlaceholderText("kurs NBP EUR z dnia bilansowego roku poprzedniego, np. 4,3100")
        self._przycisk_progi = QPushButton("Oceń progi")
        self._przycisk_progi.setObjectName("sprawozdanie_progi_przycisk")
        self._przycisk_progi.clicked.connect(self._ocen_progi)
        self._przycisk_zatrudnienie = QPushButton("Zatrudnienie…")
        self._przycisk_zatrudnienie.clicked.connect(self._wpisz_zatrudnienie)
        self._przycisk_status_roku = QPushButton("Status roku poprzedniego…")
        self._przycisk_status_roku.clicked.connect(self._wpisz_status_roku)
        self._przycisk_podpis = QPushButton("Podpis i badanie…")
        self._przycisk_podpis.clicked.connect(self._wpisz_podpis)
        self._etykieta_progi = QLabel("Kategoria jednostki: —")
        self._etykieta_progi.setObjectName("sprawozdanie_progi")
        self._etykieta_progi.setWordWrap(True)
        self._etykieta_pozycje = QLabel("")
        self._etykieta_pozycje.setObjectName("sprawozdanie_pozycje")
        self._etykieta_pozycje.setProperty("rola", "podpis")
        self._etykieta_pozycje.setWordWrap(True)

        # Pasek przycisków zawija się do następnej linii: cztery przyciski z długimi napisami nie mieszczą się w 928 px.
        naglowek_karty = RzadZawijany()
        tytul_karty = QLabel("Sprawozdanie finansowe")
        tytul_karty.setProperty("rola", "naglowek-karty")
        naglowek_karty.addWidget(tytul_karty)
        naglowek_karty.addWidget(self._przycisk_dokumentacja)
        naglowek_karty.addWidget(self._przycisk_eksport)
        naglowek_karty.addWidget(self._przycisk_xml)
        naglowek_karty.addWidget(self._przycisk_odswiez)

        karta_glowna = Karta()
        karta_glowna.uklad.addLayout(naglowek_karty)
        karta_glowna.dodaj(self._wybor_okresu)
        karta_glowna.dodaj(self._etykieta_okres)
        karta_glowna.dodaj(self._etykieta_polityka)
        karta_glowna.dodaj(self._etykieta_odmowy)
        karta_glowna.dodaj(self._stos, 1)
        karta_glowna.dodaj(self._etykieta_wynik)
        karta_glowna.dodaj(self._etykieta_stan)
        karta_glowna.dodaj(self._etykieta_werdykt)

        # Ekran jest wyższy niż okno (karta progów i karta sprawozdania z tabelami), więc przewija się w pionie.
        uklad = uklad_przewijany(self)
        uklad.setContentsMargins(
            styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL
        )
        uklad.setSpacing(styl.ODSTEP_M)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._etykieta_zakres)
        # Plik zapisany przez serwer (tryb zdalny): pobranie do katalogu podręcznego i otwarcie.
        self._panel_pliku = PanelPlikowSerwera(watek, self, nazwa_rodzaju="sprawozdanie")
        self._panel_pliku.setObjectName("sprawozdanie_plik_serwera")
        uklad.addWidget(self._panel_pliku)
        karta_progi = Karta("Kategoria jednostki i pozycje do zrobienia")
        pasek_progi = QHBoxLayout()
        pasek_progi.addWidget(QLabel("Kurs EUR NBP"))
        pasek_progi.addWidget(self._kurs_eur, 1)
        pasek_progi.addWidget(self._przycisk_progi)
        karta_progi.uklad.addLayout(pasek_progi)
        karta_progi.dodaj(self._etykieta_progi)
        karta_progi.dodaj(self._etykieta_pozycje)
        pasek_wpisow = QHBoxLayout()
        pasek_wpisow.addWidget(self._przycisk_zatrudnienie)
        pasek_wpisow.addWidget(self._przycisk_status_roku)
        pasek_wpisow.addWidget(self._przycisk_podpis)
        pasek_wpisow.addWidget(self._przycisk_teksty)
        pasek_wpisow.addStretch(1)
        karta_progi.uklad.addLayout(pasek_wpisow)
        uklad.addWidget(karta_progi)
        uklad.addWidget(karta_glowna, 1)

        self._zaslona = NakladkaZajetosci(self)
        #: Wartości z dialogu, który poszedł do usługi. Odmowa usługi zamyka dialog przed
        #: sprawdzeniem, więc po błędzie dialog otwiera się ponownie z tymi wartościami.
        self._wyslane: dict[object, dict[str, str]] = {}
        #: Tryb każdego zlecenia sprawozdania w locie, w kolejności wysłania (FIFO jak `KontekstPowloki`).
        #: `True` to wczytanie na żądanie (Odśwież, wybór okresu): odmowa idzie też oknem. `False` to wczytanie
        #: samo (wejście na ekran, zmiana danych): odmowa zostaje napisem na ekranie.
        self._tryb_sprawozdania: deque[bool] = deque()

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_SPRAWOZDANIE, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_OKRESY, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_DZIEN_DOKUMENTACJI, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_EKSPORT, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_DOKUMENTACJA, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_PROGI, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_ZATRUDNIENIE, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_STATUS_ROKU, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_PODPIS, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_XML, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_TEKSTY, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_POLA_PODPISU, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_POLA_TEKSTOW, self._blad)

    def _okres_id(self) -> int | None:
        """Okres z listy; `None` przed pierwszym odczytem listy znaczy ostatni okres."""
        return self._wybor_okresu.currentData()

    def _okres_zmieniony(self, _indeks: int) -> None:
        # Kurs NBP i kategoria jednostki dotyczyły poprzedniego okresu. Tabele i wynik też: gdy nowy okres
        # odmówi, ekran nie może pokazywać kwot z poprzedniego.
        self._kurs_eur.clear()
        self._etykieta_progi.setText("Kategoria jednostki: —")
        self._etykieta_pozycje.setText("")
        self._wyczysc_wynik()
        self._wczytaj(reczne=True)

    def _wyczysc_wynik(self) -> None:
        self._etykieta_okres.setText("Okres obrotowy: —")
        self._etykieta_polityka.setText("")
        self._etykieta_wynik.setText("")
        self._etykieta_stan.setText("")
        self._etykieta_werdykt.setText("")
        self._etykieta_odmowy.setText("")
        for tabela in (self._tabela_aktywa, self._tabela_pasywa, self._tabela_rzis):
            tabela.setRowCount(0)

    def _ustaw_okresy(self, okresy: tuple[WierszOkresuObrotowego, ...]) -> None:
        """Wypełnia listę bez zmiany wyboru; pierwszy odczyt wybiera najnowszy, ten sam co `None`."""
        wybrany = self._okres_id()
        self._wybor_okresu.blockSignals(True)
        self._wybor_okresu.clear()
        for okres in okresy:
            self._wybor_okresu.addItem(okres.etykieta, okres.okres_id)
        indeks = self._wybor_okresu.findData(wybrany) if wybrany is not None else 0
        self._wybor_okresu.setCurrentIndex(max(indeks, 0) if okresy else -1)
        self._wybor_okresu.blockSignals(False)

    def showEvent(self, zdarzenie: QShowEvent) -> None:  # noqa: N802
        super().showEvent(zdarzenie)
        # Dane czytane przy KAŻDYM wejściu na ekran, jak CIT i PIT-11: okres, polityka albo wpisy zrobione na
        # innym ekranie nie mogą zostać pod starym stanem. Konstrukcja okna tego nie czyta, bo ekran bywa budowany
        # ukryty, a odmowa sprawozdania ma się pokazać dopiero przy wejściu na ekran.
        self._wczytaj(reczne=False)

    def odswiez(self) -> None:
        """Wczytanie bez klikania: wołane przez `OknoGlowne._odswiez_dane` po zmianie danych, gdy ekran jest
        widoczny. Odmowa idzie napisem na ekranie, bez okna komunikatu."""
        self._wczytaj(reczne=False)

    def _odswiez_reczne(self) -> None:
        """Przycisk „Odśwież”: odmowa pokazuje się też w oknie komunikatu."""
        self._wczytaj(reczne=True)

    def _wczytaj(self, *, reczne: bool) -> None:
        self._przycisk_odswiez.setEnabled(False)
        self._dane = None
        self._ustaw_wydruki(False)
        self._ustaw_dokumentacje(False)
        self._etykieta_werdykt.setText("")
        self._etykieta_odmowy.setText("")
        self._zaslona.pokaz("Wczytywanie sprawozdania…")
        self._tryb_sprawozdania.append(reczne)
        self._kontekst.wyslij(
            self._watek, _POL_SPRAWOZDANIE, polecenia.pobierz_sprawozdanie, okres_id=self._okres_id()
        )
        self._kontekst.wyslij(
            self._watek,
            _POL_DZIEN_DOKUMENTACJI,
            polecenia.dzien_dokumentacji_polityki,
            okres_id=self._okres_id(),
        )
        self._kontekst.wyslij(self._watek, _POL_OKRESY, polecenia.pobierz_okresy_obrotowe)

    def _ocen_progi(self) -> None:
        self._przycisk_progi.setEnabled(False)
        self._zaslona.pokaz("Oceniam progi…")
        self._kontekst.wyslij(
            self._watek,
            _POL_PROGI,
            polecenia.pobierz_progi,
            kurs_eur=self._kurs_eur.text(),
            okres_id=self._okres_id(),
        )

    def _wpisz_zatrudnienie(self) -> None:
        self._pokaz_formularz_zatrudnienia(None)

    def _pokaz_formularz_zatrudnienia(self, zapisane: dict[str, str] | None) -> None:
        dialog = ZatrudnienieDialog(self, zapisane=zapisane)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        etaty, oswiadczyl, dzien = dialog.wartosci()
        self._wyslane[_POL_ZATRUDNIENIE] = {"etaty": etaty, "oswiadczyl": oswiadczyl, "dzien": dzien}
        self._zaslona.pokaz("Zapisuję zatrudnienie…")
        self._kontekst.wyslij(
            self._watek,
            _POL_ZATRUDNIENIE,
            polecenia.zapisz_zatrudnienie,
            etaty=etaty,
            oswiadczyl=oswiadczyl,
            dzien=dzien,
            okres_id=self._okres_id(),
            opis="Zatrudnienie w etatach do sprawozdania.",
        )

    def _wpisz_status_roku(self) -> None:
        self._pokaz_formularz_status_roku(None)

    def _pokaz_formularz_status_roku(self, zapisane: dict[str, str] | None) -> None:
        dialog = StatusRokuDialog(self, zapisane=zapisane)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        kategoria, osoba, dzien = dialog.wartosci()
        self._wyslane[_POL_STATUS_ROKU] = {"kategoria": kategoria, "osoba": osoba, "dzien": dzien}
        self._zaslona.pokaz("Zapisuję status roku poprzedniego…")
        self._kontekst.wyslij(
            self._watek,
            _POL_STATUS_ROKU,
            polecenia.ustaw_status_roku_poprzedniego,
            kategoria=kategoria,
            osoba=osoba,
            dzien=dzien,
            okres_id=self._okres_id(),
            opis="Status jednostki w roku poprzedzającym okres.",
        )

    def _wpisz_podpis(self) -> None:
        self._wczytaj_zapisane(_POL_POLA_PODPISU)

    def _wczytaj_zapisane(self, id_polecenia: str) -> None:
        """Zapis podpisu i tekstów zastępuje całość, więc formularz zaczyna od tego, co już jest w bazie."""
        self._zaslona.pokaz("Wczytuję zapisane dane…")
        self._kontekst.wyslij(
            self._watek, id_polecenia, polecenia.pola_podpisu_i_tekstow, okres_id=self._okres_id()
        )

    def _pokaz_formularz_podpisu(self, zapisane: dict[str, str]) -> None:
        dialog = PodpisDialog(self, zapisane=zapisane)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._wyslane[_POL_PODPIS] = dialog.wartosci()
        self._zaslona.pokaz("Zapisuję podpis…")
        self._kontekst.wyslij(
            self._watek,
            _POL_PODPIS,
            polecenia.zapisz_podpis,
            okres_id=self._okres_id(),
            opis="Podpis sprawozdania i badanie.",
            **dialog.wartosci(),
        )

    def _ustaw_wydruki(self, wlaczone: bool) -> None:
        """Wydruk CSV i plik XML zależą od tego samego sprawozdania, więc włączają się razem."""
        self._przycisk_eksport.setEnabled(wlaczone)
        self._przycisk_xml.setEnabled(wlaczone)

    def _ustaw_dokumentacje(self, wlaczone: bool) -> None:
        self._przycisk_dokumentacja.setEnabled(wlaczone)

    def _eksportuj(self) -> None:
        self._ustaw_wydruki(False)
        self._zaslona.pokaz("Zapisywanie wydruku…")
        self._kontekst.wyslij(
            self._watek, _POL_EKSPORT, polecenia.eksportuj_sprawozdanie, okres_id=self._okres_id()
        )

    def _wydruk_dokumentacji(self) -> None:
        """Dokumentacja polityki na dzień ostatniego okresu. Zapis idzie przez to samo
        polecenie, co CLI `ksiegi polityka dokumentacja`."""
        if self._dzien_dokumentacji is None:
            return
        self._ustaw_dokumentacje(False)
        self._zaslona.pokaz("Zapisywanie dokumentacji polityki…")
        self._kontekst.wyslij(
            self._watek,
            _POL_DOKUMENTACJA,
            polecenia.wydruk_dokumentacji_polityki,
            na_dzien=self._dzien_dokumentacji,
        )

    def _eksportuj_xml(self) -> None:
        self._ustaw_wydruki(False)
        self._zaslona.pokaz("Zapisuję e-Sprawozdanie XML…")
        self._kontekst.wyslij(
            self._watek,
            _POL_XML,
            polecenia.eksportuj_sprawozdanie_xml,
            kurs_eur=self._kurs_eur.text(),
            okres_id=self._okres_id(),
        )

    def _wpisz_teksty(self) -> None:
        self._wczytaj_zapisane(_POL_POLA_TEKSTOW)

    def _pokaz_formularz_tekstow(self, zapisane: dict[str, str]) -> None:
        dialog = TekstySprawozdaniaDialog(self, zapisane=zapisane)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._wyslane[_POL_TEKSTY] = dialog.wartosci()
        self._zaslona.pokaz("Zapisuję teksty…")
        self._kontekst.wyslij(
            self._watek,
            _POL_TEKSTY,
            polecenia.zapisz_teksty_sprawozdania,
            okres_id=self._okres_id(),
            opis="Teksty e-Sprawozdania.",
            **dialog.wartosci(),
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._dane = None
        self._dzien_dokumentacji = None
        # Kurs NBP wpisany dla poprzedniego podmiotu nie może policzyć progu nowego.
        self._kurs_eur.clear()
        self._ustaw_okresy(())
        self._etykieta_okres.setText("Okres obrotowy: —")
        self._etykieta_polityka.setText("")
        self._etykieta_wynik.setText("")
        self._etykieta_stan.setText("")
        self._etykieta_werdykt.setText("")
        self._etykieta_odmowy.setText("")
        self._etykieta_progi.setText("Kategoria jednostki: —")
        self._etykieta_pozycje.setText("")
        self._przycisk_odswiez.setEnabled(True)
        self._ustaw_wydruki(False)
        self._ustaw_dokumentacje(False)
        self._zaslona.ukryj()
        self._stos.setCurrentWidget(self._przewijanie)
        for tabela in (self._tabela_aktywa, self._tabela_pasywa, self._tabela_rzis):
            tabela.setRowCount(0)

    def _zdejmij_tryb(self, id_polecenia: object) -> bool:
        """Tryb odpowiedzi na sprawozdanie (`True` = na żądanie). Zdejmuje pozycję z kolejki przy KAŻDEJ odpowiedzi,
        także odrzuconej przez `KontekstPowloki.przyjmij` jako nieaktualna, bo kolejka ma trzymać się zleceń w locie."""
        if id_polecenia != _POL_SPRAWOZDANIE or not self._tryb_sprawozdania:
            return False
        return self._tryb_sprawozdania.popleft()

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        self._zdejmij_tryb(id_polecenia)
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._wyslane.pop(id_polecenia, None)
        if id_polecenia == _POL_DZIEN_DOKUMENTACJI:
            assert isinstance(wynik, str)
            self._dzien_dokumentacji = date.fromisoformat(wynik) if wynik else None
            self._ustaw_dokumentacje(self._dzien_dokumentacji is not None)
            return
        if id_polecenia == _POL_OKRESY:
            self._ustaw_okresy(wynik)  # type: ignore[arg-type]
            return
        if id_polecenia == _POL_SPRAWOZDANIE:
            self._przycisk_odswiez.setEnabled(True)
            self._zaslona.ukryj()
            self._pokaz(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_EKSPORT:
            self._ustaw_wydruki(True)
            self._zaslona.ukryj()
            self._panel_pliku.ustaw_pliki([str(wynik)])
            plik = opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)
            QMessageBox.information(self, "Sprawozdanie zapisane", f"Zapisano {plik}.")
        elif id_polecenia == _POL_DOKUMENTACJA:
            self._ustaw_dokumentacje(self._dzien_dokumentacji is not None)
            self._zaslona.ukryj()
            self._panel_pliku.ustaw_pliki([str(wynik)])
            plik = opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)
            QMessageBox.information(self, "Dokumentacja zapisana", f"Zapisano {plik}.")
        elif id_polecenia == _POL_XML:
            assert isinstance(wynik, WynikXmlSprawozdania)
            self._ustaw_wydruki(self._dane is not None)
            self._zaslona.ukryj()
            self._panel_pliku.ustaw_pliki([str(wynik.sciezka)])
            plik = opis_pliku(str(wynik.sciezka), tryb_zdalny=self._watek.tryb_zdalny)
            QMessageBox.information(
                self,
                "e-Sprawozdanie zapisane",
                f"Zapisano {plik}. Plik przeszedł schemat MF.\n\n"
                "Złóż go w portalu, potem odnotuj złożenie (kanał „inny”):\n"
                f"{wynik.wskazowka_zlozenia}",
            )
        elif id_polecenia in (_POL_POLA_PODPISU, _POL_POLA_TEKSTOW):
            self._zaslona.ukryj()
            assert isinstance(wynik, tuple)
            podpis, teksty = wynik
            if id_polecenia == _POL_POLA_PODPISU:
                self._pokaz_formularz_podpisu(podpis)
            else:
                self._pokaz_formularz_tekstow(teksty)
        elif id_polecenia == _POL_TEKSTY:
            self._zaslona.ukryj()
            QMessageBox.information(self, "Teksty zapisane", "Teksty e-Sprawozdania są zapisane.")
        elif id_polecenia == _POL_PROGI:
            self._przycisk_progi.setEnabled(True)
            self._zaslona.ukryj()
            self._pokaz_progi(wynik)  # type: ignore[arg-type]
        elif id_polecenia in (_POL_ZATRUDNIENIE, _POL_STATUS_ROKU, _POL_PODPIS):
            self._zaslona.ukryj()
            QMessageBox.information(self, "Zapisano", "Dane do sprawozdania zapisane.")
            self._ocen_progi()

    def _pokaz_progi(self, dane: DaneProgowSprawozdania) -> None:
        if not dane.okres_nazwa:
            self._etykieta_progi.setText("Kategoria jednostki: — (nie ma okresu obrotowego)")
            self._etykieta_pozycje.setText("")
            return
        tekst = f"Kategoria jednostki: {dane.kategoria}. Rok bieżący: {dane.rok_biezacy}."
        if dane.rok_poprzedni:
            tekst += f" Rok poprzedni: {dane.rok_poprzedni}."
        self._etykieta_progi.setText(f"{tekst} Obowiązek badania: {dane.badanie}.")
        self._etykieta_pozycje.setText(
            "\n".join(f"Do zrobienia: {pozycja}" for pozycja in dane.pozycje)
            or "Nie ma pozycji do zrobienia."
        )

    def _pokaz(self, dane: DaneSprawozdania) -> None:
        self._dane = dane
        # Udane wczytanie kasuje powód poprzedniej odmowy, także gdy okres jest pusty. Inaczej powód stałby nad
        # tabelami, które właśnie się wypełniły.
        self._etykieta_odmowy.setText("")
        if not dane.okres_nazwa:
            self._etykieta_okres.setText("Okres obrotowy: —")
            self._etykieta_polityka.setText("")
            self._etykieta_wynik.setText("")
            self._etykieta_werdykt.setText("")
            self._ustaw_wydruki(False)
            for tabela in (self._tabela_aktywa, self._tabela_pasywa, self._tabela_rzis):
                tabela.setRowCount(0)
            self._etykieta_stan.setText(_BRAK_OKRESU)
            self._pusty_stan.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                naglowek="Nie ma żadnego okresu obrotowego",
                opis="Otwórz okres obrotowy w wierszu poleceń programu, poza tym oknem.",
            )
            self._stos.setCurrentWidget(self._pusty_stan)
            return
        self._etykieta_okres.setText(
            f"Okres obrotowy: {dane.okres_nazwa} (na dzień {dane.na_dzien})"
        )
        self._etykieta_polityka.setText(
            f"Załącznik nr {dane.zalacznik}, rachunek zysków i strat: "
            f"wariant {dane.wariant_rzis}"
            + (f". {dane.uwagi}" if dane.uwagi else "")
        )
        _wypelnij(self._tabela_aktywa, dane.aktywa)
        _wypelnij(self._tabela_pasywa, dane.pasywa)
        _wypelnij(self._tabela_rzis, dane.rzis)
        self._etykieta_wynik.setText(
            f"Wynik netto: {dane.wynik_netto} (z sald kont wynikowych: "
            f"{dane.wynik_z_sald})"
        )
        self._etykieta_stan.setText(
            f"Suma aktywów: {dane.suma_aktywow}. Suma pasywów: {dane.suma_pasywow}."
        )
        self._etykieta_werdykt.setText(_ZGODNE if dane.zgadza_sie else _NIEZGODNE)
        self._ustaw_wydruki(True)
        self._stos.setCurrentWidget(self._przewijanie)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        reczne = self._zdejmij_tryb(id_polecenia)
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_DZIEN_DOKUMENTACJI:
            self._dzien_dokumentacji = None
            self._ustaw_dokumentacje(False)
            pokaz_blad_domenowy(self, wyjatek)
            return
        self._przycisk_odswiez.setEnabled(True)
        self._zaslona.ukryj()
        if id_polecenia == _POL_SPRAWOZDANIE:
            # Kwoty z poprzedniego wczytania nie zostają pod powodem odmowy: ekran pokazuje tylko to, co wczytano.
            self._wyczysc_wynik()
            # Eksport i XML działają na `_dane`. Odmowa zostawia je wyłączone, bo sprawozdanie, na które by wskazywały,
            # stoi już pod powodem odmowy.
            self._dane = None
            self._ustaw_wydruki(False)
            self._etykieta_odmowy.setText(f"Nie udało się wczytać sprawozdania: {wyjatek}")
            # Powód odmowy ma stać sam: „Nie ma żadnego okresu” z wcześniejszego wejścia może być już nieprawdą.
            self._stos.setCurrentWidget(self._przewijanie)
        elif id_polecenia in (_POL_EKSPORT, _POL_XML):
            self._ustaw_wydruki(self._dane is not None)
        elif id_polecenia == _POL_DOKUMENTACJA:
            self._ustaw_dokumentacje(self._dzien_dokumentacji is not None)
        elif id_polecenia == _POL_PROGI:
            self._przycisk_progi.setEnabled(True)
        # Odmowa wczytania samego z siebie (wejście na ekran, zmiana danych) zostaje napisem: okno wyskakiwałoby
        # przy każdym starcie programu o rzecz, o którą nikt nie pytał. Na żądanie (Odśwież, wybór okresu) okno jest.
        if id_polecenia != _POL_SPRAWOZDANIE or reczne:
            pokaz_blad_domenowy(self, wyjatek)
        self._otworz_ponownie(id_polecenia)

    def _otworz_ponownie(self, id_polecenia: object) -> None:
        """Po odmowie usługi formularz wraca z wartościami, które użytkownik wpisał."""
        wartosci = self._wyslane.pop(id_polecenia, None)
        if wartosci is None:
            return
        if id_polecenia == _POL_ZATRUDNIENIE:
            self._pokaz_formularz_zatrudnienia(wartosci)
        elif id_polecenia == _POL_STATUS_ROKU:
            self._pokaz_formularz_status_roku(wartosci)
        elif id_polecenia == _POL_PODPIS:
            self._pokaz_formularz_podpisu(wartosci)
        elif id_polecenia == _POL_TEKSTY:
            self._pokaz_formularz_tekstow(wartosci)
