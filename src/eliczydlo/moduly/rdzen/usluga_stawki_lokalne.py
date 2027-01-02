"""Usługa stawek podatków lokalnych: podatek za rok z pozycji, obowiązek, kategoria pojazdu, opłata targowa i zobowiązania.

Poza `zobowiazania_lokalne_roczne` wszystko to odczyt, który niczego nie zapisuje. Zobowiązanie deklaracji czyta
wpisy z `podatek_lokalny` i złożenia z rdzenia, a w kartotece niczego nie zmienia.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import assert_never

from eliczydlo.moduly.rdzen import baza_podatek_lokalny, usluga_zapisy, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_podatek_lokalny import DokumentLokalny, PodatekLokalny
from eliczydlo.moduly.rdzen.dane_stawki_lokalne import (
    KATEGORIE_NIERUCHOMOSCI,
    KATEGORIE_TRANSPORTU,
    DaneMasy,
    DaneObowiazku,
    DanePrzedmiotu,
    DaneRokuLokalnego,
    DaneTargowej,
    KwotaPrzedmiotu,
    PoliczLokalny,
    PoliczOplateTargowa,
    Przedmiot,
    Sklada,
    SprawdzMase,
    SprawdzObowiazek,
    WynikStawkiLokalnej,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, StatusZlozenia
from eliczydlo.moduly.rdzen.reguly_stawki_lokalne import (
    KATEGORIA_CIEZAROWEGO,
    KWOTA_LOKALNA,
    OBOWIAZEK_LOKALNY,
    OPLATA_TARGOWA,
    PODATEK_LOKALNY_ROKU,
)
from eliczydlo.moduly.rdzen.usluga_podatek_lokalny import klucz_gminy
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

# Ten sam rodzaj oświadczenia, którym rdzen zapisuje koniec obowiązku w gminie (N10-1-7).
_RODZAJ_KONCA = "rdzen.podatek_lokalny_koniec"
_KLUCZ_DEKLARACJI = "rdzen.deklaracja_lokalna"


def policz_podatek_lokalny(k: Kontekst, p: PoliczLokalny) -> WynikStawkiLokalnej:
    dzien = date(p.rok, 12, 31)
    cechy = k.firma.na_dzien(dzien)
    kwoty: list[KwotaPrzedmiotu] = []
    uwagi: list[str] = []
    for nr, przedmiot in enumerate(p.przedmioty, start=1):
        _sprawdz_przedmiot(p.podatek, nr, przedmiot)
        wynik = policz(
            KWOTA_LOKALNA,
            DanePrzedmiotu(
                przedmiot.kategoria,
                przedmiot.podstawa,
                przedmiot.stawka,
                _miesiace(p.rok, przedmiot),
                len(Okres.rok(p.rok).miesiace()),
            ),
            cechy=cechy,
            na_dzien=dzien,
            przepisy=k.przepisy,
        )
        kwoty.append(KwotaPrzedmiotu(wynik.kwota("kwota").wartosc))
        uwagi.extend(ustalenie.opis for ustalenie in wynik.ustalenia if ustalenie.klucz == "ponad_granice")
    # Podatek zaokrągla się dopiero z sumy pozycji, więc pozycje idą bez zaokrąglenia.
    roku = policz(PODATEK_LOKALNY_ROKU, DaneRokuLokalnego(tuple(kwoty)), cechy=cechy, na_dzien=dzien, przepisy=k.przepisy)
    return WynikStawkiLokalnej(roku, roku.kwota("podatek").wartosc, tuple(dict.fromkeys(uwagi)))


def sprawdz_obowiazek(k: Kontekst, p: SprawdzObowiazek) -> WynikStawkiLokalnej:
    cechy = k.firma.na_dzien(p.dzien)
    sklada = p.sklada if p.sklada is not None else _domyslny_sklada(p.podatek, cechy.forma)
    wynik = policz(
        OBOWIAZEK_LOKALNY,
        DaneObowiazku(p.podatek, p.zdarzenie, sklada),
        cechy=cechy,
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )
    return WynikStawkiLokalnej(wynik, None, ())


def sprawdz_mase(k: Kontekst, p: SprawdzMase) -> WynikStawkiLokalnej:
    dzien = date(p.rok, 12, 31)
    wynik = policz(
        KATEGORIA_CIEZAROWEGO,
        DaneMasy(p.masa),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    return WynikStawkiLokalnej(wynik, None, ())


def policz_oplate_targowa(k: Kontekst, p: PoliczOplateTargowa) -> WynikStawkiLokalnej:
    wynik = policz(
        OPLATA_TARGOWA,
        DaneTargowej(p.stawka, p.dni),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )
    return WynikStawkiLokalnej(wynik, wynik.kwota("oplata").wartosc, ())


def zobowiazania_lokalne_roczne(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """Deklaracja na podatek lokalny za rok, gdy para (podatek, gmina) miała wpis za rok poprzedni.

    Pozycja nie znika po złożeniu. Zostaje z `zalatwiono`, żeby lista pokazywała, co już zrobiono.
    """
    wpisy = baza_podatek_lokalny.czynne(k.conn)
    pary = sorted({(wpis.podatek, klucz_gminy(wpis.gmina)) for wpis in wpisy}, key=lambda para: (para[0].value, para[1]))
    wynik: list[Zobowiazanie] = []
    for rok in range(okres.od.year, okres.do.year + 1):
        konce = usluga_zapisy.oswiadczenia(k, _RODZAJ_KONCA, Okres(date.min, date(rok - 1, 12, 31)))
        for podatek, klucz in pary:
            grupa = [wpis for wpis in wpisy if wpis.podatek is podatek and klucz_gminy(wpis.gmina) == klucz]
            poprzednie = [w for w in grupa if w.rok == rok - 1 and _deklaracja_dotyczy(podatek, w.dokument)]
            if not poprzednie:
                continue
            kod_konca = f"{podatek.value}:{klucz}"
            if any(koniec.kod == kod_konca and koniec.od.year == rok - 1 for koniec in konce):
                continue
            rodzaj, klucz_terminu = _rodzaj_deklaracji(podatek)
            termin = k.przepisy.termin(klucz_terminu, date(rok, 1, 1))
            if not okres.od <= termin.dzien <= okres.do:
                continue
            encja_id = f"{podatek.value}:{klucz}:{rok}"
            wynik.append(
                Zobowiazanie(
                    klucz=_KLUCZ_DEKLARACJI,
                    nazwa=_nazwa_deklaracji(rodzaj, podatek, rok, poprzednie[-1].gmina),
                    kwota=None,
                    termin=termin,
                    encja="deklaracja_lokalna",
                    encja_id=encja_id,
                    zalatwiono=_zalatwiono(k, rodzaj, encja_id, podatek, rok, klucz),
                )
            )
    return tuple(wynik)


def _sprawdz_przedmiot(podatek: PodatekLokalny, nr: int, przedmiot: Przedmiot) -> None:
    dozwolone = KATEGORIE_NIERUCHOMOSCI if podatek is PodatekLokalny.NIERUCHOMOSCI else KATEGORIE_TRANSPORTU
    if przedmiot.kategoria not in dozwolone:
        raise Odmowa(
            "rdzen.kategoria_innego_podatku",
            "Ta pozycja należy do innego podatku.",
            "Policz ją osobno.",
            pole=f"przedmioty.{nr}.kategoria",
        )
    if przedmiot.od is not None and przedmiot.od.day != 1:
        raise Odmowa(
            "rdzen.obowiazek_niepelny_miesiac",
            "Obowiązek trwa pełne miesiące.",
            "Podaj pierwszy albo ostatni dzień miesiąca.",
            pole=f"przedmioty.{nr}.od",
        )
    if przedmiot.do is not None and przedmiot.do != Okres.miesiac(przedmiot.do.year, przedmiot.do.month).do:
        raise Odmowa(
            "rdzen.obowiazek_niepelny_miesiac",
            "Obowiązek trwa pełne miesiące.",
            "Podaj pierwszy albo ostatni dzień miesiąca.",
            pole=f"przedmioty.{nr}.do",
        )


def _miesiace(rok: int, przedmiot: Przedmiot) -> int:
    # Liczy miesiące, których pierwszy dzień mieści się w oknie. Brak daty to cały rok.
    od = przedmiot.od or date(rok, 1, 1)
    do = przedmiot.do or date(rok, 12, 31)
    return sum(1 for miesiac in Okres.rok(rok).miesiace() if od <= miesiac.od <= do)


def _domyslny_sklada(podatek: PodatekLokalny, forma: Forma) -> Sklada:
    # Pojazdy zawsze deklaracja. Osoba fizyczna z nieruchomością w JDG składa informację, reszta deklarację.
    if podatek is PodatekLokalny.SRODKI_TRANSPORTOWE:
        return Sklada.DEKLARACJE
    if forma is Forma.JDG:
        return Sklada.INFORMACJE
    return Sklada.DEKLARACJE


def _deklaracja_dotyczy(podatek: PodatekLokalny, dokument: DokumentLokalny) -> bool:
    # Decyzję wydaje organ, a DN-1 składa podatnik, więc od nieruchomości pozycję na rok następny rodzi tylko deklaracja.
    if podatek is PodatekLokalny.SRODKI_TRANSPORTOWE:
        return True
    return dokument is DokumentLokalny.DEKLARACJA


def _rodzaj_deklaracji(podatek: PodatekLokalny) -> tuple[str, str]:
    match podatek:
        case PodatekLokalny.NIERUCHOMOSCI:
            return "DN-1", "rdzen.termin_dn1"
        case PodatekLokalny.SRODKI_TRANSPORTOWE:
            return "DT-1", "rdzen.termin_dt1"
        case _ as nieznany:
            assert_never(nieznany)


def _nazwa_deklaracji(rodzaj: str, podatek: PodatekLokalny, rok: int, gmina: str | None) -> str:
    przedmiot = "nieruchomości" if podatek is PodatekLokalny.NIERUCHOMOSCI else "środków transportowych"
    nazwa = f"Deklaracja {rodzaj} na podatek od {przedmiot} za {rok}"
    return f"{nazwa}, gmina {gmina}" if gmina else nazwa


def _zalatwiono(
    k: Kontekst, rodzaj: str, encja_id: str, podatek: PodatekLokalny, rok: int, klucz: str
) -> date | None:
    # Złożenie liczy się od najwcześniejszego nieodrzuconego. Bez złożenia liczy się dzień utworzenia wpisu za ten rok.
    zlozone = [
        z for z in usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, rodzaj, encja_id)
        if z.status is not StatusZlozenia.ODRZUCONE
    ]
    if zlozone:
        return min(z.zlozono for z in zlozone).astimezone(WARSZAWA).date()
    utworzone = _utworzone_wpisy(k, podatek, rok, klucz)
    return min(utworzone).astimezone(WARSZAWA).date() if utworzone else None


def _utworzone_wpisy(k: Kontekst, podatek: PodatekLokalny, rok: int, klucz: str) -> list[datetime]:
    # Kolumna `utworzono` nie wchodzi w `WpisLokalny`, więc czyta się ją tu. Dla pary bez gminy liczy się każdy wpis podatku.
    wiersze: list[tuple[str | None, str]] = k.conn.execute(
        "SELECT gmina, utworzono FROM podatek_lokalny WHERE podatek = ? AND rok = ? AND wycofano IS NULL",
        (podatek.value, rok),
    ).fetchall()
    return [datetime.fromisoformat(utworzono) for gmina, utworzono in wiersze if klucz == "" or klucz_gminy(gmina) == klucz]

