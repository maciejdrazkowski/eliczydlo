"""Wątek roboczy — jedyny właściciel połączenia z bazą.

Jeden wątek roboczy jest właścicielem połączenia, wątek interfejsu nie
dotyka bazy nigdy. Kolejka poleceń wchodzi
(`wykonaj`), sygnały z wynikami wychodzą (`wynik_gotowy`, `blad`).

Nawet OTWARCIE i MIGRACJA bazy dzieją się w tym wątku (`run`), nie w
konstruktorze wywoływanym z wątku interfejsu — inaczej wątek UI i tak
dotknąłby bazy przy starcie. Startowa awaria (`db.migruj` rzuca
wyjątek: "Uszkodzona lub nieobecna baza przy
starcie") sygnalizowana osobnym sygnałem `blad_startu`, PRZED
`gotowy` — `gui.aplikacja` łapie to i pokazuje ekran awaryjny zamiast
głównego okna.

Wyjątki domenowe z poleceń przechodzą do `blad` BEZ ZMIANY TYPU
— okno błędu w wątku UI decyduje, jak pokazać `wyjatek`
przekazany sygnałem."""

from __future__ import annotations

import queue
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QThread, Signal

from eliczydlo.bledy import OknoError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.router_bledow import RouterBledow
from eliczydlo.klienci import sesja

#: Sygnał `_ZATRZYMAJ` w kolejce — wartownik zamykający pętlę `run`
#: bez mieszania `None` (poprawna wartość wyniku niektórych poleceń) z
#: poleceniem zamknięcia.
_ZATRZYMAJ = object()


#: `Callable[[Konfiguracja, sqlite3.Connection, ...], Any]` — polecenie
#: dostaje ZAWSZE `cfg` i `conn` jako pierwsze dwa argumenty pozycyjne
#: oraz `kontekst` jako argument nazwany, potem cokolwiek przekazano do
#: `wykonaj(*args, **kwargs)`.
Polecenie = Callable[..., Any]


class ElementKolejki:
    """Wspólna baza tego, co wątek wkłada do swojej kolejki: zlecenie `_Zadanie` i zlecenia wewnętrzne
    wątku zdalnego (`gui.watek_zdalny`). Kolejka przyjmuje tylko te typy, żeby `_wloz` nie przyjmował
    dowolnego obiektu."""


@dataclass(frozen=True)
class _Zadanie(ElementKolejki):
    id: object
    polecenie: Polecenie
    args: tuple
    kwargs: dict
    #: Powód operacji słowami człowieka — trafia do `reason` koperty,
    #: czyli do dziennika zdarzeń. Pusty oznacza „ekran nie podał
    #: własnego opisu", nie „powodu nie było".
    opis: str = ""
    #: Podmiot, w którego imieniu zadanie zostało ZLECONE — migawka
    #: zrobiona w `wykonaj`, czyli w wątku interfejsu, w chwili
    #: kliknięcia. Migawka, a nie odczyt w `run`, bo między
    #: włożeniem do kolejki a wykonaniem użytkownik może przełączyć
    #: podmiot w nagłówku: zadanie, które MUTUJE bazę (zaksięgowanie,
    #: wystawienie faktury), ma zostać zapisane w dzienniku pod
    #: podmiotem, którego dotyczyło kliknięcie, a nie pod tym, który
    #: akurat jest na wierzchu, gdy kolejka do niego dojdzie.
    #: `None` znaczy „zlecone bez powłoki" — patrz `_entity_id_zlecenia`.
    entity_id: str | None = None
    #: Identyfikator polecenia zapisu na serwerze zdalnym. `None` znaczy nowe polecenie; ponowienie po `brak`
    #: niesie identyfikator poprzedniej próby, żeby serwer nie wykonał polecenia drugi raz. Lokalny wątek go nie czyta.
    command_id: str | None = None
    #: Znacznik kopii, na której okno zdecydowało o zleceniu (tylko okno
    #: zdalne, migawka z wątku UI w `wykonaj`); `None` w wątku lokalnym.
    wersja_kopii: str | None = None


class WatekBazy(QThread):
    #: (id_zadania, wynik) — emitowany z wątku roboczego; Qt dostarcza
    #: to do slotów w wątku UI przez kolejkowane połączenie automatycznie
    #: (odbiorca podłączony bez `Qt.DirectConnection`).
    wynik_gotowy = Signal(object, object)
    #: (id_zadania, wyjątek) — wyjątek domenowy BEZ zmiany typu.
    blad = Signal(object, object)
    #: Baza otwarta i zmigrowana poprawnie — można pokazać główne okno.
    gotowy = Signal()
    #: `db.polacz`/`db.migruj` rzuciły wyjątek przy starcie —
    #: pokaż ekran awaryjny.
    blad_startu = Signal(object)

    def __init__(self, cfg: Konfiguracja, sciezka_bazy: Path, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._sciezka_bazy = sciezka_bazy
        self._kolejka: queue.Queue = queue.Queue()
        #: Zadania wstawione do kolejki i jeszcze nieskończone (w kolejce albo w wykonaniu). Liczy
        #: `_wloz` z wątku UI, zdejmuje pętla `run` po odpowiedzi, więc licznik pilnuje też odpowiedzi,
        #: których nikt nie odbierze. Przełącznik podmiotu czyta go przed rozbiórką okna.
        self._zadan_w_toku = 0
        self._licznik = threading.Lock()
        self.conn: sqlite3.Connection | None = None

        #: Jedyny odbiorca `self.blad` w całej aplikacji — patrz
        #: `router_bledow.py` (naprawa: jeden błąd domenowy pokazywał
        #: cztery-pięć identycznych okien, bo każdy ekran łączył się z
        #: `blad` osobno i bezwarunkowo). Zbudowany i podłączony TUTAJ,
        #: w konstruktorze wywoływanym z wątku UI (więc `RouterBledow`
        #: dostaje powinowactwo do wątku UI — patrz jego docstring),
        #: zamiast w `run`.
        self.router_bledow = RouterBledow(self)
        self.blad.connect(self.router_bledow.obsluz)

        #: Powłoka okna, gdy program ją ma. `None` znaczy „nikt
        #: jeszcze nie zgłosił powłoki" i wtedy podmiot do koperty
        #: bierze się z konfiguracji — tak jest przy starcie programu i
        #: w testach, które stawiają sam wątek.
        self._powloka: KontekstPowloki | None = None

    #: Okno pracuje na kopii ksiąg z serwera (`WatekZdalny`); ekrany z
    #: plikami i potwierdzeniami zachowują się wtedy inaczej niż na lokalnej
    #: bazie (plik z laptopa idzie na serwer jako bajty, plik serwera jest
    #: pobierany przed otwarciem, wysyłki wymagają jawnego potwierdzenia).
    tryb_zdalny = False

    @property
    def cfg_okna(self) -> Konfiguracja:
        """Config, na którym okno liczy odczyty i buduje ekrany. Wątek na
        lokalnej bazie: config podmiotu, z którym wystartował."""
        return self._cfg

    def ustaw_powloke(self, kontekst: KontekstPowloki) -> None:
        """Bierz podmiot do koperty z powłoki okna, nie z
        `config.toml`. Bez tego przełączenie podmiotu w nagłówku nie
        zmienia tego, czyja księga jest stemplowana w dzienniku zdarzeń —
        a `config.toml` zna wyłącznie podmiot, z którym program wystartował.

        Podmiot jest ODCZYTYWANY przy każdym `wykonaj`, a nie
        zapamiętywany z sygnału `podmiot_zmieniony`: `OknoGlowne` zleca
        pobrania jeszcze w swoim slocie tego sygnału, czyli ZANIM
        odpaliłby się slot zapamiętujący (Qt woła sloty w kolejności
        podłączania), więc pierwsze zadania po przełączeniu dostałyby
        stary podmiot. `przelacz_podmiot` ustawia `entity_id` PRZED
        emisją, więc odczyt jest zawsze aktualny.

        Wołane leniwie z `dialogi.PowlokaEkranu` — patrz tam, dlaczego
        nie da się tego zrobić przy budowie okna."""
        self._powloka = kontekst

    def _entity_id_zlecenia(self) -> str | None:
        """Podmiot do koperty albo `None`, gdy powłoki nie ma.

        `RuntimeError` jest tu przewidziany, nie połknięty przypadkiem:
        `KontekstPowloki` jest dzieckiem okna, a wątek bazy bywa od okna
        dłuższy (w testach jedna fikstura wątku na moduł, okno na test).
        Gdy Qt skasuje stronę C++ kontekstu, referencja pythonowa zostaje
        i odczyt `entity_id` rzuca „Internal C++ object already deleted" —
        ta sama rodzina awarii co timer w `powloka.StatusSynchronizacji`.
        Wpadamy wtedy z powrotem na `config.toml`, bo okno, które miało
        podmiot pokazywać, już nie istnieje.

        Pierwsza wersja pilnowała tego sygnałem `destroyed` zerującym
        referencję i BYŁA GORSZA: `destroyed` PySide6 emituje również
        wtedy, gdy kontekst sprząta odśmiecacz Pythona, czyli w środku
        rozbiórki testu — trzy testy tego pliku kończyły się wtedy
        `Windows fatal exception: access violation` przy zielonym
        raporcie. Tu nie ma żadnego wywołania zwrotnego, więc nie ma go
        jak dostać po czasie."""
        if self._powloka is None:
            return None
        try:
            return self._powloka.entity_id
        except RuntimeError:
            self._powloka = None
            return None

    def wykonaj(
        self,
        id_zadania: object,
        polecenie: Polecenie,
        *args: Any,
        opis: str = "",
        command_id: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Wywoływane z wątku UI — TYLKO wkłada zadanie do kolejki,
        nigdy nie dotyka `self.conn` bezpośrednio.

        `opis` idzie do `reason` koperty kontekstu, więc czyta go po
        latach właściciel firmy odtwarzający, co się stało — ma być
        zdaniem po polsku, nie kodem technicznym. Gdy ekran go nie
        poda, zostaje identyfikator zadania: mówi mniej, ale wciąż
        wskazuje, który ekran i które polecenie to zrobiło."""
        self._wloz(
            _Zadanie(
                id=id_zadania,
                polecenie=polecenie,
                args=args,
                kwargs=kwargs,
                opis=opis,
                entity_id=self._entity_id_zlecenia(),
                command_id=command_id,
                wersja_kopii=self._wersja_kopii_zlecenia(),
            )
        )

    def _wersja_kopii_zlecenia(self) -> str | None:
        """Znacznik kopii w chwili zlecenia, wołane z wątku UI. Wątek lokalny
        nie ma kopii, więc `None`; okno zdalne go nadpisuje."""
        return None

    def _wloz(self, zadanie: ElementKolejki) -> None:
        """Wkłada zadanie do kolejki i liczy je jako w toku, aż `run` skończy je obsłużyć."""
        with self._licznik:
            self._zadan_w_toku += 1
        self._kolejka.put(zadanie)

    def zadan_w_toku(self) -> int:
        """Ile zleceń czeka w kolejce albo jest wykonywanych. `0` znaczy, że żadna odpowiedź nie wróci."""
        with self._licznik:
            return self._zadan_w_toku

    def zatrzymaj(self) -> None:
        self._kolejka.put(_ZATRZYMAJ)

    def run(self) -> None:  # noqa: D102 — Qt override, brak polskiej nazwy możliwej
        try:
            self._otworz()
        except Exception as e:  # noqa: BLE001 — startowa awaria dowolnego typu trafia do ekranu awaryjnego
            # Połączenie domykane TU, a nie zostawiane odśmiecaczowi.
            #
            # Cztery z pięciu sprawdzeń w `_otworz` padają już PO `db.polacz`,
            # więc w chwili awarii startu plik bazy bywa otwarty. Wyjście
            # z `run` bez zamknięcia zostawiało otwarty uchwyt do pliku,
            # dopóki `sqlite3.Connection` nie trafi pod odśmiecacz — a na
            # Windows otwarty uchwyt BLOKUJE plik. Skutkiem był ekran
            # awaryjny, z którego użytkownik nie mógł zrobić tego, co ten
            # ekran proponuje: podmienić ani przenieść pliku bazy.
            #
            # Zamknięcie idzie przez `try`, bo połączenie po nieudanej
            # migracji może samo rzucać — a wtedy właściwym błędem do
            # pokazania jest ten, który awarię wywołał, nie ten z
            # sprzątania po niej.
            if self.conn is not None:
                try:
                    self.conn.close()
                except Exception:  # noqa: BLE001 — nie przykrywaj przyczyny
                    pass
                self.conn = None
            self.blad_startu.emit(e)
            return

        self.gotowy.emit()

        while True:
            zadanie = self._kolejka.get()
            if zadanie is _ZATRZYMAJ:
                break
            try:
                self._obsluz(zadanie)
            finally:
                with self._licznik:
                    self._zadan_w_toku -= 1

        self._zamknij()

    def _otworz(self) -> None:
        """Otwiera źródło danych okna i ustawia `self.conn`. Wyjątek z tego
        miejsca to awaria startu (`blad_startu`)."""
        # Kolejność sprawdzeń startu (baza przeniesiona, klucz migracji,
        # baza, która zniknęła, migracja, baza nowsza niż program,
        # podmiot) mieszka w `klienci.sesja.otworz_baze` — wspólnej
        # dla okna, CLI, strony i procesu kolejki. Każda odmowa trafia
        # niżej do ekranu awaryjnego zamiast cichego założenia pustej
        # księgi albo pokazania cudzych faktur.
        self.conn = sesja.otworz_baze(
            self._cfg,
            zrodlo="gui",
            tryb_migracji="wedlug_configu",
            sciezka_bazy=self._sciezka_bazy,
            check_same_thread=False,
        )

    def _zamknij(self) -> None:
        """Zamyka źródło danych po wartowniku `_ZATRZYMAJ`."""
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def _wykonaj_zadanie(self, zadanie: _Zadanie, kontekst: Kontekst) -> Any:
        """Wykonuje jedno zadanie i oddaje jego wynik; wyjątek idzie do
        `blad` bez zmiany typu."""
        return zadanie.polecenie(
            self._cfg,
            self.conn,
            *zadanie.args,
            kontekst=kontekst,
            **zadanie.kwargs,
        )

    def _obsluz(self, zadanie: _Zadanie) -> None:
        """Jedno zadanie z kolejki: koperta, wykonanie, sygnał z wynikiem
        albo błędem."""
        # Koperta powstaje TU, raz na jedno zadanie z kolejki —
        # jedno polecenie użytkownika ma jeden `command_id`, więc
        # wszystkie wpisy dziennika z tej operacji da się potem
        # zebrać w całość. Wątek roboczy jest jedynym miejscem,
        # które zna `cfg` i `conn` dla całego okna, więc on ją buduje.
        #
        # `zadanie.entity_id`, a NIE `self._cfg.firma_nip`: podmiot
        # bierze się z nagłówka okna, bo plik konfiguracji
        # zna tylko podmiot, z którym program wystartował. Gdy
        # użytkownik przełączy podmiot, koperta ma iść do dziennika
        # ostemplowana tym, co widzi na ekranie — inaczej dziennik
        # przypisywałby cudze operacje pierwszemu podmiotowi z
        # `config.toml`. `None` (zadanie zlecone przed jakimkolwiek
        # `ustaw_powloke`) jest ODMOWĄ, nie wartością zastępczą —
        # patrz `OknoError` na górze pliku.
        # Odmowa idzie zwykłą
        # drogą sygnału `blad`, więc widać ją tam, gdzie widać każdy
        # inny błąd zlecenia, a nie dopiero w pliku log.
        if zadanie.entity_id is None:
            self.blad.emit(
                zadanie.id,
                OknoError(
                    f"Zadanie {zadanie.id!r} zlecono bez podmiotu: wątek "
                    "bazy nie dostał powłoki okna, więc koperta dziennika "
                    "zdarzeń nie miałaby czyim NIP-em być ostemplowana.\n"
                    "CO ZROBIĆ: zawołaj `WatekBazy.ustaw_powloke(...)` "
                    "przed pierwszym `wykonaj()` — `OknoGlowne` robi to w "
                    "konstruktorze, a pojedynczy ekran w teście dostaje "
                    "powłokę z `dialogi.PowlokaEkranu`."
                ),
            )
            return
        kontekst = Kontekst.nowy(
            entity_id=zadanie.entity_id,
            source="gui",
            reason=zadanie.opis or str(zadanie.id),
        )
        try:
            wynik = self._wykonaj_zadanie(zadanie, kontekst)
        except Exception as e:  # noqa: BLE001 — wyjątek domenowy przekazany BEZ zmiany typu
            self.blad.emit(zadanie.id, e)
        else:
            self.wynik_gotowy.emit(zadanie.id, wynik)
