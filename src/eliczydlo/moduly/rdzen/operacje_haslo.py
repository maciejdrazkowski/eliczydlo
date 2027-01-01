"""Operacje zapisu haseł: hasło do certyfikatu KSeF albo konta SMTP zapisuje się lokalnie, bez wysyłki."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_haslo
from eliczydlo.moduly.rdzen.dane_haslo import RodzajHasla, WynikHasla, ZapiszHaslo
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Nazwy, Operacja, PoleWejscia, Skutek, WynikKarta

NAZWY_RODZAJU: Nazwy = (
    (RodzajHasla.P12_TEST, "Certyfikat P12, środowisko testowe"),
    (RodzajHasla.P12_DEMO, "Certyfikat P12, środowisko demo"),
    (RodzajHasla.P12_PROD, "Certyfikat P12, środowisko produkcyjne"),
    (RodzajHasla.SMTP, "Konto poczty SMTP"),
)


def _zdanie_hasla(w: WynikHasla) -> str:
    stan = "Hasło zapisano w portfelu systemowym." if w.zapisano else "Hasło zaszyfrowano DPAPI."
    return f"{stan} {w.co_dalej}"


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaHasla = Operacja[ZapiszHaslo, WynikHasla, Never, Never]

OPERACJE_HASLO: tuple[OperacjaHasla, ...] = (
    Operacja(
        klucz="rdzen.haslo_zapisz",
        nazwa="Zapisz hasło",
        opis="Zapisuje hasło do certyfikatu KSeF albo konta SMTP: w portfelu systemowym albo jako wpis DPAPI do secrets.toml.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszHaslo,
        wykonaj=usluga_haslo.zapisz_haslo,
        pola=(
            PoleWejscia("rodzaj", "Rodzaj hasła", nazwy=NAZWY_RODZAJU),
            PoleWejscia("haslo", "Hasło", poufne=True),
        ),
        wynik=WynikKarta(_zdanie_hasla, pola=(KolumnaWyniku("wpis", "Wpis do secrets.toml"),)),
        cofniecie="Zapisz poprzednie hasło ponownie.",
        tylko_lokalnie=True,
    ),
)
