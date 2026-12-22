"""Sprawdzenie, że okres ('YYYY-MM') nie wypada przed startem działalności.

Wspólne dla `uslugi.podatki` (PIT, składka zdrowotna) i `uslugi.zus` (DRA).
Odmowa przed startem idzie jako `KonfiguracjaError` z kodem `konfiguracja.okres_poza_dzialalnoscia`,
po zakończeniu z kodem `konfiguracja.okres_po_zakonczeniu`."""

from __future__ import annotations

import sqlite3

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import zaliczki_sposob


def sprawdz_okres_w_zakresie_dzialalnosci(cfg: Konfiguracja, okres: str) -> None:
    """Odmawia PRZED jakimkolwiek liczeniem, gdy `okres` ('YYYY-MM') jest
    wcześniejszy niż miesiąc rozpoczęcia działalności — inaczej
    `deklaracja.wylicz_narastajaco` dostałby odwrócony zakres miesięcy i
    rzuciłby techniczny `ValueError`, zamiast czytelnej odmowy pod
    odbiorcę w oknie."""
    miesiac_startowy = cfg.data_rozpoczecia.strftime("%Y-%m")
    if okres < miesiac_startowy:
        raise KonfiguracjaError(
            f"Działalność nie istniała w {okres} — zaczyna się dopiero "
            f"{cfg.data_rozpoczecia.isoformat()}. Za ten miesiąc nie ma żadnych "
            "zobowiązań ani składki zdrowotnej.", kod="konfiguracja.okres_poza_dzialalnoscia"
        )


def kwartal_zakonczenia_platny_po_koncu(cfg: Konfiguracja, conn: sqlite3.Connection) -> str | None:
    """'RRRR-MM' trzeciego miesiąca kwartału, w którym leży koniec działalności, gdy zaliczki PIT są kwartalne;
    `None` w pozostałych przypadkach (brak końca, zaliczki miesięczne albo uproszczone).

    Zaliczka kwartalna płatna jest tylko w 3. miesiącu kwartału i obejmuje cały kwartał (art. 44 ustawy o PIT),
    więc ten jeden miesiąc po zakończeniu ma zaliczkę do wpłaty. Składka zdrowotna i zaliczki miesięczne
    nie mają go wcale."""
    koniec = cfg.data_zakonczenia
    if koniec is None:
        return None
    dzien = podatki_profil.dzien_profilu_w_okresie(koniec.strftime("%Y-%m"), cfg.data_rozpoczecia)
    if zaliczki_sposob.sposob_na_dzien(conn, dzien) != zaliczki_sposob.SPOSOB_KWARTALNE:
        return None
    return f"{koniec.year:04d}-{(koniec.month - 1) // 3 * 3 + 3:02d}"


def okres_po_zakonczeniu(cfg: Konfiguracja, okres: str) -> bool:
    """Czy `okres` ('RRRR-MM') przypada PO miesiącu zakończenia działalności z configu. Brak końca to `False`."""
    koniec = cfg.data_zakonczenia
    return koniec is not None and okres > koniec.strftime("%Y-%m")


def trzeci_miesiac_kwartalu_po_koncu(cfg: Konfiguracja) -> str | None:
    """'RRRR-MM' trzeciego miesiąca kwartału, w którym leży koniec działalności, gdy ten miesiąc przypada PO końcu.

    Należności kwartalne (zaliczka PIT, ryczałt, VAT) płatne są w tym miesiącu, więc tylko on po zakończeniu ma
    jeszcze pozycję. Gdy koniec przypada na 3. miesiąc kwartału, to on sam jest miesiącem zakończenia, a nie po nim,
    więc wynik to `None`. Brak końca też daje `None`."""
    koniec = cfg.data_zakonczenia
    if koniec is None:
        return None
    koniec_kwartalu = (koniec.month - 1) // 3 * 3 + 3
    if koniec.month == koniec_kwartalu:
        return None
    return f"{koniec.year:04d}-{koniec_kwartalu:02d}"


def sprawdz_okres_nie_po_zakonczeniu(
    cfg: Konfiguracja, okres: str, *, platny_po_koncu: str | None = None
) -> None:
    """Odmawia, gdy `okres` ('YYYY-MM') przypada po miesiącu zakończenia działalności z configu.
    Za taki miesiąc tytuł do ubezpieczenia i zobowiązanie podatkowe ustały, więc nie ma czego liczyć.
    Bez tej odmowy wyliczenie kończyło się wyjątkiem technicznym (`KeyError`) zamiast czytelnym komunikatem.
    Brak daty zakończenia oznacza działalność trwającą i nic nie odmawia.
    `platny_po_koncu` to jedyny miesiąc po zakończeniu, który ma jeszcze należność (zob.
    `kwartal_zakonczenia_platny_po_koncu`); pozostałe miesiące po końcu odmawiają."""
    koniec = cfg.data_zakonczenia
    if koniec is not None and okres > koniec.strftime("%Y-%m") and okres != platny_po_koncu:
        raise KonfiguracjaError(
            f"Działalność zakończyła się {koniec.isoformat()}, więc {okres} jest po jej końcu. "
            "Za ten miesiąc nie ma zobowiązań ani składki zdrowotnej.",
            kod="konfiguracja.okres_po_zakonczeniu",
        )
