"""Kompozycje modułu `bank` + eksport audytowy.

Dlaczego osobno od `uslugi.eksport.eksportuj_po_zmianie`: tamta funkcja
składa eksporty **księgi** (KPIR, rejestry VAT, dziennik zdarzeń) i jest
wołana po każdej mutacji księgi. Wyciąg bankowy nie jest dowodem
księgowym i `bank` nie pisze do KPIR poza różnicą kursową (art. 24c, `kpir/roznice_kursowe.py`). Import wyciągu
nie jest mutacją księgi i nie przepisuje `kpir-2026.csv`; zapis różnicy kursowej tak (patrz `zatwierdz_dopasowanie`).

Zasada zostaje jednak ta sama: `wyciagi-{rok}.csv` jest w liście
eksportów audytowych, więc **żadna mutacja tabeli
`wyciag_pozycja` nie kończy się bez regeneracji tego pliku.** Trzymają to
funkcje w tym module, a nie dyscyplina wywołań w CLI — dokładnie tak jak
`uslugi.eksport` trzyma eksport księgi po każdej jej mutacji.

## Kartoteka rachunków bankowych (`dodaj_rachunek`/`ustaw_rachunek_domyslny`/
## `dezaktywuj_rachunek`/`wiersze_rachunkow`)

Osobna sprawa od importu wyciągów: `rachunek_bankowy` (migracja 0026)
nie jest dowodem księgowym i nie ma audytowego eksportu CSV, więc te funkcje NIE kończą
się `eksportuj_wyciagi` — inaczej niż `importuj_*_i_eksportuj`/
`dopasuj_i_eksportuj` wyżej. Trzy mutujące (`dodaj_rachunek`,
`ustaw_rachunek_domyslny`, `dezaktywuj_rachunek`) mają za to dziennik
zdarzeń: wzorzec zapożyczony z `uslugi.kontrahenci.
sprawdz_rachunek_i_zapisz` (jedyna dziś funkcja w `uslugi/` piszą do
podobnej kartoteki-dowodu). Sama mechanika zapisu i walidacja IBAN
mieszkają w `bank.rachunki` — ten moduł tylko okleja ją kopertą
(`operacja`) i śladem (`dziennik.zapisz`). `wiersze_rachunkow` jest
czystym ODCZYTEM (lista dla ekranu Rachunki bankowe) — nie przyjmuje `Kontekst`, nie
wchodzi w `operacja`, tak jak `nierozliczone_pozycje` wyżej.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING
from eliczydlo.bank.reguly import PominietaPozycja, PropozycjaWpisu, Regula
from eliczydlo.bank.salda import RozjazdSalda
from eliczydlo.bledy import BankError, BladProgramuError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.core.transakcja import aktywna as transakcja_aktywna
from eliczydlo.core.transakcja import po_wycofaniu, po_zatwierdzeniu, transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir.roznice_kursowe import WierszDoPoprawy as WierszDoPoprawy
from eliczydlo.uslugi.wejscie import operacja

if TYPE_CHECKING:
    # Import tylko dla adnotacji. W czasie działania `bank.dopasowanie`
    # jest wciąż importowany leniwie wewnątrz funkcji (patrz
    # `dopasuj_i_eksportuj`) — ten warunek niczego w tym nie zmienia.
    from eliczydlo.bank.dopasowanie import (
        ParaBezRoznicyKursowej,
        ZaplataBezZnacznikaMpp,
        PozycjaNierozliczona,
        WierszDoPrzejrzenia,
        ZaplataBezDatyZlecenia,
    )
    from eliczydlo.bank.model import WyciagBankowy


_LOG = logging.getLogger(__name__)


def _lata_w_wyciagach(conn: sqlite3.Connection) -> list[int]:
    """Lata obecne w `wyciag_pozycja` — eksport regenerujemy dla każdego
    z nich, bo jeden plik wyciągu potrafi obejmować przełom roku."""
    rows = conn.execute(
        "SELECT DISTINCT substr(data_waluty, 1, 4) FROM wyciag_pozycja"
    ).fetchall()
    return sorted(int(r[0]) for r in rows if r[0])


def eksportuj_wyciagi(
    cfg: Konfiguracja, conn: sqlite3.Connection, lata: set[int] | None = None
) -> list[Path]:
    """Regeneruje `dane/eksport/wyciagi-{rok}.csv` dla każdego roku
    obecnego w bazie, a gdy podano `lata`, tylko dla tych ze zbioru. Pusty zbiór nie pisze nic.
    Nic nie drukuje — wołający decyduje, jak pokazać listę plików."""
    from eliczydlo.bank import eksport as bank_eksport

    eksport_dir = cfg.sciezka("eksport")
    return [
        bank_eksport.eksportuj_wyciagi(conn, rok, eksport_dir / f"wyciagi-{rok}.csv")
        for rok in _lata_w_wyciagach(conn)
        if lata is None or rok in lata
    ]


def _lata_pozycji(conn: sqlite3.Connection, pozycje: Iterable[int]) -> set[int]:
    """Lata `data_waluty` podanych pozycji wyciągu: po zmianie pozycji przepisuje się tylko ich plik wyciągu."""
    ids = tuple(pozycje)
    if not ids:
        return set()
    znaki = ",".join("?" * len(ids))
    wiersze = conn.execute(
        f"SELECT DISTINCT substr(data_waluty, 1, 4) FROM wyciag_pozycja WHERE id IN ({znaki})", ids
    ).fetchall()
    return {int(r[0]) for r in wiersze if r[0]}


@dataclass(frozen=True)
class WynikImportu:
    zaimportowane: tuple[int, ...]  # id nowych wierszy `wyciag_pozycja`
    pominiete_duplikaty: int
    liczba_pozycji: int
    eksport: list[Path]
    # Błąd eksportu po udanym zapisie: zapis jest w bazie, więc nie jest to wyjątek (patrz `_eksportuj_po_zapisie`).
    ostrzezenie_eksportu: str | None = None
    # Pozycje bez salda, które wyglądają jak wiersz z drugiego źródła (CSV albo MT940): program je importuje.
    mozliwe_duplikaty: int = 0


PREFIKS_BLEDU_EKSPORTU = "Zapis jest w bazie, ale "


def czy_blad_eksportu(zdanie: str) -> bool:
    """Czy ostrzeżenie dotyczy pliku, który nie powstał po zapisie (a nie reguły rozstrzygnięcia). Okno rozdziela je po tym."""
    return zdanie.startswith(PREFIKS_BLEDU_EKSPORTU)


def _eksport_po_zapisie_plikow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    lata_kpir: tuple[int, ...],
    *,
    wyciagi: bool,
    lata_wyciagow: set[int] | None,
) -> tuple[list[Path], list[str]]:
    """Każdy plik eksportu ma własną próbę: zablokowany `wyciagi-RRRR.csv` w arkuszu nie zatrzymuje `kpir-RRRR.csv`
    i odwrotnie. Zwraca pliki, które powstały, i zdania o tych, które nie powstały."""
    from eliczydlo.uslugi.eksport import eksportuj_po_zmianie

    pliki: list[Path] = []
    ostrzezenia: list[str] = []
    if wyciagi:
        try:
            pliki += eksportuj_wyciagi(cfg, conn, lata=lata_wyciagow)
        except Exception as blad:  # noqa: BLE001 — zapis jest w bazie, błąd pliku idzie do ostrzeżenia
            ostrzezenia.append(
                f"{PREFIKS_BLEDU_EKSPORTU}plik wyciągów nie powstał: {blad}. Uruchom `bank eksportuj`, gdy problem zniknie."
            )
    for rok in lata_kpir:
        try:
            pliki += eksportuj_po_zmianie(cfg, conn, rok)
        except Exception as blad:  # noqa: BLE001 — jak wyżej, dla każdego roku osobno
            ostrzezenia.append(
                f"{PREFIKS_BLEDU_EKSPORTU}plik KPiR za {rok} nie powstał: {blad}. "
                f"Uruchom `kpir eksportuj ksiega --rok {rok}`, gdy problem zniknie."
            )
    return pliki, ostrzezenia


def eksportuj_po_zapisie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    lata_kpir: tuple[int, ...] = (),
    *,
    wyciagi: bool = True,
    lata_wyciagow: set[int] | None = None,
) -> tuple[list[Path], str | None]:
    """Regeneruje pliki eksportu po zapisie: wyciągi (gdy zapis je zmienia) i lata KPiR, których dotyczy zapis.

    W bloku transakcji pliki idą dopiero po commicie bloku zewnętrznego (`core.transakcja`), więc nie zostają po
    cofnięciu zapisu; wołający w takim bloku nie dostaje zdania, bo commit jest po jego stronie, a zdanie idzie do logu.
    Poza blokiem idzie od razu. Błąd pliku nie cofa zapisu, który już jest w bazie, i nie leci wyjątkiem: wraca jako
    ostrzeżenie."""
    if transakcja_aktywna(conn):

        def _po_commicie() -> None:
            _pliki, ostrzezenia = _eksport_po_zapisie_plikow(
                cfg, conn, lata_kpir, wyciagi=wyciagi, lata_wyciagow=lata_wyciagow
            )
            for zdanie in ostrzezenia:
                _LOG.warning("%s", zdanie)

        po_zatwierdzeniu(conn, _po_commicie)
        return [], None
    pliki, ostrzezenia = _eksport_po_zapisie_plikow(
        cfg, conn, lata_kpir, wyciagi=wyciagi, lata_wyciagow=lata_wyciagow
    )
    return pliki, " ".join(ostrzezenia) or None


def _z_kopii(conn: sqlite3.Connection, kopia: Path, importuj: Callable[[], WynikImportu]) -> WynikImportu:
    """Import z kopią oryginału wyciągu z uploadu (na serwerze to jedyna kopia). Kopia zostaje tylko razem z importem:
    po wycofaniu transakcji zewnętrznej (`po_wycofaniu`) albo po nieudanym imporcie znika, żeby na dysku nie został
    wyciąg, którego nie ma w bazie."""
    po_wycofaniu(conn, lambda _awaria: kopia.unlink(missing_ok=True))
    try:
        return importuj()
    except BaseException:
        kopia.unlink(missing_ok=True)
        raise


def _wynik_po_imporcie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    zaimportowane: tuple[int, ...],
    pominiete_duplikaty: int,
    liczba_pozycji: int,
    mozliwe_duplikaty: int,
) -> WynikImportu:
    eksport, ostrzezenie = eksportuj_po_zapisie(cfg, conn, lata_wyciagow=_lata_pozycji(conn, zaimportowane))
    return WynikImportu(
        zaimportowane=zaimportowane,
        pominiete_duplikaty=pominiete_duplikaty,
        liczba_pozycji=liczba_pozycji,
        eksport=eksport,
        ostrzezenie_eksportu=ostrzezenie,
        mozliwe_duplikaty=mozliwe_duplikaty,
    )


def sprawdz_walute_wyciagu(conn: sqlite3.Connection, wyciag: "WyciagBankowy") -> None:
    """Waluta salda w pliku MT940 musi być walutą rachunku z kartoteki. Rachunek bez waluty
    w kartotece nie daje porównania, bo program nie zgaduje PLN. Rozjazd odmawia importu
    przed zapisem, zanim kwoty w euro trafią do dopasowania z fakturami w złotych."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    if wyciag.waluta is None:
        return
    znana = bank_dopasowanie.waluta_wyciagu(conn, wyciag.rachunek_wlasny)
    if znana is not None and znana != wyciag.waluta:
        raise NieprawidloweDaneError(
            f"Wyciąg w walucie {wyciag.waluta} dla rachunku {wyciag.rachunek_wlasny}, "
            f"a w kartotece rachunek ma walutę {znana}. Plik nie został zaimportowany: "
            "popraw walutę rachunku w kartotece (zmiana jest możliwa, gdy rachunek nie ma jeszcze pozycji ani wyciągu) "
            "albo wybierz właściwy wyciąg.",
            kod="bank.waluta_rachunku",
        )


def importuj_mt940_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sciezka_pliku: Path,
    *,
    kontekst: Kontekst,
    kopia: bool = False,
) -> WynikImportu:
    """Import MT940 z regeneracją eksportu. `kopia=True`: plik to kopia z uploadu (strona, okno zdalne), którą
    import sprząta po nieudanym imporcie albo po wycofaniu transakcji zewnętrznej (`_z_kopii`)."""
    if not kopia:
        return _importuj_mt940(cfg, conn, sciezka_pliku, kontekst=kontekst)
    return _z_kopii(conn, sciezka_pliku, lambda: _importuj_mt940(cfg, conn, sciezka_pliku, kontekst=kontekst))


def _importuj_mt940(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sciezka_pliku: Path,
    *,
    kontekst: Kontekst,
) -> WynikImportu:
    """Parsuje plik MT940 i importuje pozycje idempotentnie, po czym
    regeneruje eksport wyciągów.

    Rachunek własny bierze się z pola `:25:` wyciągu — parser podnosi
    `NieprawidloweDaneError` z kodem `bank.mt940_parsing`, gdy go brak,
    zamiast zgadywać.

    Parser zwraca CAŁE wyciągi (`bank.mt940.parsuj_wyciagi`, migracja
    0059), więc import jednego pliku to jedna transakcja: pozycje, wiersze
    wyciągów z saldami i wiązanie pozycji z wyciągiem — awaria w połowie
    nie zostawia pozycji bez `wyciag_id`. Zgodność sald jednego pliku
    sprawdza parser przed zapisem (`bank.mt940_saldo`), a ciąg sald między
    wyciągami liczy `bank.salda` nad całą bazą."""
    from eliczydlo.bank import model as bank_model, mt940

    with operacja(conn, kontekst):
        with transakcja(conn):
            wyciagi = mt940.parsuj_wyciagi(
                sciezka_pliku.read_bytes(), zrodlo_pliku=sciezka_pliku.name
            )
            for wyciag in wyciagi:
                sprawdz_walute_wyciagu(conn, wyciag)
            pozycje = [p for wyciag in wyciagi for p in wyciag.pozycje]
            raport = bank_model.importuj(conn, pozycje)
            bank_model.zapisz_wyciagi(conn, wyciagi)
    return _wynik_po_imporcie(
        cfg,
        conn,
        zaimportowane=raport.zaimportowane,
        pominiete_duplikaty=raport.pominiete_duplikaty,
        liczba_pozycji=raport.liczba_pozycji,
        mozliwe_duplikaty=raport.mozliwe_duplikaty,
    )


def importuj_csv_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sciezka_pliku: Path,
    *,
    kontekst: Kontekst,
    rachunek_wlasny: str | None = None,
    kopia: bool = False,
) -> WynikImportu:
    """Import CSV z regeneracją eksportu; `kopia` jak w `importuj_mt940_i_eksportuj`."""
    if not kopia:
        return _importuj_csv(cfg, conn, sciezka_pliku, kontekst=kontekst, rachunek_wlasny=rachunek_wlasny)
    return _z_kopii(
        conn,
        sciezka_pliku,
        lambda: _importuj_csv(cfg, conn, sciezka_pliku, kontekst=kontekst, rachunek_wlasny=rachunek_wlasny),
    )


def _importuj_csv(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sciezka_pliku: Path,
    *,
    kontekst: Kontekst,
    rachunek_wlasny: str | None = None,
) -> WynikImportu:
    """Jak wyżej, dla wyciągu w CSV. Profil kolumn bierze się z `[bank_csv]` w config.toml,
    a bez tej sekcji z profilu domyślnego; `rachunek_wlasny` uzupełnia numer rachunku, gdy
    profil nie ma kolumny z nim."""
    from eliczydlo.bank import csv_import, model as bank_model, rachunki

    profil = csv_import.profil_z_sekcji(cfg.bank_csv_sekcja)
    if rachunek_wlasny:
        rachunek_wlasny = rachunki.znormalizuj_rachunek_wlasny(rachunek_wlasny)
        rachunki.waliduj_iban(rachunek_wlasny)

    with operacja(conn, kontekst):
        pozycje = csv_import.parsuj(
            sciezka_pliku.read_bytes(),
            zrodlo_pliku=sciezka_pliku.name,
            profil=profil,
            rachunek_wlasny_domyslny=rachunek_wlasny,
        )
        raport = bank_model.importuj(conn, pozycje)
    return _wynik_po_imporcie(
        cfg,
        conn,
        zaimportowane=raport.zaimportowane,
        pominiete_duplikaty=raport.pominiete_duplikaty,
        liczba_pozycji=raport.liczba_pozycji,
        mozliwe_duplikaty=raport.mozliwe_duplikaty,
    )


@dataclass(frozen=True)
class WynikDopasowania:
    dopasowane_automatycznie: tuple[int, ...]  # id dopasowanych pozycji wyciągu
    do_przejrzenia: list[WierszDoPrzejrzenia]
    eksport: list[Path]
    ostrzezenia: tuple[str, ...] = ()  # wypłaty z rachunku walutowego przypisane automatycznie, patrz `RaportDopasowania`


def nierozliczone_pozycje(conn: sqlite3.Connection, okres: str) -> tuple["PozycjaNierozliczona", ...]:
    """Czysty ODCZYT dla ekranów, które mają tylko POKAZAĆ liczbę/listę
    nierozliczonych pozycji wyciągu w danym miesiącu (`okres`, format
    'RRRR-MM') — np. krok "Bank" procesu rozliczenia miesiąca. Nic nie
    zapisuje do bazy, więc — w odróżnieniu od `dopasuj_i_eksportuj`
    poniżej — nie przyjmuje `Kontekst`/nie wchodzi w `operacja`.

    Jedyna dziś funkcja licząca to samo, `bank.dopasowanie.dopasuj_wszystkie`,
    MUTUJE (zapisuje 'pewne' dopasowania) — nie wolno jej wołać przy
    rysowaniu ekranu. Ta funkcja deleguje do
    `bank.dopasowanie.pozycje_nierozliczone`, która współdzieli z
    `dopasuj_wszystkie` sam SELECT "co jest nierozliczone", ale nigdy nie
    zapisuje wyniku."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    return bank_dopasowanie.pozycje_nierozliczone(conn, okres=okres)


def zaplaty_bez_daty_zlecenia(conn: sqlite3.Connection) -> tuple["ZaplataBezDatyZlecenia", ...]:
    """Czysty ODCZYT dla okna, strony i `bank bez-daty-zlecenia`: zapłaty za faktury zakupu bez daty zlecenia
    przelewu. Nic nie zapisuje, więc nie przyjmuje `Kontekst`. Datę ustawia `ustaw_date_zlecenia`."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    return bank_dopasowanie.zaplaty_bez_daty_zlecenia(conn)


def dopasuj_i_eksportuj(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> WynikDopasowania:
    """Dopasowuje płatności do faktur i regeneruje eksport.

    Dopasowanie zapisuje FK w `wyciag_pozycja`, więc jest mutacją tej
    tabeli — eksport idzie po niej z tego samego powodu co po imporcie."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    with operacja(conn, kontekst):
        raport = bank_dopasowanie.dopasuj_wszystkie(conn, roznica_w_kpir=cfg.rodzaj_ksiegi == "kpir")
        wyciagi_pozycji = (*raport.dopasowane_automatycznie, *(w.pozycja_id for w in raport.do_przejrzenia))
        eksport, ostrzezenie = eksportuj_po_zapisie(cfg, conn, lata_wyciagow=_lata_pozycji(conn, wyciagi_pozycji))
        return WynikDopasowania(
            dopasowane_automatycznie=raport.dopasowane_automatycznie,
            do_przejrzenia=list(raport.do_przejrzenia),
            eksport=eksport,
            ostrzezenia=(*raport.ostrzezenia, *_dopisz(ostrzezenie)),
        )


def _dopisz(ostrzezenie: str | None) -> tuple[str, ...]:
    return (ostrzezenie,) if ostrzezenie else ()


def zdanie_o_mozliwych_duplikatach(liczba: int) -> str:
    """Zdanie dla CLI, okna i strony: pozycje zaimportowane mimo wiersza z drugiego źródła o tej samej dacie, rachunku
    i kwocie, którego saldo nie zgadza się albo go brak."""
    return (
        f"{liczba} pozycji ma w bazie wiersz z drugiego źródła o tej samej dacie, rachunku i kwocie, "
        "ale bez zgodnego salda. Zaimportowano je jako nowe operacje; sprawdź, czy to nie ten sam przelew z CSV i MT940."
    )


def _eksport_po_zmianie_pozycji(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int
) -> tuple[list[Path], str | None]:
    """Eksport po zapisie przypisania pozycji: wyciągi, a przy różnicy kursowej (art. 24c) też rok wpisu KPiR,
    żeby `kpir-RRRR.csv` pokazywał to, co jest w bazie. Wspólne dla rozstrzygnięcia i uzupełnienia różnicy."""
    return eksportuj_po_zapisie(
        cfg,
        conn,
        tuple(_lata_roznicy_kursowej(conn, pozycja_id)),
        lata_wyciagow=_lata_pozycji(conn, (pozycja_id,)),
    )


@dataclass(frozen=True)
class WynikRozstrzygniecia:
    """Wynik rozstrzygnięcia pozycji: pliki po eksporcie i to, co człowiek ma zobaczyć."""

    eksport: list[Path]  # pliki wyciągów po regeneracji; przy różnicy kursowej też `kpir-RRRR.csv`
    uwagi: str  # dopiski kontroli zakupu (art. 108g, 105a) dla wskazanej faktury; "" gdy nie ma czego pokazać
    ostrzezenia: list[str]  # rozchód z rachunku walutowego, patrz `bank.dopasowanie.zatwierdz_dopasowanie`


def rozstrzygnij_bez_eksportu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    faktura_id: int,
    typ: str,
    kontekst: Kontekst,
    kurs_platnosci: Decimal | None = None,
    zaplata_mpp: bool | None = None,
    kwota_waluty: Decimal | None = None,
    data_zlecenia: date | None = None,
    zgoda_na_nadplate: bool = False,
    potwierdz_srodek_trwaly: bool = False,
) -> tuple[str, tuple[str, ...]]:
    """Rozstrzyga pozycję wyciągu do wskazanej faktury i zwraca (uwagi, ostrzeżenia), bez eksportu plików.

    Zapisuje przypisanie pozycji do faktury, a przy różnicy kursowej (art. 24c) również różnicę i wpis KPiR,
    w jednej operacji. Nie eksportuje plików: lata do eksportu daje `_lata_roznicy_kursowej(conn, pozycja_id)`,
    a eksport robi `zatwierdz_dopasowanie` po tej funkcji, żeby błąd pliku po zapisie nie cofał przypisania."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie
    from eliczydlo.uslugi import kpir as uslugi_kpir

    with operacja(conn, kontekst):
        ostrzezenia = bank_dopasowanie.zatwierdz_dopasowanie(
            conn,
            pozycja_id,
            faktura_id=faktura_id,
            typ=typ,
            kurs_platnosci=kurs_platnosci,
            zaplata_mpp=zaplata_mpp,
            kwota_waluty=kwota_waluty,
            roznica_w_kpir=cfg.rodzaj_ksiegi == "kpir",
            # Bramka końca działalności przy wpisie różnicy kursowej: odmowa cofa całe przypisanie.
            bramka_daty_kpir=lambda dzien: uslugi_kpir.wymagaj_przed_zakonczeniem(cfg, conn, dzien),
            data_zlecenia=data_zlecenia,
            zgoda_na_nadplate=zgoda_na_nadplate,
            potwierdz_srodek_trwaly=potwierdz_srodek_trwaly,
        )
        uwagi = (
            bank_dopasowanie.uwagi_zakupu_przy_rozstrzygnieciu(conn, pozycja_id, faktura_id)
            if typ == "zakup"
            else ""
        )
    return uwagi, tuple(ostrzezenia)


def zatwierdz_dopasowanie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    faktura_id: int,
    typ: str,
    kontekst: Kontekst,
    kurs_platnosci: Decimal | None = None,
    zaplata_mpp: bool | None = None,
    kwota_waluty: Decimal | None = None,
    data_zlecenia: date | None = None,
    zgoda_na_nadplate: bool = False,
    potwierdz_srodek_trwaly: bool = False,
) -> WynikRozstrzygniecia:
    """Rozstrzyga JEDNĄ niepewną pozycję (`WierszDoPrzejrzenia`) do
    KONKRETNEGO kandydata wskazanego przez użytkownika — ekran
    Bank/CLI `bank rozstrzygnij --pozycja ... --faktura-sprzedaz/-zakup
    ...` wołają to, nie `bank.dopasowanie.zatwierdz_dopasowanie`
    bezpośrednio, dokładnie tak jak `dopasuj_i_eksportuj` opakowuje
    `dopasuj_wszystkie`.

    Mutuje `wyciag_pozycja` (FK + `pewnosc_dopasowania`), więc — jak
    każda mutacja tej tabeli w tym module — kończy się regeneracją
    `wyciagi-{rok}.csv` (kolumny `faktura_*_id`/`pewnosc_dopasowania`
    są w eksporcie).

    Zwraca eksport oraz uwagi kontroli zakupu (art. 108g i 105a) dla faktury wskazanej przez człowieka.
    Uwagi są puste, gdy wskazano fakturę sprzedaży albo nie ma czego pokazać. Okno, strona i CLI pokazują
    je z tej usługi, bo kontrola nie może zależeć od klienta (reguła 4)."""
    uwagi, ostrzezenia = rozstrzygnij_bez_eksportu(
        cfg,
        conn,
        pozycja_id,
        faktura_id=faktura_id,
        typ=typ,
        kontekst=kontekst,
        kurs_platnosci=kurs_platnosci,
        zaplata_mpp=zaplata_mpp,
        kwota_waluty=kwota_waluty,
        data_zlecenia=data_zlecenia,
        zgoda_na_nadplate=zgoda_na_nadplate,
        potwierdz_srodek_trwaly=potwierdz_srodek_trwaly,
    )
    with operacja(conn, kontekst):
        eksport, ostrzezenie = _eksport_po_zmianie_pozycji(cfg, conn, pozycja_id)
    return WynikRozstrzygniecia(eksport=eksport, uwagi=uwagi, ostrzezenia=[*ostrzezenia, *_dopisz(ostrzezenie)])


def _lata_roznicy_kursowej(conn: sqlite3.Connection, pozycja_id: int) -> list[int]:
    """Lata wpisów KPiR różnicy kursowej tej pozycji wyciągu (`_rok_roznicy`)."""
    return sorted(
        {
            _rok_roznicy(conn, data_platnosci, wpis_id)
            for data_platnosci, wpis_id in conn.execute(
                "SELECT data_platnosci, kpir_wpis_id FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,)
            ).fetchall()
        }
    )


def _rok_roznicy(conn: sqlite3.Connection, data_platnosci: str, wpis_id: int | None) -> int:
    """Rok eksportu KPiR dla wiersza różnicy kursowej: rok jego wpisu, a bez wpisu rok zapłaty. Wpis zapłaty przed
    fakturą idzie w roku faktury (`kpir.roznice_kursowe._data_wpisu`), więc sam rok zapłaty bywa inny."""
    if wpis_id is None:
        return int(data_platnosci[:4])
    return int(conn.execute("SELECT rok FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()[0])


def cofnij_przypisanie(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst
) -> WynikRozstrzygniecia:
    """Cofa przypisanie pozycji wyciągu do faktury (`bank cofnij-przypisanie`, okno i strona): ta sama funkcja.
    Zmienia kolumny eksportowane do CSV (`faktura_*_id`, `pewnosc_dopasowania`), więc wyciągi się regenerują.
    Storno różnicy kursowej idzie w miesiącu pierwotnego wpisu (art. 22 ust. 7c PIT), więc zmienia KPiR i
    `kpir-RRRR.csv` roku płatności, a przy zamkniętym miesiącu cofnięcie odmawia.
    Odmowy i zasady: `bank.dopasowanie.cofnij_przypisanie`."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    with operacja(conn, kontekst):
        # Wiersz różnicy znika przy cofnięciu, więc jego rok czyta się przed nim.
        lata = _lata_roznicy_kursowej(conn, pozycja_id)
        bank_dopasowanie.cofnij_przypisanie(conn, pozycja_id)
        eksport, ostrzezenie = eksportuj_po_zapisie(
            cfg, conn, tuple(lata), lata_wyciagow=_lata_pozycji(conn, (pozycja_id,))
        )
        return WynikRozstrzygniecia(eksport=eksport, uwagi="", ostrzezenia=[*_dopisz(ostrzezenie)])


def rozdziel_wplate(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    przydzialy: list[tuple[int, Decimal]],
    kontekst: Kontekst,
    zgoda_na_nadplate: bool = False,
) -> WynikRozstrzygniecia:
    """Rozdziela wpłatę z wyciągu na kilka faktur sprzedaży w złotych (C002#5): wiersz poleceń `bank rozdziel`, okno
    i strona wołają tę samą funkcję. Przydziały są w `wyciagi-{rok}.csv` (kolumna `przydzialy`), więc plik się regeneruje."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    with operacja(conn, kontekst):
        bank_dopasowanie.rozdziel_wplate(conn, pozycja_id, przydzialy=przydzialy, zgoda_na_nadplate=zgoda_na_nadplate)
        eksport, ostrzezenie = eksportuj_po_zapisie(cfg, conn, lata_wyciagow=_lata_pozycji(conn, (pozycja_id,)))
        return WynikRozstrzygniecia(eksport=eksport, uwagi="", ostrzezenia=[*_dopisz(ostrzezenie)])


def ustaw_date_zlecenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, data_zlecenia: date, kontekst: Kontekst
) -> WynikRozstrzygniecia:
    """Uzupełnia datę zlecenia przelewu przy zapłacie już dopasowanej do faktury zakupu, np. wpisanej
    automatem bez tej daty. Ta sama funkcja w CLI (`bank zlecenie`), oknie i na stronie. Zmienia `wyciag_pozycja`,
    więc jak każda mutacja tej tabeli kończy się regeneracją `wyciagi-{rok}.csv`."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    with operacja(conn, kontekst):
        bank_dopasowanie.ustaw_date_zlecenia(conn, pozycja_id, data_zlecenia=data_zlecenia)
        eksport, ostrzezenie = eksportuj_po_zapisie(cfg, conn, lata_wyciagow=_lata_pozycji(conn, (pozycja_id,)))
        return WynikRozstrzygniecia(eksport=eksport, uwagi="", ostrzezenia=[*_dopisz(ostrzezenie)])


def ustaw_znacznik_mpp(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    zaplata_mpp: bool,
    kontekst: Kontekst,
    faktura_id: int | None = None,
) -> WynikRozstrzygniecia:
    """Uzupełnia znacznik MPP przy zapłacie już dopasowanej do faktury zakupu. Dopasowanie automatyczne zostawia go
    pustym, gdy opis nie mówi o MPP, a rozstrzygnięcia nie da się powtórzyć. Ta sama funkcja w CLI (`bank mpp`),
    oknie i na stronie. Zmienia `wyciag_pozycja`, więc jak każda mutacja tej tabeli kończy się regeneracją
    `wyciagi-{rok}.csv`."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    with operacja(conn, kontekst):
        bank_dopasowanie.ustaw_znacznik_mpp(conn, pozycja_id, zaplata_mpp=zaplata_mpp, faktura_id=faktura_id)
        eksport, ostrzezenie = eksportuj_po_zapisie(cfg, conn, lata_wyciagow=_lata_pozycji(conn, (pozycja_id,)))
        return WynikRozstrzygniecia(eksport=eksport, uwagi="", ostrzezenia=[*_dopisz(ostrzezenie)])


def pary_bez_roznicy_kursowej(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple["ParaBezRoznicyKursowej", ...]:
    """Czysty ODCZYT dla okna, strony i `bank roznica-kursowa pary`. Na księgach rachunkowych różnicę liczy
    domknięcie rozrachunków, więc lista jest pusta."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    if cfg.rodzaj_ksiegi != "kpir":
        return ()
    return bank_dopasowanie.pary_bez_roznicy_kursowej(conn)


def zaplaty_bez_znacznika_mpp(conn: sqlite3.Connection) -> tuple["ZaplataBezZnacznikaMpp", ...]:
    """Czysty ODCZYT dla okna, strony i `bank bez-znacznika-mpp`: zapłaty za faktury zakupu bez znacznika MPP.
    Nic nie zapisuje, więc nie przyjmuje `Kontekst`. Znacznik ustawia `ustaw_znacznik_mpp`."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    return bank_dopasowanie.zaplaty_bez_znacznika_mpp(conn)


def rozstrzygniecie_wymaga_kursu_nbp(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, typ: str, faktura_id: int
) -> bool:
    """Czy `zatwierdz_dopasowanie` pobierze kurs NBP dla tej pary (tylko księgi KPiR, rachunek w walucie faktury).
    Strona zleca wtedy zadanie workerowi, bo sama nie ma sieci. Czysty odczyt."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    if cfg.rodzaj_ksiegi != "kpir":
        return False
    return bank_dopasowanie.rozstrzygniecie_wymaga_kursu_nbp(conn, pozycja_id, typ=typ, faktura_id=faktura_id)


def uzupelnienie_wymaga_kursu_nbp(cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int) -> bool:
    """Czy `uzupelnij_roznice_kursowa` pobierze kurs NBP dla tej pary. Czysty odczyt, jak `rozstrzygniecie_wymaga_kursu_nbp`."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    if cfg.rodzaj_ksiegi != "kpir":
        return False
    return bank_dopasowanie.uzupelnienie_wymaga_kursu_nbp(conn, pozycja_id)


def uzupelnij_roznice_kursowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    kurs_platnosci: Decimal | None,
    kwota_waluty: Decimal | None,
    kontekst: Kontekst,
    potwierdz_srodek_trwaly: bool = False,
) -> WynikRozstrzygniecia:
    """Księguje różnicę kursową dla pary z automatu, która jej nie ma (CLI `bank roznica-kursowa uzupelnij`,
    okno i strona). Ta sama funkcja liczy różnicę co przy ręcznym rozstrzygnięciu, a druga próba odmawia."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie
    from eliczydlo.uslugi import kpir as uslugi_kpir

    if cfg.rodzaj_ksiegi != "kpir":
        raise BankError(
            "W księgach rachunkowych różnicę kursową liczy domknięcie rozrachunków, więc nie ma czego uzupełniać.",
            kod="bank.roznica_w_ksiegach",
        )
    with operacja(conn, kontekst):
        ostrzezenia = bank_dopasowanie.uzupelnij_roznice_kursowa(
            conn,
            pozycja_id,
            kurs_platnosci=kurs_platnosci,
            kwota_waluty=kwota_waluty,
            potwierdz_srodek_trwaly=potwierdz_srodek_trwaly,
            # Ta sama bramka końca działalności co przy ręcznym rozstrzygnięciu.
            bramka_daty_kpir=lambda dzien: uslugi_kpir.wymagaj_przed_zakonczeniem(cfg, conn, dzien),
        )
        eksport, ostrzezenie = _eksport_po_zmianie_pozycji(cfg, conn, pozycja_id)
        return WynikRozstrzygniecia(
            eksport=eksport, uwagi="", ostrzezenia=[*ostrzezenia, *_dopisz(ostrzezenie)]
        )


def rozdziel_zaplate_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    przydzialy: list[tuple[int, Decimal]],
    kontekst: Kontekst,
    zaplata_mpp: bool | None = None,
    zgoda_na_nadplate: bool = False,
) -> WynikRozstrzygniecia:
    """Rozdziela wydatek z wyciągu na kilka faktur zakupu w złotych, każdą z własną kwotą (C001#9).
    Wiersz poleceń (`bank rozdziel-zakupu`), okno i strona wołają tę samą funkcję.
    `zaplata_mpp` to odpowiedź na przelew dla faktur, które jej wymagają (patrz `bank.dopasowanie`).
    `zgoda_na_nadplate` pozwala przypisać przydział większy niż reszta faktury; raport rozrachunków pokaże kwotę do zwrotu.
    Ostrzeżenia dotyczą zapłat RR, które przelew pokrywa bez zapisu w rejestrze VAT (`bank.dopasowanie`)."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    with operacja(conn, kontekst):
        ostrzezenia = bank_dopasowanie.rozdziel_zaplate_zakupu(
            conn, pozycja_id, przydzialy=przydzialy, zaplata_mpp=zaplata_mpp, zgoda_na_nadplate=zgoda_na_nadplate
        )
        eksport, ostrzezenie = eksportuj_po_zapisie(cfg, conn, lata_wyciagow=_lata_pozycji(conn, (pozycja_id,)))
        return WynikRozstrzygniecia(eksport=eksport, uwagi="", ostrzezenia=[*ostrzezenia, *_dopisz(ostrzezenie)])


def cofnij_rozdzial_zakupu(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst
) -> WynikRozstrzygniecia:
    """Cofa rozdział wydatku na faktury zakupu i oddaje pozycję do przejrzenia (C001#9). Te same klienty co wyżej.
    Przydziały są w `wyciagi-{rok}.csv`, więc plik się regeneruje."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    with operacja(conn, kontekst):
        bank_dopasowanie.cofnij_rozdzial_zakupu(conn, pozycja_id)
        eksport, ostrzezenie = eksportuj_po_zapisie(cfg, conn, lata_wyciagow=_lata_pozycji(conn, (pozycja_id,)))
        return WynikRozstrzygniecia(eksport=eksport, uwagi="", ostrzezenia=[*_dopisz(ostrzezenie)])


def oznacz_bez_dopasowania(conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst) -> None:
    """Rozstrzyga JEDNĄ niepewną pozycję jako „żaden kandydat nie
    pasuje" — druga z dwóch czynności rozstrzygnięcia (
    obok `zatwierdz_dopasowanie` wyżej). To NIE jest mutacja
    `wyciag_pozycja` (żadna z kolumn w eksporcie `wyciagi-{rok}.csv`
    się nie zmienia — zapis idzie do osobnej tabeli
    `wyciag_pozycja_bez_dopasowania`, migracja 0031), więc — inaczej
    niż `zatwierdz_dopasowanie` — NIE regeneruje eksportu: treść pliku
    wyszłaby bajt w bajt identyczna, a regenerowanie pliku bez
    żadnej zmiany w jego treści byłoby pracą bez powodu."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    with operacja(conn, kontekst):
        bank_dopasowanie.oznacz_bez_dopasowania(conn, pozycja_id)


def cofnij_brak_dopasowania(conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst) -> None:
    """Cofa rozstrzygnięcie „brak dopasowania” (`bank cofnij-brak`, okno, strona): pozycja wraca do przejrzenia.
    Nie zmienia `wyciag_pozycja`, więc nie regeneruje `wyciagi-{rok}.csv`. Zasady i odmowy:
    `bank.dopasowanie.cofnij_brak_dopasowania`."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    with operacja(conn, kontekst):
        bank_dopasowanie.cofnij_brak_dopasowania(conn, pozycja_id)


def wiersze_roznic_do_poprawy(conn: sqlite3.Connection) -> tuple["WierszDoPoprawy", ...]:
    """Czysty ODCZYT: zapłaty z rachunku w złotych, w których kwotę w walucie faktury można poprawić
    (okno, strona i `bank roznica-kursowa lista` czytają tę samą listę)."""
    from eliczydlo.kpir import roznice_kursowe

    return roznice_kursowe.wiersze_do_poprawy(conn)


@dataclass(frozen=True)
class WynikPoprawyRoznicy:
    zmieniono: bool  # False: kwota i obie wartości były już takie, nic nie zapisano i nie ma pliku do przepisania
    eksport: list[Path]
    ostrzezenia: tuple[str, ...] = ()  # zapłata za środek przed przyjęciem: kwota do doliczenia do ceny nabycia


def _rok_wiersza_roznicy(conn: sqlite3.Connection, roznica_id: int) -> int | None:
    """Rok eksportu wpisu wiersza różnicy (`_rok_roznicy`); `None`, gdy wiersza nie ma."""
    wiersz = conn.execute(
        "SELECT data_platnosci, kpir_wpis_id FROM roznica_kursowa WHERE id = ?", (roznica_id,)
    ).fetchone()
    return None if wiersz is None else _rok_roznicy(conn, wiersz[0], wiersz[1])


def popraw_kwote_roznicy(
    cfg: Konfiguracja, conn: sqlite3.Connection, roznica_id: int, kwota_waluty: Decimal, *, kontekst: Kontekst
) -> WynikPoprawyRoznicy:
    """Poprawia kwotę w walucie faktury wiersza różnicy kursowej (migracja 0280 wpisała brutto) i przelicza
    KPiR stornem i nowym wpisem w jednej transakcji, a potem przepisuje `kpir-RRRR.csv` roku płatności.
    Gdy nic się nie zmienia, nic nie zapisuje. Szczegóły i odmowy w `kpir.roznice_kursowe`."""
    from eliczydlo.kpir import roznice_kursowe
    from eliczydlo.uslugi import kpir as uslugi_kpir

    with operacja(conn, kontekst):
        # Rok starego wpisu bierze się przed poprawką: po niej wiersz wskazuje już nowy wpis (albo żaden), a storno
        # idzie w roku starego wpisu. Eksportuje się oba lata, także gdy nowej różnicy nie ma.
        stary_rok = _rok_wiersza_roznicy(conn, roznica_id)
        ostrzezenia = roznice_kursowe.popraw_kwote_waluty(
            conn,
            roznica_id=roznica_id,
            kwota_waluty=kwota_waluty,
            # Ta sama bramka końca działalności co przy zapisie różnicy (`zatwierdz_dopasowanie`).
            bramka_daty=lambda dzien: uslugi_kpir.wymagaj_przed_zakonczeniem(cfg, conn, dzien),
        )
        if ostrzezenia is None:
            return WynikPoprawyRoznicy(zmieniono=False, eksport=[])
        lata = sorted({rok for rok in (stary_rok, _rok_wiersza_roznicy(conn, roznica_id)) if rok is not None})
        # Poprawka zmienia tylko KPiR (wiersz różnicy i jej storno), więc wyciągi zostają jak są.
        eksport, ostrzezenie = eksportuj_po_zapisie(cfg, conn, tuple(lata), wyciagi=False)
        return WynikPoprawyRoznicy(zmieniono=True, eksport=eksport, ostrzezenia=(*ostrzezenia, *_dopisz(ostrzezenie)))


def dodaj_rachunek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wlasciciel_typ: str,
    wlasciciel_nazwa: str,
    iban: str,
    wlasciciel_nip: str | None = None,
    nazwa_banku: str | None = None,
    waluta: str,
    zrodlo: str = "recznie",
    domyslny: bool = False,
) -> int:
    """Dopisuje rachunek do kartoteki `rachunek_bankowy` (migracja 0026,
    ekran Rachunki bankowe). BEZ tej funkcji tabela istnieje, ale nic w programie nie
    potrafi do niej zapisać — jedyna droga był surowy SQL, a
    `faktury.wystaw.wystaw` odmawia KAŻDEJ faktury
    sprzedaży, dopóki nie ma domyślnego rachunku własnego. Ta funkcja
    zamyka tę dziurę.

    `wlasciciel_nip=None` domyślnie dostaje `cfg.firma_nip`, gdy
    `wlasciciel_typ='wlasny'` — NIP własnej firmy jest znaną, pewną
    daną (nie zgadywaniem, w odróżnieniu od NIP-u kontrahenta, którego
    program nigdy nie wymyśla). Dla `wlasciciel_typ='kontrahent'` NIP
    zostaje tym, co podał wołający (może być `None` — migracja 0026:
    „NIP właściciela nieznany" jest tam udokumentowanym stanem, nie
    brakoróbstwem).

    Waliduje IBAN (`bank.rachunki.waliduj_iban` — suma kontrolna ISO
    7064 MOD 97-10, nie tylko długość) PRZED zapisem — rachunek z
    literówką trafiałby na fakturę i pieniądze poszłyby
    donikąd.

    `domyslny=True` przełącza jedyny dopuszczalny rachunek domyślny
    (indeks częściowy `uq_rachunek_bankowy_domyslny`, migracja 0026) —
    patrz `bank.rachunki.wstaw_rachunek` o kolejności zapisów. Zmiana
    NIE dotyka żadnej już wystawionej faktury: `faktura_sprzedazy.
    rachunek_bankowy_iban` (migracja 0027) jest snapshotem z chwili
    wystawienia, nie wskaźnikiem na ten wiersz.

    Zwraca `id` nowego wiersza `rachunek_bankowy`."""
    from eliczydlo.bank import rachunki as bank_rachunki

    if wlasciciel_typ == "wlasny" and wlasciciel_nip is None:
        wlasciciel_nip = cfg.firma_nip

    with operacja(conn, kontekst):
        with transakcja(conn):
            rachunek_id = bank_rachunki.wstaw_rachunek(
                conn,
                wlasciciel_typ=wlasciciel_typ,
                wlasciciel_nip=wlasciciel_nip,
                wlasciciel_nazwa=wlasciciel_nazwa,
                iban=iban,
                nazwa_banku=nazwa_banku,
                waluta=waluta,
                zrodlo=zrodlo,
                domyslny=domyslny,
            )
            dziennik.zapisz(
                conn,
                operacja="rachunek_bankowy_dodaj",
                encja="rachunek_bankowy",
                encja_id=rachunek_id,
                dane_po={
                    "wlasciciel_typ": wlasciciel_typ,
                    "wlasciciel_nip": wlasciciel_nip,
                    "wlasciciel_nazwa": wlasciciel_nazwa,
                    "nazwa_banku": nazwa_banku,
                    "waluta": waluta,
                    "zrodlo": zrodlo,
                    "domyslny": domyslny,
                },
            )
        return rachunek_id


def ustaw_walute_rachunku(
    conn: sqlite3.Connection, rachunek_id: int, waluta: str, *, kontekst: Kontekst
) -> None:
    """Ustawia walutę rachunku własnego. Waluta NULL to odmowa dopasowania, a nie zgadywany PLN (migracja 0026),
    więc użytkownik podaje ją jawnie. Znaną walutę zmienia się tylko przy rachunku bez pozycji i wyciągu, bo
    dopasowania liczy się w tej walucie (`bank.rachunki.ustaw_walute_rachunku`)."""
    from eliczydlo.bank import rachunki as bank_rachunki

    with operacja(conn, kontekst):
        with transakcja(conn):
            bank_rachunki.ustaw_walute_rachunku(conn, rachunek_id, waluta)
            dziennik.zapisz(
                conn,
                operacja="rachunek_bankowy_ustaw_walute",
                encja="rachunek_bankowy",
                encja_id=rachunek_id,
                dane_po={"waluta": waluta},
            )


def ustaw_rachunek_domyslny(
    cfg: Konfiguracja, conn: sqlite3.Connection, rachunek_id: int, *, kontekst: Kontekst
) -> None:
    """Przełącza rachunek domyślny (wyłącznie wśród rachunków WŁASNYCH,
    aktywnych) na `rachunek_id`. Mechanika w `bank.rachunki.
    ustaw_domyslny_rachunek` (jedna transakcja: zdjęcie starej flagi i
    ustawienie nowej razem, współpracując z indeksem częściowym
    `uq_rachunek_bankowy_domyslny`, migracja 0026).

    Faktury JUŻ wystawione mają WŁASNY zapisany numer rachunku (migracja
    0027, snapshot) — ta funkcja zmienia wyłącznie to, co dostanie
    NASTĘPNA faktura, nigdy treść już wystawionych."""
    from eliczydlo.bank import rachunki as bank_rachunki

    with operacja(conn, kontekst):
        with transakcja(conn):
            bank_rachunki.ustaw_domyslny_rachunek(conn, rachunek_id)
            dziennik.zapisz(
                conn,
                operacja="rachunek_bankowy_ustaw_domyslny",
                encja="rachunek_bankowy",
                encja_id=rachunek_id,
                dane_po={"rachunek_id": rachunek_id},
            )


def dezaktywuj_rachunek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rachunek_id: int,
    *,
    kontekst: Kontekst,
    powod: str,
) -> None:
    """Dezaktywuje rachunek z kartoteki (migracja 0026, ekran Rachunki
    bankowe). NIGDY `DELETE`: rachunek widniejący na zaksięgowanym wyciągu
    albo na już wystawionej fakturze (migracja 0027 — migawka niesie
    wyłącznie IBAN, nazwa banku i właściciel żyją TYLKO w tym wierszu)
    nie może zniknąć — zniknąłby z nim ślad, na jaki numer poszła
    zapłata. Mechanika w `bank.rachunki.dezaktywuj_rachunek` (odmowa dla
    rachunku domyślnego, zanim dojdzie do CHECK-u w schemacie).

    `cfg` nieużywane dziś (symetria z
    `dodaj_rachunek`/`ustaw_rachunek_domyslny` obok) — zostawione na
    wypadek, gdyby przyszła reguła dezaktywacji potrzebowała np.
    `cfg.firma_nip`, tak jak `wiersze_rachunkow` niżej."""
    from eliczydlo.bank import rachunki as bank_rachunki

    with operacja(conn, kontekst):
        with transakcja(conn):
            bank_rachunki.dezaktywuj_rachunek(conn, rachunek_id, powod=powod)
            dziennik.zapisz(
                conn,
                operacja="rachunek_bankowy_dezaktywuj",
                encja="rachunek_bankowy",
                encja_id=rachunek_id,
                dane_po={"rachunek_id": rachunek_id, "powod": powod},
            )


@dataclass(frozen=True)
class WierszRachunku:
    """Jeden wiersz tabeli ekranu Rachunki bankowe. Odczyt z
    `rachunek_bankowy` (migracja 0026), doklejający
    najświeższy stan białej listy VAT z `weryfikacja_rachunku`
    (migracja 0018).

    Dwa pola celowo mają typ `| None`: `wlasciciel_nip` i `waluta` —
    obie kolumny w `rachunek_bankowy` SĄ nullable, i to udokumentowany,
    prawdziwy stan („NIP właściciela nieznany"/„waluta nieznana",
    migracja 0026), nie brakoróbstwo. Podstawienie pustego stringa albo
    zgadniętej wartości (np. `PLN`) byłoby dokładnie tym zmyślaniem,
    którego program nie robi — więc typ tutaj mówi prawdę o bazie."""

    rachunek_id: int
    wlasciciel_typ: str
    wlasciciel_nazwa: str
    wlasciciel_nip: str | None
    iban: str
    nazwa_banku: str | None
    waluta: str | None
    zrodlo: str
    biala_lista_status: str  # 'zweryfikowany' | 'poza_weryfikacja' | 'niesprawdzony'
    biala_lista_data: date | None
    aktywny: bool
    domyslny: bool


def wiersze_rachunkow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, wlasciciel_typ: str | None = None
) -> tuple[WierszRachunku, ...]:
    """Lista rachunków dla ekranu Rachunki bankowe wraz z najświeższym
    stanem białej listy VAT. Czysty ODCZYT: nic nie mutuje, nie woła żadnej
    usługi zewnętrznej (to robi `uslugi.kontrahenci.
    sprawdz_rachunek_i_zapisz`, wołane osobno z przycisku „Sprawdź na
    białej liście").

    Dopasowanie do `weryfikacja_rachunku` używa kolumn normalizacyjnych
    liczonych PRZEZ BAZĘ z obu stron (`rachunek_bankowy.
    iban_znormalizowany`, migracja 0026, kontra `weryfikacja_rachunku.
    rachunek_znormalizowany`, migracja 0018) — zero powtórzonej w
    Pythonie logiki normalizacji, którą dwa miejsca mogłyby policzyć
    inaczej. Dla rachunku WŁASNEGO bez zapisanego NIP-u właściciela
    dopasowanie spada na `cfg.firma_nip` (ten sam fallback co w
    `dodaj_rachunek`) — a gdy `config.toml [firma] nip` w ogóle nie ma
, funkcja NIE wybucha: taki rachunek po prostu
    dostaje `biala_lista_status='niesprawdzony'`, bo bez NIP-u i tak nie
    ma czego dopasować. Wybuchałby dopiero PRZYCISK sprawdzenia, nie
    sama lista.

    `biala_lista_status` ma TRZY stany ekranu, `weryfikacja_rachunku.
    przypisany` ma ich TRZY inne (1/0/NULL, migracja 0018) plus czwarty
    ukryty („brak wiersza wcale") — odwzorowanie: `przypisany=1` ->
    `zweryfikowany`, `przypisany=0` -> `poza_weryfikacja`, `przypisany
    IS NULL` (nieudane zapytanie, awaria sieci/API) ALBO brak wiersza w
    ogóle -> `niesprawdzony`. Awaria NIE jest tu mylona z odmową
    (`poza_weryfikacja`) — to właśnie ten trzeci stan z migracji 0018
    miał uniemożliwić."""
    try:
        nip_wlasny: str | None = cfg.firma_nip
    except (KeyError, TypeError):
        nip_wlasny = None

    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(
            """
            SELECT
                r.id AS rachunek_id,
                r.wlasciciel_typ,
                r.wlasciciel_nazwa,
                r.wlasciciel_nip,
                r.iban,
                r.nazwa_banku,
                r.waluta,
                r.zrodlo,
                r.aktywny,
                r.domyslny,
                w.data_sprawdzenia,
                w.przypisany
            FROM rachunek_bankowy AS r
            LEFT JOIN weryfikacja_rachunku AS w
                ON w.id = (
                    SELECT w2.id
                      FROM weryfikacja_rachunku AS w2
                     WHERE w2.nip = COALESCE(
                               r.wlasciciel_nip,
                               CASE WHEN r.wlasciciel_typ = 'wlasny' THEN :nip_wlasny END
                           )
                       AND w2.rachunek_znormalizowany = r.iban_znormalizowany
                     ORDER BY w2.data_sprawdzenia DESC, w2.id DESC
                     LIMIT 1
                )
            WHERE (:wlasciciel_typ IS NULL OR r.wlasciciel_typ = :wlasciciel_typ)
            ORDER BY r.wlasciciel_typ, r.wlasciciel_nazwa, r.id
            """,
            {"nip_wlasny": nip_wlasny, "wlasciciel_typ": wlasciciel_typ},
        ).fetchall()
    finally:
        conn.row_factory = poprzednie

    wynik = []
    for w in wiersze:
        if w["przypisany"] is None:
            # Brak wiersza wcale ALBO wiersz jest, ale zapytanie się nie
            # udało (`przypisany IS NULL`, migracja 0018) — oba
            # przypadki mapują się na 'niesprawdzony': awaria nie jest
            # tym samym co odmowa, więc nie wolno jej pokazać jako
            # `poza_weryfikacja`.
            status = "niesprawdzony"
        elif w["przypisany"]:
            status = "zweryfikowany"
        else:
            status = "poza_weryfikacja"

        wynik.append(
            WierszRachunku(
                rachunek_id=w["rachunek_id"],
                wlasciciel_typ=w["wlasciciel_typ"],
                wlasciciel_nazwa=w["wlasciciel_nazwa"],
                wlasciciel_nip=w["wlasciciel_nip"],
                iban=w["iban"],
                nazwa_banku=w["nazwa_banku"],
                waluta=w["waluta"],
                zrodlo=w["zrodlo"],
                biala_lista_status=status,
                biala_lista_data=(
                    date.fromisoformat(w["data_sprawdzenia"])
                    if w["data_sprawdzenia"] is not None
                    else None
                ),
                aktywny=bool(w["aktywny"]),
                domyslny=bool(w["domyslny"]),
            )
        )
    return tuple(wynik)


# --- Reguły bankowe: propozycje wpisów i salda wyciągów (migracje 0059, 0060) ---
#
# Rozpoznanie liczy `bank.reguly` (czysty odczyt), rozjazdy łańcucha sald
# `bank.salda` (czysty odczyt), a ten moduł okleja decyzje użytkownika kopertą
# `operacja`/`transakcja`/`dziennik` — dokładnie ten sam podział, co przy
# kartotece rachunków wyżej. Mutacje propozycji NIE regenerują
# `wyciagi-{rok}.csv`: żadna kolumna eksporowanej tabeli `wyciag_pozycja`
# się nie zmienia (decyzje żyją w `bank_propozycja_decyzja`, wpłata w
# `wplata`), a regenerowanie pliku bez zmiany treści jest pracą bez
# powodu — ten sam wywód co przy `oznacz_bez_dopasowania`.


def propozycje_wpisow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, okres: str | None = None
) -> tuple[PropozycjaWpisu, ...]:
    """Aktualne propozycje wpisów dla pozycji wyciągu bez faktury.
    Czysty ODCZYT (nie przyjmuje `Kontekst`, nie wchodzi w `operacja`)
    — może rysować ekran i skrzynkę."""
    from eliczydlo.bank import reguly as bank_reguly

    return bank_reguly.propozycje(cfg, conn, okres=okres)


def pominiete_propozycje_wpisow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, okres: str | None = None
) -> tuple[PominietaPozycja, ...]:
    """Pozycje, których propozycja odpadła, bo rachunek własny nie daje złotych, z powodem. Czysty ODCZYT, także
    dla okna i strony: każdy klient pokazuje ten sam powód, a nie pustą listę."""
    from eliczydlo.bank import reguly as bank_reguly

    return bank_reguly.pominiete(cfg, conn, okres=okres)


def rozjazdy_sald(conn: sqlite3.Connection) -> tuple[RozjazdSalda, ...]:
    """Rozjazdy łańcucha sald wyciągów (migracja 0059). Czysty ODCZYT —
    źródło skrzynki pracy i ekranu Bank."""
    from eliczydlo.bank import salda as bank_salda

    return bank_salda.rozjazdy(conn)


def reguly_tytulow(conn: sqlite3.Connection) -> tuple[Regula, ...]:
    """Reguły tytułów zapisane przez właściciela. Czysty ODCZYT."""
    from eliczydlo.bank import reguly as bank_reguly

    return bank_reguly.reguly(conn)


def dodaj_regule(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wzorzec: str,
    rodzaj: str,
    etykieta: str,
) -> int:
    """Dopisuje regułę tytułu (`bank_regula`) i zostawia wpis w dzienniku.
    Walidacja wzorca i rodzaju w `bank.reguly.wstaw_regule`, przed zapisem."""
    from eliczydlo.bank import reguly as bank_reguly

    with operacja(conn, kontekst):
        with transakcja(conn):
            regula_id = bank_reguly.wstaw_regule(
                conn, wzorzec=wzorzec, rodzaj=rodzaj, etykieta=etykieta
            )
            dziennik.zapisz(
                conn,
                operacja="bank_regula_dodana",
                encja="bank_regula",
                encja_id=regula_id,
                dane_po={"wzorzec": wzorzec, "rodzaj": rodzaj, "etykieta": etykieta},
            )
            return regula_id


def usun_regule(
    cfg: Konfiguracja, conn: sqlite3.Connection, regula_id: int, *, kontekst: Kontekst
) -> None:
    """Usuwa regułę tytułu i zostawia wpis w dzienniku z jej pełnym
    stanem sprzed usunięcia (`dane_przed` jest jedynym egzemplarzem tej
    treści po skasowaniu wiersza)."""
    from eliczydlo.bank import reguly as bank_reguly

    with operacja(conn, kontekst):
        with transakcja(conn):
            usunieta = next(
                (r for r in bank_reguly.reguly(conn) if r.regula_id == regula_id), None
            )
            bank_reguly.usun_regule(conn, regula_id)
            dziennik.zapisz(
                conn,
                operacja="bank_regula_usunieta",
                encja="bank_regula",
                encja_id=regula_id,
                dane_przed=(
                    {
                        "wzorzec": usunieta.wzorzec,
                        "rodzaj": usunieta.rodzaj,
                        "etykieta": usunieta.etykieta,
                    }
                    if usunieta is not None
                    else None
                ),
            )


def _pozycja_do_decyzji(conn: sqlite3.Connection, pozycja_id: int) -> sqlite3.Row:
    """Wiersz pozycji, którą wolno rozstrzygnąć propozycją: istnieje, nie
    jest dopasowana do faktury i nie ma jeszcze decyzji. Wspólne dla
    zatwierdzenia i odrzucenia."""
    from eliczydlo.bank import reguly as bank_reguly

    wiersz: sqlite3.Row | None = conn.execute(
        "SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
    ).fetchone()
    if wiersz is None:
        raise BankError(f"Brak pozycji wyciągu id={pozycja_id}", kod="bank.nieznana_pozycja_wyciagu")
    if wiersz["faktura_sprzedazy_id"] is not None or wiersz["faktura_zakupu_id"] is not None:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} jest już dopasowana do faktury.",
            kod="bank.pozycja_juz_rozstrzygnieta",
        )
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    bank_dopasowanie.sprawdz_niezajeta(conn, pozycja_id)
    if bank_reguly.decyzja_pozycji(conn, pozycja_id) is not None:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} ma już rozstrzygniętą propozycję.",
            kod="bank.propozycja_rozstrzygnieta",
        )
    powod = bank_reguly.powod_braku_pln(conn, wiersz["rachunek_wlasny"])
    if powod:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} nie dostaje propozycji wpisu: {powod}.",
            kod="bank.propozycja_waluta",
        )
    return wiersz


def _podzial_zus(cfg: Konfiguracja, podzial: Mapping[str, str], przelew: Decimal) -> tuple[tuple[str, Decimal], ...]:
    """Podział przelewu na rachunek składkowy ZUS na rodzaje wpłat: pary (rodzaj, kwota) w kolejności podanej.

    Przelew może obejmować składki kilku rodzajów (społeczne, zdrowotną, składki płatnika), więc każdy rodzaj
    dostaje własną kwotę, a suma kwot musi równać się przelewowi co do grosza. Program niczego nie dzieli sam:
    podział podaje człowiek. Puste pola są pomijane. Odmowa przychodzi przed jakimkolwiek zapisem."""
    from eliczydlo.bank import reguly as bank_reguly

    dozwolone = bank_reguly.rodzaje_zus_dla_formy(cfg.forma_prawna)
    wpisane = [(rodzaj.strip(), (kwota or "").strip()) for rodzaj, kwota in podzial.items()]
    wpisane = [(rodzaj, kwota) for rodzaj, kwota in wpisane if kwota]
    for rodzaj, _ in wpisane:
        if rodzaj not in dozwolone:
            raise BankError(
                f"Rodzaj {rodzaj} nie idzie na rachunek składkowy ZUS tej formy podmiotu. "
                f"Dopuszczalne: {', '.join(dozwolone)}.",
                kod="bank.propozycja_rodzaj_wplaty",
            )
    if len({rodzaj for rodzaj, _ in wpisane}) != len(wpisane):
        raise BankError(
            "Jeden rodzaj składki podano dwa razy. Każdy rodzaj ma jedną kwotę w podziale przelewu.",
            kod="bank.propozycja_brak_podzialu",
        )
    kwoty = tuple((rodzaj, parsuj_kwote(kwota)) for rodzaj, kwota in wpisane)
    for rodzaj, kwota in kwoty:
        if kwota <= 0:
            raise BankError(
                f"Składka {rodzaj} ma kwotę {formatuj_kwote(kwota)} zł, a kwota w podziale musi być dodatnia.",
                kod="bank.propozycja_kwota_skladki",
            )
    suma = sum((kwota for _, kwota in kwoty), Decimal("0"))
    if suma != przelew:
        raise BankError(
            f"Podział składek ({formatuj_kwote(suma)} zł) różni się od przelewu ({formatuj_kwote(przelew)} zł). Program nie dzieli przelewu sam "
            "i nie zostawia reszty bez wpłaty: suma kwot musi równać się całemu przelewowi.",
            kod="bank.propozycja_kwota_skladki",
        )
    return kwoty


def _komunikat_brak_podzialu_zus(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str | None) -> str:
    """Odmowa bez podziału przelewu ZUS. Gdy okres jest znany, a DRA za niego złożona, odmowa podaje podpowiedź,
    żeby człowiek mógł ją potwierdzić albo poprawić. Bez okresu nie ma za co podpowiadać."""
    bazowy = "Podaj, z jakich składek składa się przelew: rodzaj i kwota każdej, a suma musi równać się przelewowi."
    if not okres:
        return f"{bazowy} Podaj też okres wpłaty (RRRR-MM), to DRA za ten miesiąc podpowie podział."
    podpowiedz = _podpowiedz_podzial_zus(cfg, conn, okres=okres)
    if not podpowiedz:
        return f"{bazowy} Za {okres} nie ma złożonej DRA, więc program nie podpowie podziału."
    opis = ", ".join(f"{rodzaj}={kwota}" for rodzaj, kwota in podpowiedz.items())
    return f"{bazowy} Podpowiedź z DRA za {okres}: {opis}. Potwierdź ją albo popraw; suma musi równać się przelewowi."


def _podpowiedz_podzial_zus(cfg: Konfiguracja, conn: sqlite3.Connection, *, okres: str) -> dict[str, str]:
    """Domyślny podział przelewu na rachunek składkowy ZUS za `okres` z DRA płatnika, gdy DRA za ten miesiąc jest
    złożona (zapisana w rejestrze złożeń). Zwraca rodzaj -> kwota w postaci wpisywanej przy zatwierdzeniu (`1234,56`).
    Brak złożonej DRA albo składki, której DRA nie liczy, to brak podpowiedzi dla tej składki: program nie zgaduje.
    Człowiek potwierdza podział, a suma kwot musi równać się przelewowi."""
    from eliczydlo.uslugi import place as uslugi_place
    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
    from eliczydlo.uslugi import zus as uslugi_zus

    if not uslugi_zlozenia.czy_zlozono(
        conn, kanal=uslugi_place.KANAL_DRA, rodzaj=uslugi_place.RODZAJ_DRA, okres=okres
    ):
        return {}
    dzis = date.today()
    podpowiedz: dict[str, str] = {}
    try:
        platnika = uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, okres, dzis)
    except BladProgramuError:
        platnika = Decimal("0")
    if platnika > 0:
        podpowiedz["skladki_zus_platnika"] = f"{platnika:.2f}".replace(".", ",")
    if cfg.forma_prawna == "jdg":
        try:
            zdrowotna = uslugi_zus.skladka_zdrowotna_wlasciciela_w_dra(cfg, conn, okres, dzis)
        except BladProgramuError:
            zdrowotna = Decimal("0")
        if zdrowotna > 0:
            podpowiedz["skladka_zdrowotna"] = f"{zdrowotna:.2f}".replace(".", ",")
    return podpowiedz


def _wplata_do_dowiazania(
    conn: sqlite3.Connection, *, rodzaj: str, okres: str, kwota: Decimal, daty: set[str]
) -> int | None:
    """Id wpłaty z ewidencji, która JEST tym przelewem: niepowiązana, ten
    sam rodzaj, kwota równa, data z zestawu `daty` (waluty, księgowania albo
    z formularza) i ten sam okres.

    Bliska (odmowa `bank.wplata_bliska`) jest wpłata tego samego rodzaju, która
    zgadza się kwotą i datą naraz przy innym okresie, albo która ma ten sam
    okres i zgadza się kwotą lub datą. Sama zgodna kwota przy innym okresie nie
    jest bliskością: stała składka zdrowotna ma tę samą kwotę co miesiąc, a
    każdy miesiąc to osobna wpłata. Druga wpłata za ten sam przelew to błąd
    uwagi 2, a wybór jednej z kilku to zgadywanie."""
    # Wpłata już dowiązana do innej pozycji o tym samym rodzaju, okresie, kwocie i dacie to ten sam przelew
    # zaimportowany drugi raz (np. z MT940 i z CSV, inny hash opisu). Druga wpłata podwoiłaby zaliczkę.
    for w in conn.execute(
        "SELECT id, data_wplaty, kwota FROM wplata WHERE wyciag_pozycja_id IS NOT NULL AND rodzaj = ? AND okres = ?",
        (rodzaj, okres),
    ).fetchall():
        if Decimal(str(w["kwota"])) == kwota and str(w["data_wplaty"]) in daty:
            raise BankError(
                f"Wpłata id={w['id']} tego rodzaju, okresu, kwoty i daty jest już powiązana z inną pozycją "
                "wyciągu. Druga wpłata za ten sam przelew to podwójne zaliczenie, więc program jej nie zapisze. "
                "Jeśli to naprawdę drugi przelew, rozstrzygnij pozycję ręcznie.",
                kod="bank.wplata_juz_powiazana",
            )
    dokladne: list[int] = []
    bliskie: list[int] = []
    for w in conn.execute(
        "SELECT id, data_wplaty, kwota, okres FROM wplata WHERE wyciag_pozycja_id IS NULL AND rodzaj = ?",
        (rodzaj,),
    ).fetchall():
        kwota_zgodna = Decimal(str(w["kwota"])) == kwota
        data_zgodna = str(w["data_wplaty"]) in daty
        okres_zgodny = str(w["okres"]) == okres
        if kwota_zgodna and data_zgodna and okres_zgodny:
            dokladne.append(int(w["id"]))
        elif (kwota_zgodna and data_zgodna) or (okres_zgodny and (kwota_zgodna or data_zgodna)):
            bliskie.append(int(w["id"]))
    if len(dokladne) > 1:
        raise BankError(
            f"W ewidencji są już {len(dokladne)} niepowiązane wpłaty tego samego rodzaju, okresu "
            f"i kwoty (id: {', '.join(map(str, dokladne))}). Nie wiadomo, która jest tym przelewem — "
            "rozstrzygnij je ręcznie.",
            kod="bank.wplata_niejednoznaczna",
        )
    if dokladne:
        return dokladne[0]
    if bliskie:
        raise BankError(
            f"W ewidencji jest już wpłata id={bliskie[0]} tego samego rodzaju, która zgadza się z tym "
            "przelewem tylko częściowo (kwotą, datą albo okresem). Program nie zapisze drugiej "
            "wpłaty za ten przelew: popraw okres albo datę przy zatwierdzeniu tak, aby zgadzały się "
            "z wpłatą z ewidencji, albo popraw wpłatę ręczną, tak aby zgadzała się z bankiem.",
            kod="bank.wplata_bliska",
        )
    return None


def _powiaz_wplate(conn: sqlite3.Connection, wplata_id: int, pozycja_id: int) -> None:
    """Dowiązuje wpłatę do pozycji wyciągu (`wplata.wyciag_pozycja_id`) z
    pewnością `pewne` jednym UPDATE — CHECK tabeli wymaga obu pól naraz.
    Zmiana trafia do dziennika z pełnym stanem wpłaty przed i po."""
    przed = dict(conn.execute("SELECT * FROM wplata WHERE id = ?", (wplata_id,)).fetchone())
    conn.execute(
        "UPDATE wplata SET wyciag_pozycja_id = ?, pewnosc_uzgodnienia = 'pewne' WHERE id = ?",
        (pozycja_id, wplata_id),
    )
    po = dict(conn.execute("SELECT * FROM wplata WHERE id = ?", (wplata_id,)).fetchone())
    dziennik.zapisz(
        conn,
        operacja="wplata_dowiazana_do_wyciagu",
        encja="wplata",
        encja_id=wplata_id,
        dane_przed=przed,
        dane_po=po,
    )


@dataclass(frozen=True)
class WplataZatwierdzenia:
    """Jedna wpłata z zatwierdzenia propozycji: id z ewidencji `wplata` (nowa albo dowiązana, patrz `dowiazana`),
    jej rodzaj i kwota. Przelew ZUS daje po jednej na każdy rodzaj w podziale."""

    wplata_id: int
    rodzaj: str
    kwota: Decimal
    dowiazana: bool
    #: Zdanie z zapisu wpłaty składek płatnika (nkup, korekta CIT-8); `None`, gdy wpłaty nie zapisano albo nie ma zdania.
    zdanie: str | None


@dataclass(frozen=True)
class WynikZatwierdzeniaPropozycji:
    """Wynik zatwierdzenia propozycji: dla `podatek`/`zus` wpłaty z ewidencji (po jednej na każdy rodzaj), dla
    `prowizja` sam zapis klasyfikacji, bez wpłat."""

    pozycja_id: int
    rodzaj: str
    okres: str | None
    wplaty: tuple[WplataZatwierdzenia, ...]


def zatwierdz_propozycje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    kontekst: Kontekst,
    okres: str | None = None,
    rodzaj_wplaty: str | None = None,
    data_wplaty: str | None = None,
    podzial: Mapping[str, str] | None = None,
    okres_obrotowy_id: int | None = None,
) -> WynikZatwierdzeniaPropozycji:
    """Zatwierdza propozycję wpisu dla pozycji wyciągu. Dla rozpoznanego
    PODATKU i SKŁADKI ZDROWOTNEJ tworzy wpłatę tą samą usługą, którą woła
    `podatki wplata dodaj` (`uslugi.podatki.zapisz_wplate`); dla PROWIZJI
    zapisuje wyłącznie klasyfikację — wpisy do KPiR nie powstają z wyciągu
    (migracja 0007: „bank nigdy nie pisze do `kpir_wpis`"), a księgowanie
    prowizji pozostaje decyzją księgową właściciela.

    `podzial` (rodzaj -> kwota) jest WYMAGANY przy przelewie na rachunek składkowy ZUS: suma kwot musi równać się
    przelewowi, każdy rodzaj tylko raz, a rodzaj spoza dopuszczalnych dla formy odmawia. Dla innych rodzajów podziału
    być nie może. Dla prowizji okres, rodzaj wpłaty i podział muszą być puste, a data równa dacie z
    propozycji (prowizja nie tworzy wpłaty). Dla przelewu, który już jest w ewidencji jako wpłata ręczna, nie
    tworzy drugiej wpłaty: dowiązuje istniejącą. Odmowa podziału przychodzi przed zapisem i podaje podpowiedź z DRA
    za okres, jeśli jest.

    `okres_obrotowy_id` wskazuje okres zaliczki CIT za miesiąc, który dzieli granicę okresów obrotowych; bez niego
    taka zaliczka jest odmawiana.

    `okres`/`rodzaj_wplaty`/`data_wplaty` to POPRAWKI użytkownika:
    puste pole znaczy „weź z propozycji". Okres i rodzaj wpłaty nieznane
    z tytułu są odmawiane z komunikatem, nigdy nie zgadywane — program
    nie zapisze wpłaty za pusty okres, bo wpłata bez okresu w
    rozliczeniu miesiąca nie ma gdzie się wpisać."""
    from eliczydlo.bank import reguly as bank_reguly
    from eliczydlo.podatki import wplaty as podatki_wplaty
    from eliczydlo.uslugi import podatki as uslugi_podatki

    conn.row_factory = sqlite3.Row

    with operacja(conn, kontekst):
        with transakcja(conn):
            wiersz = _pozycja_do_decyzji(conn, pozycja_id)
            propozycja = bank_reguly.zbadaj(cfg, wiersz, bank_reguly.reguly(conn), conn=conn)
            if propozycja is None:
                raise BankError(
                    f"Pozycja wyciągu id={pozycja_id} nie ma propozycji wpisu: "
                    "rachunek odbiorcy nie jest mikrorachunkiem podatkowym ani "
                    "rachunkiem składkowym, a tytuł nie pasuje do żadnej reguły.",
                    kod="bank.brak_propozycji",
                )

            if okres_obrotowy_id is not None and propozycja.rodzaj != "podatek":
                # Prowizja nie tworzy wpłaty, a przelew na ZUS dzieli się na składki: żadna z nich nie ma okresu
                # obrotowego, więc podany numer to pomyłka do odrzucenia przed podziałem i zapisem.
                raise BankError(
                    f"Okres obrotowy dotyczy tylko zaliczki CIT, a ta propozycja to „{propozycja.rodzaj}”. "
                    "Zostaw pole okresu obrotowego puste.",
                    kod="bank.okres_obrotowy_nie_dotyczy",
                )

            korekta_okresu = (okres or "").strip() or None
            korekta_rodzaju = (rodzaj_wplaty or "").strip() or None
            korekta_daty = (data_wplaty or "").strip() or None
            if korekta_daty is not None:
                # Data z formularza przechodzi tą samą walidacją co `podatki wplata dodaj`,
                # także w gałęzi prowizji, która nie zapisuje wpłaty.
                korekta_daty = podatki_wplaty.parsuj_date_wplaty(korekta_daty).isoformat()
            podzial_wpisany = {rodzaj: kwota for rodzaj, kwota in (podzial or {}).items() if (kwota or "").strip()}
            wplaty_zatwierdzone: list[WplataZatwierdzenia] = []
            podzial_do_zapisu: tuple[tuple[str, Decimal], ...] = ()
            if propozycja.rodzaj == "prowizja":
                if podzial_wpisany or korekta_okresu is not None or korekta_rodzaju is not None:
                    raise BankError(
                        "Prowizja bankowa nie tworzy wpłaty: nie ma okresu, rodzaju wpłaty "
                        "ani podziału składek. Zostaw te pola puste.",
                        kod="bank.propozycja_prowizja_korekta",
                    )
                if korekta_daty is not None and korekta_daty != propozycja.data_wplaty:
                    raise BankError(
                        "Prowizja bankowa nie tworzy wpłaty, więc data wpłaty nie ma znaczenia. "
                        "Zostaw pole puste.",
                        kod="bank.propozycja_prowizja_korekta",
                    )
                okres_koncowy = None
                data_koncowa = propozycja.data_wplaty
            else:
                if propozycja.rodzaj == "zus":
                    if korekta_rodzaju is not None:
                        raise BankError(
                            "Przy przelewie na rachunek składkowy ZUS rodzaj wpłaty podajesz w podziale składek, "
                            "nie w polu rodzaju.",
                            kod="bank.propozycja_rodzaj_wplaty",
                        )
                    if not podzial_wpisany:
                        raise BankError(
                            _komunikat_brak_podzialu_zus(cfg, conn, korekta_okresu or propozycja.okres),
                            kod="bank.propozycja_brak_podzialu",
                        )
                    podzial_do_zapisu = _podzial_zus(cfg, podzial_wpisany, propozycja.kwota)
                else:
                    if podzial_wpisany:
                        raise BankError(
                            "Podział składek dotyczy wyłącznie przelewu na rachunek składkowy ZUS. Zostaw pole puste.",
                            kod="bank.podzial_niepotrzebny",
                        )
                    rodzaj_wplaty_podatku = korekta_rodzaju or propozycja.rodzaj_wplaty
                    dozwolone = bank_reguly.rodzaje_podatku_dla_formy(cfg.forma_prawna)
                    if rodzaj_wplaty_podatku not in dozwolone:
                        raise BankError(
                            "Rodzaj wpłaty podatku nie da się odczytać z tytułu przelewu albo nie pasuje do formy "
                            "podmiotu. Podaj go przy zatwierdzeniu — dopuszczalne: "
                            f"{', '.join(dozwolone)}.",
                            kod="bank.propozycja_rodzaj_wplaty",
                        )
                    podzial_do_zapisu = ((rodzaj_wplaty_podatku, propozycja.kwota),)
                if okres_obrotowy_id is not None and any(
                    rodzaj_czesci != podatki_wplaty.RODZAJ_ZALICZKA_CIT for rodzaj_czesci, _kwota in podzial_do_zapisu
                ):
                    raise BankError(
                        "Okres obrotowy dotyczy tylko zaliczki CIT. Zostaw pole okresu obrotowego puste dla tego rodzaju "
                        "wpłaty.",
                        kod="bank.okres_obrotowy_nie_dotyczy",
                    )
                okres_koncowy = korekta_okresu or propozycja.okres
                if not okres_koncowy:
                    raise BankError(
                        "Okres wpłaty nie da się odczytać z tytułu przelewu. "
                        "Podaj go przy zatwierdzeniu (RRRR-MM) — wpłata za pusty "
                        "okres nie ma w ewidencji wpłat gdzie się wpisać.",
                        kod="bank.propozycja_brak_okresu",
                    )
                data_koncowa = korekta_daty or propozycja.data_wplaty
                daty = {propozycja.data_wplaty, data_koncowa}
                if wiersz["data_ksiegowania"]:
                    daty.add(str(wiersz["data_ksiegowania"]))
                for rodzaj_czesci, kwota_czesci in podzial_do_zapisu:
                    wplaty_zatwierdzone.append(
                        _wplata_z_propozycji(
                            cfg,
                            conn,
                            kontekst=kontekst,
                            pozycja_id=pozycja_id,
                            propozycja=propozycja,
                            rodzaj=rodzaj_czesci,
                            okres=okres_koncowy,
                            kwota=kwota_czesci,
                            data_tekst=data_koncowa,
                            daty=daty,
                            okres_obrotowy_id=okres_obrotowy_id,
                        )
                    )

            bank_reguly.zapisz_decyzje(
                conn,
                pozycja_id,
                decyzja="zatwierdzona",
                rodzaj=propozycja.rodzaj,
                okres=okres_koncowy,
                data_wplaty=data_koncowa,
            )
            for czesc in wplaty_zatwierdzone:
                bank_reguly.zapisz_wplate_decyzji(
                    conn, pozycja_id, wplata_id=czesc.wplata_id, utworzona=not czesc.dowiazana
                )
            dziennik.zapisz(
                conn,
                operacja="bank_propozycja_zatwierdzona",
                encja="wyciag_pozycja",
                encja_id=pozycja_id,
                dane_po={
                    "rodzaj": propozycja.rodzaj,
                    "okres": okres_koncowy,
                    "kwota_przelewu": str(propozycja.kwota),
                    "wplaty": [
                        {
                            "wplata_id": czesc.wplata_id,
                            "rodzaj": czesc.rodzaj,
                            "kwota": str(czesc.kwota),
                            "dowiazana": czesc.dowiazana,
                        }
                        for czesc in wplaty_zatwierdzone
                    ],
                },
            )
            return WynikZatwierdzeniaPropozycji(
                pozycja_id=pozycja_id,
                rodzaj=propozycja.rodzaj,
                okres=okres_koncowy,
                wplaty=tuple(wplaty_zatwierdzone),
            )


def _dowiaz_okres_obrotowy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wplata_id: int,
    okres_obrotowy_id: int,
) -> None:
    """Przelew wskazuje okres obrotowy, a dowiązana wpłata go nie ma: uzupełnia go usługa uzupełnienia okresu
    (z wpisem w dzienniku). Wpłata z innym okresem nie przechodzi między okresami przez dowiązanie: odmowa."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    aktualny = conn.execute("SELECT okres_obrotowy_id FROM wplata WHERE id = ?", (wplata_id,)).fetchone()[0]
    if aktualny is None:
        uslugi_podatki.ustal_okres_wplaty_cit(
            cfg, conn, kontekst=kontekst, id_wplaty=wplata_id, okres_obrotowy_id=okres_obrotowy_id
        )
    elif int(aktualny) != okres_obrotowy_id:
        raise BankError(
            f"Wpłata id={wplata_id} jest już przypisana do okresu nr {aktualny}, a przelew wskazuje okres nr "
            f"{okres_obrotowy_id}. Program nie przenosi wpłaty między okresami przy zatwierdzeniu; wybierz "
            "właściwy numer albo popraw wpłatę ręcznie.",
            kod="bank.okres_obrotowy_inny",
        )


def _wplata_z_propozycji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pozycja_id: int,
    propozycja: PropozycjaWpisu,
    rodzaj: str,
    okres: str,
    kwota: Decimal,
    data_tekst: str,
    daty: set[str],
    okres_obrotowy_id: int | None = None,
) -> WplataZatwierdzenia:
    """Wpłata jednej części przelewu: dowiązuje wpłatę z ewidencji, która już jest tą częścią, albo tworzy nową tą
    samą usługą co ekrany płatności (składki płatnika przez `zaplac_skladki_platnika`, reszta przez `zapisz_wplate`),
    po czym wiąże ją z pozycją wyciągu."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    istniejaca = _wplata_do_dowiazania(conn, rodzaj=rodzaj, okres=okres, kwota=kwota, daty=daty)
    if istniejaca is not None:
        if okres_obrotowy_id is not None:
            _dowiaz_okres_obrotowy(
                cfg, conn, kontekst=kontekst, wplata_id=istniejaca, okres_obrotowy_id=okres_obrotowy_id
            )
        _powiaz_wplate(conn, istniejaca, pozycja_id)
        return WplataZatwierdzenia(wplata_id=istniejaca, rodzaj=rodzaj, kwota=kwota, dowiazana=True, zdanie=None)
    uwagi = f"propozycja bankowa — pozycja wyciągu #{pozycja_id}: {propozycja.opis}"
    if propozycja.rodzaj == "zus":
        uwagi += f"; przelew {propozycja.kwota} zł, {rodzaj} {kwota} zł"
    zdanie: str | None = None
    if rodzaj == "skladki_zus_platnika":
        # Składki płatnika zapisuje ta sama usługa co ekran DRA: wpłata z okresem DRA, rejestrem
        # składek i, gdzie zasady tego wymagają, dekretem (spółka) albo kol. 15 (JDG).
        from eliczydlo.uslugi import place as uslugi_place

        wynik_wplaty = uslugi_place.zaplac_skladki_platnika(
            cfg,
            conn,
            kontekst=kontekst,
            okres=okres,
            data_tekst=data_tekst,
            kwota_tekst=str(kwota),
            uwagi=uwagi,
        )
        wplata_id = wynik_wplaty.wplata_id
        # Komunikat wpłaty niesie nkup i korektę CIT-8. Zatwierdzenie oddaje go do CLI, okna i strony.
        zdanie = wynik_wplaty.komunikat
    else:
        wplata_id = uslugi_podatki.zapisz_wplate(
            cfg,
            conn,
            kontekst=kontekst,
            rodzaj=rodzaj,
            data_tekst=data_tekst,
            okres=okres,
            kwota_tekst=str(kwota),
            uwagi=uwagi,
            okres_obrotowy_id=okres_obrotowy_id,
        )
    _powiaz_wplate(conn, wplata_id, pozycja_id)
    return WplataZatwierdzenia(wplata_id=wplata_id, rodzaj=rodzaj, kwota=kwota, dowiazana=False, zdanie=zdanie)


def odrzuc_propozycje(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst
) -> None:
    """Odrzuca propozycję dla pozycji wyciągu — pozycja nie wraca na listę
    propozycji, dopóki decyzja istnieje (wzorzec migracji 0031: „nic nie rób"
    nie jest równoznaczne z decyzją). Cofa ją `cofnij_decyzje_propozycji`. Odrzucić
    można tylko ISTNIEJĄCĄ propozycję: pozycja z fakturą albo bez propozycji nie
    ma czego odrzucać, a jej zablokowanie zamknęłoby ją przed dopasowaniem. Dziennik
    zapisuje opis pozycji, żeby po fakcie dało się stwierdzić, CO odrzucono."""
    from eliczydlo.bank import reguly as bank_reguly

    conn.row_factory = sqlite3.Row
    with operacja(conn, kontekst):
        with transakcja(conn):
            wiersz = _pozycja_do_decyzji(conn, pozycja_id)
            if bank_reguly.zbadaj(cfg, wiersz, bank_reguly.reguly(conn), conn=conn) is None:
                raise BankError(
                    f"Pozycja wyciągu id={pozycja_id} nie ma propozycji wpisu do odrzucenia.",
                    kod="bank.brak_propozycji",
                )
            bank_reguly.zapisz_decyzje(
                conn,
                pozycja_id,
                decyzja="odrzucona",
                rodzaj=None,
                okres=None,
                data_wplaty=None,
            )
            dziennik.zapisz(
                conn,
                operacja="bank_propozycja_odrzucona",
                encja="wyciag_pozycja",
                encja_id=pozycja_id,
                dane_po={"opis": wiersz["opis"]},
            )


@dataclass(frozen=True)
class WplataDecyzji:
    """Wpłata należąca do rozstrzygniętej propozycji (`bank_propozycja_wplata`, migracja 0422). `utworzona` mówi,
    czy cofnięcie usunie wpłatę (utworzyła ją decyzja), czy tylko ją odepnie (była wpisana wcześniej ręcznie)."""

    wplata_id: int
    rodzaj: str
    kwota: Decimal
    utworzona: bool


@dataclass(frozen=True)
class DecyzjaPropozycji:
    """Rozstrzygnięta propozycja wpisu (`bank_propozycja_decyzja`) razem z
    pozycją wyciągu i jej wpłatami, do pokazania na ekranie i do cofnięcia."""

    pozycja_id: int
    data: str  # data waluty pozycji, 'YYYY-MM-DD'
    kwota: Decimal  # kwota wypływu, dodatnia
    opis: str
    decyzja: str  # 'zatwierdzona' albo 'odrzucona'
    rodzaj: str | None
    okres: str | None
    wplaty: tuple[WplataDecyzji, ...]  # pusta dla odrzuconej i dla prowizji


def decyzje_propozycji(conn: sqlite3.Connection, *, okres: str | None = None) -> tuple[DecyzjaPropozycji, ...]:
    """Rozstrzygnięte propozycje wpisów pozycji danego miesiąca (`okres`,
    'RRRR-MM'; bez `okres` wszystkie). Czysty odczyt: ekran i cofnięcie czytają
    tę samą listę."""
    conn.row_factory = sqlite3.Row
    sql = (
        "SELECT d.pozycja_id, p.data_waluty, p.kwota, p.opis, d.decyzja, d.rodzaj, d.okres "
        "FROM bank_propozycja_decyzja d JOIN wyciag_pozycja p ON p.id = d.pozycja_id"
    )
    parametry: tuple[object, ...] = ()
    if okres is not None:
        kpir_model.wymagaj_format_miesiaca(okres)
        sql += " WHERE substr(p.data_waluty, 1, 7) = ?"
        parametry = (okres,)
    sql += " ORDER BY p.data_waluty, p.id"
    wplaty_po_pozycji: dict[int, list[WplataDecyzji]] = {}
    for w in conn.execute(
        "SELECT b.pozycja_id, b.wplata_id, w.rodzaj, w.kwota, b.wplata_utworzona "
        "FROM bank_propozycja_wplata b JOIN wplata w ON w.id = b.wplata_id ORDER BY b.id"
    ).fetchall():
        wplaty_po_pozycji.setdefault(int(w["pozycja_id"]), []).append(
            WplataDecyzji(
                wplata_id=int(w["wplata_id"]),
                rodzaj=str(w["rodzaj"]),
                kwota=Decimal(str(w["kwota"])),
                utworzona=bool(w["wplata_utworzona"]),
            )
        )
    return tuple(
        DecyzjaPropozycji(
            pozycja_id=int(r["pozycja_id"]),
            data=str(r["data_waluty"]),
            kwota=-Decimal(str(r["kwota"])),
            opis=str(r["opis"] or ""),
            decyzja=str(r["decyzja"]),
            rodzaj=r["rodzaj"],
            okres=r["okres"],
            wplaty=tuple(wplaty_po_pozycji.get(int(r["pozycja_id"]), [])),
        )
        for r in conn.execute(sql, parametry).fetchall()
    )


def cofnij_decyzje_propozycji(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst
) -> str | None:
    """Cofa decyzję o propozycji wpisu dla pozycji wyciągu. Pozycja wraca do
    nierozliczonych i znowu pokazuje się na liście propozycji.

    Wpłatę UTWORZONĄ przez zatwierdzenie usuwa ta sama usługa co `podatki
    wplata usun` (z wpisem w dzienniku). Wpłatę tylko DOWIĄZANĄ, wpisaną
    wcześniej ręcznie, odpina od pozycji i zostawia. Decyzja znika przed wpłatą,
    bo wiersz decyzji trzyma klucz obcy na wpłatę. Wszystko w jednej transakcji:
    cofnięcie udaje się w całości albo wcale.

    Odrzucenie cofa się tak samo, bez wpłaty: znika wiersz decyzji.

    Zwraca zdania z usunięcia wpłat (nkup składek płatnika przywrócony albo co zrobić) albo `None`."""
    from eliczydlo.bank import reguly as bank_reguly
    from eliczydlo.uslugi import podatki as uslugi_podatki

    conn.row_factory = sqlite3.Row
    zdania: list[str] = []
    with operacja(conn, kontekst):
        with transakcja(conn):
            decyzja = bank_reguly.decyzja_pozycji(conn, pozycja_id)
            if decyzja is None:
                raise BankError(
                    f"Pozycja wyciągu id={pozycja_id} nie ma decyzji o propozycji do cofnięcia.",
                    kod="bank.brak_decyzji",
                )
            przed = dict(decyzja)
            wplaty = bank_reguly.wplaty_decyzji(conn, pozycja_id)
            przed["wplaty"] = [dict(w) for w in wplaty]
            # Wiersze wiązania znikają przed wpłatami: wiązanie trzyma klucz obcy na wpłatę, a usunąć wpłatę można
            # dopiero po zdjęciu z nią decyzji (`podatki.usun_wplate` odmawia wpłaty z decyzją).
            conn.execute("DELETE FROM bank_propozycja_wplata WHERE pozycja_id = ?", (pozycja_id,))
            conn.execute("DELETE FROM bank_propozycja_decyzja WHERE id = ?", (decyzja["id"],))
            for w in wplaty:
                wplata_id = int(w["wplata_id"])
                if w["wplata_utworzona"]:
                    zdanie = uslugi_podatki.usun_wplate(cfg, conn, wplata_id, kontekst=kontekst)
                    if zdanie is not None:
                        zdania.append(zdanie)
                else:
                    _odepnij_wplate(conn, wplata_id)
            dziennik.zapisz(
                conn,
                operacja="bank_propozycja_cofnieta",
                encja="wyciag_pozycja",
                encja_id=pozycja_id,
                dane_przed=przed,
            )
    return " ".join(zdania) or None


def _odepnij_wplate(conn: sqlite3.Connection, wplata_id: int) -> None:
    """Odpina wpłatę wpisaną ręcznie od pozycji wyciągu. Wpłaty nie usuwa:
    była tu przed decyzją. Stan sprzed i po idzie do dziennika. Ustawienie
    NULL-i obu pól zgadza się z CHECK tabeli `wplata` i z tym, jak wpłata była
    wpisana przed dowiązaniem (dowiązanie bierze tylko wpłaty bez pozycji)."""
    przed = dict(conn.execute("SELECT * FROM wplata WHERE id = ?", (wplata_id,)).fetchone())
    conn.execute(
        "UPDATE wplata SET wyciag_pozycja_id = NULL, pewnosc_uzgodnienia = NULL WHERE id = ?",
        (wplata_id,),
    )
    po = dict(conn.execute("SELECT * FROM wplata WHERE id = ?", (wplata_id,)).fetchone())
    dziennik.zapisz(
        conn,
        operacja="wplata_odpieta_od_wyciagu",
        encja="wplata",
        encja_id=wplata_id,
        dane_przed=przed,
        dane_po=po,
    )


def rozstrzygnij_rozjazd_salda(
    conn: sqlite3.Connection, wyciag_id: int, *, uzasadnienie: str, kontekst: Kontekst
) -> None:
    """Rozstrzyga AKTUALNY rozjazd łańcucha sald wyciągu `wyciag_id` (para
    wyciąg + poprzednik, jak pokazuje `bank.salda.rozjazdy`). Program niczego
    nie przepina: zapisuje decyzję użytkownika z uzasadnieniem (migracja 0060).
    Odmawia, gdy wyciąg nie ma w tej chwili nierozstrzygniętego rozjazdu —
    wtedy nie ma czego rozstrzygać, a zapis byłby pustą decyzją."""
    from eliczydlo.bank import salda as bank_salda

    tekst = (uzasadnienie or "").strip()
    if not tekst:
        raise BankError(
            "Rozstrzygnięcie rozjazdu wymaga uzasadnienia — napisz, dlaczego salda się różnią.",
            kod="bank.rozjazd_bez_uzasadnienia",
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            rozjazd = next((r for r in bank_salda.rozjazdy(conn) if r.wyciag_id == wyciag_id), None)
            if rozjazd is None:
                raise BankError(
                    f"Wyciąg id={wyciag_id} nie ma aktualnego rozjazdu sald — nic do rozstrzygnięcia.",
                    kod="bank.rozjazd_nieaktualny",
                )
            if rozjazd.poprzedni_wyciag_id is None:
                raise BankError(
                    f"Wyciąg id={wyciag_id} nie ma poprzednika: plik nie ma waluty, a rachunek ma kilka walut, "
                    "więc nie wiadomo, do którego ciągu należy. Decyzja wymaga pary wyciągów, więc nic nie zapisano.",
                    kod="bank.rozjazd_bez_poprzednika",
                )
            conn.execute(
                "INSERT INTO bank_rozjazd_decyzja (wyciag_id, poprzedni_wyciag_id, uzasadnienie) VALUES (?, ?, ?)",
                (rozjazd.wyciag_id, rozjazd.poprzedni_wyciag_id, tekst),
            )
            dziennik.zapisz(
                conn,
                operacja="bank_rozjazd_rozstrzygniety",
                encja="bank_wyciag",
                encja_id=wyciag_id,
                dane_po={
                    "poprzedni_wyciag_id": rozjazd.poprzedni_wyciag_id,
                    "roznica": str(rozjazd.roznica),
                    "uzasadnienie": tekst,
                },
            )
