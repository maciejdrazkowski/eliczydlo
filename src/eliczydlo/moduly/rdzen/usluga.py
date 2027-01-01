"""Usługa modułu rdzen: założenie firmy, aktualizacja bazy, kopie ksiąg i kopia bazy do pobrania."""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
import tempfile
import tomllib
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, assert_never

from eliczydlo.moduly.rdzen.baza import (
    ostatnia_kopia,
    wpis_kopii,
    wstaw_podmiot,
    zapisz_wpis_kopii_w_transakcji,
)
from eliczydlo.moduly.rdzen.baza_wysylki import nip_podmiotu, zrzut_udany
from eliczydlo.moduly.rdzen.dane import (
    AktualizujBaze,
    OpodatkowanieNowejFirmy,
    RodzajKopii,
    UstawSkroty,
    WpisKopii,
    WyslijKopie,
    WynikAktualizacji,
    WynikSkrotow,
    WynikWysylkiKopii,
    ZalozFirme,
    ZalozonaFirma,
    ZrobKopie,
)
from eliczydlo.okno_plik import PLIK_OKNA, BladOkna, zapisz_skroty
from eliczydlo.silnik.baza import migruj, oczekujace_migracje, otworz
from eliczydlo.silnik.baza.kopia import KATALOG_KOPII, kopie, sprawdz_kopie, sprzatnij_robocze, zrob_kopie
from eliczydlo.silnik.baza.okno import zmien_od
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import CelKopii
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY, sciezka_nowej, sciezka_starej

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.karta_podatkowa",
    "rdzen.nazwa_pusta",
    "rdzen.katalog_niepusty",
    "rdzen.brak_bazy",
    "rdzen.migracja_nieudana",
    "rdzen.kopia_nieudana",
    "rdzen.nip_zly",
    "rdzen.zestaw_nieobslugiwany",
    "rdzen.skroty_zapis",
    "rdzen.brak_firmy",
    "rdzen.brak_configu",
    "rdzen.katalog_kopii_brak",
    "rdzen.wysylka_nieudana",
    "rdzen.cel_zly",
    "rdzen.cel_brak",
    "rdzen.cel_bez_szyfrowania",
    "rdzen.kopia_brak",
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu
    from eliczydlo.silnik.zegar import Zegar

NAZWA_CONFIGU = "config.toml"
NAZWA_KATALOGU_KOPII = "kopie"
# Program zapisuje w profilach tylko to, co użytkownik wpisał w formularzu, więc tak je opisuje.
ZRODLO_PROFILU = "Wpisane przy zakładaniu firmy."
_CO_DALEJ_KOPII = "Sprawdź wolne miejsce i uprawnienia katalogu kopii, potem spróbuj ponownie."
_TABELA_KOPII = "kopia_zapasowa"
# Wysyłka idzie poza komputer, więc limit czasu jak dawny rclone: zawieszony cel nie blokuje programu.
LIMIT_WYSYLKI_S = 300
# Kopia zostaje, gdy jest z ostatnich 30 dni albo z 10 najnowszych dni z kopiami. Dzięki temu
# długa przerwa w pracy nie kasuje ostatniej historii, a każdy dzień zostaje z najnowszą kopią.
_DNI_ZACHOWANIA = 30
_NAJNOWSZYCH_DNI = 10
# Config zostaje ze starą nazwą bazy: stan firmy rozstrzyga nowy plik leżący obok, więc nazwa z configu nie wskazuje nowej bazy wprost.
_TEKST_CONFIGU = (
    "[sciezki]\n"
    f'baza_danych = "eliczydlo.db"\n'
    "\n"
    "[backup]\n"
    f'zrzuty_katalog_lokalny = "{NAZWA_KATALOGU_KOPII}"\n'
)


@dataclass(frozen=True, slots=True)
class Kopia:
    """Kopia nie ma pól: bierze całą bazę otwartej firmy."""


def kopia(k: Kontekst, polecenie: Kopia) -> Plik:
    # Kopię robi API kopii SQLite, a nie przepisanie pliku: zapis w toku nie trafia do połowy kopii.
    with tempfile.TemporaryDirectory() as katalog:
        sciezka = Path(katalog) / "kopia.sqlite"
        cel = sqlite3.connect(sciezka)
        try:
            k.conn.backup(cel)
        finally:
            cel.close()
        tresc = sciezka.read_bytes()
    # Nazwę niesie NIP, bo strona po pobraniu sprawdza ją z NIP-em swojej firmy (strona/kopia.py)
    return Plik(
        nazwa=f"eliczydlo-kopia-{nip_podmiotu(k.conn)}.sqlite",
        typ_mime="application/vnd.sqlite3",
        tresc=tresc,
    )


def firma_zaloz(k: KontekstProgramu | Kontekst, p: ZalozFirme) -> ZalozonaFirma:
    """Zakłada firmę w nowym katalogu: config, baza z migracjami, podmiot, forma i profile.

    Wszystko, co może odmówić, sprawdza się przed utworzeniem katalogu.
    """
    if p.opodatkowanie is OpodatkowanieNowejFirmy.KARTA:
        raise Odmowa(
            kod="rdzen.karta_podatkowa",
            komunikat="Program nie prowadzi karty podatkowej.",
            co_dalej=(
                "Rozliczaj kartę poza programem. Gdy firma przejdzie na inną formę opodatkowania, "
                "załóż ją z tą formą."
            ),
            pole="opodatkowanie",
        )
    nip = _sprawdz_nip(p.nip)
    if not p.nazwa.strip():
        raise Odmowa(
            kod="rdzen.nazwa_pusta",
            komunikat="Firma nie ma nazwy.",
            co_dalej="Wpisz nazwę firmy.",
            pole="nazwa",
        )
    opodatkowanie = _opodatkowanie(p.opodatkowanie)
    ksiega = _ksiega(p.forma, opodatkowanie, p.vat)
    katalog = Path(p.katalog)
    if katalog.exists() and (not katalog.is_dir() or any(katalog.iterdir())):
        raise Odmowa(
            kod="rdzen.katalog_niepusty",
            komunikat=f"Katalog {katalog} nie jest pusty.",
            co_dalej="Wskaż pusty katalog albo nowy, który jeszcze nie istnieje.",
            pole="katalog",
        )

    utworzono_katalog = not katalog.exists()
    try:
        katalog.mkdir(parents=True, exist_ok=True)
        _utworz_baze(katalog / NAZWA_NOWEJ_BAZY, p, nip, ksiega, opodatkowanie, k.zegar.teraz())
        zapisz_config_firmy(katalog / NAZWA_CONFIGU)
    except BaseException:
        # Firma nie jest założona, więc nie zostawiamy po sobie połowy katalogu.
        if utworzono_katalog:
            shutil.rmtree(katalog, ignore_errors=True)
        else:
            for nazwa in (NAZWA_NOWEJ_BAZY, NAZWA_CONFIGU):
                (katalog / nazwa).unlink(missing_ok=True)
        raise
    return ZalozonaFirma(nip=nip, config=str(katalog / NAZWA_CONFIGU))


def zapisz_config_firmy(config: Path) -> None:
    """Zapisuje config nowej firmy: nazwę bazy i katalog kopii, obie względne wobec configu."""
    config.write_text(_TEKST_CONFIGU, encoding="utf-8")


def baza_aktualizuj(k: KontekstProgramu | Kontekst, _p: AktualizujBaze) -> WynikAktualizacji:
    """Stosuje oczekujące migracje po sprawdzonej kopii. Bez oczekujących nie robi kopii."""
    config = _config_firmy(k.config)
    stara = sciezka_starej(config)
    baza = sciezka_nowej(stara)
    if not baza.exists():
        raise Odmowa(
            kod="rdzen.brak_bazy",
            komunikat=f"Nie ma bazy firmy: {baza}.",
            co_dalej="Załóż firmę albo wskaż config z istniejącą bazą.",
        )
    # Kopia ksiąg idą do katalogu, z którego czyta odtworzenie, a nie do zrzutów rdzenia.
    katalog = stara.parent / KATALOG_KOPII
    conn = otworz(baza)
    try:
        if not oczekujace_migracje(conn):
            return WynikAktualizacji(migracje=())
        kopia_sprzed = _kopia_przed_aktualizacja(conn, katalog, k.zegar)
        try:
            zastosowane = migruj(conn, teraz=k.zegar.teraz())
        except (Odmowa, sqlite3.Error) as blad:
            raise Odmowa(
                kod="rdzen.migracja_nieudana",
                komunikat=(
                    f"Aktualizacja bazy się nie udała: {_powod(blad)}. "
                    f"Kopia sprzed aktualizacji: {kopia_sprzed}."
                ),
                co_dalej="Zachowaj ten plik, usuń przyczynę i ponów aktualizację.",
            ) from blad
    finally:
        conn.close()
    return WynikAktualizacji(migracje=zastosowane)


def kopia_zrob(k: Kontekst, p: ZrobKopie) -> WpisKopii:
    """Robi kopię. Z `raz_dziennie` oddaje dzisiejszą udaną kopię, jeśli już jest."""
    if p.raz_dziennie:
        ostatnia = ostatnia_kopia(k, RodzajKopii.ZRZUT)
        if ostatnia is not None and ostatnia.wykonano.astimezone(WARSZAWA).date() == k.zegar.dzis():
            return ostatnia
    return zrob_kopie_teraz(k)


def zrob_kopie_teraz(k: Kontekst) -> WpisKopii:
    """Tworzy nową kopię, także drugi raz tego samego dnia, i zapisuje jej wpis.

    Wołający nie trzyma transakcji: wpis zapisuje się osobno, już po powstaniu pliku.
    Nieudana kopia zostawia wpis z `udane=False` i powodem.
    """
    katalog = _katalog_kopii(k.config)
    try:
        sprzatnij_robocze(katalog, k.zegar)
        plik = zrob_kopie(k.conn, katalog, k.zegar)
        sprawdz_kopie(plik)
    except (OSError, sqlite3.Error, Odmowa) as blad:
        powod = _powod(blad)
        with transakcja(k.conn):
            zapisz_wpis_kopii_w_transakcji(
                k,
                RodzajKopii.ZRZUT,
                False,
                nazwa_pliku=None,
                sha256=None,
                rozmiar=None,
                lokalizacja=None,
                szczegoly=powod,
            )
        raise Odmowa(
            kod="rdzen.kopia_nieudana",
            komunikat=f"Kopia nie powstała: {powod}.",
            co_dalej=_CO_DALEJ_KOPII,
        ) from blad
    with transakcja(k.conn):
        wpis = zapisz_wpis_kopii_w_transakcji(
            k,
            RodzajKopii.ZRZUT,
            True,
            nazwa_pliku=plik.name,
            sha256=_sha256(plik),
            rozmiar=plik.stat().st_size,
            lokalizacja=str(plik),
            szczegoly=None,
        )
    return wpis_kopii(k.conn, wpis)


def _kopia_przed_aktualizacja(conn: sqlite3.Connection, katalog: Path, zegar: Zegar) -> Path:
    # Kopia nie zapisuje wpisu: gdy się nie uda, baza ma zostać nietknięta, a wpis by ją zmienił.
    try:
        sprzatnij_robocze(katalog, zegar)
        return zrob_kopie(conn, katalog, zegar)
    except (OSError, sqlite3.Error, Odmowa) as blad:
        raise Odmowa(
            kod="rdzen.kopia_nieudana",
            komunikat=f"Kopia nie powstała: {_powod(blad)}.",
            co_dalej=_CO_DALEJ_KOPII,
        ) from blad


def _utworz_baze(
    baza: Path,
    p: ZalozFirme,
    nip: str,
    ksiega: Ksiega,
    opodatkowanie: Opodatkowanie,
    teraz: datetime,
) -> None:
    od = p.data_rozpoczecia
    conn = otworz(baza)
    try:
        migruj(conn, teraz=teraz)
        with transakcja(conn):
            wstaw_podmiot(conn, nip, od, teraz)
            zmien_od(conn, "ustawienie", od, {"wartosc": p.nazwa.strip()}, {"klucz": "firma.nazwa"}, teraz=teraz)
            zmien_od(
                conn,
                "forma_prawna",
                od,
                {"forma": p.forma.name, "ksiega": ksiega.name},
                teraz=teraz,
            )
            zmien_od(
                conn,
                "profil_vat",
                od,
                {"status": _status_vat(p.vat), "podstawa": ZRODLO_PROFILU},
                teraz=teraz,
            )
            if p.forma is Forma.JDG:
                zmien_od(conn, "profil_pit", od, {"forma": opodatkowanie.name}, teraz=teraz)
            if p.forma is Forma.SPOLKA_ZOO:
                # Program zakłada spółkę tylko na CIT estońskim, bo profil zwykłego CIT
                # wymaga zaliczek, których formularz nie zbiera.
                zmien_od(
                    conn,
                    "profil_cit",
                    od,
                    {"status": "ryczalt", "podstawa": ZRODLO_PROFILU},
                    teraz=teraz,
                )
    finally:
        conn.close()


def _sprawdz_nip(nip: str) -> str:
    if len(nip) != 10 or not (nip.isascii() and nip.isdigit()):
        raise Odmowa(
            kod="rdzen.nip_zly",
            komunikat="NIP ma 10 cyfr.",
            co_dalej="Wpisz NIP firmy bez kresek i spacji.",
            pole="nip",
        )
    return nip


def _opodatkowanie(wybor: OpodatkowanieNowejFirmy) -> Opodatkowanie:
    match wybor:
        case OpodatkowanieNowejFirmy.SKALA:
            return Opodatkowanie.SKALA
        case OpodatkowanieNowejFirmy.LINIOWY:
            return Opodatkowanie.LINIOWY
        case OpodatkowanieNowejFirmy.RYCZALT:
            return Opodatkowanie.RYCZALT
        case OpodatkowanieNowejFirmy.CIT:
            return Opodatkowanie.CIT
        case OpodatkowanieNowejFirmy.CIT_ESTONSKI:
            return Opodatkowanie.CIT_ESTONSKI
        case OpodatkowanieNowejFirmy.U_WSPOLNIKOW:
            return Opodatkowanie.U_WSPOLNIKOW
        case OpodatkowanieNowejFirmy.KARTA:
            # Karta jest odrzucana przed mapowaniem, więc tu jej nie ma.
            raise ValueError("Karta podatkowa nie ma odpowiednika w Opodatkowanie.")
        case _:
            assert_never(wybor)


def _ksiega(forma: Forma, opodatkowanie: Opodatkowanie, vat: StatusVat) -> Ksiega:
    # Księgę wyznacza forma i opodatkowanie. Spółka cywilna i CIT wymagają danych, których
    # formularz nie zbiera, więc program ich nie zakłada i nie zgaduje księgi.
    ksiega: Ksiega | None = None
    if forma is Forma.JDG and opodatkowanie in (Opodatkowanie.SKALA, Opodatkowanie.LINIOWY):
        ksiega = Ksiega.KPIR
    elif forma is Forma.JDG and opodatkowanie is Opodatkowanie.RYCZALT:
        ksiega = Ksiega.EWIDENCJA_RYCZALTU
    elif forma is Forma.SPOLKA_ZOO and opodatkowanie is Opodatkowanie.CIT_ESTONSKI:
        ksiega = Ksiega.KSIEGI_RACHUNKOWE
    if ksiega is None or Cechy(forma, ksiega, opodatkowanie, vat) not in DOPUSZCZALNE:
        raise Odmowa(
            kod="rdzen.zestaw_nieobslugiwany",
            komunikat="Program nie zakłada firmy z tą formą i opodatkowaniem.",
            co_dalej="Wybierz formę i opodatkowanie, które program zakłada przy pierwszym uruchomieniu.",
            pole="opodatkowanie",
        )
    return ksiega


def _status_vat(vat: StatusVat) -> str:
    match vat:
        case StatusVat.CZYNNY:
            return "czynny"
        case StatusVat.ZWOLNIONY:
            return "zwolniony"
        case _:
            assert_never(vat)


def skroty_ustaw(k: KontekstProgramu, p: UstawSkroty) -> WynikSkrotow:
    """Zapisuje skróty jednoznakowe w `okno.toml` obok danych programu. Ustawienie dotyczy komputera, nie firmy."""
    plik = k.katalog_danych / PLIK_OKNA
    try:
        zapisz_skroty(plik, p.wlaczone)
    except (BladOkna, OSError) as blad:
        raise Odmowa(
            kod="rdzen.skroty_zapis",
            komunikat=f"Nie udało się zapisać skrótów w {plik}: {_powod(blad)}.",
            co_dalej="Popraw plik okno.toml ręcznie i ponów zmianę. Program w nim niczego nie nadpisał.",
        ) from blad
    return WynikSkrotow(wlaczone=p.wlaczone)


def _config_firmy(config: Path | None) -> Path:
    if config is None:
        raise Odmowa(
            kod="rdzen.brak_firmy",
            komunikat="Nie wskazano firmy.",
            co_dalej="Podaj config firmy, na której ma działać polecenie.",
        )
    if not config.is_file():
        raise Odmowa(
            kod="rdzen.brak_configu",
            komunikat=f"Nie ma configu firmy: {config}.",
            co_dalej="Wskaż config istniejącej firmy.",
        )
    return config


def _katalog_kopii(config: Path) -> Path:
    config = _config_firmy(config)
    with config.open("rb") as plik:
        dane = tomllib.load(plik)
    wpis = dane.get("backup", {}).get("zrzuty_katalog_lokalny")
    if not isinstance(wpis, str) or not wpis:
        raise Odmowa(
            kod="rdzen.katalog_kopii_brak",
            komunikat=f"W {config.name} brak [backup] zrzuty_katalog_lokalny.",
            co_dalej="Dopisz katalog kopii do configu. Program nie zgaduje, gdzie leżą kopie.",
        )
    return config.parent / wpis


def _powod(blad: BaseException) -> str:
    tekst = blad.komunikat if isinstance(blad, Odmowa) else str(blad)
    return tekst.rstrip(".") or type(blad).__name__


def _sha256(plik: Path) -> str:
    skrot = hashlib.sha256()
    with plik.open("rb") as wejscie:
        while porcja := wejscie.read(1 << 20):
            skrot.update(porcja)
    return skrot.hexdigest()


def cele_kopii(config: Path) -> tuple[CelKopii, ...]:
    """Aktywne cele wysyłki z `[[backup.cele]]`. Nie łączy się z siecią i nie używa portu."""
    return tuple(cel for cel, aktywny in _cele_z_configu(config) if aktywny)


def wyslij_kopie(
    k: Kontekst, p: WyslijKopie, przy_zamiarze: Callable[[], None] | None = None
) -> WynikWysylkiKopii:
    """Wysyła kopię do aktywnych celów i kasuje stare kopie lokalne.

    Odmowy zgłaszane są przed pierwszą wysyłką. `przy_zamiarze` działa w transakcji przed nową kopią,
    więc jego wyjątek nie zostawia kopii ani wpisu. Sieć idzie przez `k.porty` poza transakcją.
    """
    cele = cele_kopii(k.config)
    _sprawdz_cele(cele)
    katalog = _katalog_kopii(k.config)
    wybrana = _wybierz_kopie(k, p, katalog)
    with transakcja(k.conn):
        if przy_zamiarze is not None:
            przy_zamiarze()
    kopia = zrob_kopie_teraz(k) if wybrana is None else wybrana
    nazwa = _nazwa_pliku(kopia)
    nip = nip_podmiotu(k.conn)
    with transakcja(k.conn):
        dziennik.zapisz(
            k,
            "rdzen.kopia_wyslij_zamiar",
            _TABELA_KOPII,
            kopia.id,
            None,
            {"plik": nazwa, "cele": [cel.nazwa for cel in cele]},
        )
    wyslane: list[str] = []
    try:
        for cel in cele:
            k.porty.kopia_zdalna.wyslij_katalog(
                cel, katalog, f"{nip}/db", limit_s=LIMIT_WYSYLKI_S, tylko=nazwa
            )
            wyslane.append(cel.nazwa)
    except OSError as blad:
        powod = _powod(blad)
        _zapisz_wysylke(
            k,
            kopia,
            nazwa,
            udane=False,
            wyslane=wyslane,
            szczegoly=f"Błąd: {powod}. {_co_juz_wyslano(wyslane)}",
            powod=powod,
        )
        raise Odmowa(
            kod="rdzen.wysylka_nieudana",
            komunikat=f"Kopia {nazwa} nie doszła do wszystkich celów: {powod}. {_co_juz_wyslano(wyslane)}",
            co_dalej="Kopia lokalna zostaje. Sprawdź połączenie z celem i ponów wysyłkę.",
        ) from blad
    _zapisz_wysylke(
        k,
        kopia,
        nazwa,
        udane=True,
        wyslane=wyslane,
        szczegoly=f"Wysłano do: {', '.join(wyslane)}.",
        powod=None,
    )
    skasowane, uwagi = _zastosuj_retencje(k, katalog, kopia)
    return WynikWysylkiKopii(nazwa=nazwa, cele=tuple(wyslane), skasowane=skasowane, uwagi=uwagi)


def _cele_z_configu(config: Path) -> tuple[tuple[CelKopii, bool], ...]:
    dane = _czytaj_config(config)
    backup = dane.get("backup", {})
    if not isinstance(backup, dict):
        raise _cel_zly(config, "backup")
    wpisy = backup.get("cele", [])
    if not isinstance(wpisy, list):
        raise _cel_zly(config, "cele")
    wynik: list[tuple[CelKopii, bool]] = []
    for wpis in wpisy:
        if not isinstance(wpis, dict):
            raise _cel_zly(config, "cele")
        cel = CelKopii(
            nazwa=_pole_tekst(wpis, "nazwa", config),
            sciezka=_pole_tekst(wpis, "sciezka", config),
            szyfrowanie_wymagane=_pole_bool(wpis, "szyfrowanie_wymagane", config),
        )
        wynik.append((cel, _pole_bool(wpis, "aktywny", config)))
    return tuple(wynik)


def _czytaj_config(config: Path) -> dict[str, object]:
    _config_firmy(config)
    with config.open("rb") as plik:
        return tomllib.load(plik)


def _pole_tekst(wpis: dict[str, object], klucz: str, config: Path) -> str:
    wartosc = wpis.get(klucz)
    if not isinstance(wartosc, str) or not wartosc.strip():
        raise _cel_zly(config, klucz)
    return wartosc


def _pole_bool(wpis: dict[str, object], klucz: str, config: Path) -> bool:
    # Brak pola nie znaczy `false`: wysyłka nie zgaduje, czy cel ma być szyfrowany albo aktywny.
    wartosc = wpis.get(klucz)
    if not isinstance(wartosc, bool):
        raise _cel_zly(config, klucz)
    return wartosc


def _cel_zly(config: Path, klucz: str) -> Odmowa:
    return Odmowa(
        kod="rdzen.cel_zly",
        komunikat=f"W {config.name} [[backup.cele]] brak poprawnego pola {klucz}.",
        co_dalej="Uzupełnij cel w configu. Program nie zgaduje ustawień wysyłki.",
    )


def _sprawdz_cele(cele: tuple[CelKopii, ...]) -> None:
    if not cele:
        raise Odmowa(
            kod="rdzen.cel_brak",
            komunikat="W config.toml nie ma celu wysyłki.",
            co_dalej="Dodaj w config.toml [[backup.cele]] aktywny cel z szyfrowaniem.",
        )
    for cel in cele:
        if not cel.szyfrowanie_wymagane:
            raise Odmowa(
                kod="rdzen.cel_bez_szyfrowania",
                komunikat=f"Cel {cel.nazwa} nie szyfruje kopii, więc wysyłka odmowiona.",
                co_dalej="Ustaw szyfrowanie_wymagane = true albo wyłącz cel (aktywny = false).",
            )


def _wybierz_kopie(k: Kontekst, p: WyslijKopie, katalog: Path) -> WpisKopii | None:
    """Udana kopia do wysłania bez nowej: wskazana `kopia_id` albo dzisiejsza przy `raz_dziennie`.

    `None` oznacza, że trzeba zrobić nową kopię.
    """
    if p.kopia_id is not None:
        wpis = zrzut_udany(k.conn, p.kopia_id)
        if wpis is None or not (katalog / _nazwa_pliku(wpis)).is_file():
            raise Odmowa(
                kod="rdzen.kopia_brak",
                komunikat=f"Kopii numer {p.kopia_id} nie ma na dysku.",
                co_dalej="Wybierz kopię z listy kopii.",
                pole="kopia_id",
            )
        return wpis
    if p.raz_dziennie:
        ostatnia = ostatnia_kopia(k, RodzajKopii.ZRZUT)
        if (
            ostatnia is not None
            and _dzien(ostatnia.wykonano) == k.zegar.dzis()
            and (katalog / _nazwa_pliku(ostatnia)).is_file()
        ):
            return ostatnia
    return None


def _nazwa_pliku(kopia: WpisKopii) -> str:
    if kopia.nazwa_pliku is None:
        raise ValueError("Udana kopia bez nazwy pliku to błąd programu.")
    return kopia.nazwa_pliku


def _dzien(chwila: datetime) -> date:
    return chwila.astimezone(WARSZAWA).date()


def _co_juz_wyslano(wyslane: list[str]) -> str:
    if not wyslane:
        return "Do żadnego celu nie wysłano."
    return f"Już wysłano do: {', '.join(wyslane)}."


def _zapisz_wysylke(
    k: Kontekst,
    kopia: WpisKopii,
    nazwa: str,
    *,
    udane: bool,
    wyslane: list[str],
    szczegoly: str,
    powod: str | None,
) -> None:
    """Dopisuje wiersz jednej próby wysyłki i wpis wyniku w tej samej transakcji."""
    with transakcja(k.conn):
        wpis_id = zapisz_wpis_kopii_w_transakcji(
            k,
            RodzajKopii.WYSYLKA,
            udane,
            nazwa_pliku=nazwa,
            sha256=kopia.sha256,
            rozmiar=kopia.rozmiar,
            lokalizacja=None,
            szczegoly=szczegoly,
        )
        dziennik.zapisz(
            k,
            "rdzen.kopia_wyslij_wynik",
            _TABELA_KOPII,
            wpis_id,
            None,
            {"udane": udane, "cele": wyslane},
            powod=powod,
        )


def _zastosuj_retencje(
    k: Kontekst, katalog: Path, wyslana: WpisKopii
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Kasuje kopie lokalne spoza okna zachowania i zwraca skasowane pliki oraz uwagi.

    Najnowszy dzień z kopią zawsze mieści się w 10 najnowszych dniach, więc ostatniej kopii nie kasuje.
    Nieudane kasowanie zostaje uwagą i nie zatrzymuje wysyłki.
    """
    lokalne = kopie(katalog)
    dni = {_dzien(kopia.utworzono) for kopia in lokalne}
    zachowaj = set(sorted(dni, reverse=True)[:_NAJNOWSZYCH_DNI])
    zachowaj |= {dzien for dzien in dni if dzien > k.zegar.dzis() - timedelta(days=_DNI_ZACHOWANIA)}
    do_skasowania = tuple(kopia for kopia in lokalne if _dzien(kopia.utworzono) not in zachowaj)
    if not do_skasowania:
        return (), ()
    with transakcja(k.conn):
        dziennik.zapisz(
            k,
            "rdzen.kopia_skasuj_zamiar",
            _TABELA_KOPII,
            wyslana.id,
            None,
            {"pliki": [kopia.nazwa for kopia in do_skasowania]},
        )
    skasowane: list[str] = []
    uwagi: list[str] = []
    for kopia in do_skasowania:
        try:
            kopia.plik.unlink()
        except OSError as blad:
            uwagi.append(f"Nie udało się skasować {kopia.nazwa}: {blad.strerror or blad}.")
        else:
            skasowane.append(kopia.nazwa)
    with transakcja(k.conn):
        dziennik.zapisz(
            k,
            "rdzen.kopia_skasuj_wynik",
            _TABELA_KOPII,
            wyslana.id,
            None,
            {"skasowane": skasowane, "uwagi": uwagi},
        )
    return tuple(skasowane), tuple(uwagi)
