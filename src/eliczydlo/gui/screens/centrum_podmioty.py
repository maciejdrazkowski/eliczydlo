"""Ekran „Centrum systemu > Podmioty".

## Dlaczego ten ekran pokazuje DOKŁADNIE jeden wiersz

Rozstrzyga to architektura, nie estetyka: migracja
`0016_znacznik_podmiotu.sql` ma `CHECK (id = 1)` na tabeli `podmiot` —
drugiego wiersza NIE DA SIĘ wstawić. Tabela niżej opisuje BAZĘ OTWARTĄ W
TYM OKNIE, a otwarta jest zawsze dokładnie jedna. Spis wszystkich firm,
które program zna, leży poza bazami (`uslugi.rejestr_podmiotow`) i
pokazuje go lista w nagłówku okna, nie ta tabela.

## Co się zmieniło `+ Dodaj podmiot`

Przycisk `+ Dodaj podmiot` jest czynny:
przełączanie podmiotu w oknie jest dozwolone.
Topologia osobnych baz zostaje bez zmian — to ona
nigdy nie była powodem wyłączenia przycisku, bo założenie drugiego
podmiotu to założenie drugiej BAZY, nie drugiego wiersza w tej.

Przycisk pokazuje procedurę `eliczydlo podmiot zaloz` z gotowym
poleceniem do skopiowania, zamiast prowadzić ją w oknie (
decyzja wariant węższy). Ekran awaryjny, który działa bez żadnego podmiotu, zakłada go
w oknie przez adapter `klienci/polecenia.zaloz_podmiot`, tę samą usługę co wiersz poleceń.
Przez łącze zakładanie jest odmową (`LOKALNY_TYLKO` w `klienci/zdalne.py`), bo katalog
leży na maszynie okna, zanim jest podmiot i łącze.
Powód jest w tym, co ta procedura zwraca: `uslugi.inicjacja.zaloz_podmiot`
kończy się LISTĄ CZYNNOŚCI WŁAŚCICIELA
— wniosek o certyfikat KSeF, zaszyfrowanie hasła do p12, VAT-R,
uzupełnienie pól, których program odmawia użyć, dopóki są puste. Okno
modalne, które zakłada katalog i zamyka się z komunikatem „gotowe",
przemilczałoby, że gotowe nie jest. Wiersz poleceń wypisuje tę listę i
zostawia ją na ekranie.

`uslugi.podmiot.opis_srodowiska` podnosi `BazaError`, gdyby
`podmiot` był pusty (baza podmieniona pod otwartym oknem — stan spoza
normalnego biegu programu, bo `WatekBazy.run` woła `zapewnij_podmiot`
PRZED pokazaniem okna głównego). Ten wyjątek idzie zwykłą drogą przez
`RouterBledow` do `pokaz_blad_domenowy` — jego `str` jest już
zdaniem dla użytkownika („Ta baza nie ma zapisanego właściciela.
Zamknij i otwórz program ponownie."), więc ten ekran nie potrzebuje
osobnej gałęzi kodu na ten stan."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (

    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.bez_polaczenia import BannerBezPolaczenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import (

    EtykietaElidowana,
    Karta,
    NakladkaZajetosci,
    PustyStan,
    STAN_INFORMACJA,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.podmiot import OpisSrodowiska

_POL_OPIS = "centrum_podmioty_opis_srodowiska"

_NAGLOWKI = ("Nazwa", "NIP", "Stan bazy", "Rozmiar bazy", "Migracje")

_PODPOWIEDZ_DODAJ_PODMIOT = (
    "Pokazuje procedurę założenia drugiej firmy — polecenie `eliczydlo "
    "podmiot zaloz` wraz z listą czynności, których program nie wykona za "
    "właściciela (certyfikat KSeF, VAT-R, hasła)."
)

_TYTUL_DODAJ_PODMIOT = "Jak dodać podmiot"

# `QLabel` bez zawijania podaje w
#: `minimumSizeHint` szerokość CAŁEGO tekstu — dla tytułu ekranu i dla
#: ścieżki pliku bazy to dyktowało oknu min. 951 px przy budżecie 928 px
#: (`SZEROKOSC_NAWIGACJI` odjęte od 1180, patrz `test_gui_budzet_1180.py`).
#: `EtykietaElidowana` (patrz jej docstring w `powloka.py`) odwraca to —
#: minimum jest STAŁE, treść skraca się wielokropkiem WYŁĄCZNIE gdy
#: faktycznie zabraknie miejsca, a pełny tekst zostaje w `toolTip`.
#: Dwie stałe lokalne (nie `styl.py` — to nie jest token wspólny, tylko
#: podłoga tych dwóch konkretnych etykiet na tym ekranie).
_SZEROKOSC_TYTULU_MIN = 200
#: Ścieżka NIE ma własnej podłogi (było 220 na
#: Linuksie z DejaVu Sans): minimum ekranu to suma wiersza kart —
#: stałe (ilustracja `PustyStan` 390 px, marginesy i odstępy, podłoga
#: ścieżki) plus tekst (najdłuższe słowo nagłówka pustego stanu, tytuł
#: karty „Wybrane środowisko”). Przy podłodze 220 na tekst zostawało
#: 15 px zapasu zmierzone na Segoe UI; szerszy krój przekraczał budżet
#: 928 px (930 px), choć budżet od kroju nie zależy — to 1180 minus
#: nawigacja o STAŁEJ szerokości. Bez podłogi minimum karty wyznacza jej
#: tytuł, który i tak musi być widoczny w całości, a ścieżka dostaje
#: całą szerokość kolumny i skraca się w niej wielokropkiem.
_SZEROKOSC_SCIEZKI_MIN = 0

#: Treść okna procedury. Świadomie NIE zakłada niczego na dysku — patrz
# docstring modułu, sekcja o zmianie.
_PROCEDURA_DODAJ_PODMIOT = (
    "Nowy podmiot to nowy katalog, nowy config.toml i NOWA BAZA — nie "
    "kolejny wiersz w tej. Zakłada je jedno polecenie:\n"
    "\n"
    "    eliczydlo podmiot zaloz --katalog <pusty katalog> --nip <NIP> "
    "--nazwa \"<nazwa firmy>\" --forma <jdg|sp_zoo|sp_cywilna> "
    "--data-rozpoczecia RRRR-MM-DD\n"
    "\n"
    "Forma w miejscu <jdg|sp_zoo|sp_cywilna> wpisz jedną wartość: jdg (jednoosobowa "
    "działalność, KPiR), sp_zoo (spółka z o.o., pełne księgi rachunkowe) albo sp_cywilna "
    "(spółka cywilna, KPiR). Bez niej polecenie odmawia, a formy nie zmienia się potem.\n"
    "\n"
    "Katalog ma stać POZA drzewem obecnego podmiotu — polecenie odmawia, "
    "gdy trafi na config.toml w katalogu nadrzędnym, bo wtedy ścieżki "
    "nowej firmy wskazywałyby na dane starej.\n"
    "\n"
    "Polecenie kończy się listą czynności, których program nie wykona za "
    "właściciela: wniosek o certyfikat KSeF na nowy NIP, zaszyfrowanie "
    "hasła do p12, VAT-R, uzupełnienie pól config.toml, których program "
    "odmawia użyć, dopóki są puste. Przeczytaj tę listę — bez niej nowa "
    "firma stoi, ale nic nie wyśle.\n"
    "\n"
    "Po założeniu podmiot pojawia się na liście w nagłówku tego okna i "
    "wolno się na niego przełączyć bez zamykania programu."
)


class EkranCentrumPodmioty(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        #: Powłoka okna — wiązana LENIWIE, przy pierwszym
        #: zleceniu (patrz `dialogi.PowlokaEkranu`). Od tej pory każde
        #: zlecenie idzie przez `self._kontekst.wyslij(self._watek, ...)`
        #: zamiast `self._watek.wykonaj`, a każda odpowiedź jest
        #: sprawdzana `przyjmij` — inaczej wynik zlecony dla podmiotu A
        #: wpadałby na ekran opisany podmiotem B.
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )

        # : NIE `powloka.naglowek_ekranu` (plain
        # `QLabel`, patrz stała `_SZEROKOSC_TYTULU_MIN` wyżej) — ten
        # ekran akurat leży na granicy budżetu 928 px, więc tytuł MUSI
        # mieć skończone minimum. Rola i format tekstu skopiowane z
        # `naglowek_ekranu`, żeby wygląd został identyczny z resztą
        # ekranów kartotek.
        self._naglowek = EtykietaElidowana(
            "Centrum systemu — Podmioty", _SZEROKOSC_TYTULU_MIN
        )
        self._naglowek.setProperty("rola", "tytul-ekranu")
        self._naglowek.setTextFormat(Qt.TextFormat.PlainText)

        # zasłona zajętości — rodzic `self` (żyje tak
        # długo jak ekran), wzorzec `bank.py::NakladkaZajetosci`.
        self._zaslona = NakladkaZajetosci(self)

        # Tryb zdalny bez połączenia: opis środowiska jest tylko na serwerze.
        self._banner_polaczenia = BannerBezPolaczenia(
            "Przywróć połączenie i użyj „Odśwież kopię” na pasku nad ekranem; ten ekran wczyta się wtedy sam."
        )

        self._tabela = QTableWidget(0, len(_NAGLOWKI))
        self._tabela.setHorizontalHeaderLabels(_NAGLOWKI)
        zastosuj_wyglad_tabeli(self._tabela)
        # Nadpisuje `SingleSelection` z `zastosuj_wyglad_tabeli` — ta
        # tabela ma DOKŁADNIE jeden wiersz (CHECK `id = 1`, patrz
        # docstring modułu) i nic w niej nie ma czego zaznaczać.
        self._tabela.setSelectionMode(QTableWidget.SelectionMode.NoSelection)

        # Pusta tabela ustępuje wyjaśnieniu — dopóki opis środowiska nie
        # jest jeszcze wczytany
        # (tuż po przełączeniu podmiotu, albo po błędzie sprzed pierwszego
        # udanego odczytu), tabela miałaby 0 wierszy i ŻADNEJ podpowiedzi
        # obok (w przeciwieństwie do innych ekranów kartotek, które mają
        # osobną etykietę „werdykt" na ten stan) — goła, niewyjaśniona
        # pustka. CHECK `id = 1` gwarantuje, że PO udanym odczycie wiersz
        # jest zawsze dokładnie jeden, więc `_pusty_stan` tu nigdy nie
        # znaczy „sprawdzono i nic nie ma" — zawsze „jeszcze nie sprawdzono".
        self._pusty_stan = PustyStan(
            stan=STAN_INFORMACJA,
            ilustracja="pusty-dokumenty",
            naglowek="Dane podmiotu nie zostały jeszcze wczytane",
            opis="Kliknij „Odśwież”, żeby pobrać stan bazy tego podmiotu.",
        )
        self._stos_tabela = QStackedWidget()
        self._stos_tabela.addWidget(self._tabela)
        self._stos_tabela.addWidget(self._pusty_stan)
        self._stos_tabela.setCurrentWidget(self._pusty_stan)

        self._etykieta_liczba = QLabel("Podmiotów w tej bazie: —")

        # : ścieżka pliku bazy pod Windows nie ma
        # spacji — `setWordWrap(True)` (poprzedni kod) łamie WYŁĄCZNIE po
        # ukośnikach wstecznych, więc `minimumSizeHint` i tak dyktowała
        # szerokość najdłuższego segmentu ścieżki (zmierzone: 262 px).
        # `EtykietaElidowana` daje stałe minimum, a pełna ścieżka zostaje
        # w `toolTip` (patrz jej docstring w `powloka.py`).
        self._panel_sciezka = EtykietaElidowana("", _SZEROKOSC_SCIEZKI_MIN)
        self._panel_zalegle = QLabel()
        self._panel_zalegle.setWordWrap(True)

        self._przycisk_dodaj = QPushButton("+ Dodaj podmiot")
        self._przycisk_dodaj.setProperty("rola", "glowny")
        # Czynny — patrz docstring modułu.
        # Wcześniej stało tu `setEnabled(False)` „NA STAŁE"; słowo
        # „stałe" opisywało decyzję, a decyzja się zmieniła.
        self._przycisk_dodaj.setToolTip(_PODPOWIEDZ_DODAJ_PODMIOT)
        self._przycisk_odswiez = QPushButton("Odśwież")

        pasek = QHBoxLayout()
        pasek.addWidget(self._przycisk_dodaj)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)

        karta_podmioty = Karta("Podmioty")
        pojemnik_pasek = QWidget()
        pojemnik_pasek.setLayout(pasek)
        karta_podmioty.dodaj(pojemnik_pasek)
        karta_podmioty.dodaj(self._stos_tabela)
        karta_podmioty.dodaj(self._etykieta_liczba)

        karta_srodowisko = Karta("Wybrane środowisko")
        karta_srodowisko.dodaj(self._panel_sciezka)
        karta_srodowisko.dodaj(self._panel_zalegle)
        karta_srodowisko.uklad.addStretch(1)

        wiersz_glowny = QHBoxLayout()
        wiersz_glowny.setSpacing(styl.ODSTEP_L)
        wiersz_glowny.addWidget(karta_podmioty, 2)
        wiersz_glowny.addWidget(karta_srodowisko, 1)

        uklad = QVBoxLayout(self)
        uklad.setSpacing(styl.ODSTEP_L)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._banner_polaczenia)
        uklad.addLayout(wiersz_glowny)
        uklad.addStretch()

        self._przycisk_odswiez.clicked.connect(self.odswiez)
        self._przycisk_dodaj.clicked.connect(self.pokaz_procedure_dodania)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_OPIS, self._blad)

    def pokaz_procedure_dodania(self) -> None:
        """`+ Dodaj podmiot`: pokazuje procedurę `eliczydlo podmiot
        zaloz` i NIC nie zakłada (decyzja — wariant
        węższy, uzasadnienie w docstringu modułu).

        Metoda jest publiczna, bo to jest zachowanie ekranu opisane
        wprost, a nie szczegół podpięcia przycisku — test ma prawo
        wywołać ją wprost, zamiast symulować kliknięcie."""
        QMessageBox.information(
            self, _TYTUL_DODAJ_PODMIOT, _PROCEDURA_DODAJ_PODMIOT
        )

    def odswiez(self) -> None:
        self._ustaw_ladowanie()
        self._kontekst.wyslij(
            self._watek, _POL_OPIS, polecenia.pobierz_opis_srodowiska
        )

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_odswiez.setEnabled(not zajety)
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    def _ustaw_ladowanie(self) -> None:
        self._ustaw_zajety(True)
        self._panel_sciezka.setText("")
        self._panel_zalegle.setText("")

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści panel NATYCHMIAST — inaczej pod
        nazwą nowego podmiotu leżałby przez chwilę opis poprzedniego.

        `_ustaw_zajety(False)`:
        bez tego, zlecenie w locie w chwili
        przełączenia zostawiało przycisk wyłączony NA ZAWSZE — zaległa
        odpowiedź ginie w `przyjmij` w `_wynik_gotowy`/`_blad`, nic już
        go nie odblokuje. Ta sama metoda zdejmuje też zasłonę (bloker
        — bezwarunkowe wywołanie tutaj, ten sam wzorzec co
        `kontrahenci.py::_podmiot_zmieniony`."""
        self._tabela.setRowCount(0)
        self._stos_tabela.setCurrentWidget(self._pusty_stan)
        self._etykieta_liczba.setText("Podmiotów w tej bazie: —")
        self._panel_sciezka.setText("")
        self._panel_zalegle.setText("")
        self._banner_polaczenia.hide()
        self._ustaw_zajety(False)

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem na ekran (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_OPIS:
            self._ustaw_zajety(False)
            self._banner_polaczenia.hide()
            self._pokaz_opis(wynik)  # type: ignore[arg-type]

    def _pokaz_opis(self, opis: OpisSrodowiska) -> None:
        self._stos_tabela.setCurrentWidget(self._tabela)
        self._tabela.setRowCount(1)
        migracje_tekst = f"{opis.migracje_zastosowane} / {opis.migracje_dostepne}"
        if opis.migracje_zalegle:
            migracje_tekst += f" (zaległe: {len(opis.migracje_zalegle)})"
        wartosci = (
            opis.podmiot.nazwa,
            opis.podmiot.entity_id,
            opis.integralnosc,
            opis.rozmiar_bazy_tekst,
            migracje_tekst,
        )
        for kolumna, wartosc in enumerate(wartosci):
            self._tabela.setItem(0, kolumna, QTableWidgetItem(wartosc))
        self._etykieta_liczba.setText("Podmiotów w tej bazie: 1")
        self._panel_sciezka.setText(f"Plik bazy: {opis.sciezka_bazy}")
        if opis.migracje_zalegle:
            self._panel_zalegle.setText(
                "Zaległe migracje: " + ", ".join(opis.migracje_zalegle)
            )
        else:
            self._panel_zalegle.setText("Zaległych migracji brak.")

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy`
        # wyżej ma tę zapadkę, `_blad` jej nie miała — błąd zaległego
        # zlecenia (z podmiotu, który właściciel już opuścił) pokazywałby
        # okno komunikatu opisujące podmiot, który nie jest już na
        # ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            return
        pokaz_blad_domenowy(self, wyjatek)
