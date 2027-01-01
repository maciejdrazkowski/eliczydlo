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
from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.budowa import CO_DALEJ_OBCY_PODMIOT
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.wartosci import wiersz_starej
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
    for w in sorted(z.wiersze(TABELA_DZIENNIKA), key=lambda r: odczyt.calkowita_lub_brak("id", r["id"]) or 0):
        brakujaca = None
        with wiersz_starej(c, TABELA_DZIENNIKA, w["id"]):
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
    nr = odczyt.calkowita_lub_brak("id", w["id"])
    if nr is None:
        raise ValueError("Wpis dziennika bez id.")
    zrodla = (Pochodzenie(TABELA_DZIENNIKA, str(nr)),)
    encja = odczyt.tekst(w["encja"])
    operacja = odczyt.tekst(w["operacja"])
    czas = odczyt.tekst(w["ts"])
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
    except ValueError:
        # Zepsuty JSON i tekst spoza UTF-8 są ValueError. Zatrzymują tylko ten wpis, a reszta dziennika idzie dalej.
        c.odmowa(
            "przeniesienie.zapis_odrzucony",
            zrodla,
            f"Wpis dziennika {nr} ma zepsuty JSON w danych przed albo po zapisie.",
            "Popraw wpis w starym programie.",
        )
        return None
    entity = odczyt.tekst(w["entity_id"])
    if entity and entity != podmiot:
        c.odmowa(
            "przeniesienie.obcy_podmiot",
            zrodla,
            "Wpis dziennika należy do innego podmiotu niż ten przenoszony.",
            CO_DALEJ_OBCY_PODMIOT,
        )
        return None

    ustalenie = _encja_wiersza(w, c)
    wiersz: dict[str, SqlWartosc] = {
        "czas": czas,
        "id_polecenia": _id_polecenia(odczyt.tekst(w["command_id"]), nr),
        "operacja": operacja,
        "tabela": ustalenie.tabela,
        "wiersz_id": ustalenie.wiersz_id,
        "przed_json": odczyt.tekst(w["dane_przed"]),
        "po_json": odczyt.tekst(w["dane_po"]),
        "osoba": None,
        "wejscie": odczyt.tekst(w["source"]) or WEJSCIE_BEZ_ZRODLA,
        "powod": odczyt.tekst(w["reason"]),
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
    wskazany = odczyt.calkowita_lub_brak("encja_id", w["encja_id"])
    if wskazany is None:
        return _Ustalenie(tabela=f"stara:{encja}", wiersz_id=None, wskazanie=None)
    if odczyt.tekst(w["operacja"]) == OPERACJA_WYCOFANIA:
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
    wiersz = _wiersz_zdarzenia(po, czas, zrodla, c)
    if wiersz is None:
        return
    c.wstaw("zdarzenie_podmiotu", wiersz, zrodla=zrodla)


def _wycofanie(
    przed: Mapping[str, object] | None,
    po: Mapping[str, object],
    czas: str,
    zrodla: tuple[Pochodzenie, ...],
    c: Cel,
) -> None:
    wycofany = odczyt.calkowita_lub_brak("wycofuje", po.get("wycofuje"))
    if wycofany is None:
        c.odmowa(
            "przeniesienie.zapis_odrzucony",
            zrodla,
            "Wycofanie nie wskazuje cofniętego zdarzenia.",
            "Popraw wpis wycofania w starym programie.",
        )
        return
    if przed is None:
        c.odmowa(
            "przeniesienie.zapis_odrzucony",
            zrodla,
            "Wycofanie nie ma danych zdarzenia z chwili cofnięcia.",
            "Popraw wpis wycofania w starym programie.",
        )
        return
    # Błąd danych zdarzenia zgłasza `_wiersz_zdarzenia` i wtedy wpis już jest w raporcie, więc nie dokładamy drugiej odmowy.
    wiersz = _wiersz_zdarzenia(przed, czas, zrodla, c)
    if wiersz is None:
        return
    cofniete = c.nowe_id(Pochodzenie(TABELA_DZIENNIKA, str(wycofany)), "zdarzenie_podmiotu")
    if cofniete is None:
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


# Rodzaje i formy jak w CHECK tabeli zdarzenie_podmiotu. Wartość spoza nich to odmowa, bo wstawienie by się nie udało.
_RODZAJE_ZDARZENIA = frozenset(
    (
        "wpis_krs",
        "zbycie_udzialow",
        "zmiana_krs",
        "umowa_spolki",
        "uchwala_zatwierdzenia",
        "wykreslenie",
        "otwarcie_likwidacji",
        "ogloszenie_likwidacji",
        "zatwierdzenie_likwidacji",
        "ogloszenie_upadlosci",
        "przeksztalcenie",
    )
)
_FORMY_ZDARZENIA = frozenset(("s24", "notarialna"))


def _wiersz_zdarzenia(
    po: Mapping[str, object], czas: str, zrodla: tuple[Pochodzenie, ...], c: Cel
) -> dict[str, SqlWartosc] | None:
    rodzaj = po.get("rodzaj")
    if not isinstance(rodzaj, str):
        c.odmowa(
            "przeniesienie.zapis_odrzucony",
            zrodla,
            "Zdarzenie podmiotu nie ma rodzaju albo daty.",
            "Popraw wpis w starym programie.",
        )
        return None
    if rodzaj not in _RODZAJE_ZDARZENIA:
        _odmowa_zdarzenia(c, zrodla, "rodzaj", rodzaj)
        return None
    forma = _tekst_lub_brak(po.get("forma"))
    if forma is not None and forma not in _FORMY_ZDARZENIA:
        _odmowa_zdarzenia(c, zrodla, "forma", forma)
        return None
    # Daty i liczby czyta się tu, a nie w INSERT, bo zła wartość w INSERT kończy się surowym błędem SQLite.
    dzien = odczyt.data("data", po.get("data")).isoformat()
    kapital = odczyt.calkowita_lub_brak("kapital_grosze", po.get("kapital_grosze"))
    udzial = odczyt.calkowita_lub_brak("udzial_grosze", po.get("udzial_grosze"))
    oplaty = odczyt.calkowita_lub_brak("oplaty_grosze", po.get("oplaty_grosze"))
    bilans_tekst = _tekst_lub_brak(po.get("bilans"))
    bilans = None if bilans_tekst is None else odczyt.data("bilans", bilans_tekst).isoformat()
    brakujace = _brakujace_pola(rodzaj, forma, kapital, udzial, oplaty, bilans)
    if brakujace:
        _brak_pol_zdarzenia(c, zrodla, rodzaj, brakujace)
        return None
    return {
        "rodzaj": rodzaj,
        "data": dzien,
        "forma": forma,
        "kapital_gr": kapital,
        "udzial_gr": udzial,
        "oplaty_gr": oplaty,
        "bilans": bilans,
        "cofa_id": None,
        "powod_cofniecia": None,
        "utworzono": czas,
    }


def _odmowa_zdarzenia(c: Cel, zrodla: tuple[Pochodzenie, ...], pole: str, wartosc: str) -> None:
    wpis = zrodla[0]
    c.odmowa(
        "przeniesienie.zapis_odrzucony",
        zrodla,
        f"Wiersz {wpis.stara_tabela} nr {wpis.stare_id} ma w danych zdarzenia {pole} {wartosc!r}, "
        "którego nowy układ nie zna. Zdarzenie podmiotu nie trafia do nowej bazy.",
        "Popraw zdarzenie w starym programie i ponów przeniesienie. Stary plik zostaje bez zmian.",
    )


def _brakujace_pola(
    rodzaj: str, forma: str | None, kapital: int | None, udzial: int | None, oplaty: int | None, bilans: str | None
) -> list[str]:
    # Te same warunki co CHECK w migracji 0003. Brak pola wywraca INSERT surowym błędem, więc odmowa idzie przed nim.
    brak: list[str] = []
    if rodzaj == "umowa_spolki":
        if forma is None:
            brak.append("forma")
        if kapital is None:
            brak.append("kapital_grosze")
        if udzial is None:
            brak.append("udzial_grosze")
        if forma == "s24" and oplaty is None:
            brak.append("oplaty_grosze")
    if rodzaj == "uchwala_zatwierdzenia" and bilans is None:
        brak.append("bilans")
    return brak


def _brak_pol_zdarzenia(c: Cel, zrodla: tuple[Pochodzenie, ...], rodzaj: str, brakujace: list[str]) -> None:
    wpis = zrodla[0]
    c.odmowa(
        "przeniesienie.zapis_odrzucony",
        zrodla,
        f"Wiersz {wpis.stara_tabela} nr {wpis.stare_id} ma zdarzenie „{rodzaj}” bez wymaganych pól: "
        f"{', '.join(brakujace)}. Zdarzenie podmiotu nie trafia do nowej bazy.",
        "Uzupełnij zdarzenie w starym programie i ponów przeniesienie. Stary plik zostaje bez zmian.",
    )


def _zapisz_wskazanie(c: Cel, nr: int, wskazanie: tuple[str, str]) -> None:
    stara_tabela, stare_id = wskazanie
    c.wskazanie_dziennika(dziennik_id=nr, stara_tabela=stara_tabela, stare_id=stare_id)


def _entity_id_podmiotu(z: Zrodlo) -> str | None:
    wiersz = next(iter(z.wiersze("podmiot")), None)
    return None if wiersz is None else odczyt.tekst(wiersz["entity_id"])


def _id_polecenia(command_id: str | None, nr: int) -> str:
    # Wpis bez polecenia dostaje numer wpisu, żeby `wpisy_polecenia` mógł go znaleźć.
    return command_id if command_id else f"przeniesienie:{nr}"


def _slownik(wartosc: object) -> dict[str, object] | None:
    # Zepsuty JSON wyrzuca `json.JSONDecodeError`, a tekst spoza UTF-8 `UnicodeDecodeError`. Obie są `ValueError`, a wywołujący zamienia je na odmowę wpisu.
    if not isinstance(wartosc, str | bytes):
        return None
    # `json.loads` zwraca `Any`. Deklaracja `object` zawęża go, zanim sprawdzimy kształt.
    dane: object = json.loads(wartosc)
    return dane if isinstance(dane, dict) else None


def _tekst_lub_brak(wartosc: object) -> str | None:
    tekst = odczyt.tekst(wartosc)
    return tekst if tekst else None


LADOWANIE: tuple[Ladowanie, ...] = (Ladowanie(faza=Faza.DZIENNIK, funkcja=dziennik),)
