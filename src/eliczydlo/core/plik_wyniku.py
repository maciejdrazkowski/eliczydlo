"""Plik wynikowy z wpisem w dzienniku: jedna droga zapisu.

Reguła: wpis dziennika zatwierdza się PIERWSZY, a plik idzie na dysk PO
commicie, atomowo (`core.pliki.zapisz_atomowo`). Bajty pliku leżą w
`plik_oczekujacy` w tej samej transakcji co wpis, więc gdy zapis na dysk
się nie uda, nie zostaje ani wpis bez pliku bez sposobu jego dokończenia,
ani plik bez wpisu: wiersz czeka na ponowienie (`ponow_oczekujace`,
polecenie `eliczydlo plik ponow`).

Miejsca zapisu pliku z wpisem dziennika wołają `zapisz_wpis_z_plikiem`.
Nie składają `dziennik.zapisz` i `po_zatwierdzeniu` osobno, bo wtedy
kolejność i ponowienie zależałyby od każdego wołającego z osobna.
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any

from eliczydlo.bledy import BazaError
from eliczydlo.core import dziennik
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.pliki import zapisz_atomowo
from eliczydlo.core.transakcja import po_zatwierdzeniu, transakcja


class PlikWynikuError(BazaError):
    """Wpis w dzienniku zapisany, plik na dysku NIE.

    Wpis i bajty pliku są w bazie, więc zapis da się ponowić poleceniem
    `eliczydlo plik ponow`. Na podstawie tego wyjątku nie wolno uznać, że
    plik istnieje."""

    kod = "dziennik.plik_niezapisany"

    def __init__(self, *, wpis_id: int, sciezka: Path, przyczyna: str) -> None:
        # Przyczyna jako tekst: wyjątek idzie łączem zdalnym (`klienci.zdalne_kodek`),
        # a zagnieżdżony `OSError` nie przeżyłby tej drogi jako obiekt.
        self.wpis_id = wpis_id
        self.sciezka = sciezka
        self.przyczyna = przyczyna
        super().__init__(
            f"Wpis w dzienniku zdarzeń (id {wpis_id}) jest zapisany, ale plik "
            f"{sciezka} NIE został zapisany: {przyczyna}. Plik czeka w bazie. "
            "Zamknij program, który może go blokować, i w Centrum systemu > Diagnostyka naciśnij „Zapisz zaległe pliki” "
            "(albo uruchom `eliczydlo plik ponow`)."
        )


def zapisz_wpis_z_plikiem(
    conn: sqlite3.Connection,
    *,
    operacja: str,
    encja: str,
    sciezka: Path,
    bajty: bytes,
    dane_po: dict[str, Any] | None = None,
    dane_przed: dict[str, Any] | None = None,
    encja_id: int | None = None,
) -> int:
    """Dopisuje wpis dziennika opisujący plik i planuje jego zapis po commicie.

    Zwraca id wpisu. Wpis niesie w `dane_po.plik_wynikowy` ścieżkę, sumę SHA-256 i
    rozmiar bajtów, czyli dowód, co miało trafić na dysk. Wołać można w bloku
    `transakcja` albo bez niego; blok otwiera się sam (zagnieżdżony jako
    savepoint). Gdy zapis na dysk padnie po commicie, rzuca `PlikWynikuError`
    z id wpisu, a wiersz z bajtami zostaje do ponowienia."""
    suma = hashlib.sha256(bajty).hexdigest()
    opis_pliku = {"sciezka": str(sciezka), "sha256": suma, "bajtow": len(bajty)}
    with transakcja(conn):
        wpis_id = dziennik.zapisz(
            conn,
            operacja=operacja,
            encja=encja,
            dane_przed=dane_przed,
            dane_po={**(dane_po or {}), "plik_wynikowy": opis_pliku},
            encja_id=encja_id,
        )
        # Nowsza treść tej samej ścieżki zastępuje starszą: ponowienie zapisu nie może przywrócić starych bajtów.
        conn.execute("DELETE FROM plik_oczekujacy WHERE sciezka = ?", (str(sciezka),))
        kursor = conn.execute(
            "INSERT INTO plik_oczekujacy (wpis_id, sciezka, bajty) VALUES (?, ?, ?)",
            (wpis_id, str(sciezka), sqlite3.Binary(bajty)),
        )
        oczekujacy_id = wymagany_lastrowid(kursor)
        po_zatwierdzeniu(
            conn,
            lambda: _zapisz_i_zwolnij(conn, oczekujacy_id, wpis_id, sciezka, bajty),
        )
    return wpis_id


def _zapisz_i_zwolnij(
    conn: sqlite3.Connection,
    oczekujacy_id: int,
    wpis_id: int,
    sciezka: Path,
    bajty: bytes,
) -> None:
    """Zapis atomowy na dysk, a po nim usunięcie wiersza oczekującego.

    Wiersz znika dopiero po udanym zapisie. Gdyby usunięcie padło po zapisie,
    wiersz zostanie, a ponowienie napisze ten sam plik drugi raz, bez szkody."""
    try:
        zapisz_atomowo(sciezka, bajty)
    except OSError as blad:
        raise PlikWynikuError(wpis_id=wpis_id, sciezka=sciezka, przyczyna=str(blad)) from blad
    with transakcja(conn):
        conn.execute("DELETE FROM plik_oczekujacy WHERE id = ?", (oczekujacy_id,))


def porzuc_oczekujace(conn: sqlite3.Connection, sciezka: Path) -> None:
    """Usuwa bajty czekające na zapis pod tą ścieżką.

    Wołane, gdy zeznanie za tę ścieżkę zostało odmówione albo nie powstało: bajty z wcześniejszej
    treści nie mogą wrócić przez `ponow_oczekujace`."""
    with transakcja(conn):
        conn.execute("DELETE FROM plik_oczekujacy WHERE sciezka = ?", (str(sciezka),))


def ponow_oczekujace(conn: sqlite3.Connection) -> tuple[list[Path], list[PlikWynikuError]]:
    """Ponawia zapis wszystkich plików czekających w `plik_oczekujacy`.

    Zwraca ścieżki zapisanych plików i błędy tych, które znów padły. Pliki
    przechodzą w kolejności id, a każdy błąd jest zbierany, nie przerywa reszty.
    Bajty każdego wiersza czyta się dopiero w jego własnej transakcji, więc
    nowszy zapis tej samej ścieżki, który zdążył się w międzyczasie, nie zostaje
    nadpisany starą treścią."""
    conn.row_factory = sqlite3.Row
    ids = [wiersz["id"] for wiersz in conn.execute("SELECT id FROM plik_oczekujacy ORDER BY id").fetchall()]
    zapisane: list[Path] = []
    bledy: list[PlikWynikuError] = []
    for oczekujacy_id in ids:
        try:
            sciezka = _ponow_jeden(conn, oczekujacy_id)
        except PlikWynikuError as blad:
            bledy.append(blad)
            continue
        if sciezka is not None:
            zapisane.append(sciezka)
    return zapisane, bledy


def _ponow_jeden(conn: sqlite3.Connection, oczekujacy_id: int) -> Path | None:
    """Zapisuje jeden zaległy plik w blokadzie pisarza.

    Wiersz czyta się ponownie w tej samej transakcji, w której zapisuje się plik.
    Gdy zniknął (nowszy zapis tej ścieżki go zastąpił albo już został zapisany),
    nic się nie robi i zwraca `None`."""
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT id, wpis_id, sciezka, bajty FROM plik_oczekujacy WHERE id = ?",
            (oczekujacy_id,),
        ).fetchone()
        if wiersz is None:
            return None
        sciezka = Path(wiersz["sciezka"])
        _zapisz_i_zwolnij(conn, wiersz["id"], wiersz["wpis_id"], sciezka, bytes(wiersz["bajty"]))
    return sciezka


def zalegly_zapis(conn: sqlite3.Connection, sciezka: Path) -> bool:
    """Czy pod `sciezka` czeka zapis, którego bajty nie trafiły na dysk (`plik_oczekujacy`).

    Plik na dysku jest wtedy starszy od wpisu dziennika, więc nie wolno go wysyłać ani uznać za aktualny."""
    return conn.execute("SELECT 1 FROM plik_oczekujacy WHERE sciezka = ? LIMIT 1", (str(sciezka),)).fetchone() is not None


class ZapisPoWysylce:
    """Zapis UPO po wysyłce do KSeF: `with ZapisPoWysylce() as zapis, transakcja(conn):`.

    Wysyłka już się dokonała (numer KSeF jest zajęty), więc błąd zapisu pliku nie może przerwać
    księgowania ani wyjść jako wyjątek. Zostaje w `blad`, a plik czeka w `plik_oczekujacy` na
    `eliczydlo plik ponow`. Wyjątek przychodzi dopiero po commicie zewnętrznego bloku transakcji, więc
    kontekst łapie go na zewnątrz `transakcja`."""

    def __init__(self) -> None:
        self.blad: PlikWynikuError | None = None

    def __enter__(self) -> ZapisPoWysylce:
        return self

    def __exit__(self, typ: object, wartosc: BaseException | None, slad: object) -> bool:
        if isinstance(wartosc, PlikWynikuError):
            self.blad = wartosc
            return True
        return False
