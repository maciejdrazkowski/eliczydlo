"""Przeniesienie zwolnienia SME (art. 113b ustawy o VAT) z `zwolnienie_sme` i `zwolnienie_sme_panstwo`.

Numer EX z początkiem i końcem trafia do okna procedury `sme` w `vat_procedura`. Państwa idą do
`vat_procedura_panstwo` przez `procedura_id`, czyli nowy wiersz numeru. Okresy, które nakładają się w starym
programie, nie przechodzą: to sprawa użytkownika, więc dostają odmowę, a nie wybór programu. Wiersz z innym
podmiotem też odmawia, a państwo z odrzuconym numerem odmawia jako wiszące wskazanie.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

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


LADOWANIE: tuple[Ladowanie, ...] = (Ladowanie(faza=Faza.KARTOTEKI, funkcja=zwolnienie_sme),)
