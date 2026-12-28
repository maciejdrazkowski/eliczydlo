"""Kontekst powłoki: w czyim imieniu program pracuje TERAZ i co z tego,
co jeszcze leci z wątku bazy, wolno jeszcze pokazać.

## Problem, który ten moduł rozwiązuje

Program czyta bazę WYŁĄCZNIE w wątku roboczym (`gui.watek_bazy`), a
odpowiedź wraca sygnałem `wynik_gotowy(id_polecenia, wynik)` — czyli
z opóźnieniem i bez żadnej informacji o tym, czy pytanie jest jeszcze
aktualne. Dopóki podmiot jest jeden, to nie boli. W chwili, w której
użytkownik przełączy podmiot w nagłówku, powstaje pułapka wątkowa:

    1. ekran zleca „daj księgę za 2026" dla podmiotu A,
    2. wątek bazy zaczyna czytać,
    3. użytkownik przełącza podmiot na B — ekran czyści się i zleca to
       samo pytanie dla B,
    4. wraca odpowiedź z kroku 1 (dane podmiotu A) i wpada do ekranu,
       który pokazuje już podmiot B.

Skutek: **na ekranie opisanym jako podmiot B leżą liczby podmiotu A.**
W programie księgowym to nie jest usterka kosmetyczna — to cudza księga
pokazana pod cudzą nazwą. Qt nie ma na to żadnego wbudowanego
mechanizmu: `disconnect` nie usuwa zdarzeń już wrzuconych do kolejki
wątku interfejsu (dokładnie ten sam mechanizm opisuje `PomostZadan` w
`src/tests/conftest.py`, gdzie zaległe wywołanie po `disconnect`
wywracało proces).

## Rozwiązanie: rewizja i znakowanie zleceń

Powłoka trzyma licznik `rewizja`, zwiększany przy KAŻDEJ zmianie
podmiotu. Zlecenie wysłane przez `wyslij` zapamiętuje rewizję, w
której powstało. Odbiorca odpowiedzi pyta `przyjmij(id_polecenia)`
i milczy, gdy odpowiedź pochodzi sprzed przełączenia.

Dlaczego rewizja jest zapamiętywana OBOK `id_polecenia`, a nie doklejana
do niego: `id_polecenia` jest jednocześnie kluczem własności w
`RouterBledow` (`zarejestruj`), a ten z założenia zostaje bez zmian
. Gdyby
identyfikator niósł numer rewizji, po pierwszym przełączeniu podmiotu
żaden błąd nie trafiłby już do właściciela ekranu, tylko do odbiorcy
ostatniej instancji — czyli naprawa jednej usterki wyprodukowałaby
drugą.

Nieznane `id_polecenia` (takie, którego powłoka nie wysyłała)
`przyjmij` uznaje za AKTUALNE. To jest decyzja, nie przeoczenie:
powłoka ręczy wyłącznie za zlecenia, które sama wysłała, a milczące
wyrzucanie cudzych odpowiedzi byłoby dokładnie tą ciszą, przed którą
broni się `RouterBledow` — gorszą od nadmiaru. Ekran, który chce tej
ochrony, ma wysyłać przez `wyslij`.

## Dlaczego KOLEJKA rewizji, a nie jedna liczba na identyfikator

Pierwsza wersja trzymała `id_polecenia -> rewizja` (jedna liczba) i była
BŁĘDNA — złapał to test integracyjny powłoki, w scenariuszu, który ten
moduł opisuje jako powód swojego istnienia. Mechanizm awarii:

    1. okno zleca „daj księgę" jako `"ksiega"` w rewizji 0,
    2. użytkownik przełącza podmiot; `podmiot_zmieniony` leci
       SYNCHRONICZNIE, więc `OknoGlowne._podmiot_zmieniony` odświeża dane
       jeszcze wewnątrz `przelacz_podmiot` i zleca `"ksiega"` PONOWNIE,
       już w rewizji 1,
    3. drugie zlecenie NADPISUJE wpis mapy: `{"ksiega": 1}`,
    4. wraca zaległa odpowiedź z kroku 1 — a mapa mówi już „rewizja 1",
       więc porównanie wychodzi na równe i odpowiedź podmiotu A wchodzi
       na ekran podmiotu B.

Czyli dokładnie ta usterka, przed którą moduł miał bronić, przechodziła
przez środek jego własnej zapadki. Identyfikator polecenia jest stałą
(`"ksiega"`), a nie numerem jednego wywołania, więc jedna liczba nie ma
prawa opisywać dwóch zleceń w locie naraz.

Poprawka: pod każdym `id_polecenia` leży KOLEJKA rewizji — `wyslij`
dopisuje na koniec, `przyjmij` zdejmuje z początku. Jest to poprawne,
bo `WatekBazy` zdejmuje zadania z jednej kolejki po kolei i na każde
emituje DOKŁADNIE JEDEN sygnał (`wynik_gotowy` albo `blad`, nigdy oba,
nigdy żadnego), a Qt zachowuje kolejność zdarzeń kolejkowanych do tego
samego odbiorcy. N-ta odpowiedź o danym identyfikatorze odpowiada więc
N-temu zleceniu i kolejka FIFO wiąże je bezbłędnie.

Konsekwencja dla wołającego: `przyjmij` **zużywa** jedną pozycję z
kolejki, więc wolno je wywołać dokładnie RAZ na jedną odebraną
odpowiedź. Stąd nazwa — `aktualne` brzmiałoby jak pytanie bez skutku
ubocznego i kusiło do wywołania dwa razy „dla pewności", co rozjechałoby
kolejkę.

## Czego ten moduł NIE robi

Nie otwiera drugiej bazy i nie wie, skąd biorą się podmioty — dziś jest
jeden (`config.toml [firma] nip`), a rozstrzygnięcie „`entity_id` czy
baza per podmiot" jest otwarte. Ten moduł jest miejscem,
w które ta decyzja się wepnie, i istnieje TERAZ właśnie po to, żeby
wpięcie kosztowało jeden plik zamiast dziesięciu ekranów.
"""

from __future__ import annotations

from collections import deque
from typing import Any, Callable, Protocol

from PySide6.QtCore import QObject, Signal

from eliczydlo.core.kontekst import Kontekst, ZrodloPolecenia
from eliczydlo.klienci.polecenia import ZAPISY_OKNA


class Zleceniodawca(Protocol):
    """Kształt `gui.watek_bazy.WatekBazy` widziany przez powłokę —
    jedyna metoda, której `KontekstPowloki` używa.

    Protokół zamiast importu `WatekBazy`: powłoka nie potrzebuje wiedzieć
    nic o wątku, bazie ani kolejce, a test rewizji może podstawić
    kilkulinijkową atrapę zamiast stawiać prawdziwy wątek z prawdziwym
    plikiem bazy — czyli sprawdzać unieważnianie odpowiedzi bez
    czekania na wejście/wyjście dysku."""

    def wykonaj(
        self,
        id_zadania: object,
        polecenie: Callable[..., Any],
        *args: Any,
        opis: str = "",
        **kwargs: Any,
    ) -> None: ...


class KontekstPowloki(QObject):
    """Jedno źródło prawdy o aktualnym podmiocie w warstwie interfejsu.

    `QObject`, bo emituje sygnał — ekrany i nagłówek podpinają się pod
    `podmiot_zmieniony` zamiast odpytywać powłokę w pętli."""

    #: (entity_id) — podmiot FAKTYCZNIE się zmienił i rewizja została
    #: podbita. Ponowny wybór tego samego podmiotu sygnału NIE emituje
    #: (patrz `przelacz_podmiot`), więc odbiorca nie musi się bronić
    #: przed zbędnym przeładowaniem wszystkich ekranów.
    podmiot_zmieniony = Signal(str)
    #: Kopia danych z serwera została zastąpiona bez zmiany podmiotu (`WatekZdalny.kopia_odswiezona`).
    #: Ekrany się nie czyszczą; ekran, który ma co czytać z kopii, czyta od nowa (`PowlokaEkranu`).
    kopia_odswiezona = Signal()
    #: Ekran zapisał dane (wpis, zapis, usunięcie): okno odświeża Pulpit i widoczny ekran.
    dane_zapisane = Signal()

    def __init__(self, entity_id: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._entity_id = entity_id
        self._rewizja = 0
        #: `id_polecenia -> kolejka rewizji zleceń, które jeszcze nie
        #: wróciły` (FIFO: `wyslij` dopisuje na koniec, `przyjmij`
        #: zdejmuje z początku). Kolejka, nie pojedyncza liczba — patrz
        #: docstring modułu, sekcja "Dlaczego KOLEJKA rewizji".
        self._rewizje_w_locie: dict[object, deque[int]] = {}
        #: Identyfikatory zleceń zapisu w locie: po ich udanej odpowiedzi idzie `dane_zapisane`.
        self._zapisy_w_locie: dict[object, deque[bool]] = {}

    # --- stan ---

    @property
    def entity_id(self) -> str:
        """NIP podmiotu, w którego imieniu program aktualnie pracuje —
        ta sama wartość, która trafia do `Kontekst.entity_id` koperty
        i którą warstwa usług porównuje z wierszem `podmiot`."""
        return self._entity_id

    @property
    def rewizja(self) -> int:
        """Licznik przełączeń podmiotu. Zaczyna od 0 i rośnie o 1 przy
        każdej FAKTYCZNEJ zmianie — nigdy nie maleje i nigdy nie wraca do
        wartości już użytej, więc zaległa odpowiedź nie ma jak trafić
        przypadkiem w zgodną rewizję."""
        return self._rewizja

    def przelacz_podmiot(self, entity_id: str) -> bool:
        """Zmienia podmiot, podbija rewizję i emituje `podmiot_zmieniony`.

        Zwraca `False` i nie robi nic, gdy podmiot się nie zmienił —
        wybór tej samej pozycji na liście nagłówka nie jest zdarzeniem i
        nie ma powodu unieważniać przez to trwających zapytań."""
        if entity_id == self._entity_id:
            return False
        self._entity_id = entity_id
        self._rewizja += 1
        self.podmiot_zmieniony.emit(entity_id)
        return True

    # --- zlecenia do wątku bazy ---

    def wyslij(
        self,
        watek: Zleceniodawca,
        id_polecenia: object,
        polecenie: Callable[..., Any],
        *args: Any,
        opis: str = "",
        **kwargs: Any,
    ) -> None:
        """Zamiennik `watek.wykonaj` dla kodu objętego powłoką.

        Robi dokładnie to samo, co `wykonaj`, plus zapamiętuje rewizję —
        i to zapamiętanie jest jedynym powodem istnienia tej metody.
        Sygnatura jest celowo identyczna (z `watek` jako pierwszym
        argumentem), żeby migracja istniejącego ekranu była podmianą
        `self._watek.wykonaj(` na `self._kontekst.wyslij(self._watek, `
        i niczym więcej."""
        self._rewizje_w_locie.setdefault(id_polecenia, deque()).append(self._rewizja)
        self._zapisy_w_locie.setdefault(id_polecenia, deque()).append(
            getattr(polecenie, "__name__", "") in ZAPISY_OKNA
        )
        watek.wykonaj(id_polecenia, polecenie, *args, opis=opis, **kwargs)

    def przyjmij(self, id_polecenia: object) -> bool:
        """Czy JEDNĄ właśnie odebraną odpowiedź na to polecenie wolno
        pokazać. Wywoływać dokładnie raz na odpowiedź — patrz docstring
        modułu, sekcja "Dlaczego KOLEJKA rewizji".

        `True` również dla identyfikatora, którego powłoka nie wysyłała —
        patrz docstring modułu, sekcja o nieznanym `id_polecenia`.

        `True` również wtedy, gdy kolejka jest pusta, choć identyfikator
        jest znany: to znaczy, że przyszło więcej odpowiedzi niż zleceń
        (np. ekran wysłał to samo `id` z pominięciem powłoki). Kolejka
        nie ma wtedy zdania i milczenie byłoby zgadywaniem."""
        kolejka = self._rewizje_w_locie.get(id_polecenia)
        flagi = self._zapisy_w_locie.get(id_polecenia)
        if not kolejka:
            return True
        aktualna = kolejka.popleft() == self._rewizja
        zapis = flagi.popleft() if flagi else False
        if aktualna and zapis:
            self.dane_zapisane.emit()
        return aktualna

    # --- koperta ---

    def koperta(self, source: ZrodloPolecenia = "gui", reason: str = "") -> Kontekst:
        """Świeża koperta kontekstu ostemplowana AKTUALNYM
        podmiotem powłoki.

        Dziś `WatekBazy.run` buduje kopertę samodzielnie z
        `cfg.firma_nip` — poprawnie, dopóki podmiot jest jeden i nie da
        się go zmienić w oknie. Ta metoda jest miejscem, z którego
        koperta ma brać podmiot, gdy pojawi się drugi: `cfg.firma_nip`
        jest wtedy podmiotem z pliku konfiguracji, a nie tym, który
        użytkownik ma przed oczami."""
        return Kontekst.nowy(entity_id=self._entity_id, source=source, reason=reason)
