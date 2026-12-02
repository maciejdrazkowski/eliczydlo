"""Kompozycja `ksef dosylka` + uzupełnienie kolumny 3 KPIR + eksport
,
oraz brama do rozstrzygania nierozstrzygniętych prób wysyłki.

Po udanej dosyłce faktury wystawionej w trybie offline24,
uzupełnia kolumnę 3 (nr KSeF) odpowiadającego wpisu
KPIR przez `kpir.zamkniecie.uzupelnij_nr_ksef` — jedyny dozwolony
wyjątek od blokady zamkniętego miesiąca z użyty tu wprost, bez
budowania drugiego mechanizmu.

Ta sama kompozycja obowiązuje po rozstrzygnięciu przerwanej wysyłki na
„doszła": faktura dostaje numer KSeF dokładnie tak, jakby wysyłka się
udała, więc kolumna 3 KPIR musi zostać uzupełniona tą samą drogą — inaczej
faktura odzyskana po awarii miałaby w księdze pustą kolumnę 3, a nikt by
się o tym nie dowiedział."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import httpx

from eliczydlo.core import dziennik, podmiot
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst, ustaw
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.ksef import dosylka as ksef_dosylka
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.ksef import pull as ksef_pull
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.uslugi.faktury import OdswiezenieWizualizacji, odswiez_wizualizacje
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class UzupelnienieKolumny3:
    """Co się stało z kolumną 3 (nr KSeF) wpisu KPIR odpowiadającego
    fakturze, która właśnie dostała numer KSeF."""

    #: Id wpisu KPIR, którego kolumna 3 została (albo była już)
    #: uzupełniona; `None`, jeśli faktura nie miała nadanego numeru KSeF
    #: albo brak odpowiadającego wpisu KPIR.
    kpir_wpis_id: int | None = None
    #: `True` wyłącznie, gdy numer KSeF jest znany, a mimo to nie
    #: znaleziono wpisu KPIR ze `zrodlo_id` tej faktury.
    brak_wpisu_kpir: bool = False
    #: Wartość kolumny 3 SPRZED tego wywołania, jeśli była już
    #: uzupełniona wcześniej (wtedy `uzupelniono_teraz` jest `False`).
    kolumna_juz_wypelniona: str | None = None
    uzupelniono_teraz: bool = False
    eksport: list[Path] = field(default_factory=list)


def _uzupelnij_kolumne3(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_id: int,
    numer: str,
    nr_ksef: str | None,
) -> UzupelnienieKolumny3:
    """Wspólny dla dosyłki i rozstrzygania krok „faktura ma już numer
    KSeF — wpisz go do księgi". Idempotentny: kolumna raz wypełniona nie
    jest nadpisywana."""
    if not nr_ksef:
        return UzupelnienieKolumny3()

    conn.row_factory = sqlite3.Row
    wpis = conn.execute(
        "SELECT id, kol3_nr_ksef FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' "
        "AND zrodlo_id = ?",
        (faktura_id,),
    ).fetchone()
    if wpis is None:
        return UzupelnienieKolumny3(brak_wpisu_kpir=True)
    if wpis["kol3_nr_ksef"]:
        return UzupelnienieKolumny3(
            kpir_wpis_id=wpis["id"], kolumna_juz_wypelniona=wpis["kol3_nr_ksef"]
        )

    kpir_zamkniecie.uzupelnij_nr_ksef(conn, wpis["id"], nr_ksef)
    return UzupelnienieKolumny3(
        kpir_wpis_id=wpis["id"],
        uzupelniono_teraz=True,
        eksport=eksportuj_po_zmianie(cfg, conn, int(numer.split("/")[1])),
    )


@dataclass(frozen=True)
class WynikDosylkiPozycji:
    dosylka: ksef_dosylka.WynikDosylkiFaktury
    #: Id wpisu KPIR, którego kolumna 3 została (albo była już)
    #: uzupełniona; `None`, jeśli faktura nie miała nadanego numeru KSeF
    #: (`dosylka.nr_ksef` puste) albo brak odpowiadającego wpisu KPIR.
    kpir_wpis_id: int | None
    #: `True` wyłącznie, gdy `dosylka.nr_ksef` jest ustawione, a mimo to
    #: nie znaleziono wpisu KPIR ze `zrodlo_id=dosylka.faktura_id`.
    brak_wpisu_kpir: bool
    #: Wartość kolumny 3 SPRZED tego wywołania, jeśli była już
    #: uzupełniona wcześniej (wtedy `uzupelniono_teraz` jest `False`).
    kolumna_juz_wypelniona: str | None
    uzupelniono_teraz: bool
    eksport: list[Path]
    #: PDF odświeżony numerem KSeF nadanym przy dosyłce. Faktura
    #: wystawiona offline dostała wizualizację BEZ numeru — dopóki jej się
    #: nie odtworzy, na dysku leży dokument zaprzeczający księdze.
    wizualizacja: OdswiezenieWizualizacji = OdswiezenieWizualizacji()


def dosylka_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodowisko: str | None = None,
    http: httpx.Client | None = None,
) -> list[WynikDosylkiPozycji]:
    with operacja(conn, kontekst):
        conn.row_factory = sqlite3.Row

        wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko=srodowisko, http=http)

        pozycje: list[WynikDosylkiPozycji] = []
        for wynik in wyniki:
            kpir = _uzupelnij_kolumne3(
                cfg,
                conn,
                faktura_id=wynik.faktura_id,
                numer=wynik.numer,
                nr_ksef=wynik.nr_ksef,
            )
            pozycje.append(
                WynikDosylkiPozycji(
                    dosylka=wynik,
                    kpir_wpis_id=kpir.kpir_wpis_id,
                    brak_wpisu_kpir=kpir.brak_wpisu_kpir,
                    kolumna_juz_wypelniona=kpir.kolumna_juz_wypelniona,
                    uzupelniono_teraz=kpir.uzupelniono_teraz,
                    eksport=kpir.eksport,
                    wizualizacja=(
                        odswiez_wizualizacje(cfg, conn, wynik.faktura_id)
                        if wynik.nr_ksef
                        else OdswiezenieWizualizacji()
                    ),
                )
            )

        return pozycje


@dataclass(frozen=True)
class WynikRozstrzygnieciaProby:
    rozstrzygniecie: ksef_rozstrzygnij.WynikRozstrzygniecia
    kpir: UzupelnienieKolumny3
    #: PDF odświeżony numerem KSeF, który dojechał dopiero teraz. Pusty
    #: (bez ścieżki i bez powodu odmowy), gdy faktura numeru nie dostała
    #: — przy „nie doszła" nie ma czego odświeżać.
    wizualizacja: OdswiezenieWizualizacji = OdswiezenieWizualizacji()


def otwarte_proby(
    conn: sqlite3.Connection, *, okres: str | None = None
) -> list[sqlite3.Row]:
    """Nierozstrzygnięte próby wysyłki — odczyt, nic nie mutuje. Brama
    istnieje, żeby okno i wiersz poleceń miały jedno wejście do tego
    tematu, obok dwóch operacji rozstrzygających niżej.

    `okres` zawęża do prób, które
    blokują zamknięcie TEGO miesiąca — bez niego zachowanie jak dotąd:
    wszystkie otwarte próby w bazie. Wybór daty (faktury, nie próby) i
    zasada „faktura bez daty należy do każdego okresu" opisane w
    `ksef.proba.otwarte_proby`, który tu jedynie deleguje."""
    return ksef_proba.otwarte_proby(conn, okres=okres)


def rozstrzygnij_probe(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    proba_id: int,
    *,
    kontekst: Kontekst,
    http: httpx.Client | None = None,
) -> WynikRozstrzygnieciaProby:
    """Pyta KSeF o rzeczywisty stan faktury z otwartej próby i — gdy
    faktura tam jest — domyka księgę tak samo jak udana dosyłka."""
    with operacja(conn, kontekst):
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=http)
        return WynikRozstrzygnieciaProby(
            rozstrzygniecie=wynik,
            kpir=_uzupelnij_kolumne3(
                cfg,
                conn,
                faktura_id=wynik.faktura_id,
                numer=wynik.numer,
                nr_ksef=wynik.nr_ksef if wynik.wynik == "doszla" else None,
            ),
            wizualizacja=(
                odswiez_wizualizacje(cfg, conn, wynik.faktura_id)
                if wynik.wynik == "doszla"
                else OdswiezenieWizualizacji()
            ),
        )


def rozstrzygnij_probe_recznie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    proba_id: int,
    *,
    kontekst: Kontekst,
    doszla: bool,
    uzasadnienie: str,
    nr_ksef: str | None = None,
    potwierdzono: bool = False,
) -> WynikRozstrzygnieciaProby:
    """Zapisuje stan zastany przez człowieka w aplikacji KSeF — droga
    awaryjna na wypadek, gdy KSeF nie odpowiada, a termin goni."""
    with operacja(conn, kontekst):
        wynik = ksef_rozstrzygnij.rozstrzygnij_recznie(
            conn,
            proba_id,
            doszla=doszla,
            uzasadnienie=uzasadnienie,
            nr_ksef=nr_ksef,
            potwierdzono=potwierdzono,
        )
        return WynikRozstrzygnieciaProby(
            rozstrzygniecie=wynik,
            kpir=_uzupelnij_kolumne3(
                cfg,
                conn,
                faktura_id=wynik.faktura_id,
                numer=wynik.numer,
                nr_ksef=wynik.nr_ksef if wynik.wynik == "doszla" else None,
            ),
            wizualizacja=(
                odswiez_wizualizacje(cfg, conn, wynik.faktura_id)
                if wynik.wynik == "doszla"
                else OdswiezenieWizualizacji()
            ),
        )


class PominiecieFakturyZakupuError(RuntimeError):
    """Odmowa pominięcia albo cofnięcia pominięcia faktury zakupu.

    Jedna klasa na cztery odmowy (brak faktury, faktura zaksięgowana,
    miesiąc zamknięty, pusty powód), bo wołający — CLI i okno — robi
    z każdą z nich dokładnie to samo: pokazuje treść i nic nie zmienia.
    Rozdrabnianie na cztery klasy dałoby cztery `except` bez ani jednej
    gałęzi, która by je różnicowała."""


class EksportPoDecyzjiError(PominiecieFakturyZakupuError):
    """Decyzja ZAPISANA w bazie, eksport CSV NIE odświeżony.

    Osobna klasa, mimo argumentu z klasy nadrzędnej, bo mówi coś
    przeciwnego niż tamte cztery: tam nic się nie stało, tutaj stało się
    połowicznie. Dziedziczy z `PominiecieFakturyZakupuError`, żeby
    wołający, który dziś łapie jedną klasę (CLI, okno), nie przepuścił
    tego tracebackiem, dopóki nie zdecyduje, że chce rozróżniać."""


def _odswiez_eksport_po_decyzji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_id: int,
    numer_faktury: str,
) -> Path:
    """Regeneracja `dane/eksport/faktury-zakup.csv` po zapisanej decyzji
    — z osobnym śladem, gdy plik NIE dał się zapisać.

    Eksport idzie po commicie i poza transakcją, i inaczej być nie może:
    plik ma pokazywać stan ZATWIERDZONY. Skutkiem jest to, że błąd zapisu
    (katalog tylko do odczytu, dysk pełny, plik trzymany przez inny
    program) zostawia rozjazd — decyzja JEST w bazie, a CSV, jedyny ślad
    faktur zakupu idący do gita, dalej pokazuje stan sprzed niej.

    Bez tej obsługi rozjazd wychodził `OSError`-em, którego handlery CLI
    nie łapią, i nie zostawiał po sobie ani jednego wiersza: `git diff
    dane/eksport/` czysty, dziennik mówi „pominięta", plik mówi „nie".
    Tu rozjazd dostaje własny wpis w dzienniku i komunikat, który nazywa
    go wprost i podaje drogę wyjścia."""
    try:
        return ksef_pull.eksportuj_csv(cfg, conn)
    except OSError as blad:
        sciezka = cfg.sciezka("eksport") / "faktury-zakup.csv"
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                operacja="eksport_faktur_zakupu_nieudany",
                encja="faktura_zakupu",
                encja_id=faktura_id,
                dane_po={
                    "sciezka": str(sciezka),
                    "blad": f"{type(blad).__name__}: {blad}",
                    "numer_faktury": numer_faktury,
                },
            )
        raise EksportPoDecyzjiError(
            f"Decyzja o fakturze {numer_faktury} (id={faktura_id}) ZOSTAŁA "
            f"zapisana w bazie, ale eksport {sciezka} NIE został odświeżony "
            f"({type(blad).__name__}: {blad}). Plik pokazuje stan sprzed tej "
            "decyzji — nie bierz go teraz za odpowiedź dla urzędu. Gdy "
            "przyczyna zniknie (zamknij program trzymający plik, zwolnij "
            "miejsce, zdejmij tylko-do-odczytu z katalogu), odśwież go "
            "poleceniem `python -m eliczydlo ksef pull` — regeneruje ten "
            "plik na końcu pobrania i jest jedyną drogą działającą po OBU "
            "decyzjach. Powtórzenie `ksef pomin --faktura-id "
            f"{faktura_id} --powod ...` też przepisze plik, ale "
            "`ksef cofnij-pominiecie` powtórzone NIE — za drugim razem "
            "odmawia, bo nie ma już czego cofać."
        ) from blad


def _faktura_zakupu_do_pominiecia(
    conn: sqlite3.Connection, faktura_id: int
) -> sqlite3.Row:
    """Odczyt faktury i DWIE bramki wspólne obu kierunkom decyzji.

    Miesiąc zamknięty odmawia w OBIE strony:
    zamknięty miesiąc jest zapieczętowany, a zmiana
    decyzji o dowodzie po pieczęci jest osobną decyzją i osobną drogą
    (`kpir otworz-miesiac`), nie skutkiem ubocznym pominięcia. Symetria
    jest tu regułą, nie wygodą — pominięcie odwracalne po zamknięciu,
    a nieodwracalne przed nim, byłoby zachętą do zamykania miesiąca po
    to, żeby coś odkręcić.

    `status_ksiegowania = 'zaksiegowana'` odmawia tylko przy pominięciu
    (patrz `pomin_fakture_zakupu`); tutaj jest odczytane, nie ocenione."""
    conn.row_factory = sqlite3.Row
    faktura = conn.execute(
        "SELECT id, numer_faktury, data_wystawienia, status_ksiegowania "
        "FROM faktura_zakupu WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if faktura is None:
        raise PominiecieFakturyZakupuError(
            f"Nie ma faktury zakupu id={faktura_id} w bazie."
        )

    okres = str(faktura["data_wystawienia"])[:7]
    if kpir_zamkniecie.czy_zamkniety(conn, okres):
        raise PominiecieFakturyZakupuError(
            f"Miesiąc {okres} jest zamknięty — decyzji o fakturze "
            f"{faktura['numer_faktury']} (id={faktura_id}) nie wolno teraz "
            "zmieniać. Otwórz miesiąc, jeśli to naprawdę ta decyzja."
        )
    # `fetchone` jest typowane jako `Any`. Jawne zawezenie tutaj,
    # nie u wolajacych: kazdy z nich odczytuje kolumny po nazwie i bez
    # tego dostawalby `Any`, ktore mypy przepuszcza wszedzie dalej.
    assert isinstance(faktura, sqlite3.Row)
    return faktura


def pomin_fakture_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    powod: str,
    kontekst: Kontekst,
) -> Path:
    """Zapis decyzji „nie księguję tej faktury" (migracja 0039).

    Faktura ZOSTAJE w bazie jako pobrana i nietknięta — ta funkcja nie
    dotyka ani jednej kolumny `faktura_zakupu`. Przestaje za to blokować
    zamknięcie miesiąca i wysyłkę, bo `ksef.widok.faktury_zakupu_roku`
    (jedyne miejsce liczące `mozna_zaksiegowac`) czyta tę tabelę
    złączeniem.

    ODMAWIA dla faktury już zaksięgowanej: faktura w księdze jest
    elementem KPiR, a wypisanie jej stamtąd to storno, nie pominięcie —
    program nie ma prawa zrobić z jednego drugiego po cichu.

    ODMAWIA dla pustego powodu, zanim dotknie bazy. `CHECK (trim(powod)
    <> '')` w migracji też to złapie, ale wtedy właściciel dostałby
    `IntegrityError` zamiast zdania o tym, czego brakuje (reguła 5).

    Zwraca ścieżkę zregenerowanego `dane/eksport/faktury-zakup.csv` —
    odpowiedź dla urzędu ma istnieć POZA plikiem `.db`, w pliku, który
    idzie do gita."""
    if not powod.strip():
        raise PominiecieFakturyZakupuError(
            "Powód pominięcia jest obowiązkowy. Faktura wystawiona na NIP "
            "firmy istnieje w rejestrze Ministerstwa Finansów niezależnie od "
            "tego, co zrobi ten program — powód jest odpowiedzią, której "
            "przy kontroli krzyżowej zabraknie."
        )

    with operacja(conn, kontekst):
        with transakcja(conn):
            faktura = _faktura_zakupu_do_pominiecia(conn, faktura_id)
            if faktura["status_ksiegowania"] == "zaksiegowana":
                raise PominiecieFakturyZakupuError(
                    f"Faktura {faktura['numer_faktury']} (id={faktura_id}) jest już "
                    "zaksięgowana — jest elementem KPiR i pominięcie jej teraz "
                    "nie usunęłoby wpisu z księgi. Wycofanie z księgi to storno, "
                    "osobna decyzja i osobna droga."
                )

            # Stan SPRZED decyzji, odczytany PRZED upsertem. Drugie
            # `ksef pomin` tej samej faktury NADPISUJE powód, a wpis
            # dziennika bez `dane_przed` nie powiedziałby, co ten nowy
            # powód zastąpił — czyli o zmianie decyzji zostałby ślad
            # mówiący wyłącznie o jej skutku. `cofnij_pominiecie` niżej
            # wypełnia `dane_przed` od początku; to ta sama reguła.
            poprzednie = conn.execute(
                "SELECT powod FROM pominiecie_faktury_zakupu "
                "WHERE faktura_zakupu_id = ?",
                (faktura_id,),
            ).fetchone()

            # `RETURNING id`, nie `kursor.lastrowid`. Po gałęzi
            # `ON CONFLICT DO UPDATE` nie powstaje żaden nowy wiersz, a
            # `lastrowid` zwraca wtedy rowid OSTATNIEGO udanego INSERT-u na
            # TYM POŁĄCZENIU — przy drugim pominięciu tej samej faktury jest
            # nim wiersz `dziennik_zdarzen` z pierwszego. Wpis dziennika
            # wskazywałby więc cudzą encję, a `wpisy_encji` gubiłoby
            # historię tej faktury. Gałąź `or` nie ratowała: `lastrowid`
            # jest wtedy niezerowy, tylko obcy. SQLite zwraca `id` także po
            # UPDATE od 3.35 (venv projektu: 3.50.4).
            zwrocone = conn.execute(
                "INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) "
                "VALUES (?, ?) "
                "ON CONFLICT (faktura_zakupu_id) DO UPDATE SET "
                "powod = excluded.powod, "
                "pominieto_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                "RETURNING id",
                (faktura_id, powod.strip()),
            ).fetchall()
            wiersz_id = int(zwrocone[0][0])
            dziennik.zapisz(
                conn,
                operacja="faktura_zakupu_pominieta",
                encja="pominiecie_faktury_zakupu",
                encja_id=wiersz_id,
                dane_przed=(
                    None
                    if poprzednie is None
                    else {
                        "faktura_zakupu_id": faktura_id,
                        "numer_faktury": faktura["numer_faktury"],
                        "powod": poprzednie["powod"],
                    }
                ),
                dane_po={
                    "faktura_zakupu_id": faktura_id,
                    "numer_faktury": faktura["numer_faktury"],
                    "powod": powod.strip(),
                },
            )

        return _odswiez_eksport_po_decyzji(
            cfg,
            conn,
            faktura_id=faktura_id,
            numer_faktury=str(faktura["numer_faktury"]),
        )


def cofnij_pominiecie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
) -> Path:
    """Droga powrotna z pominięcia — blokada zamknięcia wraca, faktura
    znów czeka na zaksięgowanie.

    ODMAWIA po zamknięciu miesiąca, symetrycznie do `pomin_fakture_zakupu`
    (`_faktura_zakupu_do_pominiecia`). ODMAWIA też, gdy nie ma czego
    cofać: „cofnięto" wypisane o fakturze, która nigdy nie była pominięta,
    byłoby deklaracją bez zdarzenia.

    Zwraca ścieżkę zregenerowanego eksportu — tak samo jak pominięcie,
    bo ślad w `dane/eksport/faktury-zakup.csv` ma pokazywać stan
    AKTUALNY, nie tylko moment decyzji."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            faktura = _faktura_zakupu_do_pominiecia(conn, faktura_id)
            wiersz = conn.execute(
                "SELECT id, powod FROM pominiecie_faktury_zakupu "
                "WHERE faktura_zakupu_id = ?",
                (faktura_id,),
            ).fetchone()
            if wiersz is None:
                raise PominiecieFakturyZakupuError(
                    f"Faktura {faktura['numer_faktury']} (id={faktura_id}) nie jest "
                    "pominięta — nie ma czego cofać."
                )

            conn.execute(
                "DELETE FROM pominiecie_faktury_zakupu WHERE faktura_zakupu_id = ?",
                (faktura_id,),
            )
            dziennik.zapisz(
                conn,
                operacja="faktura_zakupu_pominiecie_cofniete",
                encja="pominiecie_faktury_zakupu",
                encja_id=int(wiersz["id"]),
                dane_przed={
                    "faktura_zakupu_id": faktura_id,
                    "numer_faktury": faktura["numer_faktury"],
                    "powod": wiersz["powod"],
                },
            )

        return _odswiez_eksport_po_decyzji(
            cfg,
            conn,
            faktura_id=faktura_id,
            numer_faktury=str(faktura["numer_faktury"]),
        )


def pull_i_zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodowisko: str | None = None,
    od_daty: date | None = None,
    http: httpx.Client | None = None,
) -> ksef_pull.WynikPull:
    """Brama do pobierania faktur zakupowych z KSeF.

    Przelot do `ksef.pull.pull`, bez własnej logiki — cała orkiestracja
    (okno czasowe, punkt ciągłości, kwarantanna XSD, eksport) siedzi tam
    i tam zostaje. Ta funkcja istnieje po to, żeby okno i wiersz poleceń
    nie sięgały do modułu domenowego wprost: `pull` MUTUJE bazę, a
    reguła 1 testu architektury wymaga, żeby każda mutacja miała jedno
    wejście przez `uslugi/`.

    `conn` otwiera wołający przez `klienci.sesja.otworz_baze`
    — tam są straże (baza zniknęła), (baza nowsza
    niż program), `[tryb] przeniesiono_na` i klucz migracji. Wcześniej
    `pull` otwierał własne połączenie, a ta brama sprawdzała podmiot na
    drugim, krótkotrwałym; teraz jedno połączenie wystarcza.
    """
    podmiot.wymagaj_zgodny(conn, kontekst.entity_id)

    with ustaw(kontekst):
        return ksef_pull.pull(
            cfg, conn, srodowisko=srodowisko, od_daty=od_daty, client=http
        )
