"""Zestawienie IFT-1R i IFT-2R za rok: wypłaty nierezydentom do przepisania we wzorze i pytanie o wypłaty
bez wpisanej rezydencji. Jedna usługa dla CLI, okna i strony; skrzynka czyta ten sam podział.

Podział idzie po rezydencji z kartoteki (`uslugi.rezydencja`): osoba fizyczna nierezydent to IFT-1R
(art. 42 ust. 2 pkt 2 PIT), osoba prawna nierezydent to IFT-2R (CIT), rezydent Polski nie wchodzi nigdzie.
Wypłata bez rezydencji nie jest zgadywana, tylko trafia do pytania."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from eliczydlo.uslugi import rezydencja as uslugi_rezydencja


@dataclass(frozen=True)
class ZestawienieIft:
    """Wypłaty roku podzielone według formularza. Wypłaty rezydentów Polski nie występują."""

    rok: int
    ift1r: tuple[uslugi_dywidenda.WyplataWspolnika, ...]
    ift2r: tuple[uslugi_dywidenda.WyplataWspolnika, ...]
    bez_rezydencji: tuple[uslugi_dywidenda.WyplataWspolnika, ...]


def zestawienie(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> ZestawienieIft:
    ift1r: list[uslugi_dywidenda.WyplataWspolnika] = []
    ift2r: list[uslugi_dywidenda.WyplataWspolnika] = []
    bez: list[uslugi_dywidenda.WyplataWspolnika] = []
    for wyplata in uslugi_dywidenda.wyplaty_wspolnikow(cfg, conn, rok):
        rezydencja = wyplata.rezydencja
        if rezydencja is None:
            bez.append(wyplata)
        elif not rezydencja.nierezydent:
            continue
        elif rezydencja.osoba == "fizyczna":
            ift1r.append(wyplata)
        else:
            ift2r.append(wyplata)
    return ZestawienieIft(rok=rok, ift1r=tuple(ift1r), ift2r=tuple(ift2r), bez_rezydencji=tuple(bez))


def _wiersz_nierezydenta(wyplata: uslugi_dywidenda.WyplataWspolnika) -> str:
    rezydencja = wyplata.rezydencja
    assert rezydencja is not None, "wiersz nierezydenta bez rezydencji"
    return (
        f"  {wyplata.data_wyplaty.isoformat()}  {wyplata.rodzaj:<9} {wyplata.wspolnik}  kraj {rezydencja.kraj}  "
        f"kwota {wyplata.kwota} zł  podatek {wyplata.pit} zł  {uslugi_rezydencja.opis_certyfikatu(rezydencja)}"
    )


def linie_zestawienia(zestawienie: ZestawienieIft) -> tuple[str, ...]:
    """Zestawienie do przepisania we wzorach IFT: wiersze wypłat nierezydentów i pytanie o wypłaty bez
    rezydencji. Ten sam tekst pokazuje CLI, okno i strona. Kwoty pochodzą z wypłat, bez obliczeń w kliencie."""
    rok = zestawienie.rok
    if not (zestawienie.ift1r or zestawienie.ift2r or zestawienie.bez_rezydencji):
        return (
            f"W {rok} r. nie ma wypłat nierezydentom ani wypłat bez wpisanej rezydencji: IFT nie dotyczą tych wypłat.",
        )
    linie: list[str] = []
    if zestawienie.ift1r:
        linie.append(
            f"IFT-1R za {rok} r. (osoba fizyczna nierezydent, art. 42 ust. 2 pkt 2 PIT), do końca lutego; "
            "kwoty do przepisania:"
        )
        linie.extend(_wiersz_nierezydenta(w) for w in zestawienie.ift1r)
    if zestawienie.ift2r:
        linie.append(
            f"IFT-2R za {rok} r. (osoba prawna nierezydent): termin i wzór potwierdź na crd.gov.pl; "
            "kwoty do przepisania:"
        )
        linie.extend(_wiersz_nierezydenta(w) for w in zestawienie.ift2r)
    if zestawienie.bez_rezydencji:
        linie.append(f"Wypłaty bez wpisanej rezydencji w {rok} r. (wpisz: place rezydencja ustaw):")
        linie.extend(
            f"  {w.data_wyplaty.isoformat()}  {w.rodzaj:<9} {w.wspolnik}  kwota {w.kwota} zł  podatek {w.pit} zł"
            for w in zestawienie.bez_rezydencji
        )
    return tuple(linie)
