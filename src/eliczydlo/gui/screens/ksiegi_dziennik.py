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
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import BazaError, WynikNierozstrzygniety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.formularz_zapisu import FormularzDekretu, FormularzZapisu, Pole
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.polecenia import (
    DziennikOkresu,
    WierszDziennika,
    WierszOkresuObrotowego,
    WierszRozrachunku,
    WierszZapisuDoRozliczenia,
)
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
from eliczydlo.gui.uklady import RzadZawijany, uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu

_POL_DZIENNIK = "ksiegi_dziennik"
_POL_OKRESY = "ksiegi_dziennik_okresy"
_POL_OSOBA = "ksiegi_dziennik_osoba"
_POL_WYDRUK = "ksiegi_dziennik_wydruk"
_POL_ZAKSIEGUJ = "ksiegi_dziennik_zaksieguj"
_POL_STORNO = "ksiegi_dziennik_storno"
_POL_ZDANIE_WPLATY = "ksiegi_dziennik_zdanie_wplaty"
_POL_WYCOFAJ_VAT = "ksiegi_dziennik_wycofaj_vat"
_POL_BILANS = "ksiegi_dziennik_bilans"
_POL_STAWKA = "ksiegi_dziennik_stawka"
_POL_ROZRACHUNKI = "ksiegi_dziennik_rozrachunki"
_POL_OTWORZ = "ksiegi_dziennik_rozrachunek_otworz"
_POL_ROZLICZ = "ksiegi_dziennik_rozrachunek_rozlicz"
_POL_COFNIJ = "ksiegi_dziennik_rozrachunek_cofnij"
_POL_DOWOD = "ksiegi_dziennik_dowod"
_ZAPISY_DZIENNIKA = (
    _POL_ZAKSIEGUJ, _POL_STORNO, _POL_WYCOFAJ_VAT, _POL_BILANS, _POL_STAWKA, _POL_DOWOD, _POL_OTWORZ, _POL_ROZLICZ,
    _POL_COFNIJ,
)
#: Zapisy wpisywane przez formularz dekretu: po odmowie usługi formularz wraca z wartościami.
_FORMULARZE_DEKRETU = (_POL_ZAKSIEGUJ, _POL_BILANS)
#: Odmowy po zapisie albo bez wiedzy, czy zapis doszedł (eksport po zapisie, odpowiedź bez wyniku). Formularz po nich
#: nie wraca, bo drugie OK zaksięgowałoby ten sam dekret drugi raz.
_ODMOWY_PO_ZAPISIE = (WynikNierozstrzygniety, BazaError, OSError)
_ZAPIS_NIEROZSTRZYGNIETY = (
    "Formularz się nie otwiera, bo zapis mógł dojść do programu. "
    "Sprawdź w dzienniku, czy dekret już jest, zanim wpiszesz go ponownie."
)

_KOMUNIKATY_DZIENNIKA: dict[str, str] = {
    _POL_ZAKSIEGUJ: "Dekret zaksięgowany.",
    _POL_STORNO: "Storno zapisane jako osobny dekret; kwoty dekretu zostały zdjęte z kont.",
    _POL_WYCOFAJ_VAT: "Wiersz rejestru VAT zakupu wycofany; jego treść została w dzienniku.",
    _POL_BILANS: "Bilans otwarcia zaksięgowany.",
    _POL_STAWKA: "Stawka amortyzacji bilansowej zapisana.",
    _POL_OTWORZ: "Rozrachunek otwarty.",
    _POL_ROZLICZ: "Rozrachunek rozliczony.",
    _POL_COFNIJ: "Rozliczenie cofnięte; zapisy w księgach zostają.",
    _POL_DOWOD: "Dowód dekretu uzupełniony. Wpis zostaje w dzienniku zdarzeń, a kwoty i konta bez zmian.",
}

#: Pola nagłówka dekretu. Żadne nie ma wartości domyślnej; dowód jest opcjonalny, bo pusty
#: znaczy „nie wskazano”, tak jak w usłudze.
_POLA_DEKRET = (
    Pole("data_operacji_tekst", "Data operacji", "RRRR-MM-DD, to ona wyznacza okres"),
    Pole("data_zaksiegowania_tekst", "Data zaksięgowania", "RRRR-MM-DD"),
    Pole("opis_dekretu", "Opis"),
    Pole("dokument_id_tekst", "Dokument (ID z kartoteki)", "opcjonalnie", opcjonalne=True),
    Pole(
        "typ_dowodu",
        "Typ dowodu",
        "opcjonalnie: nie wskazano",
        wybory=tuple((typ, typ) for typ in polecenia.TYPY_DOWODU_DEKRETU),
        opcjonalne=True,
    ),
    Pole("uzasadnienie_dowodu", "Uzasadnienie dowodu zastępczego", "opcjonalnie", opcjonalne=True),
    Pole("wykaz_dowodow", "Wykaz dowodów zbiorczych", "opcjonalnie", opcjonalne=True),
    Pole("numer_dowodu", "Numer dowodu bez dokumentu w kartotece", "opcjonalnie", opcjonalne=True),
    Pole("data_dowodu_tekst", "Data dowodu, gdy inna niż operacji", "RRRR-MM-DD, opcjonalnie", opcjonalne=True),
)
_POLA_STORNO = (
    Pole("data_zaksiegowania_tekst", "Data zaksięgowania", "RRRR-MM-DD"),
    Pole("opis_storna", "Opis storna"),
)
_POLA_BILANS = (Pole("opis_bilansu", "Opis bilansu", "pusty: „Bilans otwarcia”", opcjonalne=True),)
_POLA_STAWKA = (
    Pole("srodek_trwaly_id_tekst", "ID składnika", "numer z ewidencji środków trwałych"),
    Pole("stawka_tekst", "Stawka roczna", "ułamek: 0,20 znaczy 20 % rocznie"),
    Pole(
        "umorzenie_poczatkowe_tekst",
        "Umorzenie sprzed ksiąg",
        "wymagane, gdy pierwsza rata wypada przed pierwszym miesiącem ksiąg; 0, gdy odpisów nie było",
        opcjonalne=True,
    ),
)
#: Uzupełnienie dowodu dekretu zatwierdzonego. Wszystkie trzy pola są wymagane: brak typu albo numeru to odmowa.
_POLA_DOWOD = (
    Pole("numer_dowodu", "Numer dowodu", "np. FV/77"),
    Pole("data_dowodu_tekst", "Data dowodu", "RRRR-MM-DD"),
    Pole(
        "typ_dowodu",
        "Typ dowodu",
        "wybierz",
        wybory=tuple((typ, typ) for typ in polecenia.TYPY_DOWODU_DEKRETU),
    ),
)

_POLA_OTWORZ_ROZRACHUNEK = (
    Pole("zapis_id_tekst", "ID zapisu na koncie kontrahenta", "z listy zapisów do rozliczenia"),
    Pole("termin_tekst", "Termin płatności", "RRRR-MM-DD"),
)
_POLA_ROZLICZ = (
    Pole("rozrachunek_id", "ID rozrachunku", "z listy rozrachunków"),
    Pole("zapis_id", "ID zapisu wpłaty", "z listy zapisów do rozliczenia"),
    Pole("kwota", "Kwota", "pusta: ile się da", opcjonalne=True),
)
_POLA_COFNIJ = (Pole("rozliczenie_id", "ID rozliczenia", "z listy rozrachunków"),)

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
    "Ten ekran POKAZUJE dziennik i w nim też księguje: nowy dekret, storno "
    "czerwone i bilans otwarcia robi się przyciskami tego okna, a stawkę "
    "amortyzacji bilansowej ustala się tu też. Osobę odpowiedzialną za zapisy "
    "wskazuje się tu, a wydruk dziennika robi się tu."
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
    1: 120,  # Data operacji (pełna data RRRR-MM-DD bez wielokropka; 104 px ucinało ją)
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


def _tekst_rozrachunkow(
    wynik: tuple[tuple[WierszRozrachunku, ...], tuple[WierszZapisuDoRozliczenia, ...]],
) -> str:
    rozrachunki, zapisy = wynik
    linie: list[str] = []
    for r in rozrachunki:
        linie.append(
            f"Rozrachunek {r.id}: zapis {r.zapis_id}, konto {r.konto}, termin {r.termin}, "
            f"pozostało {r.pozostalo} z {r.kwota}."
        )
        linie.extend(f"    rozliczenie {z.id}: zapis {z.zapis_id}, kwota {z.kwota}" for z in r.rozliczenia)
    if not rozrachunki:
        linie.append("Nie ma rozrachunków.")
    linie.append("")
    linie.append("Zapisy do rozliczenia (wpłata, kompensata, gotówka):" if zapisy else "Nie ma zapisów do rozliczenia.")
    linie.extend(f"Zapis {z.id}: konto {z.konto}, {z.strona}, zostało {z.wolne}, {z.opis}." for z in zapisy)
    return "\n".join(linie)


class _OknoRozrachunkow(QDialog):
    """Lista rozrachunków i zapisów do rozliczenia w polu tylko do odczytu z przewijaniem. Lista rośnie z liczbą
    rozrachunków, więc w zwykłym okienku komunikatu zapisy na dole wypadają poza ekranem."""

    def __init__(self, tekst: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Rozrachunki")
        self.resize(720, 480)
        pole = QPlainTextEdit(tekst, self)
        pole.setReadOnly(True)
        zamknij = QPushButton("Zamknij", self)
        zamknij.clicked.connect(self.accept)
        uklad = QVBoxLayout(self)
        uklad.addWidget(pole)
        uklad.addWidget(zamknij)


class EkranDziennik(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._wiersze: tuple[WierszDziennika, ...] = ()
        self._okres_id: int | None = None
        self._okres_pierwszy = False
        self._ostatnia_proba: tuple | None = None
        self._zajety = False
        # Okres wybiera właściciel z listy; program nie wybiera go sam poza domyślnym ostatnim
        # (tak jak adapter bez `okres_id`).
        self._lista_okresow = QComboBox()
        self._lista_okresow.currentIndexChanged.connect(self._okres_zmieniony)

        # Naprawa  — patrz identyczny komentarz w
        # `ksiegi_plan_kont.py`.
        self._naglowek = naglowek_ekranu("Dziennik")
        self._podtytul = podtytul_ekranu(_ZAKRES)
        self._etykieta_okres = QLabel("Okres obrotowy: —")
        self._etykieta_okres.setWordWrap(True)

        self._tabela = QTableWidget(0, len(_NAGLOWKI))
        self._tabela.setHorizontalHeaderLabels(_NAGLOWKI)
        zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.setMinimumHeight(200)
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

        # Wydruk zapisuje serwer (tryb zdalny): panel pobiera plik do katalogu podręcznego i otwiera go.
        self._panel_wydruku = PanelPlikowSerwera(watek, self, nazwa_rodzaju="wydruk dziennika")
        self._panel_wydruku.setObjectName("ksiegi_dziennik_wydruk_serwera")

        # Naprawa  — świadomie BEZ `rola="glowny"`, patrz
        # identyczny komentarz w `ksiegi_plan_kont.py`.
        self._przycisk_odswiez = QPushButton("Odśwież")
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        self._przycisk_osoba = QPushButton("Osoba odpowiedzialna…")
        self._przycisk_osoba.clicked.connect(self.ustal_osobe)
        self._przycisk_wydruk = QPushButton("Wydruk dziennika")
        self._przycisk_wydruk.clicked.connect(self.wydruk)
        self._przycisk_zaksieguj = QPushButton("Zaksięguj dekret…")
        self._przycisk_zaksieguj.clicked.connect(self.zaksieguj)
        self._przycisk_storno = QPushButton("Storno zaznaczonego…")
        self._przycisk_storno.clicked.connect(self.storno)
        self._przycisk_wycofaj_vat = QPushButton("Wycofaj wiersz VAT…")
        self._przycisk_wycofaj_vat.clicked.connect(self.wycofaj_vat)
        self._przycisk_bilans = QPushButton("Bilans otwarcia…")
        self._przycisk_bilans.clicked.connect(self.bilans)
        self._przycisk_stawka = QPushButton("Stawka amortyzacji…")
        self._przycisk_stawka.clicked.connect(self.stawka)
        self._przycisk_rozrachunki = QPushButton("Rozrachunki…")
        self._przycisk_rozrachunki.clicked.connect(self.pokaz_rozrachunki)
        self._przycisk_otworz = QPushButton("Otwórz rozrachunek…")
        self._przycisk_otworz.clicked.connect(self.otworz_rozrachunek)
        self._przycisk_rozlicz = QPushButton("Rozlicz rozrachunek…")
        self._przycisk_rozlicz.clicked.connect(self.rozlicz)
        self._przycisk_cofnij = QPushButton("Cofnij rozliczenie…")
        self._przycisk_cofnij.clicked.connect(self.cofnij_rozliczenie)
        self._przycisk_dowod = QPushButton("Uzupełnij dowód…")
        self._przycisk_dowod.clicked.connect(self.uzupelnij_dowod)

        # Pasek przycisków zawija się do następnej linii: kilkanaście przycisków z napisami nie mieści się obok tabeli
        # w oknie 1180 px, a rozciągnięty QHBoxLayout rozpychałby cały ekran.
        naglowek_karty = RzadZawijany()
        tytul_karty = QLabel("Dziennik")
        tytul_karty.setProperty("rola", "naglowek-karty")
        naglowek_karty.addWidget(tytul_karty)
        for przycisk in (
            self._przycisk_zaksieguj,
            self._przycisk_storno,
            self._przycisk_wycofaj_vat,
            self._przycisk_dowod,
            self._przycisk_bilans,
            self._przycisk_stawka,
        ):
            naglowek_karty.addWidget(przycisk)
        for przycisk_rozrachunku in (
            self._przycisk_rozrachunki,
            self._przycisk_otworz,
            self._przycisk_rozlicz,
            self._przycisk_cofnij,
        ):
            naglowek_karty.addWidget(przycisk_rozrachunku)
        naglowek_karty.addWidget(self._przycisk_osoba)
        naglowek_karty.addWidget(self._przycisk_wydruk)
        naglowek_karty.addWidget(self._przycisk_odswiez)

        karta_tabeli = Karta()
        karta_tabeli.uklad.addLayout(naglowek_karty)
        karta_tabeli.dodaj(self._lista_okresow)
        karta_tabeli.dodaj(self._etykieta_okres)
        karta_tabeli.dodaj(self._stos, 1)
        karta_tabeli.dodaj(self._etykieta_stan)
        karta_tabeli.dodaj(self._panel_wydruku)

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

        # Cztery linie przycisków i tabela nie mieszczą się na wysokość okna, więc ekran przewija się w pionie. Bez tego
        # lista okresów zasłaniała ostatnią linię przycisków.
        uklad = uklad_przewijany(self)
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
        self._watek.router_bledow.zarejestruj(_POL_OKRESY, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_OSOBA, self._blad_akcji)
        self._watek.router_bledow.zarejestruj(_POL_WYDRUK, self._blad_akcji)
        for id_zapisu in _ZAPISY_DZIENNIKA:
            self._watek.router_bledow.zarejestruj(id_zapisu, self._blad_akcji)
        self._watek.router_bledow.zarejestruj(_POL_ROZRACHUNKI, self._blad_akcji)
        self._watek.router_bledow.zarejestruj(_POL_ZDANIE_WPLATY, self._blad_zdania_wplaty)
        self._ustaw_stan_akcji()

    def odswiez(self) -> None:
        self._przycisk_odswiez.setEnabled(False)
        self._zaslona.pokaz("Wczytywanie dziennika…")
        self._kontekst.wyslij(self._watek, _POL_OKRESY, polecenia.pobierz_okresy_obrotowe)

    def _wczytaj_dziennik(self) -> None:
        self._zaslona.pokaz("Wczytywanie dziennika…")
        self._kontekst.wyslij(
            self._watek,
            _POL_DZIENNIK,
            polecenia.pobierz_dziennik,
            okres_id=self._wybrany_okres_id(),
        )

    def _wybrany_okres_id(self) -> int | None:
        dane = self._lista_okresow.currentData()
        return dane if isinstance(dane, int) else None

    def _okres_zmieniony(self, _numer: int) -> None:
        if self._lista_okresow.count() > 0:
            self._wczytaj_dziennik()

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
        # Bez okresu dziennik sam pokazuje stan „brak okresu”, więc wczytanie idzie zawsze.
        self._wczytaj_dziennik()

    def ustal_osobe(self) -> None:
        """Pyta o nazwę osoby odpowiedzialnej od początku okresu wybranego na liście. Zapis idzie
        przez to samo polecenie, co CLI `ksiegi osoba ustal` i strona."""
        okres_id = self._wybrany_okres_id()
        if okres_id is None:
            QMessageBox.warning(self, "Brak okresu", "Wybierz okres obrotowy, za który wskazujesz osobę.")
            return
        # Etykieta z listy niesie daty okresu, więc pytanie pokazuje, od kiedy osoba obowiązuje.
        okres = self._lista_okresow.currentText()
        nazwa, ok = QInputDialog.getText(
            self,
            "Osoba odpowiedzialna",
            f"Imię i nazwisko osoby odpowiedzialnej za zapisy od początku okresu {okres}:",
        )
        if not ok or not nazwa.strip():
            return
        self._przycisk_osoba.setEnabled(False)
        self._zaslona.pokaz("Zapisywanie osoby odpowiedzialnej…")
        self._kontekst.wyslij(
            self._watek,
            _POL_OSOBA,
            polecenia.ustal_osobe_odpowiedzialna,
            okres_id=okres_id,
            nazwa=nazwa,
        )

    def wydruk(self) -> None:
        self._przycisk_wydruk.setEnabled(False)
        self._zaslona.pokaz("Zapisywanie wydruku…")
        self._kontekst.wyslij(
            self._watek, _POL_WYDRUK, polecenia.wydruk_dziennika, okres_id=self._wybrany_okres_id()
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._wiersze = ()
        self._okres_id = None
        self._okres_pierwszy = False
        self._zajety = False
        self._lista_okresow.blockSignals(True)
        self._lista_okresow.clear()
        self._lista_okresow.blockSignals(False)
        self._ustaw_stan_akcji()
        self._tabela.setRowCount(0)
        self._etykieta_okres.setText("Okres obrotowy: —")
        self._etykieta_stan.setText("")
        self._panel_wydruku.ustaw_pliki([])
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
        if id_polecenia == _POL_DZIENNIK:
            self._przycisk_odswiez.setEnabled(True)
            self._zaslona.ukryj()
            self._pokaz(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_OSOBA:
            self._odblokuj_akcje()
            QMessageBox.information(self, "Osoba odpowiedzialna", str(wynik))
        elif id_polecenia == _POL_STORNO:
            # Wynik storna to identyfikator nowego dekretu. Zdanie o wpłacie idzie osobnym odczytem tym samym
            # mechanizmem; komunikat pokazuje się dopiero z jego wynikiem, żeby nie było dwóch okien.
            self._kontekst.wyslij(
                self._watek,
                _POL_ZDANIE_WPLATY,
                polecenia.zdanie_o_wplacie_po_stornie,
                opis="Zdanie o wpłacie po stornie.",
                dekret_id_tekst=self._stornowany_dekret_tekst,
            )
        elif id_polecenia == _POL_ZDANIE_WPLATY:
            self._odblokuj_akcje()
            komunikat = _KOMUNIKATY_DZIENNIKA[_POL_STORNO]
            if wynik is not None:
                komunikat = f"{komunikat} {wynik}"
            QMessageBox.information(self, "Dziennik", komunikat)
            self.odswiez()
        elif id_polecenia in _ZAPISY_DZIENNIKA:
            self._odblokuj_akcje()
            QMessageBox.information(self, "Dziennik", _KOMUNIKATY_DZIENNIKA[str(id_polecenia)])
            self.odswiez()
        elif id_polecenia == _POL_ROZRACHUNKI:
            okno = _OknoRozrachunkow(_tekst_rozrachunkow(wynik), self)  # type: ignore[arg-type]
            okno.exec()
            okno.deleteLater()
        elif id_polecenia == _POL_WYDRUK:
            self._odblokuj_akcje()
            self._panel_wydruku.ustaw_pliki([str(wynik)])
            plik = opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)
            QMessageBox.information(self, "Wydruk dziennika", f"Zapisano {plik}.")

    def _odblokuj_akcje(self) -> None:
        self._zajety = False
        self._ustaw_stan_akcji()
        self._zaslona.ukryj()

    def _ustaw_stan_akcji(self) -> None:
        """Przyciski zależą od stanu: zapisy wymagają okresu, storno zaznaczonego dekretu, a w
        trakcie zapisu wszystkie są zablokowane, żeby drugi klik nie wysłał tego samego zapisu."""
        aktywne = not self._zajety
        okres = self._okres_id is not None
        self._przycisk_osoba.setEnabled(aktywne)
        self._przycisk_wydruk.setEnabled(aktywne)
        self._przycisk_zaksieguj.setEnabled(aktywne and okres)
        # Bilans otwarcia wpisuje się tylko do pierwszego okresu; usługa tak samo odmawia innego.
        self._przycisk_bilans.setEnabled(aktywne and okres and self._okres_pierwszy)
        self._przycisk_storno.setEnabled(aktywne and okres and self._zaznaczony_dekret() is not None)
        self._przycisk_wycofaj_vat.setEnabled(aktywne and okres and self._zaznaczony_dekret() is not None)
        self._przycisk_dowod.setEnabled(aktywne and okres and self._zaznaczony_dekret() is not None)
        self._przycisk_stawka.setEnabled(aktywne)
        self._przycisk_rozrachunki.setEnabled(aktywne)
        self._przycisk_otworz.setEnabled(aktywne)
        self._przycisk_rozlicz.setEnabled(aktywne)
        self._przycisk_cofnij.setEnabled(aktywne)

    def _zaznaczony_dekret(self) -> WierszDziennika | None:
        numery = sorted({indeks.row() for indeks in self._tabela.selectedIndexes()})
        if not numery or numery[0] >= len(self._wiersze):
            return None
        return self._wiersze[numery[0]]

    def _wyslij_akcje(self, id_polecenia: str, polecenie, opis: str, **wartosci) -> None:
        self._zajety = True
        self._ustaw_stan_akcji()
        self._zaslona.pokaz("Zapisywanie…")
        self._kontekst.wyslij(self._watek, id_polecenia, polecenie, opis=opis, **wartosci)

    def pokaz_rozrachunki(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_ROZRACHUNKI, polecenia.rozrachunki_i_zapisy)

    def otworz_rozrachunek(self) -> None:
        dialog = FormularzZapisu("Otwórz rozrachunek", _POLA_OTWORZ_ROZRACHUNEK, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._wyslij_akcje(
            _POL_OTWORZ,
            polecenia.otworz_rozrachunek,
            "Otwarcie rozrachunku.",
            **dialog.wartosci(),
        )

    def rozlicz(self) -> None:
        dialog = FormularzZapisu("Rozlicz rozrachunek", _POLA_ROZLICZ, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._wyslij_akcje(
            _POL_ROZLICZ,
            polecenia.rozlicz_rozrachunek,
            "Rozliczenie rozrachunku.",
            **dialog.wartosci(),
        )

    def cofnij_rozliczenie(self) -> None:
        dialog = FormularzZapisu("Cofnij rozliczenie", _POLA_COFNIJ, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._wyslij_akcje(
            _POL_COFNIJ,
            polecenia.cofnij_rozliczenie,
            "Cofnięcie rozliczenia.",
            **dialog.wartosci(),
        )

    def zaksieguj(self) -> None:
        self._pokaz_formularz_dekretu(_POL_ZAKSIEGUJ, "Nowy dekret", _POLA_DEKRET, True, {}, [])

    def _pokaz_formularz_dekretu(
        self,
        id_polecenia: str,
        tytul: str,
        pola: tuple[Pole, ...],
        z_opisem: bool,
        naglowek: dict[str, str],
        pozycje: list[dict[str, str]],
    ) -> None:
        """Formularz dekretu albo bilansu. Zamknięcie formularza przed wysłaniem to nie koniec:
        gdy usługa odmówi, `_blad_akcji` otwiera ten sam formularz z tymi samymi wartościami."""
        dialog = FormularzDekretu(tytul, pola, z_opisem_pozycji=z_opisem, parent=self)
        dialog.ustaw_wartosci(naglowek, pozycje)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        naglowek, pozycje = dialog.wartosci()
        self._ostatnia_proba = (id_polecenia, tytul, pola, z_opisem, naglowek, pozycje)
        if id_polecenia == _POL_ZAKSIEGUJ:
            self._wyslij_akcje(
                _POL_ZAKSIEGUJ,
                polecenia.zaksieguj_dekret,
                f"Zaksięgowanie dekretu: {naglowek['opis_dekretu']}.",
                pozycje=pozycje,
                **naglowek,
            )
        else:
            self._wyslij_akcje(
                _POL_BILANS,
                polecenia.wprowadz_bilans_otwarcia,
                "Bilans otwarcia.",
                okres_id_tekst=str(self._okres_id),
                pozycje=pozycje,
                opis_bilansu=naglowek["opis_bilansu"],
            )

    def storno(self) -> None:
        """Storno czerwone zaznaczonego dekretu; identyfikator idzie z wiersza, nie z tekstu."""
        dekret = self._zaznaczony_dekret()
        if dekret is None:
            return
        dialog = FormularzZapisu(f"Storno dekretu nr {dekret.numer}", _POLA_STORNO, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        # Storno jest na `zdalne.WYMAGAJA_POTWIERDZENIA`: zaakceptowany formularz storna to potwierdzenie,
        # bez jego owinięcia okno zdalne odmawia przed połączeniem.
        # Zdanie o wpłacie po stornie czyta się po identyfikatorze stornowanego dekretu, więc go zapamiętujemy.
        self._stornowany_dekret_tekst = str(dekret.id)
        self._wyslij_akcje(
            _POL_STORNO,
            potwierdzone_w_dialogu(self._watek, polecenia.stornuj_dekret),
            f"Storno dekretu nr {dekret.numer}.",
            dekret_id_tekst=str(dekret.id),
            **dialog.wartosci(),
        )

    def wycofaj_vat(self) -> None:
        """Wycofanie wiersza rejestru VAT zakupu po stornie zaznaczonego dekretu; identyfikator idzie z wiersza.

        Odmowy (dekret nie stornowany, faktura z czynnym dekretem, okres rozliczony) przychodzą z usługi, nie z okna."""
        dekret = self._zaznaczony_dekret()
        if dekret is None:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Wycofać wiersz VAT?",
            f"Wiersz rejestru VAT zakupu za dekret nr {dekret.numer} zostanie usunięty z rejestru, z którego "
            "liczy się JPK. Jego treść zostanie w dzienniku. Dekret musi być już stornowany, a faktura nie może mieć "
            "czynnego dekretu.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._wyslij_akcje(
            _POL_WYCOFAJ_VAT,
            potwierdzone_w_dialogu(self._watek, polecenia.wycofaj_wiersz_vat_zakupu),
            f"Wycofanie wiersza VAT po stornie dekretu nr {dekret.numer}.",
            dekret_id_tekst=str(dekret.id),
        )

    def uzupelnij_dowod(self) -> None:
        """Uzupełnia puste pola dowodu zaznaczonego dekretu. Zapis idzie tą samą drogą co CLI `ksiegi dekret uzupelnij-dowod`."""
        dekret = self._zaznaczony_dekret()
        if dekret is None:
            return
        dialog = FormularzZapisu(f"Uzupełnij dowód dekretu nr {dekret.numer}", _POLA_DOWOD, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        # Uzupełnienie jest na `zdalne.WYMAGAJA_POTWIERDZENIA`: zaakceptowany formularz to potwierdzenie.
        self._wyslij_akcje(
            _POL_DOWOD,
            potwierdzone_w_dialogu(self._watek, polecenia.uzupelnij_dowod_dekretu),
            f"Uzupełnienie dowodu dekretu nr {dekret.numer}.",
            dekret_id_tekst=str(dekret.id),
            **dialog.wartosci(),
        )

    def bilans(self) -> None:
        if self._okres_id is None or not self._okres_pierwszy:
            return
        self._pokaz_formularz_dekretu(_POL_BILANS, "Bilans otwarcia", _POLA_BILANS, False, {}, [])

    def stawka(self) -> None:
        dialog = FormularzZapisu("Stawka amortyzacji bilansowej", _POLA_STAWKA, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._wyslij_akcje(
            _POL_STAWKA,
            polecenia.ustal_stawke_amortyzacji_bilansowej,
            "Stawka amortyzacji bilansowej.",
            **dialog.wartosci(),
        )


    def _pokaz(self, dziennik: DziennikOkresu) -> None:
        self._okres_id = dziennik.okres_id
        self._okres_pierwszy = dziennik.okres_pierwszy
        self._tabela.clearSelection()
        self._ustaw_szczegoly(None)
        self._ustaw_stan_akcji()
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
                opis="Zaksięguj pierwszy dekret przyciskiem „Zaksięguj dekret…”.",
            )
            self._stos.setCurrentWidget(self._pusty_stan)

    def _zaznaczenie_zmienione(self) -> None:
        self._ustaw_szczegoly(self._zaznaczony_dekret())
        self._ustaw_stan_akcji()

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

    def _blad_zdania_wplaty(self, id_polecenia: object, wyjatek: BaseException) -> None:
        """Storno już zapisane, a odczyt zdania o wpłacie nie wrócił (np. zerwane łącze). Zasłona ma zejść, a użytkownik
        ma wiedzieć, że storno jest w dzienniku, i nie ma zgadywać, czy wpłata zostaje."""
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._odblokuj_akcje()
        QMessageBox.information(
            self,
            "Dziennik",
            f"{_KOMUNIKATY_DZIENNIKA[_POL_STORNO]} Nie udało się sprawdzić, czy wpłata zostaje w rejestrze: "
            "zajrzyj do rejestru wpłat.",
        )
        self.odswiez()

    def _blad_akcji(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._odblokuj_akcje()
        proba = self._ostatnia_proba
        if id_polecenia not in _FORMULARZE_DEKRETU or proba is None or proba[0] != id_polecenia:
            pokaz_blad_domenowy(self, wyjatek)
            return
        if isinstance(wyjatek, _ODMOWY_PO_ZAPISIE):
            # Wyjątek mógł przyjść po zapisie dekretu, więc formularz nie wraca. Dziennik odświeża się,
            # żeby pokazać, co jest w księgach naprawdę.
            self._ostatnia_proba = None
            wyjatek.add_note(_ZAPIS_NIEROZSTRZYGNIETY)
            pokaz_blad_domenowy(self, wyjatek)
            self.odswiez()
            return
        pokaz_blad_domenowy(self, wyjatek)
        self._pokaz_formularz_dekretu(*proba)
