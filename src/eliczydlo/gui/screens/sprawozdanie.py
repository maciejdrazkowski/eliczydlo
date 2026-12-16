"""Ekran „Księgowość > Sprawozdanie finansowe" — widoczny WYŁĄCZNIE dla
podmiotu prowadzącego księgi handlowe (tor księgowy).

Bilans i rachunek zysków i strat ostatniego okresu obrotowego, na jego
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

## Jeden okres, i to jest napisane na ekranie

Tak samo jak `ksiegi_dziennik.py` i `ksiegi_obroty_salda.py`: bez
przełącznika okresów, bo minimum, którego nawigacji spółki brakowało, a
nie pełny przegląd historii sprawozdań.

## Niezgodność jest treścią, nie błędem

`Sprawozdanie.zgadza_sie` NIE jest wołane przez `sprawdz` — sprawozdanie,
które się nie domyka, jest dowodem, że coś ominęło zatwierdzenie dekretu
albo że plik mapowania konto → pozycja jest niepełny, i właśnie po to się
je robi. Ekran pokazuje więc werdykt pod tabelami, a nie podnosi wyjątek
zamiast widoku (ta sama zasada, co przy `ksiegi_obroty_salda.py`).

## Poza zakresem — napisane na ekranie, nie przemilczane

Ten ekran pokazuje i drukuje bilans oraz rachunek zysków i strat.
e-Sprawozdanie w strukturze logicznej Ministerstwa Finansów (plik XML dla
KRS/MF) program NIE WYTWARZA i tego nie zmienia — zdanie o tym
stoi pod tytułem ekranu, żeby właściciel nie oczekiwał pliku, którego
program mu nie da."""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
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
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.polecenia import DaneSprawozdania, WierszSprawozdania
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy

_POL_SPRAWOZDANIE = "ksiegi_sprawozdanie"
_POL_EKSPORT = "ksiegi_sprawozdanie_eksport"
_POL_DOKUMENTACJA = "ksiegi_sprawozdanie_dokumentacja_polityki"

_NAGLOWKI = ("Pozycja", "Tytuł", "Kwota", "Rok poprzedni")

_ZAKRES = (
    "Bilans i rachunek zysków i strat na podstawie ksiąg. To NIE jest "
    "e-Sprawozdanie w strukturze logicznej Ministerstwa Finansów — takiego "
    "pliku program nie wytwarza."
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

        self._naglowek = naglowek_ekranu("Sprawozdanie finansowe")
        self._etykieta_zakres = QLabel(_ZAKRES)
        self._etykieta_zakres.setProperty("rola", "podpis")
        self._etykieta_zakres.setWordWrap(True)

        self._etykieta_okres = QLabel("Okres obrotowy: —")
        self._etykieta_okres.setWordWrap(True)
        self._etykieta_polityka = QLabel("")
        self._etykieta_polityka.setProperty("rola", "podpis")
        self._etykieta_polityka.setWordWrap(True)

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
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        self._przycisk_eksport = QPushButton("Eksportuj")
        self._przycisk_eksport.setEnabled(False)
        self._przycisk_eksport.clicked.connect(self._eksportuj)
        self._przycisk_dokumentacja = QPushButton("Dokumentacja polityki")
        self._przycisk_dokumentacja.setEnabled(False)
        self._przycisk_dokumentacja.clicked.connect(self._wydruk_dokumentacji)

        naglowek_karty = QHBoxLayout()
        tytul_karty = QLabel("Sprawozdanie finansowe")
        tytul_karty.setProperty("rola", "naglowek-karty")
        naglowek_karty.addWidget(tytul_karty)
        naglowek_karty.addStretch(1)
        naglowek_karty.addWidget(self._przycisk_dokumentacja)
        naglowek_karty.addWidget(self._przycisk_eksport)
        naglowek_karty.addWidget(self._przycisk_odswiez)

        karta_glowna = Karta()
        karta_glowna.uklad.addLayout(naglowek_karty)
        karta_glowna.dodaj(self._etykieta_okres)
        karta_glowna.dodaj(self._etykieta_polityka)
        karta_glowna.dodaj(self._stos, 1)
        karta_glowna.dodaj(self._etykieta_wynik)
        karta_glowna.dodaj(self._etykieta_stan)
        karta_glowna.dodaj(self._etykieta_werdykt)

        uklad = QVBoxLayout(self)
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
        uklad.addWidget(karta_glowna, 1)

        self._zaslona = NakladkaZajetosci(self)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_SPRAWOZDANIE, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_EKSPORT, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_DOKUMENTACJA, self._blad)

    def odswiez(self) -> None:
        self._przycisk_odswiez.setEnabled(False)
        self._przycisk_eksport.setEnabled(False)
        self._etykieta_werdykt.setText("")
        self._zaslona.pokaz("Wczytywanie sprawozdania…")
        self._kontekst.wyslij(
            self._watek, _POL_SPRAWOZDANIE, polecenia.pobierz_sprawozdanie
        )

    def _eksportuj(self) -> None:
        self._przycisk_eksport.setEnabled(False)
        self._zaslona.pokaz("Zapisywanie wydruku…")
        self._kontekst.wyslij(
            self._watek, _POL_EKSPORT, polecenia.eksportuj_sprawozdanie
        )

    def _wydruk_dokumentacji(self) -> None:
        """Dokumentacja polityki na dzień wyświetlanego sprawozdania. Zapis idzie
        przez to samo polecenie, co CLI `ksiegi polityka dokumentacja`."""
        if self._dane is None:
            return
        self._przycisk_dokumentacja.setEnabled(False)
        self._zaslona.pokaz("Zapisywanie dokumentacji polityki…")
        self._kontekst.wyslij(
            self._watek,
            _POL_DOKUMENTACJA,
            polecenia.wydruk_dokumentacji_polityki,
            na_dzien=date.fromisoformat(self._dane.na_dzien),
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._dane = None
        self._etykieta_okres.setText("Okres obrotowy: —")
        self._etykieta_polityka.setText("")
        self._etykieta_wynik.setText("")
        self._etykieta_stan.setText("")
        self._etykieta_werdykt.setText("")
        self._przycisk_odswiez.setEnabled(True)
        self._przycisk_eksport.setEnabled(False)
        self._przycisk_dokumentacja.setEnabled(False)
        self._zaslona.ukryj()
        self._stos.setCurrentWidget(self._przewijanie)
        for tabela in (self._tabela_aktywa, self._tabela_pasywa, self._tabela_rzis):
            tabela.setRowCount(0)

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_SPRAWOZDANIE:
            self._przycisk_odswiez.setEnabled(True)
            self._zaslona.ukryj()
            self._pokaz(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_EKSPORT:
            self._przycisk_eksport.setEnabled(True)
            self._zaslona.ukryj()
            self._panel_pliku.ustaw_pliki([str(wynik)])
            plik = opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)
            QMessageBox.information(self, "Sprawozdanie zapisane", f"Zapisano {plik}.")
        elif id_polecenia == _POL_DOKUMENTACJA:
            self._przycisk_dokumentacja.setEnabled(True)
            self._zaslona.ukryj()
            self._panel_pliku.ustaw_pliki([str(wynik)])
            plik = opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)
            QMessageBox.information(self, "Dokumentacja zapisana", f"Zapisano {plik}.")

    def _pokaz(self, dane: DaneSprawozdania) -> None:
        self._dane = dane
        if not dane.okres_nazwa:
            self._etykieta_okres.setText("Okres obrotowy: —")
            self._etykieta_polityka.setText("")
            self._etykieta_wynik.setText("")
            self._etykieta_werdykt.setText("")
            self._przycisk_eksport.setEnabled(False)
            self._przycisk_dokumentacja.setEnabled(False)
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
        self._przycisk_eksport.setEnabled(True)
        self._przycisk_dokumentacja.setEnabled(True)
        self._stos.setCurrentWidget(self._przewijanie)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_odswiez.setEnabled(True)
        self._zaslona.ukryj()
        if id_polecenia == _POL_SPRAWOZDANIE:
            self._etykieta_stan.setText("Nie udało się wczytać sprawozdania.")
            self._etykieta_werdykt.setText("")
        elif id_polecenia == _POL_EKSPORT:
            self._przycisk_eksport.setEnabled(self._dane is not None)
        elif id_polecenia == _POL_DOKUMENTACJA:
            self._przycisk_dokumentacja.setEnabled(self._dane is not None)
        pokaz_blad_domenowy(self, wyjatek)
