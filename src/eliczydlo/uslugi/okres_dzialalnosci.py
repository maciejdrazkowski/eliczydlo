"""Sprawdzenie, że okres ('YYYY-MM') nie wypada przed startem działalności.

Wspólne dla `uslugi.podatki` (PIT, składka zdrowotna) i `uslugi.zus` (DRA).
Błąd jest też dostępny jako `uslugi.podatki.OkresPozaDzialalnosciaError`."""

from __future__ import annotations

from eliczydlo.core.config import Konfiguracja


class OkresPozaDzialalnosciaError(RuntimeError):
    """Żądany okres jest wcześniejszy niż `cfg.data_rozpoczecia` —
    działalność jeszcze nie istniała w tym miesiącu, więc nie ma za niego
    ani składki zdrowotnej, ani żadnego zobowiązania podatkowego.

    To NIE jest błąd wyliczenia (stan 5 kontraktów ekranów) — to pomyłka
    w wyborze okresu."""


def sprawdz_okres_w_zakresie_dzialalnosci(cfg: Konfiguracja, okres: str) -> None:
    """Odmawia PRZED jakimkolwiek liczeniem, gdy `okres` ('YYYY-MM') jest
    wcześniejszy niż miesiąc rozpoczęcia działalności — inaczej
    `deklaracja.wylicz_narastajaco` dostałby odwrócony zakres miesięcy i
    rzuciłby techniczny `ValueError`, zamiast czytelnej odmowy pod
    odbiorcę w oknie."""
    miesiac_startowy = cfg.data_rozpoczecia.strftime("%Y-%m")
    if okres < miesiac_startowy:
        raise OkresPozaDzialalnosciaError(
            f"Działalność nie istniała w {okres} — zaczyna się dopiero "
            f"{cfg.data_rozpoczecia.isoformat()}. Za ten miesiąc nie ma żadnych "
            "zobowiązań ani składki zdrowotnej."
        )
