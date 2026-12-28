"""Ewidencja strat z lat ubiegłych — warstwa usług (art. 9 ust. 3 PIT).

Okno, strona i wiersz poleceń wołają te same funkcje (`klienci.polecenia`).
Kwoty wpisane przez człowieka parsuje się tutaj, po tej stronie granicy,
więc każdy klient odmawia tym samym komunikatem.

Każdy zapis idzie w jednej transakcji z wpisem w dzienniku zdarzeń. Każdą
zmianę sprawdza się CAŁYM zestawem odliczeń tej straty (`podatki.straty`)
przed zatwierdzeniem; odmowa cofa zapis, więc w bazie nie zostaje odliczenie
łamiące art. 9 ust. 3.

Wszystkie funkcje stoją pod bramą `uslugi.kpir.wymagaj_kpir`: strata z art. 9
to strata ze źródła pozarolniczej działalności, czyli podmiotu prowadzącego
KPiR (reguła 6 AGENTS.md: rozgałęzienie po formie prawnej jest w jednym miejscu)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import BladProgramuError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import straty
from eliczydlo.podatki.straty import Odliczenie, StanStraty
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "WierszOdliczenia",
    "WierszStraty",
    "dodaj_strate",
    "lista_strat",
    "maks_dla_roku",
    "opis_limitow",
    "wiersze_roku",
    "wskazowka_strat",
    "odlicz",
    "usun_odliczenie",
    "usun_strate",
    "wylicz_z_ksiag",
]

_KOD = "podatki.strata_wpis"
_GROSZ = Decimal("0.01")
_ZERO = Decimal("0")


def _kwota(tekst: str | None, nazwa_pola: str, *, dodatnia: bool) -> Decimal:
    """Kwota z tekstu w złotych i groszach. Brak tekstu to odmowa z nazwą
    pola: program nie wpisuje zera za użytkownika ani nie wylicza brakującej
    kwoty. Zero dopuszczalne tylko, gdy `dodatnia` jest fałszem."""
    if tekst is None or not tekst.strip():
        raise NieprawidloweDaneError(
            f"Brak kwoty „{nazwa_pola}”. Wpisz ją w złotych i groszach; gdy nie ma, wpisz 0.", kod=_KOD
        )
    try:
        kwota = parsuj_kwote(tekst)
    except NieprawidloweDaneError as blad:
        raise NieprawidloweDaneError(f"„{nazwa_pola}”: {blad}", kod=_KOD) from blad
    if not kwota.is_finite() or kwota != kwota.quantize(_GROSZ):
        raise NieprawidloweDaneError(
            f"„{nazwa_pola}”: podaj kwotę w złotych i groszach, np. „1234,56”.", kod=_KOD
        )
    if dodatnia and kwota <= _ZERO:
        raise NieprawidloweDaneError(f"„{nazwa_pola}” musi być większa od zera.", kod=_KOD)
    if not dodatnia and kwota < _ZERO:
        raise NieprawidloweDaneError(f"„{nazwa_pola}” nie może być ujemne.", kod=_KOD)
    return kwota


def _rok(rok: int, nazwa_pola: str) -> int:
    if rok < 2000:
        raise NieprawidloweDaneError(f"„{nazwa_pola}”: rok {rok} jest przed 2000.", kod=_KOD)
    return rok


def _tak_nie(tekst: str | None, nazwa_pola: str) -> bool:
    """Odpowiedź „tak” albo „nie”. Brak albo inna odpowiedź to odmowa: program nie zgaduje."""
    odpowiedz = (tekst or "").strip().lower()
    if odpowiedz == "tak":
        return True
    if odpowiedz == "nie":
        return False
    raise NieprawidloweDaneError(
        f"„{nazwa_pola}”: wpisz „tak” albo „nie”. Program nie zgaduje tej odpowiedzi.", kod=_KOD
    )


def dodaj_strate(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok_powstania: int,
    kwota_tekst: str | None,
    odliczono_przed_tekst: str | None,
    jednorazowe_przed_programem_tekst: str | None,
    uwagi: str | None = None,
) -> int:
    """Wpisuje stratę przepisaną z zeznania za `rok_powstania`. `odliczono_
    przed_tekst` to kwota odliczona w zeznaniach sprzed roku, od którego
    program zna przepisy; brak tej kwoty to odmowa, nie zero."""
    uslugi_kpir.wymagaj_kpir(cfg)
    rok = _rok(rok_powstania, "rok powstania")
    if rok >= date.today().year:
        raise NieprawidloweDaneError(
            f"„rok powstania”: stratę przepisuje się z zeznania za rok zakończony, a {rok} nie jest zakończony.",
            kod=_KOD,
        )
    kwota = _kwota(kwota_tekst, "strata", dodatnia=True)
    odliczono = _kwota(odliczono_przed_tekst, "odliczono przed programem", dodatnia=False)
    if odliczono > kwota:
        raise NieprawidloweDaneError(
            f"Odliczono przed programem {odliczono} zł, a strata to {kwota} zł: odliczenie nie może "
            "być większe od straty.", kod=_KOD,
        )
    jednorazowe = _tak_nie(jednorazowe_przed_programem_tekst, "użyto odliczenia jednorazowego przed programem")
    uwagi_oczyszczone = (uwagi or "").strip() or None
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = straty.wstaw_strate(
            conn,
            rok_powstania=rok,
            kwota=kwota,
            pochodzenie="reczne",
            odliczono_przed_programem=odliczono,
            jednorazowe_przed_programem=jednorazowe,
            uwagi=uwagi_oczyszczone,
        )
        dziennik.zapisz(
            conn,
            operacja="strata_z_lat_dodana",
            encja="strata_z_lat",
            encja_id=id_nowy,
            dane_po={
                "rok_powstania": rok,
                "kwota": f"{kwota:.2f}",
                "pochodzenie": "reczne",
                "odliczono_przed_programem": f"{odliczono:.2f}",
                "jednorazowe_przed_programem": jednorazowe,
                "uwagi": uwagi_oczyszczone,
            },
        )
    return id_nowy


def wylicz_z_ksiag(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok_powstania: int,
    odliczono_przed_tekst: str | None,
    jednorazowe_przed_programem_tekst: str | None,
) -> int:
    """Wpisuje stratę wyliczoną z ZAMKNIĘTYCH ksiąg roku (dochód ujemny).
    Rok z dochodem dodatnim albo z niezamkniętymi miesiącami to odmowa
    (`straty.strata_z_ksiag`); kwota nie idzie z pola formularza."""
    uslugi_kpir.wymagaj_kpir(cfg)
    rok = _rok(rok_powstania, "rok powstania")
    odliczono = _kwota(odliczono_przed_tekst, "odliczono przed programem", dodatnia=False)
    jednorazowe = _tak_nie(jednorazowe_przed_programem_tekst, "użyto odliczenia jednorazowego przed programem")
    with operacja(conn, kontekst), transakcja(conn):
        kwota = straty.strata_z_ksiag(conn, rok)
        if odliczono > kwota:
            raise NieprawidloweDaneError(
                f"Odliczono przed programem {odliczono} zł, a strata z ksiąg to {kwota} zł.", kod=_KOD,
            )
        id_nowy = straty.wstaw_strate(
            conn,
            rok_powstania=rok,
            kwota=kwota,
            pochodzenie="ksiegi",
            odliczono_przed_programem=odliczono,
            jednorazowe_przed_programem=jednorazowe,
            uwagi=None,
        )
        dziennik.zapisz(
            conn,
            operacja="strata_z_lat_wyliczona",
            encja="strata_z_lat",
            encja_id=id_nowy,
            dane_po={
                "rok_powstania": rok,
                "kwota": f"{kwota:.2f}",
                "pochodzenie": "ksiegi",
                "odliczono_przed_programem": f"{odliczono:.2f}",
                "jednorazowe_przed_programem": jednorazowe,
            },
        )
    return id_nowy


def odlicz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    strata_id: int,
    rok: int,
    kwota_tekst: str | None,
    jednorazowe: bool,
) -> int:
    """Odlicza część straty od dochodu roku `rok` (art. 9 ust. 3). Odmawia
    z przepisem i kwotą dopuszczalną, gdy łamie limit 50%, limit 5 000 000 zł,
    okres 5 lat, sumę straty oraz (za rok kompletny) dochód roku. Wynik zapisu sprawdza się
    ponownie przez `podatki.straty.odliczone_w_roku` w tej samej transakcji, gdy rok jest
    kompletny; za rok otwarty limit dochodu sprawdza dopiero zeznanie."""
    uslugi_kpir.wymagaj_kpir(cfg)
    rok_i = _rok(rok, "rok odliczenia")
    kwota = _kwota(kwota_tekst, "kwota odliczenia", dodatnia=True)
    with operacja(conn, kontekst), transakcja(conn):
        strata = straty.wczytaj_strate(conn, strata_id)
        if strata is None:
            raise NieprawidloweDaneError(f"Nie ma straty o numerze {strata_id}.", kod=_KOD)
        istniejace = straty.odliczenia_straty(conn, strata_id)
        if any(o.rok == rok_i for o in istniejace):
            raise NieprawidloweDaneError(
                f"Strata z {strata.rok_powstania} ma już odliczenie za {rok_i}. Usuń je, zanim wpiszesz nowe.",
                kod=_KOD,
            )
        id_nowy = straty.wstaw_odliczenie(
            conn, strata_id=strata_id, rok=rok_i, kwota=kwota, jednorazowe=jednorazowe
        )
        nowe = Odliczenie(id=id_nowy, strata_id=strata_id, rok=rok_i, kwota=kwota, jednorazowe=jednorazowe)
        straty.sprawdz_odliczenia(strata, [*istniejace, nowe])
        # Dochód roku da się ustalić tylko za rok kompletny. Za rok otwarty zapis idzie po
        # kontroli art. 9 ust. 3 wyżej; zeznanie roczne sprawdzi sumę, a zaliczki miesięczne
        # liczą odliczenie narastająco i ograniczają je do dochodu narastająco.
        if kpir_zamkniecie_roku.rok_kompletny(conn, rok_i):
            straty.odliczone_w_roku(conn, rok_i)
        dziennik.zapisz(
            conn,
            operacja="strata_odliczenie_dodane",
            encja="strata_odliczenie",
            encja_id=id_nowy,
            dane_po={
                "strata_id": strata_id,
                "rok": rok_i,
                "kwota": f"{kwota:.2f}",
                "jednorazowe": jednorazowe,
            },
        )
    return id_nowy


def usun_odliczenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    odliczenie_id: int,
) -> None:
    """Usuwa błędnie wpisane odliczenie. Treść zostaje w dzienniku (`dane_przed`)."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        usuniete = straty.usun_odliczenie(conn, odliczenie_id)
        dziennik.zapisz(
            conn,
            operacja="strata_odliczenie_usuniete",
            encja="strata_odliczenie",
            encja_id=odliczenie_id,
            dane_przed={
                "strata_id": usuniete.strata_id,
                "rok": usuniete.rok,
                "kwota": f"{usuniete.kwota:.2f}",
                "jednorazowe": usuniete.jednorazowe,
            },
        )


def usun_strate(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    strata_id: int,
) -> None:
    """Usuwa stratę bez odliczeń. Strata z odliczeniami najpierw traci je
    (`podatki.straty.usun_strate` odmawia). Treść zostaje w dzienniku."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        usunieta = straty.usun_strate(conn, strata_id)
        dziennik.zapisz(
            conn,
            operacja="strata_z_lat_usunieta",
            encja="strata_z_lat",
            encja_id=strata_id,
            dane_przed={
                "rok_powstania": usunieta.rok_powstania,
                "kwota": f"{usunieta.kwota:.2f}",
                "pochodzenie": usunieta.pochodzenie,
                "odliczono_przed_programem": f"{usunieta.odliczono_przed_programem:.2f}",
                "jednorazowe_przed_programem": usunieta.jednorazowe_przed_programem,
                "uwagi": usunieta.uwagi,
            },
        )


def lista_strat(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[StanStraty, ...]:
    """Odczyt ewidencji: straty z odliczeniami i pozostałą kwotą. Bez koperty,
    bo czytanie niczego nie zmienia."""
    uslugi_kpir.wymagaj_kpir(cfg)
    return straty.wczytaj_straty(conn)


def maks_dla_roku(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    strata_id: int,
    rok: int,
    jednorazowe: bool,
) -> Decimal:
    """Najwyższa kwota odliczenia tej straty za `rok` (okno i strona pokazują ją
    przy wyborze). Zero, gdy nic nie wolno. Dochód roku bez kompletnych ksiąg
    to odmowa, nie zero. Dochód pomniejsza się o odliczenia innych strat za ten
    rok, tak jak przy zapisie w `odlicz`."""
    uslugi_kpir.wymagaj_kpir(cfg)
    strata = straty.wczytaj_strate(conn, strata_id)
    if strata is None:
        raise NieprawidloweDaneError(f"Nie ma straty o numerze {strata_id}.", kod=_KOD)
    istniejace = [o for o in straty.odliczenia_straty(conn, strata_id) if o.rok != rok]
    return straty.maks_odliczenie(
        strata,
        istniejace,
        rok,
        jednorazowe=jednorazowe,
        dochod_roku=straty.dochod_po_innych_stratach(conn, rok, strata_id),
    )


@dataclass(frozen=True)
class WierszOdliczenia:
    id: int
    tekst: str


@dataclass(frozen=True)
class WierszStraty:
    """Strata gotowa do pokazania w oknie i na stronie. Kwoty są napisami, bo
    tak oddaje je cała warstwa prezentacji. Tam, gdzie program nie poda
    najwyższej kwoty odliczenia, stoi w tym polu powód odmowy, nie zero."""

    id: int
    rok_powstania: int
    kwota: str
    skad: str
    odliczono_przed: str
    pozostalo: str
    maks_udzial: str
    maks_jednorazowo: str
    odliczenia: tuple[WierszOdliczenia, ...]


@dataclass(frozen=True)
class OpisLimitow:
    """Limity straty za rok jako napisy do pokazania. Liczby przychodzą z rejestru
    reguł, nie z tekstu ekranu."""

    udzial: str
    jednorazowo: str
    lata: str


def opis_limitow(rok: int) -> OpisLimitow:
    """Limity obowiązujące za `rok`. Brak reguły na ten rok to odmowa (`podatki.brak_reguly`)."""
    udzial, limit, lata = straty.reguly(rok)
    return OpisLimitow(
        udzial=f"{(udzial * 100).normalize():f}%",
        jednorazowo=f"{limit:,} zł".replace(",", " "),
        lata=str(lata),
    )


def wskazowka_strat(rok: int) -> str:
    """Zdanie o limitach nad tabelą strat za `rok`. Gdy reguł na rok nie ma,
    zdanie mówi to wprost, zamiast podawać limit z innego roku."""
    try:
        opis = opis_limitow(rok)
    except BladProgramuError as blad:
        return f"Limitów straty za {rok} program nie zna: {blad}"
    return (
        f"Strata obniża dochód tego źródła w kolejnych {opis.lata} latach: w każdym roku "
        f"najwyżej {opis.udzial} straty, a jednorazowo do {opis.jednorazowo}, raz dla tej straty "
        "w dowolnym roku okresu."
    )


def _maks_tekst(cfg: Konfiguracja, conn: sqlite3.Connection, strata_id: int, rok: int, *, jednorazowe: bool) -> str:
    try:
        kwota = maks_dla_roku(cfg, conn, strata_id=strata_id, rok=rok, jednorazowe=jednorazowe)
    except BladProgramuError as blad:
        return f"nie da się ustalić: {blad}"
    return formatuj_kwote(kwota)


def wiersze_roku(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> tuple[WierszStraty, ...]:
    """Ewidencja dla ekranu rocznego: każda strata z odliczeniami i najwyższymi
    kwotami za `rok` (do 50% i jednorazowo). Odczyt, bez koperty."""
    wiersze: list[WierszStraty] = []
    for stan in lista_strat(cfg, conn):
        s = stan.strata
        wiersze.append(
            WierszStraty(
                id=s.id,
                rok_powstania=s.rok_powstania,
                kwota=formatuj_kwote(s.kwota),
                skad="z ksiąg" if s.pochodzenie == "ksiegi" else "przepisana ręcznie",
                odliczono_przed=formatuj_kwote(s.odliczono_przed_programem),
                pozostalo=formatuj_kwote(stan.pozostalo),
                maks_udzial=_maks_tekst(cfg, conn, s.id, rok, jednorazowe=False),
                maks_jednorazowo=_maks_tekst(cfg, conn, s.id, rok, jednorazowe=True),
                odliczenia=tuple(
                    WierszOdliczenia(
                        id=o.id,
                        tekst=f"za {o.rok}: {formatuj_kwote(o.kwota)} "
                        + ("(jednorazowo, pkt 2)" if o.jednorazowe else "(do udziału, pkt 1)"),
                    )
                    for o in stan.odliczenia
                ),
            )
        )
    return tuple(wiersze)
