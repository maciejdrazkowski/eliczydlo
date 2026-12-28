"""Przełącznik podmiotu w oknie.
Użytkownik przełącza firmę bez zamykania programu.

## Co znaczy „przełączenie" w tym programie

Topologia jest JEDNA BAZA NA PODMIOT (migracja `0016`, `CHECK (id = 1)`
na tabeli `podmiot`) i jej nie rusza — przełącznik jest z nią
zgodny, bo sprowadza się do „zamknij jedną bazę, otwórz drugą".

Ten moduł robi z tego regułę bez wyjątku: przełączenie to **wymiana
całego kontekstu okna**, w jednym kierunku, po kolei:

    config.toml podmiotu B  ->  nowy WatekBazy na bazie B
                            ->  nowy StanAplikacji z segmentem NIP-u B
                            ->  nowe OknoGlowne

Nic ze starego kontekstu nie przechodzi dalej. To jest droższe w
kliknięciach niż przebudowa ekranów w miejscu (wariant „przebudowa
in-place" dotykający 21 konstruktorów ekranów), ale
jest to jedyny wariant, w którym przeciek danych między podmiotami jest
NIEMOŻLIWY, a nie tylko nieudowodniony: ekran podmiotu A przestaje
istnieć, zanim powstanie ekran podmiotu B, więc żadne pole, model ani
`cfg` z poprzedniej firmy nie ma jak zostać na wierzchu. Dokładnie ten
sam mechanizm zamyka (`StanAplikacji` niósł domyślne z podmiotu
startowego): nowy stan powstaje z configu podmiotu B i czyta klucze
`QSettings` z segmentem jego NIP-u.

## Dlaczego NOWY `WatekBazy`, a nie „otwórz drugą bazę" w istniejącym

Macierz opisuje brakującą operację jako „domknij
kolejkę, zamknij `conn`, otwórz drugą bazę, przejdź ponownie `migruj` +
`zapewnij_podmiot`, wyemituj `gotowy`/`blad_startu`". To jest dokładnie
opis `WatekBazy.run` — czyli nowego wątku. Zbudowanie drugiego wątku
zamiast dopisania mu drugiego trybu daje trzy rzeczy za darmo:

- ponowne `migruj` i `zapewnij_podmiot` idą TĄ SAMĄ ścieżką co przy
  starcie programu, więc baza podmieniona pod oknem albo baza nowsza niż
  program kończy się `blad_startu`, a nie osobną, drugą gałęzią błędów;
- stary wątek zamyka się swoim wartownikiem `_ZATRZYMAJ`, czyli PO
  wykonaniu wszystkiego, co jeszcze leży w jego kolejce — zaksięgowanie
  zlecone tuż przed kliknięciem dojeżdża do bazy, której dotyczyło;
- `self._cfg` wątku nigdy nie starzeje się względem otwartej bazy, bo
  wątek żyje dokładnie tyle, co jedno połączenie.

## Czego ten moduł NIE robi

Nie zakłada podmiotów (to adapter `klienci.polecenia.zaloz_podmiot`, wołany z okna
startu i z wiersza poleceń — patrz `screens/centrum_podmioty.py`) i nie wymyśla, gdzie
stoją ich katalogi: listę czyta z rejestru tego komputera (`uslugi.rejestr_podmiotow`), a
ścieżki z wpisów rejestru. Lista rejestru serwera (`pobierz_podmioty_rejestru`) to odczyt
serwera (`ODCZYTY_SERWERA`) i okno jej nie woła. Decyzja macierzy („gdzie stoją katalogi
podmiotów”) zostaje otwarta i ten moduł jej nie przesądza.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from eliczydlo.bledy import KonfiguracjaError, OknoError, RejestrError
from eliczydlo.core import config as core_config
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import WatekZdalny, utworz_watek
from eliczydlo.klienci import polecenia as klienci_polecenia
from eliczydlo.klienci.polecenia import PodmiotRejestru
from eliczydlo.uslugi import rejestr_podmiotow

__all__ = [
    "nazwa_firmy",
    "pozycje_podmiotow",
    "pozycje_podmiotow_serwera",
    "PrzelacznikPodmiotu",
]


def nazwa_firmy(cfg: Konfiguracja) -> str:
    """Nazwa firmy z `config.toml` — ta sama, którą `OknoGlowne` pokazuje
    jako markę w nagłówku. Wyciągnięta tutaj, bo pozycja na liście
    podmiotów i tytuł okna muszą mówić o tej samej firmie tym samym
    napisem."""
    return cfg.dane_surowe.get("firma", {}).get("nazwa", "Księgowość")


def _etykieta(nazwa: str, entity_id: str, *, sam_jeden: bool) -> str:
    """Napis pozycji na liście podmiotów. **NIP zawsze na przodzie.**

    Kolejność jest tu jedyną rzeczą, która chroni NIP przed ucięciem, i
    dlatego jest odwrotna niż wcześniej (`„{nazwa} — NIP {nip}"`).

    Zmierzone dwa razy. Pomiar powłoki przy szerokości okna
    1180–1188 px i JEDNYM podmiocie pozycja nie mieściła się i Qt ucinało
    KOŃCÓWKĘ — od jednej do siedmiu cyfr NIP-u („… — NIP 1122"). Pomiar
    na zrzutach już z DWOMA podmiotami: to samo, tylko gorzej, bo
    przy dwóch podmiotach `WyborPodmiotu` pokazuje jeszcze etykietę
    „Podmiot:" i zabiera resztę miejsca („kowalski.example Jan Kowalski
    — NIP 112").

    Skrócenie samego napisu tego nie zamyka: nazwy firm bywają dowolnie
    długie, a szerokość okna zmienia użytkownik. Zamyka to kolejność —
    gdy NIP stoi pierwszy, ucina się nazwa, czyli ta część, która na
    pasku i tak jest widoczna drugi raz (marka po lewej,
    `powloka.NaglowekAplikacji._nazwa`). Ucięta nazwa to powtórzenie,
    które przepadło; ucięty NIP to jedyny identyfikator, po którym da się
    rozstrzygnąć, czyją księgę program otworzył.

    Przy JEDNYM podmiocie nazwy nie ma wcale — nie dla miejsca, tylko
    dlatego, że byłaby wtedy czystym powtórzeniem marki. `WyborPodmiotu`
    ukrywa w tym samym przypadku etykietę „Podmiot:", tą samą decyzją."""
    if sam_jeden:
        return f"NIP {entity_id}"
    return f"NIP {entity_id} — {nazwa}"


def pozycje_podmiotow(
    cfg: Konfiguracja,
    *,
    rejestr: Path | None = None,
) -> tuple[tuple[tuple[str, str], ...], str]:
    """Pary `(entity_id, etykieta)` do `powloka.WyborPodmiotu` oraz
    ostrzeżenie dla paska stanu (pusty napis = wszystko w porządku).

    Podmiot TEGO okna jest zawsze pierwszy i zawsze obecny, nawet gdy
    rejestru nie ma albo nie zna jego configu: okno, które nie umie
    pokazać firmy, którą właśnie otworzyło, byłoby gorsze niż okno bez
    listy. Nie jest to wartość zastępcza w rozumieniu zasada programu —
    NIP i nazwa pochodzą z otwartego `config.toml`, czyli z tego samego
    źródła, z którego wzięła się otwarta baza.

    Uszkodzony rejestr NIE wywraca okna, ale też nie jest przemilczany:
    wraca jako `ostrzezenie`, które woła się o pokazanie człowiekowi.
    Cicha lista jednoelementowa znaczyłaby „masz jedną firmę" tam, gdzie
    prawdą jest „nie umiem odczytać, ile masz" — to jest różnica między
    odpowiedzią a przemilczeniem."""
    try:
        wpisy = rejestr_podmiotow.wczytaj(rejestr)
    except RejestrError as e:
        return (_pozycja_otwartej(cfg, sam_jeden=True),), (
            f"Nie udało się odczytać rejestru podmiotów — lista w nagłówku "
            f"pokazuje tylko otwartą firmę. {e}"
        )
    return _pozycje(cfg, ((w.entity_id, w.nazwa) for w in wpisy)), ""


def pozycje_podmiotow_serwera(
    cfg: Konfiguracja, podmioty: Iterable[PodmiotRejestru] | None
) -> tuple[tuple[tuple[str, str], ...], str]:
    """To samo co `pozycje_podmiotow`, dla okna pracującego na kopii z
    serwera: lista podmiotów pochodzi z rejestru serwera, a `cfg` to config
    serwera otwartego podmiotu. `None` (okno bez połączenia nie ma listy)
    daje samą otwartą firmę i ostrzeżenie, nie ciszę."""
    if podmioty is None:
        return (_pozycja_otwartej(cfg, sam_jeden=True),), (
            "Bez połączenia z serwerem nie ma listy podmiotów — lista w nagłówku "
            "pokazuje tylko otwartą firmę."
        )
    return _pozycje(cfg, ((p.entity_id, p.nazwa) for p in podmioty)), ""


def _pozycja_otwartej(cfg: Konfiguracja, *, sam_jeden: bool) -> tuple[str, str]:
    return cfg.firma_nip, _etykieta(nazwa_firmy(cfg), cfg.firma_nip, sam_jeden=sam_jeden)


def _pozycje(
    cfg: Konfiguracja, wpisy: Iterable[tuple[str, str]]
) -> tuple[tuple[str, str], ...]:
    pozostale = tuple(
        (entity_id, _etykieta(nazwa, entity_id, sam_jeden=False))
        for entity_id, nazwa in wpisy
        if entity_id != cfg.firma_nip
    )
    if not pozostale:
        return (_pozycja_otwartej(cfg, sam_jeden=True),)
    return (_pozycja_otwartej(cfg, sam_jeden=False), *pozostale)


class PrzelacznikPodmiotu(QObject):
    """Właściciel kontekstu okna: trzyma aktualną czwórkę (`cfg`,
    `WatekBazy`, `StanAplikacji`, `OknoGlowne`) i wymienia ją w całości,
    gdy okno zgłosi `zadano_przelaczenie_podmiotu`.

    Nie jest widżetem i niczego nie pokazuje — `okno_zbudowane` i
    `przelaczenie_nieudane` zostawiają decyzję „co pokazać" tam, gdzie
    stoi już ta sama decyzja dla startu programu (`gui.aplikacja`)."""

    #: (OknoGlowne) — nowe okno jest gotowe do pokazania. Emitowane
    #: również dla pierwszego okna (`zbuduj_okno`), żeby start programu i
    #: przełączenie szły jedną drogą, a nie dwiema podobnymi.
    okno_zbudowane = Signal(object)
    #: (wyjątek) — przełączenie NIE doszło do skutku. Gdy niesie
    #: `OknoError`, stare okno pracuje dalej i nic nie trzeba
    #: sprzątać; gdy niesie awarię startu drugiej bazy, starego okna już
    #: nie ma i odbiorca pokazuje ekran awaryjny.
    przelaczenie_nieudane = Signal(object)

    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        *,
        rejestr: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        #: Config, z którym program wystartował. W trybie zdalnym to config
        #: laptopa (`[zdalny]`): nowy wątek podmiotu powstaje z niego, a
        #: `_cfg` jest po starcie configiem serwera otwartego podmiotu.
        self._cfg_startowy = cfg
        self._watek = watek
        self._rejestr = rejestr
        self._okno: OknoGlowne | None = None
        self._stan: StanAplikacji | None = None
        #: (cel, komunikat) z `przeladuj_config`, pokazywane, gdy nowe okno powstanie.
        self._po_przeladowaniu: tuple[str, str] | None = None

    # --- stan ---

    @property
    def cfg(self) -> Konfiguracja:
        return self._cfg

    @property
    def watek(self) -> WatekBazy:
        return self._watek

    @property
    def okno(self) -> OknoGlowne | None:
        return self._okno

    # --- budowa okna ---

    def zbuduj_okno(self) -> OknoGlowne:
        """Buduje okno na AKTUALNYM kontekście i podpina się pod jego
        żądanie przełączenia. Wołane raz przy starcie i raz po każdym
        udanym przełączeniu — jedną ścieżką, więc okno po przełączeniu
        jest zbudowane dokładnie tak samo jak okno po starcie."""
        # Config okna daje wątek: dla lokalnej bazy ten sam, który dostał,
        # dla kopii z serwera config serwera z kopii (odczyty lokalne liczą na
        # nim, więc ekrany muszą go widzieć, nie config laptopa).
        self._cfg = self._watek.cfg_okna
        if isinstance(self._watek, WatekZdalny):
            pozycje, ostrzezenie = pozycje_podmiotow_serwera(
                self._cfg, self._watek.podmioty_serwera
            )
        else:
            pozycje, ostrzezenie = pozycje_podmiotow(self._cfg, rejestr=self._rejestr)
        self._stan = StanAplikacji(
            rok_domyslny=self._cfg.data_rozpoczecia.year,
            srodowisko_domyslne=self._cfg.ksef_srodowisko_domyslne,
            entity_id=self._cfg.firma_nip,
            srodowisko_tylko_w_sesji=self._watek.tryb_zdalny,
        )
        okno = OknoGlowne(self._cfg, self._watek, self._stan, podmioty=pozycje)
        okno.zadano_przelaczenie_podmiotu.connect(self.przelacz)
        okno.zadano_przeladowanie_configu.connect(self.przeladuj_config)
        if ostrzezenie:
            okno.pokaz_ostrzezenie_startowe(ostrzezenie)
        self._okno = okno
        self.okno_zbudowane.emit(okno)
        if self._po_przeladowaniu is not None:
            cel, komunikat = self._po_przeladowaniu
            self._po_przeladowaniu = None
            okno.pokaz_po_przeladowaniu(cel, komunikat)
        return okno

    # --- przełączenie ---

    def przelacz(self, entity_id: str) -> None:
        """Wymiana kontekstu okna na podmiot `entity_id`.

        Kolejność jest częścią kontraktu i wygląda tak, jak wygląda, z
        jednego powodu: **wszystkie odmowy padają, ZANIM cokolwiek
        zostanie zamknięte.** Nieznany NIP, nieczytelny rejestr, brakujący
        albo cudzy `config.toml` kończą się `OknoError` przy
        wciąż otwartej bazie poprzedniej firmy. Dopiero gdy nowy config
        jest wczytany i sprawdzony, stare okno i stary wątek idą do
        rozbiórki."""
        try:
            nowy_cfg = self._nowy_config(entity_id)
        except OknoError as e:
            # Okno pokazało wybraną pozycję w nagłówku, zanim zapadła decyzja, więc
            # odmowa cofa tylko listę do firmy otwartej. `cfg` to config otwartej firmy.
            if self._okno is not None:
                self._okno.przywroc_podmiot(self._cfg.firma_nip)
            self.przelaczenie_nieudane.emit(e)
            return

        stary_watek = self._watek
        # Zlecenie w locie wróciłoby do okna, które zaraz zostanie zamknięte, więc wynik albo błąd zapisu
        # zniknąłby bez śladu. Odmowa z komunikatem zamiast tego: program czeka na koniec zleceń, a nie je
        # porzuca. Odmowa cofa nagłówek do firmy otwartej, jak odmowa rejestru.
        if stary_watek.zadan_w_toku() > 0:
            if self._okno is not None:
                self._okno.przywroc_podmiot(self._cfg.firma_nip)
            self.przelaczenie_nieudane.emit(
                OknoError(
                    "Trwa odczyt albo zapis w tle. Firmy nie da się przełączyć, dopóki jego wynik nie wróci do ekranu.\n"
                    "CO ZROBIĆ: poczekaj, aż ekran pokaże wynik, i przełącz firmę ponownie."
                )
            )
            return

        self._wymien(nowy_cfg, entity_id)

    def przeladuj_config(self, cel: str, komunikat: str) -> None:
        """Okno wczytuje `config.toml` od nowa po zapisie danych firmy. Config bierze się z pliku, bo zapis
        go zmienił. Przy `WatekZdalny` plik to `[zdalny]` z configu laptopa (`_cfg_startowy`).

        Okno jest wyłączone, aż zlecenia w tle wrócą (`zadan_w_toku`), bo wynik zapisu musi dojść do ekranu,
        który go wysłał. Potem okno wymienia się jak przy przełączeniu, a nowe okno pokazuje `cel` i `komunikat`.
        Gdy plik się nie wczyta, okno zostaje jak było, a przyczynę dostaje sygnał `przelaczenie_nieudane`."""
        zrodlo = self._cfg_startowy if isinstance(self._watek, WatekZdalny) else self._cfg
        try:
            nowy_cfg = core_config.wczytaj(sciezka_config=zrodlo.plik_config)
        except KonfiguracjaError as blad:
            self.przelaczenie_nieudane.emit(
                OknoError(
                    f"Nie udało się ponownie wczytać ustawień firmy: {blad}", kod="okno.przeladowanie"
                )
            )
            return
        if self._okno is not None:
            self._okno.setEnabled(False)
        self._po_przeladowaniu = (cel, komunikat)
        self._czekaj_na_zadania(nowy_cfg)

    def _czekaj_na_zadania(self, nowy_cfg: Konfiguracja) -> None:
        """Co 100 ms sprawdza, czy zlecenia w tle wróciły, i dopiero wtedy wymienia kontekst na `nowy_cfg`."""
        if self._watek.zadan_w_toku() > 0:
            QTimer.singleShot(100, lambda: self._czekaj_na_zadania(nowy_cfg))
            return
        self._wymien(nowy_cfg, self._cfg.firma_nip)

    def _wymien(self, nowy_cfg: Konfiguracja, entity_id: str) -> None:
        """Wymiana kontekstu na `nowy_cfg`: wątek, stan i okno. Wołać dopiero, gdy w tle nic nie wisi."""
        stary_watek = self._watek
        stare_okno = self._okno

        # Wątek PRZED oknem: `zatrzymaj` wkłada wartownika na KONIEC
        # kolejki, więc zadania zlecone przed kliknięciem dojeżdżają do
        # swojej bazy. Gdyby okno zniknęło pierwsze, ich odpowiedzi
        # trafiałyby w rozebrane widżety — ta sama rodzina awarii, którą
        # opisuje `watek_bazy._entity_id_zlecenia`.
        stary_watek.zatrzymaj()
        stary_watek.wait()
        # Stare okno jest jedynym widocznym: bez tej linii Qt zakończyłby program, zanim powstanie nowe.
        QApplication.setQuitOnLastWindowClosed(False)
        if stare_okno is not None:
            stare_okno.close()
            stare_okno.deleteLater()
        self._okno = None

        # Stary `StanAplikacji` odchodzi razem ze starym oknem, a jego
        # `QSettings` trzyma zapisy w pamięci aż do `sync` — bez tej
        # linii rok i środowisko wybrane w poprzedniej firmie lądowały na
        # dysku dopiero z destruktora obiektu porzuconego w cyklu, czyli w
        # chwili wyznaczonej przez zbieranie cykli. Powód i pomiar są w
        # docstringu `StanAplikacji.zsynchronizuj`.
        if self._stan is not None:
            self._stan.zsynchronizuj()
            self._stan = None

        self._cfg = nowy_cfg
        self._watek = utworz_watek(nowy_cfg, entity_id)
        self._watek.gotowy.connect(self._baza_gotowa)
        # Kolejność podłączeń ma znaczenie: zamknięcie komunikatu o błędzie ma już kończyć program.
        self._watek.blad_startu.connect(self._przywroc_konczenie)
        self._watek.blad_startu.connect(self.przelaczenie_nieudane)
        self._watek.start()

    def _przywroc_konczenie(self, *_: object) -> None:
        QApplication.setQuitOnLastWindowClosed(True)

    def _baza_gotowa(self) -> None:
        try:
            self.zbuduj_okno()
        except KonfiguracjaError as odmowa:
            # Ustawienia drugiej firmy odrzucone przy budowie okna. Wątek tej firmy już działa (przyszło `gotowy`),
            # więc zatrzymujemy go, zanim pokaże się cokolwiek. Kolejność jak na ścieżce `blad_startu`: najpierw
            # koniec programu, potem sygnał. Okno jest już rozebrane, więc `_na_nieudane_przelaczenie` idzie na ekran.
            self._watek.zatrzymaj()
            self._watek.wait()
            self._przywroc_konczenie()
            self.przelaczenie_nieudane.emit(odmowa)
            return
        self._przywroc_konczenie()

    def _config_zdalny(self, entity_id: str, watek: WatekZdalny) -> Konfiguracja:
        """Przełączenie okna na kopii z serwera: podmiot musi być na liście
        serwera. Nowy wątek powstaje z configu laptopa (`[zdalny]`), a config
        podmiotu przychodzi z jego kopii."""
        podmioty = watek.podmioty_serwera
        if podmioty is None or entity_id not in {p.entity_id for p in podmioty}:
            raise OknoError(
                f"Podmiotu {entity_id} nie ma na liście podmiotów serwera"
                + (" (okno nie ma tej listy: brak połączenia).\n" if podmioty is None else ".\n")
                + "PRZEŁĄCZENIE ODMÓWIONE — otwarta zostaje firma "
                f"{self._cfg.firma_nip}.", kod="okno.przelaczenie"
            )
        return self._cfg_startowy

    def _nowy_config(self, entity_id: str) -> Konfiguracja:
        """Config podmiotu `entity_id` z rejestru, sprawdzony.

        Sprawdzenie `cfg.firma_nip == entity_id` nie jest ceremonią:
        rejestr jest zwykłym TOML-em, który wolno edytować ręcznie, więc
        wpis może wskazywać config innej firmy. Bez tego porównania okno
        otworzyłoby bazę, o której `zapewnij_podmiot` powiedziałby
        „cudza" dopiero po rozebraniu poprzedniej."""
        if isinstance(self._watek, WatekZdalny):
            return self._config_zdalny(entity_id, self._watek)
        try:
            plik_configu = klienci_polecenia.pobierz_plik_configu_podmiotu(
                entity_id, rejestr=self._rejestr
            )
        except RejestrError as e:
            raise OknoError(
                f"Nie udało się odczytać rejestru podmiotów, więc nie wiadomo, "
                f"gdzie stoi podmiot {entity_id}.\n"
                f"PRZEŁĄCZENIE ODMÓWIONE — otwarta zostaje firma "
                f"{self._cfg.firma_nip}. {e}", kod="okno.przelaczenie"
            ) from e

        if plik_configu is None:
            raise OknoError(
                f"Podmiotu {entity_id} nie ma w rejestrze podmiotów "
                f"({rejestr_podmiotow.sciezka_rejestru() if self._rejestr is None else self._rejestr}).\n"
                "PRZEŁĄCZENIE ODMÓWIONE — otwarta zostaje firma "
                f"{self._cfg.firma_nip}.\n"
                "CO ZROBIĆ: dopisz podmiot poleceniem `eliczydlo podmiot "
                "zarejestruj --config <ścieżka do config.toml>`.", kod="okno.przelaczenie"
            )

        try:
            nowy_cfg = core_config.wczytaj(sciezka_config=plik_configu)
        except KonfiguracjaError as e:
            raise OknoError(
                f"Rejestr wskazuje dla podmiotu {entity_id} plik "
                f"{plik_configu}, którego nie da się wczytać.\n"
                f"PRZEŁĄCZENIE ODMÓWIONE — otwarta zostaje firma "
                f"{self._cfg.firma_nip}. {e}", kod="okno.przelaczenie"
            ) from e

        if nowy_cfg.firma_nip != entity_id:
            raise OknoError(
                f"Rejestr zapisał {plik_configu} jako podmiot {entity_id}, "
                f"a ten plik opisuje podmiot {nowy_cfg.firma_nip}.\n"
                "PRZEŁĄCZENIE ODMÓWIONE — otwarta zostaje firma "
                f"{self._cfg.firma_nip}.\n"
                "CO ZROBIĆ: popraw wpis w rejestrze albo `[firma] nip` w tym "
                "pliku — jeden config.toml opisuje dokładnie jeden podmiot.", kod="okno.przelaczenie"
            )
        return nowy_cfg
