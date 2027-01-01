"""Operacje ewidencji VAT: wycofanie wpisu. Żadnych reguł ani SQL, tylko deklaracja."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_wpis
from eliczydlo.moduly.vat.dane_wpis import PodgladWycofania, WycofajWpis, ZapisanyWpis
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaVat = Operacja[WycofajWpis, ZapisanyWpis, Never, PodgladWycofania]

OPERACJE: tuple[OperacjaVat, ...] = (
    Operacja(
        klucz="vat.wpis_wycofaj",
        nazwa="Wycofaj wpis VAT",
        opis="Storno wpisu w ewidencji VAT. Wpis zostaje w dzienniku, a suma okresu go nie liczy",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajWpis,
        wykonaj=usluga_wpis.wycofaj_wpis,
        pola=(
            PoleWejscia("wpis_id", "Numer wpisu"),
            PoleWejscia("powod", "Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Wpis VAT został wycofany."),
        cofniecie="Wpisz dokument ponownie.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_wpis.podglad_wycofaj_wpis,
            pytanie=lambda p: f"Wycofać wpis {p.dowod} z {p.okres}?",
            dane=(
                KolumnaWyniku("kontrahent", "Kontrahent"),
                KolumnaWyniku("dowod", "Numer dowodu"),
                KolumnaWyniku("okres", "Okres"),
                KolumnaWyniku("netto", "Netto"),
                KolumnaWyniku("vat", "VAT"),
            ),
            przycisk="Wycofaj wpis",
        ),
    ),
)
