"""Próbne odtworzenie kopii i sprawdzenie integralności bazy bez zmiany ksiąg.

Kopię czyta się tylko z jej kopii w katalogu roboczym, a żywą bazę tylko do odczytu. Dlatego ani plik kopii,
ani księgi się nie zmieniają. Zapis dotyczy wyłącznie wpisu w `kopia_zapasowa`.
"""

from __future__ import annotations

import errno
import shutil
import sqlite3
import tempfile
import tomllib
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from eliczydlo.moduly.rdzen.baza import zapisz_wpis_kopii_w_transakcji
from eliczydlo.moduly.rdzen.baza_wysylki import nip_podmiotu
from eliczydlo.moduly.rdzen.dane import RodzajKopii
from eliczydlo.moduly.rdzen.dane_odtworzenie import (
    RoznicaLiczby,
    SprawdzBaze,
    SprawdzKopie,
    SprawdzPlikKopii,
    WynikIntegralnosci,
    WynikOdtworzenia,
)
from eliczydlo.silnik.baza import MIGRACJE_DIR, otworz
from eliczydlo.silnik.baza import kopia as pliki_kopii
from eliczydlo.silnik.baza.klasy import TABELE, Klasa
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.kopia_brak",
    "rdzen.kopii_nie_ma",
    "rdzen.kopia_nieczytelna",
    "rdzen.kopia_brak_miejsca",
)

# Tylko te klasy niosą księgi. Dzienniki, kartoteki i stan wykonania zmieniają się bez zapisu w księgach.
_KLASY_KSIEG = frozenset({Klasa.ZAPIS, Klasa.DOKUMENT, Klasa.DECYZJA, Klasa.OBLICZENIE})
# Szkic nie ma zatwierdzenia i wolno go usunąć, więc do porównania liczy się tylko zatwierdzony zapis.
_ZATWIERDZONO = "zatwierdzono"
_UTWORZONO = "utworzono"
_BRAK_MIEJSCA = frozenset({errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)})
_TEKST_BRAK_MIEJSCA = "Brakuje miejsca na próbne odtworzenie. Zwolnij miejsce i spróbuj ponownie."
_CO_DALEJ_USZKODZONA = "Niczego nie wpisuj. Odtwórz ostatnią dobrą kopię."


@dataclass(frozen=True, slots=True)
class _Tabela:
    nazwa: str
    liczba: int
    # Najwcześniejszy zatwierdzony zapis, a w tabeli bez zatwierdzenia najwcześniej utworzony.
    pierwszy: str | None


def odtworz_probnie(
    plik: Path, katalog_roboczy: Path, *, nip: str | None, zywa: sqlite3.Connection | None
) -> WynikOdtworzenia:
    """Sprawdza kopię i porównuje ją z żywą bazą, gdy jest podana. Nie zmienia ani kopii, ani żywej bazy.

    Kopia trafia najpierw do własnego katalogu w `katalog_roboczy`, który znika także po wyjątku.
    Błędy systemu plików idą do wołającego, bo tylko on wie, czy to wynik, czy odmowa.
    """
    return _odtworz(plik, katalog_roboczy, nip=nip, zywa=zywa, nie_baza_to_odmowa=False)


def sprawdz_kopie(k: Kontekst, p: SprawdzKopie) -> WynikOdtworzenia:
    """Sprawdza kopię firmy z katalogu kopii i zapisuje jej wpis ODTWORZENIE.

    Porażka odczytu albo miejsca nie jest odmową: zapisuje się wpis z `udane=False` i wynik z przyczyną.
    Zgłoszona odmowa zostawia wykonanie bez wpisu, bo wtedy nie ma czego sprawdzać.
    """
    katalog = pliki_kopii.katalog_kopii_firmy(k.config)
    plik = _wybierz_kopie(pliki_kopii.kopie(katalog), p.nazwa)
    try:
        wynik = odtworz_probnie(plik.plik, katalog, nip=nip_podmiotu(k.conn), zywa=k.conn)
    except OSError as blad:
        wynik = _porazka(plik.nazwa, _komunikat_odczytu(blad))
    with transakcja(k.conn):
        zapisz_wpis_kopii_w_transakcji(
            k,
            RodzajKopii.ODTWORZENIE,
            wynik.udane,
            nazwa_pliku=plik.nazwa,
            sha256=None,
            rozmiar=None,
            lokalizacja=None,
            szczegoly=_szczegoly(wynik.usterki),
        )
    return wynik


def sprawdz_plik_kopii(k: KontekstProgramu, p: SprawdzPlikKopii) -> WynikOdtworzenia:
    """Sprawdza plik kopii wskazany przez użytkownika. Nie otwiera bazy firmy i niczego nie zapisuje.

    Kopia robocza powstaje w katalogu tymczasowym systemu, więc plik kopii zostaje bez zmian.
    """
    plik = Path(p.sciezka)
    if not plik.is_file():
        raise _plik_nieczytelny()
    try:
        return _odtworz(
            plik,
            Path(tempfile.gettempdir()),
            nip=_nip_z_configu(k.config),
            zywa=None,
            nie_baza_to_odmowa=True,
        )
    except OSError as blad:
        if blad.errno in _BRAK_MIEJSCA:
            raise Odmowa(
                kod="rdzen.kopia_brak_miejsca",
                komunikat="Brakuje miejsca na próbne odtworzenie.",
                co_dalej="Zwolnij miejsce i spróbuj ponownie.",
            ) from blad
        raise _plik_nieczytelny() from blad


def sprawdz_baze(k: Kontekst, p: SprawdzBaze) -> WynikIntegralnosci:
    """Sprawdza spójność otwartej bazy firmy i zapisuje wpis INTEGRALNOSC. Księgi się nie zmieniają."""
    try:
        wiersze: list[tuple[str]] = k.conn.execute("PRAGMA integrity_check").fetchall()
        usterki = tuple(wiersz[0] for wiersz in wiersze if wiersz[0] != "ok")
    except sqlite3.DatabaseError as blad:
        usterki = (str(blad),)
    udane = not usterki
    with transakcja(k.conn):
        zapisz_wpis_kopii_w_transakcji(
            k,
            RodzajKopii.INTEGRALNOSC,
            udane,
            nazwa_pliku=None,
            sha256=None,
            rozmiar=None,
            lokalizacja=None,
            szczegoly=_szczegoly(usterki),
        )
    return WynikIntegralnosci(udane=udane, usterki=usterki, co_dalej="" if udane else _CO_DALEJ_USZKODZONA)


def _odtworz(
    plik: Path,
    katalog_roboczy: Path,
    *,
    nip: str | None,
    zywa: sqlite3.Connection | None,
    nie_baza_to_odmowa: bool,
) -> WynikOdtworzenia:
    # Nazwa z identyfikatorem nie zderza się z cudzym plikiem roboczym. Kasowanie w `finally` sprząta także po wyjątku.
    robocza = katalog_roboczy / f".robocza-{uuid.uuid4().hex}"
    robocza.mkdir()
    try:
        kopia = robocza / "kopia.sqlite"
        shutil.copyfile(plik, kopia)
        return _sprawdz(plik.name, kopia, nip=nip, zywa=zywa, nie_baza_to_odmowa=nie_baza_to_odmowa)
    finally:
        shutil.rmtree(robocza, ignore_errors=True)


def _sprawdz(
    nazwa: str,
    kopia: Path,
    *,
    nip: str | None,
    zywa: sqlite3.Connection | None,
    nie_baza_to_odmowa: bool,
) -> WynikOdtworzenia:
    # Połączenie tylko do odczytu, żeby sprawdzenie nie zmieniło kopii ani jej dzienników.
    with closing(otworz(kopia, tylko_odczyt=True)) as conn:
        try:
            wiersze: list[tuple[str]] = conn.execute("PRAGMA integrity_check").fetchall()
        except sqlite3.DatabaseError as blad:
            # Plik, który w ogóle nie jest bazą, to błąd wskazanego pliku. Uszkodzona baza to już wynik.
            if nie_baza_to_odmowa and blad.sqlite_errorcode & 0xFF == sqlite3.SQLITE_NOTADB:
                raise _plik_nieczytelny() from blad
            return _porazka(nazwa, f"Nie da się odczytać kopii jako bazy: {blad}.")
        usterki_spojnosci = tuple(wiersz[0] for wiersz in wiersze if wiersz[0] != "ok")
        if usterki_spojnosci:
            # Bez spójnej kopii nie ma czego porównać, więc nie czyta się z niej dalej.
            return _porazka(nazwa, *usterki_spojnosci)
        return _porownaj(nazwa, conn, nip=nip, zywa=zywa)


def _porownaj(
    nazwa: str,
    conn: sqlite3.Connection,
    *,
    nip: str | None,
    zywa: sqlite3.Connection | None,
) -> WynikOdtworzenia:
    try:
        zastosowane = _migracje_kopii(conn)
        kopia_nip = _nip_kopii(conn)
        ostatni = _ostatni_wpis_dziennika(conn)
        programu = _migracje_programu()
        usterki: list[str] = []
        if nip is not None and nip != kopia_nip:
            usterki.append(f"NIP kopii to {kopia_nip or 'brak'}, a oczekiwany NIP to {nip}.")
        nieznane = tuple(migracja for migracja in zastosowane if migracja not in programu)
        if nieznane:
            usterki.append(
                "Kopia jest z nowszego programu: ma migracje "
                f"{', '.join(nieznane)}, których ta wersja programu nie zna."
            )
        # Kopia ze starszej wersji nie ma części tabel, bo ich migracje jeszcze nie przeszły. To nie jest usterka.
        kopia_starsza = len(zastosowane) < len(programu)
        roznice: list[RoznicaLiczby] = []
        pominiete: list[str] = []
        porownano = False
        zywe = None if zywa is None else _tabele_zywej(zywa)
        if zywe is not None:
            porownano = True
            tabele_kopii = _tabele(conn)
            for tabela in zywe:
                if tabela.nazwa not in tabele_kopii:
                    if kopia_starsza:
                        pominiete.append(tabela.nazwa)
                    else:
                        usterki.append(f"W kopii brakuje tabeli {tabela.nazwa}")
                    continue
                w_kopii = _policz(conn, tabela.nazwa).liczba
                if w_kopii > tabela.liczba:
                    usterki.append(f"{tabela.nazwa}: kopia ma więcej wpisów niż księgi")
                elif w_kopii == 0 and tabela.liczba > 0:
                    if _zapis_po_dzienniku(tabela.pierwszy, ostatni):
                        roznice.append(RoznicaLiczby(tabela.nazwa, 0, tabela.liczba))
                    else:
                        usterki.append(f"{tabela.nazwa}: w księgach {tabela.liczba}, w kopii ani jednego")
                elif w_kopii < tabela.liczba:
                    roznice.append(RoznicaLiczby(tabela.nazwa, w_kopii, tabela.liczba))
        return WynikOdtworzenia(
            nazwa=nazwa,
            udane=not usterki,
            usterki=tuple(usterki),
            migracji=len(zastosowane),
            nieznane_migracje=nieznane,
            roznice=tuple(roznice),
            pominiete_tabele=tuple(pominiete),
            porownano=porownano,
            ostatni_wpis=ostatni,
            nip=kopia_nip,
        )
    except sqlite3.DatabaseError as blad:
        return _porazka(nazwa, f"Nie da się odczytać kopii jako bazy: {blad}.")


def _tabele_zywej(zywa: sqlite3.Connection) -> tuple[_Tabela, ...] | None:
    """Tabele klas ksiąg, które są w żywej bazie, w kolejności z `TABELE`. `None`, gdy bazy nie da się odczytać."""
    try:
        istniejace = _tabele(zywa)
        return tuple(
            _policz(zywa, nazwa)
            for nazwa, opis in TABELE.items()
            if opis.klasa in _KLASY_KSIEG and nazwa in istniejace
        )
    except sqlite3.DatabaseError:
        return None


def _policz(conn: sqlite3.Connection, nazwa: str) -> _Tabela:
    kolumny = {str(wiersz[1]) for wiersz in conn.execute(f'PRAGMA table_info("{nazwa}")').fetchall()}
    if _ZATWIERDZONO in kolumny:
        warunek = f'WHERE "{_ZATWIERDZONO}" IS NOT NULL'
        kolumna_czasu: str | None = _ZATWIERDZONO
    else:
        warunek = ""
        kolumna_czasu = _UTWORZONO if _UTWORZONO in kolumny else None
    wiersz_liczby: tuple[int] | None = conn.execute(f'SELECT count(*) FROM "{nazwa}" {warunek}').fetchone()
    liczba = 0 if wiersz_liczby is None else wiersz_liczby[0]
    pierwszy: str | None = None
    if kolumna_czasu is not None:
        wiersz_pierwszego: tuple[str | None] | None = conn.execute(
            f'SELECT min("{kolumna_czasu}") FROM "{nazwa}" {warunek}'
        ).fetchone()
        pierwszy = None if wiersz_pierwszego is None else wiersz_pierwszego[0]
    return _Tabela(nazwa=nazwa, liczba=liczba, pierwszy=pierwszy)


def _zapis_po_dzienniku(pierwszy: str | None, ostatni: datetime | None) -> bool:
    """Czy najwcześniejszy zapis w księgach powstał po ostatnim wpisie dziennika kopii.

    Gdy brak jednego z dwóch czasów, nie ma dowodu, że kopia była starsza. Wtedy to usterka.
    """
    if pierwszy is None or ostatni is None:
        return False
    return datetime.fromisoformat(pierwszy) > ostatni


def _tabele(conn: sqlite3.Connection) -> frozenset[str]:
    wiersze: list[tuple[str]] = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return frozenset(wiersz[0] for wiersz in wiersze)


def _migracje_kopii(conn: sqlite3.Connection) -> tuple[str, ...]:
    if "schemat_migracja" not in _tabele(conn):
        return ()
    wiersze: list[tuple[str]] = conn.execute("SELECT nazwa FROM schemat_migracja ORDER BY numer").fetchall()
    return tuple(wiersz[0] for wiersz in wiersze)


def _migracje_programu() -> frozenset[str]:
    return frozenset(plik.name for plik in MIGRACJE_DIR.glob("*.sql"))


def _nip_kopii(conn: sqlite3.Connection) -> str | None:
    if "podmiot" not in _tabele(conn):
        return None
    wiersz: tuple[str] | None = conn.execute("SELECT nip FROM podmiot WHERE id = 1").fetchone()
    return None if wiersz is None else wiersz[0]


def _ostatni_wpis_dziennika(conn: sqlite3.Connection) -> datetime | None:
    if "dziennik_zdarzen" not in _tabele(conn):
        return None
    wiersz: tuple[str | None] | None = conn.execute("SELECT max(czas) FROM dziennik_zdarzen").fetchone()
    if wiersz is None or wiersz[0] is None:
        return None
    return datetime.fromisoformat(wiersz[0])


def _porazka(nazwa: str, *usterki: str) -> WynikOdtworzenia:
    return WynikOdtworzenia(
        nazwa=nazwa,
        udane=False,
        usterki=usterki,
        migracji=0,
        nieznane_migracje=(),
        roznice=(),
        pominiete_tabele=(),
        porownano=False,
        ostatni_wpis=None,
        nip=None,
    )


def _wybierz_kopie(dostepne: tuple[pliki_kopii.Kopia, ...], nazwa: str | None) -> pliki_kopii.Kopia:
    if nazwa is None:
        if not dostepne:
            raise Odmowa(kod="rdzen.kopii_nie_ma", komunikat="Nie ma jeszcze żadnej kopii.", co_dalej="Zrób kopię.")
        # Lista kopii idzie od najstarszej, więc ostatnia jest najnowsza.
        return dostepne[-1]
    for kopia in dostepne:
        if kopia.nazwa == nazwa:
            return kopia
    raise Odmowa(
        kod="rdzen.kopia_brak",
        komunikat="Nie ma takiej kopii na dysku.",
        co_dalej="Odśwież listę kopii i wybierz inną.",
        pole="nazwa",
    )


def _plik_nieczytelny() -> Odmowa:
    return Odmowa(
        kod="rdzen.kopia_nieczytelna",
        komunikat="Tego pliku nie da się odczytać.",
        co_dalej="Wskaż inny plik kopii.",
        pole="sciezka",
    )


def _komunikat_odczytu(blad: OSError) -> str:
    if blad.errno in _BRAK_MIEJSCA:
        return _TEKST_BRAK_MIEJSCA
    return f"Nie da się odczytać kopii: {blad.strerror or blad}."


def _nip_z_configu(config: Path | None) -> str | None:
    # Brak configu albo klucza nie blokuje sprawdzenia. Wtedy wynik pokaże NIP z samej kopii.
    if config is None:
        return None
    try:
        with config.open("rb") as plik:
            dane: dict[str, object] = tomllib.load(plik)
    except (OSError, tomllib.TOMLDecodeError):
        return None
    firma = dane.get("firma")
    if not isinstance(firma, dict):
        return None
    nip = firma.get("nip")
    return nip if isinstance(nip, str) else None


def _szczegoly(usterki: tuple[str, ...]) -> str | None:
    return "\n".join(usterki) if usterki else None
