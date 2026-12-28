"""Wątek roboczy okna pracującego na kopii ksiąg z serwera.

`WatekZdalny` ma ten sam interfejs co `WatekBazy` (`wykonaj`, `ustaw_powloke`,
`zatrzymaj`, sygnały `wynik_gotowy`, `blad`, `gotowy`, `blad_startu`, router
błędów), więc ekrany nie wiedzą, w którym trybie pracują. Zamiast bazy
otwiera lokalną kopię z serwera (tylko do odczytu), a każde zlecenie kieruje
według list `klienci.zdalne`:

- odczyt lokalny: adapter liczy na kopii i na configu serwera (z kopii);
- odczyt serwera i zapis: wywołanie przez łącze (`klienci.zdalny_klient`),
  w imieniu podmiotu tego wątku;
- funkcja spoza list: odmowa w oknie (`OknoError` z kodem `okno.adapter_poza_listami`), nigdy
  wykonanie lokalne.

Zapis wymaga znacznika kopii, na której użytkownik zdecydował (serwer odmawia
przy kopii nieaktualnej), a po udanym zapisie okno najpierw pobiera nową
kopię i dopiero potem oddaje wynik ekranowi (`wynik_gotowy`), więc ekran, który
po zapisie czyta dane, widzi skutek zapisu. Zapisy z `WYMAGAJA_POTWIERDZENIA`
wątek wysyła z potwierdzeniem wyłącznie dla polecenia owiniętego w
`potwierdzone(...)` przez wywołującego (dialog potwierdzenia należy do
ekranu); bez owinięcia odmawia przed jakimkolwiek połączeniem.

Bez połączenia okno wstaje z zapisanej kopii i pracuje tylko do odczytu
(zapisy odmawiane w oknie); „Odśwież kopię” (`odswiez_kopie`) próbuje wrócić
do pracy z serwerem. Brak połączenia i brak zapisanej kopii kończy się
`blad_startu` z przyczyną (ekran awaryjny). Stan kopii (`StanKopii`) wraca
sygnałem `stan_kopii` i jest dostępny po starcie w `aktualny_stan_kopii`.

Wyjątki łącza nie są tu tłumaczone: ekran dostaje `OknoError`
(nic nie zmieniono), `WynikNierozstrzygniety` (zapis wysłany, wyniku brak) i
`OdmowaSerweraError` bez zmian typu, jak wyjątki domenowe w trybie lokalnym.
"""

from __future__ import annotations

import functools
import hashlib
import inspect
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from PySide6.QtCore import Signal

from eliczydlo.bledy import KodekZdalnyError, OknoError, WynikNierozstrzygniety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.gui.stan_kopii import StanKopii
from eliczydlo.gui.watek_bazy import ElementKolejki, Polecenie, WatekBazy, _Zadanie
from eliczydlo.klienci import polecenia, sesja, zdalne
from eliczydlo.klienci.polecenia import PodmiotRejestru
from eliczydlo.klienci.zdalny_klient import KlientZdalny, OdmowaSerweraError
from eliczydlo.klienci.zdalne_kodek import OdmowaZdalnaError

__all__ = [
    "PlikZLaptopa",
    "Potwierdzone",
    "WatekZdalny",
    "potwierdzone",
    "potwierdzone_w_dialogu",
    "utworz_watek",
]

log = logging.getLogger(__name__)

#: Najdłuższy powód zlecenia, jaki przyjmuje wykonawca na serwerze.
_LIMIT_POWODU = 500


@dataclass(frozen=True)
class PlikZLaptopa:
    """Plik z dysku laptopa (wybrany w oknie dialogu), przekazany jako
    argument plikowy zapisu z `zdalne.ZAPISY`.

    Do łącza nigdy nie idzie ścieżka laptopa: wątek zdalny wczytuje plik i
    wysyła jego bajty (`BAJTY_PRZEZ_ZAPIS`: najpierw zapis pliku na serwerze,
    potem właściwy zapis ze ścieżką serwera; `BAJTY_ZASTEPUJA_WYWOLANIE`:
    zapis z bajtami zamiast adaptera ze ścieżką). `rok` to rok dokumentu
    (katalog roku na serwerze); `None`, gdy zastępca roku nie bierze (np. umowa).
    Zwykła `Path` w argumencie plikowym znaczy ścieżkę serwera (np. z wyniku
    wcześniejszego zapisu). Ekran tworzy `PlikZLaptopa` tylko w trybie zdalnym;
    wątek lokalny wymaga zwykłej ścieżki."""

    sciezka: Path
    rok: int | None = None


class Potwierdzone:
    """Polecenie zlecone po jawnym potwierdzeniu użytkownika.

    Owija adapter, żeby wątek zdalny wysłał na serwer `potwierdzenie: true`.
    Owinięcie robi wywołujący (ekran) dopiero po odpowiedzi użytkownika w
    dialogu; wątek sam potwierdzenia nigdy nie ustawia. Wątek lokalny
    (`WatekBazy`) woła owinięte polecenie jak zwykłe."""

    def __init__(self, polecenie: Polecenie) -> None:
        self.polecenie = polecenie
        self.__name__ = getattr(polecenie, "__name__", type(polecenie).__name__)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.polecenie(*args, **kwargs)


def potwierdzone(polecenie: Polecenie) -> Potwierdzone:
    """Oznacza polecenie jako potwierdzone przez użytkownika (patrz
    `Potwierdzone`)."""
    return Potwierdzone(polecenie)


def potwierdzone_w_dialogu(watek: WatekBazy, polecenie: Polecenie) -> Polecenie:
    """Polecenie z `zdalne.WYMAGAJA_POTWIERDZENIA`, zlecane po tym, jak
    użytkownik kliknął potwierdzenie w dialogu ekranu. Wątek zdalny dostaje je
    owinięte w `potwierdzone(...)` (inaczej odmawia przed połączeniem); wątek
    lokalny dostaje polecenie bez zmian, bo jego potwierdzeniem jest sam
    dialog."""
    return potwierdzone(polecenie) if watek.tryb_zdalny else polecenie


class _Lacze(Protocol):
    """Część `KlientZdalny`, której używa wątek (podmieniana w testach)."""

    def wykonaj(
        self,
        podmiot: str,
        nazwa: str,
        argumenty: tuple[Any, ...] | list[Any] = (),
        nazwane: Mapping[str, Any] | None = None,
        *,
        powod: str,
        wersja_kopii: str | None = None,
        potwierdzenie: bool = False,
        command_id: str | None = None,
    ) -> Any: ...

    def podmioty(self) -> Any: ...

    def pobierz_kopie(self, podmiot: str, *, check_same_thread: bool = True) -> sesja.KopiaDoOdczytu: ...

    def pobierz_plik(self, podmiot: str, sciezka_serwera: str, katalog: Path) -> Path: ...

    def stan(self, podmiot: str, command_id: str) -> dict[str, Any]: ...


@dataclass(frozen=True)
class _Wywolanie:
    """Zlecenie po rozpakowaniu `Potwierdzone` i `functools.partial`."""

    funkcja: Callable[..., Any]
    nazwa: str
    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    potwierdzone: bool


def _rozpakuj(polecenie: Polecenie, args: tuple[Any, ...], kwargs: dict[str, Any]) -> _Wywolanie:
    """Adapter z `klienci/polecenia.py` i jego argumenty, bez opakowań.

    `functools.partial` wiąże argumenty nazwane (jak w ekranie zakupu
    zagranicznego); argument pozycyjny związany w `partial` wylądowałby przed
    `cfg` i `conn`, więc to odmowa. Funkcja inna niż adapter o tej nazwie w
    `polecenia` (atrapa, funkcja z innego modułu) to odmowa, żeby nazwa nie
    zamieniła cudzej funkcji w wywołanie adaptera na serwerze."""
    jest_potwierdzone = False
    while True:
        if isinstance(polecenie, Potwierdzone):
            jest_potwierdzone = True
            polecenie = polecenie.polecenie
        elif isinstance(polecenie, functools.partial):
            if polecenie.args:
                raise OknoError(
                    "Polecenie z argumentami pozycyjnymi związanymi w functools.partial nie przechodzi przez "
                    "łącze zdalne: związane argumenty trafiłyby przed konfigurację i połączenie. Zwiąż je "
                    "jako nazwane.", kod="okno.nieobslugiwane_zdalnie"
                )
            kwargs = {**polecenie.keywords, **kwargs}
            polecenie = polecenie.func
        else:
            break
    nazwa = getattr(polecenie, "__name__", "")
    if not nazwa or getattr(polecenia, nazwa, None) is not polecenie:
        raise OknoError(
            f"Funkcja „{nazwa or polecenie!r}” nie jest adapterem z klienci/polecenia.py, więc okno zdalne "
            "jej nie wykona: ani na serwerze, ani lokalnie.", kod="okno.adapter_poza_listami"
        )
    return _Wywolanie(polecenie, nazwa, args, kwargs, jest_potwierdzone)


def _bez_argumentow_serwera(wywolanie: _Wywolanie) -> dict[str, Any]:
    """Argumenty nazwane bez tych, które dokłada serwer (klient HTTP z
    poświadczeniami i proxy serwera, `OpisZapisu.dokladane_na_serwerze`).
    Ekrany przekazują je tak samo jak w trybie lokalnym (`None` w programie,
    klient atrapy w testach), ale przez łącze nie przechodzą: wartość inna niż
    `None` to klient okna, którego serwer nie użyje, więc odmowa przed
    połączeniem."""
    opis = zdalne.ZAPISY.get(wywolanie.nazwa)
    nazwane = dict(wywolanie.kwargs)
    for parametr in opis.dokladane_na_serwerze if opis is not None else ():
        if nazwane.pop(parametr, None) is not None:
            raise OknoError(
                f"Zapis „{wywolanie.nazwa}” dostał klienta HTTP okna w argumencie „{parametr}”, a ten "
                "argument dokłada serwer. Nic nie zostało wysłane.", kod="okno.nieobslugiwane_zdalnie"
            )
    return nazwane


@dataclass(frozen=True)
class _OdswiezKopie(ElementKolejki):
    """Zlecenie wewnętrzne w kolejce wątku: pobierz kopię od nowa."""


@dataclass(frozen=True)
class _PobierzPlik(ElementKolejki):
    """Zlecenie wewnętrzne w kolejce wątku: pobierz plik serwera do katalogu
    podręcznego okna. `token` wraca w sygnale z wynikiem."""

    token: object
    sciezka: str


@dataclass(frozen=True)
class _SprawdzStanPolecenia(ElementKolejki):
    """Zlecenie wewnętrzne w kolejce wątku: zapytaj serwer o stan polecenia
    (po `WynikNierozstrzygniety`). `token` wraca w sygnale z wynikiem."""

    token: object
    command_id: str


def _powod(opis: str, id_zadania: object) -> str:
    tekst = "".join(znak if znak.isprintable() else " " for znak in (opis or str(id_zadania)))
    return tekst[:_LIMIT_POWODU]


def _pierwsze_zdanie(tekst: str) -> str:
    return tekst.strip().splitlines()[0] if tekst.strip() else ""


class WatekZdalny(WatekBazy):
    """Wątek okna pracującego na kopii ksiąg z serwera (patrz docstring modułu).

    `entity_id` to podmiot tego wątku (domyślnie podmiot configu laptopa);
    przełączenie podmiotu tworzy nowy wątek z osobną kopią. `fabryka_lacza`
    buduje łącze z configu laptopa (`KlientZdalny`), w testach udawane."""

    #: (`StanKopii`) — stan kopii się zmienił (pobranie, utrata połączenia,
    #: nieudane odświeżenie). Emitowany z wątku roboczego.
    stan_kopii = Signal(object)
    #: Kopia została pobrana na prośbę użytkownika albo po odmowie „kopia
    #: nieaktualna”; ekrany pokazują dane z nowej kopii dopiero po odczycie od
    #: nowa.
    kopia_odswiezona = Signal()
    #: (token, `Path`) — plik serwera leży w katalogu podręcznym okna.
    plik_pobrany = Signal(object, object)
    #: (token, wyjątek) — pobranie pliku się nie udało (nic nie zmieniono).
    plik_blad = Signal(object, object)
    #: (token, {"stan": "brak" | "w_toku" | "zakonczone", "wpisy": [...]}) —
    #: odpowiedź serwera na pytanie o stan polecenia.
    stan_polecenia = Signal(object, object)
    #: (token, wyjątek) — nie udało się zapytać o stan polecenia.
    stan_polecenia_blad = Signal(object, object)

    tryb_zdalny = True

    def __init__(
        self,
        cfg: Konfiguracja,
        entity_id: str | None = None,
        *,
        fabryka_lacza: Callable[[Konfiguracja], _Lacze] = KlientZdalny,
        parent: Any = None,
    ) -> None:
        # Ścieżka bazy jest nieużywana: kopia leży w `[zdalny] katalog_kopii`.
        super().__init__(cfg, Path(), parent)
        self._podmiot = entity_id or cfg.firma_nip
        self._fabryka_lacza = fabryka_lacza
        self._lacze: _Lacze | None = None
        self._kopia: sesja.KopiaDoOdczytu | None = None
        # Znacznik trzymany osobno: pobieranie nowej kopii zeruje `_kopia`, a zlecenie zapisu musi wiedzieć,
        # na jakiej wersji ekran pracuje, także w chwili, gdy kopia się odświeża.
        self._znacznik_kopii: str | None = None
        self._podmioty: tuple[PodmiotRejestru, ...] | None = None
        self._stan_kopii = StanKopii(pobrano=None)

    # --- widok dla okna -----------------------------------------------------

    @property
    def cfg_okna(self) -> Konfiguracja:
        """Config serwera z kopii (odczyty lokalne liczą na nim); przed
        pobraniem kopii config laptopa."""
        return self._kopia.cfg if self._kopia is not None else self._cfg

    @property
    def entity_id(self) -> str:
        return self._podmiot

    @property
    def podmioty_serwera(self) -> tuple[PodmiotRejestru, ...] | None:
        """Podmioty rejestru serwera albo `None`, gdy listy nie udało się
        pobrać (okno bez połączenia)."""
        return self._podmioty

    @property
    def aktualny_stan_kopii(self) -> StanKopii:
        return self._stan_kopii

    def _wersja_kopii_zlecenia(self) -> str | None:
        """Znacznik kopii, na której ekran widzi dane w chwili zlecenia (wołane z
        wątku UI w `wykonaj`). Zapis idzie z tym znacznikiem, a nie z kopii z chwili
        wykonania: między kliknięciem a wykonaniem kopia może się odświeżyć, a
        użytkownik nie widział tej nowej."""
        return self._znacznik_kopii

    def odswiez_kopie(self) -> None:
        """Wołane z wątku UI: wkłada do kolejki pobranie kopii od nowa."""
        self._wloz(_OdswiezKopie())

    def pobierz_plik(self, token: object, sciezka_serwera: str | Path) -> None:
        """Wołane z wątku UI: wkłada do kolejki pobranie pliku serwera
        (z katalogów danych podmiotu) do katalogu podręcznego okna. Wynik
        wraca sygnałem `plik_pobrany(token, Path)` albo `plik_blad(token,
        wyjątek)`. Plik jest pobierany za każdym razem od nowa: serwer
        generuje pod tą samą nazwą nową zawartość (QR z kwotą po wpłacie,
        PDF po dosłaniu), więc kopia z poprzedniego pobrania bywa nieaktualna."""
        self._wloz(_PobierzPlik(token, str(sciezka_serwera)))

    @property
    def podmiot(self) -> str:
        """Podmiot, do którego łącze kieruje zapytania. Okno wpisuje go do `WynikNierozstrzygniety`."""
        return self._podmiot

    def sprawdz_stan_polecenia(self, token: object, command_id: str) -> None:
        """Wołane z wątku UI po `WynikNierozstrzygniety`: wkłada do kolejki
        pytanie serwera o stan polecenia o tym `command_id`. Wynik wraca
        sygnałem `stan_polecenia` albo `stan_polecenia_blad`. To odczyt:
        niczego nie wysyła ponownie."""
        self._wloz(_SprawdzStanPolecenia(token, command_id))

    def katalog_podreczny_pliku(self, sciezka_serwera: str | Path) -> Path:
        """Katalog podręczny jednego pliku serwera: osobny dla każdej ścieżki
        serwera, żeby dwa pliki o tej samej nazwie z różnych katalogów nie
        nadpisały się."""
        klucz = hashlib.sha256(str(sciezka_serwera).encode("utf-8")).hexdigest()[:16]
        return sesja.ustawienia_zdalne(self._cfg).katalog_kopii / "_pobrane" / self._podmiot / klucz

    # --- start i kopia ------------------------------------------------------

    def _otworz(self) -> None:
        try:
            self._lacze = self._fabryka_lacza(self._cfg)
            try:
                kopia = self._lacze.pobierz_kopie(self._podmiot, check_same_thread=False)
            except OknoError as brak_sieci:
                self._otworz_zapisana(brak_sieci)
            else:
                self._przyjmij_kopie(kopia, bez_polaczenia=False)
                self._pobierz_podmioty()
        except OknoError:
            raise
        except Exception as blad:
            raise OknoError(
                f"Okno nie przygotowało kopii ksiąg z serwera: {blad}\n"
                "CO SPRAWDZIĆ: sekcję [zdalny] configu, połączenie ssh z serwerem (klucz w agencie) i to, "
                "czy program na serwerze jest z tego samego wydania co okno (ta sama kompilacja).", kod="okno.start_zdalny"
            ) from blad

    def _otworz_zapisana(self, brak_sieci: OknoError) -> None:
        try:
            kopia = sesja.otworz_zapisana_kopie(self._cfg, entity_id=self._podmiot, check_same_thread=False)
        except OknoError as brak_kopii:
            raise OknoError(
                f"Nie ma połączenia z serwerem i okno nie ma zapisanej kopii ksiąg podmiotu {self._podmiot}.\n"
                f"Połączenie: {brak_sieci}\nKopia: {brak_kopii}\n"
                "CO ZROBIĆ: połącz się z siecią i uruchom okno ponownie. Kopia zapisuje się przy pierwszym "
                "udanym połączeniu.", kod="okno.start_zdalny"
            ) from brak_sieci
        self._przyjmij_kopie(kopia, bez_polaczenia=True, przyczyna=str(brak_sieci))

    def _przyjmij_kopie(
        self, kopia: sesja.KopiaDoOdczytu, *, bez_polaczenia: bool, przyczyna: str = ""
    ) -> None:
        self._kopia = kopia
        self._znacznik_kopii = str(kopia.metadane.znacznik_swiezosci)
        self.conn = kopia.conn
        pobrano = datetime.fromisoformat(kopia.metadane.pobrano)
        if pobrano.tzinfo is None:
            pobrano = pobrano.replace(tzinfo=UTC)
        self._ustaw_stan(StanKopii(pobrano=pobrano, bez_polaczenia=bez_polaczenia, przyczyna=przyczyna))

    def _ustaw_stan(self, stan: StanKopii) -> None:
        self._stan_kopii = stan
        self.stan_kopii.emit(stan)

    def _pobierz_podmioty(self) -> None:
        if self._lacze is None:
            return
        try:
            self._podmioty = tuple(self._lacze.podmioty())
        except (OknoError, OdmowaSerweraError, OdmowaZdalnaError, KodekZdalnyError) as blad:
            log.warning("zdalny: nie pobrano listy podmiotów: %s", _pierwsze_zdanie(str(blad)))

    def _przeladuj_kopie(self) -> None:
        """Pobiera kopię od nowa. Poprzednie połączenie z kopią jest zamykane
        przed podmianą (na Windows otwarty plik ją blokuje); gdy pobranie się
        nie uda, poprzednia kopia wraca z dysku, a wyjątek idzie dalej."""
        assert self._lacze is not None
        if self._kopia is not None:
            self._kopia.conn.close()
            self._kopia = None
            self.conn = None
        try:
            nowa = self._lacze.pobierz_kopie(self._podmiot, check_same_thread=False)
        except BaseException:
            self._przywroc_zapisana()
            raise
        self._przyjmij_kopie(nowa, bez_polaczenia=False)

    def _przywroc_zapisana(self) -> None:
        try:
            kopia = sesja.otworz_zapisana_kopie(self._cfg, entity_id=self._podmiot, check_same_thread=False)
        except OknoError as blad:
            log.error("zdalny: nie otwarto zapisanej kopii po nieudanym pobraniu: %s", blad)
            self._znacznik_kopii = None
            return
        self._kopia = kopia
        self._znacznik_kopii = str(kopia.metadane.znacznik_swiezosci)
        self.conn = kopia.conn

    def _kopia_lub_blad(self) -> sesja.KopiaDoOdczytu:
        if self._kopia is None:
            raise RuntimeError(
                "Okno nie ma otwartej kopii ksiąg (poprzednie pobranie się nie powiodło, a zapisanej kopii "
                "nie da się otworzyć). Użyj „Odśwież kopię” albo uruchom okno ponownie."
            )
        return self._kopia

    def _zamknij(self) -> None:
        super()._zamknij()
        self._kopia = None

    # --- zlecenia -----------------------------------------------------------

    def _obsluz(self, zadanie: _Zadanie | _OdswiezKopie | _PobierzPlik | _SprawdzStanPolecenia) -> None:
        if isinstance(zadanie, _OdswiezKopie):
            self._odswiez_na_zadanie()
            return
        if isinstance(zadanie, _SprawdzStanPolecenia):
            self._sprawdz_stan_na_zadanie(zadanie)
            return
        if isinstance(zadanie, _PobierzPlik):
            self._pobierz_plik_na_zadanie(zadanie)
            return
        super()._obsluz(zadanie)

    def _sprawdz_stan_na_zadanie(self, zadanie: _SprawdzStanPolecenia) -> None:
        assert self._lacze is not None
        try:
            odpowiedz = self._lacze.stan(self._podmiot, zadanie.command_id)
        except Exception as blad:  # noqa: BLE001 — porażka zapytania wraca do ekranu, wątek żyje dalej
            self.stan_polecenia_blad.emit(zadanie.token, blad)
        else:
            self.stan_polecenia.emit(zadanie.token, odpowiedz)

    def _pobierz_plik_na_zadanie(self, zadanie: _PobierzPlik) -> None:
        try:
            plik = self._pobierz_do_podrecznego(zadanie.sciezka)
        except Exception as blad:  # noqa: BLE001 — porażka pobrania wraca do ekranu, wątek żyje dalej
            self.plik_blad.emit(zadanie.token, blad)
        else:
            self.plik_pobrany.emit(zadanie.token, plik)

    def _pobierz_do_podrecznego(self, sciezka_serwera: str) -> Path:
        assert self._lacze is not None
        return self._lacze.pobierz_plik(self._podmiot, sciezka_serwera, self.katalog_podreczny_pliku(sciezka_serwera))

    def _odswiez_na_zadanie(self) -> None:
        self._ustaw_stan(replace(self._stan_kopii, odswiezanie=True))
        try:
            self._przeladuj_kopie()
            if self._podmioty is None:
                self._pobierz_podmioty()
        except OknoError as blad:
            self._ustaw_stan(
                replace(self._stan_kopii, odswiezanie=False, bez_polaczenia=True, przyczyna=str(blad))
            )
            return
        except Exception as blad:  # noqa: BLE001 — każda porażka odświeżenia zostaje w pigułce, okno żyje dalej
            log.warning("zdalny: nie odświeżono kopii: %s", blad)
            self._ustaw_stan(
                replace(
                    self._stan_kopii,
                    odswiezanie=False,
                    nieaktualna=True,
                    przyczyna=f"Nie udało się odświeżyć kopii: {_pierwsze_zdanie(str(blad))}",
                )
            )
            return
        self.kopia_odswiezona.emit()

    def _wykonaj_zadanie(self, zadanie: _Zadanie, kontekst: Kontekst) -> Any:
        wywolanie = _rozpakuj(zadanie.polecenie, zadanie.args, zadanie.kwargs)
        rodzaj = zdalne.rodzaj_wywolania(wywolanie.nazwa)
        if rodzaj == "odczyt_lokalny":
            kopia = self._kopia_lub_blad()
            return wywolanie.funkcja(
                kopia.cfg, kopia.conn, *wywolanie.args, kontekst=kontekst, **wywolanie.kwargs
            )
        if zadanie.entity_id != self._podmiot:
            raise RuntimeError(
                f"Zadanie „{wywolanie.nazwa}” zlecono dla podmiotu {zadanie.entity_id}, a ten wątek pracuje "
                f"na podmiocie {self._podmiot}. Nic nie zostało wysłane."
            )
        if rodzaj == "odczyt_serwera":
            if self._stan_kopii.bez_polaczenia:
                # Okno już wie, że serwera nie ma (pasek kopii to mówi): każdy
                # ekran z danymi serwera nie próbuje łączyć się osobno, tylko
                # dostaje ten sam typ co przy zerwanym łączu i pokazuje stan.
                raise OknoError(
                    "Okno nie ma połączenia z serwerem i pracuje tylko do odczytu na zapisanej kopii, a te "
                    "dane są tylko na serwerze. Nic nie zostało wysłane.\nCO ZROBIĆ: przywróć połączenie i "
                    "użyj „Odśwież kopię”.", kod="okno.brak_polaczenia"
                )
            return self._wykonaj_na_serwerze(wywolanie, zadanie, wersja_kopii=None, command_id=zadanie.command_id)
        return self._zapisz(wywolanie, zadanie)

    def _wykonaj_na_serwerze(
        self, wywolanie: _Wywolanie, zadanie: _Zadanie, *, wersja_kopii: str | None, command_id: str | None
    ) -> Any:
        assert self._lacze is not None
        nazwane = _bez_argumentow_serwera(wywolanie)
        try:
            return self._lacze.wykonaj(
                self._podmiot,
                wywolanie.nazwa,
                wywolanie.args,
                nazwane,
                powod=_powod(zadanie.opis, zadanie.id),
                wersja_kopii=wersja_kopii,
                potwierdzenie=wywolanie.potwierdzone and wywolanie.nazwa in zdalne.WYMAGAJA_POTWIERDZENIA,
                command_id=command_id,
            )
        except WynikNierozstrzygniety as blad:
            self._ustaw_stan(
                replace(
                    self._stan_kopii,
                    nieaktualna=True,
                    przyczyna=_pierwsze_zdanie(str(blad)),
                )
            )
            raise
        except OknoError as blad:
            self._ustaw_stan(replace(self._stan_kopii, bez_polaczenia=True, przyczyna=str(blad)))
            raise

    def _zapisz(self, wywolanie: _Wywolanie, zadanie: _Zadanie) -> Any:
        if wywolanie.nazwa in zdalne.WYMAGAJA_POTWIERDZENIA and not wywolanie.potwierdzone:
            raise OknoError(
                f"Zapis „{wywolanie.nazwa}” ma skutek nieodwracalny albo wychodzący poza księgę i wymaga "
                "jawnego potwierdzenia użytkownika. Nic nie zostało wysłane.", kod="okno.brak_potwierdzenia"
            )
        if self._stan_kopii.bez_polaczenia:
            raise OknoError(
                "Okno nie ma połączenia z serwerem i pracuje tylko do odczytu na zapisanej kopii. Nic nie "
                "zostało wysłane.\nCO ZROBIĆ: przywróć połączenie i użyj „Odśwież kopię”.", kod="okno.tylko_do_odczytu"
            )
        self._kopia_lub_blad()
        if zadanie.wersja_kopii is None:
            raise OknoError(
                "Okno nie miało kopii ksiąg w chwili zlecenia, więc nie wie, na czym użytkownik zdecydował. "
                "Nic nie zostało wysłane.\nCO ZROBIĆ: użyj „Odśwież kopię” i powtórz operację.",
                kod="okno.brak_kopii",
            )
        wywolanie, wersja_kopii = self._wgraj_pliki_z_laptopa(wywolanie, zadanie)
        wynik = self._wykonaj_zapis(wywolanie, zadanie, wersja_kopii=wersja_kopii, command_id=zadanie.command_id)
        self._odswiez_po_zapisie()
        return wynik

    def _wykonaj_zapis(
        self, wywolanie: _Wywolanie, zadanie: _Zadanie, *, wersja_kopii: str | None, command_id: str | None
    ) -> Any:
        try:
            return self._wykonaj_na_serwerze(wywolanie, zadanie, wersja_kopii=wersja_kopii, command_id=command_id)
        except WynikNierozstrzygniety:
            # Serwer mógł zapis wykonać mimo zerwanej odpowiedzi, więc kopia w oknie jest starsza niż jego dziennik.
            self._odswiez_po_wyniku_nieznanym()
            raise
        except OknoError:
            # Serwer nie odpowiedział (stan kopii ustawia `_wykonaj_na_serwerze`), więc jego dziennik się nie zmienił.
            raise
        except Exception:
            # Serwer odpowiedział odmową albo wyjątkiem adaptera. Wykonawca dopisał do dziennika rezerwację i
            # zakończenie, więc jego kopia jest już nieaktualna: odświeżamy ją przed oddaniem błędu ekranowi.
            self._odswiez_po_odmowie()
            raise

    def _wgraj_pliki_z_laptopa(
        self, wywolanie: _Wywolanie, zadanie: _Zadanie
    ) -> tuple[_Wywolanie, str | None]:
        """Zamienia `PlikZLaptopa` w argumentach plikowych zapisu na to, co
        przejdzie przez łącze (patrz `PlikZLaptopa`). Argument plikowy, który
        wymaga bajtów, a dostał zwykłą ścieżkę, to odmowa przed
        połączeniem: ścieżka laptopa nie ma jak dojść do serwera, a ścieżkę
        serwera wolno podać tylko tam, gdzie wykonawca przyjmuje ścieżkę
        serwera. Zwraca zapis bez plików z laptopa i znacznik kopii, na którym
        ten zapis ma pójść (po każdym wgraniu jest to kopia pobrana po nim)."""
        opis = zdalne.ZAPISY[wywolanie.nazwa]
        wiazanie = inspect.signature(wywolanie.funkcja).bind_partial(None, None, *wywolanie.args, **wywolanie.kwargs)
        wersja_kopii = zadanie.wersja_kopii
        for plik in opis.pliki:
            wartosc = wiazanie.arguments.get(plik.parametr)
            if plik.rodzaj == zdalne.LOKALNY_TYLKO:
                raise OknoError(
                    f"Zapis „{wywolanie.nazwa}” zakłada coś na tym komputerze i nie idzie przez łącze. "
                    "Nic nie zostało wysłane.", kod="okno.nieobslugiwane_zdalnie"
                )
            if plik.rodzaj == zdalne.BAJTY_ZASTEPUJA_WYWOLANIE:
                # Brak pliku (np. umowa bez skanu) nie jest ścieżką laptopa: wykonawca przyjmuje `None` na tym parametrze.
                if wartosc is None:
                    continue
                if not isinstance(wartosc, PlikZLaptopa):
                    raise OknoError(
                        f"Zapis „{wywolanie.nazwa}” przyjmuje plik z laptopa, a dostał zwykłą ścieżkę. Plik z "
                        "laptopa trzeba przekazać jako PlikZLaptopa (bajty idą na serwer). Nic nie zostało wysłane.", kod="okno.nieobslugiwane_zdalnie"
                    )
                bajty = self._wczytaj_plik_laptopa(wartosc.sciezka)
                return self._zastepca_z_bajtami(wywolanie, plik, wiazanie, wartosc, bajty), wersja_kopii
            if plik.rodzaj == zdalne.BAJTY_PRZEZ_ZAPIS and isinstance(wartosc, PlikZLaptopa):
                assert plik.zastepca is not None
                bajty = self._wczytaj_plik_laptopa(wartosc.sciezka)
                wgranie = _Wywolanie(
                    getattr(polecenia, plik.zastepca),
                    plik.zastepca,
                    (wartosc.rok, wartosc.sciezka.name, bajty),
                    {},
                    False,
                )
                wynik, wersja_kopii = self._wgraj_na_serwer(wgranie, zadanie, wersja_kopii)
                wiazanie.arguments[plik.parametr] = wynik
        argumenty = wiazanie.args[2:]
        nazwane = dict(wiazanie.kwargs)
        for wartosc in (*argumenty, *nazwane.values()):
            if isinstance(wartosc, PlikZLaptopa):
                raise OknoError(
                    f"Zapis „{wywolanie.nazwa}” dostał plik z laptopa w argumencie, który nie jest plikowy. "
                    "Nic nie zostało wysłane.", kod="okno.nieobslugiwane_zdalnie"
                )
        return replace(wywolanie, args=argumenty, kwargs=nazwane), wersja_kopii

    def _wgraj_na_serwer(
        self, wgranie: _Wywolanie, zadanie: _Zadanie, wersja_kopii: str | None
    ) -> tuple[Any, str | None]:
        """Wgranie pliku z laptopa jest osobnym poleceniem bez `command_id`, bo nie jest tym samym zapisem.
        Zmienia bazę serwera, więc zwraca znacznik kopii pobranej PO wgraniu: zapis, który pójdzie z
        poprzednim znacznikiem, serwer odrzuci jako nieaktualny. Gdy kopii nie da się odświeżyć, zapis się nie
        wykona, a okno mówi to wprost."""
        wynik = self._wykonaj_zapis(wgranie, zadanie, wersja_kopii=wersja_kopii, command_id=None)
        try:
            self._przeladuj_kopie()
        except Exception as blad:  # noqa: BLE001 — plik jest na serwerze, zapis bez świeżej kopii nie pójdzie
            przyczyna = _pierwsze_zdanie(str(blad))
            self._ustaw_stan(
                replace(
                    self._stan_kopii,
                    nieaktualna=True,
                    przyczyna=f"Plik wgrano, ale kopii nie udało się odświeżyć: {przyczyna}",
                )
            )
            raise OknoError(
                "Plik z laptopa jest już na serwerze, ale kopii nie udało się odświeżyć, więc zapis nie został "
                f"wykonany. Nic więcej nie zostało wysłane.\nCO ZROBIĆ: użyj „Odśwież kopię” i powtórz operację. ({przyczyna})",
                kod="okno.kopia_po_wgraniu",
            ) from blad
        self.kopia_odswiezona.emit()
        return wynik, self._wersja_kopii_zlecenia()

    @staticmethod
    def _zastepca_z_bajtami(
        wywolanie: _Wywolanie,
        plik: zdalne.ArgumentPlikowy,
        wiazanie: inspect.BoundArguments,
        wartosc: PlikZLaptopa,
        bajty: bytes,
    ) -> _Wywolanie:
        """Zapis z bajtami zamiast adaptera. Pozostałe argumenty idą nazwanie, bo zastępca może mieć
        parametry po `*` (np. `dodaj_umowe_z_bajtow`). Nazwa pliku idzie pod `plik.nazwa_parametr`, `rok` tylko
        wtedy, gdy `PlikZLaptopa` go niesie. Kolizja nazw to odmowa, a nie cicha podmiana argumentu."""
        assert plik.zastepca is not None
        nazwane = {k: v for k, v in wiazanie.arguments.items() if k not in ("cfg", "conn", plik.parametr)}
        if any(isinstance(v, PlikZLaptopa) for v in nazwane.values()):
            raise OknoError(
                f"Zapis „{wywolanie.nazwa}” dostał więcej niż jeden plik z laptopa. Nic nie zostało wysłane.",
                kod="okno.nieobslugiwane_zdalnie",
            )
        dolozone: dict[str, Any] = {plik.nazwa_parametr: wartosc.sciezka.name, "zawartosc": bajty}
        if wartosc.rok is not None:
            dolozone["rok"] = wartosc.rok
        kolizje = sorted(set(nazwane) & set(dolozone))
        if kolizje:
            raise OknoError(
                f"Zapis „{wywolanie.nazwa}” ma już argumenty {kolizje}, a plik z laptopa idzie pod tymi samymi nazwami. "
                "Nic nie zostało wysłane.",
                kod="okno.nieobslugiwane_zdalnie",
            )
        return _Wywolanie(
            getattr(polecenia, plik.zastepca),
            plik.zastepca,
            (),
            {**nazwane, **dolozone},
            wywolanie.potwierdzone,
        )

    @staticmethod
    def _wczytaj_plik_laptopa(sciezka: Path) -> bytes:
        try:
            return sciezka.read_bytes()
        except OSError as blad:
            raise OknoError(
                f"Nie udało się wczytać pliku {sciezka.name} z dysku laptopa: {blad}. Nic nie zostało wysłane.", kod="okno.plik_z_laptopa"
            ) from blad

    def _odswiez_po_zapisie(self) -> None:
        """Nowa kopia PRZED oddaniem wyniku ekranowi. Porażka odświeżenia nie
        może zgubić wyniku udanego zapisu: zostaje w pigułce. Udana zmiana
        kopii idzie sygnałem `kopia_odswiezona`, bo ekrany z danymi sprzed zapisu
        nie mogą być podstawą kolejnego zapisu."""
        try:
            self._przeladuj_kopie()
        except Exception as blad:  # noqa: BLE001 — zapis się udał, wynik ma dojść do ekranu
            log.warning("zdalny: zapis wykonany, kopii nie odswieżono: %s", blad)
            self._ustaw_stan(
                replace(
                    self._stan_kopii,
                    nieaktualna=True,
                    przyczyna=f"Zapis się udał, ale kopii nie udało się odświeżyć: {_pierwsze_zdanie(str(blad))}",
                )
            )
        else:
            self.kopia_odswiezona.emit()

    def _odswiez_po_wyniku_nieznanym(self) -> None:
        """Świeża kopia po `WynikNierozstrzygniety`. Błąd odświeżenia idzie tylko do logu: wyjątek zapisu
        ma dojść do ekranu, a stan kopii zostaje z `_wykonaj_na_serwerze`."""
        try:
            self._przeladuj_kopie()
        except Exception as blad:  # noqa: BLE001 — wynik nieznany idzie do ekranu niezależnie od odświeżenia
            log.warning("zdalny: po wyniku nierozstrzygniętym nie odświeżono kopii: %s", blad)
            return
        self._ustaw_stan(
            replace(
                self._stan_kopii,
                nieaktualna=True,
                przyczyna="wynik zapisu nieznany, serwer może jeszcze pracować",
            )
        )
        self.kopia_odswiezona.emit()

    def _odswiez_po_odmowie(self) -> None:
        """Serwer ma nowsze dane niż kopia, na której użytkownik zdecydował:
        okno pobiera nową kopię i pokazuje ekrany od nowa, a użytkownik klika
        jeszcze raz."""
        try:
            self._przeladuj_kopie()
        except Exception as blad:  # noqa: BLE001 — odmowa serwera idzie do ekranu niezależnie od odświeżenia
            log.warning("zdalny: po odmowie nie odświeżono kopii: %s", blad)
            self._ustaw_stan(
                replace(
                    self._stan_kopii,
                    nieaktualna=True,
                    przyczyna=f"Nie udało się odświeżyć kopii: {_pierwsze_zdanie(str(blad))}",
                )
            )
        else:
            self.kopia_odswiezona.emit()


def utworz_watek(cfg: Konfiguracja, entity_id: str | None = None) -> WatekBazy:
    """Wątek okna według configu: z sekcją `[zdalny]` okno pracuje na kopii z
    serwera (`WatekZdalny`, podmiot `entity_id` albo podmiot configu), bez
    niej na lokalnej bazie (`WatekBazy`)."""
    if "zdalny" in cfg.dane_surowe:
        return WatekZdalny(cfg, entity_id)
    return WatekBazy(cfg, cfg.sciezka("baza_danych"))
