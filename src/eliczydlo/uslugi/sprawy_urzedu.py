"""Lista spraw urzędu: pisma, kontrole, raty, interpretacje, MDR i pełnomocnictwa w jednej liście z terminem.

Nic tu nie liczy terminów od nowa. Biorą się z rejestrów, które już je liczą: `podatki.ordynacja`,
`podatki.postepowania` i `uslugi.decyzje_organu`. Klucze czynności stoją na liście tylko wtedy, gdy usługa
zapisu nie odmówiłaby ich na podstawie stanu wpisu, więc okno i strona nie pokazują przycisku, który by zawiódł.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.podatki import ordynacja as podatki_ordynacja
from eliczydlo.podatki import ordynacja_terminy as reguly
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.uslugi import decyzje_organu
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import postepowania as uslugi_postepowania

RodzajSprawy = Literal["pismo", "kontrola", "rata", "interpretacja", "mdr", "pelnomocnictwo"]

#: Kolejność rodzajów. Stoi w `rodzaje` i rozstrzyga remisy w liście.
RODZAJE: tuple[RodzajSprawy, ...] = ("pismo", "kontrola", "rata", "interpretacja", "mdr", "pelnomocnictwo")

#: Termin w tym oknie dni (także po terminie) ma wagę „Wysoki”, tak jak w Skrzynce pracy.
DNI_PILNE = 7

_TYTUL_POSTEPOWANIA: dict[str, str] = {
    "kontrola": "Kontrola podatkowa",
    "postepowanie": "Postępowanie podatkowe",
    "postepowanie_119g": "Postępowanie z art. 119g",
}

#: Napisy sposobów doręczenia i wysłania dla człowieka. Klucze zostają w bazie i w CLI.
_SPOSOB: dict[str, str] = {
    "bezposrednio": "bezpośrednio",
    "awizo": "awizo",
    "e_doreczenie": "e-doręczenie",
    "e_us": "e-US",
    "placowka": "placówka",
    "urzad": "urząd",
}

#: Napisy roli w informacji MDR dla człowieka.
_ROLA: dict[str, str] = {"promotor": "promotor", "korzystajacy": "korzystający"}


@dataclass(frozen=True)
class Sprawa:
    rodzaj: RodzajSprawy
    #: Id wpisu w rejestrze swojego rodzaju (pisma, wniosku, decyzji, kontroli, informacji MDR, pełnomocnictwa).
    wpis_id: int
    tytul: str
    opis: str
    #: Termin czynności. `None` dla sprawy zamkniętej i otwartej bez terminu.
    termin: date | None
    termin_tekst: str
    otwarta: bool
    waga: str
    #: Klucze czynności, które usługa zapisu przyjmie dla tego wpisu. Okno i strona rysują tylko te.
    czynnosci: tuple[str, ...]


@dataclass(frozen=True)
class _Pozycja:
    sprawa: Sprawa
    #: Data do sortowania zamkniętych spraw, od najnowszej.
    data_ref: date


def _pl(dzien: date) -> str:
    return dzien.strftime("%d.%m.%Y")


def _waga(termin: date | None, otwarta: bool, dzisiaj: date) -> str:
    if not otwarta:
        return "Niski"
    if termin is not None and (termin - dzisiaj).days <= DNI_PILNE:
        return "Wysoki"
    return "Średni"


def _termin_tekst(termin: date | None, otwarta: bool, dzisiaj: date) -> str:
    if not otwarta:
        return "zamknięta"
    if termin is None:
        return "bez terminu"
    dni = (termin - dzisiaj).days
    if dni < 0:
        return "po terminie"
    if dni == 0:
        return "dziś"
    if dni == 1:
        return "za 1 dzień"
    return f"za {dni} dni"


def _pozycja(
    *,
    rodzaj: RodzajSprawy,
    wpis_id: int,
    tytul: str,
    opis: str,
    termin: date | None,
    otwarta: bool,
    czynnosci: tuple[str, ...],
    data_ref: date,
    dzisiaj: date,
) -> _Pozycja:
    return _Pozycja(
        sprawa=Sprawa(
            rodzaj=rodzaj,
            wpis_id=wpis_id,
            tytul=tytul,
            opis=opis,
            termin=termin,
            termin_tekst=_termin_tekst(termin, otwarta, dzisiaj),
            otwarta=otwarta,
            waga=_waga(termin, otwarta, dzisiaj),
            czynnosci=czynnosci,
        ),
        data_ref=data_ref,
    )


def _klucz(p: _Pozycja) -> tuple[int, int, int, int]:
    """Otwarte z terminem rosnąco, potem otwarte bez terminu, potem zamknięte od najnowszych."""
    s = p.sprawa
    indeks = RODZAJE.index(s.rodzaj)
    if s.otwarta and s.termin is not None:
        return (0, s.termin.toordinal(), indeks, s.wpis_id)
    if s.otwarta:
        return (1, 0, indeks, s.wpis_id)
    return (2, -p.data_ref.toordinal(), indeks, s.wpis_id)


def _pisma(conn: sqlite3.Connection, dzisiaj: date) -> list[_Pozycja]:
    pisma = podatki_ordynacja.lista_pism(conn)
    # Odpowiedź, która zachowała termin, zdejmuje wezwanie ze Skrzynki pracy (art. 12 § 6), więc i tu zamyka sprawę.
    zamkniete_wezwania = {
        p.odpowiedz_na for p in pisma if p.odpowiedz_na is not None and p.uniewazniono is None and p.zachowany
    }
    wynik: list[_Pozycja] = []
    for w in pisma:
        nieuniewazniony = w.uniewazniono is None
        if w.kierunek == "od_organu":
            assert w.doreczenie is not None  # pismo od organu zawsze ma doręczenie (`lista_pism`)
            otwarta = nieuniewazniony and w.zalatwione is None and w.id not in zamkniete_wezwania
            termin = w.termin_koniec if otwarta else None
            # Awizo albo e-doręczenie nieodebrane jeszcze nie jest doręczone: doręczenie przyjdzie z upływem okresu.
            if w.doreczenie > dzisiaj:
                opis = f"Doręczenie zastępcze nastąpi {_pl(w.doreczenie)} ({_SPOSOB[w.sposob]})"
            else:
                opis = f"Doręczono {_pl(w.doreczenie)} ({_SPOSOB[w.sposob]})"
            if w.termin_koniec is not None:
                opis += f", termin do {_pl(w.termin_koniec)}"
            czynnosci = _czynnosci_pisma_od_organu(w, nieuniewazniony)
            tytul = f"Pismo {w.znak} od {w.organ}"
        else:
            # Odpowiedź z zachowanym terminem jest załatwiona. Bez dowodu albo po terminie została otwarta.
            otwarta = nieuniewazniony and w.zalatwione is None and w.zachowany is not True
            termin = None
            opis = f"Wysłano {_pl(w.data_zdarzenia)} ({_SPOSOB[w.sposob]})"
            czynnosci = _czynnosci_pisma_do_organu(w, nieuniewazniony)
            tytul = f"Nasze pismo {w.znak} do {w.organ}"
        wynik.append(
            _pozycja(
                rodzaj="pismo", wpis_id=w.id, tytul=tytul, opis=opis, termin=termin, otwarta=otwarta,
                czynnosci=czynnosci, data_ref=w.data_zdarzenia, dzisiaj=dzisiaj,
            )
        )
    return wynik


def _czynnosci_pisma_od_organu(w: podatki_ordynacja.Pismo, nieuniewazniony: bool) -> tuple[str, ...]:
    """Te same warunki co `zapisz_odbior_pisma`, `zapisz_pismo_organu` (odpowiedź), `zalatw_pismo` i `uniewaznij_wpis`."""
    klucze: list[str] = []
    if (
        w.sposob in ("awizo", "e_doreczenie", "e_us")
        and w.data_odebrania is None
        and nieuniewazniony
        and w.zalatwione is None
    ):
        klucze.append("odebrane")
    if w.termin_rodzaj is not None and nieuniewazniony and w.zalatwione is None:
        klucze.append("odpowiedz")
    if nieuniewazniony and w.zalatwione is None:
        klucze.append("zalatwione")
    if nieuniewazniony:
        klucze.append("uniewaznij")
    return tuple(klucze)


def _czynnosci_pisma_do_organu(w: podatki_ordynacja.Pismo, nieuniewazniony: bool) -> tuple[str, ...]:
    """Te same warunki co `dopisz_dowod_otrzymania` (tylko e-doręczenie), `zalatw_pismo` i `uniewaznij_wpis`."""
    klucze: list[str] = []
    if w.sposob == "e_doreczenie" and w.dowod_otrzymania is None and nieuniewazniony:
        klucze.append("dowod")
    if nieuniewazniony and w.zalatwione is None:
        klucze.append("zalatwione")
    if nieuniewazniony:
        klucze.append("uniewaznij")
    return tuple(klucze)


def _kontrole(conn: sqlite3.Connection, dzisiaj: date) -> list[_Pozycja]:
    wynik: list[_Pozycja] = []
    for w in uslugi_postepowania.lista(conn):
        otwarta = w.data_zakonczenia is None
        termin: date | None = None
        dopisek = ""
        if otwarta and w.rodzaj == "postepowanie_119g" and w.data_doreczenia is not None:
            koniec = podatki_postepowania.koniec_terminu_119g(w.data_doreczenia)
            # Po końcu okna korekta nie ma już terminu do wykonania, zostaje tylko informacja (art. 81b § 1a).
            if koniec >= dzisiaj:
                termin = koniec
            else:
                dopisek = f", okno korekty (art. 81b § 1a) minęło {_pl(koniec)}"
        klucze: list[str] = []
        if otwarta:
            klucze.append("zakonczenie")
        if w.rodzaj == "postepowanie_119g" and w.data_doreczenia is None:
            klucze.append("doreczone")
        if not otwarta:
            klucze.append("cofnij_zakonczenie")
        wynik.append(
            _pozycja(
                rodzaj="kontrola", wpis_id=w.id,
                tytul=f"{_TYTUL_POSTEPOWANIA[w.rodzaj]} {w.podatek}",
                opis=f"{podatki_postepowania.opis_zakresu(w)}, organ {w.organ}{dopisek}",
                termin=termin, otwarta=otwarta, czynnosci=tuple(klucze),
                data_ref=w.data_zakonczenia or w.data_wszczecia, dzisiaj=dzisiaj,
            )
        )
    return wynik


def _raty(conn: sqlite3.Connection, dzisiaj: date) -> list[_Pozycja]:
    """Jedna sprawa na decyzję. Termin i kwota to najbliższa rata, która nie jest jeszcze zapłacona."""
    wynik: list[_Pozycja] = []
    for d in decyzje_organu.lista(conn):
        niezaplacone = [r for r in d.raty if not r.oplacona]
        rata = min(niezaplacone, key=lambda r: r.termin) if niezaplacone else (d.raty[-1] if d.raty else None)
        otwarta = bool(niezaplacone)
        if rata is None:
            opis = "Brak rat"
        elif otwarta:
            opis = f"Rata {rata.nr} z {len(d.raty)}, do zapłaty {formatuj_kwote(rata.pozostalo)} zł"
        else:
            opis = f"Wszystkie {len(d.raty)} rat zapłacone"
        klucze = ("zaplac_rate", "usun_decyzje") if otwarta else ("usun_decyzje",)
        wynik.append(
            _pozycja(
                rodzaj="rata", wpis_id=d.id,
                tytul=f"{decyzje_organu.NAZWY_ZOBOWIAZAN[d.zobowiazanie]} za {d.okres}",
                opis=opis,
                termin=rata.termin if otwarta and rata is not None else None,
                otwarta=otwarta, czynnosci=klucze, data_ref=d.data_decyzji, dzisiaj=dzisiaj,
            )
        )
    return wynik


def _interpretacje(conn: sqlite3.Connection, ksiegi_handlowe: bool, dzisiaj: date) -> list[_Pozycja]:
    wynik: list[_Pozycja] = []
    for i in podatki_ordynacja.lista_interpretacji(conn, ksiegi_handlowe):
        # Żywa: nie unieważniona i nie zamknięta. Z niej biorą się klucze, bo usługi zmiany i dni wyłączone
        # przyjmują także wniosek już doręczony.
        zywa = i.uniewazniono is None and i.zamkniecie is None
        # Otwarta: wciąż czeka na coś. Brak doręczenia, albo doręczenie po terminie bez wydania (stan NIEZNANE).
        # Wniosek wydany i doręczony w terminie jest załatwiony, a usługa zamknięcia takiego odmawia.
        otwarta = zywa and (i.data_doreczenia is None or i.stan_wydania == reguly.NIEZNANE)
        termin = i.termin_wydania if otwarta and i.data_wydania is None else None
        # Te same warunki co w `uslugi.ordynacja`: daty, zmiana, dni wyłączone, zamknięcie i unieważnienie.
        zmiana = (
            i.uniewazniono is None
            and i.data_zmiany is None
            and i.zamkniecie in (None, reguly.ZAMKNIECIE_PRZYJETA_MILCZACA)
            and (i.data_doreczenia is not None or i.milczaca_od is not None)
        )
        klucze: list[str] = []
        if zywa and (i.data_wydania is None or i.data_doreczenia is None):
            klucze.append("daty")
        if zmiana:
            klucze.append("zmiana")
        if zywa:
            klucze.append("dni_wylaczone")
        if zywa and i.data_wydania is None and i.data_doreczenia is None:
            klucze.append("zamknij")
        if i.uniewazniono is None:
            klucze.append("uniewaznij")
        wynik.append(
            _pozycja(
                rodzaj="interpretacja", wpis_id=i.id,
                tytul=f"Wniosek o interpretację {i.znak}",
                opis=f"{i.zakres}; {podatki_ordynacja.opis_stanu_interpretacji(i)}",
                termin=termin, otwarta=otwarta, czynnosci=tuple(klucze),
                data_ref=i.data_zlozenia, dzisiaj=dzisiaj,
            )
        )
    return wynik


def _mdr(conn: sqlite3.Connection, dzisiaj: date) -> list[_Pozycja]:
    wynik: list[_Pozycja] = []
    for m in podatki_ordynacja.lista_mdr(conn):
        otwarta = m.przekazano is None and m.uniewazniono is None
        if m.rodzaj == "schemat":
            tytul = "Schemat podatkowy (MDR-1)"
            opis = f"Rola: {_ROLA.get(m.rola or '', 'brak')}"
        else:
            tytul = f"Stosowanie schematu (MDR-3) za {m.rok}"
            opis = f"NSP: {m.nsp or 'brak'}"
        klucze: list[str] = []
        if otwarta:
            klucze.append("przekazano")
        if (
            otwarta
            and m.rola == "korzystajacy"
            and m.podstawa == "poinformowany_o_obowiazku"
            and m.otrzymano is None
        ):
            klucze.append("otrzymano")
        if m.uniewazniono is None:
            klucze.append("uniewaznij")
        wynik.append(
            _pozycja(
                rodzaj="mdr", wpis_id=m.id, tytul=tytul, opis=opis,
                termin=m.termin if otwarta else None, otwarta=otwarta, czynnosci=tuple(klucze),
                data_ref=m.data_zdarzenia or m.koniec_okresu or date.min, dzisiaj=dzisiaj,
            )
        )
    return wynik


def _pelnomocnictwa(conn: sqlite3.Connection, dzisiaj: date) -> list[_Pozycja]:
    wynik: list[_Pozycja] = []
    for p in podatki_ordynacja.lista_pelnomocnictw(conn):
        # Otwarte, dopóki nie unieważniono, nie minął koniec i nie odwołano go wcześniej. Przed początkiem
        # pełnomocnictwo jeszcze nie działa, ale nie wygasło, więc też czeka na swoją datę.
        otwarta = (
            p.uniewazniono is None
            and (p.data_do is None or dzisiaj <= p.data_do)
            and (p.data_odwolania is None or dzisiaj < p.data_odwolania)
        )
        # Odwołanie z datą przyszłą kończy pełnomocnictwo tego dnia, więc to ono jest terminem.
        if p.data_odwolania is not None:
            termin = p.data_odwolania
        else:
            termin = p.data_do
        klucze: list[str] = []
        if p.uniewazniono is None and p.data_odwolania is None:
            klucze.append("odwolaj")
        if p.uniewazniono is None:
            klucze.append("uniewaznij")
        wynik.append(
            _pozycja(
                rodzaj="pelnomocnictwo", wpis_id=p.id,
                tytul=f"Pełnomocnictwo dla {p.pelnomocnik}",
                opis=f"{podatki_ordynacja.RODZAJE_PELNOMOCNICTWA[p.rodzaj]}, zakres: {p.zakres}",
                termin=termin if otwarta else None, otwarta=otwarta, czynnosci=tuple(klucze),
                data_ref=p.data_od, dzisiaj=dzisiaj,
            )
        )
    return wynik


def lista(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date) -> tuple[Sprawa, ...]:
    """Wszystkie sprawy urzędu. Termin pisma od organu to ten sam termin, który pokazuje Skrzynka pracy."""
    ksiegi_handlowe = uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    pozycje = [
        *_pisma(conn, dzisiaj),
        *_kontrole(conn, dzisiaj),
        *_raty(conn, dzisiaj),
        *_interpretacje(conn, ksiegi_handlowe, dzisiaj),
        *_mdr(conn, dzisiaj),
        *_pelnomocnictwa(conn, dzisiaj),
    ]
    pozycje.sort(key=_klucz)
    return tuple(p.sprawa for p in pozycje)


def rodzaje(sprawy: Sequence[Sprawa]) -> tuple[tuple[str, int], ...]:
    """Rodzaje, które mają wpisy, z liczbą wpisów, w kolejności `RODZAJE`."""
    ile = Counter(s.rodzaj for s in sprawy)
    return tuple((rodzaj, ile[rodzaj]) for rodzaj in RODZAJE if ile[rodzaj])
