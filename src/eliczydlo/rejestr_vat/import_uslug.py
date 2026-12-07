"""Faktura zakupu spoza KSeF od zagranicznego usługodawcy: import usług
(migracja 0050).

Usługa od podatnika z innego kraju, świadczona na rzecz firmy, ma miejsce
świadczenia w Polsce (art. 28b ust. 1 ustawy o VAT), a podatnikiem jest
nabywca (art. 17 ust. 1 pkt 4). Stąd wiersze po obu stronach ewidencji
JPK_V7M:

- sprzedażowa strona (`rejestr_vat_import_uslug`): K_29/K_30 dla usługodawcy
  z państwa członkowskiego UE (podatnik podatku od wartości dodanej, do
  którego stosuje się art. 28b), K_27/K_28 dla usługodawcy spoza UE;
- zakupowa strona (`rejestr_vat_zakup`): K_42 podstawa, K_43 ten sam podatek
  jako naliczony w tym samym okresie (art. 86 ust. 2 pkt 4 lit. a, ust. 10
  i ust. 10b pkt 3). P_51 się nie zmienia, bo P_38 i P_48 rosną o tę samą
  kwotę.

Moduł niczego nie zgaduje: kurs i numer tabeli NBP podaje użytkownik (program
nie ma dostępu do NBP), kraj i numer usługodawcy rozstrzygają o grupie pól,
a przy każdej wątpliwości jest odmowa z komunikatem. Nie pisze do `kpir_wpis`
(reguła 4 testu architektury) — koszt w księdze zapisuje `kpir.model`, a obie
mutacje łączy w jednej transakcji `uslugi.zakupy_zagraniczne`."""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import transakcja

_GROSZ = Decimal("0.01")

#: Stawka podatku należnego z importu usług (art. 28b + art. 41 ust. 1 ustawy
#: o VAT) w procentach — podstawą jest kwota w złotych po kursie NBP.
STAWKA_IMPORTU_USLUG_PROC = Decimal("23")

#: Państwa członkowskie UE poza Polską (kod ISO 3166-1 alfa-2). Polska jest
#: wyłączona: usługa od polskiego podatnika to faktura krajowa (KSeF), nie
#: import usług.
KRAJE_UE = frozenset(
    "AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PT RO SK SI ES SE".split()
)

#: Przedrostek numeru VAT UE tam, gdzie różni się od kodu ISO (Grecja: EL).
_PREFIKS_VAT_UE = {"GR": "EL"}

#: Numer tabeli kursów średnich NBP typu A, np. `173/A/NBP/2026`.
_TABELA_NBP = re.compile(r"\d{1,3}/A/NBP/\d{4}")
_KOD_WALUTY = re.compile(r"[A-Z]{3}")
_NR_IDENTYFIKACYJNY = re.compile(r"[A-Z0-9]{2,50}")

#: Prefiks sztucznego numeru KSeF, który odróżnia wiersz od faktur z KSeF i daje
#: UNIQUE na (numer VAT dostawcy, numer faktury).
PREFIKS_NR_KSEF = "POZA-KSEF/"


@dataclass(frozen=True)
class Dostawca:
    kraj: str
    #: Numer tak, jak stoi na fakturze (wielkie litery, bez spacji i myślników).
    nr_vat: str
    #: `KodKrajuNadaniaTIN` w JPK; `None` dla usługodawcy spoza UE, bo numer
    #: spoza UE (np. identyfikator OSS „EU123456789") nie ma kodu kraju ze
    #: słownika schemy.
    kod_kraju_tin: str | None
    #: `NrKontrahenta`/`NrDostawcy` w JPK — „wyłącznie kod cyfrowo-literowy",
    #: czyli bez kodu kraju, gdy ten idzie osobnym elementem.
    nr_bez_kodu: str
    z_ue: bool


def klasyfikuj_dostawce(kraj: str, nr_vat: str) -> Dostawca:
    """Rozstrzyga, czy usługodawca jest podatnikiem VAT z UE (K_29/K_30), czy
    spoza UE (K_27/K_28), wyłącznie z kraju i numeru podanych przez
    użytkownika."""
    kraj_n = (kraj or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{2}", kraj_n):
        raise NieprawidloweDaneError(
            f"Kraj usługodawcy {kraj!r} to nie dwuliterowy kod ISO (np. IE, US, DE).", kod="rejestr_vat.zakup_poza_ksef"
        )
    if kraj_n == "PL":
        raise NieprawidloweDaneError(
            "Usługodawca z Polski nie jest importem usług: jego faktura idzie przez "
            "KSeF (`ksef pull`), a nie przez ręczne dodanie faktury spoza KSeF.", kod="rejestr_vat.zakup_poza_ksef"
        )
    nr = re.sub(r"[\s.\-]", "", nr_vat or "").upper()
    if not _NR_IDENTYFIKACYJNY.fullmatch(nr):
        raise NieprawidloweDaneError(
            f"Numer VAT / identyfikacyjny usługodawcy {nr_vat!r} jest pusty albo ma znaki "
            "inne niż litery i cyfry. Przepisz go z faktury (np. IE1234567FA).", kod="rejestr_vat.zakup_poza_ksef"
        )
    if kraj_n in KRAJE_UE:
        prefiks = _PREFIKS_VAT_UE.get(kraj_n, kraj_n)
        if not nr.startswith(prefiks) or len(nr) <= len(prefiks):
            raise NieprawidloweDaneError(
                f"Usługodawca z kraju {kraj_n} (UE) musi mieć numer VAT UE z przedrostkiem "
                f"{prefiks} (np. {prefiks}1234567), a podano {nr_vat!r}. Bez numeru VAT UE "
                "program nie rozstrzyga, czy to podatnik, więc nie wybiera K_29/K_30 za "
                "użytkownika.", kod="rejestr_vat.zakup_poza_ksef"
            )
        return Dostawca(kraj_n, nr, prefiks, nr[len(prefiks):], True)
    return Dostawca(kraj_n, nr, None, nr, False)


def _zaokr(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _data(nazwa: str, tekst: str) -> date:
    try:
        return date.fromisoformat(tekst)
    except (TypeError, ValueError):
        raise NieprawidloweDaneError(
            f"{nazwa} {tekst!r} nie jest datą w formacie RRRR-MM-DD.", kod="rejestr_vat.zakup_poza_ksef"
        ) from None


@dataclass(frozen=True)
class ZakupPozaKSeF:
    """Zwalidowana i przeliczona faktura spoza KSeF, gotowa do zapisu."""

    numer_faktury: str
    nazwa_dostawcy: str
    dostawca: Dostawca
    data_wystawienia: date
    data_zaplaty: date
    waluta: str
    netto: Decimal
    vat_obcy: Decimal
    kurs: Decimal | None
    tabela_nbp: str | None
    vat_obcy_do_kosztow: bool | None
    opis: str | None
    netto_pln: Decimal
    vat_obcy_pln: Decimal
    podatek_import_pln: Decimal

    @property
    def brutto(self) -> Decimal:
        return self.netto + self.vat_obcy

    @property
    def koszt_pln(self) -> Decimal:
        """Koszt w KPiR w złotych: netto po kursie, a polski VAT sprzedawcy
        tylko wtedy, gdy użytkownik wprost tak wybrał (art. 23 ust. 1 pkt 43
        lit. a tiret drugie ustawy o PIT)."""
        if self.vat_obcy_do_kosztow:
            return self.netto_pln + self.vat_obcy_pln
        return self.netto_pln

    @property
    def nr_ksef_techniczny(self) -> str:
        return f"{PREFIKS_NR_KSEF}{self.dostawca.nr_vat}/{self.numer_faktury}"


def przygotuj(
    *,
    numer_faktury: str,
    nazwa_dostawcy: str,
    kraj_dostawcy: str,
    nr_vat_dostawcy: str,
    data_wystawienia: str,
    data_zaplaty: str,
    waluta: str,
    kwota_netto: Decimal,
    kwota_vat_obcego: Decimal = Decimal("0"),
    kurs: Decimal | None = None,
    tabela_nbp: str | None = None,
    vat_obcy_do_kosztow: bool | None = None,
    opis: str | None = None,
) -> ZakupPozaKSeF:
    """Waliduje dane faktury spoza KSeF i przelicza je na złote. Nic nie
    zgaduje: brak kursu, numeru tabeli, daty zapłaty albo wyboru co do polskiego
    VAT to odmowa."""
    numer = (numer_faktury or "").strip()
    nazwa = (nazwa_dostawcy or "").strip()
    if not numer:
        raise NieprawidloweDaneError("Podaj numer faktury usługodawcy.", kod="rejestr_vat.zakup_poza_ksef")
    if not nazwa:
        raise NieprawidloweDaneError("Podaj nazwę usługodawcy.", kod="rejestr_vat.zakup_poza_ksef")
    dostawca = klasyfikuj_dostawce(kraj_dostawcy, nr_vat_dostawcy)

    d_wyst = _data("Data wystawienia", data_wystawienia)
    d_zapl = _data("Data zapłaty", data_zaplaty)
    if d_zapl != d_wyst:
        raise NieprawidloweDaneError(
            f"Data zapłaty ({d_zapl.isoformat()}) różni się od daty wystawienia "
            f"({d_wyst.isoformat()}). Ta wersja programu obsługuje tylko fakturę płaconą w "
            "dniu wystawienia (np. abonament z góry): obowiązek podatkowy powstaje wtedy w "
            "jednym dniu, a kurs dla VAT (art. 31a) i dla PIT (art. 11a) jest ten sam. "
            "Program nie zgaduje kursu ani okresu dla faktury z inną datą zapłaty.", kod="rejestr_vat.zakup_poza_ksef"
        )

    waluta_n = (waluta or "").strip().upper()
    if not _KOD_WALUTY.fullmatch(waluta_n):
        raise NieprawidloweDaneError(f"Waluta {waluta!r} to nie trzyliterowy kod (np. EUR, USD, PLN).", kod="rejestr_vat.zakup_poza_ksef")
    if kwota_netto <= 0:
        raise NieprawidloweDaneError("Kwota netto musi być większa od zera.", kod="rejestr_vat.zakup_poza_ksef")
    if kwota_vat_obcego < 0:
        raise NieprawidloweDaneError("Kwota VAT z faktury nie może być ujemna.", kod="rejestr_vat.zakup_poza_ksef")

    tabela = (tabela_nbp or "").strip() or None
    if waluta_n == "PLN":
        if kurs is not None or tabela is not None:
            raise NieprawidloweDaneError(
                "Faktura w PLN nie ma kursu ani tabeli NBP — usuń je albo popraw walutę.", kod="rejestr_vat.zakup_poza_ksef"
            )
        netto_pln = _zaokr(kwota_netto)
        vat_pln = _zaokr(kwota_vat_obcego)
    else:
        if kurs is None or tabela is None:
            raise NieprawidloweDaneError(
                f"Faktura w {waluta_n} wymaga kursu średniego NBP i numeru tabeli A z "
                "ostatniego dnia roboczego przed dniem wystawienia faktury (np. 4,3100 i "
                "173/A/NBP/2026). Program nie ma dostępu do NBP i kursu nie zgaduje.", kod="rejestr_vat.zakup_poza_ksef"
            )
        if kurs <= 0:
            raise NieprawidloweDaneError("Kurs NBP musi być większy od zera.", kod="rejestr_vat.zakup_poza_ksef")
        if not _TABELA_NBP.fullmatch(tabela):
            raise NieprawidloweDaneError(
                f"Numer tabeli NBP {tabela!r} nie ma postaci „173/A/NBP/2026” (tabela A kursów "
                "średnich: numer/A/NBP/rok).", kod="rejestr_vat.zakup_poza_ksef"
            )
        netto_pln = _zaokr(kwota_netto * kurs)
        vat_pln = _zaokr(kwota_vat_obcego * kurs)

    if kwota_vat_obcego > 0 and vat_obcy_do_kosztow is None:
        raise NieprawidloweDaneError(
            f"Na fakturze jest VAT ({kwota_vat_obcego} {waluta_n}) wykazany przez zagraniczną "
            "firmę. Nie podlega odliczeniu (art. 88 ust. 3a pkt 7 ustawy o VAT); do kosztów PIT "
            "wchodzi tylko, gdy wprost tak zdecydujesz (art. 23 ust. 1 pkt 43 lit. a tiret "
            "drugie ustawy o PIT). Wskaż, czy wliczyć go do kosztów.", kod="rejestr_vat.zakup_poza_ksef"
        )
    if kwota_vat_obcego == 0 and vat_obcy_do_kosztow:
        raise NieprawidloweDaneError(
            "Wybrano wliczenie VAT do kosztów, ale na fakturze nie ma kwoty VAT.", kod="rejestr_vat.zakup_poza_ksef"
        )

    return ZakupPozaKSeF(
        numer_faktury=numer,
        nazwa_dostawcy=nazwa,
        dostawca=dostawca,
        data_wystawienia=d_wyst,
        data_zaplaty=d_zapl,
        waluta=waluta_n,
        netto=kwota_netto,
        vat_obcy=kwota_vat_obcego,
        kurs=kurs,
        tabela_nbp=tabela,
        vat_obcy_do_kosztow=vat_obcy_do_kosztow if kwota_vat_obcego > 0 else None,
        opis=(opis or "").strip() or None,
        netto_pln=netto_pln,
        vat_obcy_pln=vat_pln,
        podatek_import_pln=_zaokr(netto_pln * STAWKA_IMPORTU_USLUG_PROC / Decimal("100")),
    )


def zapisz_fakture(
    conn: sqlite3.Connection, zakup: ZakupPozaKSeF, *, nabywca_nip: str | None
) -> int:
    """Zapisuje fakturę spoza KSeF jako wiersz `faktura_zakupu`
    (`zrodlo = 'poza_ksef'`, niezaksięgowana). Druga ta sama faktura tego
    usługodawcy to odmowa, nie duplikat."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        istnieje = conn.execute(
            "SELECT id FROM faktura_zakupu WHERE nr_ksef = ?",
            (zakup.nr_ksef_techniczny,),
        ).fetchone()
        if istnieje is not None:
            raise NieprawidloweDaneError(
                f"Faktura {zakup.numer_faktury} usługodawcy {zakup.dostawca.nr_vat} jest już w "
                f"programie (faktura zakupu id={istnieje['id']}). Drugi raz jej nie dodaję.", kod="rejestr_vat.zakup_poza_ksef"
            )
        wystawiona = zakup.data_wystawienia.isoformat()
        cur = conn.execute(
            """
            INSERT INTO faktura_zakupu (
                nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
                data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
                data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
                zrodlo, kraj_dostawcy, dostawca_nr_vat, kurs_nbp, tabela_nbp,
                data_zaplaty, netto_pln, vat_obcy_pln, vat_obcy_do_kosztow,
                podatek_import_pln
            ) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '',
                      'poza_ksef', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                zakup.nr_ksef_techniczny,
                zakup.numer_faktury,
                zakup.nazwa_dostawcy,
                nabywca_nip,
                wystawiona,
                wystawiona,
                wystawiona,
                wystawiona,
                str(zakup.netto),
                str(zakup.vat_obcy),
                str(zakup.brutto),
                zakup.waluta,
                zakup.dostawca.kraj,
                zakup.dostawca.nr_vat,
                str(zakup.kurs) if zakup.kurs is not None else None,
                zakup.tabela_nbp,
                zakup.data_zaplaty.isoformat(),
                str(zakup.netto_pln),
                str(zakup.vat_obcy_pln),
                None if zakup.vat_obcy_do_kosztow is None else int(zakup.vat_obcy_do_kosztow),
                str(zakup.podatek_import_pln),
            ),
        )
        return wymagany_lastrowid(cur)


def zasilanie_import_uslug(
    conn: sqlite3.Connection, faktura_zakupu_id: int, *, srodek_trwaly: bool = False
) -> tuple[int, int]:
    """Wpisuje import usług z faktury `poza_ksef` po obu stronach rejestru VAT
    jednym zapisem: `rejestr_vat_import_uslug` (K_27/K_28 albo K_29/K_30) i
    `rejestr_vat_zakup` (K_42/K_43, prawo do odliczenia pełne). Zwraca
    `(id wiersza sprzedaży, id wiersza zakupu)`.

    Okres to miesiąc daty zapłaty (obowiązek podatkowy), a odliczenie wchodzi
    w tym samym okresie. Polski VAT sprzedawcy nie trafia nigdzie do rejestru."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        f = conn.execute(
            "SELECT * FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
        ).fetchone()
        if f is None:
            raise NieprawidloweDaneError(f"Brak faktury zakupu id={faktura_zakupu_id}.", kod="rejestr_vat.zakup_poza_ksef")
        if f["zrodlo"] != "poza_ksef":
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_zakupu_id} pochodzi z KSeF — import usług dotyczy "
                "tylko faktur dodanych spoza KSeF.", kod="rejestr_vat.zakup_poza_ksef"
            )
        if f["data_zaplaty"] != f["data_wystawienia"]:
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_zakupu_id} ma datę zapłaty inną niż datę "
                "wystawienia — tej wersji programu nie obsługujemy.", kod="rejestr_vat.zakup_poza_ksef"
            )
        dostawca = klasyfikuj_dostawce(f["kraj_dostawcy"], f["dostawca_nr_vat"])
        okres = f["data_zaplaty"][:7]
        podstawa = str(_zaokr(Decimal(f["netto_pln"])))
        podatek = str(_zaokr(Decimal(f["podatek_import_pln"])))
        k_podstawa, k_podatek = ("k_29", "k_30") if dostawca.z_ue else ("k_27", "k_28")

        cur_sprzedaz = conn.execute(
            f"""
            INSERT INTO rejestr_vat_import_uslug (
                okres, faktura_zakupu_id, kod_kraju_tin, nr_kontrahenta,
                nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia,
                {k_podstawa}, {k_podatek}
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                okres,
                faktura_zakupu_id,
                dostawca.kod_kraju_tin,
                dostawca.nr_bez_kodu,
                f["sprzedawca_nazwa"],
                f["numer_faktury"],
                f["data_wystawienia"],
                podstawa,
                podatek,
            ),
        )
        # Ta sama reguła co KSeF: środek trwały idzie do K_40/K_41, zwykły zakup
        # do K_42/K_43. Import ma pełne odliczenie (VAT naliczony = VAT należny).
        kol_netto, kol_vat = ("k_40", "k_41") if srodek_trwaly else ("k_42", "k_43")
        cur_zakup = conn.execute(
            f"""
            INSERT INTO rejestr_vat_zakup (
                okres, faktura_zakupu_id, nr_dostawcy, kod_kraju_tin, nazwa_dostawcy,
                dowod_zakupu, data_zakupu, nr_ksef, off, bfk, imp,
                prawo_do_odliczenia, srodek_trwaly, {kol_netto}, {kol_vat}
            ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0, 1, 0, 'pelne', ?, ?, ?)
            """,
            (
                okres,
                faktura_zakupu_id,
                dostawca.nr_bez_kodu,
                dostawca.kod_kraju_tin,
                f["sprzedawca_nazwa"],
                f["numer_faktury"],
                f["data_wystawienia"],
                1 if srodek_trwaly else 0,
                podstawa,
                podatek,
            ),
        )
        return wymagany_lastrowid(cur_sprzedaz), wymagany_lastrowid(cur_zakup)
