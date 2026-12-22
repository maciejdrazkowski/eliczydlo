"""Informacje od płatników i zestawienie PIT-37 — warstwa usług.

Wiersz poleceń (`pit37 ...`) i przyszłe okno wołają te same funkcje.
Napisy wpisane przez człowieka parsuje się tutaj, po tej stronie
granicy, więc każdy klient odmawia tym samym komunikatem.

Wszystkie funkcje stoją pod bramą `uslugi.kpir.wymagaj_kpir` (reguła 8
testu architektury): informacje od płatników opisują dochody OSOBY
FIZYCZNEJ, a spółka z o.o. takiego dochodu nie ma. Brama nie mówi nic
o tym, że dochód z KPiR miałby trafić do PIT-37 — nie trafia
(`podatki.pit37`, docstring modułu)."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import pit37
from eliczydlo.podatki.pit37 import InformacjaPit, ZestawieniePit37
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "InformacjaPit",
    "NieprawidloweDaneError",
    "ZestawieniePit37",
    "lista_informacji",
    "usun_informacje",
    "zapisz_informacje",
    "zestawienie",
]


def _kwota_pola(tekst: str | None, nazwa_pola: str) -> Decimal:
    """Kwota z dokumentu płatnika. Brak napisu to odmowa z nazwą pola —
    nigdy zero ani wartość wyliczona przez program."""
    if tekst is None or not tekst.strip():
        raise NieprawidloweDaneError(
            f"Brak kwoty „{nazwa_pola}”. Przepisz ją z informacji od płatnika; "
            "gdy dokument wykazuje zero, wpisz 0.", kod="podatki.pit37_informacja"
        )
    try:
        kwota = parsuj_kwote(tekst)
    except NieprawidloweDaneError as blad:
        raise NieprawidloweDaneError(f"„{nazwa_pola}”: {blad}", kod="podatki.pit37_informacja") from blad
    if not kwota.is_finite() or kwota != kwota.quantize(Decimal("0.01")):
        raise NieprawidloweDaneError(
            f"„{nazwa_pola}”: podaj kwotę w złotych i groszach, np. „1234,56”.", kod="podatki.pit37_informacja"
        )
    return kwota


def zapisz_informacje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    rodzaj_informacji: str,
    platnik_nazwa: str,
    platnik_nip: str,
    zrodlo: str,
    przychod_tekst: str | None,
    koszty_tekst: str | None,
    dochod_tekst: str | None,
    zaliczka_tekst: str | None,
    skladki_tekst: str | None,
    uwagi: str | None = None,
    dzisiaj: date | None = None,
    osobna_za_inny_okres: bool = False,
) -> int:
    """Zapisuje informację od płatnika i zwraca jej `id`; wpis w
    dzienniku zdarzeń powstaje w tej samej transakcji. `dzisiaj` wyznacza
    ostatni dopuszczalny rok podatkowy (domyślnie dzisiejsza data)."""
    uslugi_kpir.wymagaj_kpir(cfg)
    dzisiaj = dzisiaj or date.today()
    przychod = _kwota_pola(przychod_tekst, "przychód")
    koszty = _kwota_pola(koszty_tekst, "koszty uzyskania")
    dochod = _kwota_pola(dochod_tekst, "dochód")
    zaliczka = _kwota_pola(zaliczka_tekst, "zaliczka")
    skladki = _kwota_pola(skladki_tekst, "składki społeczne")
    uwagi_oczyszczone = (uwagi or "").strip() or None
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = pit37.zapisz(
            conn,
            rok=rok,
            rodzaj_informacji=rodzaj_informacji,
            platnik_nazwa=platnik_nazwa,
            platnik_nip=platnik_nip,
            zrodlo=zrodlo,
            przychod=przychod,
            koszty_uzyskania=koszty,
            dochod=dochod,
            zaliczka=zaliczka,
            skladki_spoleczne=skladki,
            dzisiaj=dzisiaj,
            uwagi=uwagi_oczyszczone,
            osobna_za_inny_okres=osobna_za_inny_okres,
        )
        dziennik.zapisz(
            conn,
            operacja="informacja_pit_zapisana",
            encja="informacja_pit",
            encja_id=id_nowy,
            dane_po={
                "rok": rok,
                "rodzaj_informacji": rodzaj_informacji,
                "platnik_nazwa": platnik_nazwa.strip(),
                "platnik_nip": pit37.normalizuj_nip(platnik_nip),
                "zrodlo": zrodlo,
                "przychod": f"{przychod:.2f}",
                "koszty_uzyskania": f"{koszty:.2f}",
                "dochod": f"{dochod:.2f}",
                "zaliczka": f"{zaliczka:.2f}",
                "skladki_spoleczne": f"{skladki:.2f}",
                "uwagi": uwagi_oczyszczone,
            },
        )
        return id_nowy


def usun_informacje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    id_informacji: int,
    *,
    kontekst: Kontekst,
) -> None:
    """Usuwa błędnie przepisaną informację; treść usuniętego wiersza
    zostaje w dzienniku zdarzeń (`dane_przed`)."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        usunieta = pit37.usun(conn, id_informacji)
        dziennik.zapisz(
            conn,
            operacja="informacja_pit_usunieta",
            encja="informacja_pit",
            encja_id=id_informacji,
            dane_przed={
                "rok": usunieta.rok,
                "rodzaj_informacji": usunieta.rodzaj_informacji,
                "platnik_nazwa": usunieta.platnik_nazwa,
                "platnik_nip": usunieta.platnik_nip,
                "zrodlo": usunieta.zrodlo,
                "przychod": str(usunieta.przychod),
                "koszty_uzyskania": str(usunieta.koszty_uzyskania),
                "dochod": str(usunieta.dochod),
                "zaliczka": str(usunieta.zaliczka),
                "skladki_spoleczne": str(usunieta.skladki_spoleczne),
                "uwagi": usunieta.uwagi,
            },
        )


def lista_informacji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int | None = None,
    dzisiaj: date | None = None,
) -> list[InformacjaPit]:
    """Odczyt ewidencji (bez koperty: czytanie niczego nie zmienia)."""
    uslugi_kpir.wymagaj_kpir(cfg)
    return pit37.lista(conn, rok=rok, dzisiaj=dzisiaj or date.today())


def zestawienie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    dzisiaj: date | None = None,
) -> ZestawieniePit37:
    """Pozycje PIT-37 za `rok` per źródło — sumy z informacji od
    płatników, bez dochodu z działalności."""
    uslugi_kpir.wymagaj_kpir(cfg)
    return pit37.zestawienie(conn, rok, dzisiaj=dzisiaj or date.today())
