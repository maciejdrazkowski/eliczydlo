"""Sprawdzenie, że okres ('YYYY-MM') nie wypada przed startem działalności.

Wspólne dla `uslugi.podatki` (PIT, składka zdrowotna) i `uslugi.zus` (DRA).
Odmowa przed startem idzie jako `KonfiguracjaError` z kodem `konfiguracja.okres_poza_dzialalnoscia`.
Odmowa po zakończeniu idzie jako `PodatkiError` z kodem `podatki.okres_po_zakonczeniu`: PIT i składka
za taki miesiąc to dziedzina podatków, a wołający już łapią `PodatkiError` (Płatności, krok 6, prognoza)."""

from __future__ import annotations

from datetime import date

from eliczydlo.bledy import KonfiguracjaError, PodatkiError
from eliczydlo.core.config import Konfiguracja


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


def zakonczenie_przed_okresem(cfg: Konfiguracja, okres: str) -> date | None:
    """Miesiąc zakończenia działalności z configu, gdy `okres` ('YYYY-MM') przypada po nim; inaczej `None`.
    Brak daty zakończenia oznacza działalność trwającą, więc `None`. Jedyne miejsce tej reguły: odmowę
    PIT i składki oraz wszystkie miejsca, które za miesiące po końcu wpisują zero, czytają ją stąd."""
    koniec = cfg.data_zakonczenia
    if koniec is not None and okres > koniec.strftime("%Y-%m"):
        return koniec
    return None


def tekst_po_zakonczeniu(koniec: date, okres: str) -> str:
    """Zdanie „nie dotyczy” za miesiąc po zakończeniu działalności. Jedno źródło tekstu dla Płatności,
    kroków 4 i 6, zestawienia rocznego i ile odłożyć, żeby ekrany mówiły to samo."""
    return (
        f"Nie dotyczy: działalność zakończyła się {koniec.isoformat()}, więc za {okres} "
        "nie ma zaliczki PIT ani składki zdrowotnej."
    )


def kwartal_po_zakonczeniu(cfg: Konfiguracja, okres: str, *, kwartalne: bool) -> date | None:
    """Miesiąc zakończenia działalności, gdy `okres` ('YYYY-MM') jest miesiącem 3 kwartału, w którym działalność
    się skończyła, a zaliczki płaci się kwartalnie. Ten miesiąc niesie zaliczkę za cały kwartał (art. 44 ust. 3g-3h
    ustawy o PIT, art. 21 ust. 1a ustawy o zryczałtowanym podatku dochodowym), więc nie jest „nie dotyczy”.
    Inaczej `None`: przy wpłatach miesięcznych, w kolejnych kwartałach i w miesiącach 1 i 2 kwartału.
    `kwartalne` podaje wołający z profilu swojej formy, bo PIT i ryczałt mają osobne sposoby wpłat."""
    koniec = zakonczenie_przed_okresem(cfg, okres)
    if koniec is None or not kwartalne:
        return None
    miesiac_3_kwartalu = (koniec.month - 1) // 3 * 3 + 3
    if okres != f"{koniec.year}-{miesiac_3_kwartalu:02d}":
        return None
    return koniec


def tekst_skladki_po_zakonczeniu(koniec: date, okres: str) -> str:
    """Zdanie „nie dotyczy” za składkę w miesiącu 3 kwartału po zakończeniu działalności. Za ten miesiąc płaci się
    jeszcze zaliczkę za kwartał, więc zdanie mówi tylko o składce, a nie o całym zobowiązaniu PIT."""
    return (
        f"Nie dotyczy: działalność zakończyła się {koniec.isoformat()}, więc za {okres} "
        "nie ma składki zdrowotnej. Zaliczka za kwartał jest płatna za ten miesiąc."
    )


def sprawdz_okres_nie_po_zakonczeniu(cfg: Konfiguracja, okres: str) -> None:
    """Odmawia, gdy `okres` ('YYYY-MM') przypada po miesiącu zakończenia działalności z configu.
    Za taki miesiąc tytuł do ubezpieczenia i zobowiązanie podatkowe ustały, więc nie ma czego liczyć.
    Bez tej odmowy wyliczenie kończyło się wyjątkiem technicznym (`KeyError`) zamiast czytelnym komunikatem.
    Brak daty zakończenia oznacza działalność trwającą i nic nie odmawia."""
    koniec = zakonczenie_przed_okresem(cfg, okres)
    if koniec is not None:
        raise PodatkiError(
            f"Działalność zakończyła się {koniec.isoformat()}, więc {okres} jest po jej końcu. "
            "Za ten miesiąc nie ma zobowiązań ani składki zdrowotnej.",
            kod="podatki.okres_po_zakonczeniu",
        )
