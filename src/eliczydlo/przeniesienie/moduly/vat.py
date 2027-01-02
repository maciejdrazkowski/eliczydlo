"""Przeniesienie zwolnienia SME (art. 113b ustawy o VAT) z `zwolnienie_sme` i `zwolnienie_sme_panstwo`.

Numer EX z początkiem i końcem trafia do okna procedury `sme` w `vat_procedura`. Państwa idą do
`vat_procedura_panstwo` przez `procedura_id`, czyli nowy wiersz numeru. Okresy, które nakładają się w starym
programie, nie przechodzą: to sprawa użytkownika, więc dostają odmowę, a nie wybór programu. Wiersz z innym
podmiotem też odmawia, a państwo z odrzuconym numerem odmawia jako wiszące wskazanie.
"""

from __future__ import annotations

import calendar
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.budowa import CO_DALEJ_OBCY_PODMIOT
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.wartosci import ZlaWartosc, wiersz_starej
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza.klasy import SqlWartosc

TABELA_NUMERU = "zwolnienie_sme"
TABELA_PANSTWA = "zwolnienie_sme_panstwo"
NOWA_NUMERU = "vat_procedura"
NOWA_PANSTWA = "vat_procedura_panstwo"
TABELA_PODMIOTU = "podmiot"
PROCEDURA_SME = "sme"
CO_DALEJ_NAKLADANIE = (
    "Popraw okresy w starym programie, a potem ponów przeniesienie. Stary plik zostaje bez zmian."
)
CO_DALEJ_WISZACE = (
    "Numer EX tego państwa nie przeszedł do nowej bazy. Popraw numer w starym programie, "
    "a potem ponów przeniesienie. Stary plik zostaje bez zmian."
)


@dataclass(frozen=True, slots=True)
class _Okno:
    od: date
    # `None` znaczy okno bez końca.
    do: date | None


def _nakladaja_sie(a: _Okno, b: _Okno) -> bool:
    return a.od <= (b.do or date.max) and b.od <= (a.do or date.max)


def _data_lub_brak(pole: str, wartosc: object) -> date | None:
    return None if wartosc is None else odczyt.data(pole, wartosc)


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def _okno(w: Mapping[str, object], kolumna_od: str, kolumna_do: str) -> _Okno:
    # Numer i państwo mają różne nazwy kolumn dla tego samego okresu, więc nazwy podaje wołający.
    return _Okno(odczyt.data(kolumna_od, w[kolumna_od]), _data_lub_brak(kolumna_do, w[kolumna_do]))


def _entity_id_podmiotu(z: Zrodlo) -> str | None:
    wiersz = next(iter(z.wiersze(TABELA_PODMIOTU)), None)
    return None if wiersz is None else odczyt.tekst(wiersz["entity_id"])


def _nr(wartosc: object) -> int:
    if isinstance(wartosc, bool) or not isinstance(wartosc, int):
        raise ValueError(f"Numer {wartosc!r} powinien być liczbą całkowitą.")
    return wartosc


def _podmiot_zgodny(c: Cel, zrodla: tuple[Pochodzenie, ...], w: Mapping[str, object], podmiot: str | None) -> bool:
    entity = odczyt.tekst(w["entity_id"])
    if entity and entity != podmiot:
        c.odmowa(
            "przeniesienie.obcy_podmiot",
            zrodla,
            "Wiersz należy do innego podmiotu niż ten przenoszony.",
            CO_DALEJ_OBCY_PODMIOT,
        )
        return False
    return True


def zwolnienie_sme(z: Zrodlo, c: Cel) -> None:
    podmiot = _entity_id_podmiotu(z)
    nowe_numery: dict[int, int] = {}
    okna_numerow: list[_Okno] = []
    for w in sorted(z.wiersze(TABELA_NUMERU), key=lambda wiersz: _nr(wiersz["id"])):
        nr = _nr(w["id"])
        zrodla = (Pochodzenie(TABELA_NUMERU, str(nr)),)
        with wiersz_starej(c, TABELA_NUMERU, w["id"]):
            if not _podmiot_zgodny(c, zrodla, w, podmiot):
                continue
            numer = odczyt.tekst(w["numer_ex"])
            if numer is None:
                raise ZlaWartosc("numer_ex", w["numer_ex"], "numer EX")
            okno = _okno(w, "numer_od", "numer_do")
            if any(_nakladaja_sie(okno, inne) for inne in okna_numerow):
                c.odmowa(
                    "przeniesienie.okna_nakladaja_sie",
                    zrodla,
                    f"Numer EX nr {nr} obowiązuje w czasie, gdy obowiązuje już inny numer EX.",
                    CO_DALEJ_NAKLADANIE,
                )
                continue
            okna_numerow.append(okno)
            nowe_numery[nr] = c.wstaw(
                NOWA_NUMERU,
                {
                    "procedura": PROCEDURA_SME,
                    "numer": numer,
                    "posrednik": None,
                    "panstwo": None,
                    "data_zgloszenia": None,
                    "uprzednie_powiadomienie": _iso(_data_lub_brak("uprzednie_powiadomienie", w["uprzednie_powiadomienie"])),
                    "od": okno.od.isoformat(),
                    "do": _iso(okno.do),
                },
                zrodla=zrodla,
            )

    okna_panstw: dict[tuple[int, str], list[_Okno]] = {}
    for w in sorted(z.wiersze(TABELA_PANSTWA), key=lambda wiersz: _nr(wiersz["id"])):
        nr = _nr(w["id"])
        zrodla = (Pochodzenie(TABELA_PANSTWA, str(nr)),)
        numer_stary = _nr(w["numer_id"])
        nowy_numer = nowe_numery.get(numer_stary)
        if nowy_numer is None:
            c.odmowa(
                "przeniesienie.wiszace_wskazanie",
                zrodla,
                f"Państwo nr {nr} wskazuje numer EX nr {numer_stary}, który nie przeszedł do nowej bazy.",
                CO_DALEJ_WISZACE,
            )
            continue
        with wiersz_starej(c, TABELA_PANSTWA, w["id"]):
            if not _podmiot_zgodny(c, zrodla, w, podmiot):
                continue
            panstwo = odczyt.tekst(w["panstwo"])
            if panstwo is None:
                raise ZlaWartosc("panstwo", w["panstwo"], "kod państwa")
            okno = _okno(w, "od", "do")
            klucz = (numer_stary, panstwo)
            if any(_nakladaja_sie(okno, inne) for inne in okna_panstw.get(klucz, [])):
                c.odmowa(
                    "przeniesienie.okna_nakladaja_sie",
                    zrodla,
                    f"Państwo {panstwo} ma w numerze EX nr {numer_stary} okresy, które się nakładają.",
                    CO_DALEJ_NAKLADANIE,
                )
                continue
            okna_panstw.setdefault(klucz, []).append(okno)
            values: dict[str, SqlWartosc] = {
                "procedura_id": nowy_numer,
                "panstwo": panstwo,
                "od": okno.od.isoformat(),
                "do": _iso(okno.do),
            }
            c.wstaw(NOWA_PANSTWA, values, zrodla=zrodla)


# Rejestracje OSS i IOSS idą do `vat_procedura` jako okna bez numeru państwa, a zestawienie IOSS do `vat_ioss_pozycja`.
TABELA_OSS = "oss_rejestracja"
TABELA_IOSS = "ioss_rejestracja"
TABELA_ZESTAWIENIA = "ioss_zestawienie"
TABELA_BRAKU_IOSS = "ioss_brak_sprzedazy"
PROCEDURA_OSS = "oss"
PROCEDURA_IOSS = "ioss"
NOWA_ZESTAWIENIA = "vat_ioss_pozycja"
RODZAJ_BRAKU_IOSS = "vat.ioss_brak_sprzedazy"
KOD_BRAKU_IOSS = "brak_sprzedazy"
# Stary schemat nie ma kolumny podatku, więc podatek liczy się ze stawki, zaokrąglony jak kwoty w złotówkach.
_GROSZE = Decimal("0.01")
_PROCENT = Decimal(100)


def _kwota(pole: str, wartosc: object) -> Decimal:
    napis = odczyt.tekst(wartosc)
    if napis is None:
        raise ZlaWartosc(pole, wartosc, "kwota liczbowa")
    try:
        return Decimal(napis)
    except InvalidOperation as blad:
        raise ZlaWartosc(pole, wartosc, "kwota liczbowa") from blad


def _wymagany_tekst(pole: str, wartosc: object, oczekiwano: str) -> str:
    napis = odczyt.tekst(wartosc)
    if napis is None:
        raise ZlaWartosc(pole, wartosc, oczekiwano)
    return napis


def oss_rejestracja(z: Zrodlo, c: Cel) -> None:
    podmiot = _entity_id_podmiotu(z)
    okna: list[_Okno] = []
    for w in sorted(z.wiersze(TABELA_OSS), key=lambda wiersz: _nr(wiersz["id"])):
        nr = _nr(w["id"])
        zrodla = (Pochodzenie(TABELA_OSS, str(nr)),)
        with wiersz_starej(c, TABELA_OSS, w["id"]):
            if not _podmiot_zgodny(c, zrodla, w, podmiot):
                continue
            panstwo = _wymagany_tekst("panstwo_identyfikacji", w["panstwo_identyfikacji"], "kod państwa")
            okno = _okno(w, "data_rejestracji", "data_zakonczenia")
            if any(_nakladaja_sie(okno, inne) for inne in okna):
                c.odmowa(
                    "przeniesienie.okna_nakladaja_sie",
                    zrodla,
                    f"Rejestracja OSS nr {nr} obowiązuje w czasie, gdy obowiązuje już inna rejestracja OSS.",
                    CO_DALEJ_NAKLADANIE,
                )
                continue
            okna.append(okno)
            c.wstaw(
                NOWA_NUMERU,
                {
                    "procedura": PROCEDURA_OSS,
                    "numer": None,
                    "posrednik": None,
                    "panstwo": panstwo,
                    "data_zgloszenia": None,
                    "uprzednie_powiadomienie": None,
                    "od": okno.od.isoformat(),
                    "do": _iso(okno.do),
                },
                zrodla=zrodla,
            )


def ioss_rejestracja(z: Zrodlo, c: Cel) -> None:
    podmiot = _entity_id_podmiotu(z)
    okna: list[_Okno] = []
    for w in sorted(z.wiersze(TABELA_IOSS), key=lambda wiersz: _nr(wiersz["id"])):
        nr = _nr(w["id"])
        zrodla = (Pochodzenie(TABELA_IOSS, str(nr)),)
        with wiersz_starej(c, TABELA_IOSS, w["id"]):
            if not _podmiot_zgodny(c, zrodla, w, podmiot):
                continue
            numer = _wymagany_tekst("numer_im", w["numer_im"], "numer identyfikacyjny IM")
            zgloszono = odczyt.data("data_zgloszenia", w["data_zgloszenia"])
            # Stary schemat zna tylko dzień zgłoszenia, więc on jest też pierwszym dniem procedury.
            okno = _Okno(zgloszono, None)
            if any(_nakladaja_sie(okno, inne) for inne in okna):
                c.odmowa(
                    "przeniesienie.okna_nakladaja_sie",
                    zrodla,
                    f"Rejestracja IOSS nr {nr} obowiązuje w czasie, gdy obowiązuje już inna rejestracja IOSS.",
                    CO_DALEJ_NAKLADANIE,
                )
                continue
            okna.append(okno)
            c.wstaw(
                NOWA_NUMERU,
                {
                    "procedura": PROCEDURA_IOSS,
                    "numer": numer,
                    "posrednik": odczyt.tekst(w["posrednik_numer_im"]),
                    "panstwo": None,
                    "data_zgloszenia": zgloszono.isoformat(),
                    "uprzednie_powiadomienie": None,
                    "od": zgloszono.isoformat(),
                    "do": None,
                },
                zrodla=zrodla,
            )


def ioss_zestawienie(z: Zrodlo, c: Cel) -> None:
    podmiot = _entity_id_podmiotu(z)
    for w in sorted(z.wiersze(TABELA_ZESTAWIENIA), key=lambda wiersz: _nr(wiersz["id"])):
        nr = _nr(w["id"])
        zrodla = (Pochodzenie(TABELA_ZESTAWIENIA, str(nr)),)
        with wiersz_starej(c, TABELA_ZESTAWIENIA, w["id"]):
            if not _podmiot_zgodny(c, zrodla, w, podmiot):
                continue
            rok = odczyt.calkowita("rok", w["rok"])
            miesiac = odczyt.calkowita("miesiac", w["miesiac"])
            if not 1 <= miesiac <= 12:
                raise ZlaWartosc("miesiac", w["miesiac"], "miesiąc od 1 do 12")
            netto = _kwota("netto", w["netto"])
            stawka = _wymagany_tekst("stawka_panstwa", w["stawka_panstwa"], "stawka w procentach")
            podatek = (netto * _kwota("stawka_panstwa", stawka) / _PROCENT).quantize(_GROSZE, rounding=ROUND_HALF_UP)
            c.wstaw(
                NOWA_ZESTAWIENIA,
                {
                    "okres": f"{rok:04d}-{miesiac:02d}",
                    "kraj": _wymagany_tekst("kraj", w["kraj"], "kod państwa"),
                    "stawka": stawka,
                    "waluta": _wymagany_tekst("waluta", w["waluta"], "kod waluty"),
                    "podstawa_wal": f"{netto.quantize(_GROSZE, rounding=ROUND_HALF_UP):f}",
                    "podatek_wal": f"{podatek:f}",
                    "rodzaj_zapisu": "pierwotny",
                    "koryguje_id": None,
                    "powod_korekty": None,
                },
                zrodla=zrodla,
            )


def ioss_brak_sprzedazy(z: Zrodlo, c: Cel) -> None:
    podmiot = _entity_id_podmiotu(z)
    for w in z.wiersze(TABELA_BRAKU_IOSS):
        klucz = f"{_nr(w['rok'])}-{_nr(w['miesiac']):02d}"
        zrodla = (Pochodzenie(TABELA_BRAKU_IOSS, klucz),)
        with wiersz_starej(c, TABELA_BRAKU_IOSS, klucz):
            if not _podmiot_zgodny(c, zrodla, w, podmiot):
                continue
            rok = odczyt.calkowita("rok", w["rok"])
            miesiac = odczyt.calkowita("miesiac", w["miesiac"])
            if not 1 <= miesiac <= 12:
                raise ZlaWartosc("miesiac", w["miesiac"], "miesiąc od 1 do 12")
            potwierdzono = odczyt.data("potwierdzono", w["potwierdzono"])
            c.wstaw(
                "oswiadczenie",
                {
                    "rodzaj": RODZAJ_BRAKU_IOSS,
                    "kod": KOD_BRAKU_IOSS,
                    "od": date(rok, miesiac, 1).isoformat(),
                    "do": date(rok, miesiac, calendar.monthrange(rok, miesiac)[1]).isoformat(),
                    "wartosc": "tak",
                    "data_oswiadczenia": potwierdzono.isoformat(),
                },
                zrodla=zrodla,
            )


LADOWANIE: tuple[Ladowanie, ...] = (
    Ladowanie(faza=Faza.KARTOTEKI, funkcja=zwolnienie_sme),
    Ladowanie(faza=Faza.KARTOTEKI, funkcja=oss_rejestracja),
    Ladowanie(faza=Faza.KARTOTEKI, funkcja=ioss_rejestracja),
    Ladowanie(faza=Faza.ZAPISY, funkcja=ioss_zestawienie),
    Ladowanie(faza=Faza.KARTOTEKI, funkcja=ioss_brak_sprzedazy),
)
