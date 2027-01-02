"""Przełączenie firmy na nowe księgi: sprawdzenie, zgoda, podgląd i wykonanie.

`sprawdz` i `zatwierdz` działają przy pracującym starym programie i nie zmieniają starej bazy.
`wykonaj` działa tylko w osobnym procesie CLI. Stara baza jest zablokowana od kopii do zwolnienia,
a nowy plik powstaje pod nazwą roboczą. Dopiero zmiana nazwy przełącza firmę.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import tomllib
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from eliczydlo import __version__
from eliczydlo.operacje.blokada import zajmij, zwolnij
from eliczydlo.przeniesienie import blokady, gotowosc
from eliczydlo.przeniesienie.alarm import plik_wal, rozmiar_i_zmiana, skroty_starej
from eliczydlo.przeniesienie.blokada import uzupelnij_znacznik, zablokuj
from eliczydlo.przeniesienie.budowa import OPISY_DIR, odmowa_niegotowych, zbuduj
from eliczydlo.przeniesienie.cel import WyborSprawy
from eliczydlo.przeniesienie.dowod import skrot_tabeli
from eliczydlo.przeniesienie.opis import OpisModulu, wczytaj_gotowe
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.przeniesienie.zrodlo import otworz_kopie, schemat
from eliczydlo.silnik import baza, potwierdzenie
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.kopia import katalog_kopii_firmy, kopie, zrob_kopie
from eliczydlo.silnik.baza.kopiowanie import czy_brak_miejsca, skopiuj_baze
from eliczydlo.silnik.kodek import do_json, z_json
from eliczydlo.silnik.kontekst import KontekstProgramu
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja, zajeta
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import (
    StanFirmy,
    StanZnacznika,
    Znacznik,
    _czytaj_znacznik,
    sciezka_nowej,
    sciezka_starej,
    stan_firmy,
    zapisz_znacznik,
)

NAZWA_ROBOCZEJ = "eliczydlo.ksiegi.robocza"
NAZWA_PODGLADU = "eliczydlo.podglad.sqlite"
KATALOG_PRZENIESIENIA = "przeniesienie"
KATALOG_SPRAWDZENIA = "sprawdzenie"
# Blokada pliku w `blokady/` obok starej bazy: trzyma ją tylko żywe sprawdzenie, więc katalog po przerwanym zostaje do posprzątania
BLOKADA_SPRAWDZENIA = "przeniesienie-sprawdz"
NAZWA_RAPORTU = "raport.json"
NAZWA_ZATWIERDZENIA = "zatwierdzenie.json"
# Odmowa zgody wskazuje polecenie, którym się ją daje, bo samo zdanie nie mówi, co wpisać.
_CO_DALEJ_ZATWIERDZ = (
    "Zatwierdź raport poleceniem: eliczydlo przeniesienie zatwierdz --config PLIK --skrot SKROT, "
    "gdzie SKROT to skrót z wyniku sprawdzenia."
)
NAZWA_KOPII_STAREJ = "stara.db"
NAZWA_NOWEJ_SPRAWDZENIA = "nowa.sqlite"
# Katalog kopii powstaje z tą końcówką i dostaje nazwę z czasem dopiero po sprawdzeniu kopii.
KONCOWKA_NIEPELNEJ = ".niepelna"
# Pliki, które SQLite zostawia obok bazy w trakcie zapisu, a po przerwaniu procesu nie sprząta.
_KONCOWKI_SQLITE = ("-journal", "-wal", "-shm")
# Tabele wysyłek, w których pusty `wynik` oznacza wysyłkę bez znanego wyniku.
TABELE_WYSYLEK = ("proba_wysylki_jpk", "proba_wysylki_jpk_v7k", "proba_wysylki_ksef")
# Zapas miejsca na dysku ponad rozmiar starej bazy z `-wal`, bo kopia i nowy plik zajmują go razem.
MNOZNIK_MIEJSCA = 4
# Kopia dzienna idzie przy starcie programu, więc komunikat o jej braku mówi, kiedy ponowi próbę i co zrobić od ręki.
_KOPIA_DZIENNA = (
    "Kopia dzienna powstaje przy starcie programu na komputerze z księgami, najwyżej jedna dziennie. "
    "Serwer takiej kopii sam nie robi."
)
_KOPIA_RECZNIE = "Zrób kopię teraz operacją „Zrób kopię”."
_ZNACZNIK_NIEUZUPELNIONY = (
    "Znacznik przełączenia nie jest uzupełniony. Stara baza może być w użyciu. "
    "Zamknij inne programy korzystające z tej firmy i uruchom przełączenie ponownie."
)


@dataclass(frozen=True, slots=True)
class Zatwierdzenie:
    """Zgoda użytkownika na konkretny raport. `skrot` to skrót raportu, na który się zgodzono."""

    skrot: str
    wybory: tuple[WyborSprawy, ...]
    osoba: str
    czas: datetime
    # Polecenie, które zgodę zapisało. Powtórka z tym id oddaje zgodę bez jej przepisywania.
    id_polecenia: str


@dataclass(frozen=True, slots=True)
class PolecenieWykonaj:
    skrot_raportu: str


@dataclass(frozen=True, slots=True)
class PodgladWykonania:
    """Wszystko, co decyduje o skutku `wykonaj`. Nie zawiera bieżącego czasu, więc skrót jest stały."""

    skrot_raportu: str
    skutki: tuple[str, ...]
    raport: Raport
    zatwierdzenie: Zatwierdzenie


@dataclass(frozen=True, slots=True)
class WynikPrzelaczenia:
    stan_firmy: StanFirmy
    powtorzone: bool
    ostrzezenia: tuple[str, ...]


def sprawdz(k: KontekstProgramu, wybory: tuple[WyborSprawy, ...], *, podglad: bool = False) -> Raport:
    """Buduje nowy plik z kopii starej bazy i zapisuje raport. Stara baza zostaje bez zmian.

    Z `podglad=True` plik zostaje jako `eliczydlo.podglad.sqlite`, który strona otwiera tylko do odczytu.
    """
    _wymagaj_lokalnej(k)
    stara = stara_firmy(k)
    _wymagaj_starej(k, stara)
    blokada = zajmij(stara, BLOKADA_SPRAWDZENIA)
    if blokada is None:
        raise Odmowa(
            kod="przeniesienie.praca_w_toku",
            komunikat="Sprawdzenie tej firmy już trwa w innym procesie.",
            co_dalej="Poczekaj, aż tamto sprawdzenie się skończy, i uruchom je ponownie.",
        )
    try:
        return _sprawdz_pod_blokada(k, stara, wybory, podglad=podglad)
    except (OSError, sqlite3.Error) as blad:
        if czy_brak_miejsca(blad):
            # Częściowy raport zostaje w katalogu firmy poza katalogiem pracy, więc usuwamy go tu.
            _usun_plik(katalog_przeniesienia(stara) / (NAZWA_RAPORTU + ".tmp"))
            raise Odmowa(
                kod="przeniesienie.brak_miejsca",
                komunikat="Na dysku zabrakło miejsca na sprawdzenie przeniesienia. Stara baza nie została zmieniona.",
                co_dalej="Zwolnij miejsce na dysku i uruchom sprawdzenie ponownie.",
            ) from blad
        raise
    finally:
        zwolnij(blokada)


def _sprawdz_pod_blokada(
    k: KontekstProgramu, stara: Path, wybory: tuple[WyborSprawy, ...], *, podglad: bool
) -> Raport:
    # Blokada jest nasza, więc katalog pracy zostawiony po przerwanym sprawdzeniu nikt nie używa i można go usunąć
    katalog = katalog_przeniesienia(stara)
    # Odpowiedź raz podana zostaje do końca, więc sprawdzenie bierze odpowiedzi poprzedniego raportu; nowe zastępują je na tę samą sprawę
    wybory = _scal_wybory(_wybory_raportu(katalog), wybory)
    pracy = katalog / KATALOG_SPRAWDZENIA
    _usun_katalog(pracy)
    _usun_plik(stara.parent / NAZWA_PODGLADU)
    pracy.mkdir(parents=True)
    try:
        kopia = pracy / NAZWA_KOPII_STAREJ
        _kopia_do_odczytu(stara, kopia)
        nowa = pracy / NAZWA_NOWEJ_SPRAWDZENIA
        raport = zbuduj(kopia, config_firmy(k), nowa, _moduly(), wybory, k.zegar, czesciowo=True)
        zapisz_plik(katalog / NAZWA_RAPORTU, do_json(raport))
        if podglad and nowa.exists():
            os.replace(nowa, stara.parent / NAZWA_PODGLADU)
    finally:
        _usun_katalog(pracy)
    return raport


def zatwierdz(k: KontekstProgramu, skrot: str, wybory: tuple[WyborSprawy, ...]) -> None:
    """Zapisuje zgodę na raport o tym skrócie. Inny skrót albo otwarta sprawa nic nie zapisują.

    Zgoda bierze odpowiedzi z raportu, bo to z nimi liczono skrót. Podane w zgodzie muszą się z nimi zgadzać.
    """
    _wymagaj_lokalnej(k)
    stara = stara_firmy(k)
    _wymagaj_starej(k, stara)
    katalog = katalog_przeniesienia(stara)
    raport = _czytaj_raport(katalog)
    if raport.skrot != skrot:
        raise Odmowa(
            kod="przeniesienie.raport_nieaktualny",
            komunikat="Zgoda dotyczy innego raportu niż ostatni wynik sprawdzenia.",
            co_dalej="Uruchom sprawdzenie jeszcze raz i zatwierdź raport z ekranu.",
        )
    if raport.sprawy:
        raise Odmowa(
            kod="przeniesienie.sprawy_otwarte",
            komunikat=f"Otwarte sprawy: {len(raport.sprawy)}.",
            co_dalej="Rozstrzygnij sprawy i uruchom sprawdzenie ponownie.",
        )
    _odmowa_raportu(raport)
    _odmowa_niegotowych(raport)
    if wybory and pary_wyborow(wybory) != pary_wyborow(raport.wybory):
        raise Odmowa(
            kod="przeniesienie.raport_nieaktualny",
            komunikat="Odpowiedzi na sprawy nie zgadzają się z ostatnim sprawdzeniem.",
            co_dalej="Uruchom sprawdzenie jeszcze raz i zatwierdź raport z ekranu.",
        )
    zatwierdzenie = Zatwierdzenie(
        skrot=skrot,
        wybory=raport.wybory,
        osoba=k.wykonawca.osoba,
        czas=k.zegar.teraz(),
        id_polecenia=id_polecenia_programu(k),
    )
    zapisz_plik(katalog / NAZWA_ZATWIERDZENIA, do_json(zatwierdzenie))


def podglad_wykonaj(k: KontekstProgramu, p: PolecenieWykonaj) -> PodgladWykonania:
    """Pokazuje, co `wykonaj` zrobi, bez zapisu. Brak zgody albo nowszy raport to odmowa."""
    _wymagaj_lokalnej(k)
    stara = stara_firmy(k)
    _wymagaj_starej(k, stara)
    katalog = katalog_przeniesienia(stara)
    zatwierdzenie = _czytaj_zatwierdzenie(katalog)
    if zatwierdzenie.skrot != p.skrot_raportu:
        raise Odmowa(
            kod="przeniesienie.brak_zatwierdzenia",
            komunikat="Ostatnia zgoda dotyczy innego raportu.",
            co_dalej=_CO_DALEJ_ZATWIERDZ,
        )
    raport = _czytaj_raport(katalog)
    if raport.skrot != p.skrot_raportu:
        raise Odmowa(
            kod="przeniesienie.raport_nieaktualny",
            komunikat="Po zgodzie uruchomiono sprawdzenie, które dało inny raport.",
            co_dalej="Zatwierdź raport z ostatniego sprawdzenia.",
        )
    if raport.sprawy:
        raise Odmowa(
            kod="przeniesienie.sprawy_otwarte",
            komunikat=f"Otwarte sprawy: {len(raport.sprawy)}.",
            co_dalej="Rozstrzygnij sprawy i uruchom sprawdzenie ponownie.",
        )
    _odmowa_raportu(raport)
    _odmowa_niegotowych(raport)
    nowa = sciezka_nowej(stara)
    return PodgladWykonania(
        skrot_raportu=p.skrot_raportu,
        skutki=_skutki(nowa, raport),
        raport=raport,
        zatwierdzenie=zatwierdzenie,
    )


def _odmowa_niegotowych(raport: Raport) -> None:
    """Raport bez kompletu modułów nie przechodzi ani zgody, ani podglądu, więc odmowa wymienia wszystkie."""
    if raport.pelny and not raport.brakujace_moduly:
        return
    raise odmowa_niegotowych(raport.brakujace_moduly)


def _odmowa_raportu(raport: Raport) -> None:
    """Pierwsza odmowa z budowy, np. karta podatkowa, odmawia zgody i przełączenia.

    Wspólna dla `zatwierdz` i `podglad_wykonaj`, więc CLI i strona dostają ten sam kod i opis."""
    if raport.odmowy:
        pierwsza = raport.odmowy[0]
        raise Odmowa(kod=pierwsza.kod, komunikat=pierwsza.opis, co_dalej=pierwsza.co_dalej)


def _skutki(nowa: Path, raport: Raport) -> tuple[str, ...]:
    # Tylko nazwy pliku i tabel, bez ścieżek komputera: skutek opisuje firmę, a nie miejsce na dysku.
    pominiete = (f"Tabele pominięte w raporcie: {', '.join(raport.pominiete)}.",) if raport.pominiete else ()
    return (
        f"Firma przejdzie na nowe księgi w pliku {nowa.name}.",
        "Stara baza przestaje być używana po przełączeniu.",
        *pominiete,
    )


def wykonaj(k: KontekstProgramu, p: PolecenieWykonaj) -> WynikPrzelaczenia:
    """Przełącza firmę na nowe księgi. Powtórzenie z tym samym `id_polecenia` po przerwaniu kończy pracę."""
    _wymagaj_lokalnej(k)
    stara = stara_firmy(k)
    if stan_firmy(stara) is StanFirmy.NOWA:
        return _powtorzenie(k, stara)
    _wymagaj_starej(k, stara)
    _sprzatnij_zostawiona_robocza(stara)
    podglad = podglad_wykonaj(k, p)
    potwierdzenie.sprawdz(k, podglad)
    return _przelacz(k, stara, podglad.zatwierdzenie)


def _przelacz(k: KontekstProgramu, stara: Path, zatwierdzenie: Zatwierdzenie) -> WynikPrzelaczenia:
    id_polecenia = id_polecenia_programu(k)
    config = config_firmy(k)
    katalog = katalog_przeniesienia(stara)
    robocza = stara.parent / NAZWA_ROBOCZEJ
    nowa = sciezka_nowej(stara)
    rozpoczeto = k.zegar.teraz()

    _krok(1)
    _wolne_miejsce(stara)
    _krok(2)
    polaczenie = zablokuj(stara)
    kopia_dir: Path | None = None
    przeniesiono = False
    try:
        # Blokada jest nasza, więc plik roboczy po przerwanym procesie nikt nie czyta i można go usunąć.
        _usun_robocza(robocza)
        _krok(3)
        kopia, kopia_sha256 = _kopia_starej(polaczenie, katalog, stara, k.zegar)
        kopia_dir = kopia.parent
        _krok(4)
        _kontrola_przed_budowa(kopia, config)
        _krok(5)
        raport = zbuduj(kopia, config, robocza, _moduly(), zatwierdzenie.wybory, k.zegar, czesciowo=False)
        _kontrola_po_budowie(raport, zatwierdzenie, robocza)
        _krok(6)
        if not raport.zgodny:
            raise Odmowa(
                kod="przeniesienie.niezgodne",
                komunikat="Dowód nie zgadza się ze starą bazą, więc nowy plik nie powstaje.",
                co_dalej="Zgłoś błąd programu z raportem sprawdzenia.",
            )
        _krok(7)
        _zapisz_ksiegi(robocza, kopia, kopia_sha256, raport, zatwierdzenie, k, id_polecenia, rozpoczeto)
        _krok(8)
        if nowa.exists():
            raise Odmowa(
                kod="przeniesienie.juz_przelaczona",
                komunikat="Nowy plik ksiąg już istnieje.",
                co_dalej="Pracuj w nowym programie.",
            )
        _nadaj_tryb_starej(robocza, stara)
        os.replace(robocza, nowa)
        przeniesiono = True
        fsync_katalogu(stara.parent)
        _krok(9)
        _zapisz_przelaczenie(stara, id_polecenia, k.zegar.teraz())
        _krok(10)
    except BaseException:
        # Odmowa albo przerwanie przed zmianą nazwy nie zostawia ani pliku roboczego, ani kopii tego przebiegu.
        if not przeniesiono:
            _usun_robocza(robocza)
            if kopia_dir is not None:
                _usun_katalog(kopia_dir)
        raise
    finally:
        polaczenie.close()
    ostrzezenia = _pierwsza_kopia(nowa, stara, config, k.zegar)
    return WynikPrzelaczenia(stan_firmy=StanFirmy.NOWA, powtorzone=False, ostrzezenia=ostrzezenia)


def _powtorzenie(k: KontekstProgramu, stara: Path) -> WynikPrzelaczenia:
    """Firma już jest w nowym programie. Ten sam `id_polecenia` oznacza powtórzenie przerwanego przełączenia."""
    id_polecenia = id_polecenia_programu(k)
    with closing(baza.otworz(sciezka_nowej(stara), tylko_odczyt=True)) as nowa:
        wiersz = nowa.execute(
            "SELECT id_polecenia, zakonczono FROM przeniesienie_ksiag ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if wiersz is None or wiersz[0] != id_polecenia:
        raise Odmowa(
            kod="przeniesienie.juz_przelaczona",
            komunikat="Firma jest już w nowych księgach po innym przełączeniu.",
            co_dalej="Pracuj w nowym programie. Cofnięcie jest w ekranie Nowe księgi.",
        )
    # Przerwanie po zmianie nazwy mogło zostawić stary znacznik, więc dokańczamy go tak samo jak przy starcie:
    # pod blokadą starej bazy, żeby nie nadpisać znacznika cofnięcia, które trwa w innym procesie.
    uzupelnij_znacznik(stara)
    ostrzezenia = _ostrzezenia_powtorki(stara, config_firmy(k), wiersz[1])
    return WynikPrzelaczenia(stan_firmy=StanFirmy.NOWA, powtorzone=True, ostrzezenia=ostrzezenia)


def _ostrzezenia_powtorki(stara: Path, config: Path, zakonczono: str) -> tuple[str, ...]:
    """Ostrzeżenia powtórzenia: znacznik bez `przelaczono` i brak kopii od przełączenia.

    `uzupelnij_znacznik` po cichu nic nie zapisuje, gdy stara baza jest zajęta, więc znacznik sprawdza się po nim.
    Bez znacznika zniknięcie nowego pliku oddałoby firmę starym księgom, więc o tym trzeba powiedzieć.
    """
    ostrzezenia: tuple[str, ...] = () if _znacznik_przelaczono(stara) else (_ZNACZNIK_NIEUZUPELNIONY,)
    return ostrzezenia + _brak_kopii_po_przelaczeniu(config, zakonczono)


def _znacznik_przelaczono(stara: Path) -> bool:
    try:
        znacznik = _czytaj_znacznik(stara)
    except ValueError:
        # Nieczytelny znacznik nie potwierdza przełączenia, więc traktujemy go jak brak.
        return False
    return znacznik is not None and znacznik.stan is StanZnacznika.PRZELACZONO


def zapisany_przelaczenie(k: KontekstProgramu) -> tuple[str, str] | None:
    """Id i skrót raportu ostatniego przełączenia, gdy firma jest już w nowych księgach. Tylko odczyt."""
    stara = stara_firmy(k)
    if stan_firmy(stara) is not StanFirmy.NOWA:
        return None
    with closing(baza.otworz(sciezka_nowej(stara), tylko_odczyt=True)) as nowa:
        wiersz = nowa.execute(
            "SELECT id_polecenia, raport_json FROM przeniesienie_ksiag ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if wiersz is None:
        return None
    return wiersz[0], z_json(Raport, wiersz[1]).skrot


def powtorka(k: KontekstProgramu) -> WynikPrzelaczenia:
    """Powtórka przerwanego przełączenia z tym samym id. Firma już jest w nowych księgach, więc oddaje wynik bez zmian."""
    return _powtorzenie(k, stara_firmy(k))


def _krok(numer: int) -> None:
    """Punkt przed krokiem W`numer`. Zwykły przebieg nic nie robi, a test przerwania go podmienia i zabija proces."""
    return None


def _kopia_do_odczytu(stara: Path, kopia: Path) -> None:
    # Stara baza jest tylko czytana, więc sprawdzenie nie zmienia ani pliku, ani `-wal`.
    with closing(baza.otworz(stara, tylko_odczyt=True)) as zrodlo:
        try:
            skopiuj_baze(zrodlo, kopia)
        except sqlite3.OperationalError as blad:
            if zajeta(blad):
                raise _baza_w_uzyciu(blad) from blad
            raise


def _baza_w_uzyciu(blad: sqlite3.Error) -> Odmowa:
    # Ten sam komunikat co przy zablokowaniu do przełączenia, bo to ta sama przyczyna dla użytkownika.
    return Odmowa(
        kod="przeniesienie.baza_w_uzyciu",
        komunikat=f"Stara baza jest w użyciu: {blad}.",
        co_dalej="Zamknij stary program i pozostałe połączenia do tej firmy, a potem uruchom przełączenie ponownie.",
    )


def _kopia_starej(polaczenie: sqlite3.Connection, katalog: Path, stara: Path, zegar: Zegar) -> tuple[Path, str]:
    _usun_niepelne(katalog)
    chwila = zegar.teraz()
    nazwa = chwila.strftime("%Y%m%dT%H%M%S") + f"{chwila.microsecond:06d}"
    niepelna = katalog / (nazwa + KONCOWKA_NIEPELNEJ)
    niepelna.mkdir(parents=True)
    plik = niepelna / NAZWA_KOPII_STAREJ
    try:
        # Kopia z tego samego połączenia, które trzyma blokadę, więc odpowiada stanie starej bazy z chwili W2.
        with closing(baza.otworz(plik)) as cel:
            polaczenie.backup(cel)
        with closing(baza.otworz(plik, tylko_odczyt=True)) as sprawdzana:
            stan = sprawdzana.execute("PRAGMA quick_check").fetchone()[0]
        if stan != "ok":
            raise ValueError(f"Kopia starej bazy nie przeszła sprawdzenia: {stan}")
        _nadaj_tryb_starej(plik, stara)
    except BaseException:
        _usun_katalog(niepelna)
        raise
    gotowa = katalog / nazwa
    niepelna.rename(gotowa)
    kopia = gotowa / NAZWA_KOPII_STAREJ
    return kopia, _sha256(kopia)


def _kontrola_przed_budowa(kopia: Path, config: Path) -> None:
    # Schemat sprawdza czytnik starego pliku, a praca w toku to wyłącznie odczyt kopii.
    otworz_kopie(kopia, config).zamknij()
    with closing(baza.otworz(kopia, tylko_odczyt=True)) as conn:
        praca = _praca_w_toku(conn)
    if praca:
        raise Odmowa(
            kod="przeniesienie.praca_w_toku",
            komunikat="Są sprawy w toku: " + "; ".join(praca) + ".",
            co_dalej="Poczekaj, aż zadania i wysyłki się zakończą, a potem uruchom przełączenie ponownie.",
        )


def _praca_w_toku(conn: sqlite3.Connection) -> tuple[str, ...]:
    opisy: list[str] = []
    zadania = conn.execute("SELECT COUNT(*) FROM kolejka_zadan WHERE stan IN ('oczekuje', 'w_toku')").fetchone()[0]
    if zadania:
        opisy.append(f"zadań w kolejce {zadania}")
    pliki = conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone()[0]
    if pliki:
        opisy.append(f"plików oczekujących {pliki}")
    for tabela in TABELE_WYSYLEK:
        bez_wyniku = conn.execute(f"SELECT COUNT(*) FROM {tabela} WHERE wynik IS NULL").fetchone()[0]
        if bez_wyniku:
            opisy.append(f"wysyłek bez znanego wyniku w {tabela}: {bez_wyniku}")
    return tuple(opisy)


def _kontrola_po_budowie(raport: Raport, zatwierdzenie: Zatwierdzenie, robocza: Path) -> None:
    if not raport.pelny or raport.brakujace_moduly:
        _usun_plik(robocza)
        raise odmowa_niegotowych(raport.brakujace_moduly)
    if raport.skrot != zatwierdzenie.skrot:
        _usun_plik(robocza)
        raise Odmowa(
            kod="przeniesienie.raport_nieaktualny",
            komunikat="Dane firmy zmieniły się po zgodzie, więc raport nie pasuje do zatwierdzenia.",
            co_dalej="Uruchom sprawdzenie, zatwierdź nowy raport i przełącz ponownie.",
        )
    if raport.sprawy:
        _usun_plik(robocza)
        raise Odmowa(
            kod="przeniesienie.sprawy_otwarte",
            komunikat=f"Otwarte sprawy: {len(raport.sprawy)}.",
            co_dalej="Rozstrzygnij sprawy i uruchom sprawdzenie ponownie.",
        )


def _zapisz_ksiegi(
    robocza: Path,
    kopia: Path,
    kopia_sha256: str,
    raport: Raport,
    zatwierdzenie: Zatwierdzenie,
    k: KontekstProgramu,
    id_polecenia: str,
    rozpoczeto: datetime,
) -> None:
    moduly = _moduly()
    with closing(baza.otworz(kopia, tylko_odczyt=True)) as stara:
        migracje = schemat(stara).migracje
        stare_skroty = skroty_starej(stara)
    with closing(baza.otworz(robocza)) as nowa:
        nowe_skroty = _skroty_nowej(nowa)
        granica = nowa.execute("SELECT COALESCE(MAX(id), 0) FROM dziennik_zdarzen").fetchone()[0]
        blokady = _blokady(nowa, moduly)
        zakonczono = k.zegar.teraz()
        with transakcja(nowa):
            nowa.execute(
                "INSERT INTO przeniesienie_ksiag (id_polecenia, rozpoczeto, zakonczono, wersja_programu, "
                "stara_migracja, kopia_sha256, stare_skroty_json, nowe_skroty_json, granica_dziennika, "
                "blokady_json, wybory_json, raport_json, utworzono) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    id_polecenia,
                    chwila_utc(rozpoczeto),
                    chwila_utc(zakonczono),
                    __version__,
                    migracje[-1] if migracje else "",
                    kopia_sha256,
                    json.dumps(stare_skroty, ensure_ascii=False, sort_keys=True),
                    json.dumps(nowe_skroty, ensure_ascii=False, sort_keys=True),
                    granica,
                    blokady,
                    do_json(zatwierdzenie.wybory),
                    do_json(raport),
                    chwila_utc(zakonczono),
                ),
            )
        # Po zmianie trybu nie zostaje `-wal`, więc nowy plik to jeden kompletny plik.
        nowa.execute("PRAGMA journal_mode = DELETE").fetchone()
    _fsync_pliku(robocza)


def _skroty_nowej(conn: sqlite3.Connection) -> dict[str, str]:
    tabele = [
        wiersz[0]
        for wiersz in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT GLOB 'sqlite_*' ORDER BY name"
        ).fetchall()
    ]
    return {tabela: skrot_tabeli(conn, tabela) for tabela in tabele}


def _blokady(conn: sqlite3.Connection, moduly: tuple[str, ...]) -> str:
    """Klucze wierszy, które już spełniają warunki cofnięcia. Później cofnięcie blokuje tylko nowe.

    Zapis i odczyt blokad jest w `blokady`, żeby cofnięcie czytało ten sam kształt."""
    return blokady.zapis(conn, _opisy(moduly))


def _opisy(moduly: tuple[str, ...]) -> tuple[OpisModulu, ...]:
    return wczytaj_gotowe(OPISY_DIR, moduly)


def _zapisz_przelaczenie(stara: Path, id_polecenia: str, czas: datetime) -> None:
    rozmiar, zmiana = rozmiar_i_zmiana(stara)
    wal_rozmiar, wal_zmiana = rozmiar_i_zmiana(plik_wal(stara))
    zapisz_znacznik(
        stara,
        Znacznik(
            stan=StanZnacznika.PRZELACZONO,
            czas=czas,
            id_polecenia=id_polecenia,
            stary_rozmiar=rozmiar,
            stary_zmieniono_ns=zmiana,
            wal_rozmiar=wal_rozmiar,
            wal_zmieniono_ns=wal_zmiana,
        ),
    )


def _pierwsza_kopia(nowa: Path, stara: Path, config: Path, zegar: Zegar) -> tuple[str, ...]:
    # Katalog z configu, bo kopie firmy czyta retencja, wysyłka i odtworzenie. Stare zrzuty w tym katalogu są obce.
    try:
        katalog = katalog_kopii_firmy(config)
        with closing(baza.otworz(nowa)) as conn:
            plik = zrob_kopie(conn, katalog, zegar)
        _nadaj_tryb_starej(plik, stara)
    except (OSError, sqlite3.Error, Odmowa) as blad:
        return (f"Pierwsza kopia nowych ksiąg się nie udała: {blad}. {_KOPIA_DZIENNA} {_KOPIA_RECZNIE}",)
    return ()


def _brak_kopii_po_przelaczeniu(config: Path, zakonczono: str) -> tuple[str, ...]:
    """Ostrzeżenie, gdy od przełączenia nie powstała żadna kopia nowych ksiąg.

    Stan jest w katalogu kopii, a nie w wyniku pierwszej próby, więc powtórzenie polecenia pokazuje to samo.
    """
    od = datetime.fromisoformat(zakonczono)
    try:
        kopie_firmy = kopie(katalog_kopii_firmy(config))
    except OSError as blad:
        # Bez odczytu katalogu nie wiadomo, czy kopia jest, więc to ostrzeżenie, a nie wyjątek.
        return (
            f"Nie da się odczytać katalogu kopii, więc nie wiadomo, czy nowe księgi mają kopię "
            f"od przełączenia: {blad}.",
        )
    if any(kopia.utworzono >= od for kopia in kopie_firmy):
        return ()
    return (f"Nowe księgi nie mają kopii od przełączenia. {_KOPIA_DZIENNA} {_KOPIA_RECZNIE}",)


def _wymagaj_starej(k: KontekstProgramu, stara: Path) -> None:
    stan = stan_firmy(stara)
    if stan is StanFirmy.STARA:
        return
    if stan is StanFirmy.NOWA:
        raise Odmowa(
            kod="przeniesienie.juz_przelaczona",
            komunikat="Firma jest już w nowych księgach.",
            co_dalej="Pracuj w nowym programie. Cofnięcie jest w ekranie Nowe księgi.",
        )
    if stan is StanFirmy.ZAGUBIONA:
        katalog = katalog_kopii_firmy(config_firmy(k))
        raise Odmowa(
            kod="przeniesienie.zagubiona",
            komunikat="Nowy plik ksiąg po przełączeniu zniknął.",
            co_dalej=f"Odtwórz księgi z kopii w katalogu {katalog} albo zwróć plik na miejsce.",
        )
    raise Odmowa(
        kod="przeniesienie.nie_przelaczona",
        komunikat="Firma nie ma starego pliku bazy, więc nie ma czego przełączyć.",
        co_dalej="Sprawdź, czy wskazano właściwy config firmy.",
    )


def _czytaj_raport(katalog: Path) -> Raport:
    try:
        tekst = (katalog / NAZWA_RAPORTU).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise Odmowa(
            kod="przeniesienie.raport_nieaktualny",
            komunikat="Nie ma raportu sprawdzenia tej firmy.",
            co_dalej="Uruchom sprawdzenie przeniesienia.",
        ) from None
    return z_json(Raport, tekst)


def _wybory_raportu(katalog: Path) -> tuple[WyborSprawy, ...]:
    # Pierwsze sprawdzenie nie ma raportu, więc nie ma też odpowiedzi do zachowania
    if not (katalog / NAZWA_RAPORTU).is_file():
        return ()
    return _czytaj_raport(katalog).wybory


def _scal_wybory(dawne: tuple[WyborSprawy, ...], nowe: tuple[WyborSprawy, ...]) -> tuple[WyborSprawy, ...]:
    # Odpowiedź z tego sprawdzenia zastępuje dawną na tę samą sprawę, a pozostałe dawne zostają.
    # Powtórzenie w samych `nowe` zostawiamy Celowi, który odrzuca je jako błąd programu.
    nowe_sprawy = {wybor.sprawa for wybor in nowe}
    zostale = tuple(wybor for wybor in dawne if wybor.sprawa not in nowe_sprawy)
    return tuple(sorted((*zostale, *nowe), key=lambda wybor: wybor.sprawa))


def pary_wyborow(wybory: tuple[WyborSprawy, ...]) -> tuple[tuple[str, str], ...]:
    # Skrót raportu liczy sprawę i wybór bez powodu, więc zgodność odpowiedzi sprawdza się tak samo.
    return tuple(sorted((wybor.sprawa, wybor.wybor) for wybor in wybory))


def _czytaj_zatwierdzenie(katalog: Path) -> Zatwierdzenie:
    try:
        tekst = (katalog / NAZWA_ZATWIERDZENIA).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise Odmowa(
            kod="przeniesienie.brak_zatwierdzenia",
            komunikat="Firma nie ma zatwierdzonego raportu.",
            co_dalej=_CO_DALEJ_ZATWIERDZ,
        ) from None
    return z_json(Zatwierdzenie, tekst)


def zapisane_zatwierdzenie(k: KontekstProgramu) -> Zatwierdzenie | None:
    """Zgoda zapisana pod tym samym `id_polecenia`, albo None. Tylko odczyt: plik zgody zostaje nietknięty."""
    katalog = katalog_przeniesienia(stara_firmy(k))
    if not (katalog / NAZWA_ZATWIERDZENIA).is_file():
        return None
    zgoda = _czytaj_zatwierdzenie(katalog)
    return zgoda if zgoda.id_polecenia == k.id_polecenia else None


def _wolne_miejsce(stara: Path) -> None:
    rozmiar = _rozmiar(stara) + _rozmiar(plik_wal(stara))
    wolne = shutil.disk_usage(stara.parent).free
    if wolne < MNOZNIK_MIEJSCA * rozmiar:
        raise Odmowa(
            kod="przeniesienie.brak_miejsca",
            komunikat=f"Wolne miejsce {wolne} B, a potrzeba co najmniej {MNOZNIK_MIEJSCA * rozmiar} B.",
            co_dalej="Zwolnij miejsce na dysku i uruchom przełączenie ponownie.",
        )


def _rozmiar(plik: Path) -> int:
    rozmiar, _ = rozmiar_i_zmiana(plik)
    return rozmiar or 0


def _moduly() -> tuple[str, ...]:
    return gotowosc.moduly_gotowe()


def stara_firmy(k: KontekstProgramu) -> Path:
    return sciezka_starej(config_firmy(k))


def _wymagaj_lokalnej(k: KontekstProgramu) -> None:
    """Odmowa, gdy księgi firmy są na innym komputerze, bo lokalna baza jest wtedy nieaktualna.

    Sygnał to klucz `[tryb] przeniesiono_na`, także pusty albo nietekstowy, albo sekcja `[zdalny]`.
    Stary program odmawia tak samo, więc kopia z takim configiem nie może stać się nowymi księgami.
    Sprawdzenie idzie przed blokadą, katalogiem firmy i jakimkolwiek zapisem.
    """
    config = config_firmy(k)
    if not config.is_file():
        # Brak configu zgłosi dalsza część, jak dotąd.
        return
    konfiguracja = tomllib.loads(config.read_bytes().decode("utf-8"))
    tryb = konfiguracja.get("tryb")
    if (isinstance(tryb, dict) and "przeniesiono_na" in tryb) or "zdalny" in konfiguracja:
        raise Odmowa(
            kod="przeniesienie.baza_na_serwerze",
            komunikat="Księgi tej firmy są na innym komputerze, przenieś je tam.",
            co_dalej="Przeniesienie uruchom na komputerze, na którym są księgi tej firmy.",
        )


def config_firmy(k: KontekstProgramu) -> Path:
    # Jedna funkcja dla operacji, CLI, strony i cofnięcia. Bez configu nie wiadomo, która firma, więc to odmowa.
    if k.config is None:
        raise Odmowa(
            kod="operacje.bez_firmy",
            komunikat="Ta operacja działa na firmie, a nie wskazano jej configu.",
            co_dalej="Wskaż firmę, z którą ma działać ta operacja.",
        )
    return k.config


def id_polecenia_programu(k: KontekstProgramu) -> str:
    if k.id_polecenia is None:
        raise ValueError("Wykonanie przełączenia bez id_polecenia to błąd programu.")
    return k.id_polecenia


def katalog_przeniesienia(stara: Path) -> Path:
    return stara.parent / KATALOG_PRZENIESIENIA


def zapisz_plik(plik: Path, tekst: str) -> None:
    # Plik tymczasowy i zmiana nazwy: czytający nigdy nie widzi połowy zapisu.
    tymczasowy = plik.with_name(plik.name + ".tmp")
    with tymczasowy.open("wb") as wyjscie:
        wyjscie.write(tekst.encode("utf-8"))
        wyjscie.flush()
        os.fsync(wyjscie.fileno())
    os.replace(tymczasowy, plik)


def _nadaj_tryb_starej(plik: Path, stara: Path) -> None:
    # Program i strona pracują na bazie przez jedną grupę, więc prawa nowego pliku mają być takie jak starej bazy.
    # Umaska dałaby ogólną regułę, która nie musi pasować do tej konkretnej firmy.
    # Na Windows nie ma trybów POSIX, a chmod ustawiłby tam tylko flagę „tylko do odczytu”, więc tam nic nie robimy.
    if os.name != "posix":
        return
    os.chmod(plik, stat.S_IMODE(stara.stat().st_mode))


def _sha256(plik: Path) -> str:
    skrot = hashlib.sha256()
    with plik.open("rb") as wejscie:
        for porcja in iter(lambda: wejscie.read(1 << 20), b""):
            skrot.update(porcja)
    return skrot.hexdigest()


def _fsync_pliku(plik: Path) -> None:
    with plik.open("rb+") as wyjscie:
        os.fsync(wyjscie.fileno())


def fsync_katalogu(katalog: Path) -> None:
    # Zmiana nazwy jest trwała dopiero po fsync katalogu. Na Windows nie ma tego wywołania.
    if os.name != "posix":
        return
    fd = os.open(katalog, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _usun_plik(plik: Path) -> None:
    plik.unlink(missing_ok=True)


def _sprzatnij_zostawiona_robocza(stara: Path) -> None:
    # Baza zajęta przez inny proces znaczy, że jego przełączenie trwa, a plik roboczy jest w użyciu, więc zostaje.
    try:
        polaczenie = zablokuj(stara)
    except Odmowa:
        return
    try:
        _usun_robocza(stara.parent / NAZWA_ROBOCZEJ)
    finally:
        polaczenie.close()


def _usun_robocza(robocza: Path) -> None:
    # Dziennik SQLite i pamięć współdzielona zostają obok pliku po zabiciu procesu, więc sprzątamy je razem z nim.
    for plik in (robocza, *(robocza.with_name(robocza.name + koncowka) for koncowka in _KONCOWKI_SQLITE)):
        plik.unlink(missing_ok=True)


def _usun_katalog(katalog: Path) -> None:
    if katalog.exists():
        shutil.rmtree(katalog)


def _usun_niepelne(katalog: Path) -> None:
    if not katalog.exists():
        return
    for niepelny in katalog.glob(f"*{KONCOWKA_NIEPELNEJ}"):
        shutil.rmtree(niepelny)
