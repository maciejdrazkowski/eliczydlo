"""Sprawdzenie, że okres ('YYYY-MM') nie wypada przed startem działalności.

Wspólne dla `uslugi.podatki` (PIT, składka zdrowotna) i `uslugi.zus` (DRA).
Odmowa idzie jako `KonfiguracjaError` z kodem `konfiguracja.okres_poza_dzialalnoscia`."""

from __future__ import annotations

from eliczydlo.bledy import KonfiguracjaError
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
