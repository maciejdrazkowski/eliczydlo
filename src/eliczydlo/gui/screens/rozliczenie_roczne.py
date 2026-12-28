"""Ekran „Podatki i deklaracje > Rozliczenie roczne”.

Ekran jest LISTĄ KONTROLNĄ GOTOWOŚCI, nie wynikiem rozliczenia. Cała
treść przychodzi jednym wywołaniem `polecenia
.pobierz_dane_rozliczenia_rocznego` jako `uslugi.podatki
.DaneRozliczeniaRocznego` — gotowymi napisami, statusami i powodami. To
okno nie liczy niczego samo i nie zna ani jednej reguły księgowej.

## Straty z lat ubiegłych

Sekcja strat (art. 9 ust. 3) pokazuje wiersze `polecenia.pobierz_straty_na_rok` i wysyła zapisy
tymi samymi funkcjami co strona i wiersz poleceń. Najwyższe kwoty odliczenia liczy usługa; okno
ich nie liczy, a brak kwoty to napis z powodem.

## Czego ten ekran NIE robi

* **Nie pokazuje kwot rozliczenia** — ani podatku należnego, ani
  dopłaty/zwrotu, ani kwoty rocznej składki zdrowotnej. Kwoty PIT-36L
  rocznego są na zakładce `Podatki` (trzynaście rubryk grupy „PIT-36L
  roczny”). Trzy kafle u góry to przychody, koszty i dochód KSIĘGI, nie
  wynik rozliczenia.
* **Nie zamyka miesięcy.** Zamyka rok — i tylko wtedy, gdy wszystkie
  miesiące są już zamknięte (`kpir.zamkniecie_roku
  .waliduj_kompletnosc_roku`). Zamykanie miesięcy jest na ekranie
  `Księgowość > Zamknięcia`.
* **Nie wysyła zeznania do urzędu.** PIT-36L składa się przez e-US /
  e-Deklaracje; program tego nie robi i nie udaje, że robi.
* **Nie rozstrzyga wariantu rocznej składki zdrowotnej** (ustawa vs
  poradnik ZUS). `podatki.skladka_roczna` liczy oba i wprost odmawia
  rozstrzygnięcia — ten ekran pyta ją wyłącznie o to, CZY rozliczenie
  da się policzyć, i pokazuje odmowę razem z powodem.
* **Nie decyduje o zwrocie nadpłaty składki** — zwrot za lata do 2026
  wymaga wniosku RZS-R, którego program nie składa; za 2027 r. i późniejsze
  ZUS zwraca z urzędu (art. 81 ust. 2m).

## DECYZJA PROJEKTOWA: skąd wpisuje się remanent końcowy

Akcja `Dodaj remanent końcowy` z karty
„Brakujące elementy” mogłaby pozostać AKTYWNA nawet przy zablokowanej
bramie, jako droga wyjścia z blokady (stan 7). Ten ekran jej NIE buduje i pokazuje
w tym miejscu samo zdanie wskazujące ekran `Księgowość > Zamknięcia`.

Powód jest jeden i jest techniczny: dialog wpisu remanentu końcowego
(z pozycjami spisu z natury) istnieje dokładnie raz,
w `gui/screens/zamkniecia.py`, jako klasa PRYWATNA tamtego modułu.
Zbudowanie tu drugiego dialogu dałoby DWA formularze tego samego,
jednorazowego wpisu (`UNIQUE (rok, typ)` w tabeli `remanent`) — dwa
miejsca do poprawienia przy każdej zmianie reguł spisu i dwa miejsca, w
których walidacja może się rozejść.

**Otwarta kwestia projektowa:** czy remanent końcowy ma być wpisywalny
z DWÓCH ekranów naraz — z «Rozliczenia rocznego» i z «Zamknięć» — czy
wyłącznie z «Zamknięć», które jako jedyne mają dziś ten dialog. Jeżeli
z dwóch, dialog trzeba wyciągnąć ze `screens/zamkniecia.py` do wspólnego
modułu (jedna implementacja, dwa wejścia).

## Załącznik roczny: data dokumentu z ekranu

Ekran pyta o datę dokumentu, a `polecenia.zarejestruj_zalacznik_roczny` kopiuje
plik do katalogu roku i rejestruje go z tą `data_dokumentu`. Data spoza roku
ekranu to odmowa. `uslugi.dokumenty.zalaczniki_roku` przypisuje dokumenty do roku
po `data_dokumentu`, więc plik dodany tym ekranem widzi panel „Załączniki roczne”
tego roku.

## Dziewięć stanów

Każdy stan ma tu nazwany nośnik w kodzie:

1. **Ładowanie** — `_ustaw_ladowanie`: kafle `—`, tabela z sześcioma
   pozycjami (`uslugi.podatki.NAZWY_POZYCJI_LISTY_KONTROLNEJ`) w stanie
   `sprawdzam…`, `Przygotuj rozliczenie roczne` wyłączony.
2. **Dane** — `_pokaz_dane`: kafle, sześć pozycji ze statusem i
   powodem, panel załączników, karta brakujących elementów.
3. **Pusty pierwotny** — `DaneRozliczeniaRocznego.pusty`: „Za rok {rok}
   nie ma jeszcze żadnych wpisów w księdze — rozliczenie roczne nie ma
   z czego powstać.”; wszystkie sześć pozycji ze statusem „Wymaga
   uzupełnienia”; przycisk wyłączony.
4. **Pusty po filtrze** — `DaneRozliczeniaRocznego.poza_zakresem`:
   „Działalność nie istniała w {rok} — nie ma za ten rok rozliczenia.”
5. **Błąd odczytu** — `_blad` dla `_POL_DANE`: `_dane = None`, kafle
   wracają do `—`, KAŻDA pozycja listy kontrolnej wraca do `—`, panel
   załączników do `—`. Częściowa lista jest tu NIEDOPUSZCZALNA: pozycja
   pokazana jako „Gotowe”, gdy jej sprawdzenie padło, jest gorsza niż
   brak listy — dlatego `uslugi.podatki.dane_rozliczenia_rocznego`
   przepuszcza w górę każdy wyjątek, którego domena nie nazwała, a ten
   ekran czyści CAŁY widok, nie tylko jego część.
6. **Usługa zewnętrzna niedostępna — NIE DOTYCZY.** Sprawdzone źródło
   po źródle, nie przyjęte na słowo: `pit36l_roczny.wylicz`,
   `skladka_roczna.wylicz`, `zamkniecie_roku.wartosc_remanentu`,
   `srodki_trwale.wszystkie_srodki_trwale`, `wplaty.lista` i
   `kpir.stan.stan_ksiegi` czytają WYŁĄCZNIE lokalną bazę SQLite —
   żadna nie otwiera gniazda ani nie woła `httpx`. Ten ekran nie ma
   więc czego pokazać w stanie 6, a dorysowanie mu banera „usługa
   niedostępna” byłoby obietnicą sprawdzenia, którego nikt nie robi.
   Gdyby któraś z sześciu pozycji zaczęła kiedyś odpytywać KSeF albo
   białą listę — ten akapit przestaje być prawdziwy i stan 6 trzeba
   dorobić.
7. **Blokada regulaminowa** — `DaneRozliczeniaRocznego.brama`: główny i
   jedyny narysowany na makiecie stan tego ekranu. Zdanie z powodem
   stoi widoczne przy przycisku, a przycisk jest WYŁĄCZONY z tym samym
   powodem w podpowiedzi — nigdy ukryty (`_ustaw_stan_przyciskow`).
8. **Okres zamknięty** — `DaneRozliczeniaRocznego.rok_zamkniety`:
   plakietka „Rok zamknięty — suma kontrolna {hash}”, `Przygotuj
   rozliczenie roczne` wyłączony (bramka niesie powód z
   `KpirError`, kod `kpir.rok_juz_zamkniety`). Załączniki nadal można dodawać — to jedyna
   czynność, która po zamknięciu roku nadal ma sens, bo nie dotyka
   księgi.
9. **Brak reguły albo konfiguracji** — brak modułu stawek dla roku daje
   pozycjom `PIT-36L` i `Roczna składka zdrowotna` status z powodem
   „Brak zakodowanych stawek podatkowych dla roku {rok}.”, nigdy
   „Gotowe”; brak `cfg.data_rozpoczecia` odmawia CAŁEMU ekranowi
   (`KonfiguracjaError` z warstwy usług trafia w stan 5 wyżej).

## Potwierdzenie zamknięcia roku

`_PotwierdzZamkniecieRokuDialog` niżej jest WŁASNY, nie zaimportowany z
`screens/zamkniecia.py`: tamten (`_PotwierdzZamkniecieRokuDialog`, ta
sama nazwa) jest prywatny dla tamtego modułu, a jego treść mówi o
pieczętowaniu dochodu i remanentów.  wymaga innego,
dosłownego brzmienia — o sumie kontrolnej i o stornie. Import cudzej
prywatnej nazwy dawałby jedno wiązanie i dwa niezgodne wymagania na
jeden tekst."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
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
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import (
    OknoPotwierdzenia,
    PowlokaEkranu,
    pokaz_blad_domenowy,
    potwierdz_nieodwracalne,
)
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import PlikZLaptopa, potwierdzone_w_dialogu
from eliczydlo.bledy import DuplikatDokumentuError
from eliczydlo.uslugi.podatki import (
    NAZWY_POZYCJI_LISTY_KONTROLNEJ,
    DaneRozliczeniaRocznego,
)
from eliczydlo.uslugi.straty import WierszStraty

_POL_DANE = "rozliczenie_roczne_dane"
_POL_ZAMKNIJ_ROK = "rozliczenie_roczne_zamknij_rok"
_POL_ZALACZNIK = "rozliczenie_roczne_zalacznik"
_POL_STRATY = "rozliczenie_roczne_straty"
_POL_STRATY_ZAPIS = "rozliczenie_roczne_straty_zapis"

_KOLUMNY_POZYCJI = ("Pozycja", "Opis", "Status", "Powód")
_KOLUMNY_ZALACZNIKOW = ("Nazwa", "Data", "Format", "Rozmiar")
_KOLUMNY_BRAKUJACYCH = ("Element", "Opis", "Co zrobić")
_KOLUMNY_STRAT = (
    "Nr",
    "Rok powstania",
    "Strata",
    "Skąd",
    "Odliczono przed programem",
    "Pozostało",
    "Najwyżej za wybrany rok (pkt 1: do udziału)",
    "Najwyżej za wybrany rok (pkt 2: jednorazowo)",
    "Odliczenia",
)

#: „Nie wiadomo”, nigdy „zero” — kafel z „0,00 zł” przed odpowiedzią z
#: bazy twierdziłby, że przychody roku wynoszą zero.
_BRAK_WARTOSCI = "—"
#: Stan 1: pozycja jest już wymieniona z nazwy, ale odpowiedzi jeszcze nie ma.
_STATUS_SPRAWDZAM = "sprawdzam…"

_PUSTE_ZALACZNIKI = "Nie dodano żadnego załącznika rocznego."

_PUSTE_STRATY = "Brak strat w ewidencji."

#: Druga połowa wskazówki nad tabelą strat; pierwsza (liczby) idzie z rejestru reguł.
_DOPISEK_STRAT = (
    "Program nie zgaduje: gdy księgi roku są niekompletne, nie poda najwyższej kwoty, tylko powód."
)

_WSKAZOWKA_REMANENTU = (
    "Remanent końcowy wpisuje się dziś wyłącznie na ekranie "
    "„Księgowość > Zamknięcia” — ten ekran go nie zapisuje."
)


class _PotwierdzZamkniecieRokuDialog(OknoPotwierdzenia):
    """Potwierdzenie obowiązkowe przed `Przygotuj rozliczenie roczne`.

    Treść mówi wprost, że zamknięcie roku wylicza sumę kontrolną treści księgi
    (`kpir.zamkniecie_roku.hash_tresci_roku`) i jest nieodwracalne.

    Cienka podklasa `dialogi.OknoPotwierdzenia` (czerwony przycisk
    operacji nieodwracalnej), wzorem `zamkniecie_krok7.
    _PotwierdzZamkniecieKroku7Dialog` — testy monkeypatchują tę klasę
    wprost, więc `.exec` jest podmienialne. `OknoPotwierdzenia` sam stawia domyślny fokus na „Anuluj”
    (ten sam wymóg  — Enter wciśnięty odruchowo ma
    ANULOWAĆ, nie zamknąć rok), więc ten dialog już go nie ustawia sam."""

    def __init__(self, rok: int, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            f"Przygotuj rozliczenie roczne {rok}",
            f"Zamknięcie roku {rok} jest NIEODWRACALNE.",
            (
                "Utrwala sumę kontrolną treści księgi. Po zamknięciu "
                "żaden wpis za ten rok nie będzie mógł być zmieniony "
                "inaczej niż stornem."
            ),
            "Zamknij rok",
        )


class _FormularzStratyDialog(QDialog):
    """Pola tekstowe formularza straty: `pola` to pary (klucz, etykieta), wartości
    są PUSTE, bo brak kwoty nie jest zerem. Nie waliduje kwot ani lat — parsuje je
    usługa, a jej odmowa wraca jako komunikat."""

    def __init__(
        self,
        parent: QWidget | None,
        tytul: str,
        pola: tuple[tuple[str, str], ...],
        przycisk: str,
        *,
        pole_wyboru: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tytul)
        uklad = QFormLayout(self)
        self._pola: dict[str, QLineEdit] = {}
        for klucz, etykieta in pola:
            edycja = QLineEdit()
            self._pola[klucz] = edycja
            uklad.addRow(etykieta, edycja)
        self._wybor = QCheckBox(pole_wyboru) if pole_wyboru is not None else None
        if self._wybor is not None:
            uklad.addRow(self._wybor)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText(przycisk)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad.addRow(przyciski)

    def wartosci(self) -> dict[str, str]:
        return {klucz: edycja.text().strip() for klucz, edycja in self._pola.items()}

    def jednorazowe(self) -> bool:
        return self._wybor is not None and self._wybor.isChecked()


def _tabela(kolumny: tuple[str, ...], rozciagana: int | None) -> QTableWidget:
    """Tabela tylko do odczytu, wzorem `screens/kontrola_miesiaca.py`.

    `rozciagana` to indeks kolumny, która zabiera resztę szerokości. `None` oznacza,
    że każda kolumna ma szerokość swojej treści, a nadmiar przewija się w bok."""
    tabela = QTableWidget(0, len(kolumny))
    tabela.setHorizontalHeaderLabels(list(kolumny))
    # Wygląd wspólny dla wszystkich tabel programu (wiersz 44 px, wyraźny
    # nagłówek) — patrz `gui.powloka.zastosuj_wyglad_tabeli`. Ta tabela
    # jest listą do PRZECZYTANIA, nie do wybrania, więc zaznaczenie
    # wiersza (włączone przez wspólny wygląd) jest zaraz potem wyłączane
    # z powrotem, jak przed ujednoliceniem.
    zastosuj_wyglad_tabeli(tabela)
    tabela.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
    naglowek = tabela.horizontalHeader()
    for indeks in range(len(kolumny)):
        naglowek.setSectionResizeMode(
            indeks,
            QHeaderView.ResizeMode.Stretch
            if indeks == rozciagana
            else QHeaderView.ResizeMode.ResizeToContents,
        )
    return tabela


class EkranRozliczenieRoczne(QWidget):
    def __init__(
        self, cfg: Konfiguracja, watek: WatekBazy, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._dane: DaneRozliczeniaRocznego | None = None
        #: Rok OSTATNIEGO zlecenia — nie ten wpisany w pole. Odświeżenie
        #: po mutacji ma dotyczyć roku, który właśnie zamknięto, a nie
        #: tego, co użytkownik zdążył w międzyczasie wpisać w selektor.
        self._rok_zlecony: int | None = None
        #: Odliczenia z tabeli strat: numer -> (rok powstania straty, opis z tabeli).
        self._odliczenia: dict[int, tuple[int, str]] = {}

        # `naglowek_ekranu` zamiast `<h2>`.
        self._naglowek = naglowek_ekranu("Podatki i deklaracje — Rozliczenie roczne")

        self._pole_rok = QLineEdit()
        self._pole_rok.setPlaceholderText("RRRR")
        self._przycisk_pokaz = QPushButton("Pokaż")
        self._przycisk_pokaz.clicked.connect(self._pokaz)

        pasek_rok = QHBoxLayout()
        pasek_rok.addWidget(QLabel("Rok rozliczeniowy:"))
        pasek_rok.addWidget(self._pole_rok)
        pasek_rok.addWidget(self._przycisk_pokaz)
        pasek_rok.addStretch()

        self._kafel_przychody = QLabel(_BRAK_WARTOSCI)
        self._kafel_koszty = QLabel(_BRAK_WARTOSCI)
        self._kafel_dochod = QLabel(_BRAK_WARTOSCI)
        pasek_kafli = QHBoxLayout()
        for tytul, kafel in (
            ("Przychody narastająco", self._kafel_przychody),
            ("Koszty narastająco", self._kafel_koszty),
            ("Dochód", self._kafel_dochod),
        ):
            grupa = QGroupBox(tytul)
            uklad_kafla = QVBoxLayout(grupa)
            uklad_kafla.addWidget(kafel)
            pasek_kafli.addWidget(grupa)

        #: Stan 8 — plakietka roku zamkniętego. Ukryta, dopóki rok nie
        #: jest zamknięty; nigdy pusta i widoczna naraz.
        self._plakietka_zamkniecia = QLabel()
        self._plakietka_zamkniecia.setWordWrap(True)
        self._plakietka_zamkniecia.setVisible(False)

        #: Stany 3, 4 i 5 — jedno zdanie o tym, dlaczego nie ma danych.
        self._komunikat = QLabel()
        self._komunikat.setWordWrap(True)

        self._tabela_pozycji = _tabela(_KOLUMNY_POZYCJI, rozciagana=None)

        # Stan „poza zakresem” (stan 4 tego ekranu — rok wcześniejszy
        # niż rozpoczęcie
        # działalności) jest JEDYNYM, w którym `_tabela_pozycji` naprawdę
        # ma zero wierszy — usługa (`uslugi.podatki
        # .pobierz_dane_rozliczenia_rocznego`) zwraca wtedy `pozycje=`.
        # Stan „pusty” ZAWSZE ma
        # sześć wierszy checklisty ze statusem „Wymaga uzupełnienia" —
        # nie jest to wielka pusta tabela, więc zostaje bez zmian, tak
        # jak w `remanenty.py` (nie chowamy realnych wierszy pod
        # ilustracją). Neutralne stany (ładowanie, błąd, przełączenie
        # podmiotu) zawsze wracają do tabeli — `PustyStan` tylko gdy
        # backend faktycznie potwierdził brak roku w zakresie.
        self._pusty_stan_pozycji = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")
        self._stos_pozycji = QStackedWidget()
        self._stos_pozycji.addWidget(self._tabela_pozycji)
        self._stos_pozycji.addWidget(self._pusty_stan_pozycji)

        self._brama = QLabel()
        self._brama.setWordWrap(True)
        # Literały kolorów są zakazane w ekranach —
        # kolor idzie przez rolę arkusza (`styl.qss`: `QLabel[drugorzedny="true"]`),
        # nie przez `setStyleSheet` wprost.
        self._brama.setProperty("drugorzedny", "true")

        self._przycisk_przygotuj = QPushButton("Przygotuj rozliczenie roczne")
        self._przycisk_przygotuj.setEnabled(False)
        self._przycisk_przygotuj.clicked.connect(self._przygotuj_rozliczenie)
        # JEDEN przycisk pierwszorzędny na ekran — cel
        # tego ekranu, nie „Dodaj załącznik" (czynność pomocnicza).
        self._przycisk_przygotuj.setProperty("rola", "glowny")

        self._tabela_brakujacych = _tabela(_KOLUMNY_BRAKUJACYCH, rozciagana=1)
        self._wskazowka_brakujacych = QLabel(_WSKAZOWKA_REMANENTU)
        self._wskazowka_brakujacych.setWordWrap(True)

        grupa_lista = QGroupBox("Lista kontrolna rozliczenia rocznego")
        uklad_listy = QVBoxLayout(grupa_lista)
        uklad_listy.addWidget(self._stos_pozycji)

        grupa_brama = QGroupBox("Przygotowanie rozliczenia")
        uklad_bramy = QVBoxLayout(grupa_brama)
        uklad_bramy.addWidget(self._brama)
        uklad_bramy.addWidget(self._przycisk_przygotuj)

        grupa_brakujacych = QGroupBox("⚠ Brakujące elementy")
        uklad_brakujacych = QVBoxLayout(grupa_brakujacych)
        uklad_brakujacych.addWidget(self._tabela_brakujacych)
        uklad_brakujacych.addWidget(self._wskazowka_brakujacych)

        kolumna_lewa = QVBoxLayout()
        kolumna_lewa.addLayout(pasek_kafli)
        kolumna_lewa.addWidget(self._plakietka_zamkniecia)
        kolumna_lewa.addWidget(self._komunikat)
        kolumna_lewa.addWidget(grupa_lista)
        kolumna_lewa.addWidget(grupa_brama)
        kolumna_lewa.addWidget(grupa_brakujacych)

        self._tabela_zalacznikow = _tabela(_KOLUMNY_ZALACZNIKOW, rozciagana=None)
        self._pusty_zalaczniki = QLabel(_PUSTE_ZALACZNIKI)
        self._pusty_zalaczniki.setWordWrap(True)
        self._przycisk_zalacznik = QPushButton("⊕ Dodaj załącznik")
        self._przycisk_zalacznik.setEnabled(False)
        self._przycisk_zalacznik.clicked.connect(self._dodaj_zalacznik)

        grupa_zalacznikow = QGroupBox("Załączniki roczne")
        uklad_zalacznikow = QVBoxLayout(grupa_zalacznikow)
        uklad_zalacznikow.addWidget(self._tabela_zalacznikow)
        uklad_zalacznikow.addWidget(self._pusty_zalaczniki)
        uklad_zalacznikow.addWidget(self._przycisk_zalacznik)

        kolumna_prawa = QVBoxLayout()
        kolumna_prawa.addWidget(grupa_zalacznikow)
        kolumna_prawa.addStretch()

        korpus = QHBoxLayout()
        korpus.addLayout(kolumna_lewa, 2)
        korpus.addLayout(kolumna_prawa, 1)

        # Wysokość: przy oknie
        # 1180x820 stos ekranów dostaje ~681 px; ten ekran — trzy tabele
        # (pozycji, brakujących, załączników) plus kafle i bramę naraz —
        # sam mierzył 830 px. Zawartość idzie w `QScrollArea`, tym samym
        # wzorcem co `podatki.py` (patrz komentarz tamże) — TREŚĆ zostaje
        # w całości, tylko dostępna przewijaniem, gdy okno jest niższe
        # niż suma sekcji, żadna pozycja checklisty ani wiersz tabeli nie
        # znika.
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
        uklad.addLayout(pasek_rok)
        # Eksporty zapisane przez serwer (tryb zdalny): pobranie do katalogu podręcznego i otwarcie.
        self._panel_eksportu = PanelPlikowSerwera(watek, self, nazwa_rodzaju="eksport")
        self._panel_eksportu.setObjectName("rozliczenie_roczne_eksport_serwera")
        uklad.addWidget(self._panel_eksportu)
        uklad.addLayout(korpus)

        self._tabela_strat = _tabela(_KOLUMNY_STRAT, rozciagana=None)
        self._tabela_strat.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._tabela_strat.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._tabela_strat.itemSelectionChanged.connect(self._ustaw_stan_przyciskow)
        self._pusty_straty = QLabel(_PUSTE_STRATY)
        self._pusty_straty.setWordWrap(True)
        self._przycisk_dodaj_strate = QPushButton("Dodaj stratę…")
        self._przycisk_z_ksiag = QPushButton("Wylicz z ksiąg…")
        self._przycisk_odlicz = QPushButton("Odlicz zaznaczoną…")
        self._przycisk_usun_strate = QPushButton("Usuń zaznaczoną…")
        self._przycisk_usun_odliczenie = QPushButton("Usuń odliczenie…")
        pasek_strat = QHBoxLayout()
        for przycisk, akcja in (
            (self._przycisk_dodaj_strate, self._dodaj_strate),
            (self._przycisk_z_ksiag, self._wylicz_z_ksiag),
            (self._przycisk_odlicz, self._odlicz_strate),
            (self._przycisk_usun_strate, self._usun_strate),
            (self._przycisk_usun_odliczenie, self._usun_odliczenie),
        ):
            przycisk.clicked.connect(akcja)
            pasek_strat.addWidget(przycisk)
        pasek_strat.addStretch()
        self._wskazowka_strat = QLabel()
        self._wskazowka_strat.setWordWrap(True)
        grupa_strat = QGroupBox("Straty z lat ubiegłych (art. 9 ust. 3)")
        uklad_strat = QVBoxLayout(grupa_strat)
        uklad_strat.addWidget(self._wskazowka_strat)
        uklad_strat.addWidget(self._tabela_strat)
        uklad_strat.addWidget(self._pusty_straty)
        uklad_strat.addLayout(pasek_strat)
        uklad.addWidget(grupa_strat)
        uklad.addStretch()

        # wzorem `bank.py`. Rodzic jest `self` (żyje tak
        # długo, jak ekran) — patrz pułapka opisana przy `NakladkaZajetosci`
        # w `powloka.py`.
        self._zaslona = NakladkaZajetosci(self)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_DANE, self._blad)
        router.zarejestruj(_POL_ZAMKNIJ_ROK, self._blad)
        router.zarejestruj(_POL_ZALACZNIK, self._blad)
        router.zarejestruj(_POL_STRATY, self._blad)
        router.zarejestruj(_POL_STRATY_ZAPIS, self._blad)

        self._ustaw_stan_przyciskow()

    # --- pobieranie danych ---

    def _wybrany_rok(self) -> int | None:
        tekst = self._pole_rok.text().strip()
        if not tekst:
            QMessageBox.warning(self, "Brak danych", "Podaj rok rozliczeniowy (RRRR).")
            return None
        try:
            return int(tekst)
        except ValueError:
            QMessageBox.warning(
                self,
                "Nieprawidłowy rok",
                f"„{tekst}” nie jest rokiem. Podaj cztery cyfry, np. 2026.",
            )
            return None

    def _pokaz(self) -> None:
        rok = self._wybrany_rok()
        if rok is None:
            return
        self._zlec_dane(rok)

    def _zlec_dane(self, rok: int) -> None:
        """Jedyne miejsce wysyłające `_POL_DANE` — woła je i „Pokaż”, i
        odświeżenie po udanej mutacji, żeby obie drogi zostawiały ekran
        w tym samym stanie 1 przed odpowiedzią."""
        self._rok_zlecony = rok
        self._ustaw_ladowanie(rok)
        self._kontekst.wyslij(
            self._watek, _POL_DANE, polecenia.pobierz_dane_rozliczenia_rocznego, rok
        )
        self._zlec_straty(rok)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści widok NATYCHMIAST — wzorzec z pozostałych ekranów,
        patrz `kontrola_miesiaca.py`/`zamkniecia.py`. Dane poprzedniego
        podmiotu nie mają prawa zostać na ekranie ani chwili dłużej.

        zlecenie w locie porzucone przez zmianę podmiotu
        NIE dostanie już własnej odpowiedzi — bez jawnego zdjęcia tu,
        zasłona zostałaby zawieszona na zawsze (innych ekranów,
        świadomie NIE powielony)."""
        self._zaslona.ukryj()
        self._dane = None
        self._rok_zlecony = None
        self._wyczysc_widok()
        self._wyczysc_straty()
        self._komunikat.setText("")
        self._ustaw_stan_przyciskow()

    # --- rysowanie stanów ---

    def _wyczysc_widok(self) -> None:
        """Wspólny „czysty ekran” dla stanu 1, stanu 5 i przełączenia
        podmiotu — kafle i wszystkie trzy tabele wracają do `—`."""
        self._kafel_przychody.setText(_BRAK_WARTOSCI)
        self._kafel_koszty.setText(_BRAK_WARTOSCI)
        self._kafel_dochod.setText(_BRAK_WARTOSCI)
        self._plakietka_zamkniecia.setVisible(False)
        self._plakietka_zamkniecia.setText("")
        self._tabela_pozycji.setRowCount(0)
        # Neutralny reset — czyszczenie widoku (ładowanie, błąd,
        # przełączenie podmiotu) NIGDY nie jest samo w sobie potwierdzonym
        # pustym stanem, więc stos zawsze wraca do tabeli.
        self._stos_pozycji.setCurrentWidget(self._tabela_pozycji)
        self._tabela_brakujacych.setRowCount(0)
        self._tabela_zalacznikow.setRowCount(0)
        self._pusty_zalaczniki.setText(_BRAK_WARTOSCI)
        self._brama.setText("")

    def _wypelnij_liste_kontrolna_statusem(self, status: str) -> None:
        """Sześć pozycji z nazwami i JEDNYM wspólnym statusem — nośnik
        stanu 1 (`sprawdzam…`) i stanu 5 (`—`).

        Nazwy pochodzą z `uslugi.podatki
        .NAZWY_POZYCJI_LISTY_KONTROLNEJ`, nie z drugiej kopii w tym
        pliku: dopisanie siódmej pozycji w warstwie usług ma się tu
        pokazać samo, a nie rozjechać po cichu."""
        self._tabela_pozycji.setRowCount(len(NAZWY_POZYCJI_LISTY_KONTROLNEJ))
        for wiersz, nazwa in enumerate(NAZWY_POZYCJI_LISTY_KONTROLNEJ):
            self._tabela_pozycji.setItem(wiersz, 0, QTableWidgetItem(nazwa))
            self._tabela_pozycji.setItem(wiersz, 1, QTableWidgetItem(""))
            self._tabela_pozycji.setItem(wiersz, 2, QTableWidgetItem(status))
            self._tabela_pozycji.setItem(wiersz, 3, QTableWidgetItem(""))

    def _ustaw_ladowanie(self, rok: int) -> None:
        """Stan 1 (ładowanie)."""
        self._dane = None
        self._wyczysc_widok()
        self._wyczysc_straty()
        self._wypelnij_liste_kontrolna_statusem(_STATUS_SPRAWDZAM)
        self._komunikat.setText(f"Sprawdzam gotowość rozliczenia rocznego {rok}…")
        self._ustaw_zajety(True)

    def _pokaz_dane(self, dane: DaneRozliczeniaRocznego) -> None:
        """Stany 2, 3, 4, 7, 8 i 9 — wszystkie rysowane z jednej,
        kompletnej odpowiedzi warstwy usług."""
        self._dane = dane
        self._wyczysc_widok()

        self._kafel_przychody.setText(dane.przychody or _BRAK_WARTOSCI)
        self._kafel_koszty.setText(dane.koszty or _BRAK_WARTOSCI)
        self._kafel_dochod.setText(dane.dochod or _BRAK_WARTOSCI)

        if dane.rok_zamkniety:
            self._plakietka_zamkniecia.setText(
                f"Rok zamknięty — suma kontrolna {dane.suma_kontrolna}"
            )
            self._plakietka_zamkniecia.setVisible(True)

        if dane.poza_zakresem:
            # Prawdziwie pusta tabela (`dane.pozycje == `) — zdanie idzie
            # do `PustyStan` zamiast wisieć nad wielką pustą tabelą.
            self._pusty_stan_pozycji.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                naglowek=(
                    f"Działalność nie istniała w {dane.rok} — nie ma za ten "
                    "rok rozliczenia."
                ),
            )
            self._stos_pozycji.setCurrentWidget(self._pusty_stan_pozycji)
        elif dane.pusty:
            self._komunikat.setText(
                f"Za rok {dane.rok} nie ma jeszcze żadnych wpisów w księdze — "
                "rozliczenie roczne nie ma z czego powstać."
            )
        else:
            self._komunikat.setText("")

        self._tabela_pozycji.setRowCount(len(dane.pozycje))
        for wiersz, pozycja in enumerate(dane.pozycje):
            self._tabela_pozycji.setItem(wiersz, 0, QTableWidgetItem(pozycja.nazwa))
            self._tabela_pozycji.setItem(wiersz, 1, QTableWidgetItem(pozycja.opis))
            self._tabela_pozycji.setItem(wiersz, 2, QTableWidgetItem(pozycja.status))
            self._tabela_pozycji.setItem(wiersz, 3, QTableWidgetItem(pozycja.powod))

        self._brama.setText(dane.brama)

        self._tabela_brakujacych.setRowCount(len(dane.brakujace))
        for wiersz, element in enumerate(dane.brakujace):
            self._tabela_brakujacych.setItem(wiersz, 0, QTableWidgetItem(element.tytul))
            self._tabela_brakujacych.setItem(wiersz, 1, QTableWidgetItem(element.opis))
            self._tabela_brakujacych.setItem(
                wiersz, 2, QTableWidgetItem(element.etykieta_akcji)
            )

        self._tabela_zalacznikow.setRowCount(len(dane.zalaczniki))
        for wiersz, zalacznik in enumerate(dane.zalaczniki):
            self._tabela_zalacznikow.setItem(
                wiersz, 0, QTableWidgetItem(zalacznik.nazwa)
            )
            self._tabela_zalacznikow.setItem(wiersz, 1, QTableWidgetItem(zalacznik.data))
            self._tabela_zalacznikow.setItem(
                wiersz, 2, QTableWidgetItem(zalacznik.format)
            )
            self._tabela_zalacznikow.setItem(
                wiersz, 3, QTableWidgetItem(zalacznik.rozmiar)
            )
        self._pusty_zalaczniki.setText("" if dane.zalaczniki else _PUSTE_ZALACZNIKI)

        self._ustaw_stan_przyciskow()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_DANE:
            self._ustaw_zajety(False)
            self._pokaz_dane(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZAMKNIJ_ROK:
            self._ustaw_zajety(False)
            self._panel_eksportu.ustaw_pliki(wynik.eksport)  # type: ignore[attr-defined]
            QMessageBox.information(
                self,
                "Rok zamknięty",
                "Rozliczenie roczne przygotowane — rok zamknięty, suma "
                "kontrolna księgi utrwalona. Eksporty zapisane na dysku.",
            )
            self._odswiez_po_mutacji()
        elif id_polecenia == _POL_STRATY:
            self._pokaz_straty(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_STRATY_ZAPIS:
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Straty z lat ubiegłych", "Ewidencja strat zaktualizowana.")
            self._odswiez_po_mutacji()
        elif id_polecenia == _POL_ZALACZNIK:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Załącznik zarejestrowany",
                "Plik skopiowano do katalogu roku i wpisano do rejestru dokumentów z podaną datą. "
                "Pojawi się na liście „Załączniki roczne”.",
            )
            self._odswiez_po_mutacji()

    def _odswiez_po_mutacji(self) -> None:
        """DRUGIE zlecenie `_POL_DANE`, wysłane samo — bez kolejnego
        kliknięcia „Pokaż”. Bez niego ekran po udanej mutacji pokazywałby
        stan sprzed niej."""
        rok = self._rok_zlecony
        if rok is None:
            return
        self._zlec_dane(rok)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        # Zapadka jak w `kontrola_miesiaca._blad`: błąd zaległego
        # zlecenia z podmiotu, który właściciel już opuścił, nie ma prawa
        # nadpisać widoku podmiotu widocznego teraz.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_STRATY:
            # Odczyt strat nie trzyma zasłony, więc jego błąd jej nie zdejmuje.
            pokaz_blad_domenowy(self, wyjatek)
            return
        self._ustaw_zajety(False)

        if id_polecenia == _POL_ZALACZNIK and isinstance(
            wyjatek, DuplikatDokumentuError
        ):
            # Duplikat załącznika jest
            # KOMUNIKATEM, nie awarią — plik już jest w rejestrze, więc
            # stan bazy jest poprawny, a nie zepsuty. Okno błędu
            # domenowego (ikona ostrzeżenia, tytuł z nazwą klasy
            # wyjątku) czytałoby się jak usterka programu.
            QMessageBox.information(
                self, "Ten plik już jest w rejestrze", str(wyjatek)
            )
            return

        if id_polecenia == _POL_DANE:
            # Stan 5. Widok sprzed błędu MUSI zniknąć w całości: sześć
            # pozycji z poprzedniego, udanego biegu wyglądałoby jak
            # odpowiedź na bieżące żądanie, a pozycja świecąca się na
            # „Gotowe” po padniętym sprawdzeniu jest twierdzeniem
            # ODWROTNYM od prawdy.
            self._dane = None
            self._wyczysc_widok()
            self._wyczysc_straty()
            self._wypelnij_liste_kontrolna_statusem(_BRAK_WARTOSCI)
            self._komunikat.setText(
                "Błąd odczytu — stan gotowości rozliczenia rocznego jest "
                "nieznany. Żadna pozycja listy kontrolnej nie została "
                "potwierdzona. Napraw przyczynę błędu poniżej i naciśnij "
                "„Pokaż” ponownie."
            )
            self._ustaw_stan_przyciskow()

        if id_polecenia == _POL_ZAMKNIJ_ROK:
            # Zamknięcie zatwierdza się w transakcji, a eksport biegnie PO niej.
            # Błąd eksportu (pełny dysk, brak uprawnień) zostawia rok zamknięty w
            # bazie, więc ekran czyta stan od nowa, zamiast zostawiać widok sprzed
            # zamknięcia z aktywnym przyciskiem.
            self._odswiez_po_mutacji()

        pokaz_blad_domenowy(self, wyjatek)

    # --- stan przycisków ---

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        dane = self._dane

        mozna_przygotowac = (
            not zajety
            and dane is not None
            and not dane.poza_zakresem
            and not dane.pusty
            and not dane.brama
        )
        self._przycisk_przygotuj.setEnabled(mozna_przygotowac)
        # Stan 7: przycisk WYŁĄCZONY Z PODANYM POWODEM, nigdy ukryty.
        # Powód stoi w dwóch miejscach naraz — w podpowiedzi i w zdaniu
        # `self._brama` widocznym obok — bo podpowiedź wymaga najechania
        # myszą, a właściciel ma zobaczyć powód bez szukania.
        if mozna_przygotowac:
            podpowiedz = ""
        elif dane is None:
            podpowiedz = "Wskaż rok rozliczeniowy i naciśnij „Pokaż”."
        elif dane.poza_zakresem or dane.pusty:
            podpowiedz = self._komunikat.text()
        else:
            podpowiedz = dane.brama
        self._przycisk_przygotuj.setToolTip(podpowiedz)

        # Załączniki wolno dodawać także do roku ZAMKNIĘTEGO (stan 8)
        # — rejestracja dokumentu nie dotyka księgi, więc pieczęć
        # roku jej nie zabrania.
        self._przycisk_zalacznik.setEnabled(
            not zajety and dane is not None and not dane.poza_zakresem
        )

        self._przycisk_pokaz.setEnabled(not zajety)
        self._pole_rok.setEnabled(not zajety)

        # Straty dopisuje się i odlicza tylko przy załadowanym roku, który nie jest poza zakresem.
        ewidencja_aktywna = not zajety and dane is not None and not dane.poza_zakresem
        zaznaczona = self._zaznaczona_strata() is not None
        self._przycisk_dodaj_strate.setEnabled(ewidencja_aktywna)
        self._przycisk_z_ksiag.setEnabled(ewidencja_aktywna)
        self._przycisk_usun_odliczenie.setEnabled(ewidencja_aktywna)
        self._przycisk_odlicz.setEnabled(ewidencja_aktywna and zaznaczona)
        self._przycisk_usun_strate.setEnabled(ewidencja_aktywna and zaznaczona)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    # --- akcje ---

    def _przygotuj_rozliczenie(self) -> None:
        dane = self._dane
        if dane is None:
            return
        dialog = _PotwierdzZamkniecieRokuDialog(dane.rok, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAMKNIJ_ROK,
            potwierdzone_w_dialogu(self._watek, polecenia.zamknij_rok),
            dane.rok,
            opis=f"Zamknięcie roku {dane.rok} i eksport rozliczenia rocznego.",
        )

    def _dodaj_zalacznik(self) -> None:
        dane = self._dane
        if dane is None:
            return
        # Ten sam zbiór rozszerzeń co na stronie: adapter przyjmuje tylko je i sprawdza zawartość.
        rozszerzenia = " ".join(f"*{r}" for r in polecenia.ROZSZERZENIA_ZALACZNIKOW_ROCZNYCH)
        sciezka, _ = QFileDialog.getOpenFileName(
            self,
            f"Wybierz plik załącznika rocznego {dane.rok}",
            filter=f"Załączniki ({rozszerzenia});;Wszystkie pliki (*)",
        )
        if not sciezka:
            return
        # Data dokumentu wyznacza rok, w którym załącznik trafia na listę. Program jej nie zgaduje:
        # pyta, anulowanie to brak zapisu, a pusta odpowiedź to komunikat „Uzupełnij” bez zapisu.
        data, ok = QInputDialog.getText(
            self,
            f"Data dokumentu załącznika rocznego {dane.rok}",
            f"Data dokumentu (RRRR-MM-DD, w roku {dane.rok}):",
        )
        if not ok:
            return
        data = data.strip()
        if not data:
            QMessageBox.warning(
                self,
                f"Załącznik roczny {dane.rok}",
                f"Uzupełnij: data dokumentu RRRR-MM-DD, w roku {dane.rok}. Bez niej załącznik nie trafi do listy roku.",
            )
            return
        # Bez potwierdzenia: rejestracja pliku
        # jest odwracalna w tym sensie, że niczego nie zmienia w księdze,
        # a właściciel właśnie wskazał ten plik w oknie wyboru — drugie
        # pytanie „na pewno?" byłoby pytaniem o to samo.
        self._ustaw_zajety(True)
        if self._watek.tryb_zdalny:
            self._kontekst.wyslij(
                self._watek,
                _POL_ZALACZNIK,
                polecenia.zarejestruj_zalacznik_roczny,
                PlikZLaptopa(Path(sciezka)),
                dane.rok,
                data,
                opis=f"Rejestracja załącznika rocznego {dane.rok}: {Path(sciezka).name}",
            )
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_ZALACZNIK,
            polecenia.zarejestruj_zalacznik_roczny,
            sciezka,
            dane.rok,
            data,
            opis=f"Rejestracja załącznika rocznego {dane.rok}: {Path(sciezka).name}",
        )

    # --- straty z lat ubiegłych (art. 9 ust. 3) ---

    def _zlec_straty(self, rok: int) -> None:
        self._wskazowka_strat.setText(f"{polecenia.wskazowka_strat(rok)} {_DOPISEK_STRAT}")
        self._kontekst.wyslij(
            self._watek,
            _POL_STRATY,
            polecenia.pobierz_straty_na_rok,
            rok=rok,
            opis=f"Ewidencja strat z lat ubiegłych, rok {rok}.",
        )

    def _wyczysc_straty(self) -> None:
        self._tabela_strat.setRowCount(0)
        self._pusty_straty.setText("")
        self._odliczenia = {}

    def _pokaz_straty(self, wiersze: tuple[WierszStraty, ...]) -> None:
        self._odliczenia = {o.id: (w.rok_powstania, o.tekst) for w in wiersze for o in w.odliczenia}
        self._tabela_strat.setRowCount(len(wiersze))
        for numer_wiersza, w in enumerate(wiersze):
            odliczenia = "; ".join(f"#{o.id} {o.tekst}" for o in w.odliczenia) or _BRAK_WARTOSCI
            komorki = (
                str(w.id),
                str(w.rok_powstania),
                w.kwota,
                w.skad,
                w.odliczono_przed,
                w.pozostalo,
                w.maks_udzial,
                w.maks_jednorazowo,
                odliczenia,
            )
            for kolumna, tekst in enumerate(komorki):
                self._tabela_strat.setItem(numer_wiersza, kolumna, QTableWidgetItem(tekst))
        self._pusty_straty.setText("" if wiersze else _PUSTE_STRATY)
        self._ustaw_stan_przyciskow()

    def _zaznaczona_strata(self) -> int | None:
        zaznaczenie = self._tabela_strat.selectionModel().selectedRows()
        if not zaznaczenie:
            return None
        komorka = self._tabela_strat.item(zaznaczenie[0].row(), 0)
        return int(komorka.text()) if komorka is not None else None

    def _numer_pola(self, tekst: str, nazwa: str) -> int | None:
        try:
            return int(tekst)
        except ValueError:
            QMessageBox.warning(
                self, "Nieprawidłowa wartość", f"„{nazwa}” musi być liczbą całkowitą, a jest „{tekst}”."
            )
            return None

    def _dodaj_strate(self) -> None:
        dialog = _FormularzStratyDialog(
            self,
            "Dodaj stratę z lat ubiegłych",
            (
                ("rok", "Rok powstania straty"),
                ("kwota", "Strata (zł)"),
                ("odliczono_przed", "Odliczono przed programem (zł; wpisz 0, gdy nic)"),
                ("jednorazowe_przed_programem", "Użyto już odliczenia jednorazowego przed programem? (tak/nie)"),
                ("uwagi", "Uwagi (nieobowiązkowe)"),
            ),
            "Zapisz stratę",
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        wartosci = dialog.wartosci()
        rok_powstania = self._numer_pola(wartosci["rok"], "Rok powstania straty")
        if rok_powstania is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_STRATY_ZAPIS,
            polecenia.dodaj_strate,
            rok_powstania=rok_powstania,
            kwota=wartosci["kwota"],
            odliczono_przed=wartosci["odliczono_przed"],
            jednorazowe_przed_programem=wartosci["jednorazowe_przed_programem"],
            uwagi=wartosci["uwagi"] or None,
            opis=f"Dodanie straty z {rok_powstania} roku.",
        )

    def _wylicz_z_ksiag(self) -> None:
        dialog = _FormularzStratyDialog(
            self,
            "Wylicz stratę z zamkniętych ksiąg",
            (
                ("rok", "Rok powstania straty"),
                ("odliczono_przed", "Odliczono przed programem (zł; wpisz 0, gdy nic)"),
                ("jednorazowe_przed_programem", "Użyto już odliczenia jednorazowego przed programem? (tak/nie)"),
            ),
            "Wylicz",
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        wartosci = dialog.wartosci()
        rok_powstania = self._numer_pola(wartosci["rok"], "Rok powstania straty")
        if rok_powstania is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_STRATY_ZAPIS,
            polecenia.wylicz_strate_z_ksiag,
            rok_powstania=rok_powstania,
            odliczono_przed=wartosci["odliczono_przed"],
            jednorazowe_przed_programem=wartosci["jednorazowe_przed_programem"],
            opis=f"Wyliczenie straty z ksiąg roku {rok_powstania}.",
        )

    def _odlicz_strate(self) -> None:
        strata = self._zaznaczona_strata()
        rok = self._rok_zlecony
        if strata is None or rok is None:
            return
        dialog = _FormularzStratyDialog(
            self,
            f"Odlicz stratę #{strata} za {rok}",
            (("kwota", "Kwota odliczenia (zł)"),),
            "Odlicz",
            pole_wyboru="Jednorazowo (art. 9 ust. 3 pkt 2), zamiast odliczenia do udziału z pkt 1",
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_STRATY_ZAPIS,
            polecenia.odlicz_strate,
            strata_id=strata,
            rok=rok,
            kwota=dialog.wartosci()["kwota"],
            jednorazowe=dialog.jednorazowe(),
            opis=f"Odliczenie straty #{strata} za {rok}.",
        )

    def _usun_strate(self) -> None:
        strata = self._zaznaczona_strata()
        if strata is None:
            return
        if not potwierdz_nieodwracalne(
            self,
            f"Usunąć stratę #{strata}?",
            "Strata znika z ewidencji. Strata z odliczeniami nie zostanie usunięta: najpierw usuń jej odliczenia.",
            "Program usunie wpis straty z bazy, jeśli nie ma ona odliczeń.",
        ):
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_STRATY_ZAPIS,
            potwierdzone_w_dialogu(self._watek, polecenia.usun_strate),
            strata_id=strata,
            opis=f"Usunięcie straty #{strata}.",
        )

    def _usun_odliczenie(self) -> None:
        rok = self._rok_zlecony
        if rok is None:
            return
        dialog = _FormularzStratyDialog(
            self,
            "Usuń odliczenie straty",
            (("odliczenie", "Numer odliczenia (z kolumny Odliczenia, po znaku #)"),),
            "Dalej",
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        odliczenie = self._numer_pola(dialog.wartosci()["odliczenie"], "Numer odliczenia")
        if odliczenie is None:
            return
        znane = self._odliczenia.get(odliczenie)
        if znane is None:
            QMessageBox.warning(
                self,
                "Nieznane odliczenie",
                f"Nie ma odliczenia #{odliczenie} w tabeli strat. Wpisz numer z kolumny „Odliczenia”, po znaku #.",
            )
            return
        rok_straty, opis = znane
        if not potwierdz_nieodwracalne(
            self,
            f"Usunąć odliczenie #{odliczenie}?",
            f"Strata z {rok_straty} roku, odliczenie {opis}. Kwota odliczenia wraca do kwoty pozostałej do odliczenia tej straty.",
            "Program usunie wpis odliczenia z bazy.",
        ):
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_STRATY_ZAPIS,
            potwierdzone_w_dialogu(self._watek, polecenia.usun_odliczenie_straty),
            odliczenie_id=odliczenie,
            opis=f"Usunięcie odliczenia #{odliczenie}.",
        )
