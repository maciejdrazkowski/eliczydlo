"""Ekran „Ile odłożyć” — rezerwa podatkowa przy wpłatach klienta i
zestawienie należne a wpłacone na dziś.

Ekran sam NIE liczy nic drugi raz. Kwoty przychodzą gotowe z
`uslugi.ile_odlozyc` przez `polecenia.pobierz_ile_odlozyc` (wpłaty
klientów z VAT-em per wpłata, rezerwa miesiąca: VAT, PIT, zdrowotna,
razem) i `polecenia.pobierz_zestawienie_nalezne_wplacone` (należne a
wpłacone w roku: VAT, PIT, zdrowotna, CIT) — te same funkcje co CLI
`podatki ile-odlozyc` i strona „/ile-odlozyc”.

Stan 6 (usługa zewnętrzna niedostępna) NIE DOTYCZY tego ekranu —
ścieżka pod adapterami czyta wyłącznie lokalną bazę (księga, rejestry
VAT, wyciągi, ewidencja wpłat), żadnego wywołania KSeF ani bramek MF.

„Nieznana” („—”) to odmowa z powodem, nie zero: powód z
`Skladnik.powod` idzie do opisu pod tabelą. Kwoty PIT i składki są
ZA CAŁY miesiąc (patrz docstring `uslugi.ile_odlozyc`) — ekran mówi to
zdaniem z uwag, nie próbuje ich dzielić po wierszach wpłat.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.bez_polaczenia import BannerBezPolaczenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.ile_odlozyc import (
    DaneIleOdlozyc,
    DaneZestawieniaRocznego,
    sprawdz_okres,
)

_POL_WPLATY = "ile_odlozyc_wplaty"
_POL_ZESTAWIENIE = "ile_odlozyc_zestawienie"

_KOLUMNY_WPLAT = ("Data", "Kwota", "Faktura", "VAT z faktury")
_INDEKS_DATA, _INDEKS_KWOTA, _INDEKS_FAKTURA, _INDEKS_VAT = range(4)

_KOLUMNY_ZESTAWIENIA = ("Podatek / składka", "Należne na dziś", "Wpłacone", "Różnica")
_INDEKS_NAZWA, _INDEKS_NALEZNE, _INDEKS_WPLACONE, _INDEKS_ROZNICA = range(4)


class EkranIleOdlozyc(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._dane: DaneIleOdlozyc | None = None
        self._zestawienie: DaneZestawieniaRocznego | None = None
        # Ile odczytów z bieżącego „Pokaż” jeszcze nie wróciło (wynik albo błąd).
        self._odczyty_w_toku = 0

        self._naglowek = naglowek_ekranu("Ile odłożyć")

        self._pole_okres = QLineEdit()
        self._pole_okres.setPlaceholderText("RRRR-MM")
        self._przycisk_pokaz = QPushButton("Pokaż")
        self._przycisk_pokaz.clicked.connect(self._pokaz)

        pasek_okres = QHBoxLayout()
        pasek_okres.addWidget(QLabel("Okres:"))
        pasek_okres.addWidget(self._pole_okres)
        pasek_okres.addWidget(self._przycisk_pokaz)
        pasek_okres.addStretch()

        self._baner = QLabel("Podaj okres (RRRR-MM) i kliknij „Pokaż”.")
        self._baner.setWordWrap(True)

        # --- karta wpłat klientów ---
        self._tabela_wplat = QTableWidget(0, len(_KOLUMNY_WPLAT))
        self._tabela_wplat.setHorizontalHeaderLabels(_KOLUMNY_WPLAT)
        self._tabela_wplat.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tabela_wplat.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_wplat.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._tabela_wplat.verticalHeader().setVisible(False)
        zastosuj_wyglad_tabeli(self._tabela_wplat)
        # Po `zastosuj_wyglad_tabeli`, bo ten ustawia tryb WSZYSTKICH sekcji na Interactive.
        naglowek_wplat = self._tabela_wplat.horizontalHeader()
        naglowek_wplat.setSectionResizeMode(_INDEKS_FAKTURA, QHeaderView.ResizeMode.ResizeToContents)

        self._etykieta_vat = QLabel("VAT z dopasowanych wpłat: —")
        self._etykieta_pit = QLabel("PIT — zaliczka miesiąca: —")
        self._etykieta_zdrowotna = QLabel("Składka zdrowotna: —")
        self._etykieta_razem = QLabel("Odłóż razem: —")
        self._etykieta_uwagi = QLabel("")
        self._etykieta_uwagi.setWordWrap(True)
        for etykieta in (
            self._etykieta_vat,
            self._etykieta_pit,
            self._etykieta_zdrowotna,
            self._etykieta_razem,
        ):
            etykieta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self._karta_wplat = Karta("Wpłaty klientów i rezerwa miesiąca")
        self._karta_wplat.dodaj(self._tabela_wplat, 1)
        self._karta_wplat.dodaj(self._etykieta_vat)
        self._karta_wplat.dodaj(self._etykieta_pit)
        self._karta_wplat.dodaj(self._etykieta_zdrowotna)
        self._karta_wplat.dodaj(self._etykieta_razem)
        self._karta_wplat.dodaj(self._etykieta_uwagi)

        # --- karta należne a wpłacone ---
        self._tabela_zestawienia = QTableWidget(0, len(_KOLUMNY_ZESTAWIENIA))
        self._tabela_zestawienia.setHorizontalHeaderLabels(_KOLUMNY_ZESTAWIENIA)
        self._tabela_zestawienia.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tabela_zestawienia.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_zestawienia.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._tabela_zestawienia.verticalHeader().setVisible(False)
        zastosuj_wyglad_tabeli(self._tabela_zestawienia)
        naglowek_zestawienia = self._tabela_zestawienia.horizontalHeader()
        naglowek_zestawienia.setSectionResizeMode(_INDEKS_NAZWA, QHeaderView.ResizeMode.ResizeToContents)

        self._etykieta_zestawienie_uwagi = QLabel("")
        self._etykieta_zestawienie_uwagi.setWordWrap(True)

        self._karta_zestawienia = Karta("Należne a wpłacone w roku")
        self._karta_zestawienia.dodaj(self._tabela_zestawienia, 1)
        self._karta_zestawienia.dodaj(self._etykieta_zestawienie_uwagi)

        self._pusty_stan = PustyStan(
            STAN_INFORMACJA,
            "pusty-dokumenty",
            "Pierwsze uruchomienie",
            "Brak danych na ekranie „Ile odłożyć”.",
            "To nie jest pusta tabela. Wpisz okres (RRRR-MM) powyżej i "
            "naciśnij „Pokaż”, żeby zobaczyć, ile z wpłat klientów odłożyć "
            "na VAT, a w firmie jednoosobowej także na zaliczkę PIT "
            "i składkę zdrowotną, oraz co jest należne, a co wpłacone "
            "w tym roku.",
        )
        przycisk_pusty_cta = QPushButton("Wpisz okres, aby zacząć")
        przycisk_pusty_cta.clicked.connect(self._pole_okres.setFocus)
        self._pusty_stan.dodaj_przycisk(przycisk_pusty_cta, glowny=True)

        self._banner_polaczenia = BannerBezPolaczenia(
            "Przywróć połączenie i użyj „Odśwież kopię” na pasku nad oknem, potem wpisz okres ponownie.",
            parent=self,
        )

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._banner_polaczenia)
        uklad.addLayout(pasek_okres)
        uklad.addWidget(self._pusty_stan)
        uklad.addWidget(self._karta_wplat, 1)
        uklad.addWidget(self._karta_zestawienia, 1)
        uklad.addStretch()

        self._zajetosc = NakladkaZajetosci(self)

        self._pokazano_wyniki(False)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_WPLATY, self._blad_wplat)
        router.zarejestruj(_POL_ZESTAWIENIE, self._blad_zestawienia)

    def _pokazano_wyniki(self, pokazano: bool) -> None:
        self._pusty_stan.setVisible(not pokazano)
        self._karta_wplat.setVisible(pokazano)
        self._karta_zestawienia.setVisible(pokazano)

    # --- pobieranie danych ---

    def _okres(self) -> str | None:
        okres = self._pole_okres.text().strip()
        if not okres:
            QMessageBox.warning(self, "Brak danych", "Podaj okres (RRRR-MM).")
            return None
        return okres

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka programu wchodzi do pola okresu. Nic nie czyta: odczyt zleca `odswiez`."""
        self._pole_okres.setText(okres)

    def odswiez(self) -> None:
        if self._pole_okres.text().strip():
            self._pokaz()

    def _pokaz(self) -> None:
        okres = self._okres()
        if okres is None:
            return
        try:
            sprawdz_okres(okres)
        except NieprawidloweDaneError as blad:
            # Zły okres nie zakłada zasłony: żaden odczyt nie zostanie wysłany.
            pokaz_blad_domenowy(self, blad)
            return
        self._dane = None
        self._zestawienie = None
        self._banner_polaczenia.hide()
        self._odczyty_w_toku = 2
        self._pokazano_wyniki(True)
        self._ustaw_zajety(True)
        # Dwa odczyty tej samej funkcji domenowej co strona i CLI; żaden
        # nie zapisuje, więc kolejność nie ma znaczenia.
        self._kontekst.wyslij(
            self._watek, _POL_WPLATY, polecenia.pobierz_ile_odlozyc, okres
        )
        self._kontekst.wyslij(
            self._watek,
            _POL_ZESTAWIENIE,
            polecenia.pobierz_zestawienie_nalezne_wplacone,
            int(okres[:4]),
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Routing po POLEU zlecenia, bez `isinstance` na klasie wyniku —
        # wzorzec ekranu „Płatności”: dataclassy odczytów lokalnych nie
        # muszą przechodzić przez kodek zdalny.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_WPLATY:
            self._dane = wynik  # type: ignore[assignment]
            self._pokaz_wplaty(wynik)  # type: ignore[arg-type]
            self._zakoncz_odczyt()
        elif id_polecenia == _POL_ZESTAWIENIE:
            self._zestawienie = wynik  # type: ignore[assignment]
            self._pokaz_zestawienie(wynik)  # type: ignore[arg-type]
            self._zakoncz_odczyt()

    def _zakoncz_odczyt(self) -> None:
        # Zasłona schodzi, gdy zakończą się OBA odczyty, każdy wynikiem albo
        # błędem. Błąd jednego nie może zostawić ekranu pod „Wczytywanie…”.
        self._odczyty_w_toku = max(self._odczyty_w_toku - 1, 0)
        if self._odczyty_w_toku == 0:
            self._ustaw_zajety(False)

    def _pokaz_wplaty(self, dane: DaneIleOdlozyc) -> None:
        self._tabela_wplat.setRowCount(len(dane.wplaty))
        for wiersz, w in enumerate(dane.wplaty):
            self._tabela_wplat.setItem(wiersz, _INDEKS_DATA, QTableWidgetItem(w.data))
            self._tabela_wplat.setItem(wiersz, _INDEKS_KWOTA, QTableWidgetItem(w.kwota_tekst))
            self._tabela_wplat.setItem(
                wiersz, _INDEKS_FAKTURA, QTableWidgetItem(w.faktura or "—")
            )
            self._tabela_wplat.setItem(wiersz, _INDEKS_VAT, QTableWidgetItem(w.vat_tekst))
        self._etykieta_vat.setText(f"VAT z dopasowanych wpłat: {dane.vat.napis()}")
        self._etykieta_pit.setText(f"PIT — zaliczka miesiąca: {dane.pit.napis()}")
        self._etykieta_zdrowotna.setText(
            f"Składka zdrowotna: {dane.zdrowotna.napis()}"
        )
        self._etykieta_razem.setText(f"Odłóż razem: {dane.razem.napis()}")
        powody = [s.powod for s in (dane.vat, dane.pit, dane.zdrowotna) if s.powod]
        self._etykieta_uwagi.setText("\n".join((*dane.uwagi, *powody)))

    def _pokaz_zestawienie(self, dane: DaneZestawieniaRocznego) -> None:
        self._tabela_zestawienia.setRowCount(len(dane.wiersze))
        for wiersz, w in enumerate(dane.wiersze):
            self._tabela_zestawienia.setItem(
                wiersz, _INDEKS_NAZWA, QTableWidgetItem(w.nazwa)
            )
            self._tabela_zestawienia.setItem(
                wiersz, _INDEKS_NALEZNE, QTableWidgetItem(w.nalezne.napis())
            )
            self._tabela_zestawienia.setItem(
                wiersz, _INDEKS_WPLACONE, QTableWidgetItem(w.wplacone_tekst())
            )
            self._tabela_zestawienia.setItem(
                wiersz, _INDEKS_ROZNICA, QTableWidgetItem(w.roznica_tekst)
            )
        powody = [w.nalezne.powod for w in dane.wiersze if w.nalezne.powod]
        self._etykieta_zestawienie_uwagi.setText("\n".join((*dane.uwagi, *powody)))

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        # Zapadka: wynik zaległego zlecenia sprzed przełączenia podmiotu
        # nie dotyka ekranu (patrz `_blad_wplat`), więc nie wróci i nie zejmie
        # zasłony: licznik zerujemy tu, zasłona schodzi od razu.
        self._dane = None
        self._zestawienie = None
        self._odczyty_w_toku = 0
        self._ustaw_zajety(False)
        self._tabela_wplat.setRowCount(0)
        self._tabela_zestawienia.setRowCount(0)
        self._baner.setText(
            f"Podmiot: {entity_id}. Podaj okres (RRRR-MM) i kliknij „Pokaż”."
        )
        self._etykieta_vat.setText("VAT z dopasowanych wpłat: —")
        self._etykieta_pit.setText("PIT — zaliczka miesiąca: —")
        self._etykieta_zdrowotna.setText("Składka zdrowotna: —")
        self._etykieta_razem.setText("Odłóż razem: —")
        self._etykieta_uwagi.setText("")
        self._etykieta_zestawienie_uwagi.setText("")

    def _blad_wplat(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._dane = None
        self._tabela_wplat.setRowCount(0)
        self._etykieta_vat.setText("VAT z dopasowanych wpłat: NIE WIADOMO — błąd wczytywania.")
        self._etykieta_pit.setText("PIT — zaliczka miesiąca: NIE WIADOMO — błąd wczytywania.")
        self._etykieta_zdrowotna.setText("Składka zdrowotna: NIE WIADOMO — błąd wczytywania.")
        self._etykieta_razem.setText("Odłóż razem: NIE WIADOMO — błąd wczytywania.")
        self._etykieta_uwagi.setText("")
        self._zakoncz_odczyt()
        # Odczyt bez połączenia to baner, nie okno błędu. Kwoty poprzedniego okresu są już wyczyszczone.
        if self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            return
        pokaz_blad_domenowy(self, wyjatek)

    def _blad_zestawienia(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._zestawienie = None
        self._tabela_zestawienia.setRowCount(0)
        self._etykieta_zestawienie_uwagi.setText(
            "NIE WIADOMO — błąd wczytywania zestawienia. Zmień okres albo spróbuj ponownie."
        )
        self._zakoncz_odczyt()
        if self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            return
        pokaz_blad_domenowy(self, wyjatek)

    # --- stan przycisków ---

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        self._przycisk_pokaz.setEnabled(not zajety)
        self._pole_okres.setEnabled(not zajety)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zajetosc.pokaz("Wczytywanie…")
        else:
            self._zajetosc.ukryj()
