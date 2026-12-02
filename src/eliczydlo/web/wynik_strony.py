"""Wynik operacji lokalnej do pokazania na pełnej stronie ekranu.

`operacje.jednorazowo` oddaje słownik (`tekst` albo `blad`) i stan
(`wykonano`, `powtorka`, `w_toku`). Ekrany czwarzmiany odpowiadają po
POST pełną stroną z tym wynikiem (formularze nieodwracalne nie używają
HTMX), więc kształt i kod HTTP ustalane są w jednym miejscu: odmowa
domeny i operacja w toku to 409, powtórka tokenu to 200 z dopiskiem.
"""

from __future__ import annotations

from typing import Any

from eliczydlo.web.operacje import StanOperacji


def widok_wyniku(wynik: dict[str, Any], stan: StanOperacji, tytul: str) -> tuple[dict[str, str], int]:
    """`(słownik dla szablonu, kod HTTP)`; szablon: `operacje/_wynik_strony.html`."""
    if "blad" in wynik:
        return {"rodzaj": "blad", "tytul": tytul, "tekst": str(wynik["blad"]), "powtorka": ""}, 409
    return (
        {
            "rodzaj": "uwaga" if stan == "powtorka" else "ok",
            "tytul": tytul,
            "tekst": str(wynik.get("tekst", "")),
            "powtorka": "tak" if stan == "powtorka" else "",
        },
        200,
    )
