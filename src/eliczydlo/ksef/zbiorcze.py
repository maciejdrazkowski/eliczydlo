"""Identyfikatory zbiorcze KSeF dla faktur zakupu (art. 108g ust. 1 ustawy o VAT).

Sprzedawca generuje identyfikator zbiorczy dla kilku swoich faktur (`POST
/collective-identifiers`). Nabywca nie generuje go, tylko czyta z API: listę
identyfikatorów dla numeru KSeF daje `GET /collective-identifiers/ksef/{ksefNumber}`,
a członków identyfikatora `POST /collective-identifiers/invoices`. Zapisujemy członków,
bo tytuł przelewu wolno złożyć z identyfikatora tylko wtedy, gdy obejmuje dokładnie
te faktury, które płacimy.

Wołane z `ksef pull` po zapisie nowych faktur. Błąd API zostaje w wyniku i nie
przerywa pobierania faktur, które już są w bazie.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

import httpx

from eliczydlo.bledy import KsefError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksef import auth, ponawianie
from eliczydlo.ksef.auth import SesjaKSeF

_ROZMIAR_STRONY = 100
_IDENTYFIKATOROW_W_ZAPYTANIU = 10  # limit API na jedno zapytanie o członków
#: Odpowiedź 400 albo 404 dotyczy jednej faktury (KSeF nie zna jej numeru), a nie połączenia. Pętla
#: zapisuje ją w wyniku i idzie do następnej faktury. Każdy inny błąd API przerywa pętlę.
KOD_BLEDU_FAKTURY = "ksef.zbiorcze_faktura"
_KODY_BLEDU_FAKTURY = frozenset({400, 404})
#: Odpowiedzi odczytu identyfikatorów, które znaczą „zestaw nie ma jeszcze identyfikatora”, a nie błąd.
_BRAK_IDENTYFIKATORA = frozenset({404})
#: Faktura bez identyfikatora wraca do sprawdzania co dzień, dopóki jest świeża. Dostawca
#: może wygenerować identyfikator po wystawieniu, więc jednorazowe sprawdzenie by go minęło.
#: Starsze faktury nie wracają, żeby każde pobranie nie odpytywało całego archiwum.
_SWIEZE_FAKTURY_DNI = 90


@dataclass
class WynikZbiorczych:
    sprawdzone: int = 0
    z_identyfikatorem: int = 0
    #: Pierwszy błąd API przerywa pętlę: kolejne wywołania padłyby tak samo.
    bledy: list[str] = field(default_factory=list)


def do_sprawdzenia(conn: sqlite3.Connection, dzisiaj: date) -> list[str]:
    """Numery KSeF faktur zakupu do sprawdzenia dziś: jeszcze nie sprawdzone, albo bez
    identyfikatora, sprawdzone w innym dniu i wystawione w ostatnich 90 dniach."""
    dzis = dzisiaj.isoformat()
    swieze_od = (dzisiaj - timedelta(days=_SWIEZE_FAKTURY_DNI)).isoformat()
    wiersze = conn.execute(
        """
        SELECT f.nr_ksef
          FROM faktura_zakupu AS f
         WHERE f.zrodlo = 'ksef'
           AND (f.zbiorcze_sprawdzono IS NULL
            OR (f.zbiorcze_sprawdzono < ?
                AND f.data_wystawienia >= ?
                AND NOT EXISTS (
                    SELECT 1 FROM ksef_identyfikator_zbiorczy AS z
                     WHERE z.nr_ksef = f.nr_ksef)))
         ORDER BY f.data_wystawienia, f.nr_ksef
        """,
        (dzis, swieze_od),
    ).fetchall()
    return [w[0] for w in wiersze]


def _identyfikatory_faktury(
    http: httpx.Client,
    base_url: str,
    sesja: SesjaKSeF,
    nr_ksef: str,
    conn: sqlite3.Connection,
    *,
    pusty_dla: frozenset[int] = frozenset(),
) -> list[str]:
    """Identyfikatory zbiorcze faktury. Statusy z `pusty_dla` znaczą brak identyfikatorów zamiast błędu."""
    wynik: list[str] = []
    kursor: str | None = None
    while True:
        naglowki = dict(sesja.naglowek_autoryzacji)
        if kursor is not None:
            naglowki["x-continuation-token"] = kursor
        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.get(
                f"{base_url}/collective-identifiers/ksef/{nr_ksef}",
                headers=naglowki,
                params={"pageSize": _ROZMIAR_STRONY},
            ),
            metoda="GET",
            sciezka="/collective-identifiers/ksef/{ksefNumber}",
            wyjatek=_blad_zbiorczych,
            conn=conn,
        )
        if r.status_code in pusty_dla:
            return wynik
        if r.status_code >= 400:
            raise KsefError(
                f"GET /collective-identifiers/ksef/{nr_ksef} nieudane ({r.status_code}): {r.text}",
                kod=_kod_bledu(r.status_code),
            )
        dane = r.json()
        wynik.extend(i["collectiveIdentifierNumber"] for i in dane.get("collectiveIdentifiers", []))
        kursor = dane.get("continuationToken")
        if not kursor:
            return wynik


def _czlonkowie(
    http: httpx.Client, base_url: str, sesja: SesjaKSeF, identyfikatory: list[str], conn: sqlite3.Connection
) -> list[tuple[str, str]]:
    """Pary `(identyfikator, nr_ksef)` dla podanych identyfikatorów, ze stronicowaniem."""
    pary: list[tuple[str, str]] = []
    for start in range(0, len(identyfikatory), _IDENTYFIKATOROW_W_ZAPYTANIU):
        paczka = identyfikatory[start : start + _IDENTYFIKATOROW_W_ZAPYTANIU]
        kursor: str | None = None
        while True:
            naglowki = dict(sesja.naglowek_autoryzacji)
            if kursor is not None:
                naglowki["x-continuation-token"] = kursor
            r = ponawianie.wywolaj_z_ponowieniem(
                lambda: http.post(
                    f"{base_url}/collective-identifiers/invoices",
                    json={"collectiveIdentifierNumbers": paczka},
                    headers=naglowki,
                    params={"pageSize": _ROZMIAR_STRONY},
                ),
                metoda="POST",
                sciezka="/collective-identifiers/invoices",
                wyjatek=_blad_zbiorczych,
                conn=conn,
            )
            if r.status_code >= 400:
                raise KsefError(
                    f"POST /collective-identifiers/invoices nieudane ({r.status_code}): {r.text}",
                    kod=_kod_bledu(r.status_code),
                )
            dane = r.json()
            for faktura in dane.get("invoices", []):
                pary.append((faktura["collectiveIdentifierNumber"], faktura["ksefNumber"]))
            kursor = dane.get("continuationToken")
            if not kursor:
                break
    return pary


def _blad_zbiorczych(_odpowiedz: httpx.Response, komunikat: str) -> KsefError:
    return KsefError(komunikat, kod="ksef.zbiorcze")


def _kod_bledu(status: int) -> str:
    return KOD_BLEDU_FAKTURY if status in _KODY_BLEDU_FAKTURY else "ksef.zbiorcze"


def uzupelnij(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    http: httpx.Client,
    base_url: str,
    sesja: SesjaKSeF,
    srodowisko: str,
    dzisiaj: date,
) -> tuple[SesjaKSeF, WynikZbiorczych]:
    """Sprawdza identyfikatory zbiorcze dla faktur zakupu z `do_sprawdzenia` i zapisuje
    członków każdego znalezionego identyfikatora. Zwraca odświeżoną sesję (token mógł
    wygasnąć w trakcie) i wynik."""
    wynik = WynikZbiorczych()
    czlonkowie_znanych: set[str] = set()
    for nr_ksef in do_sprawdzenia(conn, dzisiaj):
        try:
            sesja = auth.zapewnij_swiezy_token(cfg, sesja, srodowisko=srodowisko, client=http, conn=conn)
            identyfikatory = _identyfikatory_faktury(http, base_url, sesja, nr_ksef, conn)
            do_pobrania = [i for i in dict.fromkeys(identyfikatory) if i not in czlonkowie_znanych]
            pary = _czlonkowie(http, base_url, sesja, do_pobrania, conn) if do_pobrania else []
        except (KsefError, httpx.HTTPError) as blad:
            wynik.bledy.append(f"{nr_ksef}: {blad}")
            if isinstance(blad, KsefError) and blad.kod == KOD_BLEDU_FAKTURY:
                # KSeF nie zna tej faktury: to jej stan, a nie połączenie. Oznaczona jako sprawdzona, więc
                # nie blokuje kolejnych faktur i wraca dopiero w następnym dniu.
                with transakcja(conn):
                    conn.execute(
                        "UPDATE faktura_zakupu SET zbiorcze_sprawdzono = ? WHERE nr_ksef = ?",
                        (dzisiaj.isoformat(), nr_ksef),
                    )
                continue
            break
        czlonkowie_znanych.update(do_pobrania)
        with transakcja(conn):
            for identyfikator, czlonek in pary:
                conn.execute(
                    "INSERT OR IGNORE INTO ksef_identyfikator_zbiorczy (identyfikator, nr_ksef) VALUES (?, ?)",
                    (identyfikator, czlonek),
                )
            conn.execute(
                "UPDATE faktura_zakupu SET zbiorcze_sprawdzono = ? WHERE nr_ksef = ?",
                (dzisiaj.isoformat(), nr_ksef),
            )
        wynik.sprawdzone += 1
        if identyfikatory:
            wynik.z_identyfikatorem += 1
    return sesja, wynik


#: Najwięcej faktur w jednym identyfikatorze: domyślny limit KSeF (`limity.md`), zob. `invoices`
#: w `GenerateCollectiveIdentifierRequest`.
_MAKS_FAKTUR_W_IDENTYFIKATORZE = 500
_MIN_FAKTUR_W_IDENTYFIKATORZE = 2  # API odrzuca żądanie z jedną fakturą (`minItems: 2`)
_TIMEOUT_GENEROWANIA_S = 30.0


@dataclass(frozen=True)
class WygenerowanyIdentyfikator:
    identyfikator: str
    #: Numery KSeF faktur wchodzących w skład identyfikatora, w kolejności podanej przez wołającego.
    nr_ksef: tuple[str, ...]


def _numery_ksef_zestawu(conn: sqlite3.Connection, faktury_zakupu_ids: Sequence[int]) -> tuple[str, ...]:
    """Numery KSeF faktur zakupu, jeśli to zestaw, który KSeF przyjmie: co najmniej dwie różne
    faktury z KSeF, wszystkie od jednego sprzedawcy. Każda odmowa pada tu, przed wywołaniem API."""
    ids = list(dict.fromkeys(faktury_zakupu_ids))
    if len(ids) < _MIN_FAKTUR_W_IDENTYFIKATORZE:
        raise NieprawidloweDaneError(
            "Identyfikator zbiorczy dotyczy co najmniej dwóch faktur.", kod="ksef.zbiorcze_za_malo_faktur"
        )
    if len(ids) > _MAKS_FAKTUR_W_IDENTYFIKATORZE:
        raise NieprawidloweDaneError(
            f"Identyfikator zbiorczy obejmuje najwyżej {_MAKS_FAKTUR_W_IDENTYFIKATORZE} faktur.",
            kod="ksef.zbiorcze_za_duzo_faktur",
        )
    znaki = ", ".join("?" for _ in ids)
    wiersze = conn.execute(
        f"SELECT id, nr_ksef, sprzedawca_nip, zrodlo FROM faktura_zakupu WHERE id IN ({znaki})", ids
    ).fetchall()
    po_id = {int(w[0]): (w[1], w[2], w[3]) for w in wiersze}
    brakujace = [str(i) for i in ids if i not in po_id]
    if brakujace:
        raise NieprawidloweDaneError(
            f"Faktur zakupu o id {', '.join(brakujace)} nie ma w bazie.", kod="ksef.zbiorcze_brak_faktury"
        )
    spoza_ksef = [str(i) for i in ids if po_id[i][2] != "ksef"]
    if spoza_ksef:
        raise NieprawidloweDaneError(
            f"Faktury zakupu o id {', '.join(spoza_ksef)} są spoza KSeF, nie mają numeru KSeF i nie wejdą do identyfikatora.",
            kod="ksef.zbiorcze_spoza_ksef",
        )
    if len({po_id[i][1] for i in ids}) != 1:
        raise NieprawidloweDaneError(
            "Identyfikator zbiorczy wystawia jeden sprzedawca. Faktury od różnych dostawców "
            "wymagają osobnych identyfikatorów.",
            kod="ksef.zbiorcze_rozni_dostawcy",
        )
    return tuple(po_id[i][0] for i in ids)


def _istniejacy_identyfikator(conn: sqlite3.Connection, numery: tuple[str, ...]) -> str | None:
    """Identyfikator, który już obejmuje dokładnie te faktury. Drugi taki byłby zbędnym wysłaniem."""
    znaki = ", ".join("?" for _ in numery)
    kandydaci = conn.execute(
        f"""
        SELECT identyfikator FROM ksef_identyfikator_zbiorczy
         WHERE nr_ksef IN ({znaki})
         GROUP BY identyfikator
        HAVING COUNT(DISTINCT nr_ksef) = ?
        """,
        [*numery, len(numery)],
    ).fetchall()
    for (identyfikator,) in kandydaci:
        czlonkowie = {
            w[0]
            for w in conn.execute(
                "SELECT nr_ksef FROM ksef_identyfikator_zbiorczy WHERE identyfikator = ?", (identyfikator,)
            ).fetchall()
        }
        if czlonkowie == set(numery):
            return str(identyfikator)
    return None


def _istniejacy_w_ksef(
    http: httpx.Client,
    base_url: str,
    sesja: SesjaKSeF,
    numery: tuple[str, ...],
    conn: sqlite3.Connection,
) -> str | None:
    """Identyfikator, który KSeF już zna i który obejmuje dokładnie te faktury.

    Taki zostaje po biegu, który wysłał POST i przerwał się przed zapisem: drugi POST dałby drugi identyfikator
    dla tych samych faktur. Odczyty idą przez te same funkcje co `uzupelnij`, a błąd transportu wraca jako `KsefError`."""
    try:
        for kandydat in _identyfikatory_faktury(
            http, base_url, sesja, numery[0], conn, pusty_dla=_BRAK_IDENTYFIKATORA
        ):
            pary = _czlonkowie(http, base_url, sesja, [kandydat], conn)
            if {nr for identyfikator, nr in pary if identyfikator == kandydat} == set(numery):
                return kandydat
    except (KsefError, httpx.HTTPError, ValueError) as blad:
        # ValueError to odpowiedź 200 bez JSON: nie wiadomo, czy zestaw ma identyfikator, więc drugi POST odpada.
        raise KsefError(
            "Nie udało się sprawdzić w KSeF, czy ten zestaw faktur ma już identyfikator zbiorczy, "
            f"więc nic nie wysłano ({blad}). Spróbuj ponownie za chwilę.",
            kod="ksef.zbiorcze_sprawdzenie",
        ) from blad
    return None


def _wyslij_zestaw(
    http: httpx.Client,
    base_url: str,
    sesja: SesjaKSeF,
    numery: tuple[str, ...],
    conn: sqlite3.Connection,
) -> str:
    """`POST /collective-identifiers` dla zestawu. Zwraca identyfikator przydzielony przez KSeF."""
    r = ponawianie.wywolaj_z_ponowieniem(
        lambda: http.post(
            f"{base_url}/collective-identifiers",
            json={"invoices": [{"ksefNumber": nr} for nr in numery]},
            headers=dict(sesja.naglowek_autoryzacji),
        ),
        metoda="POST",
        sciezka="/collective-identifiers",
        wyjatek=_blad_zbiorczych,
        conn=conn,
    )
    if r.status_code >= 400:
        raise KsefError(
            f"POST /collective-identifiers nieudane ({r.status_code}): {r.text}", kod="ksef.zbiorcze"
        )
    identyfikator = r.json().get("collectiveIdentifierNumber")
    if not isinstance(identyfikator, str) or len(identyfikator) != 35:
        raise KsefError(
            "KSeF nie zwrócił identyfikatora zbiorczego o długości 35 znaków; nic nie zapisano.",
            kod="ksef.zbiorcze",
        )
    return identyfikator


def generuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktury_zakupu_ids: Sequence[int],
    srodowisko: str | None = None,
    http: httpx.Client | None = None,
) -> WygenerowanyIdentyfikator:
    """Generuje identyfikator zbiorczy KSeF dla faktur zakupu jednego sprzedawcy (`POST
    /collective-identifiers`) i zapisuje go wraz z członkami.

    Wysyłka jest nieodwracalna, więc zestaw sprawdza się przed uwierzytelnieniem i wywołaniem. Przed POST-em
    pyta KSeF, czy nie ma już identyfikatora na ten zestaw (przerwany bieg), i wtedy go przejmuje.
    Odmowa API nie zostawia wiersza w bazie. Żądanie idzie przez `ponawianie` jak każde wywołanie
    KSeF, ale bez ponowień: POST tworzy identyfikator, więc 429 zwraca się jako wynik, a nie
    powtarza na ślepo."""
    numery = _numery_ksef_zestawu(conn, faktury_zakupu_ids)
    istniejacy = _istniejacy_identyfikator(conn, numery)
    if istniejacy is not None:
        raise NieprawidloweDaneError(
            f"Identyfikator zbiorczy {istniejacy} już obejmuje dokładnie te faktury.",
            kod="ksef.zbiorcze_istnieje",
        )
    srodowisko = srodowisko or cfg.ksef_srodowisko_domyslne
    base_url = cfg.ksef_base_url(srodowisko)

    wlasny_klient = http is None
    klient = http or httpx.Client(timeout=_TIMEOUT_GENEROWANIA_S)
    try:
        sesja = auth.uwierzytelnij(cfg, srodowisko=srodowisko, client=klient, conn=conn)
        identyfikator = _istniejacy_w_ksef(klient, base_url, sesja, numery, conn)
        if identyfikator is None:
            identyfikator = _wyslij_zestaw(klient, base_url, sesja, numery, conn)
    finally:
        if wlasny_klient:
            klient.close()

    with transakcja(conn):
        conn.executemany(
            "INSERT OR IGNORE INTO ksef_identyfikator_zbiorczy (identyfikator, nr_ksef) VALUES (?, ?)",
            [(identyfikator, nr) for nr in numery],
        )
        dziennik.zapisz(
            conn,
            operacja="ksef_identyfikator_zbiorczy_wygenerowany",
            encja="ksef_identyfikator_zbiorczy",
            dane_po={"identyfikator": identyfikator, "srodowisko": srodowisko, "faktury": list(numery)},
        )
    return WygenerowanyIdentyfikator(identyfikator=identyfikator, nr_ksef=numery)
