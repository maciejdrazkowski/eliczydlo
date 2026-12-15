"""Ekran „Księgowość > Dziennik" — widoczny WYŁĄCZNIE dla podmiotu
prowadzącego księgi handlowe.

Chronologiczna lista dekretów OSTATNIEGO okresu obrotowego: numer, obie
daty, opis, status (`roboczy` / `zatwierdzony` / `stornowany`) i numer
dowodu źródłowego, gdy dekret go ma.

## Jeden okres, i to jest napisane na ekranie

Przełącznika okresów tu nie ma — buduje minimum, którego
brakowało nawigacji spółki, a nie pełny przegląd ksiąg. Ekran nazywa
okres, który pokazuje, razem z jego datami i statusem, więc nie udaje
przeglądu całości. Rozszerzenie o wybór okresu jest osobną robotą i
zostało wypisane jako odłożone.

## Pusty dziennik, brak okresu — dwa różne zdania

Świeżo założona spółka nie ma ani okresu obrotowego, ani dekretów. To są
DWA różne stany i mają dwa różne zdania, bo prowadzą do dwóch różnych
czynności: brak okresu naprawia `ksiegi okres otworz`, pusty dziennik —
zaksięgowanie czegokolwiek. Jedno zdanie „nic tu nie ma" kazałoby
zgadywać, którego z nich dotyczy.

## Prezentacja

Warstwa PREZENTACJI korzysta ze wspólnych komponentów `gui.powloka`
(`Karta`, `PustyStan`, `NakladkaZajetosci`, `PanelSzczegolow`,
`zastosuj_wyglad_tabeli`): tabela po lewej i panel szczegółów
zaznaczonego dekretu po prawej. Kafli KPI świadomie nie ma — patrz ten
sam akapit w `ksiegi_plan_kont.py`, dotyczy identycznie tego ekranu."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import opis_pliku
from eliczydlo.gui.polecenia import DziennikOkresu, WierszDziennika
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    NakladkaZajetosci,
    PanelSzczegolow,
    PustyStan,
    naglowek_ekranu,
    podtytul_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy

_POL_DZIENNIK = "ksiegi_dziennik"
_POL_OSOBA = "ksiegi_dziennik_osoba"
_POL_WYDRUK = "ksiegi_dziennik_wydruk"

_NAGLOWKI = (
    "Nr",
    "Data operacji",
    "Data zaksięgowania",
    "Opis",
    "Status",
    "Dokument",
)

_BRAK_OKRESU = (
    "Nie ma żadnego okresu obrotowego, więc nie ma czego pokazać. Okres "
    "zakłada polecenie `ksiegi okres otworz` — program go nie zgaduje, bo "
    "pierwszy okres spółki wolno połączyć z rokiem następnym."
)

_PUSTY = "Ten okres nie ma jeszcze ani jednego dekretu."

#: Naprawa (weryfikacja bram, re-weryfikacja) — patrz identyczny
#: komentarz przy `_ZAKRES` w `ksiegi_plan_kont.py`: to zdanie stało
#: kiedyś ze składnią CLI w backtickach.
_ZAKRES = (
    "Ten ekran POKAZUJE dziennik i nie księguje w nim dekretów. Tu można "
    "wskazać osobę odpowiedzialną za zapisy i zrobić wydruk dziennika; "
    "zaksięgowanie nowego dekretu i jego storno robi się poza tym oknem."
)

_SZCZEGOLY_PUSTO = "Wybierz dekret w tabeli, aby zobaczyć jego szczegóły."

#: Szerokości kolumn NIEBĘDĄCYCH kolumną `Stretch` (indeks 3, „Opis") —
#: patrz identyczny komentarz w `ksiegi_plan_kont.py` (naprawa):
#: zmierzone `QFontMetrics.horizontalAdvance` na najszerszym realnym
#: tekście (nagłówek albo wartość domenowa — „Status” dopuszcza
#: „zatwierdzony”, `ksiegi/model.py` `StatusDekretu`) plus padding
#: komórki. Naprawa dobrała te liczby bez pomiaru na realnej
#: geometrii 1180×820 — stąd „Opis”→„DE…” z re-weryfikacji.
_SZEROKOSCI_KOLUMN: dict[int, int] = {
    0: 41,  # Nr
    1: 104,  # Data operacji
    2: 141,  # Data zaksięgowania
    4: 118,  # Status (najszersze: "zatwierdzony"; +16px zapasu nad
    # zmierzonym minimum — sam pomiar `horizontalAdvance` ciął "zatwierdz…"
    # na zrzucie, zapas wzięty z nadwyżki kolumny "Opis")
    5: 85,  # Dokument
}

#: Szerokość MINIMALNA kolumny `Stretch` („Opis”) — patrz identyczny
#: komentarz w `ksiegi_plan_kont.py` (naprawa). 130 px, więcej niż
#: tam: opis dekretu jest GŁÓWNĄ czytaną treścią tego ekranu, nie
#: pomocniczym polem.
_MINIMALNA_SZEROKOSC_OPISU = 130

#: Szerokość MAKSYMALNA panelu szczegółów, nie stretch factor — patrz
#: identyczny komentarz w `ksiegi_plan_kont.py` (naprawa, weryfikacja
#: bram): stretch 3:2 na korzyść tabeli dawał na zrzucie odwrotny wynik,
#: bo `QScrollArea` prawego panelu bierze `sizeHint` od zawartości, a nie
#: od stretch factora. Twardy limit gwarantuje tabeli resztę miejsca.
#:
#: Naprawa: zmniejszone z 380 — patrz identyczny komentarz w
#: `ksiegi_plan_kont.py`.
_SZEROKOSC_PANELU_SZCZEGOLOW = 140


class EkranDziennik(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._wiersze: tuple[WierszDziennika, ...] = ()

        # Naprawa  — patrz identyczny komentarz w
        # `ksiegi_plan_kont.py`.
        self._naglowek = naglowek_ekranu("Dziennik")
        self._podtytul = podtytul_ekranu(_ZAKRES)
        self._etykieta_okres = QLabel("Okres obrotowy: —")
        self._etykieta_okres.setWordWrap(True)

        self._tabela = QTableWidget(0, len(_NAGLOWKI))
        self._tabela.setHorizontalHeaderLabels(_NAGLOWKI)
        zastosuj_wyglad_tabeli(self._tabela)
        # Opis dekretu jest jedynym polem o zmiennej, potencjalnie długiej
        # treści — reszta kolumn (numer, obie daty, status, dokument) ma
        # ustaloną, krótką szerokość.
        naglowek_tabeli = self._tabela.horizontalHeader()
        naglowek_tabeli.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for kolumna, szerokosc in _SZEROKOSCI_KOLUMN.items():
            self._tabela.setColumnWidth(kolumna, szerokosc)
        self._tabela.itemSelectionChanged.connect(self._zaznaczenie_zmienione)

        self._pusty_stan = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")

        self._stos = QStackedWidget()
        self._stos.addWidget(self._tabela)
        self._stos.addWidget(self._pusty_stan)

        self._etykieta_stan = QLabel("")
        self._etykieta_stan.setProperty("rola", "podpis")
        self._etykieta_stan.setWordWrap(True)

        # Naprawa  — świadomie BEZ `rola="glowny"`, patrz
        # identyczny komentarz w `ksiegi_plan_kont.py`.
        self._przycisk_odswiez = QPushButton("Odśwież")
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        self._przycisk_osoba = QPushButton("Osoba odpowiedzialna…")
        self._przycisk_osoba.clicked.connect(self.ustal_osobe)
        self._przycisk_wydruk = QPushButton("Wydruk dziennika")
        self._przycisk_wydruk.clicked.connect(self.wydruk)

        naglowek_karty = QHBoxLayout()
        tytul_karty = QLabel("Dziennik")
        tytul_karty.setProperty("rola", "naglowek-karty")
        naglowek_karty.addWidget(tytul_karty)
        naglowek_karty.addStretch(1)
        naglowek_karty.addWidget(self._przycisk_osoba)
        naglowek_karty.addWidget(self._przycisk_wydruk)
        naglowek_karty.addWidget(self._przycisk_odswiez)

        karta_tabeli = Karta()
        karta_tabeli.uklad.addLayout(naglowek_karty)
        karta_tabeli.dodaj(self._etykieta_okres)
        karta_tabeli.dodaj(self._stos, 1)
        karta_tabeli.dodaj(self._etykieta_stan)

        self._szczegoly = PanelSzczegolow()
        self._szczegoly_pusto = QLabel(_SZCZEGOLY_PUSTO)
        self._szczegoly_pusto.setProperty("rola", "podpis")
        self._szczegoly_pusto.setWordWrap(True)

        # Naprawa — patrz identyczny komentarz w `ksiegi_plan_kont.py`:
        # tytuł `Karta.__init__` nie zawija się, więc przy wąskim panelu
        # wymuszał poziomy pasek przewijania na `panel_szczegolow`.
        tytul_szczegolow = QLabel("Szczegóły wybranego dekretu")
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
        panel_szczegolow.setMaximumWidth(_SZEROKOSC_PANELU_SZCZEGOLOW)

        srodek = QHBoxLayout()
        srodek.setSpacing(styl.ODSTEP_L)
        srodek.addWidget(karta_tabeli, 1)
        srodek.addWidget(panel_szczegolow)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(
            styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL
        )
        uklad.setSpacing(styl.ODSTEP_M)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._podtytul)
        uklad.addLayout(srodek, 1)

        self._zaslona = NakladkaZajetosci(self)

        self._ustaw_szczegoly(None)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_DZIENNIK, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_OSOBA, self._blad_akcji)
        self._watek.router_bledow.zarejestruj(_POL_WYDRUK, self._blad_akcji)

    def odswiez(self) -> None:
        self._przycisk_odswiez.setEnabled(False)
        self._zaslona.pokaz("Wczytywanie dziennika…")
        self._kontekst.wyslij(self._watek, _POL_DZIENNIK, polecenia.pobierz_dziennik)

    def ustal_osobe(self) -> None:
        """Pyta o nazwę osoby odpowiedzialnej od początku okresu. Zapis idzie
        przez to samo polecenie, co CLI `ksiegi osoba ustal`."""
        nazwa, ok = QInputDialog.getText(
            self,
            "Osoba odpowiedzialna",
            "Imię i nazwisko osoby odpowiedzialnej za zapisy od początku okresu:",
        )
        if not ok or not nazwa.strip():
            return
        self._przycisk_osoba.setEnabled(False)
        self._zaslona.pokaz("Zapisywanie osoby odpowiedzialnej…")
        self._kontekst.wyslij(
            self._watek, _POL_OSOBA, polecenia.ustal_osobe_odpowiedzialna, nazwa=nazwa
        )

    def wydruk(self) -> None:
        self._przycisk_wydruk.setEnabled(False)
        self._zaslona.pokaz("Zapisywanie wydruku…")
        self._kontekst.wyslij(self._watek, _POL_WYDRUK, polecenia.wydruk_dziennika)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._wiersze = ()
        self._tabela.setRowCount(0)
        self._etykieta_okres.setText("Okres obrotowy: —")
        self._etykieta_stan.setText("")
        self._przycisk_odswiez.setEnabled(True)
        self._zaslona.ukryj()
        self._stos.setCurrentWidget(self._tabela)
        self._ustaw_szczegoly(None)

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_DZIENNIK:
            self._przycisk_odswiez.setEnabled(True)
            self._zaslona.ukryj()
            self._pokaz(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_OSOBA:
            self._odblokuj_akcje()
            QMessageBox.information(self, "Osoba odpowiedzialna", str(wynik))
        elif id_polecenia == _POL_WYDRUK:
            self._odblokuj_akcje()
            plik = opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)
            QMessageBox.information(self, "Wydruk dziennika", f"Zapisano {plik}.")

    def _odblokuj_akcje(self) -> None:
        self._przycisk_osoba.setEnabled(True)
        self._przycisk_wydruk.setEnabled(True)
        self._zaslona.ukryj()

    def _pokaz(self, dziennik: DziennikOkresu) -> None:
        self._ustaw_szczegoly(None)
        if not dziennik.okres_nazwa:
            self._wiersze = ()
            self._etykieta_okres.setText("Okres obrotowy: —")
            self._tabela.setRowCount(0)
            self._etykieta_stan.setText(_BRAK_OKRESU)
            self._pusty_stan.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                naglowek="Nie ma żadnego okresu obrotowego",
                opis="Otwórz okres obrotowy w wierszu poleceń programu, poza tym oknem.",
            )
            self._stos.setCurrentWidget(self._pusty_stan)
            return
        self._wiersze = dziennik.wiersze
        self._etykieta_okres.setText(
            f"Okres obrotowy: {dziennik.okres_nazwa} "
            f"({dziennik.okres_zakres}, {dziennik.okres_status})"
        )
        self._tabela.setRowCount(len(dziennik.wiersze))
        for numer, wiersz in enumerate(dziennik.wiersze):
            wartosci = (
                wiersz.numer,
                wiersz.data_operacji,
                wiersz.data_zaksiegowania,
                wiersz.opis,
                wiersz.status,
                wiersz.dokument,
            )
            for kolumna, wartosc in enumerate(wartosci):
                self._tabela.setItem(numer, kolumna, QTableWidgetItem(wartosc))
        if dziennik.wiersze:
            self._etykieta_stan.setText(f"Dekretów w okresie: {len(dziennik.wiersze)}.")
            self._stos.setCurrentWidget(self._tabela)
        else:
            self._etykieta_stan.setText(_PUSTY)
            self._pusty_stan.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                naglowek="Ten okres nie ma jeszcze żadnego dekretu",
                opis="Zaksięguj pierwszy dekret w wierszu poleceń programu, poza tym oknem.",
            )
            self._stos.setCurrentWidget(self._pusty_stan)

    def _zaznaczenie_zmienione(self) -> None:
        numery = sorted({indeks.row() for indeks in self._tabela.selectedIndexes()})
        if not numery or numery[0] >= len(self._wiersze):
            self._ustaw_szczegoly(None)
            return
        self._ustaw_szczegoly(self._wiersze[numery[0]])

    def _ustaw_szczegoly(self, wiersz: WierszDziennika | None) -> None:
        if wiersz is None:
            self._szczegoly.wyczysc()
            self._szczegoly.setVisible(False)
            self._szczegoly_pusto.setVisible(True)
            return
        self._szczegoly_pusto.setVisible(False)
        self._szczegoly.setVisible(True)
        self._szczegoly.ustaw(
            [
                ("Nr", wiersz.numer),
                ("Data operacji", wiersz.data_operacji),
                ("Data zaksięgowania", wiersz.data_zaksiegowania),
                ("Opis", wiersz.opis),
                ("Status", wiersz.status),
                ("Dokument", wiersz.dokument or "—"),
            ]
        )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_odswiez.setEnabled(True)
        self._zaslona.ukryj()
        self._etykieta_stan.setText("Nie udało się wczytać dziennika.")
        pokaz_blad_domenowy(self, wyjatek)

    def _blad_akcji(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._odblokuj_akcje()
        pokaz_blad_domenowy(self, wyjatek)
