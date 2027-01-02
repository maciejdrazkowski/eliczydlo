"""Usługa sprzedaży wysyłkowej do UE: miejsce WSTO, procedury OSS i IOSS, zestawienie IOSS i zobowiązania OSS i IOSS.

Okna procedur są w `baza_sme`, zestawienie IOSS w `baza_procedury`. Złożenia idą przez `rdzen`. Odczyty niczego nie zapisują.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.moduly.vat import baza_procedury, baza_sme
from eliczydlo.moduly.vat.baza_sme import OknoProcedury
from eliczydlo.moduly.vat.dane import Zapisane
from eliczydlo.moduly.vat.dane_procedury import (
    CofnijZlozenieProcedury,
    DaneIoss,
    DaneWsto,
    ListaProcedur,
    PodgladProcedury,
    PodgladZlozenia,
    PoprawDateProcedury,
    PokazProcedury,
    SprawdzWsto,
    StornujIoss,
    WierszProcedury,
    ZacznijProcedure,
    ZakonczProcedure,
    ZapiszIoss,
    ZlozProcedure,
)
from eliczydlo.moduly.vat.dane_sme import Procedura
from eliczydlo.moduly.vat.reguly_procedury import (
    KLUCZ_EWIDENCJI_OSS,
    KLUCZ_TERMINU_IOSS,
    KLUCZ_TERMINU_OSS,
    WYBOR_IOSS_DOSTEPNA,
    WYBOR_MIEJSCA_WSTO,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KODY_ODMOW: tuple[str, ...] = (
    "vat.procedura_sme",
    "vat.ioss_zwolniony",
    "vat.ioss_poza_oknem",
    "vat.oss_poza_oknem",
    "vat.procedura_trwa",
    "vat.procedura_zlozona",
    "vat.oss_bez_kwoty",
    "vat.procedura_brak",
    "vat.ioss_brak_pozycji",
    "vat.zlozenie_nie_procedury",
)

RODZAJ_OSS = "VIU-DO"
RODZAJ_IOSS = "VIOSS-DO"
GODZINA_ZLOZENIA = 12
_NAZWY = {Procedura.SME: "SME", Procedura.OSS: "OSS", Procedura.IOSS: "IOSS"}
_BRAK_KWOTY = OpisOdmowy(
    kod="vat.oss_bez_kwoty",
    komunikat="Program nie policzył jeszcze kwoty tej deklaracji.",
    co_dalej="Otwórz dane deklaracji i uzupełnij kurs.",
    pole=None,
    przepisy=(),
)
_LIMIT_SKUTKOW = 4


def _odmowa(kod: str, komunikat: str, co_dalej: str, pole: str) -> Odmowa:
    return Odmowa(kod=kod, komunikat=komunikat, co_dalej=co_dalej, pole=pole)


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    # Wyzwalacz okna albo storna zwraca kod i komunikat, a tu staje się odmową, zanim dojdzie do wołającego.
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad


def _rodzaj(procedura: Procedura) -> str:
    if procedura is Procedura.OSS:
        return RODZAJ_OSS
    if procedura is Procedura.IOSS:
        return RODZAJ_IOSS
    raise ValueError("Zestawienie SME nie ma rodzaju złożenia OSS ani IOSS to błąd programu.")


def _klucz_terminu(procedura: Procedura) -> str:
    if procedura is Procedura.OSS:
        return KLUCZ_TERMINU_OSS
    if procedura is Procedura.IOSS:
        return KLUCZ_TERMINU_IOSS
    raise ValueError("Procedura SME nie ma terminu OSS ani IOSS to błąd programu.")


def _okres_zlozenia(procedura: Procedura, okres: Okres) -> str:
    # OSS składa się za kwartał (art. 130c ust. 2), IOSS za miesiąc (art. 138g ust. 2).
    if procedura is Procedura.OSS:
        return f"{okres.od.year:04d}-K{(okres.od.month - 1) // 3 + 1}"
    return f"{okres.od.year:04d}-{okres.od.month:02d}"


def _okres_z_tekstu(okres: str) -> Okres:
    rok, miesiac = (int(czesc) for czesc in okres.split("-"))
    return Okres.miesiac(rok, miesiac)


def _okresy(procedura: Procedura, od: date, do: date) -> tuple[Okres, ...]:
    # Okresy, których ostatni dzień leży w przedziale: kwartały dla OSS, miesiące dla IOSS.
    wynik: list[Okres] = []
    for rok in range(od.year - 1, do.year + 1):
        if procedura is Procedura.OSS:
            wynik.extend(Okres.kwartal(rok, kwartal) for kwartal in (1, 2, 3, 4))
        else:
            wynik.extend(Okres.miesiac(rok, miesiac) for miesiac in range(1, 13))
    return tuple(okres for okres in wynik if od <= okres.do <= do)


def _nachodzi(okres: Okres, od: date, do: date | None) -> bool:
    return okres.od <= (do or date.max) and od <= okres.do


def _nachodzi_dni(od: date, do: date, od_okna: date, do_okna: date | None) -> bool:
    return od <= (do_okna or date.max) and od_okna <= do


def _zlozono(k: Kontekst, procedura: Procedura, okres: Okres) -> date | None:
    zlozenia = [
        z
        for z in usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, _rodzaj(procedura), _okres_zlozenia(procedura, okres))
        if z.status is not StatusZlozenia.ODRZUCONE
    ]
    if not zlozenia:
        return None
    return min(z.zlozono for z in zlozenia).astimezone(WARSZAWA).date()


def _termin(k: Kontekst, procedura: Procedura, okres: Okres) -> Termin:
    return k.przepisy.termin(_klucz_terminu(procedura), okres.do)


def _skutki_okna(k: Kontekst, procedura: Procedura, od: date, do: date | None) -> tuple[str, ...]:
    zdania = [f"Procedura {_NAZWY[procedura]} działa od {od:%d.%m.%Y}" + ("" if do is None else f" do {do:%d.%m.%Y}") + "."]
    if procedura is Procedura.SME:
        return tuple(zdania)
    for okres in _okresy(procedura, od, date(od.year + 2, 12, 31)):
        if not _nachodzi(okres, od, do):
            continue
        zdania.append(
            f"Deklaracja {_NAZWY[procedura]} za {_okres_zlozenia(procedura, okres)} powstanie, "
            f"termin {_termin(k, procedura, okres).dzien:%d.%m.%Y}."
        )
        if len(zdania) > _LIMIT_SKUTKOW:
            break
    return tuple(zdania)


def procedura_czynna(k: Kontekst, procedura: Procedura, dzien: date) -> bool:
    return baza_sme.okno_na_dzien(k.conn, procedura, dzien) is not None


def deklaracja_oss_zlozona(k: Kontekst, procedura: Procedura, okres: Okres) -> bool:
    # Odrzucone złożenie nie liczy się jako złożona deklaracja, bo urząd jej nie przyjął.
    if procedura is Procedura.SME:
        raise _odmowa(
            "vat.procedura_sme", "Zwolnienie w innym państwie UE zapisuje się w innym miejscu.",
            "Otwórz rejestrację zwolnienia w UE.", "procedura",
        )
    zlozenia = usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, _rodzaj(procedura), _okres_zlozenia(procedura, okres))
    return any(z.status is not StatusZlozenia.ODRZUCONE for z in zlozenia)


def wsto(k: Kontekst, d: DaneWsto, dzien: date) -> Obliczenie:
    # Bez zapisu: to ta sama reguła, której używa N18 przy wystawianiu faktury.
    return policz(WYBOR_MIEJSCA_WSTO, d, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def sprawdz_wsto(k: Kontekst, p: SprawdzWsto) -> Obliczenie:
    d = DaneWsto(
        poprzedni_rok=p.poprzedni_rok,
        biezacy_przed=p.biezacy_przed,
        ta_dostawa=p.ta_dostawa,
        siedziba_tylko_pl=p.siedziba_tylko_pl,
        stale_miejsce_ue=p.stale_miejsce_ue,
        wysylka_z_pl=p.wysylka_z_pl,
        wybor_konsumpcji=p.wybor_konsumpcji,
        oss=procedura_czynna(k, Procedura.OSS, p.dzien),
    )
    return wsto(k, d, p.dzien)


def _sprawdz_zacznij(k: Kontekst, p: ZacznijProcedure) -> None:
    if p.procedura is Procedura.SME:
        raise _odmowa(
            "vat.procedura_sme", "Zwolnienie w innym państwie UE zapisuje się w innym miejscu.",
            "Otwórz rejestrację zwolnienia w UE.", "procedura",
        )
    if p.procedura is Procedura.IOSS:
        # Od 2027 r. firma zwolniona z VAT nie wchodzi do IOSS; odmowa pochodzi z tabeli, więc dane przesyłki są bez znaczenia.
        policz(
            WYBOR_IOSS_DOSTEPNA, DaneIoss(wartosc_przesylki=Decimal(0), z_panstwa_trzeciego=True),
            cechy=k.firma.na_dzien(p.od), na_dzien=p.od, przepisy=k.przepisy,
        )
    if any(okno.do is None or okno.do >= p.od for okno in baza_sme.okna(k.conn, p.procedura)):
        raise _odmowa(
            "vat.procedura_trwa", "Ta procedura jest już zapisana dla tych dat.",
            "Najpierw podaj jej ostatni dzień.", "od",
        )


def podglad_zacznij(k: Kontekst, p: ZacznijProcedure) -> PodgladProcedury:
    _sprawdz_zacznij(k, p)
    return PodgladProcedury(
        procedura=p.procedura, numer=p.numer, od=p.od, do=None,
        skutki=_skutki_okna(k, p.procedura, p.od, None),
    )


def zacznij_procedure(k: Kontekst, p: ZacznijProcedure) -> Zapisane:
    _sprawdz_zacznij(k, p)
    teraz = k.zegar.teraz()
    with _zapis(k):
        okno_id = baza_sme.nowe_okno(
            k.conn,
            p.procedura,
            p.od,
            {
                "numer": p.numer,
                "uprzednie_powiadomienie": None,
                "posrednik": p.posrednik,
                "panstwo": p.panstwo,
                "data_zgloszenia": None,
            },
            teraz=teraz,
        )
        dziennik.zapisz(k, "vat.procedura_zacznij", baza_sme.TABELA, okno_id, None, p)
    return Zapisane(id=okno_id)


def _okno_po_id(k: Kontekst, wpis_id: int) -> tuple[Procedura, OknoProcedury] | None:
    for procedura in Procedura:
        for okno in baza_sme.okna(k.conn, procedura):
            if okno.id == wpis_id:
                return procedura, okno
    return None


def _okno_do_zakonczenia(k: Kontekst, procedura: Procedura, ostatni_dzien: date) -> OknoProcedury:
    okno = baza_sme.okno_na_dzien(k.conn, procedura, ostatni_dzien)
    if okno is None or okno.do is not None:
        raise _odmowa(
            "vat.procedura_brak", f"Procedura {_NAZWY[procedura]} nie jest czynna w tym dniu.",
            "Wybierz dzień, w którym procedura jest czynna.", "ostatni_dzien",
        )
    return okno


def podglad_zakoncz(k: Kontekst, z: ZakonczProcedure) -> PodgladProcedury:
    okno = _okno_do_zakonczenia(k, z.procedura, z.ostatni_dzien)
    zniknie = tuple(
        f"Deklaracja {_NAZWY[z.procedura]} za {_okres_zlozenia(z.procedura, okres)} zniknie."
        for okres in _okresy(z.procedura, okno.od, date(okno.od.year + 2, 12, 31))
        if z.procedura is not Procedura.SME and okres.od > z.ostatni_dzien and _nachodzi(okres, okno.od, okno.do)
    )[:_LIMIT_SKUTKOW]
    return PodgladProcedury(
        procedura=z.procedura,
        numer=okno.numer or "",
        od=okno.od,
        do=z.ostatni_dzien,
        skutki=(f"Procedura kończy się {z.ostatni_dzien:%d.%m.%Y}.", *zniknie),
    )


def zakoncz_procedure(k: Kontekst, z: ZakonczProcedure) -> Zapisane:
    okno = _okno_do_zakonczenia(k, z.procedura, z.ostatni_dzien)
    with _zapis(k):
        baza_sme.zakoncz(k.conn, z.procedura, z.ostatni_dzien)
        dziennik.zapisz(k, "vat.procedura_zakoncz", baza_sme.TABELA, okno.id, None, z)
    return Zapisane(id=okno.id)


def _sprawdz_popraw(k: Kontekst, p: PoprawDateProcedury) -> tuple[Procedura, OknoProcedury]:
    znaleziono = _okno_po_id(k, p.procedura_id)
    if znaleziono is None:
        raise _odmowa("vat.procedura_brak", "Nie ma takiej procedury.", "Wybierz procedurę z listy.", "procedura_id")
    procedura, okno = znaleziono
    if okno.do is not None and p.od > okno.do:
        raise _odmowa(
            "vat.procedura_brak", "Nowy dzień jest po końcu procedury.",
            "Podaj dzień nie późniejszy niż koniec procedury.", "od",
        )
    if procedura is Procedura.SME:
        return procedura, okno
    # Deklaracje, których okres wypada z nowego okna, nie mogą mieć złożenia (art. 130c, 138g).
    nowy_koniec = okno.do if okno.do is not None else date(max(okno.od, p.od).year + 2, 12, 31)
    for okres in _okresy(procedura, min(okno.od, p.od), nowy_koniec):
        wypada = _nachodzi(okres, okno.od, okno.do) and not _nachodzi(okres, p.od, okno.do)
        if wypada and usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, _rodzaj(procedura), _okres_zlozenia(procedura, okres)):
            raise _odmowa(
                "vat.procedura_zlozona", "Deklaracja za ten okres jest już odnotowana.",
                "Poprawkę wpisz w bieżącej deklaracji. Gdy urząd odrzucił deklarację, cofnij złożenie.",
                "okres",
            )
    return procedura, okno


def podglad_popraw_date(k: Kontekst, p: PoprawDateProcedury) -> PodgladProcedury:
    procedura, okno = _sprawdz_popraw(k, p)
    return PodgladProcedury(
        procedura=procedura,
        numer=okno.numer or "",
        od=p.od,
        do=okno.do,
        skutki=(f"Procedura zacznie się {p.od:%d.%m.%Y}, było {okno.od:%d.%m.%Y}.", *_skutki_okna(k, procedura, p.od, okno.do)[1:]),
    )


def popraw_date_procedury(k: Kontekst, p: PoprawDateProcedury) -> Zapisane:
    procedura, okno = _sprawdz_popraw(k, p)
    with _zapis(k):
        baza_procedury.ustaw_od(k.conn, p.procedura_id, p.od.isoformat())
        dziennik.zapisz(k, "vat.procedura_popraw_date", baza_sme.TABELA, p.procedura_id, None, p, powod=p.powod)
    del procedura, okno
    return Zapisane(id=p.procedura_id)


def _sprawdz_okna_oss(k: Kontekst, procedura: Procedura, okres: Okres) -> None:
    if any(_nachodzi(okres, okno.od, okno.do) for okno in baza_sme.okna(k.conn, procedura)):
        return
    if procedura is Procedura.IOSS:
        raise _odmowa(
            "vat.ioss_poza_oknem", "W tym miesiącu firma nie miała IOSS.", "Sprawdź daty rejestracji.", "okres",
        )
    raise _odmowa(
        "vat.oss_poza_oknem", "W tym kwartale firma nie miała OSS.", "Sprawdź daty rejestracji.", "okres",
    )


def _sprawdz_zloz(k: Kontekst, p: ZlozProcedure) -> None:
    if p.procedura is Procedura.SME:
        raise _odmowa(
            "vat.procedura_sme", "Zwolnienie w innym państwie UE zapisuje się w innym miejscu.",
            "Otwórz rejestrację zwolnienia w UE.", "procedura",
        )
    _sprawdz_okna_oss(k, p.procedura, p.okres)
    # Złożenie odrzucone też blokuje: dopóki nie zostanie cofnięte, okres ma złożenie, jak mówi odmowa.
    if usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, _rodzaj(p.procedura), _okres_zlozenia(p.procedura, p.okres)):
        raise _odmowa(
            "vat.procedura_zlozona", "Deklaracja za ten okres jest już odnotowana.",
            "Poprawkę wpisz w bieżącej deklaracji. Gdy urząd odrzucił deklarację, cofnij złożenie.", "okres",
        )


def zloz_procedure(k: Kontekst, p: ZlozProcedure) -> Zapisane:
    _sprawdz_zloz(k, p)
    zlozono = datetime(p.dzien.year, p.dzien.month, p.dzien.day, GODZINA_ZLOZENIA, tzinfo=UTC)
    zlozenie = NoweZlozenie(
        kanal=KanalZlozenia.URZAD,
        rodzaj=_rodzaj(p.procedura),
        okres=_okres_zlozenia(p.procedura, p.okres),
        zlozono=zlozono,
        status=StatusZlozenia.WYSLANE,
        zrodlo=ZrodloZlozenia.RECZNIE,
        identyfikator=p.identyfikator,
    )
    return Zapisane(id=usluga_zlozenia.zapisz_zlozenie(k, zlozenie))


def _zlozenie_procedury(k: Kontekst, zlozenie_id: int) -> tuple[str, str]:
    zlozenie = usluga_zlozenia.zlozenie(k, zlozenie_id)
    if zlozenie.rodzaj not in (RODZAJ_OSS, RODZAJ_IOSS):
        raise _odmowa(
            "vat.zlozenie_nie_procedury", "To złożenie nie jest deklaracją OSS ani IOSS.",
            "Wybierz złożenie deklaracji OSS albo IOSS.", "zlozenie_id",
        )
    return zlozenie.rodzaj, zlozenie.okres or ""


def podglad_cofnij_zlozenie(k: Kontekst, p: CofnijZlozenieProcedury) -> PodgladZlozenia:
    rodzaj, okres = _zlozenie_procedury(k, p.zlozenie_id)
    return PodgladZlozenia(
        zlozenie_id=p.zlozenie_id,
        rodzaj=rodzaj,
        okres=okres,
        skutki=(f"Okres {okres} będzie znów otwarty do złożenia.",),
    )


def cofnij_zlozenie_procedury(k: Kontekst, p: CofnijZlozenieProcedury) -> Zapisane:
    _zlozenie_procedury(k, p.zlozenie_id)
    usluga_zlozenia.cofnij_zlozenie(k, p.zlozenie_id, p.powod)
    return Zapisane(id=p.zlozenie_id)


def _sprawdz_zapisu_ioss(k: Kontekst, okres: Okres) -> None:
    _sprawdz_okna_oss(k, Procedura.IOSS, okres)


def zapisz_ioss(k: Kontekst, p: ZapiszIoss) -> Zapisane:
    _sprawdz_zapisu_ioss(k, p.okres)
    with _zapis(k):
        wpis = baza_procedury.wstaw_pozycje(
            k.conn,
            k.zegar.teraz(),
            _okres_zlozenia(Procedura.IOSS, p.okres),
            p.kraj,
            f"{p.stawka:f}",
            p.waluta,
            p.podstawa,
            p.podatek,
        )
        dziennik.zapisz(k, "vat.ioss_zapisz", baza_procedury.TABELA, wpis, None, p)
    return Zapisane(id=wpis)


def stornuj_ioss(k: Kontekst, p: StornujIoss) -> Zapisane:
    # Storno przyjmuje tylko pozycję, która jest czynna: pierwotną i jeszcze nie zniesioną.
    if p.wpis_id not in {pozycja.id for pozycja in baza_procedury.czynne(k.conn)}:
        raise _odmowa(
            "vat.ioss_brak_pozycji", "Tej pozycji nie ma w zestawieniu albo już ją wystornowano.",
            "Wybierz pozycję z listy procedur.", "wpis_id",
        )
    wpis = baza_procedury.pozycja(k.conn, p.wpis_id)
    if wpis is None:
        raise RuntimeError("Czynna pozycja IOSS zniknęła między odczytami to błąd programu.")
    with _zapis(k):
        storno = baza_procedury.wstaw_storno(k.conn, k.zegar.teraz(), wpis, p.powod)
        dziennik.zapisz(k, "vat.ioss_stornuj", baza_procedury.TABELA, storno, None, p)
    return Zapisane(id=storno)


def procedury_lista(k: Kontekst, p: PokazProcedury) -> ListaProcedur:
    od, do = date(p.rok, 1, 1), date(p.rok, 12, 31)
    wiersze: list[WierszProcedury] = []
    for procedura in (Procedura.SME, Procedura.OSS, Procedura.IOSS):
        for okno in baza_sme.okna(k.conn, procedura):
            if _nachodzi_dni(od, do, okno.od, okno.do):
                koniec = "bez końca" if okno.do is None else f"do {okno.do:%d.%m.%Y}"
                wiersze.append(
                    WierszProcedury(
                        id=okno.id,
                        rodzaj="okno",
                        procedura=_NAZWY[procedura],
                        opis=f"od {okno.od:%d.%m.%Y} {koniec}, numer {okno.numer or 'brak'}",
                    )
                )
    okna_ioss = [okno for okno in baza_sme.okna(k.conn, Procedura.IOSS) if _nachodzi_dni(od, do, okno.od, okno.do)]
    for pozycja in baza_procedury.czynne(k.conn):
        okres = _okres_z_tekstu(pozycja.okres)
        if od <= okres.do <= do and any(_nachodzi(okres, okno.od, okno.do) for okno in okna_ioss):
            wiersze.append(
                WierszProcedury(
                    id=pozycja.id,
                    rodzaj="ioss",
                    procedura=_NAZWY[Procedura.IOSS],
                    opis=(
                        f"{pozycja.okres}, {pozycja.kraj}, stawka {pozycja.stawka}%: "
                        f"podstawa {pozycja.podstawa} {pozycja.waluta}, podatek {pozycja.podatek} {pozycja.waluta}"
                    ),
                )
            )
    return ListaProcedur(wiersze=tuple(wiersze), uwagi=())


def zobowiazania_oss(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    wynik: list[Zobowiazanie] = []
    for procedura, klucz, nazwa in (
        (Procedura.OSS, "vat.oss", "Deklaracja VAT OSS za kwartał"),
        (Procedura.IOSS, "vat.ioss", "Deklaracja VAT IOSS za miesiąc"),
    ):
        for okno in baza_sme.okna(k.conn, procedura):
            # Deklaracja jest za każdy okres, w którym procedura była czynna, także gdy nie było sprzedaży (art. 130c ust. 1).
            for okres_deklaracji in _okresy(procedura, date(okres.od.year - 1, 1, 1), okres.do):
                if not _nachodzi(okres_deklaracji, okno.od, okno.do):
                    continue
                termin = _termin(k, procedura, okres_deklaracji)
                if not okres.od <= termin.dzien <= okres.do:
                    continue
                wynik.append(
                    Zobowiazanie(
                        klucz=klucz,
                        nazwa=nazwa,
                        kwota=None,
                        termin=termin,
                        encja="vat_procedura",
                        encja_id=_okres_zlozenia(procedura, okres_deklaracji),
                        zalatwiono=_zlozono(k, procedura, okres_deklaracji),
                        powod_braku_kwoty=_BRAK_KWOTY,
                    )
                )
    return tuple(wynik)


def ewidencja_oss_do(k: Kontekst, rok: int) -> date:
    # Ewidencja OSS trzyma się 10 lat od końca roku, w którym dokonano dostaw (art. 130d ust. 3).
    return k.przepisy.termin(KLUCZ_EWIDENCJI_OSS, date(rok, 1, 1)).dzien


__all__ = [
    "KODY_ODMOW",
    "deklaracja_oss_zlozona",
    "ewidencja_oss_do",
    "procedura_czynna",
    "wsto",
]
