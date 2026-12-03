"""Wątek roboczy okna pracującego na kopii ksiąg z serwera.

`WatekZdalny` ma ten sam interfejs co `WatekBazy` (`wykonaj`, `ustaw_powloke`,
`zatrzymaj`, sygnały `wynik_gotowy`, `blad`, `gotowy`, `blad_startu`, router
błędów), więc ekrany nie wiedzą, w którym trybie pracują. Zamiast bazy
otwiera lokalną kopię z serwera (tylko do odczytu), a każde zlecenie kieruje
według list `klienci.zdalne`:

- odczyt lokalny: adapter liczy na kopii i na configu serwera (z kopii);
- odczyt serwera i zapis: wywołanie przez łącze (`klienci.zdalny_klient`),
  w imieniu podmiotu tego wątku;
- funkcja spoza list: odmowa w oknie (`zdalne.AdapterPozaListamiError`), nigdy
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

Wyjątki łącza nie są tu tłumaczone: ekran dostaje `PolaczenieZdalneError`
(nic nie zmieniono), `WynikNierozstrzygniety` (zapis wysłany, wyniku brak) i
`OdmowaSerweraError` bez zmian typu, jak wyjątki domenowe w trybie lokalnym.
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from PySide6.QtCore import Signal

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.gui.stan_kopii import StanKopii
from eliczydlo.gui.watek_bazy import Polecenie, WatekBazy, _Zadanie
from eliczydlo.klienci import polecenia, sesja, zdalne
from eliczydlo.klienci.polecenia import PodmiotRejestru
from eliczydlo.klienci.wykonawca_zdalny import KOD_KOPIA_NIEAKTUALNA
from eliczydlo.klienci.zdalny_klient import (
    KlientZdalny,
    OdmowaSerweraError,
    PolaczenieZdalneError,
    WynikNierozstrzygniety,
)
from eliczydlo.klienci.zdalne_kodek import KodekZdalnyError, OdmowaZdalnaError

__all__ = [
    "BladStartuZdalnegoError",
    "BrakPotwierdzeniaError",
    "NieobslugiwaneWOknieZdalnymError",
    "Potwierdzone",
    "TrybTylkoDoOdczytuError",
    "WatekZdalny",
    "potwierdzone",
    "utworz_watek",
]

log = logging.getLogger(__name__)

#: Najdłuższy powód zlecenia, jaki przyjmuje wykonawca na serwerze.
_LIMIT_POWODU = 500


class BladStartuZdalnegoError(RuntimeError):
    """Okno nie mogło przygotować kopii ksiąg z serwera (brak połączenia i
    brak zapisanej kopii, odmowa serwera, kopia nie do otwarcia, zły
    `[zdalny]`). Treść mówi, co się stało i co sprawdzić; to ona idzie na
    ekran awaryjny."""


class BrakPotwierdzeniaError(RuntimeError):
    """Zapis o skutku nieodwracalnym albo wychodzącym poza księgę (wysyłka do
    KSeF albo bramki, zamknięcie okresu) zlecono bez jawnego potwierdzenia.
    Nic nie zostało wysłane."""


class TrybTylkoDoOdczytuError(RuntimeError):
    """Okno nie ma połączenia z serwerem i pracuje na zapisanej kopii, więc
    odmawia zapisów. Nic nie zostało wysłane."""


class NieobslugiwaneWOknieZdalnymError(RuntimeError):
    """Zlecenie, którego okno zdalne nie umie jeszcze przesłać na serwer
    (argument plikowy z laptopa, `partial` z argumentami pozycyjnymi). Nic nie
    zostało wysłane."""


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
                raise NieobslugiwaneWOknieZdalnymError(
                    "Polecenie z argumentami pozycyjnymi związanymi w functools.partial nie przechodzi przez "
                    "łącze zdalne: związane argumenty trafiłyby przed konfigurację i połączenie. Zwiąż je "
                    "jako nazwane."
                )
            kwargs = {**polecenie.keywords, **kwargs}
            polecenie = polecenie.func
        else:
            break
    nazwa = getattr(polecenie, "__name__", "")
    if not nazwa or getattr(polecenia, nazwa, None) is not polecenie:
        raise zdalne.AdapterPozaListamiError(
            f"Funkcja „{nazwa or polecenie!r}” nie jest adapterem z klienci/polecenia.py, więc okno zdalne "
            "jej nie wykona: ani na serwerze, ani lokalnie."
        )
    return _Wywolanie(polecenie, nazwa, args, kwargs, jest_potwierdzone)


@dataclass(frozen=True)
class _OdswiezKopie:
    """Zlecenie wewnętrzne w kolejce wątku: pobierz kopię od nowa."""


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

    def odswiez_kopie(self) -> None:
        """Wołane z wątku UI: wkłada do kolejki pobranie kopii od nowa."""
        self._kolejka.put(_OdswiezKopie())

    # --- start i kopia ------------------------------------------------------

    def _otworz(self) -> None:
        try:
            self._lacze = self._fabryka_lacza(self._cfg)
            try:
                kopia = self._lacze.pobierz_kopie(self._podmiot, check_same_thread=False)
            except PolaczenieZdalneError as brak_sieci:
                self._otworz_zapisana(brak_sieci)
            else:
                self._przyjmij_kopie(kopia, bez_polaczenia=False)
                self._pobierz_podmioty()
        except BladStartuZdalnegoError:
            raise
        except Exception as blad:
            raise BladStartuZdalnegoError(
                f"Okno nie przygotowało kopii ksiąg z serwera: {blad}\n"
                "CO SPRAWDZIĆ: sekcję [zdalny] configu, połączenie ssh z serwerem (klucz w agencie) i to, "
                "czy program na serwerze ma tę samą wersję co okno."
            ) from blad

    def _otworz_zapisana(self, brak_sieci: PolaczenieZdalneError) -> None:
        try:
            kopia = sesja.otworz_zapisana_kopie(self._cfg, entity_id=self._podmiot, check_same_thread=False)
        except sesja.KopiaDoOdczytuError as brak_kopii:
            raise BladStartuZdalnegoError(
                f"Nie ma połączenia z serwerem i okno nie ma zapisanej kopii ksiąg podmiotu {self._podmiot}.\n"
                f"Połączenie: {brak_sieci}\nKopia: {brak_kopii}\n"
                "CO ZROBIĆ: połącz się z siecią i uruchom okno ponownie. Kopia zapisuje się przy pierwszym "
                "udanym połączeniu."
            ) from brak_sieci
        self._przyjmij_kopie(kopia, bez_polaczenia=True, przyczyna=str(brak_sieci))

    def _przyjmij_kopie(
        self, kopia: sesja.KopiaDoOdczytu, *, bez_polaczenia: bool, przyczyna: str = ""
    ) -> None:
        self._kopia = kopia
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
        except (PolaczenieZdalneError, OdmowaSerweraError, OdmowaZdalnaError, KodekZdalnyError) as blad:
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
        except sesja.KopiaDoOdczytuError as blad:
            log.error("zdalny: nie otwarto zapisanej kopii po nieudanym pobraniu: %s", blad)
            return
        self._kopia = kopia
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

    def _obsluz(self, zadanie: _Zadanie | _OdswiezKopie) -> None:
        if isinstance(zadanie, _OdswiezKopie):
            self._odswiez_na_zadanie()
            return
        super()._obsluz(zadanie)

    def _odswiez_na_zadanie(self) -> None:
        self._ustaw_stan(replace(self._stan_kopii, odswiezanie=True))
        try:
            self._przeladuj_kopie()
            if self._podmioty is None:
                self._pobierz_podmioty()
        except PolaczenieZdalneError as blad:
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
            return self._wykonaj_na_serwerze(wywolanie, zadanie, wersja_kopii=None)
        return self._zapisz(wywolanie, zadanie)

    def _wykonaj_na_serwerze(
        self, wywolanie: _Wywolanie, zadanie: _Zadanie, *, wersja_kopii: str | None
    ) -> Any:
        assert self._lacze is not None
        try:
            return self._lacze.wykonaj(
                self._podmiot,
                wywolanie.nazwa,
                wywolanie.args,
                wywolanie.kwargs,
                powod=_powod(zadanie.opis, zadanie.id),
                wersja_kopii=wersja_kopii,
                potwierdzenie=wywolanie.potwierdzone and wywolanie.nazwa in zdalne.WYMAGAJA_POTWIERDZENIA,
            )
        except PolaczenieZdalneError as blad:
            self._ustaw_stan(replace(self._stan_kopii, bez_polaczenia=True, przyczyna=str(blad)))
            raise
        except WynikNierozstrzygniety as blad:
            self._ustaw_stan(
                replace(
                    self._stan_kopii,
                    nieaktualna=True,
                    przyczyna=_pierwsze_zdanie(str(blad)),
                )
            )
            raise

    def _zapisz(self, wywolanie: _Wywolanie, zadanie: _Zadanie) -> Any:
        opis = zdalne.ZAPISY[wywolanie.nazwa]
        if any(plik.rodzaj in (zdalne.BAJTY_ZASTEPUJA_WYWOLANIE, zdalne.BAJTY_PRZEZ_ZAPIS) for plik in opis.pliki):
            raise NieobslugiwaneWOknieZdalnymError(
                f"Zapis „{wywolanie.nazwa}” przyjmuje plik z laptopa, a okno zdalne nie przesyła jeszcze "
                "plików na serwer. Nic nie zostało wysłane."
            )
        if wywolanie.nazwa in zdalne.WYMAGAJA_POTWIERDZENIA and not wywolanie.potwierdzone:
            raise BrakPotwierdzeniaError(
                f"Zapis „{wywolanie.nazwa}” ma skutek nieodwracalny albo wychodzący poza księgę i wymaga "
                "jawnego potwierdzenia użytkownika. Nic nie zostało wysłane."
            )
        if self._stan_kopii.bez_polaczenia:
            raise TrybTylkoDoOdczytuError(
                "Okno nie ma połączenia z serwerem i pracuje tylko do odczytu na zapisanej kopii. Nic nie "
                "zostało wysłane.\nCO ZROBIĆ: przywróć połączenie i użyj „Odśwież kopię”."
            )
        kopia = self._kopia_lub_blad()
        znacznik = kopia.metadane.znacznik_swiezosci
        try:
            wynik = self._wykonaj_na_serwerze(wywolanie, zadanie, wersja_kopii=str(znacznik))
        except OdmowaSerweraError as odmowa:
            if odmowa.kod == KOD_KOPIA_NIEAKTUALNA:
                self._odswiez_po_odmowie()
            raise
        self._odswiez_po_zapisie()
        return wynik

    def _odswiez_po_zapisie(self) -> None:
        """Nowa kopia PRZED oddaniem wyniku ekranowi. Porażka odświeżenia nie
        może zgubić wyniku udanego zapisu: zostaje w pigułce."""
        try:
            self._przeladuj_kopie()
        except Exception as blad:  # noqa: BLE001 — zapis się udał, wynik ma dojść do ekranu
            log.warning("zdalny: zapis wykonany, kopii nie odświeżono: %s", blad)
            self._ustaw_stan(
                replace(
                    self._stan_kopii,
                    nieaktualna=True,
                    przyczyna=f"Zapis się udał, ale kopii nie udało się odświeżyć: {_pierwsze_zdanie(str(blad))}",
                )
            )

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
