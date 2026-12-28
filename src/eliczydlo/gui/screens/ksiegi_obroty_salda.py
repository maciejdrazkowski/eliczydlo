"""Ekran „Księgowość > Obroty i salda" — widoczny WYŁĄCZNIE dla podmiotu
prowadzącego księgi handlowe.

Zestawienie obrotów i sald ostatniego okresu obrotowego: bilans otwarcia,
obroty okresu i salda, konto po koncie, z wierszem sum na dole.

## Werdykt Wn = Ma jest treścią ekranu, nie oknem błędu

`uslugi.ksiegi.obroty_i_salda` CELOWO nie woła `sprawdz` — zestawienie,
które się nie domyka, jest dowodem, że do księgi trafiła kwota z
pominięciem zatwierdzenia dekretu, i właśnie po to się je robi. Ekran
pokazuje więc `zgadza_sie` jako werdykt pod tabelą, a nie podnosi
wyjątku: odmowa zamiast widoku odebrałaby tę jedną możliwość, w której
zestawienie się przydaje.

Jeden okres, bez przełącznika — tak samo i z tego samego powodu, co na
ekranie `Dziennik`. Nazwa okresu i dzień, na który liczone jest
zestawienie, stoją nad tabelą.

## Prezentacja

Warstwa PREZENTACJI korzysta ze wspólnych komponentów `gui.powloka`
(`Karta`, `PustyStan`, `NakladkaZajetosci`, `PanelSzczegolow`,
`zastosuj_wyglad_tabeli`): tabela po lewej i panel szczegółów
zaznaczonego konta po prawej. Kafli KPI świadomie nie ma — patrz ten
sam akapit w `ksiegi_plan_kont.py`. Werdykt
Wn = Ma jest osobną etykietą pod tabelą — to DOKŁADNIE treść, po którą
ten ekran istnieje, więc nie może zniknąć w żadnym układzie."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.polecenia import ObrotyISalda, WierszObrotow, WierszOkresuObrotowego
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    NakladkaZajetosci,
    PanelSzczegolow,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.uklady import uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy

_POL_OBROTY = "ksiegi_obroty_salda"
_POL_OKRESY = "ksiegi_obroty_salda_okresy"
_POL_ZAPISZ_CSV = "ksiegi_obroty_zapisz_csv"
_POL_ZAPISZ_KSIEGE = "ksiegi_obroty_zapisz_ksiege_csv"

_NAGLOWKI = (
    "Konto",
    "Nazwa",
    "BO Wn",
    "BO Ma",
    "Obroty Wn",
    "Obroty Ma",
    "Saldo Wn",
    "Saldo Ma",
    "Obroty mies. Wn",
    "Obroty mies. Ma",
)

_BRAK_OKRESU = (
    "Nie ma żadnego okresu obrotowego, więc nie ma czego zestawić. Okres "
    "zakłada polecenie `ksiegi okres otworz`."
)

_PUSTO = "W tym okresie nie ma jeszcze żadnego konta z zapisami ani bilansem otwarcia."

_ZGODNE = "Wn = Ma — zestawienie się domyka."

#: Naprawa (weryfikacja bram, re-weryfikacja) — patrz identyczny
#: komentarz przy `_ZAKRES` w `ksiegi_plan_kont.py`: zdanie kończyło się
#: kiedyś składnią CLI w backtickach.
_NIEZGODNE = (
    "Zestawienie SIĘ NIE DOMYKA. To nie jest stan do poprawienia wpisem: "
    "każdy zatwierdzony dekret ma sumę Wn równą sumie Ma, więc różnica "
    "znaczy, że kwota trafiła do bazy z pominięciem zatwierdzenia dekretu "
    "albo że odczyt liczy źle. Więcej szczegółów pokaże wiersz poleceń "
    "programu."
)

_SZCZEGOLY_PUSTO = "Wybierz konto w tabeli, aby zobaczyć jego szczegóły."

#: Szerokości kolumn NIEBĘDĄCYCH kolumną `Stretch` (indeks 1, „Nazwa") —
#: patrz identyczny komentarz w `ksiegi_plan_kont.py` (naprawa):
#: zmierzone `QFontMetrics.horizontalAdvance` na najszerszym realnym
#: tekście (nagłówek albo kwota z `formatuj_kwote`) plus padding komórki.
#: Naprawa dobrała te liczby bez pomiaru na realnej geometrii
#: 1180×820 — stąd „Saldo Ma” ucięte i poziomy pasek z re-weryfikacji.
_SZEROKOSCI_KOLUMN: dict[int, int] = {
    0: 61,  # Konto
    2: 66,  # BO Wn
    3: 66,  # BO Ma
    4: 90,  # Obroty Wn
    5: 90,  # Obroty Ma
    6: 82,  # Saldo Wn
    7: 82,  # Saldo Ma
    8: 100,  # Obroty mies. Wn
    9: 100,  # Obroty mies. Ma
}

#: Szerokość MINIMALNA kolumny `Stretch` („Nazwa”) — patrz identyczny
#: komentarz w `ksiegi_plan_kont.py` (naprawa).
_MINIMALNA_SZEROKOSC_NAZWY = 100

#: Tabela ma dziewięć kolumn o ustalonej szerokości (suma ok. 737 px) i kolumnę „Nazwa” o minimum 100 px. Obok siebie
#: z panelem szczegółów (140 px) nie mieściłyby się w 928 px szerokości ekranu bez poziomego przewijania, więc panel
#: idzie POD tabelę i tabela dostaje całą szerokość.


class EkranObrotySalda(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._wiersze: tuple[WierszObrotow, ...] = ()

        # Naprawa  — patrz identyczny komentarz w
        # `ksiegi_plan_kont.py`. Ten ekran NIE dostaje `podtytul_ekranu`:
        # w odróżnieniu od plan_kont/dziennik nigdy nie miał zdania
        # `_ZAKRES` pod tytułem (jedyne
        # dwa użycia podtytułu w programie zostają w plan_kont i dzienniku).
        self._naglowek = naglowek_ekranu("Obroty i salda")
        self._etykieta_okres = QLabel("Okres obrotowy: —")
        self._etykieta_okres.setWordWrap(True)
        # Okres wybiera właściciel z listy; bez wyboru zestawienie bierze ostatni okres, jak adapter.
        self._lista_okresow = QComboBox()
        self._lista_okresow.currentIndexChanged.connect(self._okres_zmieniony)

        self._tabela = QTableWidget(0, len(_NAGLOWKI))
        self._tabela.setHorizontalHeaderLabels(_NAGLOWKI)
        zastosuj_wyglad_tabeli(self._tabela)
        # Nazwa konta jest jedyną kolumną o zmiennej długości — kwoty i
        # numer konta mają ustaloną, krótką szerokość.
        naglowek_tabeli = self._tabela.horizontalHeader()
        naglowek_tabeli.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for kolumna, szerokosc in _SZEROKOSCI_KOLUMN.items():
            self._tabela.setColumnWidth(kolumna, szerokosc)
        # Bez tego progu ekran pod przewijaniem mógłby ścisnąć tabelę do kilku wierszy.
        self._tabela.setMinimumHeight(200)
        self._tabela.itemSelectionChanged.connect(self._zaznaczenie_zmienione)

        self._pusty_stan = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")

        self._stos = QStackedWidget()
        self._stos.addWidget(self._tabela)
        self._stos.addWidget(self._pusty_stan)

        self._etykieta_stan = QLabel("")
        self._etykieta_stan.setProperty("rola", "podpis")
        self._etykieta_stan.setWordWrap(True)
        self._etykieta_werdykt = QLabel("")
        self._etykieta_werdykt.setObjectName("obroty_salda_werdykt")
        self._etykieta_werdykt.setWordWrap(True)
        # Ostrzeżenie o poprzednim okresie, który nie jest zamknięty; liczby go nie zmieniają.
        self._etykieta_ostrzezenie = QLabel("")
        self._etykieta_ostrzezenie.setWordWrap(True)

        # Naprawa  — świadomie BEZ `rola="glowny"`, patrz
        # identyczny komentarz w `ksiegi_plan_kont.py`.
        self._przycisk_odswiez = QPushButton("Odśwież")
        self._przycisk_odswiez.clicked.connect(self.odswiez)

        naglowek_karty = QHBoxLayout()
        tytul_karty = QLabel("Obroty i salda")
        tytul_karty.setProperty("rola", "naglowek-karty")
        naglowek_karty.addWidget(tytul_karty)
        naglowek_karty.addStretch(1)
        naglowek_karty.addWidget(self._przycisk_odswiez)

        karta_tabeli = Karta()
        karta_tabeli.uklad.addLayout(naglowek_karty)
        karta_tabeli.dodaj(self._lista_okresow)
        karta_tabeli.dodaj(self._etykieta_okres)
        karta_tabeli.dodaj(self._stos, 1)
        karta_tabeli.dodaj(self._etykieta_stan)
        karta_tabeli.dodaj(self._etykieta_werdykt)
        karta_tabeli.dodaj(self._etykieta_ostrzezenie)

        # Eksport do CSV: zestawienie za ostatni okres (ten sam okres co tabela) i księga jednego konta.
        self._przycisk_csv = QPushButton("Zapisz zestawienie (CSV)")
        self._przycisk_csv.setObjectName("obroty_csv_przycisk")
        self._przycisk_csv.clicked.connect(self._zapisz_csv)
        self._konto = QLineEdit()
        self._konto.setObjectName("obroty_konto_pole")
        self._konto.setPlaceholderText("numer konta")
        self._z_analityka = QCheckBox("z analityką (konta podrzędne)")
        self._z_analityka.setObjectName("obroty_ksiega_z_analityka")
        self._przycisk_ksiega = QPushButton("Zapisz księgę konta (CSV)")
        self._przycisk_ksiega.setObjectName("obroty_ksiega_przycisk")
        self._przycisk_ksiega.clicked.connect(self._zapisz_ksiege)
        pasek_eksportu = QHBoxLayout()
        pasek_eksportu.addWidget(self._przycisk_csv)
        pasek_eksportu.addWidget(self._konto, 1)
        pasek_eksportu.addWidget(self._z_analityka)
        pasek_eksportu.addWidget(self._przycisk_ksiega)
        karta_tabeli.uklad.addLayout(pasek_eksportu)

        # Eksport zapisuje serwer (tryb zdalny): panel pobiera plik do katalogu podręcznego i otwiera go.
        self._panel_eksportu = PanelPlikowSerwera(watek, self, nazwa_rodzaju="eksport zestawienia")
        self._panel_eksportu.setObjectName("obroty_eksport_serwera")
        karta_tabeli.uklad.addWidget(self._panel_eksportu)

        self._szczegoly = PanelSzczegolow()
        self._szczegoly_pusto = QLabel(_SZCZEGOLY_PUSTO)
        self._szczegoly_pusto.setProperty("rola", "podpis")
        self._szczegoly_pusto.setWordWrap(True)

        # Naprawa — patrz identyczny komentarz w `ksiegi_plan_kont.py`:
        # tytuł `Karta.__init__` nie zawija się, więc przy wąskim panelu
        # wymuszał poziomy pasek przewijania na `panel_szczegolow`.
        tytul_szczegolow = QLabel("Szczegóły wybranego konta")
        tytul_szczegolow.setProperty("rola", "naglowek-karty")
        tytul_szczegolow.setWordWrap(True)

        karta_szczegolow = Karta()
        karta_szczegolow.uklad.addWidget(tytul_szczegolow)
        karta_szczegolow.dodaj(self._szczegoly_pusto)
        karta_szczegolow.dodaj(self._szczegoly)
        karta_szczegolow.uklad.addStretch(1)

        # Zapamiętane na `self` (naprawa) — patrz identyczny komentarz w
        # `ksiegi_plan_kont.py`.
        panel_szczegolow = self._panel_szczegolow = QScrollArea()
        panel_szczegolow.setWidget(karta_szczegolow)
        panel_szczegolow.setWidgetResizable(True)
        panel_szczegolow.setFrameShape(QScrollArea.Shape.NoFrame)
        panel_szczegolow.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred
        )

        # Ekran jest wyższy niż okno (tabela, eksport i panel pod spodem), więc przewija się w pionie.
        uklad = uklad_przewijany(self)
        # Węższy margines boczny: dziesięć kolumn i pasek przewijania ekranu zostawiają „Nazwie” co najmniej 100 px.
        uklad.setContentsMargins(
            styl.ODSTEP_L, styl.ODSTEP_XL, styl.ODSTEP_L, styl.ODSTEP_XL
        )
        uklad.setSpacing(styl.ODSTEP_M)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(karta_tabeli, 1)
        uklad.addWidget(panel_szczegolow)

        self._zaslona = NakladkaZajetosci(self)

        self._ustaw_szczegoly(None)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_OBROTY, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_OKRESY, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_ZAPISZ_CSV, self._blad_eksportu)
        self._watek.router_bledow.zarejestruj(_POL_ZAPISZ_KSIEGE, self._blad_eksportu)

    def _zapisz_csv(self) -> None:
        self._przycisk_csv.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPISZ_CSV,
            polecenia.zapisz_zestawienie_obrotow_csv,
            okres_id=self._wybrany_okres_id(),
            opis="Zestawienie obrotów i sald (CSV)",
        )

    def _zapisz_ksiege(self) -> None:
        konto = self._konto.text().strip()
        if not konto:
            QMessageBox.warning(self, "Brak konta", "Wpisz numer konta, którego księgę zapisać.")
            return
        self._przycisk_ksiega.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPISZ_KSIEGE,
            polecenia.zapisz_ksiege_glowna_csv,
            konto_numer=konto,
            okres_id=self._wybrany_okres_id(),
            z_analityka=self._z_analityka.isChecked(),
            opis=f"Księga konta {konto} (CSV)",
        )

    def odswiez(self) -> None:
        self._przycisk_odswiez.setEnabled(False)
        self._etykieta_werdykt.setText("")
        self._zaslona.pokaz("Wczytywanie zestawienia…")
        self._kontekst.wyslij(self._watek, _POL_OKRESY, polecenia.pobierz_okresy_obrotowe)

    def _wczytaj_zestawienie(self) -> None:
        self._zaslona.pokaz("Wczytywanie zestawienia…")
        self._kontekst.wyslij(
            self._watek,
            _POL_OBROTY,
            polecenia.pobierz_obroty_i_salda,
            okres_id=self._wybrany_okres_id(),
        )

    def _wybrany_okres_id(self) -> int | None:
        dane = self._lista_okresow.currentData()
        return dane if isinstance(dane, int) else None

    def _okres_zmieniony(self, _numer: int) -> None:
        if self._lista_okresow.count() > 0:
            self._wczytaj_zestawienie()

    def _pokaz_okresy(self, wiersze: tuple[WierszOkresuObrotowego, ...]) -> None:
        poprzedni = self._wybrany_okres_id()
        self._lista_okresow.blockSignals(True)
        self._lista_okresow.clear()
        for wiersz in wiersze:
            self._lista_okresow.addItem(wiersz.etykieta, wiersz.okres_id)
        # Najpierw ten, który był wybrany, a bez niego najnowszy (lista od najnowszego).
        indeks = self._lista_okresow.findData(poprzedni) if poprzedni is not None else -1
        self._lista_okresow.setCurrentIndex(indeks if indeks >= 0 else 0)
        self._lista_okresow.blockSignals(False)
        # Bez okresu zestawienie samo pokazuje stan „brak okresu”, więc wczytanie idzie zawsze.
        self._wczytaj_zestawienie()

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._wiersze = ()
        self._tabela.setRowCount(0)
        self._lista_okresow.blockSignals(True)
        self._lista_okresow.clear()
        self._lista_okresow.blockSignals(False)
        self._etykieta_okres.setText("Okres obrotowy: —")
        self._etykieta_stan.setText("")
        self._etykieta_werdykt.setText("")
        self._etykieta_ostrzezenie.setText("")
        self._panel_eksportu.ustaw_pliki([])
        self._przycisk_odswiez.setEnabled(True)
        self._zaslona.ukryj()
        self._stos.setCurrentWidget(self._tabela)
        self._ustaw_szczegoly(None)

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_OKRESY:
            self._pokaz_okresy(wynik)  # type: ignore[arg-type]
            return
        if id_polecenia == _POL_OBROTY:
            self._przycisk_odswiez.setEnabled(True)
            self._zaslona.ukryj()
            self._pokaz(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZAPISZ_CSV:
            self._przycisk_csv.setEnabled(True)
            self._panel_eksportu.ustaw_pliki([str(wynik)])
            plik = opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)
            QMessageBox.information(self, "Zapisano", f"Zestawienie obrotów i sald zapisane: {plik}")
        elif id_polecenia == _POL_ZAPISZ_KSIEGE:
            self._przycisk_ksiega.setEnabled(True)
            self._panel_eksportu.ustaw_pliki([str(wynik)])
            plik = opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)
            QMessageBox.information(self, "Zapisano", f"Księga konta zapisana: {plik}")

    def _wstaw(self, numer: int, wiersz: WierszObrotow) -> None:
        wartosci = (
            wiersz.konto_numer,
            wiersz.konto_nazwa,
            wiersz.bo_wn,
            wiersz.bo_ma,
            wiersz.obroty_wn,
            wiersz.obroty_ma,
            wiersz.saldo_wn,
            wiersz.saldo_ma,
            wiersz.obroty_wn_okres,
            wiersz.obroty_ma_okres,
        )
        for kolumna, wartosc in enumerate(wartosci):
            self._tabela.setItem(numer, kolumna, QTableWidgetItem(wartosc))

    def _pokaz(self, zestawienie: ObrotyISalda) -> None:
        self._ustaw_szczegoly(None)
        self._etykieta_ostrzezenie.setText(zestawienie.ostrzezenie or "")
        if not zestawienie.okres_nazwa:
            self._wiersze = ()
            self._etykieta_okres.setText("Okres obrotowy: —")
            self._tabela.setRowCount(0)
            self._etykieta_stan.setText(_BRAK_OKRESU)
            self._etykieta_werdykt.setText("")
            self._pusty_stan.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                naglowek="Nie ma żadnego okresu obrotowego",
                opis="Otwórz okres obrotowy w wierszu poleceń programu, poza tym oknem.",
            )
            self._stos.setCurrentWidget(self._pusty_stan)
            return
        self._etykieta_okres.setText(
            f"Okres obrotowy: {zestawienie.okres_nazwa} "
            f"(na dzień {zestawienie.na_dzien})"
        )
        # Wiersz sum jest OSTATNIM wierszem tabeli, nie osobnym paskiem:
        # zestawienie obrotów i sald robi się po to, żeby zsumować pionowo
        # i porównać sumy, więc suma ma stać w tej samej kolumnie, co
        # składniki.
        wiersze = zestawienie.wiersze
        # Wiersz sum NIE jest wybieralną pozycją planu kont — panel
        # szczegółów pyta o KONTO, a suma kontem nie jest. `_wiersze`
        # (użyte przez zaznaczenie) obejmuje więc wyłącznie wiersze kont;
        # sam wiersz sum trafia do tabeli osobno, poza tym zakresem.
        self._wiersze = wiersze
        self._tabela.setRowCount(len(wiersze) + (1 if zestawienie.sumy else 0))
        for numer, wiersz in enumerate(wiersze):
            self._wstaw(numer, wiersz)
        if zestawienie.sumy is not None:
            self._wstaw(len(wiersze), zestawienie.sumy)
        if wiersze:
            self._etykieta_stan.setText(f"Kont w zestawieniu: {len(wiersze)}.")
            self._etykieta_werdykt.setText(
                _ZGODNE if zestawienie.zgadza_sie else _NIEZGODNE
            )
            self._stos.setCurrentWidget(self._tabela)
        else:
            self._etykieta_stan.setText(_PUSTO)
            self._etykieta_werdykt.setText("")
            self._pusty_stan.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                naglowek="Brak kont z zapisami w tym okresie",
                opis=_PUSTO,
            )
            self._stos.setCurrentWidget(self._pusty_stan)

    def _zaznaczenie_zmienione(self) -> None:
        numery = sorted({indeks.row() for indeks in self._tabela.selectedIndexes()})
        if not numery or numery[0] >= len(self._wiersze):
            self._ustaw_szczegoly(None)
            return
        self._ustaw_szczegoly(self._wiersze[numery[0]])

    def _ustaw_szczegoly(self, wiersz: WierszObrotow | None) -> None:
        if wiersz is None:
            self._szczegoly.wyczysc()
            self._szczegoly.setVisible(False)
            self._szczegoly_pusto.setVisible(True)
            return
        self._szczegoly_pusto.setVisible(False)
        self._szczegoly.setVisible(True)
        self._szczegoly.ustaw(
            [
                ("Konto", wiersz.konto_numer),
                ("Nazwa", wiersz.konto_nazwa),
                ("BO Wn", wiersz.bo_wn),
                ("BO Ma", wiersz.bo_ma),
                ("Obroty Wn", wiersz.obroty_wn),
                ("Obroty Ma", wiersz.obroty_ma),
                ("Saldo Wn", wiersz.saldo_wn),
                ("Saldo Ma", wiersz.saldo_ma),
                ("Obroty mies. Wn", wiersz.obroty_wn_okres),
                ("Obroty mies. Ma", wiersz.obroty_ma_okres),
            ]
        )

    def _blad_eksportu(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_csv.setEnabled(True)
        self._przycisk_ksiega.setEnabled(True)
        pokaz_blad_domenowy(self, wyjatek)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_OBROTY:
            # Zestawienie poprzedniego okresu nie zostaje pod nowym wyborem: po nieudanym odczycie tabela, panel
            # szczegółów i etykieta okresu są puste, tak jak etykieta stanu mówi, że zestawienia nie wczytano.
            self._wiersze = ()
            self._tabela.setRowCount(0)
            self._etykieta_okres.setText("Okres obrotowy: —")
            self._ustaw_szczegoly(None)
        self._przycisk_odswiez.setEnabled(True)
        self._zaslona.ukryj()
        self._etykieta_stan.setText("Nie udało się wczytać zestawienia.")
        self._etykieta_werdykt.setText("")
        self._etykieta_ostrzezenie.setText("")
        pokaz_blad_domenowy(self, wyjatek)
