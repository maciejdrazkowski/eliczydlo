"""Dziennik księgowań: dekret, zapis dwustronny, niezmienniczość Wn = Ma
i storno czerwone.

To jest rdzeń całego toru ksiąg. Trzy rzeczy, które ten moduł ma
gwarantować, i sposób, w jaki każda z nich jest gwarantowana OSOBNO:

1. **Wn = Ma.** Sprawdzane TUTAJ, w `Decimal`, ZANIM cokolwiek trafi do
   bazy — i drugi raz, niezależnie, wyzwalaczem
   `trg_dekret_bilans_przy_zatwierdzeniu` (migracja 0033). Oba poziomy
   są potrzebne: kod odmawia z komunikatem dla człowieka, ale nie widzi
   ręcznego SQL-a; wyzwalacz widzi każdą drogę do bazy, ale mówi jednym
   zdaniem. Dekret niezbilansowany jest ODMÓWIONY, a nie
   zapisany-i-zgłoszony.
2. **Niezmienność zatwierdzonego zapisu.** [WIEDZA] Ustawa o
   rachunkowości wymaga, żeby zapisu w księgach nie dało się zmienić po
   zatwierdzeniu. Ten moduł nie ma ani jednej funkcji, która edytuje
   zatwierdzony dekret; próba z zewnątrz odbija się od wyzwalaczy.
3. **Storno CZERWONE, i tylko czerwone.** Korekta to kwota
   UJEMNA po tej samej stronie. Storna czarnego (zapisu odwrotnego po
   stronie przeciwnej) w tym module NIE MA JAKO ŚCIEŻKI — nie jest
   wyłączony flagą ani odradzany w komentarzu, po prostu nie istnieje
   funkcja, która by go wytworzyła. Powód jest mierzalny: zapis odwrotny
   podbija obroty obu kont o kwotę korekty, więc zestawienie obrotów i
   sald po kilku poprawkach pokazuje obroty, których nigdy nie było — a
   to zestawienie jest jedyną kontrolą, na której stoi odbiór całego
   toru ksiąg.

Dekret ROBOCZY wolno mieć niezbilansowany i wolno go poprawiać — po to
jest roboczy. Cała nieodwracalność zaczyna się przy zatwierdzeniu.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import db, dziennik as core_dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import model, osoba, plan_kont
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.ksiegi.model import (
    PODSTAWA_NKUP_LIMIT_ODPISU,
    PODSTAWA_POZNEJ_WYPLATY,
    TYPY_DOWODU,
    RodzajDekretu,
    Strona,
    TypDowodu,
    na_grosze,
    z_groszy,
)


@dataclass(frozen=True)
class PozycjaDekretu:
    """Jedna pozycja dekretu: jedna strona jednego konta.

    `kwota` UJEMNA jest dopuszczalna i znaczy storno czerwone. Kwota
    zerowa nie — zapis na zero nie jest ani operacją, ani korektą."""

    konto_numer: str
    strona: Strona
    kwota: Decimal
    opis: str | None = None


def _ustaw_row_factory(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row


def _saldo_groszy(pozycje: list[PozycjaDekretu]) -> int:
    """Suma ZE ZNAKIEM: Wn na plus, Ma na minus. Zero znaczy zbilansowany.

    Suma wartości bezwzględnych przepuściłaby dekret, w którym storno
    czerwone stoi po złej stronie — dlatego znak zostaje."""
    return sum(
        na_grosze(p.kwota) if p.strona == "Wn" else -na_grosze(p.kwota)
        for p in pozycje
    )


def _wymagaj_zbilansowany(pozycje: list[PozycjaDekretu]) -> None:
    if not pozycje:
        raise KsiegiError(
            "Dekret nie ma ani jednego zapisu. Zatwierdzony pusty dekret "
            "zająłby numer w dzienniku bez treści i nie dałoby się go już ani "
            "wypełnić, ani usunąć.", kod="ksiegi.dekret_pusty"
        )
    saldo = _saldo_groszy(pozycje)
    if saldo != 0:
        wn = sum(na_grosze(p.kwota) for p in pozycje if p.strona == "Wn")
        ma = sum(na_grosze(p.kwota) for p in pozycje if p.strona == "Ma")
        raise KsiegiError(
            f"Dekret jest niezbilansowany: Wn {z_groszy(wn)}, Ma {z_groszy(ma)}, "
            f"różnica {z_groszy(saldo)}. Zapis dwustronny bez równości "
            "Wn = Ma nie jest księgowaniem, tylko notatką — nie da się z niego "
            "zbudować ani bilansu, ani zestawienia obrotów i sald. Żaden "
            "wiersz nie powstał.", kod="ksiegi.dekret_niezbilansowany"
        )


def _wymagaj_dowod(
    typ_dowodu: TypDowodu | None,
    uzasadnienie_dowodu: str | None,
    wykaz_dowodow: str | None,
) -> None:
    """Warunki typu dowodu, sprawdzane przed numerem i INSERT-em.

    Typ jest opcjonalny: zapis bez typu to stan prawdziwy, a nie brak danych,
    i tak zostaje. Uzasadnienie i wykaz należą tylko do typu, który ich
    wymaga, więc zapis z obcym polem jest odmową, a nie cichym wyrzuceniem."""
    if typ_dowodu is not None and typ_dowodu not in TYPY_DOWODU:
        raise KsiegiError(f"Nie ma typu dowodu „{typ_dowodu}”.", kod="ksiegi.dowod_typ_nieznany")
    if typ_dowodu == "zastepczy" and not (uzasadnienie_dowodu or "").strip():
        raise KsiegiError(
            "Dowód zastępczy wymaga uzasadnienia: dlaczego nie ma zewnętrznego "
            "obcego dowodu źródłowego (UoR art. 20 ust. 4).",
            kod="ksiegi.dowod_zastepczy_bez_uzasadnienia",
        )
    if typ_dowodu != "zastepczy" and uzasadnienie_dowodu is not None:
        raise KsiegiError(
            "Uzasadnienie dotyczy tylko dowodu zastępczego.",
            kod="ksiegi.dowod_uzasadnienie_obce",
        )
    if typ_dowodu == "zbiorczy" and not (wykaz_dowodow or "").strip():
        raise KsiegiError(
            "Dowód zbiorczy wymaga wykazu dowodów źródłowych, wymienionych "
            "pojedynczo (UoR art. 20 ust. 3 pkt 1).",
            kod="ksiegi.dowod_zbiorczy_bez_wykazu",
        )
    if typ_dowodu != "zbiorczy" and wykaz_dowodow is not None:
        raise KsiegiError(
            "Wykaz dowodów dotyczy tylko dowodu zbiorczego.",
            kod="ksiegi.dowod_wykaz_obcy",
        )


def _dowod_z_wpisu(
    dokument_id: int | None,
    numer_dowodu: str | None,
    data_dowodu: date | None,
    typ_dowodu: TypDowodu | None,
) -> tuple[str | None, date | None]:
    """Numer i data dowodu wpisane przy księgowaniu: tylko dla dekretu bez dokumentu w kartotece.

    Dokument w kartotece niesie własny numer i datę, więc wpis ręczny obok niego jest odmową,
    a nie drugim numerem tego samego dowodu. Data bez numeru nie mówi, którego dowodu dotyczy,
    więc też odmowa. Numer bez typu to odmowa: typ mówi, czym jest dowód (UoR art. 21 ust. 1 pkt 1),
    a program nie zgaduje go z numeru. Pusty numer znaczy brak wpisu, nie numer."""
    numer = None if numer_dowodu is None or not numer_dowodu.strip() else numer_dowodu.strip()
    if dokument_id is not None and (numer is not None or data_dowodu is not None):
        raise KsiegiError(
            "Dekret ma dokument w kartotece, więc numer i datę dowodu bierze z kartoteki. "
            "Wpis ręczny obok dokumentu dałby dwa numery tego samego dowodu.",
            kod="ksiegi.dowod_numer_z_kartoteki",
        )
    if data_dowodu is not None and numer is None:
        raise KsiegiError(
            "Podano datę dowodu bez numeru dowodu. Data bez numeru nie wskazuje "
            "którego dowodu dotyczy: podaj numer albo zostaw datę pustą.",
            kod="ksiegi.dowod_data_bez_numeru",
        )
    if numer is not None and typ_dowodu is None:
        raise KsiegiError(
            "Podano numer dowodu bez typu dowodu. Typ mówi, czym jest dowód (zewnętrzny obcy, wewnętrzny itd.), "
            "a program nie zgaduje go z numeru: wskaż typ.",
            kod="ksiegi.dowod_numer_bez_typu",
        )
    return numer, data_dowodu


def _nastepny_numer(conn: sqlite3.Connection, okres_id: int) -> int:
    _ustaw_row_factory(conn)
    wiersz = conn.execute(
        "SELECT COALESCE(MAX(numer), 0) AS ostatni FROM dekret WHERE okres_id = ?",
        (okres_id,),
    ).fetchone()
    return int(wiersz["ostatni"]) + 1


def dekret(conn: sqlite3.Connection, dekret_id: int) -> sqlite3.Row | None:
    _ustaw_row_factory(conn)
    return conn.execute("SELECT * FROM dekret WHERE id = ?", (dekret_id,)).fetchone()


def zapisy(conn: sqlite3.Connection, dekret_id: int) -> list[sqlite3.Row]:
    _ustaw_row_factory(conn)
    return conn.execute(
        "SELECT * FROM zapis WHERE dekret_id = ? ORDER BY lp", (dekret_id,)
    ).fetchall()


def pozycje_dekretu(conn: sqlite3.Connection, dekret_id: int) -> list[PozycjaDekretu]:
    """Zapisy dekretu odczytane jako pozycje, z kwotami w `Decimal`."""
    return [
        PozycjaDekretu(
            konto_numer=str(w["konto_numer"]),
            strona="Wn" if w["strona"] == "Wn" else "Ma",
            kwota=z_groszy(int(w["kwota_grosze"])),
            opis=None if w["opis"] is None else str(w["opis"]),
        )
        for w in zapisy(conn, dekret_id)
    ]


def _wymagaj_dekret(conn: sqlite3.Connection, dekret_id: int) -> sqlite3.Row:
    wiersz = dekret(conn, dekret_id)
    if wiersz is None:
        raise KsiegiError(f"Nie ma dekretu o identyfikatorze {dekret_id}.", kod="ksiegi.dekret_nieznany")
    return wiersz


def _wymagaj_numeru_dokumentu(conn: sqlite3.Connection, dokument_id: int) -> None:
    """Dekret z dokumentem bez numeru odmawia, zanim powstanie wiersz: brak numeru wychodzi dopiero przy JPK po
    zamknięciu roku, a wtedy dekretu nie da się już poprawić bez storna. Storno starego dekretu tej reguły nie dotyczy,
    bo odtwarza zapis, który już został wpisany."""
    wiersz = conn.execute("SELECT numer_dokumentu FROM dokument WHERE id = ?", (dokument_id,)).fetchone()
    if wiersz is not None and not str(wiersz[0] or "").strip():
        raise KsiegiError(
            f"Dokument #{dokument_id} nie ma numeru. Uzupełnij numer (dokumenty uzupelnij-numer), zanim zapiszesz dekret.",
            kod="ksiegi.dokument_bez_numeru",
        )


def utworz_dekret_roboczy(
    conn: sqlite3.Connection,
    *,
    data_operacji: date,
    data_zaksiegowania: date,
    opis: str,
    pozycje: list[PozycjaDekretu],
    dokument_id: int | None = None,
    storno_do_dekretu_id: int | None = None,
    rodzaj: RodzajDekretu = "zwykly",
    typ_dowodu: TypDowodu | None = None,
    uzasadnienie_dowodu: str | None = None,
    wykaz_dowodow: str | None = None,
    numer_dowodu: str | None = None,
    data_dowodu: date | None = None,
) -> int:
    """Zakłada dekret ROBOCZY wraz z jego zapisami.

    Okres obrotowy wybiera DATA OPERACJI, nie data zaksięgowania:
    operacja gospodarcza należy do okresu, w którym zaszła, i tak samo
    ma być ujęta w księgach. Data zaksięgowania jest osobną kolumną
    właśnie po to, żeby te dwie rzeczy dało się rozróżnić.

    Dekret roboczy WOLNO mieć niezbilansowany — sprawdzenie Wn = Ma
    należy do zatwierdzenia. Sprawdzane są tu tylko te rzeczy, których
    poprawienie później nic by nie dało: istnienie i czynność kont oraz
    otwartość okresu.

    `rodzaj` domyślnie `"zwykly"` — dekret bilansu otwarcia zakłada
    `ksiegi.bilans_otwarcia`, a nie wołający wprost, bo poza samym
    oznaczeniem obowiązują go warunki, których to miejsce nie sprawdza
    (jeden bilans otwarcia na okres, pierwszy okres spółki, data równa
    początkowi okresu).
    """
    if not opis.strip():
        raise NieprawidloweDaneError(
            "Dekret musi mieć opis. Zapis w księgach bez opisu jest kwotą bez "
            "odpowiedzi na pytanie, czego dotyczyła.",
            kod="ksiegi.dekret_bez_opisu",
        )
    if data_zaksiegowania < data_operacji:
        raise NieprawidloweDaneError(
            f"Data zaksięgowania ({data_zaksiegowania.isoformat()}) jest "
            f"wcześniejsza niż data operacji ({data_operacji.isoformat()}).",
            kod="ksiegi.daty_dekretu",
        )
    if dokument_id is not None and storno_do_dekretu_id is None:
        _wymagaj_numeru_dokumentu(conn, dokument_id)
    _wymagaj_dowod(typ_dowodu, uzasadnienie_dowodu, wykaz_dowodow)
    numer_wpisany, data_wpisana = _dowod_z_wpisu(dokument_id, numer_dowodu, data_dowodu, typ_dowodu)

    with transakcja(conn):
        okres = model.wymagaj_okres_otwarty(conn, data_operacji)
        for pozycja in pozycje:
            plan_kont.wymagaj_konto_czynne(conn, pozycja.konto_numer, data_operacji)
            # Odmowa na kwocie drobniejszej niż grosz ma paść tutaj, przy
            # pozycji, którą da się wskazać — nie później, przy sumie.
            if na_grosze(pozycja.kwota) == 0:
                raise KsiegiError(
                    f"Zapis na koncie „{pozycja.konto_numer}” ({pozycja.strona}) ma kwotę 0,00 zł. Zapis na zero nie jest "
                    "ani operacją, ani korektą, więc dekret nie powstał. Podaj kwotę albo pomiń tę pozycję.",
                    kod="ksiegi.zapis_zerowy",
                )

        # Odmowa bez osoby pada przed numerem i INSERT-em: zapis bez osoby
        # odpowiedzialnej nie zostawia po sobie nawet dekretu roboczego.
        odpowiedzialna = osoba.wymagaj_obowiazujacej(conn, data_zaksiegowania)
        numer = _nastepny_numer(conn, okres.id)
        cur = conn.execute(
            """
            INSERT INTO dekret (
                okres_id, numer, data_operacji, data_zaksiegowania,
                dokument_id, opis, status, storno_do_dekretu_id, rodzaj,
                osoba_odpowiedzialna, typ_dowodu, uzasadnienie_dowodu, wykaz_dowodow,
                numer_dowodu, data_dowodu
            ) VALUES (?, ?, ?, ?, ?, ?, 'roboczy', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                okres.id,
                numer,
                data_operacji.isoformat(),
                data_zaksiegowania.isoformat(),
                dokument_id,
                opis.strip(),
                storno_do_dekretu_id,
                rodzaj,
                odpowiedzialna,
                typ_dowodu,
                None if uzasadnienie_dowodu is None else uzasadnienie_dowodu.strip(),
                None if wykaz_dowodow is None else wykaz_dowodow.strip(),
                numer_wpisany,
                None if data_wpisana is None else data_wpisana.isoformat(),
            ),
        )
        dekret_id = db.wymagany_lastrowid(cur)
        for lp, pozycja in enumerate(pozycje, start=1):
            conn.execute(
                """
                INSERT INTO zapis (dekret_id, lp, konto_numer, strona, kwota_grosze, opis)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    dekret_id,
                    lp,
                    pozycja.konto_numer,
                    pozycja.strona,
                    na_grosze(pozycja.kwota),
                    pozycja.opis,
                ),
            )
        core_dziennik.zapisz(
            conn,
            operacja="utworzenie_dekretu",
            encja="dekret",
            encja_id=dekret_id,
            dane_po={
                "okres_id": okres.id,
                "numer": numer,
                "data_operacji": data_operacji.isoformat(),
                "pozycji": len(pozycje),
                "rodzaj": rodzaj,
                "typ_dowodu": typ_dowodu,
            },
        )
    return dekret_id


def zatwierdz_dekret(conn: sqlite3.Connection, dekret_id: int) -> None:
    """Zatwierdza dekret — pierwszy z dwóch niezależnych poziomów Wn = Ma.

    Suma liczona jest w `Decimal` (przez grosze, dokładnie) i odmowa
    pada ZANIM `UPDATE` dotknie bazy. Wyzwalacz
    `trg_dekret_bilans_przy_zatwierdzeniu` liczy tę samą sumę drugi raz,
    po swojej stronie — i to nie jest duplikat, tylko drugi poziom
    (patrz docstring modułu)."""
    with transakcja(conn):
        wiersz = _wymagaj_dekret(conn, dekret_id)
        if wiersz["status"] != "roboczy":
            raise KsiegiError(
                f"Dekret {dekret_id} ma status „{wiersz['status']}” — "
                "zatwierdza się wyłącznie dekret roboczy. Poprawkę "
                "zatwierdzonego dekretu wprowadza się stornem.", kod="ksiegi.dekret_juz_zatwierdzony"
            )
        _wymagaj_zbilansowany(pozycje_dekretu(conn, dekret_id))
        conn.execute(
            """
            UPDATE dekret
               SET status = 'zatwierdzony',
                   zatwierdzono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
             WHERE id = ?
            """,
            (dekret_id,),
        )
        core_dziennik.zapisz(
            conn,
            operacja="zatwierdzenie_dekretu",
            encja="dekret",
            encja_id=dekret_id,
            dane_przed={"status": "roboczy"},
            dane_po={"status": "zatwierdzony"},
        )


def zaksieguj(
    conn: sqlite3.Connection,
    *,
    data_operacji: date,
    data_zaksiegowania: date,
    opis: str,
    pozycje: list[PozycjaDekretu],
    dokument_id: int | None = None,
    rodzaj: RodzajDekretu = "zwykly",
    typ_dowodu: TypDowodu | None = None,
    uzasadnienie_dowodu: str | None = None,
    wykaz_dowodow: str | None = None,
    numer_dowodu: str | None = None,
    data_dowodu: date | None = None,
) -> int:
    """Dekret roboczy i jego zatwierdzenie w JEDNEJ transakcji.

    Sprawdzenie Wn = Ma idzie PRZED jakimkolwiek `INSERT`-em, więc
    dekret niezbilansowany nie zostawia w bazie nawet dekretu roboczego —
    tego wymaga zasada: odmowa, nie
    zapisany-i-zgłoszony."""
    _wymagaj_zbilansowany(pozycje)
    with transakcja(conn):
        dekret_id = utworz_dekret_roboczy(
            conn,
            data_operacji=data_operacji,
            data_zaksiegowania=data_zaksiegowania,
            opis=opis,
            pozycje=pozycje,
            dokument_id=dokument_id,
            rodzaj=rodzaj,
            typ_dowodu=typ_dowodu,
            uzasadnienie_dowodu=uzasadnienie_dowodu,
            wykaz_dowodow=wykaz_dowodow,
            numer_dowodu=numer_dowodu,
            data_dowodu=data_dowodu,
        )
        zatwierdz_dekret(conn, dekret_id)
    return dekret_id


def _zwolnij_miesiac_odpisu(conn: sqlite3.Connection, dekret_id: int) -> None:
    """Storno dekretu odpisu zwalnia jego miesiąc w `odpis_amortyzacyjny`, w tej samej transakcji.

    Wiersz odpisu wskazuje dekret (migracja 0035). Po stornie odpis nie jest w księgach, więc
    wiersz ma zniknąć: UNIQUE (srodek_trwaly_id, miesiac) nie pozwoliłby zaksięgować miesiąca
    ponownie, a plan, ewidencja i CIT czytają tę tabelę jako to, co weszło do ksiąg. Ślad
    zostaje w dzienniku zdarzeń.
    """
    odpisy = conn.execute(
        "SELECT id, srodek_trwaly_id, miesiac, kwota FROM odpis_amortyzacyjny WHERE dekret_id = ?",
        (dekret_id,),
    ).fetchall()
    for odpis_id, srodek_trwaly_id, miesiac, kwota in odpisy:
        conn.execute("DELETE FROM odpis_amortyzacyjny WHERE id = ?", (odpis_id,))
        core_dziennik.zapisz(
            conn,
            operacja="odpis_amortyzacyjny_storno",
            encja="srodek_trwaly",
            encja_id=srodek_trwaly_id,
            dane_przed={
                "odpis_id": odpis_id,
                "dekret_id": dekret_id,
                "miesiac": miesiac,
                "kwota": str(kwota),
            },
        )


def _zwolnij_ruch_zaliczki_z_wyciagu(conn: sqlite3.Connection, dekret_id: int) -> None:
    """Storno dekretu zwrotu albo dopłaty zdejmuje jego wiersz z `zaliczka_ruch_wyciagu`, w tej samej transakcji.

    Pozycja wyciągu wiąże się z zaliczką tylko tym wierszem. Bez zdjęcia zostałaby „już zaksięgowana” na
    zawsze, a nadpłata liczyłaby ruch, który storno już zdjęło z kont. Ślad zostaje w dzienniku zdarzeń.
    """
    wiersze = conn.execute(
        "SELECT pozycja_id, faktura_id, rodzaj, kwota_grosze FROM zaliczka_ruch_wyciagu WHERE dekret_id = ?",
        (dekret_id,),
    ).fetchall()
    for pozycja_id, faktura_id, rodzaj, kwota_grosze in wiersze:
        conn.execute("DELETE FROM zaliczka_ruch_wyciagu WHERE pozycja_id = ?", (pozycja_id,))
        core_dziennik.zapisz(
            conn,
            operacja="zaliczka_ruch_wyciagu_storno",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_przed={
                "dekret_id": dekret_id,
                "faktura_id": faktura_id,
                "rodzaj": rodzaj,
                "kwota": str((Decimal(kwota_grosze) / 100).quantize(Decimal("0.01"))),
            },
        )


def _zwolnij_nkup_z_limitu(conn: sqlite3.Connection, dekret_id: int) -> None:
    """Storno dekretu odpisu zdejmuje nkup z limitu samochodu, który ten dekret wywołał.

    Nkup z limitu (`uslugi.ksiegi._ujmij_nkup_z_limitu_odpisu`) wskazuje dekret odpisu i ma
    podstawę `PODSTAWA_NKUP_LIMIT_ODPISU`. Po stornie nie ma odpisu, który by go uzasadniał,
    a zostawiony wiersz dopisałby drugi nkup przy ponownym zaksięgowaniu miesiąca. Wiersz
    znika w tej samej transakcji, ślad zostaje w dzienniku zdarzeń. Nkup wpisany RĘCZNIE
    na ten sam dekret (`cit roznica dodaj --dekret`) ma własną podstawę i zostaje: storno
    nie zna jego podstawy, więc go nie rusza. Zamknięty okres nie dojdzie tu do DELETE:
    wyzwalacz dekretu odmawia wcześniej, a wyzwalacz ewidencji różnic (migracja 0507) odmawia tylko przy złożonym CIT-8,
    co sprawdza `_odmow_gdy_roznica_po_cit8` przed pierwszym zapisem.
    """
    wiersze = conn.execute(
        "SELECT id, okres_id, data_ujecia, kwota_grosze, opis, podstawa_prawna "
        "FROM roznica_podatkowa "
        "WHERE dekret_id = ? AND rodzaj = 'nkup' AND podstawa_prawna = ?",
        (dekret_id, PODSTAWA_NKUP_LIMIT_ODPISU),
    ).fetchall()
    for roznica_id, okres_id, data_ujecia, kwota_grosze, opis, podstawa_prawna in wiersze:
        conn.execute("DELETE FROM roznica_podatkowa WHERE id = ?", (roznica_id,))
        core_dziennik.zapisz(
            conn,
            operacja="usuniecie_roznicy_podatkowej",
            encja="roznica_podatkowa",
            encja_id=roznica_id,
            dane_przed={
                "okres_id": okres_id,
                "data_ujecia": data_ujecia,
                "rodzaj": "nkup",
                "kwota": str((Decimal(kwota_grosze) / 100).quantize(Decimal("0.01"))),
                "opis": opis,
                "podstawa_prawna": podstawa_prawna,
                "dekret_id": dekret_id,
            },
        )


def _jest_stornem_odpisu(conn: sqlite3.Connection, dekret_id: int) -> bool:
    """Czy dekret `dekret_id` był dekretem odpisu, którego storno zwolniło miesiąc.

    Wiersz odpisu znika przy stornie (`_zwolnij_miesiac_odpisu`), więc po nim zostaje tylko ślad w dzienniku
    zdarzeń z numerem dekretu odpisu."""
    return (
        conn.execute(
            "SELECT 1 FROM dziennik_zdarzen WHERE operacja = 'odpis_amortyzacyjny_storno' "
            "AND json_extract(dane_przed, '$.dekret_id') = ? LIMIT 1",
            (dekret_id,),
        ).fetchone()
        is not None
    )


def _odmow_gdy_roznica_po_cit8(conn: sqlite3.Connection, dekret_id: int) -> None:
    """Storno dekretu odmawia, gdy zdjęłoby różnicę podatkową z okresu, za którego rok złożono CIT-8.

    Wyzwalacz ewidencji różnic (migracja 0507) przerwałby DELETE surowym błędem bazy. Odmowa idzie przed
    pierwszym zapisem storna, więc nic nie zostaje pół zrobione."""
    okresy = sorted({int(r[0]) for r in conn.execute(
        "SELECT DISTINCT okres_id FROM roznica_podatkowa WHERE dekret_id = ? AND podstawa_prawna IN (?, ?)",
        (dekret_id, PODSTAWA_NKUP_LIMIT_ODPISU, PODSTAWA_POZNEJ_WYPLATY),
    ).fetchall()})
    for okres_id in okresy:
        okres = model.okres_po_id(conn, okres_id)
        if zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_CIT8, str(okres.data_od.year)):
            raise KsiegiError(
                f"Dekret {dekret_id} niesie różnicę podatkową w okresie „{okres.nazwa}”, za którego rok złożono "
                "CIT-8. Ewidencji różnic nie zmienia się już w tym okresie, więc storno nie zdejmie jej z zeznania. "
                "Dekret NIE został stornowany i nic nie zapisano. Droga: korekta CIT-8 za ten rok poza programem.",
                kod="ksiegi.roznica_po_cit8",
            )


def _odmow_gdy_roznica_poznej_wyplaty_zamknieta(conn: sqlite3.Connection, dekret_id: int) -> None:
    """Storno dekretu listy odmawia, gdy jej różnica wypłaty po terminie leży w okresie zamkniętym.

    Różnice (nkup w miesiącu należności i koszt spoza ksiąg w dniu wypłaty) są w `roznica_podatkowa` z dekretem
    listy. Pieczęć okresu tu zostaje z innego powodu niż ewidencja różnic: storno dekretu w zamkniętych księgach
    zmieniłoby zamknięte zestawienie obrotów, a program tego nie cofa. Ewidencji różnic pieczęć już nie blokuje (migracja
    0507), więc tę odmowę trzyma sam dekret listy. Odmowa przed każdym zapisem mówi, co zostaje, i nie zostawia pół storna.
    """
    zamkniete = conn.execute(
        "SELECT r.okres_id, r.data_ujecia FROM roznica_podatkowa AS r "
        "JOIN zamkniecie_okresu AS z ON z.okres_id = r.okres_id "
        "WHERE r.dekret_id = ? AND r.podstawa_prawna = ? ORDER BY r.id",
        (dekret_id, PODSTAWA_POZNEJ_WYPLATY),
    ).fetchall()
    if not zamkniete:
        return
    opisy = ", ".join(f"z dnia {data_ujecia} w okresie o id {okres_id}" for okres_id, data_ujecia in zamkniete)
    raise KsiegiError(
        f"Dekret {dekret_id} jest listą płac wypłaconą po terminie. Jego różnice podatkowe leżą w zamkniętym "
        f"okresie: {opisy}. Storno zdjęłoby je z zamkniętej ewidencji CIT, a zamknięty okres się nie zmienia. "
        "Dekret NIE został stornowany i nic nie zapisano. Droga: zostawić listę w księgach; ewentualną korektę "
        "dochodu wpisać w otwartym okresie ręcznie (`cit roznica dodaj`), po decyzji księgowej.",
        kod="ksiegi.roznica_zamknietego_okresu",
    )


def _zwolnij_roznice_poznej_wyplaty(conn: sqlite3.Connection, dekret_id: int) -> None:
    """Storno dekretu listy zdejmuje jej różnice wypłaty po terminie w tej samej transakcji, ze śladem w dzienniku.

    Bez zdjęcia ponowne zaksięgowanie listy dopisałoby te różnice drugi raz w każdym roku, w którym leżą.
    Okres zamknięty odmawia wcześniej, w `_odmow_gdy_roznica_poznej_wyplaty_zamknieta`.
    """
    wiersze = conn.execute(
        "SELECT id, okres_id, data_ujecia, rodzaj, kwota_grosze, opis, podstawa_prawna "
        "FROM roznica_podatkowa WHERE dekret_id = ? AND podstawa_prawna = ? ORDER BY id",
        (dekret_id, PODSTAWA_POZNEJ_WYPLATY),
    ).fetchall()
    for roznica_id, okres_id, data_ujecia, rodzaj, kwota_grosze, opis, podstawa_prawna in wiersze:
        conn.execute("DELETE FROM roznica_podatkowa WHERE id = ?", (roznica_id,))
        core_dziennik.zapisz(
            conn,
            operacja="usuniecie_roznicy_podatkowej",
            encja="roznica_podatkowa",
            encja_id=roznica_id,
            dane_przed={
                "okres_id": okres_id,
                "data_ujecia": data_ujecia,
                "rodzaj": rodzaj,
                "kwota": str((Decimal(kwota_grosze) / 100).quantize(Decimal("0.01"))),
                "opis": opis,
                "podstawa_prawna": podstawa_prawna,
                "dekret_id": dekret_id,
            },
        )


def _odmow_gdy_roznica_kursowa_zaplaty(conn: sqlite3.Connection, dekret_id: int) -> None:
    """Dekret różnicy kursowej przy zapłacie w walucie stornuje się razem z tą zapłatą, nie osobno.

    Wiąże je `dekret_roznicy_zaplaty` (migracja 0437). Osobne storno różnicy zostawiłoby zapłatę bez jej
    różnicy, a ponowne domknięcie wyciągu księgowałoby różnicę drugi raz. Różnicę wolno stornować dopiero,
    gdy jej zapłata jest już stornowana, a `dekretacja.stornuj_dekret` robi to w tej kolejności.
    """
    wiersz = conn.execute(
        "SELECT r.dekret_zaplaty_id, d.status FROM dekret_roznicy_zaplaty AS r "
        "JOIN dekret AS d ON d.id = r.dekret_zaplaty_id WHERE r.dekret_roznicy_id = ?",
        (dekret_id,),
    ).fetchone()
    if wiersz is None or wiersz[1] == "stornowany":
        return
    zaplata_id = int(wiersz[0])
    raise KsiegiError(
        f"Dekret {dekret_id} jest różnicą kursową zapłaty dekretem {zaplata_id}. Stornuje się go razem z zapłatą, "
        f"nie osobno: stornuj dekret {zaplata_id} (`ksiegi dekret storno --dekret {zaplata_id} "
        "--data-ksiegowania RRRR-MM-DD`). Dekret NIE został stornowany.",
        kod="ksiegi.roznica_kursowa_osobno",
    )


def _odepnij_liste_plac(conn: sqlite3.Connection, dekret_id: int) -> None:
    """Storno dekretu listy płac odpina ten dekret od listy, w tej samej transakcji.

    Lista wiąże się z dekretem przez `lista_plac.dekret_id` i to wiązanie jest jedynym, co ją
    uznaje za zaksięgowaną (`place.czy_zaksiegowana`). Po stornie koszt wypada z ksiąg, więc
    zostawione wiązanie odmawiałoby ponownego zaksięgowania listy. Lista wraca do stanu
    zatwierdzonej, a ślad zostaje w dzienniku zdarzeń.
    """
    for wiersz in conn.execute(
        "SELECT id FROM lista_plac WHERE dekret_id = ?", (dekret_id,)
    ).fetchall():
        lista_id = int(wiersz[0])
        conn.execute("UPDATE lista_plac SET dekret_id = NULL WHERE id = ?", (lista_id,))
        core_dziennik.zapisz(
            conn,
            operacja="odpiecie_dekretu_listy",
            encja="lista_plac",
            encja_id=lista_id,
            dane_przed={"dekret_id": dekret_id},
        )


#: Typy, których dekret wymaga uzasadnienia albo wykazu. Uzupełnienie tych pól nie niesie, więc takiego typu
#: nie da się dopisać do dekretu: trzeba go stornować i zaksięgować ponownie z pełnym dowodem.
_TYPY_Z_DODATKOWYMI_POLAMI: tuple[str, ...] = ("zastepczy", "zbiorczy")


def uzupelnij_dowod(
    conn: sqlite3.Connection,
    dekret_id: int,
    *,
    numer_dowodu: str,
    data_dowodu: date,
    typ_dowodu: TypDowodu,
) -> None:
    """Uzupełnia numer, datę i typ dowodu zatwierdzonego dekretu (UoR art. 21 ust. 1 pkt 1, art. 23 ust. 2 pkt 2).

    Wszystkie trzy pola są wymagane: brak typu albo numeru to odmowa, a nie wartość domyślna. Pole dekretu,
    które ma już wartość, się nie zmienia: podana wartość musi być taka sama, inaczej odmowa. Zapis idzie do
    `dekret_uzupelnienie_dowodu`, bo wyzwalacz zatwierdzonego dekretu nie przepuszcza zmiany pól dowodu.
    Kwoty, konta i daty dekretu zostają takie, jakie były. Ślad to wpis w dzienniku zdarzeń."""
    numer = numer_dowodu.strip()
    if not numer:
        raise KsiegiError("Podaj numer dowodu, który uzupełniasz.", kod="ksiegi.dowod_uzupelnienie_numer_pusty")
    if typ_dowodu not in model.TYPY_DOWODU:
        raise KsiegiError(f"Nie ma typu dowodu „{typ_dowodu}”.", kod="ksiegi.dowod_typ_nieznany")

    with transakcja(conn):
        wiersz = _wymagaj_dekret(conn, dekret_id)
        if wiersz["status"] == "roboczy":
            raise KsiegiError(
                f"Dekret {dekret_id} jest roboczy. Dowód poprawia się wprost, a uzupełnienie dotyczy "
                "tylko zatwierdzonego dekretu.",
                kod="ksiegi.dowod_uzupelnienie_roboczy",
            )
        if wiersz["dokument_id"] is not None:
            raise KsiegiError(
                f"Dekret {dekret_id} ma dokument w kartotece, więc numer i datę dowodu bierze z kartoteki.",
                kod="ksiegi.dowod_numer_z_kartoteki",
            )
        if conn.execute("SELECT 1 FROM dekret_uzupelnienie_dowodu WHERE dekret_id = ?", (dekret_id,)).fetchone():
            raise KsiegiError(
                f"Dekret {dekret_id} ma już uzupełnienie dowodu, a drugie nie zastąpi pierwszego.",
                kod="ksiegi.dowod_uzupelnienie_juz_jest",
            )

        obecne = {
            "numer_dowodu": wiersz["numer_dowodu"],
            "data_dowodu": wiersz["data_dowodu"],
            "typ_dowodu": wiersz["typ_dowodu"],
        }
        podane = {"numer_dowodu": numer, "data_dowodu": data_dowodu.isoformat(), "typ_dowodu": typ_dowodu}
        nazwy = {"numer_dowodu": "numer dowodu", "data_dowodu": "datę dowodu", "typ_dowodu": "typ dowodu"}
        for pole, wartosc in obecne.items():
            if wartosc is not None and str(wartosc) != podane[pole]:
                raise KsiegiError(
                    f"Dekret {dekret_id} ma już {nazwy[pole]} „{wartosc}”. Uzupełnienie wypełnia tylko puste "
                    "pola i tego nie zmienia.",
                    kod="ksiegi.dowod_uzupelnienie_pole_zajete",
                )
        do_wpisu = {pole: (podane[pole] if obecne[pole] is None else None) for pole in podane}
        if all(wartosc is None for wartosc in do_wpisu.values()):
            raise KsiegiError(
                f"Dekret {dekret_id} ma już kompletny dowód. Nie ma czego uzupełniać.",
                kod="ksiegi.dowod_uzupelnienie_komplet",
            )
        if typ_dowodu in _TYPY_Z_DODATKOWYMI_POLAMI and do_wpisu["typ_dowodu"] is not None:
            raise KsiegiError(
                f"Dowód „{typ_dowodu}” wymaga uzasadnienia albo wykazu, a uzupełnienie ich nie niesie. "
                "Dekret trzeba stornować i zaksięgować ponownie z pełnym dowodem.",
                kod="ksiegi.dowod_uzupelnienie_typ_wymaga_pol",
            )

        zdarzenie_id = core_dziennik.zapisz(
            conn,
            operacja="uzupelnienie_dowodu",
            encja="dekret",
            encja_id=dekret_id,
            dane_po={
                "numer_dowodu": do_wpisu["numer_dowodu"],
                "data_dowodu": do_wpisu["data_dowodu"],
                "typ_dowodu": do_wpisu["typ_dowodu"],
            },
        )
        conn.execute(
            """
            INSERT INTO dekret_uzupelnienie_dowodu
                (dekret_id, numer_dowodu, data_dowodu, typ_dowodu, dziennik_zdarzen_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                dekret_id,
                do_wpisu["numer_dowodu"],
                do_wpisu["data_dowodu"],
                do_wpisu["typ_dowodu"],
                zdarzenie_id,
            ),
        )


def stornuj_czerwonym(
    conn: sqlite3.Connection,
    *,
    dekret_id: int,
    data_zaksiegowania: date,
    opis: str,
) -> int:
    """Storno CZERWONE zatwierdzonego dekretu.

    Powstaje nowy dekret, w którym każda pozycja stoi po TEJ SAMEJ
    stronie co pierwotna i ma kwotę przeciwną. Obroty kont nie rosną —
    korekta je ZDEJMUJE. Dekret pierwotny dostaje status `stornowany`;
    jego treść zostaje nietknięta, bo księga ma pokazywać, co było
    zaksięgowane pierwotnie i czym to poprawiono.

    Storno dziedziczy DATĘ OPERACJI po dekrecie pierwotnym (korekta
    dotyczy tej samej operacji gospodarczej), a własną datę
    zaksięgowania dostaje z argumentu.

    Dziedziczy też RODZAJ (migracja 0035), i to nie jest kosmetyka:
    storno bilansu otwarcia z rodzajem `zwykly` zdejmowałoby z obrotów
    okresu kwotę, której w obrotach nigdy nie było, a w kolumnie bilansu
    otwarcia zostawiało kwotę, która została już zdjęta. Jedna korekta
    rozbijałaby wtedy obie kolumny zestawienia naraz.

    Funkcji dla storna czarnego w tym module nie ma i nie ma jej
    powstać — patrz docstring modułu.
    """
    with transakcja(conn):
        wiersz = _wymagaj_dekret(conn, dekret_id)
        if wiersz["status"] == "roboczy":
            raise KsiegiError(
                f"Dekret {dekret_id} jest roboczy — popraw go wprost. Storno "
                "dekretu, którego księgi nigdy nie widziały, byłoby śladem po "
                "błędzie, którego nie było.", kod="ksiegi.dekret_nie_zatwierdzony"
            )
        if wiersz["status"] == "stornowany":
            raise KsiegiError(
                f"Dekret {dekret_id} jest już stornowany. Drugie storno "
                "zdjęłoby z kont kwoty, których tam nie ma.", kod="ksiegi.dekret_juz_stornowany"
            )
        if wiersz["storno_do_dekretu_id"] is not None and _jest_stornem_odpisu(
            conn, int(wiersz["storno_do_dekretu_id"])
        ):
            raise KsiegiError(
                f"Dekret {dekret_id} jest stornem odpisu amortyzacyjnego (dekret {wiersz['storno_do_dekretu_id']}). "
                "Storno storna nie odtworzyłoby wiersza odpisu ani nkupu z limitu: ewidencja pokazałaby miesiąc "
                "jako niezaksięgowany, a koszt wróciłby do ksiąg. Dekret NIE został stornowany. Odpis za ten miesiąc "
                "zaksięguj ponownie, wtedy wiersz odpisu i nkup wrócą.",
                kod="ksiegi.storno_storna_odpisu",
            )
        if wiersz["storno_do_dekretu_id"] is not None:
            raise KsiegiError(
                f"Dekret {dekret_id} jest stornem dekretu {wiersz['storno_do_dekretu_id']}. Storno storna "
                "przywróciłoby kwoty do ksiąg i zostawiło dokument bez czynnego dekretu. Pomyłkę "
                "poprawia się przez ponowne zaksięgowanie dokumentu.", kod="ksiegi.storno_storna"
            )

        _odmow_gdy_roznica_kursowa_zaplaty(conn, dekret_id)
        _odmow_gdy_roznica_poznej_wyplaty_zamknieta(conn, dekret_id)
        _odmow_gdy_roznica_po_cit8(conn, dekret_id)

        pierwotne = pozycje_dekretu(conn, dekret_id)
        odwrotne = [
            PozycjaDekretu(
                konto_numer=p.konto_numer,
                strona=p.strona,
                kwota=-p.kwota,
                opis=p.opis,
            )
            for p in pierwotne
        ]
        # Dowód czytany z widoku, bo uzupełnienie (migracja 0414) mogło dopełnić pola, których dekret nie ma.
        dowod = conn.execute(
            "SELECT numer_dowodu, data_dowodu, typ_dowodu FROM dekret_dowod WHERE dekret_id = ?", (dekret_id,)
        ).fetchone()
        storno_id = utworz_dekret_roboczy(
            conn,
            data_operacji=date.fromisoformat(str(wiersz["data_operacji"])),
            data_zaksiegowania=data_zaksiegowania,
            opis=opis,
            pozycje=odwrotne,
            dokument_id=wiersz["dokument_id"],
            storno_do_dekretu_id=dekret_id,
            rodzaj="bilans_otwarcia"
            if wiersz["rodzaj"] == "bilans_otwarcia"
            else "zwykly",
            # Dekret z dokumentem bierze numer z kartoteki, a ręczny niesie własny: storno
            # tego samego dowodu musi go nieść tak samo, bo kontrola łączy zapis z dowodem.
            numer_dowodu=None if wiersz["dokument_id"] is not None else dowod["numer_dowodu"],
            data_dowodu=None
            if wiersz["dokument_id"] is not None or dowod["data_dowodu"] is None
            else date.fromisoformat(str(dowod["data_dowodu"])),
            # Storno niesie typ i uzasadnienie dowodu jak dekret pierwotny. Bez typu jego D_5 wypełniałby się
            # domyślnie, a wyzwalacze z migracji 0183 wymagają uzasadnienia i wykazu razem z typem.
            typ_dowodu=dowod["typ_dowodu"],
            uzasadnienie_dowodu=wiersz["uzasadnienie_dowodu"],
            wykaz_dowodow=wiersz["wykaz_dowodow"],
        )
        zatwierdz_dekret(conn, storno_id)
        conn.execute(
            "UPDATE dekret SET status = 'stornowany' WHERE id = ?", (dekret_id,)
        )
        _zwolnij_miesiac_odpisu(conn, dekret_id)
        _zwolnij_nkup_z_limitu(conn, dekret_id)
        _zwolnij_roznice_poznej_wyplaty(conn, dekret_id)
        _odepnij_liste_plac(conn, dekret_id)
        _zwolnij_ruch_zaliczki_z_wyciagu(conn, dekret_id)
        core_dziennik.zapisz(
            conn,
            operacja="storno_czerwone",
            encja="dekret",
            encja_id=dekret_id,
            dane_przed={"status": "zatwierdzony"},
            dane_po={"status": "stornowany", "storno_dekret_id": storno_id},
        )
    return storno_id


def dekrety_okresu(conn: sqlite3.Connection, okres_id: int) -> list[sqlite3.Row]:
    """Dekrety okresu w kolejności dziennika. `nr_w_dzienniku` to ciągła liczba z dziennika (NULL dla roboczego
    i bilansu otwarcia), a `numer` zostaje zapisanym numerem dekretu."""
    _ustaw_row_factory(conn)
    return conn.execute(
        f"SELECT d.*, {model.nr_w_dzienniku_sql('d')} AS nr_w_dzienniku FROM dekret AS d "
        "WHERE d.okres_id = ? ORDER BY d.data_zaksiegowania, d.numer",
        (okres_id,),
    ).fetchall()


def daty_dekretow(
    conn: sqlite3.Connection, okres_id: int, data_od: date, data_do: date
) -> list[sqlite3.Row]:
    """Dekrety okresu o dacie OPERACJI z przedziału [data_od, data_do], w kolejności dziennika, bez numeru z
    dziennika. `nr_w_dzienniku` to podzapytanie po całym okresie na każdy wiersz, a wołający (miesiące,
    pulpit, skrzynka) czytają tylko `numer`, `status`, `data_operacji` i `opis`."""
    _ustaw_row_factory(conn)
    return conn.execute(
        "SELECT d.numer, d.status, d.data_operacji, d.opis FROM dekret AS d "
        "WHERE d.okres_id = ? AND d.data_operacji BETWEEN ? AND ? "
        "ORDER BY d.data_zaksiegowania, d.numer",
        (okres_id, data_od.isoformat(), data_do.isoformat()),
    ).fetchall()
