"""Powłoka okna: nagłówek z wyborem podmiotu, JEDEN komponent statusu
synchronizacji i klocki nagłówka. Menu programu (pozycje i zakładki) to `szkielet.MenuGlowne`
i `szkielet.PasekZakladek`, a tabela pozycji to `uslugi.nawigacja`.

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

from collections.abc import Sequence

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
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionComboBox,
    QStyleOptionViewItem,
    QStylePainter,
    QTableView,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.gui import ikony, styl, zasoby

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

    Nie buduj tytułu jako `QLabel("<h2>…</h2>")`. Tekst bogaty bierze stopień
    pisma z reguł Qt dla HTML (mnożnik kroju aplikacji), a nie z tokenu
    `ROZMIAR_TYTULU_EKRANU`, i dokłada własne marginesy akapitu. Tytuł ma wtedy
    dwa źródła rozmiaru zamiast jednego.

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
    (`ROZMIAR_TYTULU_EKRANU`) stoi szara linia w stopniu bazowym
    (`ROZMIAR_BAZOWY`); etykieta BEZ ROLI wyglądałaby tak, jak akurat odziedziczyła.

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
    napis wysoki na `ROZMIAR_DROBNY` (13 px) w pasku pełnym innych napisów
    ginie, plakietka wysoka na `WYSOKOSC_PIGULKI` (30 px) nie ginie.
    Kształt daje arkusz (`QLabel[rola="status"]`), ten moduł go nie zna.

    ## Dlaczego pigułka NIE ma ikony

    Ikona obok napisu w plakietce wymagałaby drugiego widżetu: `QLabel`
    umie pokazać ALBO tekst, ALBO piksmapę — nie oba naraz — więc ikona
    musiałaby być osobnym widżetem obok. Wcześniej ikona leżała obok napisu na tym samym
    białym tle, co działało, dopóki napis nie miał własnego koloru.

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
        #: Data danych w podpowiedzi spoczynku. Ustawiana PRZED pierwszym `bezczynny()` poniżej.
        self._podpowiedz_spoczynku = ""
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
        # Podpowiedź z komunikatem zostaje komunikatem; w spoczynku wraca data danych (`setText` zdejmuje ją sam).
        if stan == STAN_BEZCZYNNY and self._podpowiedz_spoczynku:
            self.setToolTip(self._podpowiedz_spoczynku)

    def ustaw_podpowiedz_spoczynku(self, tekst: str) -> None:
        """Data danych, którą pasek pokazuje w podpowiedzi w spoczynku. Komunikat ma w podpowiedzi swoją
        treść, a po wygaśnięciu wraca ta data. Samo `setText` kasuje podpowiedź przy każdym komunikacie."""
        self._podpowiedz_spoczynku = tekst
        if self.stan() == STAN_BEZCZYNNY:
            self.setToolTip(tekst)


#: Co ile milisekund pasek kopii przelicza wiek kopii („5 min temu”).
ODSWIEZENIE_WIEKU_KOPII_MS = 30_000

_STAN_PIGULKI_KOPII = {
    "swieza": STAN_ZAKONCZONO,
    "uwaga": STAN_WYMAGA_UWAGI,
    "odswiezanie": STAN_OCZEKUJE,
}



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
