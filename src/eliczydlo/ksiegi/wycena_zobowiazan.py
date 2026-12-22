"""Wycena zobowiązań w walucie obcej na dzień bilansowy (`ksiegi/wycena_zobowiazan.py`).

Zamknięcie roku odmawia, dopóki zobowiązanie w walucie obcej jest otwarte na dzień bilansowy
i nie ma wyceny (UoR art. 30 ust. 1). Ta wycena to ta brakująca droga: zobowiązanie przelicza się
średnim kursem NBP z tego dnia i różnicę do wartości w księdze księguje się jednym dekretem na
dzień bilansowy (strata na 755, zysk na 750, po drugiej stronie konto rozrachunku z dostawcą).

Rozrachunek faktury zostaje JEDEN i niezmieniony. Wycena nie otwiera nowego rozrachunku, więc
zapłata dalej rozlicza fakturę po kursie z dnia faktury, a różnica zrealizowana liczy się z kwoty
rozrachunku w złotych, jak dotąd. Dlatego wycena potrzebuje dekretu odwracającego: pierwszego dnia
następnego okresu zdejmuje ona tę samą kwotę (z zamienionymi stronami), więc saldo konta dostawcy
wraca do wartości z księgi i zapłata go zamyka.

Kwota otwarta w walucie to część faktury w walucie, którą jeszcze nie zapłacono na dzień
bilansowy: całość faktury razy `pozostalo / kwota` rozrachunku. Zapłata częściowa przed dniem
bilansowym zmniejsza więc podstawę wyceny, a zapłata po dniu bilansowym jej nie zmienia.

Wiersz wyceny kasuje się tylko stornem (`cofnij`), razem z oboma dekretami. Ponowna wycena aktywnej
pozycji jest odmową, a pozycja po stornie wraca do stanu niewycenionej.

Ta warstwa zapisuje tylko księgi. Ewidencję różnic podatkowych (CIT) prowadzi `uslugi.ksiegi`, która
woła tę funkcję w jednej transakcji.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Mapping

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import db
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import dekretacja, dziennik, rozrachunki
from eliczydlo.ksiegi.dekretacja import KwotyDokumentu
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.ksiegi.model import na_grosze, z_groszy
from eliczydlo.kursy.nbp import WynikKursu, przelicz_na_zlote

_GROSZ_WALUTY = Decimal("0.01")


@dataclass(frozen=True)
class Wycena:
    """Jedna wycena pozycji na dzień bilansowy. Różnica dodatnia to strata, ujemna to zysk."""

    id: int
    rozrachunek_id: int
    dzien: date
    waluta: str
    kwota_waluty: Decimal
    kurs: Decimal
    tabela_nbp: str
    data_kursu: date
    wartosc_ksiegi: Decimal
    wartosc_bilansowa: Decimal
    roznica: Decimal
    dekret_wyceny_id: int | None
    dekret_odwrocenia_id: int | None

    @property
    def odwrocenie_dzien(self) -> date:
        """Pierwszy dzień następnego okresu, na który wycena jest odwracana."""
        return self.dzien + timedelta(days=1)

    @property
    def kierunek_roznicy(self) -> str:
        """Strata (zobowiązanie w złotych wzrosło), zysk (spadło) albo brak różnicy."""
        if self.roznica == 0:
            return "brak"
        return "strata" if self.roznica > 0 else "zysk"

    @property
    def kwota_roznicy(self) -> Decimal:
        """Kwota różnicy bez znaku; kierunek podaje `kierunek_roznicy`."""
        return abs(self.roznica)


@dataclass(frozen=True)
class WynikWyceny:
    dzien: date
    #: Wyceny zapisane w tym przebiegu.
    wyceny: tuple[Wycena, ...]
    #: Rozrachunki otwarte na dzień, które już miały wycenę. Pomijane, nie zmieniane.
    juz_wycenione: tuple[int, ...]


def _z_wiersza(w: sqlite3.Row) -> Wycena:
    return Wycena(
        id=int(w["id"]),
        rozrachunek_id=int(w["rozrachunek_id"]),
        dzien=date.fromisoformat(str(w["dzien"])),
        waluta=str(w["waluta"]),
        kwota_waluty=Decimal(str(w["kwota_waluty"])),
        kurs=Decimal(str(w["kurs"])),
        tabela_nbp=str(w["tabela_nbp"]),
        data_kursu=date.fromisoformat(str(w["data_kursu"])),
        wartosc_ksiegi=z_groszy(int(w["wartosc_ksiegi_grosze"])),
        wartosc_bilansowa=z_groszy(int(w["wartosc_bilansowa_grosze"])),
        roznica=z_groszy(int(w["roznica_grosze"])),
        dekret_wyceny_id=None if w["dekret_wyceny_id"] is None else int(w["dekret_wyceny_id"]),
        dekret_odwrocenia_id=None
        if w["dekret_odwrocenia_id"] is None
        else int(w["dekret_odwrocenia_id"]),
    )


def _ustaw_row_factory(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row


def wycena_pozycji(conn: sqlite3.Connection, *, rozrachunek_id: int, dzien: date) -> Wycena | None:
    """Wycena tej pozycji na ten dzień albo `None`, gdy pozycja nie jest wyceniona."""
    _ustaw_row_factory(conn)
    w = conn.execute(
        "SELECT * FROM wycena_zobowiazania WHERE rozrachunek_id = ? AND dzien = ?",
        (rozrachunek_id, dzien.isoformat()),
    ).fetchone()
    return None if w is None else _z_wiersza(w)


def wyceny_na_dzien(conn: sqlite3.Connection, dzien: date) -> list[Wycena]:
    """Wszystkie wyceny z dnia bilansowego, w kolejności rozrachunków."""
    _ustaw_row_factory(conn)
    return [
        _z_wiersza(w)
        for w in conn.execute(
            "SELECT * FROM wycena_zobowiazania WHERE dzien = ? ORDER BY rozrachunek_id",
            (dzien.isoformat(),),
        ).fetchall()
    ]


def wycena_po_id(conn: sqlite3.Connection, wycena_id: int) -> Wycena:
    """Wycena o tym numerze albo odmowa, a nie `None`."""
    _ustaw_row_factory(conn)
    w = conn.execute("SELECT * FROM wycena_zobowiazania WHERE id = ?", (wycena_id,)).fetchone()
    if w is None:
        raise KsiegiError(f"Nie ma wyceny o numerze {wycena_id}.", kod="ksiegi.wycena_nieznana")
    return _z_wiersza(w)


def wyceniony(conn: sqlite3.Connection, *, rozrachunek_id: int, dzien: date) -> bool:
    return wycena_pozycji(conn, rozrachunek_id=rozrachunek_id, dzien=dzien) is not None


def _kwota_faktury_w_walucie(conn: sqlite3.Connection, dekret_id: int) -> Decimal:
    """Brutto faktury w walucie obcej: netto i VAT z `dekret_kurs_waluty` (migracja 0178)."""
    w = conn.execute(
        "SELECT netto_waluty, vat_waluty FROM dekret_kurs_waluty WHERE dekret_id = ?", (dekret_id,)
    ).fetchone()
    if w is None:
        raise KsiegiError(
            f"Dekret {dekret_id} jest w walucie obcej, a nie ma zapisanego kursu i kwot w walucie.",
            kod="ksiegi.wycena_brak_kursu_dekretu",
        )
    return Decimal(str(w[0])) + Decimal(str(w[1]))


def otwarte_zobowiazania_walutowe(
    conn: sqlite3.Connection, *, dzien: date
) -> list[tuple[rozrachunki.Rozrachunek, str, Decimal]]:
    """Zobowiązania w walucie obcej otwarte na dzień: rozrachunek, waluta i brutto faktury w walucie.

    Otwarte liczy się jak w zamknięciu: rozliczenia z datą operacji do dnia włącznie. Zobowiązanie
    w złotych nie wchodzi, bo nie ma czego wyceniać kursem."""
    wynik: list[tuple[rozrachunki.Rozrachunek, str, Decimal]] = []
    for r in rozrachunki.rozrachunki(
        conn, na_dzien=dzien, rodzaj="zobowiazanie", tylko_otwarte=True
    ):
        waluta = rozrachunki.waluta_dekretu(conn, r.dekret_id)
        if waluta is None:
            continue
        wynik.append((r, waluta, _kwota_faktury_w_walucie(conn, r.dekret_id)))
    return wynik


def kwota_otwarta_w_walucie(r: rozrachunki.Rozrachunek, kwota_faktury: Decimal) -> Decimal:
    """Część faktury w walucie, która jest jeszcze otwarta: `kwota * pozostalo / kwota rozrachunku`.

    Przy całej fakturze to dokładnie kwota faktury. Przy zapłacie częściowej wycenia się tylko resztę.
    """
    return (kwota_faktury * r.pozostalo / r.kwota).quantize(_GROSZ_WALUTY, rounding=ROUND_HALF_UP)


def waluty_do_wyceny(conn: sqlite3.Connection, *, dzien: date) -> tuple[str, ...]:
    """Waluty pozycji otwartych na `dzien`, których jeszcze nie wyceniono: tyle kursów trzeba pobrać.

    Tylko odczyt. Wolno ją wołać przed transakcją i przed siecią, bo nic nie zapisuje."""
    return tuple(
        sorted(
            {
                waluta
                for r, waluta, _ in otwarte_zobowiazania_walutowe(conn, dzien=dzien)
                if not wyceniony(conn, rozrachunek_id=r.id, dzien=dzien)
            }
        )
    )


def wymagaj_okresu_nastepnego(conn: sqlite3.Connection, *, dzien: date) -> None:
    """Dekret odwracający wycenę trafia pierwszego dnia następnego okresu: bez niego wycena odmawia przed zapisem."""
    odwrocenie = dzien + timedelta(days=1)
    okres = conn.execute(
        "SELECT 1 FROM okres_obrotowy WHERE data_od = ?", (odwrocenie.isoformat(),)
    ).fetchone()
    if okres is None:
        raise KsiegiError(
            f"Brak okresu obrotowego od {odwrocenie.isoformat()}. Dekret odwracający wycenę trafia "
            "pierwszego dnia następnego okresu, więc najpierw załóż ten okres.",
            kod="ksiegi.wycena_brak_okresu_nastepnego",
        )


def wycen(
    conn: sqlite3.Connection,
    *,
    dzien: date,
    kursy: Mapping[str, WynikKursu],
) -> WynikWyceny:
    """Zapisuje wycenę otwartych na `dzien` zobowiązań w walucie, kursami podanymi przez wołającego.

    Kursy pobiera wołający PRZED tą funkcją, poza transakcją, bo pobranie idzie przez sieć. Tutaj
    pozycje czyta się ponownie, bo mogły się zmienić po pobraniu kursów. Pozycja w walucie, dla której
    brak kursu w `kursy` albo kurs z błędem, odmawia przed pierwszym zapisem, więc nie zostaje
    wycena tylko części pozycji. Pozycje już wycenione są pomijane i wymienione w wyniku. Gdy wszystkie
    są wycenione, wycena odmawia.
    """
    odwrocenie = dzien + timedelta(days=1)

    with transakcja(conn):
        otwarte = otwarte_zobowiazania_walutowe(conn, dzien=dzien)
        if not otwarte:
            raise KsiegiError(
                f"Na dzień {dzien.isoformat()} nie ma zobowiązań w walucie obcej do wyceny.",
                kod="ksiegi.wycena_brak_pozycji",
            )
        do_wyceny: list[tuple[rozrachunki.Rozrachunek, str, Decimal]] = []
        juz_liczba: list[int] = []
        for r, waluta, kwota_faktury in otwarte:
            if wyceniony(conn, rozrachunek_id=r.id, dzien=dzien):
                juz_liczba.append(r.id)
            else:
                do_wyceny.append((r, waluta, kwota_faktury))
        juz = tuple(juz_liczba)
        if not do_wyceny:
            raise KsiegiError(
                f"Wszystkie zobowiązania w walucie otwarte na {dzien.isoformat()} są już wycenione "
                f"(rozrachunki {', '.join(str(i) for i in juz)}). Ponowna wycena tej samej pozycji "
                "jest odmową; błędną wycenę cofa się poleceniem `ksiegi wycena cofnij`.",
                kod="ksiegi.wycena_juz_wyceniona",
            )

        kompletne: dict[str, tuple[Decimal, str, date]] = {}
        for waluta in sorted({w for _, w, _ in do_wyceny}):
            kurs = kursy.get(waluta)
            if kurs is None:
                raise KsiegiError(
                    f"Brak pobranego kursu NBP {waluta} na dzień bilansowy {dzien.isoformat()}: pozycja w tej "
                    "walucie pojawiła się po pobraniu kursów. Nic nie zostało zapisane; ponów wycenę.",
                    kod="ksiegi.wycena_brak_kursu",
                )
            if kurs.blad is not None or kurs.kurs is None or kurs.tabela is None or kurs.data_publikacji is None:
                raise KsiegiError(
                    f"Brak kursu NBP {waluta} na dzień bilansowy {dzien.isoformat()}: "
                    f"{kurs.blad or 'NBP nie podał kompletnego kursu'} Nic nie zostało zapisane; "
                    "wycena wymaga kursu z numerem tabeli i datą publikacji.",
                    kod="ksiegi.wycena_brak_kursu",
                )
            kompletne[waluta] = (kurs.kurs, kurs.tabela, kurs.data_publikacji)
        wymagaj_okresu_nastepnego(conn, dzien=dzien)

        wyceny: list[Wycena] = []
        for r, waluta, kwota_faktury in do_wyceny:
            kurs_nbp, tabela_nbp, data_publikacji = kompletne[waluta]
            kwota_w = kwota_otwarta_w_walucie(r, kwota_faktury)
            bilansowa = przelicz_na_zlote(kwota_w, kurs_nbp)
            roznica = na_grosze(bilansowa) - na_grosze(r.pozostalo)

            dekret_wyceny_id: int | None = None
            dekret_odwrocenia_id: int | None = None
            if roznica != 0:
                wzor = dekretacja.schemat(
                    "wycena_zobowiazania_strata" if roznica > 0 else "wycena_zobowiazania_zysk"
                )
                opis = f"Wycena zobowiązania w {waluta} na dzień bilansowy {dzien.isoformat()}: {r.opis}".strip()
                wynik = dekretacja.zadekretuj(
                    conn,
                    wzor=wzor,
                    kwoty=KwotyDokumentu(netto=Decimal("0"), vat=Decimal("0"), brutto=abs(z_groszy(roznica))),
                    data_operacji=dzien,
                    data_zaksiegowania=dzien,
                    opis=opis,
                    nip=r.kontrahent_nip,
                    dokument_id=None,
                )
                dekret_wyceny_id = wynik.dekret_id
                # Odwrócenie to te same pozycje z zamienioną stroną, tą samą kwotą, pierwszego dnia
                # następnego okresu. Nie jest to storno: storno datuje się dniem dekretu pierwotnego.
                odwrotne = [
                    PozycjaDekretu(
                        konto_numer=p.konto_numer,
                        strona="Ma" if p.strona == "Wn" else "Wn",
                        kwota=p.kwota,
                        opis=p.opis,
                    )
                    for p in dziennik.pozycje_dekretu(conn, dekret_wyceny_id)
                ]
                dekret_odwrocenia_id = dziennik.zaksieguj(
                    conn,
                    data_operacji=odwrocenie,
                    data_zaksiegowania=odwrocenie,
                    opis=f"Odwrócenie wyceny zobowiązania w {waluta} z dnia {dzien.isoformat()}: {r.opis}".strip(),
                    pozycje=odwrotne,
                )

            cur = conn.execute(
                """
                INSERT INTO wycena_zobowiazania (
                    rozrachunek_id, dzien, waluta, kwota_waluty, kurs, tabela_nbp, data_kursu,
                    wartosc_ksiegi_grosze, wartosc_bilansowa_grosze, roznica_grosze,
                    dekret_wyceny_id, dekret_odwrocenia_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    r.id,
                    dzien.isoformat(),
                    waluta,
                    str(kwota_w),
                    str(kurs_nbp),
                    tabela_nbp,
                    data_publikacji.isoformat(),
                    na_grosze(r.pozostalo),
                    na_grosze(bilansowa),
                    roznica,
                    dekret_wyceny_id,
                    dekret_odwrocenia_id,
                ),
            )
            wycena_id = db.wymagany_lastrowid(cur)
            core_dziennik.zapisz(
                conn,
                operacja="wycena_zobowiazania",
                encja="wycena_zobowiazania",
                encja_id=wycena_id,
                dane_po={
                    "rozrachunek_id": r.id,
                    "dzien": dzien.isoformat(),
                    "waluta": waluta,
                    "kwota_waluty": str(kwota_w),
                    "kurs": str(kurs_nbp),
                    "tabela_nbp": tabela_nbp,
                    "roznica": str(z_groszy(roznica)),
                },
            )
            wyceny.append(wycena_po_id(conn, wycena_id))

    return WynikWyceny(dzien=dzien, wyceny=tuple(wyceny), juz_wycenione=juz)


def cofnij(conn: sqlite3.Connection, *, wycena_id: int) -> Wycena:
    """Cofa wycenę stornem: kasuje wiersz wyceny i storno obu dekretów, odwrócenie pierwsze.

    Wiersz kasuje się tutaj, przed stornem, bo strażnik `ksiegi.dekretacja.stornuj_dekret` odmawia
    storna dekretu, który ma wiersz wyceny. Storno zostaje w dzienniku dekretów, a wiersz nie jest
    już potrzebny, bo pozycja wraca do stanu niewycenionej. Jeśli coś zawiedzie, cała transakcja
    się wycofa i wycena zostanie.
    """
    with transakcja(conn):
        w = wycena_po_id(conn, wycena_id)
        conn.execute("DELETE FROM wycena_zobowiazania WHERE id = ?", (wycena_id,))
        core_dziennik.zapisz(
            conn,
            operacja="cofniecie_wyceny_zobowiazania",
            encja="wycena_zobowiazania",
            encja_id=wycena_id,
            dane_przed={
                "rozrachunek_id": w.rozrachunek_id,
                "dzien": w.dzien.isoformat(),
                "roznica": str(w.roznica),
            },
        )
        if w.dekret_odwrocenia_id is not None:
            dekretacja.stornuj_dekret(
                conn,
                dekret_id=w.dekret_odwrocenia_id,
                data_zaksiegowania=w.odwrocenie_dzien,
                opis=f"Storno odwrócenia wyceny z dnia {w.dzien.isoformat()}",
            )
        if w.dekret_wyceny_id is not None:
            dekretacja.stornuj_dekret(
                conn,
                dekret_id=w.dekret_wyceny_id,
                data_zaksiegowania=w.dzien,
                opis=f"Storno wyceny zobowiązania na dzień {w.dzien.isoformat()}",
            )
    return w

