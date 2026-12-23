"""Powłoka okna: nagłówek z wyborem podmiotu, JEDEN komponent statusu
synchronizacji, menu pod awatarem i pasek stanu na dole okna.

## Po co to powstaje TERAZ, przy jednym podmiocie

Plan stawia sprawę wprost: „koszt dziś to godziny, po zbudowaniu to
dziesięć ekranów do przerobienia". Firma ma dziś jeden NIP i lista
podmiotów ma dokładnie jedną pozycję — komponent jest więc na pierwszy
rzut oka zbędny. Nie jest: gdy podmiot będzie drugi, KAŻDY ekran, który
pokazuje dane, musi wiedzieć, czyje one są, i musi umieć się wyczyścić
przy przełączeniu. Dopisanie tego do dziesięciu gotowych ekranów jest
dziesięcioma zmianami; wpięcie ich w istniejący nagłówek jest jedną.

To samo dotyczy statusu synchronizacji. Dziś każdy ekran melduje o
swojej pracy po swojemu — przez `statusBar.showMessage` z własnym
zdaniem i własnym czasem znikania — a plan wymaga JEDNEGO komponentu
zamiast wielu wariantów. `StatusSynchronizacji` jest tym jednym: ma
cztery stany, jeden kolor na stan (z tokenów `gui.styl`, nie z lokalnych
hexów) i jedną politykę wygasania.

## Dlaczego `WA_StyledBackground`

Arkusz (`styl.qss`) maluje tło nagłówka regułą `QWidget[rola="naglowek"]`.
Qt honoruje `background-color` na PODKLASIE `QWidget`, która nie
przesłania `paintEvent`, wyłącznie gdy widżet ma ustawiony atrybut
`WA_StyledBackground` — bez niego reguła jest cicho ignorowana i
nagłówek zlewa się z resztą okna. Cicho, czyli bez żadnego błędu: to
jest dokładnie ten rodzaj usterki, którą łapie dopiero `zrzuty_gui.py`.

## Dlaczego `unpolish`/`polish` przy zmianie stanu

Reguły stanu statusu są selektorami po WŁAŚCIWOŚCI (`[stan="pracuje"]`).
Qt liczy, które reguły pasują do widżetu, RAZ — przy nadaniu stylu. Samo
`setProperty("stan", ...)` zmienia właściwość, ale nie każe Qt przeliczyć
selektorów, więc kolor nie drgnie. Wymuszenie przeliczenia to
`style.unpolish(w)` + `style.polish(w)` i bez tej pary komponent
zmieniałby tekst, a nie kolor — czyli kłamałby stanem.

## Czego w powłoce NIE MA i dlaczego

Powłoka ma przełącznik podmiotu, komponent statusu synchronizacji, menu
pod awatarem i podmenu boczne (`WyborPodmiotu`, `StatusSynchronizacji`,
`MenuUzytkownika`, `NawigacjaBoczna` z grupami). **Panelu powiadomień**
(dzwonek z licznikiem) świadomie nie ma:

- licznik nieprzeczytanych zdarzeń wymagałby kolejki zdarzeń, a
  program nie ma niczego, co by ją zapisywało: nie ma tabeli
  powiadomień, nie ma znacznika „przeczytane", nie ma nadawcy;
- sprawy wymagające decyzji zbiera **Skrzynka pracy**, osobny ekran z
  własną warstwą `uslugi.skrzynka`;
- dzwonek z licznikiem policzonym „na oko" z danych Pulpitu byłby
  liczbą, której nikt nie umie wytłumaczyć — a te same pozycje pokazuje
  uczciwie kolumna „Wymaga uwagi" na Pulpicie.

Dlatego dzwonka nie ma w ogóle. Pusty dzwonek albo dzwonek z zerem
byłby obietnicą mechanizmu, którego nie ma — a to jest dokładnie ta sama
usterka, którą `okno_glowne.py` opisuje przy pozycjach nawigacji
prowadzących donikąd.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial

from PySide6.QtCore import QEvent, QModelIndex, QObject, QPersistentModelIndex, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics, QHelpEvent, QPaintEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionComboBox,
    QStyleOptionViewItem,
    QStylePainter,
    QTableView,
    QToolButton,
    QToolTip,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.gui import ikony, styl, zasoby
from eliczydlo.gui.stan_aplikacji import dolna_granica_roku
from eliczydlo.gui.stan_kopii import StanKopii, napis_pigulki
from eliczydlo.podatki.momenty import czas_w_polsce

#: Cztery stany `StatusSynchronizacji`. Nazwy są jednocześnie wartościami
#: właściwości `stan` w arkuszu (`QLabel[rola="status"][stan="..."]`), więc
#: zmiana którejkolwiek z nich wymaga zmiany w `styl.qss` — pilnuje tego
#: test `test_gui_powloka.py`.
STAN_BEZCZYNNY = "bezczynny"
STAN_PRACUJE = "pracuje"
STAN_GOTOWE = "gotowe"
STAN_BLAD = "blad"

STANY = (STAN_BEZCZYNNY, STAN_PRACUJE, STAN_GOTOWE, STAN_BLAD)

#: Ile milisekund zostaje na ekranie komunikat o UDANYM zakończeniu, zanim
#: status wróci do bezczynnego. Ta sama wartość, którą dotąd podawał każdy
#: ekran z osobna w `statusBar.showMessage(tekst, 3000)` — przeniesiona
#: tutaj, żeby była jedna, a nie dziewięć. Błąd NIE wygasa sam: komunikat
#: o niepowodzeniu ma zostać, dopóki nie zdarzy się coś nowego.
WYGASNIECIE_GOTOWE_MS = 3000

#: Napis stanu BEZCZYNNEGO. Wcześniej stan bezczynny był PUSTY, a
#: uzasadnienie brzmiało „bezczynność nie jest zdarzeniem, więc nie ma o
#: czym meldować". Obecna wersja to odwraca i ma rację, bo pyta o
#: co innego: podmiot, rok, środowisko i status synchronizacji mają być
#: STALE widoczne, a status ma cztery stany — łącznie z bezczynnym,
#: podpisanym „Gotowy do pracy".
#:
#: Różnica jest realna, nie kosmetyczna. Pusty status znaczy dwie rzeczy
#: naraz — „nic się nie dzieje" i „ten element nie działa" — i użytkownik
#: nie ma jak ich odróżnić. Napis rozstrzyga to na korzyść pierwszej.
STATUS_BEZCZYNNY = "Gotowy do pracy"

#: Drugie zdanie zasłony zajętości (`NakladkaZajetosci`) — to samo na
#: każdym ekranie, bo mówi o mechanizmie, nie o operacji. Jest tu stałą, a
#: nie argumentem, dokładnie z tego powodu: dwadzieścia ekranów napisałoby
#: dwadzieścia wariantów tego zapewnienia, a to jest zapewnienie o
#: operacjach zapisu i wysyłki, więc zdanie nie może orzekać o stanie
#: danych: wątek roboczy mógł już zatwierdzić zapis, a program tego nie wie.
ZASLONA_UWAGA = "Kontrolki są chwilowo zablokowane. Poczekaj na wynik."

#: `Konfiguracja.forma_prawna` -> napis dla człowieka. Klucze są dokładnie
#: wartościami `core.config.FORMY_PRAWNE`; wartości są tym, co program ma
#: pokazać w pasku górnym. Osobny słownik, a nie `str.upper`, bo „jdg"
#: to skrót pisany wersalikami, a „sp_zoo" — nazwa pisana małymi literami
#: z kropkami, i żadna reguła mechaniczna nie zamieni jednego w drugie.
ETYKIETY_FORM_PRAWNYCH: dict[str, str] = {
    "jdg": "JDG",
    # Skrót, nie rozwinięcie — „sp. z o.o." jest formą, w której ta spółka
    # zapisuje się we własnej nazwie rejestrowej, więc w plakietce czyta
    # się naturalniej niż „spółka z o.o.", a mieści się w 35 px mniej.
    # W pasku, z którego ucinany był NIP, to nie jest różnica bez skutku.
    "sp_zoo": "sp. z o.o.",
    "sp_cywilna": "sp. cywilna",
}


#: Stany kroku procesu i wiersza zobowiązania.
#: Wartości są jednocześnie wartościami właściwości Qt `stan` w arkuszu,
#: dokładnie tak jak `STANY` wyżej — i tak samo pilnuje ich zgodności ze
#: `styl.qss` test w `test_gui_powloka.py`.
STAN_ZAKONCZONO = "zakonczono"
STAN_WYMAGA_UWAGI = "wymaga-uwagi"
STAN_OCZEKUJE = "oczekuje"
STAN_ZABLOKOWANE = "zablokowane"
#: Piąty stan: „jeszcze nie wiadomo". Program nie zna stanu kroku, dopóki
#: wątek roboczy nie wróci z danymi, a po błędzie odczytu nie zna jej w
#: ogóle. Bez tego stanu „jeszcze nie wiadomo" musiałoby być malowane
#: jako „Oczekuje" — czyli ekran twierdziłby, że sprawdził i nic nie
#: zastał, w chwili gdy niczego nie sprawdził. To jest dokładnie ta
#: pomyłka, przed którą broni się `screens/pulpit.py` (rozróżnienie
#: „Brak …" od „NIE WIADOMO", stan 3 i stan 5 ekranu).
STAN_NIEZNANY = "nieznany"
#: Szósty stan, dołożony razem ze wspólnymi komponentami.
#: „Informacja" nie jest ani powodzeniem, ani ostrzeżeniem, ani brakiem
#: wiedzy — jest zdaniem, które program mówi z własnej inicjatywy, żeby
#: wytłumaczyć, co widać: plakietka „Pierwsze uruchomienie" nad pustym
#: stanem albo banner wyjaśniający, skąd biorą się
#: dane. Bez tego stanu takie zdanie musiałoby wziąć `STAN_OCZEKUJE`
#: (neutralny) i przestałoby się odróżniać od statusu pozycji, albo
#: `STAN_WYMAGA_UWAGI` (bursztyn) i zaczęłoby wyglądać jak problem, gdy
#: żadnego problemu nie ma. Kolor akcentu jest tu właściwy, bo w tym
#: programie kobalt nie znaczy „dobrze" ani „źle" — znaczy „to mówi
#: program".
STAN_INFORMACJA = "informacja"

STANY_KROKU = (
    STAN_ZAKONCZONO,
    STAN_WYMAGA_UWAGI,
    STAN_OCZEKUJE,
    STAN_ZABLOKOWANE,
    STAN_NIEZNANY,
    STAN_INFORMACJA,
)

#: stan -> (nazwa ikony w `gui.ikony`, token koloru w `gui.styl`, napis).
#: Trzymane RAZEM, bo to trzy twarze jednej decyzji: krok zakończony ma
#: być zielony, mieć ptaszka i mówić „Zakończono". Rozbicie tego na trzy
#: słowniki w trzech miejscach jest gwarancją, że kiedyś rozjedzie się
#: kolor z napisem.
WYGLAD_KROKU: dict[str, tuple[str, str, str]] = {
    STAN_ZAKONCZONO: ("sukces", styl.SUKCES, "Zakończono"),
    STAN_WYMAGA_UWAGI: ("ostrzezenie", styl.OSTRZEZENIE, "Wymaga uwagi"),
    STAN_OCZEKUJE: ("oczekuje", styl.TEKST_DRUGORZEDNY, "Oczekuje"),
    STAN_ZABLOKOWANE: ("zablokowane", styl.BLAD, "Zablokowane"),
    STAN_NIEZNANY: ("info", styl.TEKST_DRUGORZEDNY, "NIE WIADOMO"),
    STAN_INFORMACJA: ("info", styl.AKCENT_MOCNY, "Informacja"),
}


def _przemaluj(widget: QWidget) -> None:
    """Każe Qt przeliczyć selektory po właściwościach dla tego widżetu —
    patrz docstring modułu, sekcja o `unpolish`/`polish`."""
    styl_widgetu = widget.style()
    styl_widgetu.unpolish(widget)
    styl_widgetu.polish(widget)


def _para(ikona: QWidget, kontrolka: QWidget) -> QHBoxLayout:
    """Ikona przyklejona do swojej kontrolki — jeden element paska, nie
    dwa. Odstęp wewnątrz pary jest `ODSTEP_XS`, a nie odstęp paska: te
    dwa widżety opisują JEDNĄ rzecz, więc nie mają prawa stać w tym samym
    rytmie, co granice między różnymi rzeczami."""
    para = QHBoxLayout()
    para.setContentsMargins(0, 0, 0, 0)
    para.setSpacing(styl.ODSTEP_XS)
    para.addWidget(ikona)
    para.addWidget(kontrolka)
    return para


def separator(poziomy: bool = True) -> QFrame:
    """Kreska 1 px w kolorze `OBRAMOWANIE` — jedyny sposób, w jaki ten
    interfejs dzieli powierzchnie.

    Powód jest ZMIERZONY, nie estetyczny: na `01-pulpit.png` płótno,
    karta, pasek boczny, pasek górny i stopka mają wypełnienia różniące
    się o 5/255 na kanał, a to, co je realnie rozdziela, to jednopikselowa
    krawędź (patrz komentarz przy skali struktury w `styl.py`)."""
    linia = QFrame()
    linia.setFrameShape(QFrame.Shape.HLine if poziomy else QFrame.Shape.VLine)
    linia.setFrameShadow(QFrame.Shadow.Plain)
    linia.setProperty("rola", "separator")
    if poziomy:
        linia.setFixedHeight(1)
    else:
        linia.setFixedWidth(1)
    return linia


def naglowek_ekranu(tekst: str = "", parent: QWidget | None = None) -> QLabel:
    """Tytuł ekranu — JEDEN krój z arkusza zamiast `<h2>` w 32 plikach.

    Wcześniej każdy ekran budował swój tytuł tak:

        self._naglowek = QLabel("<h2>Centrum systemu — Backup</h2>")

    czyli przez tekst bogaty. `<h2>` bierze stopień pisma z reguł Qt dla
    HTML — mnożnik domyślnego kroju aplikacji — a nie z `ROZMIAR_TYTUL`.
    Tytuły ekranów były więc jedynym napisem w programie, którego wielkość
    NIE przychodziła z tokenów: zmiana `ROZMIAR_TYTUL` w `styl.py` nie
    ruszała ich ani o piksel, a zmiana kroju systemu ruszała wszystkie
    naraz. Do tego `<h2>` dokłada własne marginesy akapitu, przez co
    tytuł stał w innym rytmie niż reszta ekranu.

    Ta funkcja daje zwykłą etykietę z rolą `tytul-ekranu`, więc stopień,
    grubość i kolor biorą się z `styl.qss`. Ekrany, które tytuł ZMIENIAJĄ
    w biegu (`Księga — rok 2026`), wołają na niej zwyczajne `setText` z
    czystym napisem — bez znaczników.

    Wołający podaje sam tekst, nigdy znaczniki: napis z `<` w treści
    (nazwa kontrahenta!) zostałby przy tekście bogatym wzięty za tag.
    """
    etykieta = QLabel(tekst, parent)
    etykieta.setProperty("rola", "tytul-ekranu")
    # Tekst ZWYKŁY, jawnie. `QLabel` domyślnie zgaduje po zawartości
    # (`Qt.AutoText`), więc tytuł, w którym akurat trafi się `<`, przestałby
    # być tytułem i stał się nieudanym HTML-em.
    etykieta.setTextFormat(Qt.TextFormat.PlainText)
    return etykieta


def podtytul_ekranu(tekst: str = "", parent: QWidget | None = None) -> QLabel:
    """Zdanie pod tytułem ekranu — co ten ekran obejmuje.

    Para do `naglowek_ekranu` i z tych samych powodów: rola zamiast
    znaczników, tekst zwykły zamiast zgadywania formatu. Pod tytułem
    (`ROZMIAR_TYTUL`) stoi szara linia w stopniu bazowym; etykieta BEZ
    ROLI wyglądałaby tak, jak akurat odziedziczyła.

    Podtytuł jest OPCJONALNY i domyślnie GO NIE MA. Ekran, który nie ma
    nic do dodania ponad tytuł, nie ma obowiązku wymyślać zdania: puste
    zdanie niczego nie wyjaśnia, a zabiera pionowy budżet, którego przy
    oknie 820 px brakuje.

    Obecnie **żaden ekran nie ustawia tej roli**. Funkcja
    stoi tu jako narzędzie dla ekranu, któremu sam tytuł nie wystarcza — i
    dopiero wtedy ma sens jej użycie. Ten docstring celowo NIE podaje
    przykładowego zdania dla konkretnego ekranu: przykład mógłby zostać
    wzięty za wskazanie, który ekran ma
    podtytuł dostać. Przykład w dokumentacji narzędzia nie jest
    zamówieniem na treść.
    """
    etykieta = QLabel(tekst, parent)
    etykieta.setProperty("rola", "podtytul-ekranu")
    etykieta.setTextFormat(Qt.TextFormat.PlainText)
    # Zawijany, w odróżnieniu od tytułu: tytuł jest nazwą i ma się
    # zmieścić w jednej linii, podtytuł jest zdaniem i wolno mu spłynąć
    # do drugiej, zamiast wypychać okno wszerz.
    etykieta.setWordWrap(True)
    return etykieta


class Karta(QWidget):
    """Biały prostokąt z obramowaniem i zaokrąglonym rogiem — podstawowa
    jednostka układu ekranów.

    Ta klasa istnieje po to, żeby dwadzieścia ekranów, które przyjdą po
    Pulpicie, nie wynalazły dwudziestu wariantów tego samego pudełka.
    Sama nie maluje niczego: całe malowanie robi reguła
    `QWidget[rola="karta"]` w arkuszu, a klasa dostarcza wyłącznie
    `WA_StyledBackground` (bez którego reguła jest po cichu ignorowana —
    patrz docstring modułu) i układ pionowy z marginesem ze skali."""

    def __init__(self, tytul: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("rola", "karta")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        # Margines RÓWNY z każdej strony (16 px), bez rozróżnienia osi.
        self.uklad = QVBoxLayout(self)
        self.uklad.setContentsMargins(
            styl.ODSTEP_L, styl.ODSTEP_L, styl.ODSTEP_L, styl.ODSTEP_L
        )
        self.uklad.setSpacing(styl.ODSTEP_M)

        self.tytul: QLabel | None = None
        if tytul:
            self.tytul = QLabel(tytul)
            self.tytul.setProperty("rola", "naglowek-karty")
            self.uklad.addWidget(self.tytul)

    def dodaj(self, widget: QWidget, rozciagliwosc: int = 0) -> None:
        self.uklad.addWidget(widget, rozciagliwosc)


#: Napis liczby, której program jeszcze NIE ZNA.
#:
#: Nie „0" i nie pusty napis. Zero jest twierdzeniem — „sprawdzono, nie ma
#: ani jednego" — a przed pierwszym odczytem program nie ma prawa go
#: postawić; pusty napis z kolei wygląda jak usterka rysowania. To ta sama
#: reguła, co `WYGLAD_KROKU` dla stanu nieznanego.
NAPIS_NIEZNANY = "NIE WIADOMO"


class KafelekLiczby(Karta):
    """Kafelek KPI: ikona, etykieta, wielka liczba.

    Przeniesione z `screens.kontrahenci._KafelekLiczby`
    — bez zmiany zachowania. Klasa była prywatna w
    ekranie kontrahentów, a kartoteki potrzebują jej u siebie; skopiowanie
    jej do drugiego ekranu dałoby dwa kafelki, które rozjeżdżają się przy
    pierwszej zmianie rytmu. Wariant `screens.pulpit.KafelekPodsumowania`
    zostaje osobno, bo ma pasek postępu, którego ten kafelek nie ma.

    Liczba nieznana (przed pierwszym `odswiez`) pisze się jako
    `NAPIS_NIEZNANY` — uzasadnienie przy tej stałej.
    """

    def __init__(
        self,
        etykieta: str,
        nazwa_ikony: str,
        kolor_ikony: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent=parent)
        self.uklad.setContentsMargins(
            styl.ODSTEP_L, styl.ODSTEP_M, styl.ODSTEP_L, styl.ODSTEP_M
        )
        self.uklad.setSpacing(styl.ODSTEP_XS)

        ikona = QLabel()
        ikona.setPixmap(
            ikony.piktogram(nazwa_ikony, kolor_ikony, styl.ROZMIAR_IKONY_KAFLA)
        )
        nazwa = QLabel(etykieta)
        nazwa.setProperty("rola", "etykieta-kafelka")
        nazwa.setWordWrap(True)
        gora = QHBoxLayout()
        gora.setSpacing(styl.ODSTEP_S)
        gora.addWidget(ikona)
        gora.addWidget(nazwa, 1)

        self._wartosc = QLabel()
        self._wartosc.setProperty("rola", "kwota")

        self.uklad.addLayout(gora)
        self.uklad.addWidget(self._wartosc)
        self.ustaw_nieznana()

    def tekst(self) -> str:
        """Co kafelek POKAZUJE — dla testów i dla `zrzuty_gui.py`."""
        return self._wartosc.text()

    def ustaw(self, wartosc: str) -> None:
        self._wartosc.setProperty("stan", "znany")
        self._wartosc.setText(wartosc)
        _przemaluj(self._wartosc)

    def ustaw_nieznana(self) -> None:
        self._wartosc.setProperty("stan", STAN_NIEZNANY)
        self._wartosc.setText(NAPIS_NIEZNANY)
        _przemaluj(self._wartosc)


class ListaKarty(QListWidget):
    """Lista, która zajmuje dokładnie tyle wysokości, ile mają jej wiersze.

    ## Po co, skoro `QListWidget` już istnieje

    Zwykły `QListWidget` deklarowany w układzie pionowym podaje wysokość
    WIDOKU, nie zawartości: lista z jedną pozycją dostaje tyle miejsca,
    ile jej zostawi układ, i rozpycha się w karcie na kilkaset pikseli
    pustego pola. W układzie z kart, gdzie wysokość karty ma wynikać z
    treści, jest to nie do przyjęcia — a takich list jest na samym
    Pulpicie cztery i będzie ich więcej na kolejnych ekranach.

    ## Dlaczego `sizeHint`, a nie `setFixedHeight` z zewnątrz

    Pierwsze podejście liczyło wysokości z zewnątrz i wpisywało je przez
    `setFixedHeight` — raz w `__init__`, potem po każdym wczytaniu
    danych, w końcu przy każdej zmianie rozmiaru ekranu. Nie zbiegało
    się: wysokość wiersza z ZAWIJANYM tekstem zależy od szerokości listy,
    szerokość jest znana dopiero po ułożeniu okna, a ułożenie zależy od
    wysokości. Na zrzucie widać było listę z paskiem przewijania i
    uciętym trzecim terminem, stojącą w karcie, w której było wolne
    miejsce.

    Poprawka mierzy właściwą rzecz zamiast zgadywać moment: widżet sam
    ODPOWIADA na pytanie o swój rozmiar (`sizeHint`) i sam melduje, że
    odpowiedź się zmieniła (`updateGeometry` po zmianie szerokości i po
    każdej zmianie liczby wierszy). Pętlę zbieżności prowadzi wtedy Qt,
    które jest w tym dobre, a nie ten kod, który nie był."""

    def __init__(
        self,
        maksymalna_wysokosc: int = 360,
        parent: QWidget | None = None,
    ) -> None:
        """`maksymalna_wysokosc` — próg, powyżej którego lista przestaje
        rosnąć i dostaje własny pasek przewijania, żeby jedna długa
        sekcja nie zepchnęła reszty ekranu poza widok."""
        super().__init__(parent)
        self._maksymalna_wysokosc = maksymalna_wysokosc
        self.setProperty("rola", "lista-karty")
        # Zawijanie i brak poziomego paska: wiersz terminu potrafi mieć
        # 90 znaków, a ucinane jest wtedy zastrzeżenie na końcu zdania,
        # czyli ta jego część, dla której zdanie w ogóle tak brzmi.
        self.setWordWrap(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        model = self.model()
        model.rowsInserted.connect(self._tresc_sie_zmienila)
        model.rowsRemoved.connect(self._tresc_sie_zmienila)
        model.modelReset.connect(self._tresc_sie_zmienila)

    def _tresc_sie_zmienila(self, *_: object) -> None:
        self.updateGeometry()

    def _wysokosc_zawartosci(self) -> int:
        """Wysokość wszystkich wierszy po ZAWINIĘCIU tekstu.

        Liczona `QFontMetrics.boundingRect` na realnej szerokości
        widoku, a nie przez `sizeHintForRow`. Powód jest zmierzony:
        `sizeHintForRow` pyta delegata o rozmiar podając mu prostokąt bez
        ustalonej szerokości, więc dla listy z `setWordWrap(True)`
        oddaje wysokość JEDNEGO wiersza tekstu również tam, gdzie tekst
        zawinie się na trzy. Zrzut z tą wersją pokazywał listę terminów
        uciętą w połowie trzeciej pozycji, z paskiem przewijania, w
        karcie mającej pod spodem 100 px wolnego miejsca.

        Odstępy wewnętrzne wiersza (`{ODSTEP_S}` w pionie, `{ODSTEP_XS}`
        w poziomie, kreska 1 px pod wierszem) muszą być tu zgodne z
        regułą `QListWidget[rola="lista-karty"]::item` w arkuszu — to
        jedyne miejsce w tym module, które o arkuszu cokolwiek zakłada,
        i dlatego stoi tu ta uwaga."""
        szerokosc = self.viewport().width() - 2 * styl.ODSTEP_XS
        metryka = QFontMetrics(self.font())
        wysokosc = 2 * self.frameWidth()
        for numer in range(self.count()):
            element = self.item(numer)
            if element is None:
                continue
            if szerokosc <= 0:
                # Przed pierwszym ułożeniem okna szerokość nie jest
                # jeszcze znana. Wysokość jednego wiersza jest wtedy
                # najlepszym dostępnym przybliżeniem; `resizeEvent`
                # poprawi ją, gdy tylko szerokość się ustali.
                tekst_wysokosc = metryka.height()
            else:
                tekst_wysokosc = metryka.boundingRect(
                    QRect(0, 0, szerokosc, 0),
                    int(Qt.TextFlag.TextWordWrap),
                    element.text(),
                ).height()
            wysokosc += tekst_wysokosc + 2 * styl.ODSTEP_S + 1
        return min(max(wysokosc, styl.ODSTEP_XL), self._maksymalna_wysokosc)

    def sizeHint(self) -> QSize:
        return QSize(super().sizeHint().width(), self._wysokosc_zawartosci())

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self._wysokosc_zawartosci())

    def resizeEvent(self, event) -> None:  # noqa: N802 (nazwa z Qt)
        super().resizeEvent(event)
        # Zmiana SZEROKOŚCI zmienia liczbę linii każdego zawijanego
        # wiersza, więc zmienia potrzebną WYSOKOŚĆ — Qt musi zapytać o
        # `sizeHint` ponownie.
        if event.oldSize().width() != event.size().width():
            self.updateGeometry()


class PigulkaStanu(QWidget):
    """Ikona + napis na zaokrąglonym, barwionym tle — „KSeF TEST",
    „Zakończono", „Nieopłacone" i cała reszta plakietek stanu.

    Kolor bierze arkusz z właściwości `stan`; ten moduł podaje wyłącznie
    NAZWĘ stanu i nazwę ikony. Ikona jest bitmapą, więc jej koloru arkusz
    zmienić nie może — dlatego `ustaw` przemalowuje ją jawnie, biorąc
    token z `WYGLAD_KROKU`, i to jest jedyne miejsce, w którym kolor
    ikony i kolor tekstu mogłyby się rozjechać."""

    def __init__(
        self,
        stan: str = STAN_OCZEKUJE,
        tekst: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("rola", "pigulka")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        self._ikona = QLabel()
        self._tekst = QLabel()
        self._tekst.setProperty("rola", "pigulka-tekst")

        uklad = QHBoxLayout(self)
        uklad.setContentsMargins(
            styl.ODSTEP_S, styl.ODSTEP_XS, styl.ODSTEP_S, styl.ODSTEP_XS
        )
        uklad.setSpacing(styl.ODSTEP_XS)
        uklad.addWidget(self._ikona)
        uklad.addWidget(self._tekst)

        self._stan = STAN_OCZEKUJE
        self.ustaw(stan, tekst)

    def stan(self) -> str:
        return self._stan

    def tekst(self) -> str:
        return self._tekst.text()

    def ustaw(self, stan: str, tekst: str = "", nazwa_ikony: str | None = "") -> None:
        """`nazwa_ikony`: `""` bierze ikonę domyślną dla stanu, nazwa
        bierze wskazaną, a `None` znaczy BEZ IKONY.

        Trzeci wariant dołożony dla plakietki formy prawnej w
        pasku górnym i jest to decyzja o MIEJSCU, nie o poprawności:
        ikona („kartoteki") nie kłamała, tylko kosztowała 22 px w
        najciaśniejszym pasku programu — tym samym, z którego ucinany był
        NIP. Sama plakietka stoi tuż obok listy podmiotów, która nazywa
        podmiot wprost, więc piktogram nie był tam jedynym nośnikiem
        żadnej informacji. Na ekranach, gdzie miejsca nie brakuje,
        plakietki zachowują ikony — domyślne zachowanie bez zmian."""
        assert stan in STANY_KROKU, f"nieznany stan pigułki: {stan!r}"
        domyslna_ikona, kolor, domyslny_napis = WYGLAD_KROKU[stan]
        self._stan = stan
        self.setProperty("stan", stan)
        self._tekst.setProperty("stan", stan)
        self._tekst.setText(tekst or domyslny_napis)
        self._ikona.setVisible(nazwa_ikony is not None)
        if nazwa_ikony is not None:
            self._ikona.setPixmap(
                ikony.piktogram(
                    nazwa_ikony or domyslna_ikona, kolor, styl.ROZMIAR_IKONY_MALEJ
                )
            )
        _przemaluj(self)
        _przemaluj(self._tekst)


class EtykietaElidowana(QLabel):
    """Napis, który SKRACA się wielokropkiem zamiast rozpychać okno.

    ## Po co, skoro `QLabel` sam ucina tekst

    Nie ucina — `QLabel` z długim napisem podaje w `minimumSizeHint`
    szerokość CAŁEGO tekstu i tym samym dyktuje minimalną szerokość
    okna. Zmierzone: nazwa firmy „kowalski.example Jan Kowalski" przy
    `ROZMIAR_MARKI` wnosiła do paska górnego **341 px** minimum, a cały
    pasek wymuszał okno szerokie na 1501 px przy twardym celu 1180.
    Ucinanie, które widać na zrzutach, robi dopiero układ — obcinając
    napis w połowie znaku, bez wielokropka i bez wyboru, co poświęcić.

    Ta klasa odwraca zależność: minimum jest STAŁE
    (`minimalna_szerokosc`), a treść dopasowuje się do miejsca, które
    faktycznie dostała.

    ## Informacja się nie gubi

    Pełny napis zostaje w `toolTip` i w `accessibleName`, a `pelny_tekst`
    oddaje go programowo. Skrócenie dotyczy WYŁĄCZNIE pikseli — czytnik
    ekranu i podpowiedź pod kursorem dalej podają całość. To jest
    warunek, pod którym wolno tu skracać cokolwiek: zasada interfejsu
    wymaga, żeby podmiot, rok, środowisko i
    status były widoczne stale, więc skracamy nazwę WŁASNEJ firmy —
    powtórzoną zresztą w tytule okna i na liście podmiotów obok — a nie
    którykolwiek z tych czterech.
    """

    def __init__(
        self,
        tekst: str = "",
        minimalna_szerokosc: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._pelny = ""
        self._minimalna_szerokosc = minimalna_szerokosc
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.ustaw_tekst(tekst)

    def pelny_tekst(self) -> str:
        return self._pelny

    def ustaw_tekst(self, tekst: str) -> None:
        self._pelny = tekst
        self.setToolTip(tekst)
        self.setAccessibleName(tekst)
        self._przelicz()

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (nazwa z Qt)
        podstawa = super().minimumSizeHint()
        return QSize(self._minimalna_szerokosc, podstawa.height())

    def sizeHint(self) -> QSize:  # noqa: N802 (nazwa z Qt)
        """Rozmiar POŻĄDANY to wciąż pełny napis — inaczej etykieta nigdy
        nie dostałaby miejsca na całość nawet w szerokim oknie. Skracanie
        jest awaryjne, nie domyślne."""
        metryka = QFontMetrics(self.font())
        return QSize(
            metryka.horizontalAdvance(self._pelny),
            super().sizeHint().height(),
        )

    def resizeEvent(self, event) -> None:  # noqa: N802 (nazwa z Qt)
        super().resizeEvent(event)
        self._przelicz()

    def _przelicz(self) -> None:
        dostepne = self.contentsRect().width()
        if dostepne <= 0:
            # Przed pierwszym ułożeniem okna szerokość nie jest znana;
            # pełny napis jest wtedy właściwym przybliżeniem, a
            # `resizeEvent` poprawi go, gdy tylko miejsce się ustali.
            super().setText(self._pelny)
            return
        metryka = QFontMetrics(self.font())
        super().setText(
            metryka.elidedText(self._pelny, Qt.TextElideMode.ElideRight, dostepne)
        )

    def setText(self, tekst: str) -> None:  # noqa: N802 (nazwa z Qt)
        """Przekierowane na `ustaw_tekst`, żeby wołający, który nie wie o
        tej klasie, nie ustawił napisu z pominięciem skracania — a przy
        okazji nie zgubił podpowiedzi z pełną treścią."""
        self.ustaw_tekst(tekst)


class ListaElidowana(QComboBox):
    """`QComboBox`, który SKRACA pozycję wielokropkiem zamiast ją obcinać.

    ## Po co, skoro pozycja i tak ma minimum

    Qt nie skraca treści listy rozwijanej — przy zbyt wąskiej kontrolce
    po prostu ją PRZYCINA na krawędzi, bez żadnego znaku, że coś zostało
    ucięte. Zmierzone przy oknie 1180 px: pozycja „NIP 1122003017 —
    kowalski.example Jan Kowalski" kończyła się w połowie słowa,
    równo z ramką.

    Różnica między przycięciem a wielokropkiem nie jest kosmetyczna. Ucięty
    napis bez wielokropka czyta się jak PEŁNA treść — użytkownik nie ma
    skąd wiedzieć, że nazwa firmy leci dalej. Wielokropek jest jedynym
    znakiem, jaki program daje, mówiącym „to nie wszystko".

    ## Dlaczego przez `paintEvent`, a nie przez zmianę pozycji

    Napis pozycji ma format „NIP … — nazwa" i pilnuje go
    `test_gui_przelacznik_podmiotu`; `entity_id` jedzie stąd do koperty
    Skracanie przez `setItemText` zmieniłoby DANE, żeby poprawić
    WYGLĄD — a rozwinięta lista i tak ma miejsce na pełną pozycję i
    powinna ją pokazywać.

    Skracany jest więc wyłącznie rysunek zamkniętej kontrolki:
    `itemText`, `itemData` i zawartość listy zostają nietknięte. Pełna
    treść stoi dodatkowo w podpowiedzi, więc nie ginie nawet dla kogoś,
    kto listy nie rozwinie.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.currentIndexChanged.connect(self.odswiez_podpowiedz)

    def odswiez_podpowiedz(self) -> None:
        """Pełna treść bieżącej pozycji do podpowiedzi.

        Wołane też JAWNIE po zapełnieniu listy: `setCurrentIndex(0)` na
        liście, która już stoi na zerze, nie emituje
        `currentIndexChanged`, więc pierwsza pozycja zostałaby bez
        podpowiedzi — a to ona jest widoczna, zanim ktokolwiek cokolwiek
        kliknie."""
        self.setToolTip(self.currentText())

    def tekst_wyswietlany(self) -> str:
        """Napis, który NAPRAWDĘ zostanie narysowany na zamkniętej
        kontrolce — pełna pozycja albo jej skrót z wielokropkiem.

        Wydzielone z `paintEvent` po to, żeby dało się to SPRAWDZIĆ.
        Rysowanie samo w sobie testuje się kiepsko: porównanie piksmap z
        i bez skracania przechodzi także wtedy, gdy skracania nie ma, bo
        dwa `QComboBox` w różnych stanach (pokazany kontra nie, z
        obramowaniem skupienia kontra bez) i tak dają różne obrazy —
        sprawdziłem, taki test nie łapał mutacji. Ta metoda zwraca samą
        DECYZJĘ, którą podejmuje `paintEvent`, więc test pyta program o
        jego własny wynik zamiast powtarzać wzór z implementacji."""
        opcje = QStyleOptionComboBox()
        self.initStyleOption(opcje)
        # Szerokość liczona z pola tekstowego wyznaczonego przez STYL, a
        # nie z szerokości kontrolki: dopełnienie i strzałka przychodzą z
        # `styl.qss`, więc tylko styl wie, ile miejsca zostaje napisowi.
        pole = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox,
            opcje,
            QStyle.SubControl.SC_ComboBoxEditField,
            self,
        )
        metryka = QFontMetrics(self.font())
        return metryka.elidedText(
            opcje.currentText, Qt.TextElideMode.ElideRight, pole.width()
        )

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802 (nazwa z Qt)
        malarz = QStylePainter(self)
        opcje = QStyleOptionComboBox()
        self.initStyleOption(opcje)
        opcje.currentText = self.tekst_wyswietlany()

        malarz.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, opcje)
        malarz.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, opcje)


class Banner(QWidget):
    """Pasek wyjaśnienia nad treścią ekranu — ikona, opcjonalny tytuł
    wytłuszczony, zdanie. Barwiony według stanu.

    ## Czym się różni od pigułki, pustego stanu i okna błędu

    CZTERY rzeczy, które łatwo pomylić, bo wszystkie noszą `stan` z
    `STANY_KROKU` i wszystkie bywają bursztynowe. Różni je nie wygląd,
    tylko to, CO ORZEKAJĄ i ile miejsca mają prawo zająć:

    - **Pigułka** (`PigulkaStanu`) nazywa STAN JEDNEJ RZECZY — pozycji na
      liście, kroku procesu, środowiska. Mieści dwa słowa.
    - **Banner** (ta klasa) mówi zdanie o CAŁYM EKRANIE i stoi NAD jego
      treścią — treścią, która istnieje. Nie da się go kliknąć i nie da
      się go zamknąć: gdyby dało się zamknąć, byłby powiadomieniem, a
      powiadomienie o tym, że faktury kosztowe nigdy nie były pobrane, ma
      stać, dopóki jest prawdziwe.
    - **Pusty stan** (`PustyStan`) staje ZAMIAST treści, której nie ma, i
      mówi, co zrobić, żeby się pojawiła. To jest granica, którą najłatwiej
      przekroczyć w złą stronę: banner nad pustą tabelą zostawia
      użytkownika z tabelą bez wierszy i zdaniem nad nią, czyli dokładnie
      z tym widokiem, którego zabrania zasada „pusta tabela ustępuje
      wyjaśnieniu” (patrz docstring `PustyStan`). Jeśli treści NIE MA — to nie jest
      przypadek na banner.
    - **Okno błędu** (`dialogi.pokaz_blad_domenowy`) przerywa pracę i
      wymaga kliknięcia. Banner nie przerywa nic.

    Rozróżnienie jest funkcjonalne: banner niesie zdanie, które jest
    prawdziwe niezależnie od tego, co użytkownik właśnie robi, więc nie
    ma prawa go zatrzymywać ani znikać samo.
    """

    def __init__(
        self,
        stan: str = STAN_INFORMACJA,
        tytul: str = "",
        tresc: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("rola", "banner")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

        self._ikona = QLabel()
        # Ikona wyrównana do GÓRY, nie do środka: treść bannera bywa
        # dwuzdaniowa i zawija się na trzy linie, a ikona wyśrodkowana w
        # pionie zjeżdża wtedy na środek akapitu, gdzie wygląda jak
        # wypunktowanie drugiej linii, a nie jak znak całego paska.
        self._ikona.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )

        self._tytul = QLabel()
        self._tytul.setProperty("rola", "banner-tytul")
        self._tytul.setWordWrap(True)

        self._tresc = QLabel()
        self._tresc.setProperty("rola", "banner-tresc")
        self._tresc.setWordWrap(True)

        kolumna = QVBoxLayout()
        kolumna.setContentsMargins(0, 0, 0, 0)
        kolumna.setSpacing(styl.ODSTEP_XS)
        kolumna.addWidget(self._tytul)
        kolumna.addWidget(self._tresc)

        uklad = QHBoxLayout(self)
        uklad.setContentsMargins(
            styl.ODSTEP_L, styl.ODSTEP_M, styl.ODSTEP_L, styl.ODSTEP_M
        )
        uklad.setSpacing(styl.ODSTEP_M)
        uklad.addWidget(self._ikona)
        uklad.addLayout(kolumna, 1)

        self._stan = STAN_INFORMACJA
        self.ustaw(stan, tytul, tresc)

    def stan(self) -> str:
        return self._stan

    def tresc(self) -> str:
        return self._tresc.text()

    def ustaw(self, stan: str, tytul: str = "", tresc: str = "") -> None:
        """Pusty `tytul` UKRYWA wiersz tytułu, zamiast zostawiać pustą
        linię — banner jednozdaniowy ma być wysoki na jedno zdanie."""
        assert stan in STANY_KROKU, f"nieznany stan bannera: {stan!r}"
        nazwa_ikony, kolor, _ = WYGLAD_KROKU[stan]
        self._stan = stan
        for widget in (self, self._tytul, self._tresc):
            widget.setProperty("stan", stan)
        self._tytul.setText(tytul)
        self._tytul.setVisible(bool(tytul))
        self._tresc.setText(tresc)
        self._ikona.setPixmap(ikony.piktogram(nazwa_ikony, kolor, styl.ROZMIAR_IKONY))
        for widget in (self, self._tytul, self._tresc):
            _przemaluj(widget)


class PanelSzczegolow(QWidget):
    """Dwie kolumny: etykieta i wartość, wiersz po wierszu, kreska pod
    każdym („Szczegóły wybranej pozycji").

    Kolumna etykiet ma szerokość STAŁĄ, a nie dopasowaną do najdłuższej
    etykiety. Powód jest widoczny dopiero przy przełączaniu pozycji na
    liście obok: przy kolumnie dopasowywanej do treści zmiana zaznaczenia
    z pozycji o krótkich etykietach na pozycję o długich przesuwa WSZYSTKIE
    wartości w bok. Panel szczegółów ma stać nieruchomo, gdy zmienia się
    to, co pokazuje."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("rola", "panel-szczegolow")

        self._siatka = QGridLayout(self)
        self._siatka.setContentsMargins(0, 0, 0, 0)
        self._siatka.setHorizontalSpacing(styl.ODSTEP_M)
        self._siatka.setVerticalSpacing(0)
        self._siatka.setColumnMinimumWidth(0, styl.SZEROKOSC_ETYKIETY_SZCZEGOLU)
        self._siatka.setColumnStretch(0, 0)
        self._siatka.setColumnStretch(1, 1)
        self._wiersze: list[tuple[QLabel, QLabel]] = []

    def liczba_wierszy(self) -> int:
        return len(self._wiersze)

    def wiersz(self, numer: int) -> tuple[str, str]:
        """`(etykieta, wartość)` — dla testów i dla `zrzuty_gui.py`."""
        etykieta, wartosc = self._wiersze[numer]
        return etykieta.text(), wartosc.text()

    def ustaw(self, pary: Sequence[tuple[str, str]]) -> None:
        """Wymienia CAŁĄ zawartość panelu.

        Wiersze są budowane od nowa, a nie dopisywane: panel pokazuje
        szczegóły JEDNEJ wybranej pozycji, więc każda zmiana zaznaczenia
        wymienia komplet. Dopisywanie zostawiłoby na ekranie szczegóły
        poprzedniej pozycji pod szczegółami bieżącej — a to jest błąd,
        który wygląda jak dane."""
        self.wyczysc()
        for etykieta_tekst, wartosc_tekst in pary:
            etykieta = QLabel(etykieta_tekst)
            etykieta.setProperty("rola", "szczegol-etykieta")
            etykieta.setWordWrap(True)
            etykieta.setAlignment(
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
            )

            wartosc = QLabel(wartosc_tekst)
            # Tekst ZWYKŁY, jawnie: wartości to dane z zewnątrz (nazwa kontrahenta,
            # opis z KSeF). `AutoText` wzięłoby `<br>` albo `<span>` z treści za HTML
            # i pokazało inny tekst niż ten w bazie.
            wartosc.setTextFormat(Qt.TextFormat.PlainText)
            wartosc.setProperty("rola", "szczegol-wartosc")
            wartosc.setWordWrap(True)
            wartosc.setAlignment(
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
            )
            # Zaznaczalna MYSZĄ, bo w tym panelu stoją numer faktury,
            # NIP i ślad audytu — dane, które użytkownik przepisuje do
            # innego okna albo wkleja w zgłoszeniu. Nie da się ich
            # skopiować z etykiety, która tego nie pozwala, a wtedy
            # jedyną drogą jest przepisanie z ekranu ręcznie.
            wartosc.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )

            numer = len(self._wiersze)
            self._siatka.addWidget(etykieta, numer, 0)
            self._siatka.addWidget(wartosc, numer, 1)
            self._wiersze.append((etykieta, wartosc))

    def wyczysc(self) -> None:
        for etykieta, wartosc in self._wiersze:
            for widget in (etykieta, wartosc):
                self._siatka.removeWidget(widget)
                widget.setParent(None)
                widget.deleteLater()
        self._wiersze.clear()


class PustyStan(QWidget):
    """Ilustracja obok wyjaśnienia — zamiast pustej tabeli.

    ## Dlaczego pusta tabela jest błędem, a nie neutralnym widokiem

    To jest zasada interfejsu („pusta tabela ustępuje wyjaśnieniu”),
    a powód jest w tym programie
    konkretny: świeżo zainstalowany program ma pustą bazę i KAŻDY jego
    ekran jest wtedy pusty. Tabela z nagłówkami i zerem wierszy wygląda
    identycznie w dwóch zupełnie różnych sytuacjach — „sprawdziłem i nic
    nie ma" oraz „nie mam jeszcze skąd wiedzieć" — a to jest dokładnie ta
    para, której ten program nie pozwala mylić nigdzie indziej (patrz
    `STAN_NIEZNANY`). Do tego pusta tabela nie mówi, co zrobić dalej,
    więc pierwszy kontakt z programem kończy się na ekranie bez wyjścia.

    ## Cztery sytuacje, jedna klasa

    Ta sama forma obsługuje cztery stany ekranów i różni je
    WYŁĄCZNIE stanem, ilustracją i treścią:

    - pusto (`STAN_INFORMACJA`, `pusty-dokumenty` / `pusty-bank`),
    - usługa zewnętrzna niedostępna (`STAN_WYMAGA_UWAGI`,
      `usluga-niedostepna`),
    - awaria startu i odtworzenie (`STAN_ZABLOKOWANE`,
      `awaria-odzyskiwanie`),
    - okres bezpiecznie zamknięty (`STAN_ZAKONCZONO`,
      `rozliczenie-zakonczone`).

    Rozróżnienie „usługa niedostępna" od „awaria danych lokalnych" jest
    obowiązkowe i idzie tu przez trzy
    niezależne kanały naraz: inny stan (bursztyn kontra czerwień), inną
    ilustrację i inne zdanie. Jeden kanał by nie wystarczył — bursztyn i
    czerwień rozróżnia się gorzej niż wtyczka i chmura.
    """

    def __init__(
        self,
        stan: str = STAN_INFORMACJA,
        ilustracja: str = "pusty-dokumenty",
        plakietka: str = "",
        naglowek: str = "",
        opis: str = "",
        punkty: Sequence[str] = (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("rola", "pusty-stan")

        self._ilustracja = QLabel()
        self._ilustracja.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._ilustracja.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred
        )

        self.plakietka = PigulkaStanu(stan)

        self._naglowek = QLabel()
        self._naglowek.setProperty("rola", "pusty-stan-naglowek")
        self._naglowek.setWordWrap(True)

        self._opis = QLabel()
        self._opis.setProperty("rola", "pusty-stan-opis")
        self._opis.setWordWrap(True)

        self._punkty = QLabel()
        self._punkty.setProperty("rola", "pusty-stan-punkty")
        self._punkty.setWordWrap(True)

        self._przyciski = QHBoxLayout()
        self._przyciski.setContentsMargins(0, 0, 0, 0)
        self._przyciski.setSpacing(styl.ODSTEP_S)
        self._przyciski.addStretch(1)

        tresc = QVBoxLayout()
        tresc.setContentsMargins(0, 0, 0, 0)
        tresc.setSpacing(styl.ODSTEP_M)
        tresc.addStretch(1)
        # Plakietka w poziomym pudełku z rozpychaczem — bez niego
        # `QVBoxLayout` rozciągnąłby ją na całą szerokość kolumny i
        # pigułka przestałaby być pigułką.
        wiersz_plakietki = QHBoxLayout()
        wiersz_plakietki.setContentsMargins(0, 0, 0, 0)
        wiersz_plakietki.addWidget(self.plakietka)
        wiersz_plakietki.addStretch(1)
        tresc.addLayout(wiersz_plakietki)
        tresc.addWidget(self._naglowek)
        tresc.addWidget(self._opis)
        tresc.addWidget(self._punkty)
        tresc.addLayout(self._przyciski)
        tresc.addStretch(1)

        uklad = QHBoxLayout(self)
        uklad.setContentsMargins(
            styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL
        )
        uklad.setSpacing(styl.ODSTEP_XL)
        uklad.addStretch(1)
        uklad.addWidget(self._ilustracja)
        uklad.addLayout(tresc, 2)
        uklad.addStretch(1)

        self._stan = stan
        self.ustaw(stan, ilustracja, plakietka, naglowek, opis, punkty)

    def stan(self) -> str:
        return self._stan

    def naglowek(self) -> str:
        return self._naglowek.text()

    def opis(self) -> str:
        """Zdanie pod nagłówkiem — to, co pusty stan NAPRAWDĘ mówi.

        Odsłonięte: ewidencje sprawdzają
        u siebie, że pusta ewidencja tłumaczy się właściwym zdaniem, a
        dotąd jedyną drogą do tego napisu było `_opis` — pole prywatne.
        Test sięgający po prywatne pole psuje się przy każdej zmianie
        układu, nawet gdy zachowanie zostaje bez zmian; para
        `naglowek` / `opis` jest tym, co ta klasa obiecuje na
        zewnątrz."""
        return self._opis.text()

    def ustaw(
        self,
        stan: str,
        ilustracja: str,
        plakietka: str = "",
        naglowek: str = "",
        opis: str = "",
        punkty: Sequence[str] = (),
    ) -> None:
        assert stan in STANY_KROKU, f"nieznany stan pustego stanu: {stan!r}"
        self._stan = stan
        self._ilustracja.setPixmap(zasoby.ilustracja(ilustracja))
        self.plakietka.ustaw(stan, plakietka)
        self.plakietka.setVisible(bool(plakietka))
        self._naglowek.setText(naglowek)
        self._opis.setText(opis)
        self._opis.setVisible(bool(opis))
        # Wypunktowanie jako JEDNA etykieta z półpauzami, nie lista
        # widżetów: te trzy zdania są jednym akapitem do przeczytania, a
        # nie kontrolką do klikania, i `QListWidget` dawałby im pasek
        # przewijania oraz zaznaczenie, których nie potrzebują.
        self._punkty.setText("\n".join(f"—  {punkt}" for punkt in punkty))
        self._punkty.setVisible(bool(punkty))

    def dodaj_przycisk(self, przycisk: QPushButton, glowny: bool = False) -> None:
        """Przyciski dokłada WOŁAJĄCY, bo tylko ekran wie, co znaczy
        „pierwszy krok" na nim samym. Ta klasa zna wyłącznie ich miejsce
        w układzie i to, że główny jest najwyżej jeden."""
        if glowny:
            przycisk.setProperty("rola", "glowny")
        # Wstawiane PRZED rozpychaczem, żeby przyciski trzymały się lewej
        # krawędzi kolumny tekstu.
        self._przyciski.insertWidget(self._przyciski.count() - 1, przycisk)


class NakladkaZajetosci(QWidget):
    """Półprzezroczysta zasłona z komunikatem, zakrywająca ekran na czas
    pracy wątku roboczego.

    ## Po co zasłona, skoro jest status w pasku górnym

    Status mówi, że program pracuje. Zasłona mówi, że KONTROLKI POD NIĄ
    są w tej chwili nieklikalne — i to jest inna informacja. Bez niej
    ekran w trakcie odczytu wygląda normalnie, więc użytkownik klika
    „Odśwież" drugi raz, a potem trzeci, i każde z tych kliknięć trafia
    do kolejki wątku bazy.

    Zasłona mówi, że kontrolki są zablokowane, i nic więcej o stanie
    danych: przy zapisie i wysyłce wątek roboczy mógł już zatwierdzić
    operację, a program tego w tym momencie nie wie.

    ## Dlaczego pasek postępu, a nie wirujące kółko

    `QProgressBar` w trybie nieokreślonym
    (`setRange(0, 0)`) daje tę samą informację — „trwa, nie wiem jak
    długo" — rysuje ją stylem SYSTEMU, animuje ją bez własnego `QTimer`
    i jest widoczna dla czytnika ekranu. Własne kółko malowane
    `QPainter` byłoby ładniejsze i nie miałoby żadnej z tych trzech
    właściwości.

    ## Dlaczego filtr zdarzeń na rodzicu

    Zasłona ma ZAWSZE zakrywać całego rodzica, także po zmianie rozmiaru
    okna. Qt nie ma na to gotowego mechanizmu dla zwykłego dziecka, więc
    ten widżet podgląda zdarzenia rodzica i przy każdym `Resize`
    dopasowuje własną geometrię. Filtr jest zdejmowany razem z widżetem,
    bo `installEventFilter` trzyma słabe powiązanie po stronie Qt.
    """

    def __init__(self, rodzic: QWidget) -> None:
        super().__init__(rodzic)
        self.setProperty("rola", "zaslona")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self._pudelko = QWidget()
        self._pudelko.setProperty("rola", "zaslona-pudelko")
        self._pudelko.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self._postep = QProgressBar()
        self._postep.setProperty("rola", "zaslona-postep")
        self._postep.setRange(0, 0)
        self._postep.setTextVisible(False)

        self._tytul = QLabel()
        self._tytul.setProperty("rola", "zaslona-tytul")
        self._tytul.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._uwaga = QLabel(ZASLONA_UWAGA)
        self._uwaga.setProperty("rola", "zaslona-uwaga")
        self._uwaga.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._uwaga.setWordWrap(True)

        wnetrze = QVBoxLayout(self._pudelko)
        wnetrze.setContentsMargins(
            styl.ODSTEP_XL, styl.ODSTEP_L, styl.ODSTEP_XL, styl.ODSTEP_L
        )
        wnetrze.setSpacing(styl.ODSTEP_S)
        wnetrze.addWidget(self._postep)
        wnetrze.addWidget(self._tytul)
        wnetrze.addWidget(self._uwaga)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addStretch(1)
        srodek = QHBoxLayout()
        srodek.setContentsMargins(0, 0, 0, 0)
        srodek.addStretch(1)
        srodek.addWidget(self._pudelko)
        srodek.addStretch(1)
        uklad.addLayout(srodek)
        uklad.addStretch(1)

        self._wylaczone: list[QWidget] | None = None
        rodzic.installEventFilter(self)
        self.hide()

    def tekst(self) -> str:
        return self._tytul.text()

    def pokaz(self, tekst: str) -> None:
        self._tytul.setText(tekst)
        rodzic = self.parentWidget()
        if rodzic is not None:
            self.setGeometry(rodzic.rect())
            self._zablokuj_rodzenstwo(rodzic)
        # `raise_` po `show`: dziecko dodane wcześniej niż inne
        # widżety ekranu leżałoby POD nimi i zasłaniałoby tylko tło.
        self.show()
        self.raise_()

    def ukryj(self) -> None:
        self._odblokuj_rodzenstwo()
        self.hide()

    def _zablokuj_rodzenstwo(self, rodzic: QWidget) -> None:
        """Wyłącza bezpośrednie dzieci ekranu pod zasłoną.

        Sama zasłona blokuje tylko mysz: fokus zostaje na przycisku pod nią, a
        spacja wysyła to samo zlecenie drugi raz (C089#2). Wyłączenie dziecka
        zabiera mu fokus. Kontrolki w środku dziecka zostają nietknięte, więc po
        zdjęciu zasłony wracają do stanu, który ustawił ekran.
        Wyłączamy tylko to, co było włączone, żeby nie przywrócić czegoś, co ekran
        wyłączył przed zasłoną.

        Okna potomne (dialogi otwarte z ekranu, `parent=self`) nie są treścią
        ekranu: zasłona ich nie wyłącza. Dialog po `deleteLater` znika z drzewa,
        a lista wyłączonych trzymałaby jego martwy widżet, więc `ukryj` potem
        rzucał `RuntimeError: Internal C++ object already deleted`."""
        if self._wylaczone is not None:
            return
        self._wylaczone = [
            w
            for w in rodzic.children()
            if isinstance(w, QWidget) and w is not self and not w.isWindow() and w.isEnabled()
        ]
        for w in self._wylaczone:
            w.setEnabled(False)

    def _odblokuj_rodzenstwo(self) -> None:
        if self._wylaczone is None:
            return
        for w in self._wylaczone:
            w.setEnabled(True)
        self._wylaczone = None

    def eventFilter(self, obiekt: QObject, zdarzenie: QEvent) -> bool:  # noqa: N802
        if obiekt is self.parentWidget() and zdarzenie.type() == QEvent.Type.Resize:
            rodzic = self.parentWidget()
            if rodzic is not None:
                self.setGeometry(rodzic.rect())
        return super().eventFilter(obiekt, zdarzenie)


def podpowiedz_obcietej_komorki(
    widok: QAbstractItemView, indeks: QModelIndex | QPersistentModelIndex
) -> str | None:
    """Pełny tekst komórki, jeśli widok go ucina; w innym razie None.

    Szerokość potrzebna to `sizeHintForIndex` (tekst z marginesami arkusza), a wysokość to wysokość
    samych linii tekstu. `sizeHintForIndex` nie nadaje się do wysokości: arkusz dolicza do minimalnej
    wysokości wiersza kreskę pod nim, więc wynik jest o 1 px większy od wiersza przy każdym tekście.
    Komórka z własną podpowiedzią (`ToolTipRole`) zachowuje ją, więc dostaje None."""
    if indeks.data(Qt.ItemDataRole.ToolTipRole):
        return None
    tekst = indeks.data(Qt.ItemDataRole.DisplayRole)
    if not tekst:
        return None
    szerokosc = widok.sizeHintForIndex(indeks).width()
    wysokosc = widok.fontMetrics().size(0, str(tekst)).height()
    widoczne = widok.visualRect(indeks)
    if szerokosc <= widoczne.width() and wysokosc <= widoczne.height():
        return None
    return str(tekst)


class _DelegatKomorek(QStyledItemDelegate):
    """Podpowiedź z pełnym tekstem dla komórki uciętej przez granicę kolumny."""

    def helpEvent(  # noqa: N802
        self,
        zdarzenie: QHelpEvent,
        widok: QAbstractItemView,
        opcja: QStyleOptionViewItem,
        indeks: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        pelny = podpowiedz_obcietej_komorki(widok, indeks)
        if pelny is None:
            return super().helpEvent(zdarzenie, widok, opcja, indeks)
        QToolTip.showText(zdarzenie.globalPos(), pelny, widok)
        return True


def zastosuj_wyglad_tabeli(widok: QTableView) -> None:
    """Jedno miejsce, w którym ustawia się wygląd KAŻDEJ tabeli w
    programie.

    Wysokość wiersza (`WYSOKOSC_WIERSZA_TABELI`) idzie przez
    `verticalHeader.setDefaultSectionSize`, a nie przez arkusz: reguła
    `QTableView::item { min-height: … }` działa w Qt na delegacie
    rysującym komórkę, a nie na wysokości SEKCJI, więc arkusz sam wiersza
    nie podniesie. Arkusz i tak tę wartość powtarza — po to, żeby ekran
    używający własnego delegata dostał ją również stamtąd.

    Reszta to decyzje, które dwadzieścia ekranów podejmowałoby inaczej:
    zaznaczenie CAŁEGO wiersza (tabela księgi jest do czytania wierszami,
    nie komórkami), brak siatki pionowej (wiersze rozdziela
    pozioma kreska i nic więcej) i nagłówek bez podświetlania pod
    kursorem (nagłówek tu nie jest przyciskiem).

    Granica szerokości kolumn (`SZEROKOSC_KOLUMNY_TABELI_MAKS`) i podpowiedź
    ucinanego tekstu są tu, bo dotyczą każdej tabeli. Kolumna `Stretch`
    nie ma granicy, bo Qt jej nie stosuje: zabiera resztę panelu, a jej szerokość
    zależy od szerokości panelu i kolumn za nią.
    """
    widok.setProperty("rola", "tabela")
    widok.verticalHeader().setVisible(False)
    widok.verticalHeader().setDefaultSectionSize(styl.WYSOKOSC_WIERSZA_TABELI)

    naglowek = widok.horizontalHeader()
    naglowek.setFixedHeight(styl.WYSOKOSC_NAGLOWKA_TABELI)
    naglowek.setHighlightSections(False)
    naglowek.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    # Nagłówek wyrównany do LEWEJ i skracany na KOŃCU.
    #
    # Obserwacja ze zrzutów: domyślny `QHeaderView` ma
    # `ElideNone` i wyrównanie do środka, więc etykieta szersza od
    # kolumny jest przycinana SYMETRYCZNIE — z „Obowiązuje od" zostawało
    # „bowiązuje o", z „Biała lista VAT" — „iała lista VAT". Nagłówek
    # tracił wtedy PIERWSZĄ literę, czyli tę, po której kolumnę się
    # rozpoznaje, i nie dawał żadnego znaku, że coś obciął.
    #
    # Że to nie było przewinięcie w bok, widać po pomiarze:
    # `offset==0` i `scrollBar.maximum==0` na
    # wszystkich tych tabelach.
    #
    # Ta sama naprawa była najpierw zrobiona lokalnie dla KPiR
    # (`screens/ksiega.py`). Tutaj obowiązuje wszystkie tabele programu
    # naraz — po to ta funkcja istnieje.
    naglowek.setDefaultAlignment(
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    )
    naglowek.setTextElideMode(Qt.TextElideMode.ElideRight)
    widok.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    widok.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    widok.setShowGrid(False)
    widok.setAlternatingRowColors(False)
    widok.setWordWrap(False)
    # Księga jest zapisem DOPISYWALNYM: widok tabeli nie
    # ma prawa oferować edycji w miejscu, bo zmiana wpisu jest osobnym,
    # nazwanym poleceniem. Interfejs, który pozwala kliknąć rzecz
    # zabronioną i dopiero potem pokazuje błąd, uczy ignorować komunikaty.
    widok.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    # Qt honoruje granicę we wszystkich trybach poza Stretch. Dłuższa treść jest ucinana,
    # a pełny tekst pokazuje podpowiedź komórki (`_DelegatKomorek`).
    naglowek.setMaximumSectionSize(styl.SZEROKOSC_KOLUMNY_TABELI_MAKS)
    widok.setItemDelegate(_DelegatKomorek(widok))


#: Odstęp między ikoną pozycji nawigacji a jej tekstem, w pikselach. Widok Qt
#: dokłada go sam, a tu jest potrzebny, żeby przewidzieć, gdzie tekst się
#: kończy. Zmierzone na zrzucie: tekst pozycji podrzędnej zaczyna się 73 px od
#: lewego brzegu paska przy wcięciu 24, marginesie 12, paddingu 12 i ikonie 18.
_ODSTEP_IKONY_OD_TEKSTU = 7


@dataclass(frozen=True)
class PozycjaNawigacji:
    """Jedna pozycja nawigacji widziana Z ZEWNĄTRZ — przez
    `scripts/zrzuty_gui.py`, który przechodzi po ekranach po numerze i
    pyta o nazwę.

    Istnieje, bo `NawigacjaBoczna` trzyma pozycje w `QTreeWidget`, a
    `QTreeWidgetItem.text` wymaga numeru kolumny, podczas gdy dotąd
    nawigacja była `QListWidget` i `item(i).text` działało bez
    argumentu. Zamiast zmieniać wołających, nawigacja oddaje ten obiekt —
    jej kontrakt na zewnątrz zostaje ten sam, co przed przebudową."""

    tekst: str
    grupa: str

    def text(self) -> str:
        return self.tekst


class NawigacjaBoczna(QWidget):
    """Pasek boczny: pozycje POGRUPOWANE, z ikonami, aktywna na
    wypełnionym zaokrąglonym tle, `Centrum systemu` przypięte na dole za
    separatorem.

    ## Dlaczego grupy, skoro program ma płaską listę ekranów

    Program ma dwadzieścia trzy ekrany; płaska lista
    wypisywałaby w etykiecie ich ścieżkę („Rozliczenie — Dokumenty"), czyli
    koduje hierarchię w NAPISIE, bo nie ma jej w strukturze. To jest ta
    sama hierarchia, tylko napisana w jedynym miejscu, gdzie się zmieściła.
    Ten widget przenosi ją do struktury: grupa jest gałęzią, ekran liściem,
    a etykieta liścia przestaje powtarzać nazwę grupy.

    ## Dlaczego dwa drzewa, a nie jedno

    `Centrum systemu` ma na każdej makiecie stać na DOLE paska, oddzielone
    kreską, niezależnie od tego, ile pozycji jest wyżej. W jednym drzewie
    to jest niewykonalne bez sztuczek (element rozpychający, który i tak
    da się zaznaczyć). Dwa drzewa rozdzielone `separator` i rozciągliwą
    przerwą robią to wprost; koszt jest jeden — zaznaczenie trzeba
    ręcznie kasować w tym drugim, żeby nie świeciły dwie pozycje naraz
    (`_wybrano_gorne`/`_wybrano_dolne`).

    ## Kontrakt na zewnątrz

    CELOWO taki sam, jak miał `QListWidget`, którym nawigacja była do tej
    pory: `count`, `item(i)`, `setCurrentRow(i)`, `currentRow` i
    sygnał `currentRowChanged`. Dzięki temu `okno_glowne` dalej wiąże
    nawigację ze stosem ekranów jedną linijką, a `scripts/zrzuty_gui.py`
    i testy nie wiedzą, że pod spodem zmieniło się wszystko. Numeracja
    liści jest kolejnością budowy — ta sama, w jakiej `okno_glowne`
    dokłada ekrany do `QStackedWidget`."""

    #: (numer liścia) — zmieniono zaznaczenie. Ta sama nazwa i ten sam
    #: ładunek co `QListWidget.currentRowChanged`.
    currentRowChanged = Signal(int)

    def __init__(
        self,
        grupy: Sequence[tuple[str, str, Sequence[tuple[str, str]]]],
        dolne: Sequence[tuple[str, str, Sequence[tuple[str, str]]]] = (),
        parent: QWidget | None = None,
    ) -> None:
        """`grupy` i `dolne` to `(etykieta, nazwa_ikony, dzieci)`, gdzie
        `dzieci` to `((etykieta_ekranu, nazwa_ikony), ...)`. Grupa z
        pustymi `dzieci` jest sama liściem (tak wchodzi „Pulpit")."""
        super().__init__(parent)
        self.setProperty("rola", "nawigacja")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(styl.SZEROKOSC_NAWIGACJI)

        self._pozycje: list[PozycjaNawigacji] = []
        self._elementy: list[QTreeWidgetItem] = []
        self._biezacy = -1
        self._w_trakcie_ustawiania = False

        self._gorne = self._nowe_drzewo()
        self._dolne = self._nowe_drzewo()

        self._zbuduj(self._gorne, grupy)
        self._zbuduj(self._dolne, dolne)

        self._gorne.itemSelectionChanged.connect(self._wybrano_gorne)
        self._dolne.itemSelectionChanged.connect(self._wybrano_dolne)
        for drzewo in (self._gorne, self._dolne):
            drzewo.itemExpanded.connect(self._rozwinieto)
            drzewo.itemCollapsed.connect(self._dopasuj_wysokosci)

        # Górne drzewo w obszarze przewijanym, dolne PRZYPIĘTE poza nim.
        #
        # Bez tego pasek boczny nie mieści się w oknie: 23 ekrany w
        # 8 grupach to przy rozwiniętej grupie nawet 14 wierszy u góry i
        # 6 na dole. Pierwsza wersja polegała na tym, że `QTreeWidget`
        # przewinie się sam — i przewijał, tyle że WEWNĄTRZ siebie,
        # do zaznaczonej pozycji, chowając wszystko powyżej. Na zrzucie
        # wyglądało to jak nawigacja, której ktoś obciął pierwsze sześć
        # pozycji. Teraz drzewa dostają wysokość równą swojej zawartości
        # (`_dopasuj_wysokosci`), więc nie przewijają się nigdy, a
        # brakiem miejsca zajmuje się jeden obszar przewijania wokół
        # górnego — dolne zostaje przypięte, bo `Centrum systemu` ma na
        # każdej makiecie stać na dole niezależnie od reszty.
        przewijanie = QScrollArea()
        przewijanie.setWidget(self._gorne)
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QFrame.Shape.NoFrame)
        przewijanie.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._przewijanie = przewijanie

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, styl.ODSTEP_S, 0, styl.ODSTEP_S)
        uklad.setSpacing(styl.ODSTEP_S)
        uklad.addWidget(przewijanie, 1)
        uklad.addWidget(separator())
        uklad.addWidget(self._dolne)

        self._dopasuj_wysokosci()
        self._podpowiedzi_ucietych()

    # --- budowa ---

    @staticmethod
    def _nowe_drzewo() -> QTreeWidget:
        drzewo = QTreeWidget()
        drzewo.setProperty("rola", "nawigacja-drzewo")
        drzewo.setHeaderHidden(True)
        drzewo.setRootIsDecorated(False)
        drzewo.setIndentation(styl.ODSTEP_M)
        drzewo.setUniformRowHeights(False)
        drzewo.setFrameShape(QFrame.Shape.NoFrame)
        drzewo.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        drzewo.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        drzewo.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        # Drzewo NIGDY nie przewija się samo — wysokość dostaje równą
        # swojej zawartości z `_dopasuj_wysokosci`, a brakiem miejsca
        # zajmuje się obszar przewijania wokół niego (patrz `__init__`).
        drzewo.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        return drzewo

    def _rozwinieto(self, rozwinieta: QTreeWidgetItem) -> None:
        """Rozwinięcie grupy zwija pozostałe — najwyżej jedna otwarta
        naraz, w obu drzewach.

        Rozstrzyga to arytmetyka. Osiem
        grup rozwiniętych naraz to 31 wierszy, czyli ponad 1100 px — przy
        oknie wysokim na 820 px pasek zamieniłby się w listę do
        przewijania, na której nie widać ani początku, ani końca. Przy
        jednej otwartej mieści się zawsze."""
        for drzewo in (self._gorne, self._dolne):
            for numer in range(drzewo.topLevelItemCount()):
                galaz = drzewo.topLevelItem(numer)
                if galaz is not None and galaz is not rozwinieta:
                    galaz.setExpanded(False)
        self._dopasuj_wysokosci()

    def _dopasuj_wysokosci(self) -> None:
        """Ustawia każdemu drzewu wysokość równą sumie WIDOCZNYCH wierszy.

        Widoczny to wiersz najwyższego poziomu albo dziecko rozwiniętej
        gałęzi — dlatego funkcja jest wołana ponownie przy każdym
        rozwinięciu i zwinięciu, a nie raz przy budowie."""
        for drzewo in (self._gorne, self._dolne):
            wysokosc = 0
            for numer in range(drzewo.topLevelItemCount()):
                galaz = drzewo.topLevelItem(numer)
                if galaz is None:
                    continue
                wysokosc += galaz.sizeHint(0).height()
                if not galaz.isExpanded():
                    continue
                for i in range(galaz.childCount()):
                    dziecko = galaz.child(i)
                    if dziecko is not None:
                        wysokosc += dziecko.sizeHint(0).height()
            drzewo.setFixedHeight(wysokosc + styl.ODSTEP_S)

    def _zbuduj(
        self,
        drzewo: QTreeWidget,
        grupy: Sequence[tuple[str, str, Sequence[tuple[str, str]]]],
    ) -> None:
        for etykieta, nazwa_ikony, dzieci in grupy:
            galaz = QTreeWidgetItem(drzewo, [etykieta])
            galaz.setIcon(0, ikony.ikona(nazwa_ikony, styl.TEKST_DRUGORZEDNY))
            # Wysokość wiersza podana elementowi, nie arkuszowi: grupa i
            # ekran mają różną, a `QTreeWidget::item { height: … }` w QSS
            # nie umie ich rozróżnić (patrz komentarz w `styl.qss`).
            galaz.setSizeHint(0, QSize(0, styl.WYSOKOSC_POZYCJI_NAWIGACJI))
            if not dzieci:
                self._zarejestruj(galaz, etykieta, etykieta)
                continue
            # Gałąź z dziećmi NIE jest ekranem — kliknięcie ma ją
            # rozwinąć, nie przełączyć widok. `ItemIsSelectable` zdjęte,
            # żeby nie dało się jej zaznaczyć i zostawić okna bez ekranu.
            galaz.setFlags(Qt.ItemFlag.ItemIsEnabled)
            for etykieta_dziecka, ikona_dziecka in dzieci:
                lisc = QTreeWidgetItem(galaz, [etykieta_dziecka])
                lisc.setIcon(0, ikony.ikona(ikona_dziecka, styl.TEKST_DRUGORZEDNY))
                lisc.setSizeHint(0, QSize(0, styl.WYSOKOSC_POZYCJI_PODRZEDNEJ))
                self._zarejestruj(lisc, etykieta_dziecka, etykieta)
            # ZWINIĘTE na starcie (pozycje z szewronem, żadna
            # nierozwinięta). Rozwija się ta
            # grupa, w której stoi bieżący ekran (`setCurrentRow`).
            galaz.setExpanded(False)

    def _szerokosc_tekstu(self, element: QTreeWidgetItem) -> int:
        """Ile pikseli zostaje na tekst pozycji, licząc od jej ikony do prawej
        krawędzi pozycji.

        Składa się z tego, co arkusz i widok odejmują od szerokości paska:
        obszar przewijania (tylko w górnym drzewie, bo dolne się nie przewija),
        margines prawy pozycji, wcięcie gałęzi (tylko dla ekranu w grupie),
        margines lewy i padding pozycji, ikona i odstęp do tekstu."""
        drzewo = element.treeWidget()
        przewijanie = styl.SZEROKOSC_PASKA_PRZEWIJANIA if drzewo is self._gorne else 0
        wciecie = styl.ODSTEP_M if element.parent() is not None else 0
        od_lewej = wciecie + 2 * styl.ODSTEP_S + styl.ROZMIAR_IKONY + _ODSTEP_IKONY_OD_TEKSTU
        return styl.SZEROKOSC_NAWIGACJI - przewijanie - styl.ODSTEP_S - od_lewej

    def _podpowiedzi_ucietych(self) -> None:
        """Pełna nazwa w podpowiedzi, ale tylko przy nazwach, które się nie mieszczą.

        Ucięty tekst pozycji widok skraca wielokropkiem i bez podpowiedzi nie da
        się odczytać nazwy. Podpowiedź przy każdej pozycji zaśmiecałaby pasek,
        więc dostaje ją tylko ta, która faktycznie została skrócona."""
        self.ensurePolished()
        for element in self._elementy:
            tekst = element.text(0)
            metryka = QFontMetrics(element.treeWidget().font())
            mieści = metryka.horizontalAdvance(tekst) <= self._szerokosc_tekstu(element)
            element.setToolTip(0, "" if mieści else tekst)

    def _zarejestruj(self, element: QTreeWidgetItem, tekst: str, grupa: str) -> None:
        element.setData(0, Qt.ItemDataRole.UserRole, len(self._elementy))
        self._elementy.append(element)
        self._pozycje.append(PozycjaNawigacji(tekst=tekst, grupa=grupa))

    # --- kontrakt zgodny z QListWidget ---

    def count(self) -> int:
        """Liczba EKRANÓW (liści), nie pozycji widocznych w drzewie —
        gałęzie grup nie są ekranami i nie mają swojego indeksu."""
        return len(self._pozycje)

    def item(self, numer: int) -> PozycjaNawigacji | None:
        if 0 <= numer < len(self._pozycje):
            return self._pozycje[numer]
        return None

    def currentRow(self) -> int:
        return self._biezacy

    def setCurrentRow(self, numer: int) -> None:
        if not 0 <= numer < len(self._elementy):
            return
        element = self._elementy[numer]
        drzewo = element.treeWidget()
        # Rozwinięcie rodzica PRZED zaznaczeniem: element w zwiniętej
        # gałęzi jest w Qt niewidoczny, a `setCurrentItem` na niewidocznym
        # elemencie zaznacza go, ale nie przewija do niego — pozycja
        # świeciłaby poza ekranem.
        rodzic = element.parent()
        if rodzic is not None and not rodzic.isExpanded():
            rodzic.setExpanded(True)

        # Strażnik na rekurencję: `setCurrentItem` odpala
        # `itemSelectionChanged`, ten woła `_ustaw_biezacy`, a ten
        # kasuje zaznaczenie w drugim drzewie, co odpala kolejny sygnał.
        self._w_trakcie_ustawiania = True
        try:
            drugie = self._dolne if drzewo is self._gorne else self._gorne
            drugie.clearSelection()
            drzewo.setCurrentItem(element)
        finally:
            self._w_trakcie_ustawiania = False
        self._ustaw_biezacy(numer)

    # --- reakcja na kliknięcie ---

    def _wybrano_gorne(self) -> None:
        self._wybrano(self._gorne, self._dolne)

    def _wybrano_dolne(self) -> None:
        self._wybrano(self._dolne, self._gorne)

    def _wybrano(self, zrodlo: QTreeWidget, drugie: QTreeWidget) -> None:
        if self._w_trakcie_ustawiania:
            return
        # `selectedItems`, nie `currentItem`: „bieżący" element w Qt
        # zostaje bieżącym również po `clearSelection`, więc drzewo,
        # któremu właśnie skasowano zaznaczenie, wciąż podałoby element i
        # przełączyłoby ekran z powrotem. Zaznaczonych nie ma wtedy
        # żadnych — i to jest właściwe pytanie.
        zaznaczone = zrodlo.selectedItems()
        if not zaznaczone:
            return
        numer = zaznaczone[0].data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(numer, int):
            return
        self._w_trakcie_ustawiania = True
        try:
            drugie.clearSelection()
        finally:
            self._w_trakcie_ustawiania = False
        self._ustaw_biezacy(numer)

    def _ustaw_biezacy(self, numer: int) -> None:
        if numer != self._biezacy:
            self._biezacy = numer
            self.currentRowChanged.emit(numer)
        # Poza warunkiem zmiany: ekran może zostać otwarty ponownie przyciskiem,
        # gdy jego pozycja już jest bieżąca, a użytkownik w międzyczasie
        # przewinął pasek. Wtedy też ma wrócić do widoku.
        self._pokaz_biezacy()

    def _pokaz_biezacy(self) -> None:
        """Przewija obszar wokół górnego drzewa tak, by bieżąca pozycja była w widoku.

        Qt tego nie zrobi sam. Górne drzewo ma wysokość równą zawartości
        (`_dopasuj_wysokosci`), więc własnego przewijania nie ma, a
        `setCurrentItem` przewija tylko wnętrze drzewa. Przewinięcie obszaru,
        w którym drzewo leży, trzeba zlecić jawnie. Bez tego pozycja otwarta
        przyciskiem z innego ekranu zostaje pod dolną krawędzią paska. Dolne
        drzewo jest przypięte poza obszarem, więc tu nie trzeba nic robić."""
        if not 0 <= self._biezacy < len(self._elementy):
            return
        element = self._elementy[self._biezacy]
        if element.treeWidget() is not self._gorne:
            return
        self._gorne.scrollToItem(element)
        prostokat = self._gorne.visualItemRect(element)
        # Współrzędne w układzie drzewa, bo to ono jest widżetem obszaru przewijanego.
        srodek = self._gorne.viewport().mapTo(self._gorne, prostokat.center())
        self._przewijanie.ensureVisible(srodek.x(), srodek.y(), 0, prostokat.height() // 2 + 1)


class WyborPodmiotu(QWidget):
    """Etykieta + lista podmiotów. Dziś lista ma jedną pozycję.

    Nie decyduje o niczym — emituje `podmiot_wybrany` i tyle. Kto na to
    reaguje (podbicie rewizji, przeładowanie ekranów), rozstrzyga
    `gui.kontekst_powloki.KontekstPowloki` i `OknoGlowne`, bo to one
    wiedzą, co jest w locie."""

    #: (entity_id) — użytkownik wskazał pozycję na liście. Emitowane
    #: również wtedy, gdy wskazał tę samą; odfiltrowanie powtórzenia
    #: należy do `KontekstPowloki.przelacz_podmiot`, żeby był jeden
    #: strażnik tej reguły, a nie dwa.
    podmiot_wybrany = Signal(str)

    def __init__(
        self,
        podmioty: Sequence[tuple[str, str]],
        parent: QWidget | None = None,
    ) -> None:
        """`podmioty` to pary `(entity_id, etykieta)` — `entity_id` jest
        NIP-em i jedzie do koperty etykieta jest dla człowieka."""
        super().__init__(parent)
        if not podmioty:
            raise ValueError(
                "WyborPodmiotu wymaga co najmniej jednego podmiotu — pusta lista "
                "oznaczałaby okno, które nie wie, czyją księgę pokazuje."
            )

        # Etykieta „Podmiot:" ukryta, dopóki podmiot jest jeden.
        #
        # Nie jest to kosmetyka: przy jednym podmiocie pasek górny
        # powtarzał tę samą firmę trzy razy — jako markę, jako słowo
        # „Podmiot:" i jako treść listy — i przez to brakowało miejsca,
        # więc NIP na końcu pozycji był ucinany („… — NIP 1122").
        # Ucięty NIP jest gorszy niż brak etykiety. Przy dwóch podmiotach
        # etykieta wraca, bo wtedy lista przestaje być oczywista.
        self._etykieta = QLabel("Podmiot:")
        self._etykieta.setProperty("drugorzedny", "true")
        self._etykieta.setVisible(len(podmioty) > 1)

        # `ListaElidowana`, nie `QComboBox` — przy oknie 1180 px pozycja
        # nie mieści się w kontrolce, a Qt obcina ją bez wielokropka.
        # Uzasadnienie i pomiar w docstringu tamtej klasy.
        self._lista = ListaElidowana()
        self._lista.setProperty("rola", "podmiot")
        for entity_id, etykieta in podmioty:
            # `entity_id` w danych pozycji, nie w jej tekście — tekst jest
            # dla oka i wolno go zmienić, identyfikator nie.
            self._lista.addItem(etykieta, entity_id)
        self._lista.setCurrentIndex(0)
        self._lista.odswiez_podpowiedz()
        self._lista.currentIndexChanged.connect(self._pozycja_zmieniona)

        uklad = QHBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.setSpacing(styl.ODSTEP_S)
        uklad.addWidget(self._etykieta)
        uklad.addWidget(self._lista)

    def _pozycja_zmieniona(self, indeks: int) -> None:
        entity_id = self._lista.itemData(indeks)
        if isinstance(entity_id, str):
            self.podmiot_wybrany.emit(entity_id)

    def entity_id(self) -> str:
        """Identyfikator aktualnie wskazanego podmiotu."""
        wartosc = self._lista.currentData()
        return wartosc if isinstance(wartosc, str) else ""

    def ustaw_podmiot(self, entity_id: str) -> None:
        """Wskazuje pozycję z zewnątrz (np. przywrócenie stanu przy
        starcie albo cofnięcie odmówionego przełączenia). Nie emituje
        `podmiot_wybrany`: wskazanie z zewnątrz nie jest wyborem
        użytkownika, a echo wróciłoby do przełącznika jako nowe zlecenie.
        Nieznany `entity_id` jest cichy — okno nie ma padać dlatego, że
        zapamiętany podmiot zniknął z listy."""
        indeks = self._lista.findData(entity_id)
        if indeks < 0:
            return
        poprzednio = self._lista.blockSignals(True)
        try:
            self._lista.setCurrentIndex(indeks)
        finally:
            self._lista.blockSignals(poprzednio)
        # `blockSignals` odcina też `currentIndexChanged`, a przez nie
        # podpowiedź (tooltip) się odświeża — trzeba ją odświeżyć jawnie.
        self._lista.odswiez_podpowiedz()


class StatusSynchronizacji(EtykietaElidowana):
    """Jeden komponent statusu zamiast wielu wariantów.

    Stan trzymany we właściwości Qt `stan`, kolor bierze arkusz — dzięki
    temu ten moduł nie zna ani jednego koloru, a zmiana palety nie
    wymaga zmiany tutaj.

    ## Dlaczego to jest PIGUŁKA, a nie barwiony napis

    Ten komponent jest plakietką z
    własnym, barwionym tłem, i to jest różnica funkcjonalna, nie ozdobna:
    napis wysoki na `ROZMIAR_DROBNY` (12 px) w pasku pełnym innych napisów
    ginie, plakietka wysoka na `WYSOKOSC_PIGULKI` (30 px) nie ginie.
    Kształt daje arkusz (`QLabel[rola="status"]`), ten moduł go nie zna.

    ## Dlaczego pigułka NIE ma ikony

    Ikona obok napisu w plakietce wymagałaby drugiego widżetu: `QLabel`
    umie pokazać ALBO tekst, ALBO piksmapę — nie oba naraz — więc ikona
    musiałaby być osobnym widżetem obok. Wcześniej tak właśnie było
    (`NaglowekAplikacji._ikona_statusu` sklejona przez `_para`) i przy
    barwionym napisie to działało: ikona i tekst leżały na tym samym,
    białym tle paska.

    Z chwilą, gdy napis dostał WŁASNE tło, ta sama konstrukcja zaczyna
    kłamać kształtem — ikona zostaje poza plakietką, na bieli paska, i
    czyta się jak osobny element, a nie jak część statusu. Wybór stał
    więc między dwiema wersjami: dołożyć widżet-oprawę na obie części
    albo zdjąć ikonę. Zdjęta, bo ikona nie niosła tu ani jednej
    informacji, której nie niesie KOLOR plakietki — a była trzecim
    miejscem, w którym stan trzeba było trzymać w zgodzie."""

    def __init__(self, parent: QWidget | None = None) -> None:
        # `EtykietaElidowana`, nie `QLabel`.
        #
        # Treść tej plakietki przychodzi z biegu programu
        # (`OknoGlowne` wstawia tu m.in. „Przełączanie na podmiot
        # 1122003017…"), a zwykły `QLabel` podaje minimum równe swojej
        # treści. Skutek był taki, że MINIMALNA szerokość okna rosła i
        # malała w trakcie pracy — patrz `styl.SZEROKOSC_STATUSU_MIN`.
        super().__init__(minimalna_szerokosc=styl.SZEROKOSC_STATUSU_MIN, parent=parent)
        self.setProperty("rola", "status")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        # Timer WŁASNY (dziecko tego widżetu), nie `QTimer.singleShot`.
        #
        # Pierwsza wersja używała `QTimer.singleShot(ms, lambda: ...)` i
        # wywracała trzy testy GUI komunikatem `libshiboken: Internal C++
        # object (StatusSynchronizacji) already deleted`: okno zamyka się
        # przed upływem trzech sekund, Qt kasuje stronę C++ widżetu, a
        # lambda przekazana do `singleShot` trzyma przy życiu wyłącznie
        # stronę pythonową i mimo to odpala się na zwłokach. To jest
        # dokładnie ta sama rodzina usterki, przed którą broni
        # `kontekst_powloki` — zaległe wywołanie do obiektu, który już nie
        # jest tym, czym był — tylko w miniaturze, wewnątrz jednego
        # widżetu.
        #
        # `QTimer(self)` jest dzieckiem widżetu, więc ginie razem z nim i
        # żaden `timeout` nie ma jak przyjść po śmierci. Przy okazji
        # znika potrzeba licznika pilnującego, czy wygaszenie dotyczy
        # jeszcze tego komunikatu, co je uzbroił: `_ustaw` zatrzymuje
        # timer przy KAŻDYM przejściu, więc odroczone wygaszenie nie ma
        # jak skasować komunikatu, który pojawił się w międzyczasie.
        self._wygaszacz = QTimer(self)
        self._wygaszacz.setSingleShot(True)
        self._wygaszacz.timeout.connect(self.bezczynny)

        self._przypiety: str | None = None
        self._stan = STAN_BEZCZYNNY
        self.bezczynny()

    # --- odczyt (dla testów i dla `zrzuty_gui.py`) ---

    def stan(self) -> str:
        return self._stan

    # --- przejścia ---

    def bezczynny(self) -> None:
        """Stan spoczynku — NIE pusty napis, patrz `STATUS_BEZCZYNNY`. Przypięte ostrzeżenie zostaje zamiast niego."""
        if self._przypiety is not None:
            self._ustaw(STAN_BLAD, self._przypiety)
            return
        self._ustaw(STAN_BEZCZYNNY, STATUS_BEZCZYNNY)

    def przypnij(self, tekst: str) -> None:
        """Ostrzeżenie, które zostaje na pasku do końca życia okna: komunikaty „gotowe” i spoczynek go nie zasłaniają.
        Praca (`pracuje`) i kolejny błąd (`blad`) mogą je zastąpić, ale spoczynek wraca do przypiętego."""
        self._przypiety = tekst
        self.blad(tekst)

    def pracuje(self, tekst: str) -> None:
        self._ustaw(STAN_PRACUJE, tekst)

    def gotowe(self, tekst: str, wygasnij_po_ms: int = WYGASNIECIE_GOTOWE_MS) -> None:
        if self._przypiety is not None:
            # Przypięte ostrzeżenie nie jest „gotowe”: sukces nie może go wymazać z paska.
            self.blad(self._przypiety)
            return
        self._ustaw(STAN_GOTOWE, tekst)
        if wygasnij_po_ms > 0:
            self._wygaszacz.start(wygasnij_po_ms)

    def blad(self, tekst: str) -> None:
        """Komunikat o błędzie NIE wygasa sam — patrz komentarz przy
        `WYGASNIECIE_GOTOWE_MS`."""
        self._ustaw(STAN_BLAD, tekst)

    # --- środek ---

    def _ustaw(self, stan: str, tekst: str) -> None:
        assert stan in STANY, f"nieznany stan statusu: {stan!r}"
        # Zatrzymanie PRZED zmianą stanu, bezwarunkowo — patrz komentarz
        # przy `_wygaszacz` w `__init__`.
        self._wygaszacz.stop()
        self._stan = stan
        self.setProperty("stan", stan)
        self.setText(tekst)
        _przemaluj(self)


#: Co ile milisekund pasek kopii przelicza wiek kopii („5 min temu”).
ODSWIEZENIE_WIEKU_KOPII_MS = 30_000

_STAN_PIGULKI_KOPII = {
    "swieza": STAN_ZAKONCZONO,
    "uwaga": STAN_WYMAGA_UWAGI,
    "odswiezanie": STAN_OCZEKUJE,
}


class PasekKopii(QWidget):
    """Pasek pod nagłówkiem okna pracującego na kopii ksiąg z serwera: pigułka
    z wiekiem kopii („Kopia z 14:05 (5 min temu)”, „Bez połączenia, tylko do
    odczytu: …”) i przycisk „Odśwież kopię”.

    Osobny pasek, a nie dopisek w nagłówku: nagłówek ma budżet szerokości
    liczony do piksela (patrz `NaglowekAplikacji`), a napis z wiekiem kopii
    jest długi. Okno z lokalną bazą ukrywa pasek, więc jego układ się nie
    zmienia. Wiek przelicza własny zegar (dziecko widżetu, jak w
    `StatusSynchronizacji`), bo „5 min temu” starzeje się bez zdarzeń z
    wątku. Przycisk emituje `odswiez_zadano`; decyzję o pobraniu podejmuje
    wątek okna, a pasek tylko blokuje przycisk na czas odświeżania."""

    odswiez_zadano = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._stan = StanKopii(pobrano=None)
        self._pigulka = PigulkaStanu(STAN_OCZEKUJE, "")
        self.przycisk_odswiez = QPushButton("Odśwież kopię")
        self.przycisk_odswiez.clicked.connect(self._klik)

        uklad = QHBoxLayout(self)
        uklad.setContentsMargins(styl.ODSTEP_L, styl.ODSTEP_XS, styl.ODSTEP_L, styl.ODSTEP_XS)
        uklad.setSpacing(styl.ODSTEP_S)
        uklad.addWidget(self._pigulka)
        uklad.addStretch(1)
        uklad.addWidget(self.przycisk_odswiez)

        self._zegar = QTimer(self)
        self._zegar.setInterval(ODSWIEZENIE_WIEKU_KOPII_MS)
        self._zegar.timeout.connect(self.przelicz_wiek)
        self._zegar.start()
        self.ustaw_stan(self._stan)

    def stan(self) -> StanKopii:
        return self._stan

    def tekst(self) -> str:
        return self._pigulka.tekst()

    def ustaw_stan(self, stan: StanKopii) -> None:
        self._stan = stan
        self.przelicz_wiek()

    def przelicz_wiek(self, teraz: datetime | None = None) -> None:
        """Przelicza napis z wiekiem kopii na chwilę `teraz` (domyślnie
        zegar systemowy)."""
        rodzaj, tekst = napis_pigulki(self._stan, teraz or datetime.now(UTC))
        self._pigulka.ustaw(_STAN_PIGULKI_KOPII[rodzaj], tekst)
        self._pigulka.setToolTip(self._stan.przyczyna)
        self.przycisk_odswiez.setEnabled(not self._stan.odswiezanie)

    def _klik(self) -> None:
        # Blokada do pierwszego stanu z wątku: drugi klik w trakcie pobierania
        # nie ma po co kolejkować kolejnego pobrania.
        self.przycisk_odswiez.setEnabled(False)
        self.odswiez_zadano.emit()


#: Napis awatara, gdy z podanej nazwy nie da się wyjąć ANI JEDNEJ litery.
#: Znak zapytania jest świadomy: awatar ma wtedy powiedzieć „nie wiem,
#: czyj to program", a nie pokazać wymyśloną literę. To ta sama reguła, co
#: „NIE WIADOMO" w `WYGLAD_KROKU` — brak danej nie ma prawa wyglądać jak
#: dana.
INICJALY_NIEZNANE = "?"


def inicjaly(nazwa: str, maks: int = 2) -> str:
    """Pierwsze litery pierwszych `maks` członów nazwy, wielkimi literami.

    Dzieli WYŁĄCZNIE po spacji i myślniku — nie po kropce. Powód jest
    zmierzony na tej firmie: `firma.nazwa` brzmi „Kowalski.example", więc
    podział po kropce dałby „DE", czyli inicjały z końcówki domeny.
    Jeden człon daje jedną literę i to jest poprawna odpowiedź.
    """
    czlony = [czlon for czlon in re.split(r"[\s\-]+", nazwa) if czlon[:1].isalpha()]
    if not czlony:
        return INICJALY_NIEZNANE
    return "".join(czlon[0].upper() for czlon in czlony[:maks])


class MenuUzytkownika(QToolButton):
    """Awatar z inicjałami + szewron; kliknięcie rozwija menu.

    ## Co ten awatar oznacza, a czego NIE oznacza

    W prawym rogu paska stoi kółko z
    inicjałami i szewronem — kształt, który w cudzych programach oznacza
    ZALOGOWANEGO użytkownika. Tutaj nie oznacza: program jest
    jednostanowiskowy, nie ma kont, nie ma logowania (`gui/logowanie.py`
    to log plikowy, nie uwierzytelnianie), a `Uprawnienia`
    są jawnie poza zakresem. Awatar oznacza więc WŁAŚCICIELA
    działalności — jedyną osobę, którą program zna z konfiguracji.

    Stąd czego w tym menu nie ma i nie będzie, dopóki nie ma kont:
    `Wyloguj`, `Zmień użytkownika`, `Mój profil`. Pozycja menu, która
    prowadzi donikąd, jest obietnicą funkcji, której nie ma — ta sama
    reguła, którą `okno_glowne.py` stosuje do pozycji nawigacji.

    ## Dlaczego `QToolButton`, a nie kółko + osobny przycisk szewronu

    Kółko i szewron to dwa kształty, ale JEDNA kontrolka
    o jednym zachowaniu: kliknięcie gdziekolwiek rozwija menu. Rozbicie
    jej na dwa widżety dałoby dwa cele kliknięcia robiące to samo i dwa
    miejsca do trzymania w zgodzie. `QToolButton` w trybie
    `InstantPopup` rysuje szewron sam, więc cały kształt wychodzi z
    jednego widżetu — kosztem tego, że przez szewron nie jest to koło,
    tylko zaokrąglony prostokąt. Kształt ustala arkusz
    (`QToolButton[rola="awatar"]`), nie ten moduł.
    """

    #: (klucz pozycji) — użytkownik wybrał pozycję menu. Znaczenie klucza
    #: należy do wołającego (`okno_glowne` mapuje je na ekrany); ten
    #: widżet kluczy nie interpretuje.
    pozycja_wybrana = Signal(str)

    def __init__(
        self,
        nazwa_osoby: str = "",
        pozycje: Sequence[tuple[str, str] | None] = (),
        parent: QWidget | None = None,
    ) -> None:
        """`pozycje` to `(klucz, etykieta)`; `None` w tym miejscu znaczy
        separator w menu."""
        super().__init__(parent)
        self.setProperty("rola", "awatar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(styl.SREDNICA_AWATARA)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        self._klucze: list[str] = []
        self.setMenu(QMenu(self))
        self.ustaw_pozycje(pozycje)
        self.ustaw_osobe(nazwa_osoby)

    def ustaw_pozycje(self, pozycje: Sequence[tuple[str, str] | None]) -> None:
        """Wymienia CAŁĄ zawartość menu.

        Osobno od konstruktora, bo pozycje zna dopiero `OknoGlowne` (to
        ono wie, jakie ekrany istnieją), a nagłówek buduje się wcześniej.
        Pozycje idą przez tę metodę, a nie przez argument konstruktora
        `NaglowekAplikacji`, również po to, żeby wpięcie z `okno_glowne`
        było jedną osobną linią."""
        menu = self.menu()
        menu.clear()
        self._klucze.clear()
        for pozycja in pozycje:
            if pozycja is None:
                menu.addSeparator()
                continue
            klucz, etykieta = pozycja
            akcja = menu.addAction(etykieta)
            akcja.setData(klucz)
            # `partial`, nie `lambda`: pętla domyka się po `klucz`, więc
            # `lambda: emit(klucz)` przypięłaby wszystkim akcjom OSTATNI
            # klucz. `*_` w `_wybrano` połyka `checked: bool`, który Qt
            # dokłada do `triggered`.
            akcja.triggered.connect(partial(self._wybrano, klucz))
            self._klucze.append(klucz)

    def _wybrano(self, klucz: str, *_: object) -> None:
        self.pozycja_wybrana.emit(klucz)

    def klucze(self) -> tuple[str, ...]:
        """Klucze pozycji w kolejności menu — dla testów i dla asercji
        `okno_glowne`, która sprawdza, czy każdy klucz wskazuje istniejący
        ekran (separatory pominięte)."""
        return tuple(self._klucze)

    def ustaw_osobe(self, nazwa: str) -> None:
        """Napis awatara to INICJAŁY, pełna nazwa idzie do podpowiedzi i
        do nazwy dostępnościowej — kółko na 36 px nie zmieści nazwiska, a
        ucięte nazwisko jest gorsze niż inicjały (ta sama decyzja, co
        przy etykiecie „Podmiot:" w `WyborPodmiotu`)."""
        self.setText(inicjaly(nazwa))
        self.setToolTip(nazwa)
        self.setAccessibleName(nazwa)


def pokaz_o_programie(
    rodzic: QWidget | None, wiersze: Sequence[tuple[str, str]]
) -> None:
    """Okno „O programie" — wyłącznie fakty, które program o sobie wie.

    Treść składa WOŁAJĄCY (`okno_glowne`), bo to on zna konfigurację;
    ten moduł zna tylko formę. `QMessageBox.about` zamiast własnego
    dialogu, bo to jedno okno bez ani jednej decyzji do podjęcia — a
    zapadka testowa (`tests/conftest.py::zapadka_okien_bledu`) łata tę
    metodę razem z pozostałymi statycznymi metodami `QMessageBox`, więc
    bieg bezekranowy nie zawiśnie na nim.
    """
    tresc = "\n".join(f"{etykieta}: {wartosc}" for etykieta, wartosc in wiersze)
    QMessageBox.about(rodzic, "O programie", tresc)


#: Trzy zdania paska stanu. Rozdzielone, bo mówią trzy RÓŻNE rzeczy i
#: mylenie ich jest dokładnie tym błędem, przed którym broni się reszta
#: programu: „nie wiem" nie ma prawa wyglądać jak „sprawdzone".
STOPKA_WCZYTYWANIE = "Dane: wczytywanie…"
STOPKA_BLAD = "Dane nieaktualne — ostatni odczyt się nie powiódł"
#: `strftime` paska stanu („Dane na dzień 08.03.2026, 09:45"), z dnia i
#: miesiąca dwucyfrowego,
#: bo mieszanie „8.09" z „18.09" w jednym pasku czyta się gorzej niż
#: konsekwentne „08.09".
STOPKA_FORMAT_CHWILI = "%d.%m.%Y, %H:%M"


class StopkaOkna(QWidget):
    """Pasek stanu na dole okna — jedno pole: kiedy dane były wczytane.

    ## Czego w stopce NIE MA i dlaczego

    Stopka nie ma pól „Źródło" ani „KSeF: połączono":

    - **„Źródło"** — program ma jedno źródło danych ekranów (lokalna baza
      przez `WatekBazy`) i nie ma drugiego, z którym miałoby się
      synchronizować. Pole, które zawsze pokazuje tę samą wartość, nie
      jest polem, tylko napisem.
    - **„KSeF TEST: połączono"** — program NIE WIE, czy jest połączony,
      dopóki czegoś do KSeF nie wyśle; zna wyłącznie ŚRODOWISKO z
      konfiguracji, a to pokazuje już dwa razy (plakietka w nagłówku i
      `PasekSrodowiska`). Dopisanie tu słowa „połączono" byłoby
      twierdzeniem o stanie łącza wyprowadzonym z pliku konfiguracyjnego.

    ## Dlaczego trzy stany, a nie sam napis z datą

    Program nie zna daty danych przed powrotem wątku roboczego, a po nieudanym odczycie
    nie zna jej wcale — i wtedy data sprzed błędu jest gorsza niż jej
    brak, bo twierdzi, że pokazane dane są z tamtej chwili. Stąd
    `wczytywanie` / `wczytano` / `nie_udalo_sie`, malowane
    ikoną i kolorem z `WYGLAD_KROKU`, czyli z tego samego słownika, co
    pigułki stanu — żeby „nie wiadomo" w stopce wyglądało tak samo jak
    „nie wiadomo" na ekranie.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("rola", "stopka")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(styl.WYSOKOSC_STOPKI)

        self._ikona = QLabel()
        self._tekst = QLabel()
        self._tekst.setProperty("rola", "stopka-pole")

        uklad = QHBoxLayout(self)
        uklad.setContentsMargins(styl.ODSTEP_S, 0, styl.ODSTEP_S, 0)
        uklad.setSpacing(styl.ODSTEP_XS)
        uklad.addWidget(self._ikona)
        uklad.addWidget(self._tekst)
        uklad.addStretch(1)

        self._stan = STAN_NIEZNANY
        self.wczytywanie()

    # --- odczyt (dla testów i dla `zrzuty_gui.py`) ---

    def stan(self) -> str:
        return self._stan

    def tekst(self) -> str:
        return self._tekst.text()

    # --- przejścia ---

    def wczytywanie(self) -> None:
        self._ustaw(STAN_NIEZNANY, STOPKA_WCZYTYWANIE)

    def wczytano(self, chwila: datetime | None = None) -> None:
        """`chwila` ze strefą (np. `datetime(..., tzinfo=UTC)`); `None` znaczy „teraz".
        Datę pokazuje w czasie polskim, tą samą funkcją co Historia (`czas_w_polsce`),
        a nie w strefie systemu: na serwerze z UTC stopka pokazywałaby godzinę o jedną
        albo dwie za wczesną. Zegar jest argumentem, a nie wywołaniem w środku, żeby
        test mierzył FORMAT i STAN, a nie to, która jest godzina."""
        kiedy = chwila if chwila is not None else datetime.now(UTC)
        polski = czas_w_polsce(kiedy.isoformat())
        self._ustaw(
            STAN_ZAKONCZONO, f"Dane na dzień {polski.strftime(STOPKA_FORMAT_CHWILI)}"
        )

    def nie_udalo_sie(self) -> None:
        self._ustaw(STAN_ZABLOKOWANE, STOPKA_BLAD)

    # --- środek ---

    def _ustaw(self, stan: str, tekst: str) -> None:
        assert stan in STANY_KROKU, f"nieznany stan stopki: {stan!r}"
        nazwa_ikony, kolor, _ = WYGLAD_KROKU[stan]
        self._stan = stan
        self._tekst.setProperty("stan", stan)
        self._tekst.setText(tekst)
        self._ikona.setPixmap(
            ikony.piktogram(nazwa_ikony, kolor, styl.ROZMIAR_IKONY_MALEJ)
        )
        _przemaluj(self._tekst)


class NaglowekAplikacji(QWidget):
    """Pasek nad całą treścią okna: nazwa firmy, wybór podmiotu, wybór
    roku, plakietka środowiska KSeF, status synchronizacji, menu pod
    awatarem.

    Wysokość STAŁA (`QSizePolicy.Fixed` w pionie) — z tego samego powodu,
    dla którego ma ją `PasekSrodowiska`: układ pionowy okna oddawał wolne
    miejsce paskowi, gdy ekran pod nim miał krótką treść, i pasek puchł
    do kilkuset pikseli.

    ## Czego w pasku NIE MA i dlaczego

    Dwóch rzeczy, których program nie zna:

    - **Selektora MIESIĄCA.** Aplikacja nie ma
      ogólnego pojęcia „bieżący miesiąc": `StanAplikacji` trzyma ROK
      (`rok_podatkowy`), a miesiąc jest polem POSZCZEGÓLNYCH ekranów
      rozliczenia, każdego z osobna. Kontrolka miesiąca w pasku byłaby
      kontrolką, której nikt nie czyta — czyli obietnicą, że przełączenie
      coś zmieni, gdy nie zmienia nic. Zamiast niej stoi tu selektor
      roku, wpięty w `StanAplikacji.rok_podatkowy`, czyli w stan, który
      `OknoGlowne._odswiez_dane` naprawdę czyta.
    - **Dzwonka z licznikiem powiadomień.** Program nie ma kolejki
      powiadomień; liczba w kółku musiałaby być albo zmyślona, albo
      policzona z danych Pulpitu, których pasek nie widzi. Te same
      pozycje pokazuje uczciwie kolumna „Wymaga uwagi" na Pulpicie —
      tam, gdzie da się przy nich napisać, czego dotyczą. Pełne
      uzasadnienie stoi w docstringu MODUŁU.

    Awatar natomiast JEST — `MenuUzytkownika`, na prawo od statusu. Co
    oznacza i czego w jego menu celowo nie ma, mówi docstring tamtej klasy.

    ## Szerokość paska: cel 1180 px

    Pasek ma się zmieścić w oknie szerokim na 1180 px bez ucinania NIP-u.
    Gdy pasek wymusza większą minimalną szerokość okna, Qt przy 1180 px
    musi coś poświęcić i poświęca koniec pozycji listy podmiotów, czyli
    NIP. Pomiar `minimumSizeHint` trzeba robić Z NAŁOŻONYM ARKUSZEM, bo
    ograniczenia szerokości żyją w `styl.qss`. Zasady, które trzymają
    pasek w celu:

    1. **Marka** nie dyktuje minimum — `EtykietaElidowana` trzyma je na
       `SZEROKOSC_MARKI_MIN` (56 px), a pełną nazwę oddaje w podpowiedzi.
       Nazwa i tak stoi w tytule okna oraz na liście podmiotów obok;
       ustępuje ten, kto powtarza.
    2. **Lista podmiotów** ma minimum `SZEROKOSC_SELEKTORA_PODMIOTU`
       (220) i WSPÓŁCZYNNIK ROZCIĄGANIA. Przy szerokim oknie pokazuje
       pełną pozycję, przy wąskim skraca się sama — a że NIP stoi na
       początku etykiety (formatu pilnuje `test_gui_przelacznik_podmiotu`),
       ucina się ogon nazwy, nigdy identyfikator. Pełny napis
       „NIP 1122003017 — " zajmuje 221 px.
    3. **Selektor roku** ma minimum `SZEROKOSC_SELEKTORA_OKRESU` (96), tyle,
       ile potrzebuje napis „Rok 2031".
    4. **Odstęp między grupami** to `ODSTEP_S`. Przy dziesięciu
       elementach `ODSTEP_L` kosztowałby 144 px; grupy rozdzielają
       kreski i sklejenia `_para`, nie odstęp.
    5. **Status synchronizacji** ma własne minimum
       (`styl.SZEROKOSC_STATUSU_MIN`) i skracanie, bo jego treść
       przychodzi z BIEGU programu i bez tego minimalna szerokość okna
       zmieniałaby się w trakcie pracy.
    6. **Pigułka formy prawnej** nie ma ikony i używa skrótu: „sp. z
       o.o." zamiast „spółka z o.o.".

    Wynik: **1152 px** dla paska, **1165 px** dla całego okna na
    wszystkich 28 ekranach. Pilnują tego
    `test_pasek_gorny_miesci_sie_w_1180`,
    `test_dluzsza_nazwa_firmy_nie_rozpycha_paska`,
    `test_dlugi_komunikat_statusu_nie_rozpycha_paska`.

    WYSOKOŚĆ to osobna sprawa: przy oknie 820 px stos ekranów
    dostaje 681 px, a najwyższy ekran (`EkranRozliczenieRoczne`)
    potrzebuje 830. To jest dług ekranów, nie powłoki — wysokości
    powłoki (70 / 30 / 34) nie ma z czego uciąć."""

    #: Przekazane 1:1 z `WyborPodmiotu` — okno podpina się pod nagłówek,
    #: nie musi wiedzieć, że wewnątrz jest osobny komponent.
    podmiot_wybrany = Signal(str)
    #: (rok) — użytkownik zmienił rok podatkowy w pasku. Ten sam ładunek,
    #: co `screens.ustawienia.EkranUstawienia.rok_zmieniony`; oba
    #: prowadzą do tego samego `StanAplikacji.rok_podatkowy`, więc
    #: `OknoGlowne` musi trzymać je zsynchronizowane.
    rok_zmieniony = Signal(int)

    def __init__(
        self,
        nazwa_firmy: str,
        podmioty: Sequence[tuple[str, str]],
        srodowisko: str = "test",
        rok: int | None = None,
        rok_rozpoczecia: int | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("rola", "naglowek")
        # Patrz docstring modułu, sekcja o `WA_StyledBackground`.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(styl.WYSOKOSC_NAGLOWKA)

        # Kafelek ze znakiem aplikacji — rysowany kodem, nie skalowany z
        # bitmapy; uzasadnienie w `zasoby.znak_aplikacji`.
        self._znak = QLabel()
        self._znak.setProperty("rola", "znak")
        self._znak.setPixmap(zasoby.znak_aplikacji())
        self._znak.setFixedSize(styl.SREDNICA_ZNAKU, styl.SREDNICA_ZNAKU)

        self._nazwa = EtykietaElidowana(nazwa_firmy, styl.SZEROKOSC_MARKI_MIN)
        self._nazwa.setProperty("rola", "marka")

        # Pigułka formy prawnej — puste dopóki `ustaw_forme_prawna` nie
        # poda wartości. JDG i spółka pokazują właściwą nawigację i FORMĘ
        # PRAWNĄ — bez pigułki forma prawna nie byłaby widoczna nigdzie,
        # mimo że nawigacja się po niej rozgałęzia.
        #
        # Świadomie NIE idzie to do etykiety pozycji na liście podmiotów:
        # jej format („NIP … — nazwa") jest przybity testem
        # `test_gui_przelacznik_podmiotu`, a dokładanie tam trzeciego
        # członu zabrałoby miejsce właśnie temu, co lista ma nieść.
        self.pigulka_formy = PigulkaStanu(STAN_OCZEKUJE)
        self.pigulka_formy.setVisible(False)

        self.wybor_podmiotu = WyborPodmiotu(podmioty)
        self.wybor_podmiotu.podmiot_wybrany.connect(self.podmiot_wybrany)

        self.wybor_roku = QSpinBox()
        self.wybor_roku.setProperty("rola", "okres")
        # Bez strzałek krokowych: rok zmienia się klawiaturą (strzałki,
        # Page Up/Down, wpisanie wprost) i kółkiem myszy, a `QSpinBox`
        # obsługuje to bez przycisków. Znika tylko cel do klikania.
        self.wybor_roku.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        # Dolna granica zależy od roku, który pasek ma pokazać, i od roku rozpoczęcia działalności: firma
        # zaczęta przed 2020 musi móc wybrać swój rok (C090#1). Ten sam zakres ma
        # `EkranUstawienia._selektor_roku`, bo dwa selektory tej samej wartości z różnymi zakresami
        # to pierwszy krok do roku, który da się ustawić w jednym miejscu, a w drugim już nie.
        rok_poczatkowy = rok if rok is not None else 2026
        self.wybor_roku.setRange(dolna_granica_roku(rok_poczatkowy, rok_rozpoczecia), 2100)
        # Przedrostek „Rok " ZDJĘTY — mierzony koszt 52 px, a
        # niesiona informacja zerowa: tuż obok, sklejona z tym polem przez
        # `_para`, stoi ikona kalendarza, która mówi dokładnie to samo.
        # Słowo i piktogram powtarzały jeden komunikat w pasku, w którym
        # brakowało miejsca na NIP.
        #
        # Dla czytnika ekranu piktogram nie mówi nic, więc znaczenie
        # przechodzi tam, gdzie czytnik je znajdzie — do nazwy
        # dostępnościowej i podpowiedzi. Ubywa napisu, nie znaczenia.
        self.wybor_roku.setAccessibleName("Rok obrachunkowy")
        self.wybor_roku.setToolTip("Rok obrachunkowy")
        self.wybor_roku.setValue(rok_poczatkowy)
        self.wybor_roku.valueChanged.connect(self.rok_zmieniony)

        self._ikona_okresu = QLabel()
        self._ikona_okresu.setPixmap(
            ikony.piktogram("kalendarz", styl.TEKST_DRUGORZEDNY)
        )

        self.pigulka_srodowiska = PigulkaStanu()
        self.ustaw_srodowisko(srodowisko)

        # Bez osobnej ikony przy statusie — status jest
        # plakietką z własnym tłem i ikona sklejona z zewnątrz leżałaby
        # poza nią. Pełne uzasadnienie w docstringu `StatusSynchronizacji`.
        self.status = StatusSynchronizacji()

        # Awatar startuje z nazwą FIRMY i pustym menu; kto naprawdę jest
        # właścicielem i co ma być w menu, wie dopiero `OknoGlowne`
        # (`ustaw_osobe`, `menu_uzytkownika.ustaw_pozycje`). Ten pasek nie
        # dostaje konfiguracji i nie ma jej dostać — patrz komentarz przy
        # budowie `NaglowekAplikacji` w `okno_glowne.py`.
        self.menu_uzytkownika = MenuUzytkownika(nazwa_firmy)

        uklad = QHBoxLayout(self)
        uklad.setContentsMargins(
            styl.ODSTEP_L, styl.ODSTEP_S, styl.ODSTEP_L, styl.ODSTEP_S
        )
        # Odstęp MIĘDZY grupami paska: `ODSTEP_S`, nie `ODSTEP_L`.
        #
        # Pasek ma dziesięć elementów, więc każdy piksel odstępu kosztuje
        # go dziewięć. Przy `ODSTEP_L` samo powietrze zjadało 144 px z
        # 1222 px minimum — a właśnie ta nadwyżka trzymała okno powyżej
        # celu 1180 px i to ona kończyła się ucinaniem NIP-u na liście
        # podmiotów. Po zejściu do `ODSTEP_S` minimum spada o 72 px.
        #
        # Grupy pozostają czytelne, bo rozdzielają je RZECZY, nie air:
        # dwie kreski (`separator`) i sklejone `_para` o odstępie
        # wewnętrznym `ODSTEP_XS` — 8 px między grupami wobec 4 px
        # wewnątrz grupy dalej daje dwukrotność, czyli tę samą hierarchię
        # co 16 wobec 4, tylko taniej. Rytm 8 px zachowany.
        uklad.setSpacing(styl.ODSTEP_S)
        uklad.addLayout(_para(self._znak, self._nazwa))
        uklad.addWidget(self.pigulka_formy)
        # Współczynnik rozciągania na liście podmiotów, nie na
        # rozpychaczu: to ona ma zjadać całe wolne miejsce paska, bo to
        # ona ma najdłuższą treść (NIP + nazwa). Przy oknie 1672 px
        # rozpycha się do pełnej pozycji, przy 1180 chudnie do
        # `SZEROKOSC_SELEKTORA_PODMIOTU` i skraca etykietę sama — NIP
        # stoi na jej początku, więc znika ogon nazwy, nie identyfikator.
        uklad.addWidget(self.wybor_podmiotu, 1)
        uklad.addWidget(separator(poziomy=False))
        # Ikona sklejona ze swoją kontrolką, nie postawiona obok jak
        # osobny element paska. Dwa powody:
        #
        # 1. Ikona należy do kontrolki — kalendarz dotyka ramki selektora
        #    okresu, chmurka dotyka napisu o synchronizacji; nie stoją w
        #    tym samym rytmie co odstępy MIĘDZY grupami.
        # 2. Odstęp `ODSTEP_L` po obu stronach każdej z dwóch ikon
        #    kosztowałby pasek 24 px, a pasek jest ciasny: to z niego
        #    ucinana byłaby końcówka NIP-u na liście podmiotów (patrz
        #    docstring klasy, „Szerokość paska").
        uklad.addLayout(_para(self._ikona_okresu, self.wybor_roku))
        uklad.addWidget(self.pigulka_srodowiska)
        # Rozpychacza nie ma. Wolne miejsce paska
        # bierze lista podmiotów (współczynnik wyżej), bo ona ma co
        # z nim zrobić — rozpychacz oddawał je pustce między plakietką
        # środowiska a statusem.
        uklad.addWidget(self.status)
        # Kreska przed awatarem — tak jak na makiecie `10`, gdzie oddziela
        # blok statusu od bloku osoby.
        uklad.addWidget(separator(poziomy=False))
        uklad.addWidget(self.menu_uzytkownika)

    def ustaw_nazwe_firmy(self, nazwa: str) -> None:
        self._nazwa.ustaw_tekst(nazwa)

    def ustaw_forme_prawna(self, forma: str) -> None:
        """Pokazuje formę prawną bieżącego podmiotu (brama 6).

        `forma` to wartość `Konfiguracja.forma_prawna` (`"jdg"` albo
        `"sp_zoo"`), a nie gotowa etykieta — przekład na napis dla
        człowieka należy do `ETYKIETY_FORM_PRAWNYCH`, żeby był jeden.
        Nieznana wartość pokazuje się SUROWA zamiast chować pigułkę: jeśli
        w `config.toml` stoi forma, której program nie zna, to jest to
        rzecz do zobaczenia, a nie do przemilczenia."""
        if not forma:
            self.pigulka_formy.setVisible(False)
            return
        # `STAN_OCZEKUJE` wybiera tu wyłącznie KOLOR — neutralną
        # powierzchnię z szarym napisem. Forma prawna nie jest stanem i
        # nie ma prawa wziąć barwy znaczącej: zielona czy bursztynowa
        # plakietka mówiłaby o kondycji podmiotu, a mówi o jego formie.
        # `nazwa_ikony=None` — uzasadnienie w `PigulkaStanu.ustaw`.
        self.pigulka_formy.ustaw(
            STAN_OCZEKUJE, ETYKIETY_FORM_PRAWNYCH.get(forma, forma), None
        )
        self.pigulka_formy.setVisible(True)

    def ustaw_osobe(self, nazwa: str) -> None:
        """Kogo pokazuje awatar. Osobno od `ustaw_nazwe_firmy`, bo to dwie
        różne rzeczy: marka jest firmą, awatar jest człowiekiem (patrz
        `MenuUzytkownika`) — i dopiero brak imienia w konfiguracji każe im
        pokazywać to samo."""
        self.menu_uzytkownika.ustaw_osobe(nazwa)

    def ustaw_rok(self, rok: int) -> None:
        """Ustawia rok BEZ emitowania `rok_zmieniony` — dla synchronizacji
        z drugim selektorem (`EkranUstawienia`). Bez blokady sygnału oba
        selektory odbijałyby zmianę w kółko."""
        poprzednio = self.wybor_roku.blockSignals(True)
        try:
            self.wybor_roku.setValue(rok)
        finally:
            self.wybor_roku.blockSignals(poprzednio)

    def ustaw_srodowisko(self, srodowisko: str) -> None:
        """Plakietka środowiska KSeF. NIE zastępuje `PasekSrodowiska` —
        patrz docstring `pasek_srodowiska.py`, sekcja o tym, dlaczego
        pasek zostaje."""
        if srodowisko == "prod":
            self.pigulka_srodowiska.ustaw(STAN_ZABLOKOWANE, "KSeF PRODUKCJA", "blad")
        else:
            self.pigulka_srodowiska.ustaw(
                STAN_ZAKONCZONO, f"KSeF {srodowisko.upper()}", "sukces"
            )
