"""Podatki lokalne JDG i spółki cywilnej: wpis decyzji albo deklaracji i jej rat.

Dotyczy podatku od nieruchomości i podatku od środków transportowych. Obie formy są ich
podatnikami jako podmioty bez osobowości prawnej, w tym spółka nieposiadająca osobowości prawnej
(art. 3 ust. 1 i art. 9 ust. 1 ustawy o podatkach i opłatach lokalnych), więc bramą jest rodzaj
księgi KPiR, a nie forma. Spółka z o.o. ich jeszcze nie ma. Program nie liczy stawek
i nie sprawdza górnych granic z obwieszczenia MF: kwoty rat i ich terminy wpisuje człowiek
z decyzji gminy albo z deklaracji. Rata to termin przesuwany na dzień roboczy (art. 12 OP)
i koszt, który pokazuje skrzynka pracy.

Brak wpisu za rok to pozycja braku, gdy poprzednie lata ten podatek miały wpisany. Program
nie wie, czy podatek w tym roku w ogóle jest, więc nie zakłada go sam, tylko pyta o wpis
za rok, który już był.

Decyzja za rok i podatek jest jedna. Korekta zastępuje jej raty, a dawny stan trafia do
dziennika zdarzeń jako `dane_przed`.

Sprzedaż ostatniego lokalu albo pojazdu tego rodzaju kończy obowiązek od pewnego roku. Właściciel zapisuje
ten rok (`zapisz_koniec`), a od niego braków nie ma, dopóki nie wpisano decyzji za rok ustania albo późniejszy
(nowy przedmiot przywraca pilnowanie). Podatek nieruchomości wygasa z upływem miesiąca, w którym ustały
okoliczności, a podatek za ten rok liczy się proporcjonalnie (art. 6 ust. 4 i 5 ustawy o podatkach i opłatach
lokalnych); środki transportowe wygasają z końcem miesiąca zbycia albo wyrejestrowania (art. 9 ust. 4). Ustanie
od roku, za który jest wpis, program odrzuca. Ustanie, za które jest późniejszy wpis, jest nieaktualne i
zostaje zastąpione nowym.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.wejscie import operacja

OPERACJA = "podatek_lokalny.zapisz_decyzje"
OPERACJA_KONIEC = "podatek_lokalny.koniec_zapisany"
OPERACJA_COFNIJ_KONIEC = "podatek_lokalny.koniec_cofniety"
ENCJA = "podatek_lokalny"

PODATKI: dict[str, str] = {
    "nieruchomosci": "podatek od nieruchomości",
    "srodki_transportowe": "podatek od środków transportowych",
}
DOKUMENTY: dict[str, str] = {"decyzja": "decyzja gminy", "deklaracja": "deklaracja"}

_ROK_OD = 2000
_ROK_DO = 2100

#: Zakres zapisu ustania: to samo zdanie w karcie skrzynki, na stronie, w oknie i w pomocy CLI.
ZASADA_KONCA = (
    "Zapis dotyczy sytuacji po sprzedaży ostatniego lokalu albo pojazdu tego rodzaju; "
    "zapisany koniec wyłącza cały podatek tego rodzaju, nie jeden przedmiot."
)


def wskazowka_konca(rok: int) -> str:
    """Od którego roku zapisać koniec, gdy sprzedaż zdarzyła się w `rok`. Sprzedaż w trakcie roku kończy obowiązek
    od miesiąca sprzedaży, a podatek za ten rok liczy się do tego miesiąca, więc decyzja za `rok` ma być wpisana
    przed końcem od `rok + 1`."""
    return (
        f"{ZASADA_KONCA} Sprzedaż przed 1 stycznia {rok} r.: koniec od {rok} r. "
        f"Sprzedaż w {rok} r.: najpierw decyzja albo deklaracja za {rok} r. (podatek liczy się do miesiąca sprzedaży), "
        f"potem koniec od {rok + 1} r."
    )


@dataclass(frozen=True)
class Rata:
    termin: date
    kwota: Decimal


@dataclass(frozen=True)
class Decyzja:
    id: int
    rok: int
    podatek: str
    dokument: str
    raty: tuple[Rata, ...]


@dataclass(frozen=True)
class Brak:
    podatek: str
    rok: int


@dataclass(frozen=True)
class KoniecObowiazku:
    podatek: str
    od_roku: int


def parsuj_raty(tekst: str) -> tuple[Rata, ...]:
    """Wiersze `termin;kwota`, po jednym na ratę. Termin to RRRR-MM-DD albo DD.MM.RRRR,
    kwota z przecinkiem albo kropką. Ta sama funkcja czyta okno, stronę i CLI."""
    wiersze = [wiersz.strip() for wiersz in tekst.splitlines() if wiersz.strip()]
    if not wiersze:
        raise NieprawidloweDaneError(
            "Podaj co najmniej jedną ratę w postaci termin;kwota.",
            kod="podatek_lokalny.brak_rat",
        )
    raty: list[Rata] = []
    for numer, wiersz in enumerate(wiersze, start=1):
        czesci = wiersz.split(";")
        if len(czesci) != 2:
            raise NieprawidloweDaneError(
                f"Rata {numer}: wpisz termin i kwotę po średniku, np. 15.05.2027;1234,56.",
                kod="podatek_lokalny.nieprawidlowa_rata",
            )
        raty.append(Rata(termin=_termin(czesci[0].strip(), numer), kwota=parsuj_kwote(czesci[1])))
    return tuple(raty)


def zapisz_decyzje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    podatek: str,
    dokument: str,
    raty_tekst: str,
    *,
    kontekst: Kontekst,
    korekta: bool = False,
) -> Decyzja:
    """Wpisuje decyzję albo deklarację podatku za rok. Odmowa, gdy brakuje czegokolwiek
    z tego, co program musi znać: podatku z listy, rodzaju dokumentu, każdej kwoty raty
    i terminu w tym roku. Wpis za ten rok i podatek, który już jest, program zastępuje tylko
    przy `korekta=True`; bez tego odmawia i zostawia raty bez zmian."""
    _wymagaj_kpir(cfg)
    if not _ROK_OD <= rok <= _ROK_DO:
        raise NieprawidloweDaneError(
            f"Rok decyzji musi być w zakresie {_ROK_OD} do {_ROK_DO}.",
            kod="podatek_lokalny.nieprawidlowy_rok",
        )
    if podatek not in PODATKI:
        raise NieprawidloweDaneError(
            f"Nieznany podatek {podatek!r}. Dozwolone: {', '.join(PODATKI)}.",
            kod="podatek_lokalny.nieznany_podatek",
        )
    if dokument not in DOKUMENTY:
        raise NieprawidloweDaneError(
            f"Nieznany rodzaj dokumentu {dokument!r}. Dozwolone: {', '.join(DOKUMENTY)}.",
            kod="podatek_lokalny.nieznany_dokument",
        )
    raty = parsuj_raty(raty_tekst)
    for rata in raty:
        if rata.termin.year != rok:
            raise NieprawidloweDaneError(
                f"Termin raty {rata.termin:%d.%m.%Y} nie należy do roku {rok}.",
                kod="podatek_lokalny.termin_poza_rokiem",
            )
        if rata.kwota <= 0 or rata.kwota != rata.kwota.quantize(Decimal("0.01")):
            raise NieprawidloweDaneError(
                f"Kwota raty {rata.termin:%d.%m.%Y} musi być dodatnia i podana w złotych z groszami.",
                kod="podatek_lokalny.nieprawidlowa_kwota",
            )
    if len({rata.termin for rata in raty}) != len(raty):
        raise NieprawidloweDaneError(
            "Ten sam termin raty występuje dwa razy.",
            kod="podatek_lokalny.powtorzony_termin",
        )

    przed = _decyzja_roku(conn, rok, podatek)
    if przed is not None and not korekta:
        raise NieprawidloweDaneError(
            f"Za {rok} r. i ten podatek jest już wpis: {DOKUMENTY[przed.dokument]}, rat: {len(przed.raty)}. "
            "Program nie zastępuje go sam. Zaznacz korektę, jeśli ma zastąpić wszystkie raty tego "
            "podatku za ten rok, także te z innej gminy: drugiej decyzji za ten sam podatek i rok "
            "program nie prowadzi obok pierwszej.",
            kod="podatek_lokalny.decyzja_istnieje",
        )
    with operacja(conn, kontekst), transakcja(conn):
        if przed is not None:
            conn.execute("DELETE FROM podatek_lokalny_rata WHERE decyzja_id = ?", (przed.id,))
            conn.execute("DELETE FROM podatek_lokalny_decyzja WHERE id = ?", (przed.id,))
        kursor = conn.execute(
            "INSERT INTO podatek_lokalny_decyzja (rok, podatek, dokument) VALUES (?, ?, ?)",
            (rok, podatek, dokument),
        )
        decyzja_id = wymagany_lastrowid(kursor)
        conn.executemany(
            "INSERT INTO podatek_lokalny_rata (decyzja_id, termin, kwota_grosze) VALUES (?, ?, ?)",
            [(decyzja_id, rata.termin.isoformat(), int(rata.kwota * 100)) for rata in raty],
        )
        nowa = _decyzja_po_id(conn, decyzja_id)
        dziennik.zapisz(
            conn,
            OPERACJA,
            ENCJA,
            dane_przed=_slownik(przed) if przed is not None else None,
            dane_po=_slownik(nowa),
            encja_id=decyzja_id,
        )
    return nowa


def decyzje(conn: sqlite3.Connection, rok: int) -> tuple[Decyzja, ...]:
    """Wpisane decyzje i deklaracje za rok, z ratami, w kolejności podatków z `PODATKI`."""
    identyfikatory = conn.execute(
        "SELECT id FROM podatek_lokalny_decyzja WHERE rok = ? ORDER BY podatek",
        (rok,),
    ).fetchall()
    return tuple(_decyzja_po_id(conn, wiersz[0]) for wiersz in identyfikatory)


def terminy(conn: sqlite3.Connection) -> list[tuple[date, str]]:
    """Raty wszystkich wpisanych decyzji, w formie dla `terminy_jednorazowe` (przesuwane)."""
    wiersze = conn.execute(
        "SELECT d.rok, d.podatek, d.dokument, r.termin, r.kwota_grosze "
        "FROM podatek_lokalny_rata AS r "
        "JOIN podatek_lokalny_decyzja AS d ON d.id = r.decyzja_id "
        "ORDER BY r.termin, d.podatek"
    ).fetchall()
    return [
        (
            date.fromisoformat(termin),
            f"Rata: {PODATKI[podatek]} za {rok} ({DOKUMENTY[dokument]}), "
            f"{formatuj_kwote(Decimal(grosze) / 100)} zł",
        )
        for rok, podatek, dokument, termin, grosze in wiersze
    ]


def zapisz_koniec(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    podatek: str,
    od_roku: int,
    *,
    kontekst: Kontekst,
) -> KoniecObowiazku:
    """Zapisuje, od którego roku obowiązek podatku ustał (sprzedaż przedmiotu). Odmawia, gdy podatek spoza
    listy, rok poza zakresem, ustanie już zapisane albo za `od_roku` (lub później) jest wpis decyzji."""
    _wymagaj_kpir(cfg)
    if podatek not in PODATKI:
        raise NieprawidloweDaneError(
            f"Nieznany podatek {podatek!r}. Dozwolone: {', '.join(PODATKI)}.",
            kod="podatek_lokalny.nieznany_podatek",
        )
    if not _ROK_OD <= od_roku <= _ROK_DO:
        raise NieprawidloweDaneError(
            f"Rok ustania obowiązku musi być w zakresie {_ROK_OD} do {_ROK_DO}.",
            kod="podatek_lokalny.nieprawidlowy_rok",
        )
    przed = _koniec_podatku(conn, podatek)
    if przed is not None and not _ma_wpis_od(conn, podatek, przed.od_roku):
        raise NieprawidloweDaneError(
            f"Obowiązek: {PODATKI[podatek]} ma już zapisane ustanie od {przed.od_roku} r. "
            "Najpierw cofnij je, jeśli to pomyłka.",
            kod="podatek_lokalny.koniec_istnieje",
        )
    if _ma_wpis_od(conn, podatek, od_roku):
        raise NieprawidloweDaneError(
            f"Za {od_roku} r. albo później jest wpisana decyzja albo deklaracja tego podatku, więc obowiązek "
            "w tym roku trwa. Program nie przyjmuje ustania od roku, za który jest wpis.",
            kod="podatek_lokalny.wpis_od_roku_ustania",
        )
    with operacja(conn, kontekst), transakcja(conn):
        if przed is None:
            conn.execute(
                "INSERT INTO podatek_lokalny_koniec (podatek, od_roku) VALUES (?, ?)", (podatek, od_roku)
            )
        else:
            # Ustanie z późniejszym wpisem decyzji jest nieaktualne: nowy przedmiot wymaga nowego ustania.
            conn.execute("UPDATE podatek_lokalny_koniec SET od_roku = ? WHERE podatek = ?", (od_roku, podatek))
        dziennik.zapisz(
            conn,
            OPERACJA_KONIEC,
            ENCJA,
            dane_przed=None if przed is None else {"podatek": podatek, "od_roku": przed.od_roku},
            dane_po={"podatek": podatek, "od_roku": od_roku},
        )
    return KoniecObowiazku(podatek=podatek, od_roku=od_roku)


def cofnij_koniec(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    podatek: str,
    *,
    kontekst: Kontekst,
) -> KoniecObowiazku:
    """Cofa zapisane ustanie obowiązku (pomyłka albo obowiązek jednak trwa). Odmawia, gdy go nie ma."""
    _wymagaj_kpir(cfg)
    if podatek not in PODATKI:
        raise NieprawidloweDaneError(
            f"Nieznany podatek {podatek!r}. Dozwolone: {', '.join(PODATKI)}.",
            kod="podatek_lokalny.nieznany_podatek",
        )
    przed = _koniec_podatku(conn, podatek)
    if przed is None:
        raise NieprawidloweDaneError(
            f"Dla {PODATKI[podatek]} nie ma zapisanego ustania obowiązku.",
            kod="podatek_lokalny.brak_konca",
        )
    with operacja(conn, kontekst), transakcja(conn):
        conn.execute("DELETE FROM podatek_lokalny_koniec WHERE podatek = ?", (podatek,))
        dziennik.zapisz(
            conn,
            OPERACJA_COFNIJ_KONIEC,
            ENCJA,
            dane_przed={"podatek": podatek, "od_roku": przed.od_roku},
        )
    return przed


def braki(conn: sqlite3.Connection, dzisiaj: date) -> tuple[Brak, ...]:
    """Podatki, które w poprzednich latach miały wpis, a za bieżący rok go nie ma. Od roku ustania obowiązku
    braków nie ma, dopóki nie wpisano decyzji za rok ustania albo późniejszy."""
    wynik: list[Brak] = []
    for podatek in PODATKI:
        wiersze = conn.execute(
            "SELECT rok FROM podatek_lokalny_decyzja WHERE podatek = ?", (podatek,)
        ).fetchall()
        lata = [wiersz[0] for wiersz in wiersze]
        koniec = _koniec_podatku(conn, podatek)
        if (
            koniec is not None
            and dzisiaj.year >= koniec.od_roku
            and not any(rok >= koniec.od_roku for rok in lata)
        ):
            continue
        if dzisiaj.year not in lata and any(rok < dzisiaj.year for rok in lata):
            wynik.append(Brak(podatek=podatek, rok=dzisiaj.year))
    return tuple(wynik)


def zapisane_konce(conn: sqlite3.Connection) -> tuple[KoniecObowiazku, ...]:
    """Zapisane ustania obowiązku, po jednym na podatek. Okno, strona i `stan` pokazują je obok decyzji."""
    wiersze = conn.execute(
        "SELECT podatek, od_roku FROM podatek_lokalny_koniec ORDER BY podatek"
    ).fetchall()
    return tuple(KoniecObowiazku(podatek=podatek, od_roku=od_roku) for podatek, od_roku in wiersze)


def _ma_wpis_od(conn: sqlite3.Connection, podatek: str, od_roku: int) -> bool:
    """Czy jest decyzja albo deklaracja tego podatku za `od_roku` albo późniejszy rok."""
    return (
        conn.execute(
            "SELECT 1 FROM podatek_lokalny_decyzja WHERE podatek = ? AND rok >= ? LIMIT 1", (podatek, od_roku)
        ).fetchone()
        is not None
    )


def _koniec_podatku(conn: sqlite3.Connection, podatek: str) -> KoniecObowiazku | None:
    wiersz = conn.execute(
        "SELECT od_roku FROM podatek_lokalny_koniec WHERE podatek = ?", (podatek,)
    ).fetchone()
    return None if wiersz is None else KoniecObowiazku(podatek=podatek, od_roku=wiersz[0])


def _wymagaj_kpir(cfg: Konfiguracja) -> None:
    if prowadzi_ksiegi_handlowe(cfg):
        raise KsiegiError(
            "Podatki lokalne w tym programie są wpisywane dla JDG i spółki cywilnej (obie prowadzą "
            "KPiR). Spółka z o.o. ich jeszcze nie ma.",
            kod="podatek_lokalny.tylko_kpir",
        )


def _termin(napis: str, numer: int) -> date:
    for format_daty in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(napis, format_daty).date()
        except ValueError:
            continue
    raise NieprawidloweDaneError(
        f"Rata {numer}: termin {napis!r} nie jest datą. Wpisz RRRR-MM-DD albo DD.MM.RRRR.",
        kod="podatek_lokalny.nieprawidlowy_termin",
    )


def _decyzja_roku(conn: sqlite3.Connection, rok: int, podatek: str) -> Decyzja | None:
    wiersz = conn.execute(
        "SELECT id FROM podatek_lokalny_decyzja WHERE rok = ? AND podatek = ?",
        (rok, podatek),
    ).fetchone()
    return None if wiersz is None else _decyzja_po_id(conn, wiersz[0])


def _decyzja_po_id(conn: sqlite3.Connection, decyzja_id: int) -> Decyzja:
    rok, podatek, dokument = conn.execute(
        "SELECT rok, podatek, dokument FROM podatek_lokalny_decyzja WHERE id = ?",
        (decyzja_id,),
    ).fetchone()
    raty = tuple(
        Rata(termin=date.fromisoformat(termin), kwota=(Decimal(grosze) / 100).quantize(Decimal("0.01")))
        for termin, grosze in conn.execute(
            "SELECT termin, kwota_grosze FROM podatek_lokalny_rata "
            "WHERE decyzja_id = ? ORDER BY termin",
            (decyzja_id,),
        ).fetchall()
    )
    return Decyzja(id=decyzja_id, rok=rok, podatek=podatek, dokument=dokument, raty=raty)


def _slownik(decyzja: Decyzja) -> dict[str, object]:
    return {
        "rok": decyzja.rok,
        "podatek": decyzja.podatek,
        "dokument": decyzja.dokument,
        "raty": [{"termin": rata.termin.isoformat(), "kwota": str(rata.kwota)} for rata in decyzja.raty],
    }
