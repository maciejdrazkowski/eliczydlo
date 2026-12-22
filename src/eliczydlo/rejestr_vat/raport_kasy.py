"""Raport dobowy z kasy rejestrującej (oznaczenie RO) w rejestrze VAT sprzedaży.

Sprzedaż zaewidencjonowana kasą nie ma faktury, więc raport nie ma wiersza
`rejestr_vat_sprzedaz`. Zapisuje się go w `rejestr_vat_raport_kasy` (migracja 0140),
a `jpk` czyta go jako dowód RO z numerem kontrahenta BRAK.

Człowiek wpisuje sumę brutto z raportu kasy i stawkę VAT tej sprzedaży. Program liczy
netto (brutto podzielone przez 1 + stawka, zaokrąglone do grosza) i podatek (brutto
minus netto). Brak stawki albo kwoty to odmowa, nie wartość domyślna.

Próg zwolnienia z obowiązku kas (`rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM`) liczy
się tutaj z sumy sprzedaży konsumentom w roku: raportów RO oraz faktur do nabywców bez
NIP (`brak_id`), obu brutto. Program nie zna sprzedaży bez paragonu i faktury, więc suma
jest dolną granicą; ocena mówi wyłącznie o tym, co wpisano.

Błędny raport z zamkniętego miesiąca nie znika z rejestru: `storno` wpisuje wiersz z kwotami ze znakiem
minus w miesiącu storna. `usun` działa tylko w otwartym miesiącu i odmawia, gdy raport ma storno.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.model import STAWKI_RAPORTU_KASY
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki.momenty import okres_miesieczny

_GROSZ = Decimal("0.01")

#: Para kolumn (podstawa, podatek) rejestru sprzedaży dla stawki, wg `SprzedazWiersz`
#: w `JPK_V7M(3)_schemat.xsd` (ta sama mapa co dla dokumentu wewnętrznego).
_KOLUMNY_STAWKI: dict[str, tuple[str, str]] = {
    "23": ("k_19", "k_20"),
    "8": ("k_17", "k_18"),
    "5": ("k_15", "k_16"),
}

#: Statusy faktur, które faktycznie weszły do obrotu (jak w rejestrze sprzedaży).
_STATUSY_WYSTAWIONE: tuple[str, ...] = ("przyjeta", "wyslana", "offline")


@dataclass(frozen=True)
class RaportKasy:
    """Zwalidowany raport gotowy do zapisu: kwoty w groszach jako Decimal."""

    data_raportu: date
    stawka: str
    brutto: Decimal
    netto: Decimal
    podatek: Decimal

    @property
    def okres(self) -> str:
        return okres_miesieczny(self.data_raportu)

    @property
    def kwoty(self) -> dict[str, Decimal]:
        """Pary K_xx dla stawki: podstawa i podatek."""
        kolumna_podstawy, kolumna_podatku = _KOLUMNY_STAWKI[self.stawka]
        return {kolumna_podstawy: self.netto, kolumna_podatku: self.podatek}


def _zaokr(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _odmowa(tekst: str) -> NieprawidloweDaneError:
    return NieprawidloweDaneError(tekst, kod="rejestr_vat.raport_kasy")


def przygotuj(*, data_raportu: date, stawka: str, brutto: Decimal) -> RaportKasy:
    """Waliduje raport i liczy netto oraz podatek. Stawka spoza 23, 8, 5 i kwota
    niedodatnia to odmowa: program nie zgaduje stawki z raportu zbiorczego."""
    if stawka not in STAWKI_RAPORTU_KASY:
        raise _odmowa(f"Stawka VAT {stawka!r} nie jest obsługiwana w raporcie kasy. Dopuszczone: 23, 8, 5.")
    if brutto <= 0:
        raise _odmowa("Kwota brutto z raportu kasy musi być większa od zera.")
    if brutto != _zaokr(brutto):
        # Podatek to brutto minus netto, więc kwota z trzecim miejscem po przecinku trafia do K_xx
        # bez zaokrąglenia i JPK_V7M odrzuca cały miesiąc (TKwotowy: dwa miejsca).
        raise _odmowa(f"Kwota brutto {brutto} zł ma więcej niż dwa miejsca po przecinku. Wpisz kwotę co do grosza.")
    netto = _zaokr(brutto * Decimal("100") / (Decimal("100") + Decimal(stawka)))
    return RaportKasy(
        data_raportu=data_raportu,
        stawka=stawka,
        brutto=brutto,
        netto=netto,
        podatek=brutto - netto,
    )


def zapisz(
    conn: sqlite3.Connection, raport: RaportKasy, *, potwierdzona_druga_kasa: bool = False
) -> tuple[int, str]:
    """Zapisuje raport i nadaje mu numer `RO/RRRR/NNNN` w roku raportu.
    Zwraca (id wiersza, numer dokumentu).

    Ten sam dzień, stawka i kwota to albo ten sam raport wpisany drugi raz (JPK_V7M podwoiłby
    sprzedaż), albo druga kasa z tą samą kwotą. Po danych nie da się ich odróżnić, więc zapis
    przechodzi tylko po jawnym potwierdzeniu, że to druga kasa."""
    rok = raport.data_raportu.year
    with transakcja(conn):
        if not potwierdzona_druga_kasa:
            for dowod_istniejacy, brutto_istniejacy in conn.execute(
                "SELECT dowod_sprzedazy, brutto FROM rejestr_vat_raport_kasy WHERE data_raportu = ? AND stawka = ?",
                (raport.data_raportu.isoformat(), raport.stawka),
            ).fetchall():
                if Decimal(brutto_istniejacy) == raport.brutto:
                    raise _odmowa(
                        f"Raport z {raport.data_raportu.isoformat()} na stawkę {raport.stawka} % z kwotą "
                        f"{raport.brutto} zł już jest w rejestrze ({dowod_istniejacy}). Jeśli to ten sam "
                        "raport wpisany drugi raz, nie wpisuj go: podwoiłby sprzedaż w JPK_V7M. Jeśli to "
                        "druga kasa z tą samą kwotą, potwierdź to (`--potwierdzam-druga-kase`, w oknie pole "
                        "potwierdzenia, na stronie zaznaczenie)."
                    )
        dowod = _nastepny_dowod(conn, rok)
        kolumny_k = {k: str(v) for k, v in raport.kwoty.items()}
        cur = conn.execute(
            """
            INSERT INTO rejestr_vat_raport_kasy (
                okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, podatek,
                k_15, k_16, k_17, k_18, k_19, k_20
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                raport.okres,
                dowod,
                raport.data_raportu.isoformat(),
                raport.stawka,
                str(raport.brutto),
                str(raport.netto),
                str(raport.podatek),
                kolumny_k.get("k_15"),
                kolumny_k.get("k_16"),
                kolumny_k.get("k_17"),
                kolumny_k.get("k_18"),
                kolumny_k.get("k_19"),
                kolumny_k.get("k_20"),
            ),
        )
        rejestr_id = wymagany_lastrowid(cur)
        # Zapis raportu to wiersz, którego nic nie poprawia; bez śladu nie da się ustalić, kto i kiedy
        # wpisał sprzedaż do JPK. Wpis idzie w tej samej transakcji co INSERT.
        core_dziennik.zapisz(
            conn,
            operacja="zapis_raportu_kasy",
            encja="rejestr_vat_raport_kasy",
            encja_id=rejestr_id,
            dane_po={
                "dowod": dowod,
                "okres": raport.okres,
                "data_raportu": raport.data_raportu.isoformat(),
                "stawka": raport.stawka,
                "brutto": str(raport.brutto),
                "netto": str(raport.netto),
                "podatek": str(raport.podatek),
                **kolumny_k,
            },
        )
        return rejestr_id, dowod


def _nastepny_dowod(conn: sqlite3.Connection, rok: int) -> str:
    """Następny numer `RO/RRRR/NNNN` w roku: najwyższy z tabeli i z dziennika usunięć. Numer usuniętego
    raportu nie wraca, bo raport mógł już trafić do deklaracji i kolejny raport nie może dostać jego numeru."""
    numery = [
        int(dowod.rsplit("/", 1)[1])
        for (dowod,) in conn.execute(
            "SELECT dowod_sprzedazy FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy LIKE ?",
            (f"RO/{rok:04d}/%",),
        ).fetchall()
    ]
    numery += [
        int(json.loads(dane)["dowod"].rsplit("/", 1)[1])
        for (dane,) in conn.execute(
            "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'usuniecie_raportu_kasy' "
            "AND dane_przed LIKE ?",
            (f'%"dowod": "RO/{rok:04d}/%',),
        ).fetchall()
    ]
    return f"RO/{rok:04d}/{max(numery, default=0) + 1:04d}"


def storno(conn: sqlite3.Connection, dowod: str, data_storna: date) -> tuple[int, str]:
    """Wpisuje storno raportu `dowod`: nowy wiersz RO z kwotami ze znakiem minus, na tę samą stawkę, z datą
    storna. Okres wiersza to miesiąc storna, nie miesiąc raportu, więc zamknięty rejestr zostaje nietknięty.
    Oryginał zostaje w tabeli, bo jego JPK mógł już pójść do urzędu; storno równoważy go w okresie zapisu.
    Raport można stornować raz, a storno nie stornuje się. Zwraca (id wiersza, numer storna `RO/RRRR/NNNN`)."""
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT data_raportu, stawka, brutto, netto, podatek, koryguje_dowod, "
            "k_15, k_16, k_17, k_18, k_19, k_20 FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy = ?",
            (dowod,),
        ).fetchone()
        if wiersz is None:
            raise _odmowa(f"Nie ma raportu kasy o numerze {dowod}. Nic nie stornowano.")
        data_raportu, stawka, brutto, netto, podatek, koryguje, *kolumny_k = wiersz
        if koryguje is not None:
            raise _odmowa(
                f"{dowod} jest storno raportu {koryguje}, a storna storna nie wpisuje się. Nic nie stornowano."
            )
        if data_storna < date.fromisoformat(data_raportu):
            raise _odmowa(
                f"Data storna {data_storna.isoformat()} jest wcześniejsza niż dzień raportu {data_raportu}."
            )
        stornujacy = conn.execute(
            "SELECT dowod_sprzedazy FROM rejestr_vat_raport_kasy WHERE koryguje_dowod = ?", (dowod,)
        ).fetchone()
        if stornujacy is not None:
            raise _odmowa(f"Raport {dowod} jest już stornowany ({stornujacy[0]}). Drugiego storna nie wpisuje się.")
        numer = _nastepny_dowod(conn, data_storna.year)
        cur = conn.execute(
            """
            INSERT INTO rejestr_vat_raport_kasy (
                okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, podatek,
                k_15, k_16, k_17, k_18, k_19, k_20, koryguje_dowod
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                okres_miesieczny(data_storna),
                numer,
                data_storna.isoformat(),
                stawka,
                str(Decimal("0") - Decimal(brutto)),
                str(Decimal("0") - Decimal(netto)),
                str(Decimal("0") - Decimal(podatek)),
                *(None if k is None else str(Decimal("0") - Decimal(k)) for k in kolumny_k),
                dowod,
            ),
        )
        rejestr_id = wymagany_lastrowid(cur)
        core_dziennik.zapisz(
            conn,
            operacja="rejestr_vat.raport_kasy.storno",
            encja="rejestr_vat_raport_kasy",
            encja_id=rejestr_id,
            dane_po={
                "dowod": numer,
                "koryguje": dowod,
                "okres": okres_miesieczny(data_storna),
                "data_raportu": data_storna.isoformat(),
                "stawka": stawka,
                "brutto": str(Decimal("0") - Decimal(brutto)),
                "netto": str(Decimal("0") - Decimal(netto)),
                "podatek": str(Decimal("0") - Decimal(podatek)),
            },
        )
    return rejestr_id, numer


def sprzedaz_konsumentom(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Suma brutto sprzedaży konsumentom w roku: raporty RO oraz faktury do nabywcy
    bez NIP (`brak_id`) wystawione i przyjęte w tym roku. Sumuje się w Pythonie,
    bo kwoty są w TEXT, a SQLite sumuje je jako zmiennoprzecinkowe."""
    raporty = conn.execute(
        "SELECT brutto FROM rejestr_vat_raport_kasy WHERE okres LIKE ?",
        (f"{rok:04d}-%",),
    ).fetchall()
    faktury = conn.execute(
        "SELECT brutto FROM faktura_sprzedazy WHERE nabywca_rodzaj_id = 'brak_id' "
        f"AND status IN ({', '.join('?' for _ in _STATUSY_WYSTAWIONE)}) "
        "AND substr(data_wystawienia, 1, 4) = ?",
        (*_STATUSY_WYSTAWIONE, f"{rok:04d}"),
    ).fetchall()
    return sum(
        (Decimal(w[0]) for w in (*raporty, *faktury) if w[0] is not None), Decimal("0")
    )


def sprzedaz_poza_zwolnieniem(conn: sqlite3.Connection, rok: int) -> Decimal | None:
    """Sprzedaż konsumentom z roku poprzedniego, gdy przekroczyła próg zwolnienia na rok `rok`
    (DU/2024/1902 § 3 ust. 1 pkt 1): wtedy zwolnienie z obowiązku kas na ten rok nie przysługuje.
    `None`, gdy sprzedaż mieści się w progu albo zwolnienie w ogóle nie obowiązuje w `rok`
    (wtedy nie ma czego pilnować, a raport kasy ma się zapisać bez względu na rok)."""
    dzien = date(rok, 1, 1)
    if not any(
        r.klucz == rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM and r.obowiazuje(dzien)
        for r in rejestr_regul.REGULY
    ):
        return None
    poprzedni = sprzedaz_konsumentom(conn, rok - 1)
    prog = rejestr_regul.wartosc(rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM, dzien)
    return poprzedni if poprzedni > prog else None


def miesiac_przekroczenia_konsumentom(conn: sqlite3.Connection, rok: int) -> str | None:
    """Pierwszy miesiąc `RRRR-MM` roku `rok`, w którym narastająca sprzedaż konsumentów przekroczyła próg
    zwolnienia (DU/2024/1902 § 5 ust. 1 pkt 1). `None`, gdy nie przekroczyła, albo zwolnienie w `rok` nie obowiązuje.
    Te same wiersze co `sprzedaz_konsumentom`, tylko sumowane miesiąc po miesiącu w kolejności dat."""
    dzien = date(rok, 1, 1)
    if not any(
        r.klucz == rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM and r.obowiazuje(dzien)
        for r in rejestr_regul.REGULY
    ):
        return None
    miesieczne: dict[str, Decimal] = {}
    for okres, brutto in conn.execute(
        "SELECT okres, brutto FROM rejestr_vat_raport_kasy WHERE okres LIKE ?",
        (f"{rok:04d}-%",),
    ).fetchall():
        if brutto is not None:
            miesieczne[okres] = miesieczne.get(okres, Decimal("0")) + Decimal(brutto)
    for okres, brutto in conn.execute(
        "SELECT substr(data_wystawienia, 1, 7), brutto FROM faktura_sprzedazy WHERE nabywca_rodzaj_id = 'brak_id' "
        f"AND status IN ({', '.join('?' for _ in _STATUSY_WYSTAWIONE)}) "
        "AND substr(data_wystawienia, 1, 4) = ?",
        (*_STATUSY_WYSTAWIONE, f"{rok:04d}"),
    ).fetchall():
        if brutto is not None:
            miesieczne[okres] = miesieczne.get(okres, Decimal("0")) + Decimal(brutto)
    prog = rejestr_regul.wartosc(rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM, dzien)
    narastajaco = Decimal("0")
    for okres in sorted(miesieczne):
        narastajaco += miesieczne[okres]
        if narastajaco > prog:
            return okres
    return None


def okres_raportu(conn: sqlite3.Connection, dowod: str) -> str:
    """Miesiąc raportu o numerze `dowod` (`RO/RRRR/NNNN`), żeby sprawdzić zamknięcie przed usunięciem."""
    wiersz = conn.execute(
        "SELECT okres FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy = ?", (dowod,)
    ).fetchone()
    if wiersz is None:
        raise _odmowa(f"Nie ma raportu kasy o numerze {dowod}. Nic nie usunięto.")
    return str(wiersz[0])


def usun(conn: sqlite3.Connection, dowod: str) -> None:
    """Usuwa raport RO o numerze `dowod`. Ślad w dzienniku zdarzeń zachowuje jego treść
    (numer, dzień, stawkę i kwoty), więc po usunięciu zostaje wiadomo, co i kiedy zniknęło."""
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT id, okres, data_raportu, stawka, brutto, netto, podatek "
            "FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy = ?",
            (dowod,),
        ).fetchone()
        if wiersz is None:
            raise _odmowa(f"Nie ma raportu kasy o numerze {dowod}. Nic nie usunięto.")
        rejestr_id, okres, data_raportu, stawka, brutto, netto, podatek = wiersz
        if conn.execute("SELECT 1 FROM rejestr_vat_raport_kasy WHERE koryguje_dowod = ?", (dowod,)).fetchone():
            raise _odmowa(f"Raport {dowod} ma storno. Najpierw usuń storno, potem raport.")
        conn.execute("DELETE FROM rejestr_vat_raport_kasy WHERE id = ?", (rejestr_id,))
        core_dziennik.zapisz(
            conn,
            operacja="usuniecie_raportu_kasy",
            encja="rejestr_vat_raport_kasy",
            encja_id=rejestr_id,
            dane_przed={
                "dowod": dowod,
                "okres": okres,
                "data_raportu": data_raportu,
                "stawka": stawka,
                "brutto": brutto,
                "netto": netto,
                "podatek": podatek,
            },
        )
