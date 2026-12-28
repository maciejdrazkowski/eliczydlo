"""Przekształcenie JDG w jednoosobową spółkę kapitałową: data wpisu do KRS i to, co z niej wynika.

Wpis zapisuje się w obu bazach, których dotyczy. Baza JDG (`rodzaj_ksiegi` = KPiR) pokazuje koniec
KPiR, wykaz składników majątku i spis z natury na dzień wpisu. Baza spółki (`ksiegi_handlowe`)
pokazuje początek ksiąg, termin ich otwarcia w skrzynce i stawkę CIT. Ta sama tabela
(`przeksztalcenie`, migracja 0199) służy obu, więc rodzaj księgi bazy wybiera skutki, a nie kod
wołający.

Datę wpisu człowiek wpisuje tą usługą (CLI, okno, strona), bo program jej z niczego nie wyprowadzi.
Błędnie wpisaną datę poprawia `korekta`, z wpisem w dzienniku, który niesie datę poprzednią i nową.
Program nie przenosi zobowiązań ani rozliczeń między podmiotami; sukcesja i tytuł wspólnika są
komunikatem do sprawdzenia."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.uslugi import zakonczenie as uslugi_zakonczenie
from eliczydlo.uslugi.kpir import wymagaj_kpir, wymagaj_ksiege_podatkowej
from eliczydlo.uslugi.wejscie import operacja

#: Termin otwarcia ksiąg na dzień zmiany formy prawnej (art. 12 ust. 1 pkt 3 ustawy o rachunkowości).
DNI_NA_OTWARCIE_KSIAG = 15

#: Fraza potwierdzenia korekty daty wpisu. Wpisuje ją człowiek w CLI i na stronie; okno potwierdza dialogiem.
FRAZA_KOREKTY = "KORYGUJ WPIS PRZEKSZTAŁCENIA"

_SUKCESJA = (
    "Sukcesja: jednoosobowa spółka powstała z przekształcenia wstępuje w przewidziane w przepisach "
    "prawa podatkowego prawa przekształcanego przedsiębiorcy związane z działalnością, z wyjątkiem praw, "
    "których nie można kontynuować na podstawie przepisów o opodatkowaniu spółek kapitałowych "
    "(art. 93a § 4 ustawy Ordynacja podatkowa). Program nie przenosi zobowiązań między podmiotami."
)
_WSPOLNIK = (
    "Tytuł wspólnika: wpisz i sprawdź tytuł ubezpieczenia wspólnika poleceniem "
    "`python -m eliczydlo podatki wspolnik-okres`; od tytułu zależy DRA wspólnika. "
    "Program tytułu nie ustala sam."
)


@dataclass(frozen=True)
class WynikPrzeksztalcenia:
    data_wpisu: date
    #: Co z dnia wpisu wynika. Tekst gotowy dla ekranu i CLI.
    konsekwencje: tuple[str, ...]
    dziennik_id: int


@dataclass(frozen=True)
class WynikKorekty:
    #: Data wpisu sprzed poprawki (zostaje w dzienniku jako `dane_przed`).
    data_poprzednia: date
    data_wpisu: date
    konsekwencje: tuple[str, ...]
    dziennik_id: int


@dataclass(frozen=True)
class StanPrzeksztalcenia:
    """Odczyt bez zapisu. `data_wpisu` jest `None`, gdy wpisu nie ma. `jdg` mówi, czy baza jest
    bazą JDG, w której wykaz i spis w ogóle się liczą."""

    data_wpisu: date | None
    jdg: bool
    konsekwencje: tuple[str, ...]


def konsekwencje(rodzaj_ksiegi: str, data_wpisu: date, koniec_9: date | None) -> tuple[str, ...]:
    """Zdania o skutkach wpisu dla bazy o podanym rodzaju ksiąg. Terminy liczy ta funkcja,
    a nie tekst; tekst tylko je podaje. `koniec_9` to koniec wyłączenia 9 % z lat podatkowych spółki
    (`podatki_cit.koniec_wylaczenia_9_procent`), `None`, gdy okresu od wpisu jeszcze nie ma."""
    termin_ksiag = data_wpisu + timedelta(days=DNI_NA_OTWARCIE_KSIAG)
    if rodzaj_ksiegi == "kpir":
        zdania = [
            f"Ostatni dzień KPiR JDG: {(data_wpisu - timedelta(days=1)).isoformat()}. "
            f"Od {data_wpisu.isoformat()} księgi prowadzi spółka.",
            f"Wykaz składników majątku na dzień {data_wpisu.isoformat()} (art. 24 ust. 3f ustawy o PIT): "
            "`python -m eliczydlo przeksztalcenie wykaz`.",
            f"Spis z natury na dzień {data_wpisu.isoformat()} ze stawką VAT każdej pozycji "
            "(art. 14 ust. 5 ustawy o VAT): `python -m eliczydlo przeksztalcenie spis`.",
            f"Zapisz tę samą datę wpisu ({data_wpisu.isoformat()}) w bazie spółki "
            "(bez niej CIT spółki nie zna przekształcenia).",
        ]
    else:
        if koniec_9 is not None:
            cit = (
                f"CIT: stawki 9 % nie stosuje się od {data_wpisu.isoformat()} do {koniec_9.isoformat()} "
                "(dwa pierwsze lata podatkowe spółki wg założonych okresów obrotowych, art. 19 ust. 1a pkt 2 "
                "ustawy o CIT), więc program liczy 19 %."
            )
        else:
            cit = (
                "CIT: stawki 9 % nie stosuje się w dwóch pierwszych latach podatkowych spółki "
                "(art. 19 ust. 1a pkt 2 ustawy o CIT). Daty tych lat podaje założony okres obrotowy od dnia wpisu: "
                "bez niego program nie liczy zaliczki CIT (`python -m eliczydlo ksiegi okres otworz`)."
            )
        zdania = [
            f"Księgi spółki od {data_wpisu.isoformat()}: otwarcie w ciągu {DNI_NA_OTWARCIE_KSIAG} dni, "
            f"do {termin_ksiag.isoformat()} (art. 12 ust. 1 pkt 3 ustawy o rachunkowości). "
            "Do czasu otwarcia termin jest w skrzynce.",
            cit,
        ]
    zdania.append(_SUKCESJA)
    zdania.append(_WSPOLNIK)
    return tuple(zdania)


def _okres_niezgodny_z_wpisem(cfg: Konfiguracja, conn: sqlite3.Connection, wpis: date) -> tuple[str, ...]:
    """Pierwszy okres obrotowy spółki, który nie zaczyna się w dniu wpisu do KRS. Liczony z bazy, a nie z korekty,
    więc widać go w stanie także po kolejnej korekcie. Program nie ma polecenia zmiany ani usunięcia okresu."""
    if cfg.rodzaj_ksiegi != "ksiegi_handlowe":
        return ()
    pierwszy = conn.execute("SELECT nazwa, data_od FROM okres_obrotowy ORDER BY data_od LIMIT 1").fetchone()
    if pierwszy is None or pierwszy[1] == wpis.isoformat():
        return ()
    return (
        f"Niezgodny okres: pierwszy okres obrotowy „{pierwszy[0]}” zaczyna się {pierwszy[1]}, a spółka zaczyna się "
        f"{wpis.isoformat()} (wpis do KRS). Program nie ma polecenia zmiany ani usunięcia okresu, więc okres zostaje; "
        "zgodność trzeba sprawdzić w księgach.",
    )


def stan(cfg: Konfiguracja, conn: sqlite3.Connection) -> StanPrzeksztalcenia:
    """Czysty odczyt: data wpisu z bazy i skutki dla rodzaju ksiąg tej bazy."""
    wpis = podatki_cit.wpis_przeksztalcenia(conn)
    return StanPrzeksztalcenia(
        data_wpisu=wpis,
        jdg=cfg.rodzaj_ksiegi == "kpir",
        konsekwencje=(
            (
                *_okres_niezgodny_z_wpisem(cfg, conn, wpis),
                *konsekwencje(cfg.rodzaj_ksiegi, wpis, podatki_cit.koniec_wylaczenia_9_procent(conn, wpis)),
            )
            if wpis is not None
            else ()
        ),
    )


def _dzisiaj() -> date:
    """Dzisiejsza data, z którą porównuje się data wpisu. Testy podmieniają ją przez monkeypatch."""
    return date.today()


def _sprawdz_date_wpisu(cfg: Konfiguracja, conn: sqlite3.Connection, data_wpisu: date) -> None:
    """Sprawdzian daty wspólny dla zapisu i korekty: nie z przyszłości, w bazie JDG nie przed rozpoczęciem
    działalności i bez wpisów KPiR ani przychodów ryczałtu na tę datę albo po niej. Program nie przesuwa tych wpisów, więc odmawia.
    W bazie spółki bez dekretów z datą przed tą datą, bo spółka istnieje od wpisu."""
    dzisiaj = _dzisiaj()
    if data_wpisu > dzisiaj:
        raise NieprawidloweDaneError(
            f"Data wpisu {data_wpisu.isoformat()} jest późniejsza niż dziś ({dzisiaj.isoformat()}). "
            "Wpis do KRS to zdarzenie, które już zaszło; popraw datę.",
            kod="przeksztalcenie.data_z_przyszlosci",
        )
    if cfg.rodzaj_ksiegi == "kpir" and data_wpisu < cfg.data_rozpoczecia:
        raise NieprawidloweDaneError(
            f"Data wpisu {data_wpisu.isoformat()} wypada przed rozpoczęciem działalności "
            f"({cfg.data_rozpoczecia.isoformat()}).",
            kod="przeksztalcenie.data_przed_startem",
        )
    if cfg.rodzaj_ksiegi == "kpir":
        # Księga JDG kończy się dzień przed wpisem do KRS. Wpis KPiR albo przychód ryczałtu (ta sama baza JDG)
        # z tą datą lub późniejszą znaczy, że data jest za wczesna; program nie przesuwa wpisów, więc odmawia,
        # zamiast zostawiać księgę z wpisami po dacie wpisu.
        pierwszy_kpir = conn.execute(
            "SELECT MIN(data_zdarzenia) FROM kpir_wpis WHERE data_zdarzenia >= ?",
            (data_wpisu.isoformat(),),
        ).fetchone()[0]
        pierwszy_ryczalt = conn.execute(
            "SELECT MIN(data_uzyskania) FROM ryczalt_przychod WHERE data_uzyskania >= ?",
            (data_wpisu.isoformat(),),
        ).fetchone()[0]
        zrodla = []
        if pierwszy_kpir is not None:
            zrodla.append(f"w KPiR są wpisy z {pierwszy_kpir} i późniejsze")
        if pierwszy_ryczalt is not None:
            zrodla.append(f"w ewidencji ryczałtu są przychody z {pierwszy_ryczalt} i późniejsze")
        if zrodla:
            raise NieprawidloweDaneError(
                f"Data wpisu {data_wpisu.isoformat()} jest za wczesna: {' oraz '.join(zrodla)}, "
                "a księga JDG kończy się dzień przed wpisem do KRS. Program nie przesuwa wpisów KPiR ani przychodów "
                "ryczałtu, więc popraw datę albo najpierw wpisy.",
                kod="przeksztalcenie.kpir_po_dacie",
            )
    if cfg.rodzaj_ksiegi == "ksiegi_handlowe":
        # Spółka istnieje od chwili wpisu do KRS, więc zapis w jej księgach przed tą datą nie ma podstawy.
        # Program nie przesuwa dekretów, więc odmawia, zamiast zostawiać zapisy przed wpisem.
        liczba, pierwszy = conn.execute(
            "SELECT COUNT(*), MIN(data_operacji) FROM dekret WHERE data_operacji < ?",
            (data_wpisu.isoformat(),),
        ).fetchone()
        if liczba:
            raise NieprawidloweDaneError(
                f"Data wpisu {data_wpisu.isoformat()} jest za późna: w księgach spółki są dekrety z datą przed nią. "
                f"Liczba dekretów przed tą datą: {liczba}; pierwszy z {pierwszy}. Program nie przesuwa dekretów, "
                f"więc data wpisu nie może być późniejsza niż {pierwszy}.",
                kod="przeksztalcenie.dekrety_przed_wpisem",
            )


def zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    data_wpisu: date,
    *,
    kontekst: Kontekst,
) -> WynikPrzeksztalcenia:
    """Zapisuje datę wpisu do KRS w dzienniku zdarzeń i w tabeli `przeksztalcenie`.

    Druga data to decyzja, której program nie podejmuje, więc odmawia. Datę sprawdza `_sprawdz_date_wpisu`,
    ta sama reguła co przy korekcie."""
    if podatki_cit.wpis_przeksztalcenia(conn) is not None:
        raise NieprawidloweDaneError(
            "Wpis przekształcenia jest już w bazie. Druga data to decyzja, której program nie podejmuje.",
            kod="przeksztalcenie.juz_zapisany",
        )
    _sprawdz_date_wpisu(cfg, conn, data_wpisu)
    with operacja(conn, kontekst):
        with transakcja(conn):
            conn.execute(
                "INSERT INTO przeksztalcenie (id, data_wpisu_krs) VALUES (1, ?)",
                (data_wpisu.isoformat(),),
            )
            wpis_id = dziennik.zapisz(
                conn,
                "przeksztalcenie",
                "przeksztalcenie",
                dane_po={"data_wpisu_krs": data_wpisu.isoformat()},
            )
    return WynikPrzeksztalcenia(
        data_wpisu=data_wpisu,
        konsekwencje=(
            *_okres_niezgodny_z_wpisem(cfg, conn, data_wpisu),
            *konsekwencje(cfg.rodzaj_ksiegi, data_wpisu, podatki_cit.koniec_wylaczenia_9_procent(conn, data_wpisu)),
        ),
        dziennik_id=wpis_id,
    )


def _wymagaj_wpisu(conn: sqlite3.Connection) -> date:
    wpis = podatki_cit.wpis_przeksztalcenia(conn)
    if wpis is None:
        raise NieprawidloweDaneError(
            "Brak wpisu przekształcenia: najpierw zapisz datę wpisu do KRS "
            "(`python -m eliczydlo przeksztalcenie zapisz --data RRRR-MM-DD`).",
            kod="przeksztalcenie.brak_wpisu",
        )
    return wpis


def korekta(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    data_nowa: date,
    *,
    kontekst: Kontekst,
) -> WynikKorekty:
    """Poprawia błędnie wpisaną datę wpisu do KRS. Ta sama data co zapisany wpis to nic do poprawy, więc odmowa.
    Nową datę sprawdza `_sprawdz_date_wpisu`, jak przy zapisie. Odmowa także wtedy, gdy na dotychczasowej dacie
    leży zapisany spis z natury (remanent końcowy): program nie przesuwa remanentu, więc zmiana daty zostawiłaby go
    na złym dniu. W spółce okres obrotowy zaczynający się na dotychczasowej dacie zostaje, a wynik go wymienia jako
    niezgodny (program nie ma drogi zmiany ani usunięcia okresu). Zmiana idzie w jednej transakcji z wpisem w dzienniku,
    który niesie datę poprzednią i nową."""
    stara = _wymagaj_wpisu(conn)
    if data_nowa == stara:
        raise NieprawidloweDaneError(
            f"Wpis przekształcenia jest już na {stara.isoformat()}; nie ma czego poprawiać.",
            kod="przeksztalcenie.korekta_bez_zmiany",
        )
    _sprawdz_date_wpisu(cfg, conn, data_nowa)
    spis = conn.execute(
        "SELECT 1 FROM remanent WHERE typ = 'koncowy' AND data = ?",
        (stara.isoformat(),),
    ).fetchone()
    if spis is not None:
        raise NieprawidloweDaneError(
            f"Na dzień {stara.isoformat()} jest zapisany spis z natury (remanent końcowy). Program nie przesuwa "
            "remanentu, więc nie zmieni daty wpisu, na której stoi spis.",
            kod="przeksztalcenie.korekta_spis_zapisany",
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            conn.execute(
                "UPDATE przeksztalcenie SET data_wpisu_krs = ? WHERE id = 1",
                (data_nowa.isoformat(),),
            )
            wpis_id = dziennik.zapisz(
                conn,
                "przeksztalcenie.korekta",
                "przeksztalcenie",
                dane_przed={"data_wpisu_krs": stara.isoformat()},
                dane_po={"data_wpisu_krs": data_nowa.isoformat()},
            )
    # Zmiana daty w bazie JDG zostawia w spółce starą datę, więc przypomnienie idzie na wynik tylko dla tej bazy.
    przypomnienie = (
        ("Popraw datę także w drugiej bazie, bo CIT spółki liczy przekształcenie z tej daty.",)
        if cfg.rodzaj_ksiegi == "kpir"
        else ()
    )
    return WynikKorekty(
        data_poprzednia=stara,
        data_wpisu=data_nowa,
        konsekwencje=(
            *_okres_niezgodny_z_wpisem(cfg, conn, data_nowa),
            *konsekwencje(cfg.rodzaj_ksiegi, data_nowa, podatki_cit.koniec_wylaczenia_9_procent(conn, data_nowa)),
            *przypomnienie,
        ),
        dziennik_id=wpis_id,
    )


def wykaz(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[kpir_srodki_trwale.WierszWykazu, ...]:
    """Wykaz składników majątku na dzień wpisu (art. 24 ust. 3f ustawy o PIT). Tylko JDG. Czysty odczyt."""
    wymagaj_kpir(cfg)
    return kpir_srodki_trwale.wykaz_skladnikow_na_dzien(conn, _wymagaj_wpisu(conn))


def zapisz_spis(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    wiersze: tuple[str, ...],
    *,
    kontekst: Kontekst,
    spis_pusty: bool,
) -> uslugi_zakonczenie.WynikSpisu:
    """Remanent końcowy na dzień wpisu: ta sama funkcja co spis przy zakończeniu działalności, z tą samą bramą księgi."""
    wymagaj_ksiege_podatkowej(cfg)
    return uslugi_zakonczenie.zapisz_spis_na_dzien(
        cfg, conn, _wymagaj_wpisu(conn), wiersze, kontekst=kontekst, spis_pusty=spis_pusty
    )
