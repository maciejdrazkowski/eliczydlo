"""Ekran „Prognoza gotówki” — saldo z wyciągów i ruchy oczekiwane w
oknach 30 i 90 dni.

Ekran sam NIE liczy nic drugi raz. Cały zestaw przychodzi gotowy z
`uslugi.prognoza_gotowki` przez `polecenia.pobierz_prognoze_gotowki` —
ta sama funkcja co CLI `prognoza gotowki` i strona „/prognoza-gotowki”.
Kwoty podatków pochodzą z rozliczenia miesiąca, terminy z tego samego
źródła co Skrzynka; pozycje bez kwoty stoją na osobnej liście z powodem
i nie wchodzą do sum.

Odczyt jest lokalny i bez sieci, ale kosztowniejszy niż jeden kafel
(rozliczenie kilku miesięcy, raport rozrachunków), więc ekran ładuje
się na żądanie przyciskiem „Odśwież” — nie przy starcie programu, żeby
nie zamrażać jednego wątku kolejki bazy.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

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
from eliczydlo.uslugi.prognoza_gotowki import PrognozaGotowki

_POL_PROGNOZA = "prognoza_gotowki_zestaw"

_KOLUMNY_WPLAT = ("Termin", "Okno", "Wpłata", "Do zapłaty", "Uwaga")
_INDEKS_W_TERMIN, _INDEKS_W_OKNO, _INDEKS_W_NAZWA, _INDEKS_W_DO, _INDEKS_W_UWAGA = range(5)

_KOLUMNY_NALEZNOSCI = ("Termin", "Okno", "Faktura", "Kontrahent", "Kwota")
_INDEKS_N_TERMIN, _INDEKS_N_OKNO, _INDEKS_N_NUMER, _INDEKS_N_KONTRAHENT, _INDEKS_N_KWOTA = range(5)

_KOLUMNY_BEZ_KWOTY = ("Termin", "Rodzaj", "Opis")
_INDEKS_B_TERMIN, _INDEKS_B_RODZAJ, _INDEKS_B_OPIS = range(3)


class EkranPrognozaGotowki(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._dane: PrognozaGotowki | None = None

        self._naglowek = naglowek_ekranu("Prognoza gotówki")

        self._przycisk_odswiez = QPushButton("Odśwież")
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        pasek = QHBoxLayout()
        pasek.addWidget(self._przycisk_odswiez)
        pasek.addStretch()

        self._baner = QLabel(
            "Kliknij „Odśwież”, żeby policzyć prognozę na 30 i 90 dni."
        )
        self._baner.setWordWrap(True)

        # --- karta podsumowania ---
        self._etykieta_saldo = QLabel("Saldo z wyciągów: —")
        self._etykieta_30 = QLabel("Prognoza na 30 dni: —")
        self._etykieta_90 = QLabel("Prognoza na 90 dni: —")
        self._etykieta_uwagi = QLabel("")
        self._etykieta_uwagi.setWordWrap(True)
        self._karta_podsumowanie = Karta("Podsumowanie")
        self._karta_podsumowanie.dodaj(self._etykieta_saldo)
        self._karta_podsumowanie.dodaj(self._etykieta_30)
        self._karta_podsumowanie.dodaj(self._etykieta_90)
        self._karta_podsumowanie.dodaj(self._etykieta_uwagi)

        # --- karta wpłat ---
        self._tabela_wplat = QTableWidget(0, len(_KOLUMNY_WPLAT))
        self._tabela_wplat.setHorizontalHeaderLabels(_KOLUMNY_WPLAT)
        self._tabela_wplat.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tabela_wplat.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_wplat.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._tabela_wplat.verticalHeader().setVisible(False)
        zastosuj_wyglad_tabeli(self._tabela_wplat)
        # Po `zastosuj_wyglad_tabeli`, bo ten ustawia tryb WSZYSTKICH sekcji na Interactive.
        naglowek_wplat = self._tabela_wplat.horizontalHeader()
        naglowek_wplat.setSectionResizeMode(_INDEKS_W_NAZWA, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_wplat.setSectionResizeMode(_INDEKS_W_UWAGA, QHeaderView.ResizeMode.ResizeToContents)
        self._karta_wplat = Karta("Wpłaty podatków i ZUS")
        self._karta_wplat.dodaj(self._tabela_wplat, 1)

        # --- karta należności ---
        self._tabela_naleznosci = QTableWidget(0, len(_KOLUMNY_NALEZNOSCI))
        self._tabela_naleznosci.setHorizontalHeaderLabels(_KOLUMNY_NALEZNOSCI)
        self._tabela_naleznosci.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tabela_naleznosci.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_naleznosci.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._tabela_naleznosci.verticalHeader().setVisible(False)
        zastosuj_wyglad_tabeli(self._tabela_naleznosci)
        naglowek_naleznosci = self._tabela_naleznosci.horizontalHeader()
        naglowek_naleznosci.setSectionResizeMode(_INDEKS_N_KONTRAHENT, QHeaderView.ResizeMode.ResizeToContents)
        self._karta_naleznosci = Karta("Należności — nieopłacone faktury sprzedaży")
        self._karta_naleznosci.dodaj(self._tabela_naleznosci, 1)

        # --- karta bez kwoty albo bez terminu ---
        self._tabela_bez_kwoty = QTableWidget(0, len(_KOLUMNY_BEZ_KWOTY))
        self._tabela_bez_kwoty.setHorizontalHeaderLabels(_KOLUMNY_BEZ_KWOTY)
        self._tabela_bez_kwoty.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tabela_bez_kwoty.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_bez_kwoty.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._tabela_bez_kwoty.verticalHeader().setVisible(False)
        zastosuj_wyglad_tabeli(self._tabela_bez_kwoty)
        naglowek_bez_kwoty = self._tabela_bez_kwoty.horizontalHeader()
        naglowek_bez_kwoty.setSectionResizeMode(_INDEKS_B_OPIS, QHeaderView.ResizeMode.ResizeToContents)
        self._etykieta_bez_kwoty = QLabel("")
        self._etykieta_bez_kwoty.setWordWrap(True)
        self._karta_bez_kwoty = Karta("Faktury zakupu nieopłacone i pozycje bez kwoty")
        self._karta_bez_kwoty.dodaj(self._tabela_bez_kwoty, 1)
        self._karta_bez_kwoty.dodaj(self._etykieta_bez_kwoty)

        self._pusty_stan = PustyStan(
            STAN_INFORMACJA,
            "pusty-dokumenty",
            "Pierwsze uruchomienie",
            "Brak danych na ekranie „Prognoza gotówki”.",
            "To nie jest pusta tabela. Naciśnij „Odśwież”, żeby zobaczyć "
            "saldo z wyciągów bankowych i ruchy oczekiwane w oknach 30 "
            "i 90 dni: wpływy z faktur sprzedaży, faktury zakupu nieopłacone "
            "oraz wpłaty podatków i ZUS z terminarza.",
        )
        przycisk_pusty_cta = QPushButton("Odśwież prognozę")
        przycisk_pusty_cta.clicked.connect(self.odswiez)
        self._pusty_stan.dodaj_przycisk(przycisk_pusty_cta, glowny=True)

        self._banner_polaczenia = BannerBezPolaczenia(
            "Przywróć połączenie i użyj „Odśwież kopię” na pasku nad oknem, potem odśwież prognozę.",
            parent=self,
        )

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(pasek)
        uklad.addWidget(self._banner_polaczenia)
        uklad.addWidget(self._baner)
        uklad.addWidget(self._pusty_stan)
        uklad.addWidget(self._karta_podsumowanie)
        uklad.addWidget(self._karta_wplat, 1)
        uklad.addWidget(self._karta_naleznosci, 1)
        uklad.addWidget(self._karta_bez_kwoty, 1)
        uklad.addStretch()

        self._zajetosc = NakladkaZajetosci(self)

        self._pokazano_wyniki(False)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_PROGNOZA, self._blad_prognozy)

    def _pokazano_wyniki(self, pokazano: bool) -> None:
        self._pusty_stan.setVisible(not pokazano)
        self._karta_podsumowanie.setVisible(pokazano)
        self._karta_wplat.setVisible(pokazano)
        self._karta_naleznosci.setVisible(pokazano)
        self._karta_bez_kwoty.setVisible(pokazano)

    # --- pobieranie danych ---

    def odswiez(self) -> None:
        """Zleca przeliczenie prognozy. Na żądanie — patrz docstring
        modułu; przy starcie programu i zmianie podmiotu ekran czyści
        widok zamiast liczyć."""
        self._pokazano_wyniki(True)
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_PROGNOZA, polecenia.pobierz_prognoze_gotowki
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_PROGNOZA:
            self._banner_polaczenia.hide()
            self._dane = wynik  # type: ignore[assignment]
            self._pokaz_prognoze(wynik)  # type: ignore[arg-type]
            self._ustaw_zajety(False)

    def _pokaz_prognoze(self, dane: PrognozaGotowki) -> None:
        if dane.saldo_razem is not None:
            self._etykieta_saldo.setText(
                f"Saldo z wyciągów: {dane.saldo_razem_tekst} "
                f"({len(dane.salda)} rachunek/rachunki)"
            )
        else:
            # Powód braku salda jest na liście uwag niżej, więc etykieta go nie powtarza.
            self._etykieta_saldo.setText("Saldo z wyciągów: —")
        self._etykieta_30.setText(
            f"Prognoza na {dane.okno_30.etykieta} (do {dane.okno_30.do_dnia}): "
            f"{dane.okno_30.prognoza_tekst} — wpływy {dane.okno_30.wplywy_tekst}, "
            f"wydatki {dane.okno_30.wydatki_tekst}"
        )
        self._etykieta_90.setText(
            f"Prognoza na {dane.okno_90.etykieta} (do {dane.okno_90.do_dnia}): "
            f"{dane.okno_90.prognoza_tekst} — wpływy {dane.okno_90.wplywy_tekst}, "
            f"wydatki {dane.okno_90.wydatki_tekst}"
        )
        linie_salda = [
            f"Rachunek {s.rachunek}: {s.saldo_tekst}"
            + (f" (stan {s.na_dzien.isoformat()})" if s.na_dzien else "")
            + (f"; {s.powod}" if s.powod else "")
            for s in dane.salda
        ]
        uwagi = [*linie_salda, *dane.uwagi]
        for okno in (dane.okno_30, dane.okno_90):
            uwagi.extend(f"{okno.etykieta}: {u}" for u in okno.uzupelnienia)
        self._etykieta_uwagi.setText("\n".join(uwagi))

        self._tabela_wplat.setRowCount(len(dane.wplaty))
        for wiersz, w in enumerate(dane.wplaty):
            do_zaplaty = w.pozostalo_tekst or "—"
            uwaga = w.szacunek_tekst if w.szacunek else w.status
            self._tabela_wplat.setItem(wiersz, _INDEKS_W_TERMIN, QTableWidgetItem(w.termin.isoformat()))
            self._tabela_wplat.setItem(wiersz, _INDEKS_W_OKNO, QTableWidgetItem(w.okno))
            self._tabela_wplat.setItem(wiersz, _INDEKS_W_NAZWA, QTableWidgetItem(f"{w.nazwa} za {w.okres}"))
            self._tabela_wplat.setItem(wiersz, _INDEKS_W_DO, QTableWidgetItem(do_zaplaty))
            self._tabela_wplat.setItem(wiersz, _INDEKS_W_UWAGA, QTableWidgetItem(uwaga))

        self._tabela_naleznosci.setRowCount(len(dane.naleznosci))
        for wiersz, n in enumerate(dane.naleznosci):
            termin = n.termin.isoformat() if n.termin else "—"
            self._tabela_naleznosci.setItem(wiersz, _INDEKS_N_TERMIN, QTableWidgetItem(termin))
            self._tabela_naleznosci.setItem(wiersz, _INDEKS_N_OKNO, QTableWidgetItem(n.okno))
            self._tabela_naleznosci.setItem(wiersz, _INDEKS_N_NUMER, QTableWidgetItem(n.numer))
            self._tabela_naleznosci.setItem(wiersz, _INDEKS_N_KONTRAHENT, QTableWidgetItem(n.kontrahent))
            self._tabela_naleznosci.setItem(wiersz, _INDEKS_N_KWOTA, QTableWidgetItem(n.brutto_tekst))

        wiersze_bez_kwoty = [
            *(
                (
                    z.termin.isoformat() if z.termin else "—",
                    "zakup",
                    f"{z.numer} — {z.sprzedawca}: {z.brutto_tekst}; {z.okno}"
                    + (f"; {z.powod_bez_terminu}" if z.powod_bez_terminu else ""),
                )
                for z in dane.zakupy
            ),
            *(
                (p.termin.isoformat() if p.termin else "—", p.rodzaj, p.opis)
                for p in dane.bez_kwoty
            ),
        ]
        self._tabela_bez_kwoty.setRowCount(len(wiersze_bez_kwoty))
        for wiersz, (termin, rodzaj, opis) in enumerate(wiersze_bez_kwoty):
            self._tabela_bez_kwoty.setItem(wiersz, _INDEKS_B_TERMIN, QTableWidgetItem(termin))
            self._tabela_bez_kwoty.setItem(wiersz, _INDEKS_B_RODZAJ, QTableWidgetItem(rodzaj))
            self._tabela_bez_kwoty.setItem(wiersz, _INDEKS_B_OPIS, QTableWidgetItem(opis))
        self._etykieta_bez_kwoty.setText(
            "Faktury zakupu wchodzą do wydatków okna, gdy termin z dokumentu KSeF "
            "wpada w okno. Zaległe według ksiąg (termin przed dniem prognozy, bez "
            "wyciągu), bez terminu, w walucie obcej i dalej niż 90 dni stoją poza sumą. "
            "Złożenia i terminy obowiązków bez kwoty nie wchodzą do sum."
        )

    def _wyczysc_wyniki(self) -> None:
        """Stary odczyt nie zostaje na ekranie jako aktualny: tabele, kwoty w karcie
        podsumowania i opis pod trzecią tabelą wracają do stanu sprzed odczytu."""
        self._tabela_wplat.setRowCount(0)
        self._tabela_naleznosci.setRowCount(0)
        self._tabela_bez_kwoty.setRowCount(0)
        self._etykieta_saldo.setText("Saldo z wyciągów: —")
        self._etykieta_30.setText("Prognoza na 30 dni: —")
        self._etykieta_90.setText("Prognoza na 90 dni: —")
        self._etykieta_uwagi.setText("")
        self._etykieta_bez_kwoty.setText("")

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._dane = None
        self._wyczysc_wyniki()
        self._baner.setText(
            f"Podmiot: {entity_id}. Kliknij „Odśwież”, żeby policzyć prognozę."
        )
        self._pokazano_wyniki(False)
        self._ustaw_zajety(False)

    def _blad_prognozy(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._dane = None
        self._wyczysc_wyniki()
        self._etykieta_uwagi.setText("NIE WIADOMO — błąd wczytywania prognozy.")
        self._ustaw_zajety(False)
        # Odczyt bez połączenia nie jest czynnością użytkownika: baner mówi, czego brakuje, bez okna błędu.
        if self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            return
        pokaz_blad_domenowy(self, wyjatek)

    # --- stan przycisków ---

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_odswiez.setEnabled(not zajety)
        if zajety:
            self._zajetosc.pokaz("Liczenie prognozy…")
        else:
            self._zajetosc.ukryj()
