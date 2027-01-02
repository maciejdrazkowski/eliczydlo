"""Usługa sprzedaży wysyłkowej do UE: miejsce WSTO, procedury OSS i IOSS, zestawienie IOSS i zobowiązania OSS i IOSS.

Okna procedur są w `baza_sme`, zestawienie IOSS w `baza_procedury`, złożenia w `rdzen`. Odczyty niczego nie zapisują.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime

from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.moduly.vat import baza_procedury, baza_sme
from eliczydlo.moduly.vat.baza_sme import OknoProcedury
from eliczydlo.moduly.vat.dane import Zapisane
from eliczydlo.moduly.vat.dane_procedury import (
    CofnijZlozenieProcedury,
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
from eliczydlo.moduly.vat import usluga_oss_kwoty
from eliczydlo.moduly.vat.reguly_oss_kwoty import KLUCZ_TERMINU_IOSS, KLUCZ_TERMINU_OSS, KOD_BRAKU_KURSU
from eliczydlo.moduly.vat.reguly_procedury import WYBOR_IOSS_DOSTEPNA, WYBOR_MIEJSCA_WSTO
from eliczydlo.moduly.vat.usluga_oss_kwoty import RODZAJ_IOSS, RODZAJ_OSS
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

GODZINA_ZLOZENIA = 12
# Pole ustawione przy deklaracji OSS albo IOSS, gdy dla okresu nie ma jeszcze kwoty (art. 130c ust. 1, art. 138g ust. 1).
_BRAK_KWOTY = OpisOdmowy(
    kod="vat.oss_bez_kwoty",
    komunikat="Program nie policzył jeszcze kwoty tej deklaracji.",
    co_dalej="Otwórz dane deklaracji i uzupełnij kurs.",
    pole=None,
    przepisy=(),
)
_NAZWY = {Procedura.SME: "SME", Procedura.OSS: "OSS", Procedura.IOSS: "IOSS"}
# Liczba podanych zdań skutku w podglądzie, żeby długa lista okresów nie zalała ekranu.
_LIMIT_SKUTKOW = 4
_ZAKRES_SKUTKOW_LAT = 2

KODY_ODMOW: tuple[str, ...] = (
    "vat.procedura_sme",
    "vat.ioss_poza_oknem",
    "vat.oss_poza_oknem",
    "vat.procedura_trwa",
    "vat.procedura_zlozona",
    "vat.oss_bez_kwoty",
    # Poniższe kody nie są w opisie kroku: dopisano je, bo przypadki nie mają innego kodu. Zgłoszone w raporcie.
    "vat.procedura_brak",
    "vat.ioss_brak_pozycji",
    "vat.zlozenie_nie_procedury",
    "vat.okres_nie_deklaracji",
)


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
    raise ValueError("Procedura SME nie ma rodzaju złożenia OSS ani IOSS, to błąd programu.")


def _klucz_terminu(procedura: Procedura) -> str:
    if procedura is Procedura.OSS:
        return KLUCZ_TERMINU_OSS
    if procedura is Procedura.IOSS:
        return KLUCZ_TERMINU_IOSS
    raise ValueError("Procedura SME nie ma terminu OSS ani IOSS, to błąd programu.")


def _okres_zlozenia(procedura: Procedura, okres: Okres) -> str:
    # OSS składa się za kwartał (art. 130c ust. 2), IOSS za miesiąc (art. 138g ust. 2).
    if procedura is Procedura.OSS:
        return f"{okres.od.year:04d}-K{(okres.od.month - 1) // 3 + 1}"
    return f"{okres.od.year:04d}-{okres.od.month:02d}"


def _okres_deklaracji(procedura: Procedura, okres: Okres) -> Okres:
    # Deklaracja jest za cały kwartał albo cały miesiąc, więc okres podany inaczej nie ma złożenia, które można odnotować.
    wzorzec = (
        Okres.kwartal(okres.od.year, (okres.od.month - 1) // 3 + 1)
        if procedura is Procedura.OSS
        else Okres.miesiac(okres.od.year, okres.od.month)
    )
    if okres != wzorzec:
        raise _odmowa(
            "vat.okres_nie_deklaracji",
            f"Deklaracja {_NAZWY[procedura]} jest za pełny okres, a podano inny.",
            "Podaj cały kwartał dla OSS albo cały miesiąc dla IOSS.",
            "okres",
        )
    return wzorzec


def _okresy(procedura: Procedura, od: date, do: date) -> tuple[Okres, ...]:
    # Okresy deklaracji, których koniec leży w przedziale od..do. Kwartały dla OSS, miesiące dla IOSS.
    wynik: list[Okres] = []
    for rok in range(od.year, do.year + 1):
        if procedura is Procedura.OSS:
            wynik.extend(Okres.kwartal(rok, kwartal) for kwartal in (1, 2, 3, 4))
        else:
            wynik.extend(Okres.miesiac(rok, miesiac) for miesiac in range(1, 13))
    return tuple(okres for okres in wynik if od <= okres.do <= do)


def _nachodzi(okres: Okres, okno: OknoProcedury | Okno | None) -> bool:
    # Bez okna nic nie nachodzi, a okno bez końca nachodzi od swojego początku.
    if okno is None:
        return False
    do = okno.do if okno.do is not None else date.max
    return okres.od <= do and okno.od <= okres.do


def _okres_z_tekstu(tekst: str) -> Okres:
    # Pozycja IOSS trzyma miesiąc jako RRRR-MM, zapisany przez `_okres_zlozenia`.
    rok, miesiac = (int(czesc) for czesc in tekst.split("-"))
    return Okres.miesiac(rok, miesiac)


def _termin(k: Kontekst, procedura: Procedura, okres: Okres) -> Termin:
    return k.przepisy.termin(_klucz_terminu(procedura), okres.do)


def _zlozono(k: Kontekst, procedura: Procedura, okres: Okres) -> date | None:
    zlozenia = [
        z
        for z in usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, _rodzaj(procedura), _okres_zlozenia(procedura, okres))
        if z.status is not StatusZlozenia.ODRZUCONE
    ]
    if not zlozenia:
        return None
    return min(z.zlozono for z in zlozenia).astimezone(WARSZAWA).date()


def _skutki(
    k: Kontekst,
    procedura: Procedura,
    stare: OknoProcedury | Okno | None,
    nowe: OknoProcedury | Okno | None,
) -> tuple[str, ...]:
    # Okresy, za które deklaracja powstaje albo znika przy zmianie okna. Bez okna OSS/IOSS nie ma deklaracji.
    if procedura is Procedura.SME:
        return ()
    poczatki = [okno.od for okno in (stare, nowe) if okno is not None]
    if not poczatki:
        return ()
    od = min(poczatki)
    do = date(od.year + _ZAKRES_SKUTKOW_LAT, 12, 31)
    zdania: list[str] = []
    for okres in _okresy(procedura, od, do):
        przed, po = _nachodzi(okres, stare), _nachodzi(okres, nowe)
        if po and not przed:
            zdania.append(
                f"Deklaracja {_NAZWY[procedura]} za {_okres_zlozenia(procedura, okres)} powstanie, "
                f"termin {_termin(k, procedura, okres).dzien:%d.%m.%Y}."
            )
        elif przed and not po:
            zdania.append(f"Deklaracja {_NAZWY[procedura]} za {_okres_zlozenia(procedura, okres)} zniknie.")
    return tuple(zdania[:_LIMIT_SKUTKOW])


def procedura_czynna(k: Kontekst, procedura: Procedura, dzien: date) -> bool:
    return baza_sme.okno_na_dzien(k.conn, procedura, dzien) is not None


def deklaracja_oss_zlozona(k: Kontekst, procedura: Procedura, okres: Okres) -> bool:
    # Odrzucone złożenie nie liczy się jako złożona deklaracja, bo urząd jej nie przyjął.
    if procedura is Procedura.SME:
        raise _odmowa(
            "vat.procedura_sme",
            "Zwolnienie w innym państwie UE zapisuje się w innym miejscu.",
            "Otwórz rejestrację zwolnienia w UE.",
            "procedura",
        )
    zlozenia = usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, _rodzaj(procedura), _okres_zlozenia(procedura, okres))
    return any(z.status is not StatusZlozenia.ODRZUCONE for z in zlozenia)


def wsto(k: Kontekst, d: DaneWsto, dzien: date) -> Obliczenie:
    # Bez zapisu: ta sama reguła, której użyje N18 przy wystawianiu faktury.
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
            "vat.procedura_sme",
            "Zwolnienie w innym państwie UE zapisuje się w innym miejscu.",
            "Otwórz rejestrację zwolnienia w UE.",
            "procedura",
        )
    if p.procedura is Procedura.IOSS:
        # Od 2027 r. firma zwolniona z VAT nie wchodzi do IOSS, a tabela mówi to bez danych przesyłki.
        dostepnosc: OpisOdmowy | None = WYBOR_IOSS_DOSTEPNA.dostepnosc(k.firma.na_dzien(p.od), p.od).odmowa
        if dostepnosc is not None:
            raise Odmowa(
                kod=dostepnosc.kod,
                komunikat=dostepnosc.komunikat,
                co_dalej=dostepnosc.co_dalej,
                pole=dostepnosc.pole,
                przepisy=dostepnosc.przepisy,
            )
    if any(okno.do is None or okno.do >= p.od for okno in baza_sme.okna(k.conn, p.procedura)):
        raise _odmowa(
            "vat.procedura_trwa",
            "Ta procedura jest już zapisana dla tych dat.",
            "Najpierw podaj jej ostatni dzień.",
            "od",
        )


def podglad_zacznij(k: Kontekst, p: ZacznijProcedure) -> PodgladProcedury:
    _sprawdz_zacznij(k, p)
    nowe = Okno(p.od, None)
    return PodgladProcedury(
        procedura=p.procedura,
        numer=p.numer,
        od=p.od,
        do=None,
        skutki=_skutki(k, p.procedura, None, nowe) or (f"Procedura {_NAZWY[p.procedura]} działa od {p.od:%d.%m.%Y}.",),
    )


def zacznij_procedure(k: Kontekst, p: ZacznijProcedure) -> Zapisane:
    _sprawdz_zacznij(k, p)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "vat.procedura_zacznij")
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
            teraz=k.zegar.teraz(),
        )
        dziennik.zapisz(k, "vat.procedura_zacznij", baza_sme.TABELA, okno_id, None, p)
    return Zapisane(id=okno_id)


def _okno_po_id(k: Kontekst, wpis_id: int) -> tuple[Procedura, OknoProcedury] | None:
    for procedura in Procedura:
        for okno in baza_sme.okna(k.conn, procedura):
            if okno.id == wpis_id:
                return procedura, okno
    return None


def _okno_czynne_w_dniu(k: Kontekst, procedura: Procedura, dzien: date) -> OknoProcedury:
    if procedura is Procedura.SME:
        raise _odmowa(
            "vat.procedura_sme",
            "Zwolnienie w innym państwie UE zapisuje się w innym miejscu.",
            "Otwórz rejestrację zwolnienia w UE.",
            "procedura",
        )
    okno = baza_sme.okno_na_dzien(k.conn, procedura, dzien)
    if okno is None or okno.do is not None:
        raise _odmowa(
            "vat.procedura_brak",
            f"Procedura {_NAZWY[procedura]} nie jest czynna w tym dniu.",
            "Wybierz dzień, w którym procedura jest czynna.",
            "ostatni_dzien",
        )
    return okno


def podglad_zakoncz(k: Kontekst, z: ZakonczProcedure) -> PodgladProcedury:
    okno = _okno_czynne_w_dniu(k, z.procedura, z.ostatni_dzien)
    nowe = Okno(okno.od, z.ostatni_dzien)
    return PodgladProcedury(
        procedura=z.procedura,
        numer=okno.numer or "",
        od=okno.od,
        do=z.ostatni_dzien,
        skutki=_skutki(k, z.procedura, Okno(okno.od, None), nowe) or (f"Procedura kończy się {z.ostatni_dzien:%d.%m.%Y}.",),
    )


def zakoncz_procedure(k: Kontekst, z: ZakonczProcedure) -> Zapisane:
    okno = _okno_czynne_w_dniu(k, z.procedura, z.ostatni_dzien)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "vat.procedura_zakoncz")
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
            "vat.procedura_brak",
            "Nowy dzień jest po końcu procedury.",
            "Podaj dzień nie późniejszy niż koniec procedury.",
            "od",
        )
    if procedura is Procedura.SME:
        return procedura, okno
    # Okres, za który złożono deklarację, nie może wypaść z okna, bo złożenie zostałoby bez procedury (art. 130c, 138g).
    nowe = Okno(p.od, okno.do)
    for okres in _okresy(procedura, min(okno.od, p.od), date(max(okno.od, p.od).year + _ZAKRES_SKUTKOW_LAT, 12, 31)):
        wypada = _nachodzi(okres, okno) and not _nachodzi(okres, nowe)
        if wypada and usluga_zlozenia.zlozenia(
            k, KanalZlozenia.URZAD, _rodzaj(procedura), _okres_zlozenia(procedura, okres)
        ):
            raise _odmowa(
                "vat.procedura_zlozona",
                "Deklaracja za ten okres jest już odnotowana.",
                "Poprawkę wpisz w bieżącej deklaracji. Gdy urząd odrzucił deklarację, cofnij złożenie.",
                "okres",
            )
    return procedura, okno


def podglad_popraw_date(k: Kontekst, p: PoprawDateProcedury) -> PodgladProcedury:
    procedura, okno = _sprawdz_popraw(k, p)
    skutki = _skutki(k, procedura, okno, Okno(p.od, okno.do))
    return PodgladProcedury(
        procedura=procedura,
        numer=okno.numer or "",
        od=p.od,
        do=okno.do,
        skutki=(f"Procedura zacznie się {p.od:%d.%m.%Y}, było {okno.od:%d.%m.%Y}.", *skutki)[: _LIMIT_SKUTKOW + 1],
    )


def popraw_date_procedury(k: Kontekst, p: PoprawDateProcedury) -> Zapisane:
    _sprawdz_popraw(k, p)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "vat.procedura_popraw_date")
        baza_procedury.ustaw_od(k.conn, p.procedura_id, p.od.isoformat())
        dziennik.zapisz(k, "vat.procedura_popraw_date", baza_sme.TABELA, p.procedura_id, None, p, powod=p.powod)
    return Zapisane(id=p.procedura_id)


def _sprawdz_okna_oss(k: Kontekst, procedura: Procedura, okres: Okres) -> None:
    if any(_nachodzi(okres, okno) for okno in baza_sme.okna(k.conn, procedura)):
        return
    if procedura is Procedura.IOSS:
        raise _odmowa("vat.ioss_poza_oknem", "W tym miesiącu firma nie miała IOSS.", "Sprawdź daty rejestracji.", "okres")
    raise _odmowa("vat.oss_poza_oknem", "W tym kwartale firma nie miała OSS.", "Sprawdź daty rejestracji.", "okres")


def _sprawdz_zloz(k: Kontekst, p: ZlozProcedure) -> None:
    if p.procedura is Procedura.SME:
        raise _odmowa(
            "vat.procedura_sme",
            "Zwolnienie w innym państwie UE zapisuje się w innym miejscu.",
            "Otwórz rejestrację zwolnienia w UE.",
            "procedura",
        )
    okres = _okres_deklaracji(p.procedura, p.okres)
    _sprawdz_okna_oss(k, p.procedura, okres)
    # Złożenie odrzucone też blokuje: dopóki nie zostanie cofnięte, okres ma złożenie, jak mówi odmowa.
    if usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, _rodzaj(p.procedura), _okres_zlozenia(p.procedura, okres)):
        raise _odmowa(
            "vat.procedura_zlozona",
            "Deklaracja za ten okres jest już odnotowana.",
            "Poprawkę wpisz w bieżącej deklaracji. Gdy urząd odrzucił deklarację, cofnij złożenie.",
            "okres",
        )


def zloz_procedure(k: Kontekst, p: ZlozProcedure) -> Zapisane:
    _sprawdz_zloz(k, p)
    okres = _okres_deklaracji(p.procedura, p.okres)
    zlozenie = NoweZlozenie(
        kanal=KanalZlozenia.URZAD,
        rodzaj=_rodzaj(p.procedura),
        okres=_okres_zlozenia(p.procedura, okres),
        zlozono=datetime(p.dzien.year, p.dzien.month, p.dzien.day, GODZINA_ZLOZENIA, tzinfo=UTC),
        status=StatusZlozenia.WYSLANE,
        zrodlo=ZrodloZlozenia.RECZNIE,
        identyfikator=p.identyfikator,
    )
    with _zapis(k):
        zlozenie_id = usluga_zlozenia.zapisz_zlozenie(k, zlozenie)
        # Kwoty przy złożeniu są podstawą korekt w następnych okresach (art. 130c ust. 5a, art. 138g ust. 5).
        usluga_oss_kwoty.zapisz_kwoty_zlozenia(k, p.procedura, okres)
    return Zapisane(id=zlozenie_id)


def _zlozenie_procedury(k: Kontekst, zlozenie_id: int) -> tuple[str, str]:
    zlozenie = usluga_zlozenia.zlozenie(k, zlozenie_id)
    if zlozenie.rodzaj not in (RODZAJ_OSS, RODZAJ_IOSS):
        raise _odmowa(
            "vat.zlozenie_nie_procedury",
            "To złożenie nie jest deklaracją OSS ani IOSS.",
            "Wybierz złożenie deklaracji OSS albo IOSS.",
            "zlozenie_id",
        )
    return zlozenie.rodzaj, zlozenie.okres or ""


def podglad_cofnij_zlozenie(k: Kontekst, p: CofnijZlozenieProcedury) -> PodgladZlozenia:
    _rodzaj_z_zlozenia, okres = _zlozenie_procedury(k, p.zlozenie_id)
    return PodgladZlozenia(
        zlozenie_id=p.zlozenie_id,
        rodzaj=_rodzaj_z_zlozenia,
        okres=okres,
        skutki=(f"Okres {okres} będzie znów otwarty do złożenia.",),
    )


def cofnij_zlozenie_procedury(k: Kontekst, p: CofnijZlozenieProcedury) -> Zapisane:
    rodzaj, okres = _zlozenie_procedury(k, p.zlozenie_id)
    with _zapis(k):
        usluga_zlozenia.cofnij_zlozenie(k, p.zlozenie_id, p.powod)
        usluga_oss_kwoty.cofnij_kwoty_zlozenia(k, rodzaj, okres, p.powod)
    return Zapisane(id=p.zlozenie_id)


def zapisz_ioss(k: Kontekst, p: ZapiszIoss) -> Zapisane:
    okres = _okres_deklaracji(Procedura.IOSS, p.okres)
    _sprawdz_okna_oss(k, Procedura.IOSS, okres)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "vat.ioss_zapisz")
        wpis = baza_procedury.wstaw_pozycje(
            k.conn,
            k.zegar.teraz(),
            _okres_zlozenia(Procedura.IOSS, okres),
            p.kraj,
            f"{p.stawka:f}",
            p.waluta,
            p.podstawa,
            p.podatek,
        )
        dziennik.zapisz(k, "vat.ioss_zapisz", baza_procedury.TABELA, wpis, None, p)
    return Zapisane(id=wpis)


def stornuj_ioss(k: Kontekst, p: StornujIoss) -> Zapisane:
    # Storno przyjmuje tylko pozycję czynną: pierwotną, której nie zniosło jeszcze storno.
    wpis = baza_procedury.pozycja(k.conn, p.wpis_id)
    if wpis is None or p.wpis_id not in {pozycja.id for pozycja in baza_procedury.czynne(k.conn)}:
        raise _odmowa(
            "vat.ioss_brak_pozycji",
            "Tej pozycji nie ma w zestawieniu albo już ją wystornowano.",
            "Wybierz pozycję z listy procedur.",
            "wpis_id",
        )
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "vat.ioss_stornuj")
        storno = baza_procedury.wstaw_storno(k.conn, k.zegar.teraz(), wpis, p.powod)
        dziennik.zapisz(k, "vat.ioss_stornuj", baza_procedury.TABELA, storno, None, p)
    return Zapisane(id=storno)


def procedury_lista(k: Kontekst, p: PokazProcedury) -> ListaProcedur:
    od, do = date(p.rok, 1, 1), date(p.rok, 12, 31)
    wiersze: list[WierszProcedury] = []
    for procedura in (Procedura.SME, Procedura.OSS, Procedura.IOSS):
        for okno in baza_sme.okna(k.conn, procedura):
            if okno.od <= do and (okno.do is None or okno.do >= od):
                koniec = "bez końca" if okno.do is None else f"do {okno.do:%d.%m.%Y}"
                wiersze.append(
                    WierszProcedury(
                        id=okno.id,
                        rodzaj="okno",
                        procedura=_NAZWY[procedura],
                        opis=f"od {okno.od:%d.%m.%Y} {koniec}, numer {okno.numer or 'brak'}",
                    )
                )
    okna_ioss = [okno for okno in baza_sme.okna(k.conn, Procedura.IOSS) if okno.od <= do and (okno.do is None or okno.do >= od)]
    for pozycja in baza_procedury.czynne(k.conn):
        okres = _okres_z_tekstu(pozycja.okres)
        if od <= okres.do <= do and any(_nachodzi(okres, okno) for okno in okna_ioss):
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


def _kwota_deklaracji(k: Kontekst, procedura: Procedura, okres: Okres, nazwa: str) -> tuple[str, OpisOdmowy]:
    # Kwota w euro idzie do nazwy pozycji. Gdy kwoty jeszcze nie ma, powód mówi dlaczego; brak kursu zostaje przy dawnym powodzie.
    try:
        deklaracja = usluga_oss_kwoty.dane_deklaracji_oss(k, procedura, okres)
    except Odmowa as blad:
        if blad.kod == KOD_BRAKU_KURSU:
            return nazwa, _BRAK_KWOTY
        return nazwa, blad.opis()
    return f"{nazwa}, do zapłaty {kwota_tekst(deklaracja.do_zaplaty_eur)} EUR", OpisOdmowy(
        kod="vat.oss_kwota_w_euro",
        komunikat="Kwotę tej deklaracji płaci się w euro.",
        co_dalej="Otwórz dane deklaracji i zapłać podaną kwotę w euro.",
        pole=None,
        przepisy=(),
    )


def zobowiazania_oss(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    wynik: list[Zobowiazanie] = []
    for procedura, klucz, nazwa in (
        (Procedura.OSS, "vat.oss", "Deklaracja VAT OSS za kwartał"),
        (Procedura.IOSS, "vat.ioss", "Deklaracja VAT IOSS za miesiąc"),
    ):
        for okno in baza_sme.okna(k.conn, procedura):
            # Deklaracja jest za każdy okres, w którym procedura była czynna, także bez sprzedaży (art. 130c ust. 1).
            for okres_deklaracji in _okresy(procedura, date(okres.od.year - 1, 1, 1), okres.do):
                if not _nachodzi(okres_deklaracji, okno):
                    continue
                termin = _termin(k, procedura, okres_deklaracji)
                if not okres.od <= termin.dzien <= okres.do:
                    continue
                nazwa_pozycji, powod = _kwota_deklaracji(k, procedura, okres_deklaracji, nazwa)
                wynik.append(
                    Zobowiazanie(
                        klucz=klucz,
                        nazwa=nazwa_pozycji,
                        kwota=None,
                        termin=termin,
                        encja="vat_procedura",
                        encja_id=_okres_zlozenia(procedura, okres_deklaracji),
                        zalatwiono=_zlozono(k, procedura, okres_deklaracji),
                        powod_braku_kwoty=powod,
                    )
                )
    return tuple(wynik)
