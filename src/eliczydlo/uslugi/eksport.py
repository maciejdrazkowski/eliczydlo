"""Eksport audytowy po każdej mutacji księgi (przeniesione z
`eliczydlo/__main__.py::_eksportuj_po_zmianie`).

`eksportuj_po_zmianie` jest JEDYNYM miejscem składającym eksporty
w jedną operację — wołana z każdej kompozycji w `uslugi.kpir`,
`uslugi.faktury` i `uslugi.ksef`, więc żadna z nich nie może „zapomnieć"
eksportu ani złożyć go inną kolejnością. Rejestr VAT i dziennik zdarzeń
są WSPÓLNE dla obu torów. Tor podatkowy (KPiR albo księgi
rachunkowe) rozgałęzia się po `prowadzi_ksiegi_handlowe(cfg)` (
spółka nie ma `kpir_wpis`, `remanent` ani
`srodek_trwaly` w rozumieniu KPiR, więc `kpir-{rok}.csv`,
`remanenty.csv`, `srodki-trwale.csv` i `zamkniecia.csv` byłyby dla niej
cudzą księgą — dostaje w zamian dziennik księgowań i zestawienie
obrotów i sald swoich okresów obrotowych obejmujących `rok`."""

from __future__ import annotations

import io
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from eliczydlo.bledy import BazaError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core import plik_wyniku
from eliczydlo.core import transakcja as core_transakcja
from eliczydlo.core.pliki import pisarz_csv, zapisz_atomowo

if TYPE_CHECKING:
    from eliczydlo.ksiegi.model import OkresObrotowy
    from eliczydlo.ksiegi.obroty_salda import ZestawienieObrotowISald


def zapisz_wejscie_atomowo(sciezka: Path, zawartosc: bytes) -> None:
    """Bajty wgrane z okna albo strony (potwierdzenie przelewu, PIT-4R, załącznik roczny) zapisuje
    ta usługa, nie adapter: adapter liczy nazwę z SHA-256 i waliduje wejście. Sam zapis nie jest
    audytowany; audyt daje wywołanie domenowe, które idzie zaraz po nim (rejestracja, odnotowanie,
    wpłata). Zapis atomowy, zawsze: ucięty plik o tej samej nazwie nie może zostać uznany za kompletny."""
    zapisz_atomowo(sciezka, zawartosc)


def zalegle_pliki(conn: sqlite3.Connection) -> list[Path]:
    """Ścieżki plików, których zapis nie wyszedł na dysk (`plik_oczekujacy`), w kolejności zapisu."""
    return [Path(wiersz[0]) for wiersz in conn.execute("SELECT sciezka FROM plik_oczekujacy ORDER BY id").fetchall()]


def wiersze_wyniku_zapisu(zapisane: Sequence[object], bledy: Sequence[object]) -> list[str]:
    """Linie wyniku „Zaległe pliki” dla okna i strony. Zdanie o pustej kolejce tylko przy pustych obu listach."""
    if not zapisane and not bledy:
        return ["Nie ma plików czekających na zapis."]
    return [f"Zapisano: {sciezka}." for sciezka in zapisane] + [f"Nie udało się zapisać: {blad}" for blad in bledy]


def ponow_oczekujace_plikow(
    conn: sqlite3.Connection,
) -> tuple[list[Path], list[plik_wyniku.PlikWynikuError]]:
    """Ponawia zapis plików, których wpis w dzienniku jest zapisany, a plik na dysku nie wyszedł.
    Woła to przycisk w oknie i na stronie oraz `plik ponow`. Bajty leżą w `plik_oczekujacy`, więc nic nie
    jest regenerowane."""
    return plik_wyniku.ponow_oczekujace(conn)


def zestawienie_okresu_do_eksportu(
    conn: sqlite3.Connection, okres: "OkresObrotowy", *, eksport_dir: Path
) -> tuple["ZestawienieObrotowISald", Path]:
    """Zrzut obrotów i sald okresu w tej postaci, w jakiej trafia do
    `dane/eksport/`, RAZEM ze ścieżką, pod którą leży — jedyne miejsce,
    w którym stoją oba parametry rozstrzygające o nazwie pliku.

    `na_dzien=None` (czyli `okres.data_do`) i `syntetycznie=True`: zrzut
    audytowy do gita obejmuje CAŁY okres obrotowy i zwija analitykę tą
    samą zasadą co `sprawozdanie`. Nazwę liczy `ksiegi.eksport
    .nazwa_pliku_zestawienia` — nie druga kopia konwencji.

    Zestawienie i ścieżka wychodzą PARĄ, bo `nazwa_pliku_zestawienia`
    niesie oba parametry (`{od}_{na_dzien}`, przyrostek
    `-syntetycznie`): rozdzielenie ich na dwie funkcje pozwoliłoby
    zapisać plik pod nazwą policzoną z innego zestawienia niż zapisane.

    Powstała z: `uslugi.rozliczenie.artefakty_miesiaca`
    przewidywała ścieżkę z WŁASNEJ pary parametrów (`na_dzien` = koniec
    miesiąca, `syntetycznie=False`), więc przewidziana ścieżka nie
    trafiała w zapisany plik NIGDY i krok 7 spółki zawsze mówił „brak
    pliku". Obie strony pytają teraz tę samą funkcję."""
    from eliczydlo.ksiegi import obroty_salda as ksiegi_obroty_salda
    from eliczydlo.ksiegi.eksport import nazwa_pliku_zestawienia

    zestawienie = ksiegi_obroty_salda.zestawienie(
        conn, okres=okres, na_dzien=None, syntetycznie=True
    )
    return zestawienie, eksport_dir / nazwa_pliku_zestawienia(zestawienie)


def eksportuj_po_zmianie(cfg: Konfiguracja, conn: sqlite3.Connection, *lata: int) -> list[Path]:
    """Eksport deterministyczny do `dane/eksport/`, gotowy do commita w
    gicie. Zwraca listę zapisanych plików (wołający — CLI albo GUI —
    decyduje, jak je pokazać użytkownikowi; ta funkcja nic nie drukuje).

    Księga i rejestr VAT powstają dla każdego roku z `lata`, a dziennik zdarzeń raz na cały przebieg, więc
    wołający z kilkoma latami nie dostaje dwóch dzienników.

    Eksport idzie zwykle po zatwierdzeniu zapisu w bazie, więc odmowa w jego trakcie nie znaczy, że nic nie zapisano.
    Wychodzi jako `BazaError`: strona nie pozwala wtedy ponowić operacji z tego samego formularza
    (`web.operacje.jednorazowo`), a odmowy sprzed zapisu zostają zwykłymi odmowami. Zapis plików pod blokadą
    albo bez miejsca to `OSError`, więc też idzie tą drogą."""
    # W cudzej transakcji plik nie powstaje przed commitem: po wycofaniu zostałby z wpisem, którego nie ma w bazie.
    # Akcja rusza po commicie zewnętrznego bloku; tu zwracamy pustą listę, bo pliki jeszcze nie istnieją.
    if core_transakcja.aktywna(conn):
        core_transakcja.po_zatwierdzeniu(conn, lambda: eksportuj_po_zmianie(cfg, conn, *lata))
        return []
    try:
        return _eksportuj_pliki(cfg, conn, *lata)
    except BazaError:
        raise
    except (OSError, RuntimeError, ValueError) as blad:
        raise BazaError(
            f"Eksport plików księgi nie powstał: {blad} Zanim powtórzysz operację, sprawdź, czy jest już zapisana.",
            kod="eksport.po_zapisie",
        ) from blad


def _eksportuj_pliki(cfg: Konfiguracja, conn: sqlite3.Connection, *lata: int) -> list[Path]:
    from eliczydlo.core import eksport as core_eksport
    from eliczydlo.rejestr_vat import eksport as rv_eksport
    from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe

    eksport_dir = cfg.sciezka("eksport")
    unikalne = sorted(set(lata))
    pliki: list[Path] = []
    if prowadzi_ksiegi_handlowe(cfg):
        pliki.extend(_eksportuj_tor_ksiag_handlowych(conn, eksport_dir, unikalne))
    else:
        from eliczydlo.kpir import eksport as kpir_eksport

        for rok in unikalne:
            pliki.extend(kpir_eksport.eksportuj_wszystko(conn, eksport_dir, rok))
    for rok in unikalne:
        pliki.extend(rv_eksport.eksportuj_wszystko(conn, eksport_dir, rok))
    pliki.append(
        core_eksport.eksportuj_dziennik_zdarzen(conn, eksport_dir / "dziennik-zdarzen.jsonl")
    )
    return pliki


def _eksportuj_tor_ksiag_handlowych(
    conn: sqlite3.Connection, eksport_dir: Path, lata: list[int]
) -> list[Path]:
    """Dziennik księgowań i zestawienie obrotów i sald każdego okresu
    obrotowego, który obejmuje choćby jeden dzień któregoś roku z `lata` — odpowiednik
    `kpir_eksport.eksportuj_wszystko` dla toru ksiąg rachunkowych. Okres
    rozliczeniowy spółki nie musi pokrywać się z rokiem kalendarzowym
    (pierwszy okres wolno połączyć z rokiem następnym), więc dopasowanie
    idzie po ZAKRESIE dat okresu, nie po polu `rok` — którego `okres_
    obrotowy` w ogóle nie ma."""
    from eliczydlo.ksiegi import model as ksiegi_model
    from eliczydlo.ksiegi.eksport import eksportuj_zestawienie
    from eliczydlo.uslugi.ksiegi import naglowek_ksiegi

    pliki: list[Path] = []
    for okres in ksiegi_model.okresy(conn):
        if not any(okres.data_od.year <= rok <= okres.data_do.year for rok in lata):
            continue
        pliki.append(
            _eksportuj_dziennik_okresu(
                conn,
                okres,
                eksport_dir
                / f"dziennik-{okres.data_od.isoformat()}_{okres.data_do.isoformat()}.csv",
            )
        )
        zestawienie, sciezka_zestawienia = zestawienie_okresu_do_eksportu(
            conn, okres, eksport_dir=eksport_dir
        )
        naglowek = naglowek_ksiegi(
            conn,
            nazwa_ksiegi="Zestawienie obrotów i sald",
            okres_od=zestawienie.od,
            okres_do=zestawienie.na_dzien,
        )
        pliki.append(eksportuj_zestawienie(zestawienie, sciezka_zestawienia, naglowek))
    return pliki


_POLA_DZIENNIKA: tuple[str, ...] = (
    "numer_dekretu",
    "data_operacji",
    "status",
    "konto",
    "strona",
    "kwota",
    "opis_dekretu",
    "opis_zapisu",
)


def _eksportuj_dziennik_okresu(
    conn: sqlite3.Connection, okres: "OkresObrotowy", sciezka: Path
) -> Path:
    """`dziennik-{od}_{do}.csv` — zapisy wszystkich dekretów okresu w
    kolejności numeru dekretu i pozycji (`ORDER BY` z bazy, bez sortowania
    tutaj) — chronologiczny dziennik księgowań, odpowiednik `kpir-
    {rok}.csv` dla toru ksiąg rachunkowych. Ten sam `lineterminator="\\n"`
    i ta sama kropka dziesiętna co reszta `dane/eksport/`, bo plik stoi w
    tym samym katalogu i ma być czytany tą samą konwencją."""
    from decimal import Decimal

    from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
    from eliczydlo.ksiegi.eksport import wiersze_naglowka
    from eliczydlo.ksiegi.model import z_groszy
    from eliczydlo.uslugi.ksiegi import naglowek_ksiegi

    grosz = Decimal("0.01")
    naglowek = naglowek_ksiegi(
        conn,
        nazwa_ksiegi="Dziennik",
        okres_od=okres.data_od,
        okres_do=okres.data_do,
    )
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    bufor = io.StringIO(newline="")
    writer = pisarz_csv(bufor, lineterminator="\n")
    writer.writerows(wiersze_naglowka(naglowek))
    writer.writerow(_POLA_DZIENNIKA)
    for dekret in ksiegi_dziennik.dekrety_okresu(conn, okres.id):
        for zapis in ksiegi_dziennik.zapisy(conn, dekret["id"]):
            writer.writerow(
                [
                    "" if dekret["nr_w_dzienniku"] is None else dekret["nr_w_dzienniku"],
                    dekret["data_operacji"],
                    dekret["status"],
                    zapis["konto_numer"],
                    zapis["strona"],
                    str(z_groszy(int(zapis["kwota_grosze"])).quantize(grosz)),
                    dekret["opis"],
                    "" if zapis["opis"] is None else zapis["opis"],
                ]
            )
    zapisz_atomowo(sciezka, bufor.getvalue().encode("utf-8"))
    return sciezka
