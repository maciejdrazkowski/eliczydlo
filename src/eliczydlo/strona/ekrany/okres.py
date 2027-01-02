"""Ekran wyboru miesiąca: lista miesięcy pogrupowana po latach, bez menu i bez operacji.

Ekran nic nie liczy. Lata idą od roku rozpoczęcia działalności do bieżącego, a rok z ramy dochodzi,
gdy leży poza tym zakresem.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from eliczydlo.moduly.rdzen import usluga_firma
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.strona.daty import nazwa_miesiaca
from eliczydlo.strona.ekrany import Ekran, WidokEkranu
from eliczydlo.strona.okres import z_miesiacem
from eliczydlo.strona.widok import Grupa, Kolumna, Komorka, Pusto, RodzajKolumny, Tabela, Wiersz

if TYPE_CHECKING:
    from datetime import date

    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu
    from eliczydlo.strona.widok import Komunikat

_MIESIECY_W_ROKU = 12


@dataclass(frozen=True, slots=True)
class DaneOkresu:
    # Dane szablonu `okres.html`; `baza.html` czyta `komunikat`
    komunikat: Komunikat | None
    zdanie: str
    miesiace: Tabela


def widok(k: Kontekst, s: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.przeklad import komunikat_z_odmowy

    miesiac = s.miesiac
    dzis = k.zegar.dzis()
    powrot = dict(s.parametry).get("powrot", "") or "/"
    komunikat = s.komunikat
    try:
        rok_startu = usluga_firma.poczatek_dzialalnosci(k).year
    except Odmowa as odmowa:
        # Bez początku działalności lista ma tylko bieżący rok i rok z ramy, a odmowa idzie na ekran
        rok_startu = dzis.year
        if komunikat is None:
            komunikat = komunikat_z_odmowy(odmowa.opis())
    lata = sorted({*range(min(rok_startu, dzis.year), dzis.year + 1), miesiac.od.year}, reverse=True)
    grupy = tuple(Grupa(klucz=str(rok), nazwa=str(rok), liczba=_MIESIECY_W_ROKU, zwinieta=rok != miesiac.od.year) for rok in lata)
    wiersze = tuple(_wiersz(rok, nr, miesiac, dzis, powrot) for rok in lata for nr in range(1, _MIESIECY_W_ROKU + 1))
    tabela = Tabela(
        id="miesiace",
        podpis="Miesiące",
        kolumny=(
            Kolumna(klucz="miesiac", naglowek="Miesiąc", rodzaj=RodzajKolumny.TEKST),
            Kolumna(klucz="stan", naglowek="Stan", rodzaj=RodzajKolumny.STAN),
        ),
        wiersze=wiersze,
        pusto=Pusto(zdanie="Nie ma miesięcy do wyboru."),
        grupy=grupy,
    )
    return WidokEkranu(
        szablon="ekrany/okres.html",
        dane=DaneOkresu(komunikat=komunikat, zdanie=f"Wybrany miesiąc: {nazwa_miesiaca(miesiac)}.", miesiace=tabela),
    )


def _wiersz(rok: int, nr: int, wybrany: Okres, dzis: date, powrot: str) -> Wiersz:
    miesiac = Okres.miesiac(rok, nr)
    biezacy = (miesiac.od.year, miesiac.od.month) == (dzis.year, dzis.month)
    return Wiersz(
        id=f"{rok:04d}-{nr:02d}",
        adres=z_miesiacem(powrot, miesiac),
        komorki=(Komorka(tekst=nazwa_miesiaca(miesiac)), Komorka(tekst="bieżący" if biezacy else "")),
        grupa=str(rok),
        wybrany=miesiac == wybrany,
    )


EKRAN = Ekran("/okres", "Wybierz miesiąc", (), widok)
