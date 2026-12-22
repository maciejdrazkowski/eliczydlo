"""Rozjazdy sald wyciągów bankowych (migracje 0059 i 0060) — CZYSTY ODCZYT.

Jedna kontrola, liczona nad bazą:

**Ciąg sald** — saldo otwarcia wyciągu równa się saldu zamknięcia
POPRZEDNIEGO wyciągu tego samego rachunku i tej samej waluty (kolejność po dacie
zamknięcia, remis po id). Rozerwanie łańcucha (brakujący wyciąg, dwa
nakładające się wyciągi „od początku roku", poprawiony plik banku obok
starego) ujawnia się dokładnie w tym miejscu.

Zgodność „saldo otwarcia + suma pozycji = saldo zamknięcia" NIE jest tu
liczona: parser MT940 odrzuca plik, w którym ona nie zachodzi, zanim
cokolwiek trafi do bazy (`bank/mt940.py`). Suma pozycji po imporcie
nakładających się wyciągów nie jest sumą tego jednego wyciągu, więc
asercja w bazie dawałaby fałszywe rozjazdy.

Rozjazd łańcucha rozstrzyga WYŁĄCZNIE użytkownik (migracja 0060,
`uslugi.bank.rozstrzygnij_rozjazd_salda`): zapisuje decyzję dla PARY (wyciąg, poprzednik)
z uzasadnieniem. Pozycje nie są przepinane automatycznie. Rozstrzygniętej
pary nie pokazuje się ponownie; nowy import tworzy nową parę.

Czego moduł NIE robi: nie zgaduje salda zamknięcia dla wyciągów bez
pola :62F: (brak danych = para bez asercji) i niczego nie zapisuje
poza `rozstrzygnij_rozjazd_salda`, które jest osobną usługą (`uslugi.bank`).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.core.kwoty import formatuj_kwote


@dataclass(frozen=True)
class RozjazdSalda:
    """Jeden rozjazd łańcucha: wyciąg, którego otwarcie nie zgadza się z
    zamknięciem jego poprzednika. Gotowy do pokazania w skrzynce i na
    ekranie Bank."""

    wyciag_id: int
    poprzedni_wyciag_id: int
    rachunek_wlasny: str
    numer: str | None
    data_zamkniecia: str | None
    saldo_otwarcia: Decimal
    #: Saldo zamknięcia POPRZEDNIEGO wyciągu, z którym otwarcie się nie zgadza; None, gdy poprzednik go nie ma.
    saldo_zamkniecia: Decimal | None
    #: O ILE otwarcie różni się od zamknięcia poprzednika; zawsze różna od zera. None: pary nie da się sprawdzić.
    roznica: Decimal | None
    #: Pełne zdanie po polsku: co jest nie tak i o ile.
    opis: str
    #: Waluta salda z wyciągu (kod ISO); None dla wyciągów sprzed migracji 0354.
    waluta: str | None
    #: `roznica` z walutą do pokazania w tabelach; „nie sprawdzono”, gdy pary nie da się sprawdzić.
    roznica_tekst: str


@dataclass(frozen=True)
class WyciagZBazy:
    """Wiersz `bank_wyciag` — roboczy model tej funkcji, nie kontrakt ekranów."""

    wyciag_id: int
    rachunek_wlasny: str
    numer: str | None
    saldo_otwarcia: Decimal
    saldo_zamkniecia: Decimal | None
    data_zamkniecia: str | None
    waluta: str | None

    @property
    def etykieta(self) -> str:
        """Skrót wyciągu do zdań: numer, numer z identyfikatorem wyciągu albo
        numer z identyfikatorem i datą zamknięcia."""
        kawalki = [k for k in (self.numer, self.data_zamkniecia) if k]
        if not kawalki:
            return f"#{self.wyciag_id}"
        return f"#{self.wyciag_id} (" + ", ".join(kawalki) + ")"


def _dec(wartosc: object) -> Decimal:
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


def kwota_z_waluta(kwota: Decimal, waluta: str | None) -> str:
    """Kwota z kodem waluty wyciągu: PLN jako „zł”, inna waluta jako kod ISO. Brak waluty (wyciąg sprzed migracji
    0354) to „w nieznanej walucie”, nie „zł”: kwota w obcej walucie podpisana złotymi wyglądałaby na złotówki."""
    if waluta is None:
        return f"{formatuj_kwote(kwota)} w nieznanej walucie"
    return f"{formatuj_kwote(kwota)} {'zł' if waluta == 'PLN' else waluta}"


def wyciagi(conn: sqlite3.Connection) -> tuple[WyciagZBazy, ...]:
    """Wszystkie wyciągi z bazy w kolejności (rachunek, data zamknięcia, id)
    — tej samej, którą liczy ciąg sald. Waluta NIE wchodzi do sortowania: wyciąg bez waluty (sprzed migracji 0354)
    musi stać w dacie między wyciągami tego rachunku w złotych, inaczej ciąg zerwie się na każdej aktualizacji."""
    rows = conn.execute(
        """
        SELECT id, rachunek_wlasny, numer, saldo_otwarcia, saldo_zamkniecia, data_zamkniecia, waluta
        FROM bank_wyciag
        ORDER BY rachunek_wlasny, COALESCE(data_zamkniecia, data_otwarcia), id
        """
    ).fetchall()
    return tuple(
        WyciagZBazy(
            wyciag_id=int(r[0]),
            rachunek_wlasny=str(r[1]),
            numer=r[2],
            saldo_otwarcia=_dec(r[3]),
            saldo_zamkniecia=_dec(r[4]) if r[4] is not None else None,
            data_zamkniecia=r[5],
            waluta=r[6],
        )
        for r in rows
    )


def _rozstrzygniete_pary(conn: sqlite3.Connection) -> frozenset[tuple[int, int]]:
    rows = conn.execute("SELECT wyciag_id, poprzedni_wyciag_id FROM bank_rozjazd_decyzja").fetchall()
    return frozenset((int(r[0]), int(r[1])) for r in rows)


def _rozdziela_lancuch(poprzedni: WyciagZBazy, wyciag: WyciagZBazy) -> bool:
    """Łańcuch sald rozrywa się, gdy to inny rachunek albo obie waluty są ZNANE i różne. Wyciąg bez waluty
    (sprzed migracji 0354) łączy się z wyciągiem tego rachunku w dowolnej walucie: program nie wie, że jest w innej."""
    if poprzedni.rachunek_wlasny != wyciag.rachunek_wlasny:
        return True
    return poprzedni.waluta is not None and wyciag.waluta is not None and poprzedni.waluta != wyciag.waluta


def _bez_uciete_z_pelnym_odpowiednikiem(wyciagi_: tuple[WyciagZBazy, ...]) -> tuple[WyciagZBazy, ...]:
    """Wyciąg ucięty przed :62F: nie jest ani poprzednikiem, ani rozjazdem, gdy w bazie jest pełny wyciąg tego
    samego rachunku, waluty, numeru i salda otwarcia. To ta sama operacja z dwóch importów, a ucięty wiersz
    nie da się usunąć, więc zostaje tylko pominięty."""
    pelne = {
        (w.rachunek_wlasny, w.waluta, w.numer, w.saldo_otwarcia) for w in wyciagi_ if w.saldo_zamkniecia is not None
    }
    return tuple(
        w
        for w in wyciagi_
        if w.saldo_zamkniecia is not None or (w.rachunek_wlasny, w.waluta, w.numer, w.saldo_otwarcia) not in pelne
    )


def _nie_do_sprawdzenia(wyciag: WyciagZBazy, poprzednik: WyciagZBazy) -> RozjazdSalda:
    """Para, której nie da się sprawdzić: poprzedni wyciąg nie ma salda zamknięcia (plik ucięty przed :62F:),
    więc nie wiadomo, czy otwarcie wyciągu jest właściwe. Pusta lista znaczyłaby tu „zgodne”."""
    return RozjazdSalda(
        wyciag_id=wyciag.wyciag_id,
        poprzedni_wyciag_id=poprzednik.wyciag_id,
        rachunek_wlasny=wyciag.rachunek_wlasny,
        numer=wyciag.numer,
        data_zamkniecia=wyciag.data_zamkniecia,
        saldo_otwarcia=wyciag.saldo_otwarcia,
        saldo_zamkniecia=None,
        roznica=None,
        waluta=wyciag.waluta,
        roznica_tekst="nie sprawdzono",
        opis=(
            f"Nie da się sprawdzić zgodności sald wyciągu {wyciag.etykieta}: poprzedni wyciąg {poprzednik.etykieta} "
            "nie ma salda zamknięcia, bo plik został ucięty przed :62F:. Zaimportuj pełny plik poprzedniego wyciągu, "
            "wtedy wpis znika sam. Gdy pełnego pliku nie ma, rozstrzygnij go: "
            f"python -m eliczydlo bank salda rozstrzygnij --wyciag {wyciag.wyciag_id} --uzasadnienie \"...\"."
        ),
    )


def rozjazdy(conn: sqlite3.Connection) -> tuple[RozjazdSalda, ...]:
    """Aktualne (NIEROZSTRZYGNIĘTE) rozjazdy łańcucha sald w bazie. Para
    rozstrzygnięta decyzją użytkownika (`bank_rozjazd_decyzja`) znika z
    wyniku. Para, której poprzednik nie ma salda zamknięcia, daje pozycję bez kwoty (`roznica` None),
    bo nie da się jej sprawdzić i nie wolno jej pominąć. Czysty odczyt — nic nie zapisuje."""
    rozstrzygniete = _rozstrzygniete_pary(conn)
    wynik: list[RozjazdSalda] = []
    poprzednik: WyciagZBazy | None = None
    for wyciag in _bez_uciete_z_pelnym_odpowiednikiem(wyciagi(conn)):
        if poprzednik is not None and _rozdziela_lancuch(poprzednik, wyciag):
            poprzednik = None
        if (
            poprzednik is not None
            and poprzednik.saldo_zamkniecia is None
            and (wyciag.wyciag_id, poprzednik.wyciag_id) not in rozstrzygniete
        ):
            wynik.append(_nie_do_sprawdzenia(wyciag, poprzednik))
        elif (
            poprzednik is not None
            and poprzednik.saldo_zamkniecia is not None
            and (wyciag.wyciag_id, poprzednik.wyciag_id) not in rozstrzygniete
        ):
            roznica = wyciag.saldo_otwarcia - poprzednik.saldo_zamkniecia
            if roznica != 0:
                wynik.append(
                    RozjazdSalda(
                        wyciag_id=wyciag.wyciag_id,
                        poprzedni_wyciag_id=poprzednik.wyciag_id,
                        rachunek_wlasny=wyciag.rachunek_wlasny,
                        numer=wyciag.numer,
                        data_zamkniecia=wyciag.data_zamkniecia,
                        saldo_otwarcia=wyciag.saldo_otwarcia,
                        saldo_zamkniecia=poprzednik.saldo_zamkniecia,
                        roznica=roznica,
                        waluta=wyciag.waluta,
                        roznica_tekst=kwota_z_waluta(roznica, wyciag.waluta),
                        opis=(
                            f"Saldo otwarcia wyciągu {wyciag.etykieta} "
                            f"({kwota_z_waluta(wyciag.saldo_otwarcia, wyciag.waluta)}) nie zgadza się z saldem "
                            f"zamknięcia poprzedniego wyciągu {poprzednik.etykieta} "
                            f"({kwota_z_waluta(poprzednik.saldo_zamkniecia, poprzednik.waluta)}) — różnica "
                            f"{kwota_z_waluta(roznica, wyciag.waluta)}. Między tymi wyciągami brakuje wyciągu "
                            "albo bank podał salda z dwóch wersji. Zaimportuj brakujący wyciąg; "
                            "gdy rozjazd zostaje, rozstrzygnij go: "
                            f"python -m eliczydlo bank salda rozstrzygnij --wyciag {wyciag.wyciag_id} "
                            "--uzasadnienie \"...\"."
                        ),
                    )
                )
        poprzednik = wyciag
    return tuple(wynik)
