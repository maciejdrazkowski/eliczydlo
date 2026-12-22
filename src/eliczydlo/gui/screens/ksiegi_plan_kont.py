"""Ekran „Księgowość > Plan kont" — widoczny WYŁĄCZNIE dla podmiotu
prowadzącego księgi handlowe.

## Czym ten ekran jest, a czym nie

Pokazuje plan kont: tabelą tego, co siedzi w tabeli `konto`
(migracja `0033`), razem z datą wejścia w życie i datą zamknięcia konta.

Zapisy planu są cztery i okno wykonuje je przyciskami nad tabelą: założenie konta
(`ksiegi konto dodaj`), zamknięcie konta datą (`ksiegi konto zamknij`), znacznik
JPK_KR (`ksiegi konto znacznik`) i zasianie wzorca na pustej księdze (`ksiegi konto
zasiej`). Każdy idzie przez tę samą usługę co polecenie w wierszu poleceń, a odmowę
usługi pokazuje komunikat; plan wtedy się nie zmienia.

Ekran mówi to wprost zdaniem pod tabelą, zamiast pokazywać wyszarzone
przyciski — przycisk, który nigdy nie działa, jest obietnicą, nie
informacją (`gui/okno_glowne.py`, komentarz o pozycji prowadzącej
donikąd).

## Konta zamknięte SĄ w tabeli

`polecenia.pobierz_plan_kont` czyta plan BEZ filtra na dzień. Konto z
zapisami nigdy nie znika (wyzwalacz `trg_konto_z_zapisami_nie_znika`),
wychodzi z użycia przez `obowiazuje_do` — i to jest fakt o planie kont,
który ekran ma pokazać, a nie ukryć.

## Prezentacja

Warstwa PREZENTACJI korzysta ze wspólnych komponentów `gui.powloka`
(`Karta`, `PustyStan`, `NakladkaZajetosci`, `PanelSzczegolow`,
`zastosuj_wyglad_tabeli`): tabela po lewej i panel szczegółów
zaznaczonej pozycji po prawej.
Świadomie NIE ma tu czterech kafli KPI („kont w
planie”/„koszty”/„przychody”/„różnica kontrolna”) — trzy z czterech
liczb (koszty, przychody, różnica kontrolna w złotówkach) nie mają
odpowiednika w `polecenia.pobierz_plan_kont`, a program nie zgaduje
liczb, których nie policzył (pryncypium „zero fikcyjnych funkcji”).
Liczba kont w planie zostaje tym, czym była — zdaniem pod tabelą."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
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
from eliczydlo.gui.formularz_zapisu import FormularzZapisu, Pole
from eliczydlo.gui.polecenia import WierszPlanuKont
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
from eliczydlo.gui.uklady import RzadZawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu

_POL_PLAN_KONT = "ksiegi_plan_kont"
_POL_ZASIEJ = "ksiegi_plan_kont_zasiej"
_POL_DODAJ = "ksiegi_plan_kont_dodaj"
_POL_ZAMKNIJ = "ksiegi_plan_kont_zamknij"
_POL_ZNACZNIK = "ksiegi_plan_kont_znacznik"
_POL_SPRAWOZDANIE = "ksiegi_plan_kont_sprawozdanie"
_ZAPISY = (_POL_ZASIEJ, _POL_DODAJ, _POL_ZAMKNIJ, _POL_ZNACZNIK, _POL_SPRAWOZDANIE)

_KOMUNIKATY_ZAPISU: dict[str, str] = {
    _POL_DODAJ: "Konto dodane do planu kont.",
    _POL_ZAMKNIJ: "Konto zamknięte. Zapisy sprzed tej daty zostają, konto z zapisami nie znika z planu.",
    _POL_ZNACZNIK: "Znacznik JPK_KR przypisany do konta.",
    _POL_SPRAWOZDANIE: "Miejsce konta w sprawozdaniu zapisane.",
}

_RODZAJE_KONTA: tuple[tuple[str, str], ...] = (
    ("bilansowe", "bilansowe"),
    ("wynikowe", "wynikowe"),
    ("pozabilansowe", "pozabilansowe"),
)
_TYPY_SALDA: tuple[tuple[str, str], ...] = (("Wn", "Wn"), ("Ma", "Ma"), ("dwustronne", "dwustronne"))

_NAGLOWKI = (
    "Numer",
    "Nazwa",
    "Zespół",
    "Rodzaj",
    "Saldo",
    "JPK_KR",
    "Obowiązuje od",
    "Zamknięte od",
)

#: Zdanie pustego planu kont — DOSŁOWNIE to samo, które wypisuje
#: `ksiegi konto lista` (`__main__.py`). Dwa różne zdania o tym samym
#: stanie kazałyby właścicielowi zgadywać, czy to ten sam stan.
_PUSTO = "Plan kont jest pusty — zasiej go poleceniem `ksiegi konto zasiej`."

#: Naprawa (weryfikacja bram, re-weryfikacja): to zdanie stało kiedyś
#: w backtickach ze składnią CLI (`ksiegi konto dodaj` itd.) — trzy nazwy
#: poleceń, których właściciel nigdy nie wpisuje w tym oknie. Ekran jest
#: WIDOKIEM, ma prawo powiedzieć, CZEGO nie robi i GDZIE to się robi, ale
#: nie ma prawa uczyć składni narzędzia, którego to okno nie uruchamia.
_ZAKRES = (
    "Konta zakładasz, zamykasz i opisujesz znacznikiem JPK_KR przyciskami nad tabelą. "
    "Wzorcowy plan zasiewa się tylko na pustej księdze. Konto z zapisami nie znika z planu."
)

_SZCZEGOLY_PUSTO = "Wybierz konto w tabeli, aby zobaczyć jego szczegóły."

#: Szerokości kolumn NIEBĘDĄCYCH kolumną `Stretch` (indeks 1, „Nazwa") —
#: jawne, zamiast zostawione domyślnemu rozmiarowi `Interactive` Qt.
#: Naprawa (weryfikacja bram, re-weryfikacja): naprawa dobrała te
#: liczby „na oko”, bez pomiaru na realnej geometrii okna (1180×820, jak
#: `zrzuty_gui_spolka.py`) — skutek: „Nazwa” ~34 px, „Zamknięte od” ucięte
#: krawędzią, poziomy pasek przewijania. Te liczby są zmierzone
#: `QFontMetrics.horizontalAdvance` na realnym tekście każdej kolumny
#: (nagłówek plus padding komórki: `QTableView::item { padding: 0
#: {ODSTEP_M}px }` w `styl.qss` = 12 px z każdej strony). „Rodzaj” i
#: „Saldo” mierzone na TYPOWEJ wartości („bilansowe”/„wynikowe”,
#: „Wn”/„Ma”), nie na najszerszej dopuszczalnej przez `ksiegi/plan_kont.py`
#: (`_RODZAJE`/`_TYPY_SALDA`: „pozabilansowe”, „dwustronne”) — te dwie
#: rzadkie wartości kończą się wielokropkiem (`ElideRight`, domyślny w
#: Qt), tak jak długa „Nazwa”; budżet ośmiu kolumn na realnym viewport nie
#: mieści JEDNOCZEŚNIE czytelnej „Nazwy” i zero-truncation wszędzie, a
#: pełną wartość i tak pokazuje `PanelSzczegolow` po zaznaczeniu wiersza.
#: Test strażniczy `test_gui_szerokosci_tabel_spolka.py` pilnuje tego na
#: realnej geometrii, nie na tych literałach.
_SZEROKOSCI_KOLUMN: dict[int, int] = {
    0: 66,  # Numer
    2: 66,  # Zespół
    3: 90,  # Rodzaj (typowe: "bilansowe"/"wynikowe")
    4: 65,  # Saldo (typowe: "Wn"/"Ma")
    5: 67,  # JPK_KR
    6: 114,  # Obowiązuje od
    7: 105,  # Zamknięte od
}

#: Cel projektowy szerokości kolumny `Stretch` („Nazwa”) na realnej
#: geometrii (1180×820) — NIE jest wymuszane programowo (patrz uwaga przy
#: `setSectionResizeMode` niżej), tylko zmierzone i przypilnowane testem
#: `test_gui_szerokosci_tabel_spolka.py`, żeby przyszła zmiana kolumn
#: technicznych nie „zjadła" z powrotem miejsca kolumnie treści. 100 px
#: pokazuje ok. 13 znaków nazwy konta czytelnie (zmierzone: 105 px) —
#: dłuższe nazwy kończą się wielokropkiem (domyślny `ElideRight` Qt), a
#: pełną nazwę i tak pokazuje `PanelSzczegolow` po zaznaczeniu wiersza.
_MINIMALNA_SZEROKOSC_NAZWY = 100

#: Szerokość MAKSYMALNA panelu szczegółów, nie stretch factor — sam
#: stretch (`QHBoxLayout.addWidget(widget, N)`) w tym układzie nie
#: wystarczał: zmierzony na zrzucie dawał
#: tabelę na ~45% szerokości i pusty `PanelSzczegolow` na ~55%, czyli
#: odwrotnie niż trzeba, mimo stretch 3:2 na
#: korzyść tabeli. `QScrollArea` prawego panelu bierze `sizeHint` od
#: `PanelSzczegolow`/etykiety zastępczej, więc bez twardego górnego
#: limitu wygrywa on, nie stretch. Twardy limit gwarantuje tabeli
#: resztę miejsca NIEZALEŻNIE od tego, co akurat policzy `sizeHint`.
#:
#: Naprawa: 380 px (naprawa) dawało tabeli ~2/3 szerokości W
#: PROPORCJI, ale przy oknie 1180×820 i ośmiu kolumnach księgowych ta
#: 1/3 dla panelu zostawiała tabeli za mało miejsca NA ABSOLUTNĄ liczbę
#: pikseli — stąd poziomy pasek przewijania z re-weryfikacji. Zmierzone
#: (`test_gui_szerokosci_tabel_spolka.py`): przy ośmiu kolumnach
#: technicznych + czytelnej „Nazwie" tabela potrzebuje tyle miejsca, że
#: panelowi zostaje 140 px — węziej niż etykieta+wartość mieszczą się BEZ
#: zawijania, dlatego tytuł karty szczegółów dostał `setWordWrap(True)`
#: (patrz `tytul_szczegolow` niżej) zamiast wymuszać szerszy panel.
#: 140 px oddaje tabeli więcej z tych samych 880 px środka ekranu
#: (nawigacja 252 + marginesy 48 odjęte od okna 1180).
_SZEROKOSC_PANELU_SZCZEGOLOW = 140


_POLA_ZASIEJ = (Pole("obowiazuje_od_tekst", "Obowiązuje od", "RRRR-MM-DD, zwykle pierwszy dzień okresu"),)
_POLA_DODAJ = (
    Pole("numer", "Numer konta", "np. 200.1122003017"),
    Pole("nazwa", "Nazwa konta"),
    Pole("rodzaj", "Rodzaj", wybory=_RODZAJE_KONTA),
    Pole("typ_salda", "Typ salda", wybory=_TYPY_SALDA),
    Pole("obowiazuje_od_tekst", "Obowiązuje od", "RRRR-MM-DD"),
    Pole("znacznik_jpk_kr", "Znacznik JPK_KR", "pusty: konto bez znacznika", opcjonalne=True),
)
_POLA_ZAMKNIJ = (
    Pole(
        "obowiazuje_do_tekst",
        "Ostatni dzień użycia",
        "RRRR-MM-DD, zapisy do tego dnia zostają, po nim konto nie przyjmuje zapisów",
    ),
)
_POLA_ZNACZNIK = (Pole("znacznik", "Znacznik JPK_KR", "wartość ze słownika JPK_KR_PD"),)
_POLA_SPRAWOZDANIE = (
    Pole("jak", "Tak jak konto wzorcowe", "np. 402: konto trafi do tych samych pozycji bilansu albo RZiS"),
)


class EkranPlanKont(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._wiersze: tuple[WierszPlanuKont, ...] = ()
        self._zajety = False

        # Naprawa : `naglowek_ekranu`/`podtytul_ekranu` zamiast
        # `QLabel("<h2>…")` i roli „podpis" — patrz docstring obu funkcji w
        # `gui/powloka.py`. `<h2>` bierze stopień pisma z mnożnika kroju
        # APLIKACJI, nie z `ROZMIAR_TYTUL`, więc przełączenie JDG→spółka
        # (inna czcionka bazowa) zmieniało wielkość samego tytułu.
        self._naglowek = naglowek_ekranu("Plan kont")
        self._podtytul = podtytul_ekranu(_ZAKRES)

        self._tabela = QTableWidget(0, len(_NAGLOWKI))
        self._tabela.setHorizontalHeaderLabels(_NAGLOWKI)
        zastosuj_wyglad_tabeli(self._tabela)
        # Nazwa konta bywa długa („Rozrachunki z odbiorcami i dostawcami”) —
        # jedyna kolumna, która ma prawo zjeść wolne miejsce, reszta trzyma
        # się treści (numer, zespół, saldo i obie daty są krótkie z natury).
        naglowek_tabeli = self._tabela.horizontalHeader()
        naglowek_tabeli.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        # UWAGA (naprawa): `QHeaderView.setMinimumSectionSize` jest
        # GLOBALNE — nadany próg podniósłby też kolumny techniczne poniżej
        # niego (np. „Numer” 66 px), rozjeżdżając całą resztę wyliczenia w
        # `_SZEROKOSCI_KOLUMN` i wracając do poziomego paska przewijania.
        # Podłogę dla samej kolumny `Stretch` daje więc wyłącznie budżet:
        # `_SZEROKOSC_PANELU_SZCZEGOLOW` zmniejszona tak, żeby suma
        # kolumn technicznych + `_MINIMALNA_SZEROKOSC_NAZWY` mieściła się w
        # zmierzonym viewport przy 1180×820 — patrz
        # `test_gui_szerokosci_tabel_spolka.py`.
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

        # Naprawa : świadomie BEZ `rola="glowny"`. Jedynym
        # kandydatem na tym ekranie jest „Odśwież" — akcja pomocnicza
        # (odczyt, nie mutacja), a ten ekran „POKAZUJE, nie zmienia" (patrz
        # `_ZAKRES` wyżej), więc nie ma tu żadnej czynności PIERWSZORZĘDNEJ
        # do wyróżnienia. Precedens: `screens/historia.py` też nie znaczy
        # swoich przycisków pomocniczych („Wyczyść filtry", „Poprzednia",
        # „Następna") rolą `glowny`.
        self._przycisk_odswiez = QPushButton("Odśwież")
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        self._przycisk_zasiej = QPushButton("Zasiej wzorcowy plan…")
        self._przycisk_zasiej.clicked.connect(self._zasiej)
        self._przycisk_dodaj = QPushButton("Dodaj konto…")
        self._przycisk_dodaj.clicked.connect(self._dodaj)
        self._przycisk_zamknij = QPushButton("Zamknij konto…")
        self._przycisk_zamknij.clicked.connect(self._zamknij)
        self._przycisk_znacznik = QPushButton("Znacznik JPK_KR…")
        self._przycisk_znacznik.clicked.connect(self._znacznik)
        self._przycisk_sprawozdanie = QPushButton("Konto w sprawozdaniu…")
        self._przycisk_sprawozdanie.clicked.connect(self._sprawozdanie)

        # Pasek przycisków zawija się do następnej linii: sześć przycisków z napisami nie mieści się obok tabeli
        # w oknie 1180 px, a rozciągnięty QHBoxLayout rozpychałby cały ekran.
        naglowek_karty = RzadZawijany()
        tytul_karty = QLabel("Plan kont")
        tytul_karty.setProperty("rola", "naglowek-karty")
        naglowek_karty.addWidget(tytul_karty)
        for przycisk in (
            self._przycisk_zasiej,
            self._przycisk_dodaj,
            self._przycisk_zamknij,
            self._przycisk_znacznik,
            self._przycisk_sprawozdanie,
        ):
            naglowek_karty.addWidget(przycisk)
        naglowek_karty.addWidget(self._przycisk_odswiez)

        karta_tabeli = Karta()
        karta_tabeli.uklad.addLayout(naglowek_karty)
        karta_tabeli.dodaj(self._stos, 1)
        karta_tabeli.dodaj(self._etykieta_stan)

        self._szczegoly = PanelSzczegolow()
        self._szczegoly_pusto = QLabel(_SZCZEGOLY_PUSTO)
        self._szczegoly_pusto.setProperty("rola", "podpis")
        self._szczegoly_pusto.setWordWrap(True)

        # Naprawa: NIE `Karta("Szczegóły wybranego konta")` — tytuł
        # dostarczany przez `Karta.__init__` nie ma `setWordWrap`, więc przy
        # wąskim panelu (`_SZEROKOSC_PANELU_SZCZEGOLOW`) sam nagłówek
        # wymuszał szerokość karty większą niż panel, a `QScrollArea`
        # (`panel_szczegolow` niżej) odpowiadała WŁASNYM poziomym paskiem
        # przewijania — dokładnie ten sam objaw, który naprawa usuwa z
        # tabeli, tylko przeniesiony na sąsiedni widget. Ten sam wzorzec
        # ręcznego nagłówka co `naglowek_karty`/`tytul_karty` wyżej.
        tytul_szczegolow = QLabel("Szczegóły wybranego konta")
        tytul_szczegolow.setProperty("rola", "naglowek-karty")
        tytul_szczegolow.setWordWrap(True)

        karta_szczegolow = Karta()
        karta_szczegolow.uklad.addWidget(tytul_szczegolow)
        karta_szczegolow.dodaj(self._szczegoly_pusto)
        karta_szczegolow.dodaj(self._szczegoly)
        karta_szczegolow.uklad.addStretch(1)

        # Zapamiętane na `self` (naprawa) — test strażniczy
        # `test_gui_szerokosci_tabel_spolka.py` mierzy jej pasek poziomy tak
        # samo, jak mierzy pasek tabeli.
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

        # Zasłona zajętości MUSI trzymać rodzica żywego (`self`, nie
        # tymczasowy widget) — inaczej Qt wywala „C++ object already
        # deleted" przy pierwszym `resizeEvent` po zebraniu cyklu.
        self._zaslona = NakladkaZajetosci(self)

        self._ustaw_szczegoly(None)
        self._ustaw_stan_przyciskow()

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_PLAN_KONT, self._blad)
        for id_zapisu in _ZAPISY:
            self._watek.router_bledow.zarejestruj(id_zapisu, self._blad_zapisu)

    def odswiez(self) -> None:
        self._przycisk_odswiez.setEnabled(False)
        self._zaslona.pokaz("Wczytywanie planu kont…")
        self._kontekst.wyslij(
            self._watek, _POL_PLAN_KONT, polecenia.pobierz_plan_kont
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Czyszczenie NATYCHMIAST po przełączeniu podmiotu i odblokowanie
        przycisku: zaległa odpowiedź ginie w `przyjmij`, więc bez
        tego przycisk zostałby wyłączony na zawsze."""
        self._wiersze = ()
        self._tabela.setRowCount(0)
        self._etykieta_stan.setText("")
        self._zajety = False
        self._przycisk_odswiez.setEnabled(True)
        self._zaslona.ukryj()
        self._stos.setCurrentWidget(self._tabela)
        self._ustaw_szczegoly(None)
        self._ustaw_stan_przyciskow()

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_PLAN_KONT:
            self._przycisk_odswiez.setEnabled(True)
            self._zaslona.ukryj()
            self._pokaz(wynik)  # type: ignore[arg-type]
        elif id_polecenia in _ZAPISY:
            self._ustaw_zajety(False)
            if id_polecenia == _POL_ZASIEJ:
                komunikat = f"Zasiano {wynik} kont. Znaczniki JPK_KR są puste; przypisuje się je osobno."
            else:
                komunikat = _KOMUNIKATY_ZAPISU[str(id_polecenia)]
            QMessageBox.information(self, "Plan kont", komunikat)
            self.odswiez()

    def _pokaz(self, wiersze: tuple[WierszPlanuKont, ...]) -> None:
        self._wiersze = wiersze
        self._tabela.setRowCount(len(wiersze))
        for numer, wiersz in enumerate(wiersze):
            wartosci = (
                wiersz.numer,
                wiersz.nazwa,
                wiersz.zespol,
                wiersz.rodzaj,
                wiersz.typ_salda,
                wiersz.znacznik_jpk_kr,
                wiersz.obowiazuje_od,
                wiersz.obowiazuje_do,
            )
            for kolumna, wartosc in enumerate(wartosci):
                self._tabela.setItem(numer, kolumna, QTableWidgetItem(wartosc))
        self._ustaw_szczegoly(None)
        if wiersze:
            self._etykieta_stan.setText(f"Kont w planie: {len(wiersze)}.")
            self._stos.setCurrentWidget(self._tabela)
        else:
            self._etykieta_stan.setText(_PUSTO)
            self._pusty_stan.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                naglowek="Plan kont jest pusty",
                opis="Zasiej wzorcowy plan kont albo dodaj konta przyciskami nad tabelą.",
            )
            self._stos.setCurrentWidget(self._pusty_stan)
        self._ustaw_stan_przyciskow()

    def _zaznaczony_konto(self) -> WierszPlanuKont | None:
        numery = sorted({indeks.row() for indeks in self._tabela.selectedIndexes()})
        if not numery or numery[0] >= len(self._wiersze):
            return None
        return self._wiersze[numery[0]]

    def _zaznaczenie_zmienione(self) -> None:
        self._ustaw_szczegoly(self._zaznaczony_konto())
        self._ustaw_stan_przyciskow()

    def _ustaw_szczegoly(self, wiersz: WierszPlanuKont | None) -> None:
        if wiersz is None:
            self._szczegoly.wyczysc()
            self._szczegoly.setVisible(False)
            self._szczegoly_pusto.setVisible(True)
            return
        self._szczegoly_pusto.setVisible(False)
        self._szczegoly.setVisible(True)
        self._szczegoly.ustaw(
            [
                ("Numer", wiersz.numer),
                ("Nazwa", wiersz.nazwa),
                ("Zespół", wiersz.zespol),
                ("Rodzaj", wiersz.rodzaj),
                ("Saldo", wiersz.typ_salda),
                ("JPK_KR", wiersz.znacznik_jpk_kr),
                ("W sprawozdaniu jak", wiersz.sprawozdanie_jak),
                ("Obowiązuje od", wiersz.obowiazuje_od),
                ("Zamknięte od", wiersz.obowiazuje_do or "—"),
            ]
        )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_odswiez.setEnabled(True)
        self._zaslona.ukryj()
        self._etykieta_stan.setText("Nie udało się wczytać planu kont.")
        pokaz_blad_domenowy(self, wyjatek)

    def _blad_zapisu(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    def _ustaw_stan_przyciskow(self) -> None:
        """Przyciski zapisu zależne od stanu planu: zasianie tylko na pustym planie, zamknięcie
        i znacznik tylko przy zaznaczonym koncie. Wynik zależy od danych, nie od kliknięcia."""
        zajety = self._zajety
        zaznaczone = self._zaznaczony_konto() is not None
        self._przycisk_zasiej.setEnabled(not zajety and not self._wiersze)
        self._przycisk_dodaj.setEnabled(not zajety)
        self._przycisk_zamknij.setEnabled(not zajety and zaznaczone)
        self._przycisk_znacznik.setEnabled(not zajety and zaznaczone)
        self._przycisk_sprawozdanie.setEnabled(not zajety and zaznaczone)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._zajety = zajety
        self._przycisk_odswiez.setEnabled(not zajety)
        self._ustaw_stan_przyciskow()
        if zajety:
            self._zaslona.pokaz("Zapisywanie…")
        else:
            self._zaslona.ukryj()

    def _wyslij_zapis(
        self, id_polecenia: str, polecenie: Callable[..., Any], opis: str, **wartosci: str
    ) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, id_polecenia, polecenie, opis=opis, **wartosci)

    def _zasiej(self) -> None:
        dialog = FormularzZapisu("Zasiej wzorcowy plan kont", _POLA_ZASIEJ, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        # Zasianie zakłada wszystkie konta spółki naraz, więc zaakceptowany formularz to potwierdzenie
        # (`zdalne.WYMAGAJA_POTWIERDZENIA`); bez owinięcia okno zdalne odmawia przed połączeniem.
        self._wyslij_zapis(
            _POL_ZASIEJ,
            potwierdzone_w_dialogu(self._watek, polecenia.zasiej_plan_kont),
            "Zasiewanie wzorcowego planu kont.",
            **dialog.wartosci(),
        )

    def _dodaj(self) -> None:
        dialog = FormularzZapisu("Dodaj konto", _POLA_DODAJ, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        wartosci = dialog.wartosci()
        self._wyslij_zapis(
            _POL_DODAJ, polecenia.dodaj_konto, f"Dodanie konta {wartosci['numer']}.", **wartosci
        )

    def _zamknij(self) -> None:
        konto = self._zaznaczony_konto()
        if konto is None:
            return
        dialog = FormularzZapisu(f"Zamknij konto {konto.numer}", _POLA_ZAMKNIJ, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._wyslij_zapis(
            _POL_ZAMKNIJ,
            polecenia.zamknij_konto,
            f"Zamknięcie konta {konto.numer}.",
            numer=konto.numer,
            **dialog.wartosci(),
        )

    def _sprawozdanie(self) -> None:
        konto = self._zaznaczony_konto()
        if konto is None:
            return
        dialog = FormularzZapisu(f"Konto {konto.numer} w sprawozdaniu", _POLA_SPRAWOZDANIE, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._wyslij_zapis(
            _POL_SPRAWOZDANIE,
            polecenia.ustaw_konto_sprawozdania,
            f"Konto {konto.numer} w sprawozdaniu.",
            numer=konto.numer,
            **dialog.wartosci(),
        )

    def _znacznik(self) -> None:
        konto = self._zaznaczony_konto()
        if konto is None:
            return
        dialog = FormularzZapisu(f"Znacznik JPK_KR konta {konto.numer}", _POLA_ZNACZNIK, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._wyslij_zapis(
            _POL_ZNACZNIK,
            polecenia.ustaw_znacznik_jpk_kr,
            f"Znacznik JPK_KR konta {konto.numer}.",
            numer=konto.numer,
            **dialog.wartosci(),
        )
