"""Cofnięcie przełączenia: firma wraca do starego programu, a nowy plik zostaje odsunięty.

`podglad_cofnij` tylko czyta nowe księgi. `cofnij` działa w osobnym procesie CLI i blokuje obie bazy.
Nie cofa niczego, co wyszło na zewnątrz albo dostało numer. Nowy plik nie jest kasowany: zmienia nazwę
na `eliczydlo.ksiegi-cofnieta-<czas>.sqlite`, a wpisy po przełączeniu zostają w nim do ręcznego przeniesienia.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from eliczydlo.przeniesienie import gotowosc
from eliczydlo.przeniesienie.alarm import plik_wal, rozmiar_i_zmiana, skroty_starej
from eliczydlo.przeniesienie.blokada import zablokuj
from eliczydlo.przeniesienie.budowa import OPISY_DIR
from eliczydlo.przeniesienie.opis import OpisModulu, wczytaj_gotowe
from eliczydlo.przeniesienie.przelaczenie import (
    config_firmy,
    fsync_katalogu,
    id_polecenia_programu,
    katalog_przeniesienia,
    stara_firmy,
    zapisz_plik,
)
from eliczydlo.silnik import baza, potwierdzenie
from eliczydlo.silnik.baza.kopia import katalog_kopii_firmy
from eliczydlo.silnik.kodek import do_json, z_json
from eliczydlo.silnik.kontekst import KontekstProgramu
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.stan_firmy import (
    StanFirmy,
    StanZnacznika,
    Znacznik,
    napraw_znacznik,
    sciezka_nowej,
    stan_firmy,
    zapisz_znacznik,
)

NAZWA_WPISOW = "wpisy-po-przelaczeniu.json"
# Teksty są stałe, bo podgląd musi dać ten sam skrót przy każdym wywołaniu.
_SKUTKI = (
    "Firma wraca do starego programu.",
    "Nowy plik ksiąg zostaje odsunięty, nie jest kasowany.",
    "Wpisy z listy trzeba wprowadzić ręcznie w starym programie.",
)
_NAZWA_TABELI = re.compile(r"[a-z][a-z0-9_]*")


@dataclass(frozen=True, slots=True)
class PolecenieCofnij:
    """Cofnięcie nie niesie parametrów: cofa ostatnie przełączenie, a zgodę daje potwierdzony podgląd."""


@dataclass(frozen=True, slots=True)
class WpisPoPrzelaczeniu:
    """Zmiana w nowych księgach po przełączeniu. Stary program jej nie zna, więc trzeba ją wprowadzić ręcznie."""

    dziennik_id: int
    czas: str
    operacja: str
    tabela: str
    wiersz_id: int | None
    po_json: str | None


@dataclass(frozen=True, slots=True)
class PodgladCofniecia:
    wpisy: tuple[WpisPoPrzelaczeniu, ...]
    skutki: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikCofniecia:
    stan_firmy: StanFirmy
    odsunieta: str
    wpisy: tuple[WpisPoPrzelaczeniu, ...]
    powtorzone: bool


@dataclass(frozen=True, slots=True)
class WpisCofniecia:
    """Jedno cofnięcie firmy zapisane przed zmianą nazwy. Powtórka po przerwaniu po C7 zwraca z niego wynik."""

    id_polecenia: str
    # Id przełączenia, które to cofnięcie cofa. Powtórka tego przełączenia po cofnięciu musi odmówić.
    przelaczenie_id: str
    odsunieta: str
    ostatni_id: int
    wpisy: tuple[WpisPoPrzelaczeniu, ...]


@dataclass(frozen=True, slots=True)
class ZapisCofniecia:
    """Wszystkie cofnięcia firmy po kolei. Ostatni wpis to cofnięcie w toku albo ostatnio zakończone.

    Wpisy zostają, także zakończone, bo id ich poleceń są zużyte: powtórka takiego polecenia po kolejnym
    przełączeniu nie może cofnąć cudzego przełączenia.
    """

    cofniecia: tuple[WpisCofniecia, ...]


def podglad_cofnij(k: KontekstProgramu, p: PolecenieCofnij) -> PodgladCofniecia:
    """Pokazuje wpisy po przełączeniu i nic nie zapisuje. Zdarzenie blokujące to odmowa także tutaj."""
    stara = stara_firmy(k)
    stan = stan_firmy(stara)
    if stan is StanFirmy.STARA and k.id_polecenia is not None:
        # Podgląd bez id nie rozpoznaje powtórki, więc odmowa zużytego id dotyczy tylko podglądu z id.
        _odmow_zuzytego(_czytaj_zapis(katalog_przeniesienia(stara)), k.id_polecenia)
    _wymagaj_nowej(k, stan)
    with closing(baza.otworz(sciezka_nowej(stara), tylko_odczyt=True)) as conn:
        return _podglad(conn, _opisy_modulow())


def cofnij(k: KontekstProgramu, p: PolecenieCofnij) -> WynikCofniecia:
    """Cofa przełączenie. Każdy krok zostawia stan, który opisuje tabela `cofnij`.

    Wymaga potwierdzonego podglądu z tym samym skrótem. Powtórzenie z tym samym `id_polecenia`
    po zmianie nazwy zwraca zapisany wynik, a inne `id_polecenia` daje odmowę. Id, które cofnęło
    wcześniejsze przełączenie, jest zużyte i odmawia, gdy firma od tamtej pory przeszła dalej.
    """
    stara = stara_firmy(k)
    stan = stan_firmy(stara)
    if stan is StanFirmy.STARA:
        return _powtorzenie(k, stara)
    _wymagaj_nowej(k, stan)
    id_polecenia = id_polecenia_programu(k)
    nowa = sciezka_nowej(stara)
    katalog = katalog_przeniesienia(stara)
    odsunieta = stara.parent / _nazwa_odsunietej(k.zegar.teraz())

    _krok(1)
    stara_conn = zablokuj(stara)
    try:
        _krok(2)
        nowa_conn = zablokuj(nowa)
        try:
            _krok(3)
            _odmow_po_nowszym_przelaczeniu(katalog, nowa_conn, id_polecenia)
            _sprawdz_stara(stara_conn, nowa_conn)
            podglad = _podglad(nowa_conn, _opisy_modulow())
            potwierdzenie.sprawdz(k, podglad)
            ostatni_id = _ostatni_id(nowa_conn)
            przelaczenie_id = _id_przelaczenia(nowa_conn)
            _krok(4)
            katalog.mkdir(parents=True, exist_ok=True)
            wpis = WpisCofniecia(
                id_polecenia=id_polecenia,
                przelaczenie_id=przelaczenie_id,
                odsunieta=odsunieta.name,
                ostatni_id=ostatni_id,
                wpisy=podglad.wpisy,
            )
            zapisz_plik(katalog / NAZWA_WPISOW, do_json(_z_wpisem(katalog, wpis)))
            _krok(5)
            _zamknij_nowa(nowa_conn, nowa)
        finally:
            nowa_conn.close()
        _krok(6)
        _zapisz_cofniecie(stara, id_polecenia, k.zegar.teraz())
        _krok(7)
        _przesun_nowa(nowa, odsunieta, stara)
        _krok(8)
        _sprawdz_odsunieta(odsunieta, nowa, stara, ostatni_id)
        _krok(9)
    finally:
        stara_conn.close()
    return WynikCofniecia(
        stan_firmy=StanFirmy.STARA,
        odsunieta=odsunieta.name,
        wpisy=podglad.wpisy,
        powtorzone=False,
    )


def blokujace(conn: sqlite3.Connection, opisy: tuple[OpisModulu, ...]) -> tuple[str, ...]:
    """Zdarzenia blokujące cofnięcie, których nie było w chwili przełączenia.

    Wiersz z listy `blokady_json` już wyszedł albo dostał numer przy przełączeniu, więc go nie liczy się
    ponownie. Wynik to nazwy dokumentów w kolejności opisów i rosnących id.
    """
    zapisane = _zapisane_blokady(conn)
    nazwy: list[str] = []
    for opis in opisy:
        for blokada in opis.blokady_cofniecia:
            if not _NAZWA_TABELI.fullmatch(blokada.tabela):
                raise ValueError(f"Niedozwolona nazwa tabeli w blokadzie: {blokada.tabela!r}.")
            wiersze: list[tuple[int]] = conn.execute(
                f"SELECT id FROM {blokada.tabela} WHERE {blokada.warunek}"
            ).fetchall()
            bylo = zapisane.get((blokada.tabela, blokada.opis), set())
            for (wiersz_id,) in sorted(wiersze):
                if wiersz_id not in bylo:
                    nazwy.append(f"{blokada.opis} ({blokada.tabela} {wiersz_id})")
    return tuple(nazwy)


def zmiany(conn: sqlite3.Connection) -> tuple[WpisPoPrzelaczeniu, ...]:
    """Wiersze dziennika dopisane po przełączeniu, czyli powyżej `granica_dziennika` ostatniego przełączenia."""
    wiersz: tuple[int] | None = conn.execute(
        "SELECT granica_dziennika FROM przeniesienie_ksiag ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if wiersz is None:
        raise ValueError("Nowy plik ksiąg nie ma zapisu przełączenia; to błąd programu.")
    wiersze: list[tuple[int, str, str, str, int | None, str | None]] = conn.execute(
        "SELECT id, czas, operacja, tabela, wiersz_id, po_json FROM dziennik_zdarzen WHERE id > ? ORDER BY id",
        (wiersz[0],),
    ).fetchall()
    return tuple(
        WpisPoPrzelaczeniu(
            dziennik_id=dziennik_id,
            czas=czas,
            operacja=operacja,
            tabela=tabela,
            wiersz_id=wiersz_id,
            po_json=po_json,
        )
        for dziennik_id, czas, operacja, tabela, wiersz_id, po_json in wiersze
    )


def _podglad(conn: sqlite3.Connection, opisy: tuple[OpisModulu, ...]) -> PodgladCofniecia:
    nazwy = blokujace(conn, opisy)
    if nazwy:
        raise Odmowa(
            kod="przeniesienie.cofniecie_zablokowane",
            komunikat="Po przełączeniu wyszło na zewnątrz albo dostało numer: " + "; ".join(nazwy) + ".",
            co_dalej="Cofnięcie nie jest możliwe. Te dokumenty zostają w nowym programie.",
        )
    return PodgladCofniecia(wpisy=zmiany(conn), skutki=_SKUTKI)


def _powtorzenie(k: KontekstProgramu, stara: Path) -> WynikCofniecia:
    id_polecenia = id_polecenia_programu(k)
    zapis = _czytaj_zapis(katalog_przeniesienia(stara))
    wpis = None if zapis is None else _wpis(zapis, id_polecenia)
    if zapis is None or wpis is None:
        raise Odmowa(
            kod="przeniesienie.nie_przelaczona",
            komunikat="Firma nie jest w nowych księgach, a to polecenie nie cofało tego przełączenia.",
            co_dalej="Pracuj w starym programie. Nowe przełączenie zaczyna się od starej bazy.",
        )
    _odmow_zuzytego(zapis, id_polecenia)
    return WynikCofniecia(
        stan_firmy=StanFirmy.STARA,
        odsunieta=wpis.odsunieta,
        wpisy=wpis.wpisy,
        powtorzone=True,
    )


def zapisany_cofniecie(k: KontekstProgramu) -> WynikCofniecia | None:
    """Zapisany wynik cofnięcia o tym samym id, gdy firma już wróciła do starego programu. Tylko odczyt.

    Inne id albo firma jeszcze w nowych księgach daje None, a wtedy zwykła ścieżka odmawia jak dotychczas.
    """
    stara = stara_firmy(k)
    if stan_firmy(stara) is not StanFirmy.STARA:
        return None
    zapis = _czytaj_zapis(katalog_przeniesienia(stara))
    # Tylko ostatnie cofnięcie ma zapisany wynik, starsze id kończy się odmową z `_powtorzenie`
    if zapis is None or zapis.cofniecia[-1].id_polecenia != id_polecenia_programu(k):
        return None
    return _powtorzenie(k, stara)


def _odmow_po_nowszym_przelaczeniu(katalog: Path, nowa: sqlite3.Connection, id_polecenia: str) -> None:
    # Id, które cofnęło inne przełączenie, nie cofa już nic. Wyjątek to przerwane cofnięcie bieżącego
    # przełączenia: jego wpis wskazuje to samo przełączenie, więc dokończenie z tym id jest bezpieczne.
    zapis = _czytaj_zapis(katalog)
    if zapis is None:
        return
    wpis = _wpis(zapis, id_polecenia)
    if wpis is None or wpis.przelaczenie_id == _id_przelaczenia(nowa):
        return
    raise _zuzyte()


def przelaczenie_cofniete_tym_id(k: KontekstProgramu) -> bool:
    """Czy jakiekolwiek cofnięcie cofnęło przełączenie z tym `id_polecenia`, a firma jest nadal w starym programie.

    Powtórka takiego przełączenia nie może go odtworzyć, bo firma wróciłaby do nowych ksiąg drugi raz.
    Nowe przełączenie ma nowe id, więc nie trafia tutaj.
    """
    # Podgląd liczy się bez id, więc bez id nie ma powtórki do rozpoznania
    if k.id_polecenia is None:
        return False
    stara = stara_firmy(k)
    if stan_firmy(stara) is not StanFirmy.STARA:
        return False
    zapis = _czytaj_zapis(katalog_przeniesienia(stara))
    return zapis is not None and any(wpis.przelaczenie_id == k.id_polecenia for wpis in zapis.cofniecia)


def _wymagaj_nowej(k: KontekstProgramu, stan: StanFirmy) -> None:
    if stan is StanFirmy.NOWA:
        return
    if stan is StanFirmy.ZAGUBIONA:
        katalog = katalog_kopii_firmy(config_firmy(k))
        raise Odmowa(
            kod="przeniesienie.zagubiona",
            komunikat="Nowy plik ksiąg po przełączeniu zniknął.",
            co_dalej=f"Odtwórz księgi z kopii w katalogu {katalog} albo zwróć plik na miejsce.",
        )
    raise Odmowa(
        kod="przeniesienie.nie_przelaczona",
        komunikat="Firma nie jest w nowych księgach, więc nie ma czego cofać.",
        co_dalej="Sprawdź, czy wskazano właściwy config firmy.",
    )


def _sprawdz_stara(stara_conn: sqlite3.Connection, nowa_conn: sqlite3.Connection) -> None:
    # Stara baza jest zablokowana, więc jej skróty liczy się przez to samo połączenie, a nie przez ponowne otwarcie.
    zapisane = _skroty_z_przelaczenia(nowa_conn)
    biezace = skroty_starej(stara_conn)
    zmienione = tuple(sorted(t for t in zapisane.keys() | biezace.keys() if zapisane.get(t) != biezace.get(t)))
    if zmienione:
        raise Odmowa(
            kod="przeniesienie.stary_plik_zmieniony",
            komunikat="Stary plik zmienił się po przełączeniu: " + ", ".join(zmienione) + ".",
            co_dalej="Nie cofaj: stary plik nie zgadza się już z przełączeniem. Pracuj w nowym programie.",
        )


def _skroty_z_przelaczenia(conn: sqlite3.Connection) -> dict[str, str]:
    wiersz: tuple[str] | None = conn.execute(
        "SELECT stare_skroty_json FROM przeniesienie_ksiag ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if wiersz is None:
        raise ValueError("Nowy plik ksiąg nie ma zapisu przełączenia; to błąd programu.")
    dane: object = json.loads(wiersz[0])
    if not isinstance(dane, dict):
        raise ValueError("stare_skroty_json nie jest obiektem; to błąd programu.")
    skroty: dict[str, str] = {}
    for tabela, skrot in dane.items():
        if not isinstance(tabela, str) or not isinstance(skrot, str):
            raise ValueError("stare_skroty_json ma pole, które nie jest tekstem; to błąd programu.")
        skroty[tabela] = skrot
    return skroty


def _zapisane_blokady(conn: sqlite3.Connection) -> dict[tuple[str, str], set[int]]:
    wiersz: tuple[str] | None = conn.execute(
        "SELECT blokady_json FROM przeniesienie_ksiag ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if wiersz is None:
        raise ValueError("Nowy plik ksiąg nie ma zapisu przełączenia; to błąd programu.")
    dane: object = json.loads(wiersz[0])
    if not isinstance(dane, list):
        raise ValueError("blokady_json nie jest listą; to błąd programu.")
    zapisane: dict[tuple[str, str], set[int]] = {}
    for wpis in dane:
        if not isinstance(wpis, dict):
            raise ValueError("blokady_json ma wpis, który nie jest obiektem; to błąd programu.")
        tabela = wpis.get("tabela")
        opis = wpis.get("opis")
        klucze = wpis.get("id")
        if not isinstance(tabela, str) or not isinstance(opis, str) or not isinstance(klucze, list):
            raise ValueError("Wpis blokady_json ma złe pola; to błąd programu.")
        zbior = zapisane.setdefault((tabela, opis), set())
        for klucz in klucze:
            if not isinstance(klucz, int) or isinstance(klucz, bool):
                raise ValueError("Klucz w blokady_json nie jest liczbą całkowitą; to błąd programu.")
            zbior.add(klucz)
    return zapisane


def _ostatni_id(conn: sqlite3.Connection) -> int:
    wiersz: tuple[int] = conn.execute("SELECT COALESCE(MAX(id), 0) FROM dziennik_zdarzen").fetchone()
    return wiersz[0]


def _id_przelaczenia(conn: sqlite3.Connection) -> str:
    wiersz: tuple[str] | None = conn.execute(
        "SELECT id_polecenia FROM przeniesienie_ksiag ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if wiersz is None:
        raise ValueError("Nowy plik ksiąg nie ma zapisu przełączenia; to błąd programu.")
    return wiersz[0]


def _zamknij_nowa(conn: sqlite3.Connection, nowa: Path) -> None:
    # Wchłonięcie `-wal` i tryb DELETE sprawiają, że nowy plik jest jednym kompletnym plikiem.
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    conn.execute("PRAGMA journal_mode = DELETE").fetchone()
    conn.close()
    for obok in (plik_wal(nowa), nowa.with_name(nowa.name + "-journal")):
        if obok.exists():
            raise Odmowa(
                kod="przeniesienie.baza_w_uzyciu",
                komunikat=f"Obok {nowa.name} został plik {obok.name}.",
                co_dalej="Zamknij program i inne połączenia do tej firmy, a potem cofnij ponownie.",
            )


def _zapisz_cofniecie(stara: Path, id_polecenia: str, czas: datetime) -> None:
    rozmiar, zmiana = rozmiar_i_zmiana(stara)
    wal_rozmiar, wal_zmiana = rozmiar_i_zmiana(plik_wal(stara))
    zapisz_znacznik(
        stara,
        Znacznik(
            stan=StanZnacznika.COFNIETO,
            czas=czas,
            id_polecenia=id_polecenia,
            stary_rozmiar=rozmiar,
            stary_zmieniono_ns=zmiana,
            wal_rozmiar=wal_rozmiar,
            wal_zmieniono_ns=wal_zmiana,
        ),
    )


def _przesun_nowa(nowa: Path, odsunieta: Path, stara: Path) -> None:
    try:
        os.replace(nowa, odsunieta)
    except OSError as blad:
        # Znacznik wraca na przełączono, bo nowy plik dalej stoi pod swoją nazwą.
        napraw_znacznik(stara)
        raise Odmowa(
            kod="przeniesienie.baza_w_uzyciu",
            komunikat=f"Nowego pliku ksiąg nie udało się przesunąć: {blad}.",
            co_dalej="Zamknij program i inne połączenia do tej firmy, a potem cofnij ponownie.",
        ) from blad
    fsync_katalogu(stara.parent)


def _sprawdz_odsunieta(odsunieta: Path, nowa: Path, stara: Path, ostatni_id: int) -> None:
    # Ostatnie id dziennika musi zgadzać się z zapisaną listą, inaczej ktoś zapisał do pliku po C3.
    try:
        conn = zablokuj(odsunieta)
        try:
            wiersz: tuple[int] = conn.execute("SELECT COALESCE(MAX(id), 0) FROM dziennik_zdarzen").fetchone()
        finally:
            conn.close()
    except Odmowa:
        _przywroc(odsunieta, nowa, stara)
        raise
    if wiersz[0] != ostatni_id:
        _przywroc(odsunieta, nowa, stara)
        raise Odmowa(
            kod="przeniesienie.baza_w_uzyciu",
            komunikat="Nowe księgi zmieniły się w trakcie cofania, więc cofnięcie przerwano.",
            co_dalej="Zamknij program i inne połączenia do tej firmy, a potem cofnij ponownie.",
        )


def _przywroc(odsunieta: Path, nowa: Path, stara: Path) -> None:
    os.replace(odsunieta, nowa)
    fsync_katalogu(stara.parent)
    napraw_znacznik(stara)


def _czytaj_zapis(katalog: Path) -> ZapisCofniecia | None:
    try:
        tekst = (katalog / NAZWA_WPISOW).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    zapis = z_json(ZapisCofniecia, tekst)
    if not zapis.cofniecia:
        raise ValueError("Zapis cofnięć nie ma żadnego wpisu; to błąd programu.")
    return zapis


def _z_wpisem(katalog: Path, wpis: WpisCofniecia) -> ZapisCofniecia:
    # Dokończenie przerwanego cofnięcia zastępuje jego dotychczasowy wpis, a nowe id dopisuje się na końcu.
    zapis = _czytaj_zapis(katalog)
    poprzednie = () if zapis is None else tuple(w for w in zapis.cofniecia if w.id_polecenia != wpis.id_polecenia)
    return ZapisCofniecia(cofniecia=(*poprzednie, wpis))


def _wpis(zapis: ZapisCofniecia, id_polecenia: str) -> WpisCofniecia | None:
    for wpis in zapis.cofniecia:
        if wpis.id_polecenia == id_polecenia:
            return wpis
    return None


def _odmow_zuzytego(zapis: ZapisCofniecia | None, id_polecenia: str) -> None:
    # Cofnięcie, po którym firma przeszła dalej, już nic nie cofa, więc jego id odmawia przed każdą zmianą.
    # Ostatnie cofnięcie jest poza odmową, bo jego powtórka oddaje zapisany wynik.
    if zapis is None or _wpis(zapis, id_polecenia) is None or zapis.cofniecia[-1].id_polecenia == id_polecenia:
        return
    raise _zuzyte()


def _zuzyte() -> Odmowa:
    return Odmowa(
        kod="przeniesienie.cofniecie_zuzyte",
        komunikat="To polecenie już cofnęło wcześniejsze przełączenie, a firma znowu przeszła do nowych ksiąg.",
        co_dalej=(
            "Nie powtarzaj tego polecenia. Do cofnięcia bieżącego przełączenia użyj nowego "
            "identyfikatora polecenia."
        ),
    )


def _nazwa_odsunietej(czas: datetime) -> str:
    # Taki sam format czasu jak przy kopiach, żeby nazwy sortowały się po dacie.
    znacznik = czas.strftime("%Y%m%dT%H%M%S") + f"{czas.microsecond:06d}"
    return f"eliczydlo.ksiegi-cofnieta-{znacznik}.sqlite"


def _opisy_modulow() -> tuple[OpisModulu, ...]:
    moduly = tuple(sorted({wpis.modul for wpis in gotowosc.GOTOWE}))
    return wczytaj_gotowe(OPISY_DIR, moduly)


def _krok(numer: int) -> None:
    """Punkt przed krokiem C`numer`. Zwykły przebieg nic nie robi, a test przerwania go podmienia."""
    return None
