"""Przeniesienie dziennika zdarzeń i zdarzeń podmiotu z modułu rdzen.

Wpis zachowuje id, czas, operację i treść. Encja mówi, której nowej tabeli wiersz wskazuje
(`encje_dziennika.tsv`). Wpis bez tabeli albo bez wiersza, który już nie istnieje, dostaje
`tabela` = `stara:<encja>` i pusty `wiersz_id`. Pierwotne wskazanie zostaje w `przeniesienie_dziennik`.
Gdy encja ma znany cel, a wiersza w nowej bazie brak, przeniesienie podaje ostrzeżenie z tabelą i liczbą wpisów.
Zdarzenia podmiotu nie mają w starej bazie tabeli, więc ich wiersze powstają z wpisów dziennika.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from eliczydlo.przeniesienie import gotowosc
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza.klasy import SqlWartosc

ENCJE_PLIK = Path(__file__).resolve().parents[1] / "encje_dziennika.tsv"
# Wartość kolumny `nowa_tabela`, gdy encja nie ma tabeli w nowej bazie.
BRAK = "brak"
OPERACJA_WYCOFANIA = "podmiot.zdarzenie.wycofanie"
ENCJA_ZDARZENIA = "zdarzenie_podmiotu"
# Stara baza zapisywała wycofanie jako wpis, który wskazuje wpis dziennika, a nie wiersz tabeli.
TABELA_DZIENNIKA = "dziennik_zdarzen"
POWOD_WYCOFANIA = "Wycofane w starym programie"
# Wejście wpisu bez źródła w starym dzienniku. Kolumna `wejscie` nie przyjmuje NULL.
WEJSCIE_BEZ_ZRODLA = "stara:bez_zrodla"
_CZAS = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")


@dataclass(frozen=True, slots=True)
class Encja:
    stara_tabela: str
    nowa_tabela: str
    powod: str

    @property
    def ma_cel(self) -> bool:
        return self.nowa_tabela != BRAK


def _wczytaj_encje(plik: Path) -> Mapping[str, Encja]:
    wynik: dict[str, Encja] = {}
    for linia in plik.read_text(encoding="utf-8").splitlines()[1:]:
        encja, stara, nowa, powod = linia.split("\t")
        if encja in wynik:
            raise ValueError(f"Encja {encja} jest w encje_dziennika.tsv więcej niż raz.")
        if nowa == BRAK and (stara or not powod):
            raise ValueError(f"Encja {encja} bez celu ma mieć pusty `stara_tabela` i powód.")
        if nowa != BRAK and (not stara or powod):
            raise ValueError(f"Encja {encja} z celem ma mieć `stara_tabela` i pusty powód.")
        wynik[encja] = Encja(stara_tabela=stara, nowa_tabela=nowa, powod=powod)
    return wynik


ENCJE: Mapping[str, Encja] = _wczytaj_encje(ENCJE_PLIK)


def dziennik(z: Zrodlo, c: Cel) -> None:
    podmiot = _entity_id_podmiotu(z)
    brakujace: dict[str, int] = {}
    for w in sorted(z.wiersze(TABELA_DZIENNIKA), key=lambda r: _calkowita(r["id"]) or 0):
        brakujaca = _wpis(w, podmiot, c)
        if brakujaca is not None:
            brakujace[brakujaca] = brakujace.get(brakujaca, 0) + 1
    # Jedno ostrzeżenie na tabelę, żeby raport pokazał tabelę i liczbę wpisów.
    for tabela, liczba in brakujace.items():
        # Moduł tabeli miówi, który moduł trzeba przenieść, żeby wiersz się pojawił.
        modul = gotowosc.modul_tabeli(tabela)
        kto = f" (moduł {modul})" if modul is not None else ""
        c.ostrzezenie(
            "przeniesienie.brak_nowego_numeru",
            tabela,
            liczba,
            f"Wpisy dziennika wskazują wiersze tabeli {tabela}{kto}, których nie ma w nowej bazie: {liczba}.",
        )


def _wpis(w: Mapping[str, int | float | str | bytes | None], podmiot: str | None, c: Cel) -> str | None:
    """Przenosi jeden wpis. Zwraca nową tabelę, gdy wpis wskazuje wiersz, którego w nowej bazie nie ma."""
    nr = _calkowita(w["id"])
    if nr is None:
        raise ValueError("Wpis dziennika bez id.")
    zrodla = (Pochodzenie(TABELA_DZIENNIKA, str(nr)),)
    encja = _tekst(w["encja"])
    operacja = _tekst(w["operacja"])
    czas = _tekst(w["ts"])
    if encja is None or encja not in ENCJE:
        c.odmowa(
            "przeniesienie.nieznana_encja",
            zrodla,
            f"Program nie zna encji „{encja}” w dzienniku.",
            "Dopisz encję do encje_dziennika.tsv albo popraw wpis w starym programie.",
        )
        return None
    if operacja is None or czas is None or not _CZAS.fullmatch(czas):
        c.odmowa(
            "przeniesienie.zapis_odrzucony",
            zrodla,
            "Wpis dziennika nie ma operacji albo czasu w formacie UTC z milisekundami.",
            "Popraw wpis w starym programie.",
        )
        return None
    try:
        przed = _slownik(w["dane_przed"])
        po = _slownik(w["dane_po"])
    except json.JSONDecodeError:
        # Zepsuty JSON zatrzymuje tylko ten wpis, a reszta dziennika idzie dalej.
        c.odmowa(
            "przeniesienie.zapis_odrzucony",
            zrodla,
            f"Wpis dziennika {nr} ma zepsuty JSON w danych przed albo po zapisie.",
            "Popraw wpis w starym programie.",
        )
        return None
    entity = _tekst(w["entity_id"])
    if entity and entity != podmiot:
        c.odmowa(
            "przeniesienie.obcy_podmiot",
            zrodla,
            "Wpis dziennika należy do innego podmiotu niż ten przenoszony.",
            "Usuń wpis obcego podmiotu ze starej bazy przed przeniesieniem.",
        )
        return None

    ustalenie = _encja_wiersza(w, c)
    wiersz: dict[str, SqlWartosc] = {
        "czas": czas,
        "id_polecenia": _id_polecenia(_tekst(w["command_id"]), nr),
        "operacja": operacja,
        "tabela": ustalenie.tabela,
        "wiersz_id": ustalenie.wiersz_id,
        "przed_json": _tekst(w["dane_przed"]),
        "po_json": _tekst(w["dane_po"]),
        "osoba": None,
        "wejscie": _tekst(w["source"]) or WEJSCIE_BEZ_ZRODLA,
        "powod": _tekst(w["reason"]),
        "utworzono": czas,
    }
    c.wstaw("dziennik_zdarzen", wiersz, zrodla=zrodla, id=nr)
    if ustalenie.wskazanie is not None:
        _zapisz_wskazanie(c, nr, ustalenie.wskazanie)
    if encja == ENCJA_ZDARZENIA:
        _zdarzenie_podmiotu(przed, po, operacja, czas, zrodla, c)
    return ustalenie.brakujaca


@dataclass(frozen=True, slots=True)
class _Ustalenie:
    tabela: str
    wiersz_id: int | None
    wskazanie: tuple[str, str] | None
    # Nowa tabela, której wiersza brak, choć encja ją zna.
    brakujaca: str | None = None


def _encja_wiersza(w: Mapping[str, int | float | str | bytes | None], c: Cel) -> _Ustalenie:
    """Nowa tabela i numer wiersza, na który wskazuje wpis, oraz pierwotne wskazanie do zapisu."""
    encja = str(w["encja"])
    ent = ENCJE[encja]
    wskazany = _calkowita(w["encja_id"])
    if wskazany is None:
        return _Ustalenie(tabela=f"stara:{encja}", wiersz_id=None, wskazanie=None)
    if _tekst(w["operacja"]) == OPERACJA_WYCOFANIA:
        # Wycofanie wskazuje wpis dziennika, a nie wiersz tabeli.
        return _Ustalenie(
            tabela=f"stara:{encja}", wiersz_id=None, wskazanie=(TABELA_DZIENNIKA, str(wskazany))
        )
    stara = ent.stara_tabela if ent.ma_cel else f"stara:{encja}"
    wskazanie = (stara, str(wskazany))
    if ent.ma_cel:
        nowe = c.nowe_id(Pochodzenie(ent.stara_tabela, str(wskazany)), ent.nowa_tabela)
        if nowe is not None:
            return _Ustalenie(tabela=ent.nowa_tabela, wiersz_id=nowe, wskazanie=wskazanie)
        return _Ustalenie(
            tabela=f"stara:{encja}", wiersz_id=None, wskazanie=wskazanie, brakujaca=ent.nowa_tabela
        )
    return _Ustalenie(tabela=f"stara:{encja}", wiersz_id=None, wskazanie=wskazanie)


def _zdarzenie_podmiotu(
    przed: Mapping[str, object] | None,
    po: Mapping[str, object] | None,
    operacja: str,
    czas: str,
    zrodla: tuple[Pochodzenie, ...],
    c: Cel,
) -> None:
    if po is None:
        c.odmowa(
            "przeniesienie.zapis_odrzucony",
            zrodla,
            "Zdarzenie podmiotu nie ma danych po zapisie.",
            "Popraw wpis w starym programie.",
        )
        return
    if operacja == OPERACJA_WYCOFANIA:
        _wycofanie(przed, po, czas, zrodla, c)
        return
    wiersz = _wiersz_zdarzenia(po, czas)
    if wiersz is None:
        c.odmowa(
            "przeniesienie.zapis_odrzucony",
            zrodla,
            "Zdarzenie podmiotu nie ma rodzaju albo daty.",
            "Popraw wpis w starym programie.",
        )
        return
    c.wstaw("zdarzenie_podmiotu", wiersz, zrodla=zrodla)


def _wycofanie(
    przed: Mapping[str, object] | None,
    po: Mapping[str, object],
    czas: str,
    zrodla: tuple[Pochodzenie, ...],
    c: Cel,
) -> None:
    wycofany = _calkowita(po.get("wycofuje"))
    cofniete = None if wycofany is None else c.nowe_id(
        Pochodzenie(TABELA_DZIENNIKA, str(wycofany)), "zdarzenie_podmiotu"
    )
    wiersz = None if przed is None else _wiersz_zdarzenia(przed, czas)
    if cofniete is None or wiersz is None:
        c.odmowa(
            "przeniesienie.wiszace_wskazanie",
            zrodla,
            "Wycofanie wskazuje zdarzenie podmiotu, którego nie ma w nowej bazie.",
            "Sprawdź wpis wycofania i zdarzenie, którego dotyczy, w starym dzienniku.",
        )
        return
    wiersz["cofa_id"] = cofniete
    wiersz["powod_cofniecia"] = POWOD_WYCOFANIA
    wiersz["utworzono"] = czas
    c.wstaw("zdarzenie_podmiotu", wiersz, zrodla=zrodla)


def _wiersz_zdarzenia(po: Mapping[str, object], czas: str) -> dict[str, SqlWartosc] | None:
    rodzaj = po.get("rodzaj")
    data = po.get("data")
    if not isinstance(rodzaj, str) or not isinstance(data, str):
        return None
    return {
        "rodzaj": rodzaj,
        "data": data,
        "forma": _tekst_lub_brak(po.get("forma")),
        "kapital_gr": _calkowita(po.get("kapital_grosze")),
        "udzial_gr": _calkowita(po.get("udzial_grosze")),
        "oplaty_gr": _calkowita(po.get("oplaty_grosze")),
        "bilans": _tekst_lub_brak(po.get("bilans")),
        "cofa_id": None,
        "powod_cofniecia": None,
        "utworzono": czas,
    }


def _zapisz_wskazanie(c: Cel, nr: int, wskazanie: tuple[str, str]) -> None:
    stara_tabela, stare_id = wskazanie
    c.wskazanie_dziennika(dziennik_id=nr, stara_tabela=stara_tabela, stare_id=stare_id)


def _entity_id_podmiotu(z: Zrodlo) -> str | None:
    wiersz = next(iter(z.wiersze("podmiot")), None)
    return None if wiersz is None else _tekst(wiersz["entity_id"])


def _id_polecenia(command_id: str | None, nr: int) -> str:
    # Wpis bez polecenia dostaje numer wpisu, żeby `wpisy_polecenia` mógł go znaleźć.
    return command_id if command_id else f"przeniesienie:{nr}"


def _slownik(wartosc: object) -> dict[str, object] | None:
    # Zepsuty JSON wyrzuca `json.JSONDecodeError`, a wywołujący zamienia go na odmowę wpisu.
    if not isinstance(wartosc, str | bytes):
        return None
    # `json.loads` zwraca `Any`. Deklaracja `object` zawęża go, zanim sprawdzimy kształt.
    dane: object = json.loads(wartosc)
    return dane if isinstance(dane, dict) else None


def _tekst(wartosc: object) -> str | None:
    if isinstance(wartosc, bytes):
        # Tekst zapisany jako BLOB wraca jako bajty, a `str` pokazałby go jako `b'...'`.
        return wartosc.decode("utf-8")
    return None if wartosc is None else str(wartosc)


def _tekst_lub_brak(wartosc: object) -> str | None:
    tekst = _tekst(wartosc)
    return tekst if tekst else None


def _calkowita(wartosc: object) -> int | None:
    if wartosc is None:
        return None
    if isinstance(wartosc, bool) or not isinstance(wartosc, int):
        raise ValueError(f"Wartość {wartosc!r} powinna być liczbą całkowitą.")
    return wartosc


LADOWANIE: tuple[Ladowanie, ...] = (Ladowanie(faza=Faza.DZIENNIK, funkcja=dziennik),)
