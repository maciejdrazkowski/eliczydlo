"""Eksport terminów podmiotu do pliku iCalendar (.ics) dla okresu.

Jedna funkcja dla trzech powłok: wiersz poleceń (`rozliczenie
kalendarz`), okno i strona wołają `zapisz_kalendarz` (reguła twarda
4). Program zbiera terminy, buduje plik i zapisuje go na dysku
właściciela; niczego nie wysyła, bazy nie mutuje i do
`dziennik_zdarzen` nie pisze, tak samo jak pliki PIT-36L XML i KEDU.

Terminy bierze z `uslugi.skrzynka.terminy_podmiotu`, czyli z
DOKŁADNIE tej samej funkcji, co Skrzynka pracy i Pulpit. Ten moduł
nie zna zestawu reguł i nie ma prawa go znać: które reguły dotyczą
podmiotu (status VAT w okresie, kartoteka CIT, lata ze znacznikiem TP,
terminy roczne zależne od „dziś”) rozstrzyga tamta funkcja. Druga
kopia tego wyboru rozjechałaby się z ekranami przy pierwszej poprawce
reguł, a właściciel zobaczyłby w kalendarzu termin, którego Skrzynka
już nie pokazuje (albo odwrotnie)."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import po_zatwierdzeniu, transakcja
from eliczydlo.terminarz import ics as terminarz_ics
from eliczydlo.terminarz.model import Termin
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "KalendarzIcs",
    "opis_wyniku",
    "sciezka_pliku",
    "terminy_w_okresie",
    "zapisz_kalendarz",
]

#: Zdanie pod wynikiem w konsoli, oknie i na stronie.
ZDANIE_IMPORTU = (
    "Plik importuje się do kalendarza (Outlook, Google Calendar, telefon). "
    "Program niczego nie wysyła."
)

#: Data z formularza i wiersza poleceń: wyłącznie RRRR-MM-DD. Wąski
#: wzorzec zamiast samego `date.fromisoformat`, bo ten przyjmuje też
#: postać podstawową (20261231) i tygodniową (2026-W01-1), a komunikat
#: o odmowie obiecuje jeden format.
_NAPIS_DATY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class KalendarzIcs:
    """Wynik `zapisz_kalendarz`: okres, zapisany plik, jego SHA-256 i
    identyfikatory wydarzeń (do dopasowania wpisu w kalendarzu po
    `UID`). Wynik wraca przez łącze zdalne do okna, więc jest w
    rejestrze dataclass kodeka."""

    od: date
    do: date
    sciezka: Path
    sha256: str
    liczba_wydarzen: int
    uids: tuple[str, ...]


def terminy_w_okresie(
    cfg: Konfiguracja, conn: sqlite3.Connection, od: date, do: date
) -> tuple[Termin, ...]:
    """WSZYSTKIE terminy podmiotu o dacie efektywnej w `[od, do]`,
    posortowane po `data`, potem po `opis`.

    `terminy_podmiotu(cfg, conn, dzien)` daje na jeden dzień
    NAJBLIŻSZE nieminione wystąpienie każdej reguły, a nie wszystkie
    wystąpienia okresu. Zamiast pisać tu drugi zestaw reguł (i drugi
    wybór, które dotyczą podmiotu), pętla PRÓBKUJE tamtą funkcję po
    kolejnych dniach i zbiera to, co widzi:

    1. `dzien = od`; `terminy = terminy_podmiotu(cfg, conn, dzien)`;
       do wyniku idą te z `data <= do`, bez powtórzeń po kluczu
       `(data_ustawowa, opis)`;
    2. gdy lista pusta albo `min(t.data)` już przekracza `do`, koniec;
    3. inaczej `dzien = min(t.data) + 1 dzień` i wróć do 1.

    Dlaczego nic nie ucieka: w dniu, w którym pętla staje, termin
    okresu jest „najbliższym” SWEJ reguły (pierwsze nieminione
    wystąpienie liczone od tego dnia), więc jest na liście dokładnie
    wtedy, gdy jego data jeszcze nie minęła. Skok o dzień DALEJ niż
    najbliższa data oznacza, że żadna reguła nie pokazuje drugi raz
    tego samego wystąpienia (wystąpienie z datą równą dniu startu
    nadal by było „nieminione”, więc bez `+ 1` pętla stałaby w
    miejscu); a deduplikacja po `(data_ustawowa, opis)` zbiera
    terminy jednorazowe (spis z natury), które zostają na liście w
    każdym kolejnym dniu aż do swojej daty.

    Koszt to kilka wywołań `terminy_podmiotu` na miesiąc okresu, nie
    na dzień. Funkcja bazy nie mutuje."""
    zebrane: dict[tuple[date, str], Termin] = {}
    dzien = od
    while True:
        terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzien)
        if not terminy:
            break
        najblizsza = min(t.data for t in terminy)
        for termin in terminy:
            if termin.data <= do and (termin.data_ustawowa, termin.opis) not in zebrane:
                zebrane[(termin.data_ustawowa, termin.opis)] = termin
        if najblizsza > do:
            break
        dzien = najblizsza + timedelta(days=1)
    return tuple(sorted(zebrane.values(), key=lambda t: (t.data, t.opis)))


def sciezka_pliku(cfg: Konfiguracja, od: date, do: date) -> Path:
    """Miejsce pliku dla okresu: `20_BIEZACE/<rok od>/kalendarz/
    terminy-<od>_<do>.ics`, ten sam katalog dokumentów właściciela, co
    pliki PIT-36L XML i KEDU. Rok bierze się z początku okresu, więc
    okres przypadający na przełomie lat ma jeden plik w roku, w którym
    się zaczyna. Kolejny eksport tego samego okresu nadpisuje plik."""
    return (
        cfg.sciezka("biezace")
        / str(od.year)
        / "kalendarz"
        / f"terminy-{od.isoformat()}_{do.isoformat()}.ics"
    )


def _data_z_tekstu(napis: str, pole: str) -> date:
    """Data z napisu RRRR-MM-DD; inny napis to `ValueError` z nazwą
    pola, złym napisem i oczekiwanym formatem."""
    if _NAPIS_DATY.match(napis):
        try:
            return date.fromisoformat(napis)
        except ValueError:
            pass
    raise ValueError(
        f"{pole}: napis {napis!r} nie jest datą; oczekiwany format RRRR-MM-DD."
    )


def _szczegoly(termin: Termin) -> str:
    """Opis szczegółowy wydarzenia: data ustawowa, gdy termin został
    przesunięty na dzień roboczy, i zdanie o źródle terminu."""
    linie = []
    if termin.data_ustawowa != termin.data:
        linie.append(
            f"Data ustawowa {termin.data_ustawowa.isoformat()}; termin przypadał w dzień "
            f"wolny i przesunął się na najbliższy dzień roboczy {termin.data.isoformat()}."
        )
    linie.append("Termin liczy program eLiczydło ze Skrzynki pracy.")
    return "\n".join(linie)


def _odmien(liczba: int) -> str:
    """Forma rzeczownika po liczbie: 1 wydarzenie, 2 wydarzenia,
    5 wydarzeń."""
    if liczba == 1:
        return "wydarzenie"
    if 2 <= liczba % 10 <= 4 and not 12 <= liczba % 100 <= 14:
        return "wydarzenia"
    return "wydarzeń"


def zapisz_kalendarz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    od_tekst: str,
    do_tekst: str,
    *,
    kontekst: Kontekst,
    wytworzone: datetime | None = None,
) -> KalendarzIcs:
    """Plik iCalendar z terminami podmiotu od `od_tekst` do `do_tekst`
    (RRR-MM-DD), zapisany pod `sciezka_pliku`.

    Odmawia (`ValueError`) bez pliku: napis nie jest datą w formacie
    RRRR-MM-DD albo `od` jest późniejszy niż `do`. Terminy zbiera
    `terminy_w_okresie`, zdarzenia buduje `terminarz.ics.buduj`;
    `wytworzone` (moment `DTSTAMP`) domyślnie to teraz w UTC, a testy
    podają własny, żeby plik był porównywalny.

    Zapis idzie przez plik tymczasowy i `os.replace`, więc przerwany
    zapis nie zostawia uciętego pliku; przy każdym błędzie plik
    tymczasowy znika, a wyjątek leci dalej. `sha256` liczy się z tych
    samych bajtów, które trafiają na dysk. Kontekst jest wymagany, bo
    eksport zostawia wpis `kalendarz_zapisany` w dzienniku zdarzeń, tak
    samo jak eksport sprawozdania: plik na dysku jest dowodem, a wpis
    mówi, kiedy i po co go zapisano. Sam plik idzie przez
    `po_zatwierdzeniu`, więc nieudany wpis nie zostawia dokumentu, o
    którym baza nic nie wie."""

    od = _data_z_tekstu(od_tekst, "od")
    do = _data_z_tekstu(do_tekst, "do")
    if od > do:
        raise ValueError(
            f"Początek okresu {od.isoformat()} jest późniejszy niż koniec "
            f"{do.isoformat()}: okres musi zaczynać się nie później, niż się kończy."
        )
    with operacja(conn, kontekst):
        terminy = terminy_w_okresie(cfg, conn, od, do)
        wydarzenia = tuple(
            terminarz_ics.Wydarzenie(
                uid=terminarz_ics.uid_dla(termin),
                data=termin.data,
                opis=termin.opis,
                opis_szczegolowy=_szczegoly(termin),
            )
            for termin in terminy
        )
        moment = wytworzone if wytworzone is not None else datetime.now(UTC)
        zawartosc = terminarz_ics.buduj(wydarzenia, wytworzone=moment)
        sciezka = sciezka_pliku(cfg, od, do)
        poprzedni: dict[str, object] | None = None
        if sciezka.exists():
            stan = sciezka.stat()
            poprzedni = {
                "rozmiar_bajtow": stan.st_size,
                "zmodyfikowany": datetime.fromtimestamp(
                    stan.st_mtime, tz=UTC
                ).isoformat(),
            }
        with transakcja(conn):
            core_dziennik.zapisz(
                conn,
                "kalendarz_zapisany",
                "kalendarz",
                dane_przed=poprzedni,
                dane_po={
                    "sciezka": str(sciezka),
                    "od": od.isoformat(),
                    "do": do.isoformat(),
                    "liczba_wydarzen": len(wydarzenia),
                    "sha256": hashlib.sha256(zawartosc).hexdigest(),
                    "nadpisanie": poprzedni is not None,
                },
            )
            po_zatwierdzeniu(conn, lambda: _zapisz(sciezka, zawartosc))
    return KalendarzIcs(
        od=od,
        do=do,
        sciezka=sciezka,
        sha256=hashlib.sha256(zawartosc).hexdigest(),
        liczba_wydarzen=len(wydarzenia),
        uids=tuple(w.uid for w in wydarzenia),
    )


def _zapisz(sciezka: Path, zawartosc: bytes) -> None:
    """Zapis atomowy: najpierw plik tymczasowy obok celu, potem
    `os.replace` (na tym samym systemie plików jest atomowy)."""
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    tymczasowy = sciezka.with_name(sciezka.name + ".tmp")
    try:
        tymczasowy.write_bytes(zawartosc)
        os.replace(tymczasowy, sciezka)
    except BaseException:
        with contextlib.suppress(OSError):
            tymczasowy.unlink(missing_ok=True)
        raise


def opis_wyniku(wynik: KalendarzIcs) -> str:
    """Tekst po zapisie, ten sam dla konsoli, okna i strony (bez
    końcowego znaku nowej linii)."""
    return "\n".join(
        (
            f"Terminy {wynik.od.isoformat()} do {wynik.do.isoformat()}: "
            f"{wynik.liczba_wydarzen} {_odmien(wynik.liczba_wydarzen)} w pliku iCalendar.",
            f"Zapisano: {wynik.sciezka}",
            f"SHA-256: {wynik.sha256}",
            ZDANIE_IMPORTU,
        )
    )
