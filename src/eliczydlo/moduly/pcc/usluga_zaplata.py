"""Usługa zapłaty i deklaracji PCC: wpłaty na czynność, reszta do zapłaty i oznaczenie złożenia.

Każdy zapis idzie w jednej transakcji przez usługi rdzenu i dopisuje się do dziennika. Listę czynności i zobowiązania
składa `usluga`, która woła tu rozliczenie czynności.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja import usluga_decyzja, usluga_zaliczenie
from eliczydlo.moduly.ordynacja.dane_decyzja import Zobowiazanie67a
from eliczydlo.moduly.ordynacja.dane_zaliczenie import WplataNaDlug
from eliczydlo.moduly.pcc import baza, usluga
from eliczydlo.moduly.pcc.dane import PLATNIK_WSPOLNICY, Czynnosc
from eliczydlo.moduly.pcc.dane_zaplata import (
    RODZAJ_DEKLARACJI,
    CofnijDeklaracjePcc,
    CofnijZaplatePcc,
    CzescZaplaty,
    StanPcc,
    WynikZapisuPcc,
    ZapiszDeklaracjePcc,
    ZapiszZaplatePcc,
)
from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata, RodzajZapisu, Wplata
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zobowiazanie import PodatekPrzedawnienia

# Kody tylko tych odmów, które dokłada ten moduł. Kody z `pcc.usluga` i `pcc.reguly` są już w ich rejestrach.
KODY_ODMOW: tuple[str, ...] = (
    "pcc.czynnosc_powtorzona",
    "pcc.brak_wspolnika_zaplaty",
    "pcc.brak_podatku_do_zaplaty",
    "pcc.kwota_zaplaty",
    "pcc.zaplata_przed_czynnoscia",
    "pcc.nadplata",
    "pcc.brak_zaplaty",
    "pcc.deklaracja_jedno_pole",
    "pcc.w_zbiorczej",
    "pcc.brak_deklaracji",
)

_GROSZ = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class Rozliczenie:
    stan: StanPcc
    # Podatek po odjęciu rat, od którego liczy się reszta; `None`, gdy czynność nie ma terminu firmy albo podziału rat.
    podatek_po_ratach: Decimal | None
    wplaty: tuple[WplataNaDlug, ...]
    # Pierwszy dzień wpłaty, po której reszta spadła do zera; `None`, gdy reszty nie było albo nie ma podatku do zapłaty.
    dzien_splaty: date | None
    # Odmowa, gdy podziału rat nie da się ustalić. Wtedy reszta i kwota są `None`, a pozycja pokazuje powód.
    odmowa: OpisOdmowy | None


def kod_deklaracji_miesiaca(okres: Okres) -> str:
    # Zbiorcza deklaracja jest za cały miesiąc, więc kod to miesiąc, a okres oświadczenia to ten sam miesiąc.
    return f"miesiac:{_klucz_miesiaca(okres.od)}"


def zaplacono(k: Kontekst, czynnosc_id: int, dzien: date) -> Decimal:
    return sum((wplata.kwota for wplata in _wplaty_czynne(k, czynnosc_id, dzien)), Decimal(0))


def objete_czynnosci(k: Kontekst, miesiac: Okres) -> dict[int, Decimal]:
    """Rozdziela należność rat PCC za miesiąc na czynności z podatkiem, każdej najwyżej jej podatek.

    Decyzja nie mówi, która czynność jest objęta ratą, więc kolejność (dzień, numer) jest ustaleniem programu.
    """
    pozostalo = usluga_decyzja.objete_decyzja(k, Zobowiazanie67a.PCC, miesiac)
    wynik: dict[int, Decimal] = {}
    for czynnosc in sorted(usluga.czynnosci(k), key=lambda c: (c.dzien, c.id)):
        podatek = czynnosc.podatek
        if podatek is None or not miesiac.od <= czynnosc.dzien <= miesiac.do:
            continue
        objete = min(podatek, pozostalo)
        if objete > 0:
            wynik[czynnosc.id] = objete
            pozostalo -= objete
    return wynik


def rozlicz(k: Kontekst, czynnosc: Czynnosc, dzis: date) -> Rozliczenie:
    wplaty = _wplaty_czynne(k, czynnosc.id, czynnosc.dzien)
    suma = sum((wplata.kwota for wplata in wplaty), Decimal(0))
    ostatnia = max((wplata.data for wplata in wplaty), default=None)
    deklaracja = _deklaracja(k, czynnosc)
    termin = _termin(k, czynnosc)
    dlug = tuple(WplataNaDlug(dzien=wplata.data, kwota=wplata.kwota) for wplata in wplaty)
    podatek = czynnosc.podatek
    if podatek is None or termin is None:
        # Bez podatku albo bez terminu firmy program nie pilnuje reszty, więc jej nie ma.
        stan = StanPcc(czynnosc.id, podatek, suma, None, ostatnia, deklaracja, termin)
        return Rozliczenie(stan, None, dlug, None, None)
    try:
        objete = objete_czynnosci(k, Okres.miesiac(czynnosc.dzien.year, czynnosc.dzien.month))
    except Odmowa as odmowa:
        stan = StanPcc(czynnosc.id, podatek, suma, None, ostatnia, deklaracja, termin)
        return Rozliczenie(stan, None, dlug, None, odmowa.opis())
    po_ratach = podatek - objete.get(czynnosc.id, Decimal(0))
    reszta = max(Decimal(0), usluga_zaliczenie.stan_dlugu(k, po_ratach, termin.dzien, dlug, dzis).pozostalo)
    dzien_splaty = _dzien_splaty(k, po_ratach, termin.dzien, dlug) if reszta == 0 and po_ratach > 0 else None
    stan = StanPcc(czynnosc.id, podatek, suma, reszta, ostatnia, deklaracja, termin)
    return Rozliczenie(stan, po_ratach, dlug, dzien_splaty, None)


def stan(k: Kontekst, czynnosc_id: int) -> StanPcc:
    czynnosc = usluga.czynnosc_po_numerze(k, czynnosc_id)
    if czynnosc is None:
        raise _nieznana_czynnosc("czynnosc_id")
    return rozlicz(k, czynnosc, k.zegar.dzis()).stan


def zalatwiono(rozliczenie: Rozliczenie) -> date | None:
    """Dzień, od którego czynność nie ma nic do zapłaty: późniejszy z dnia złożenia i dnia spłaty reszty."""
    stan_czynnosci = rozliczenie.stan
    if stan_czynnosci.zostalo != 0 or stan_czynnosci.deklaracja is None:
        return None
    if rozliczenie.dzien_splaty is None:
        return stan_czynnosci.deklaracja
    return max(stan_czynnosci.deklaracja, rozliczenie.dzien_splaty)


def zapisz_zaplate(k: Kontekst, p: ZapiszZaplatePcc) -> WynikZapisuPcc:
    _sprawdz_kwoty(p.czesci)
    _sprawdz_powtorzenia(p.czesci)
    dzis = k.zegar.dzis()
    with transakcja(k.conn):
        pozycje: list[tuple[CzescZaplaty, Czynnosc, Rozliczenie]] = []
        for numer, czesc in enumerate(p.czesci):
            czynnosc = _czynnosc_do_zaplaty(k, numer, czesc, p.data)
            rozliczenie = rozlicz(k, czynnosc, dzis)
            if rozliczenie.odmowa is not None:
                raise _z_opisu(rozliczenie.odmowa)
            pozycje.append((czesc, czynnosc, rozliczenie))
        osoba = _osoba_zaplaty(k, p, tuple(czynnosc for _, czynnosc, _ in pozycje))
        for numer, (czesc, _, rozliczenie) in enumerate(pozycje):
            if czesc.kwota > _limit_zaplaty(k, rozliczenie, p.data):
                raise Odmowa(
                    "pcc.nadplata",
                    "Wpisana kwota jest większa niż podatek, który został.",
                    "Popraw kwotę.",
                    pole=f"czesci.{numer}.kwota",
                )
        for czesc, czynnosc, _ in pozycje:
            usluga_zapisy.zapisz_wplate(
                k,
                NowaWplata(
                    rodzaj=_rodzaj_wplaty(czesc.czynnosc_id),
                    data=p.data,
                    okres=_klucz_miesiaca(czynnosc.dzien),
                    kwota=czesc.kwota,
                    uwagi=p.uwagi,
                    osoba_id=osoba,
                ),
            )
    suma = sum((czesc.kwota for czesc, _, _ in pozycje), Decimal(0))
    return WynikZapisuPcc(f"Zapisano zapłatę {kwota_tekst(suma)} zł.")


def cofnij_zaplate(k: Kontekst, p: CofnijZaplatePcc) -> WynikZapisuPcc:
    wplata = usluga_zapisy.wplata(k, p.wplata_id)
    if wplata is None or not wplata.rodzaj.startswith("pcc:"):
        raise Odmowa("pcc.brak_zaplaty", "Nie ma zapłaty o tym numerze.", "Wybierz zapłatę z listy.", pole="wplata_id")
    with transakcja(k.conn):
        usluga_zapisy.cofnij_wplate(k, p.wplata_id, p.powod)
    return WynikZapisuPcc(f"Cofnięto zapłatę {kwota_tekst(wplata.kwota)} zł.")


def zapisz_deklaracje(k: Kontekst, p: ZapiszDeklaracjePcc) -> WynikZapisuPcc:
    with transakcja(k.conn):
        if p.czynnosc_id is not None and p.miesiac is None:
            czynnosc = _czynnosc_deklaracji(k, p.czynnosc_id)
            if usluga.zbiorcza_obejmuje(k, czynnosc):
                raise Odmowa(
                    "pcc.w_zbiorczej",
                    "Ta czynność jest w deklaracji zbiorczej.",
                    "Oznacz deklarację za cały miesiąc.",
                    pole="czynnosc_id",
                )
            usluga_zapisy.zapisz_oswiadczenie(
                k,
                RODZAJ_DEKLARACJI,
                str(czynnosc.id),
                Okres(czynnosc.dzien, czynnosc.dzien),
                "zlozona",
                p.dzien_zlozenia,
            )
        elif p.czynnosc_id is None and p.miesiac is not None:
            okres = _miesiac(p.miesiac.od)
            if baza.aktywny_wybor(k.conn, _klucz_miesiaca(okres.od)) is None:
                raise Odmowa(
                    "pcc.zbiorcza_nie_wybrana",
                    "Nie wybrano zbiorczej deklaracji.",
                    "Wybierz zbiorczą deklarację za ten miesiąc.",
                    pole="miesiac",
                )
            usluga_zapisy.zapisz_oswiadczenie(
                k, RODZAJ_DEKLARACJI, kod_deklaracji_miesiaca(okres), okres, "zlozona", p.dzien_zlozenia
            )
        else:
            raise _deklaracja_jedno_pole()
    return WynikZapisuPcc("Oznaczono deklarację jako złożoną.")


def cofnij_deklaracje(k: Kontekst, p: CofnijDeklaracjePcc) -> WynikZapisuPcc:
    with transakcja(k.conn):
        if p.czynnosc_id is not None and p.miesiac is None:
            czynnosc = _czynnosc_deklaracji(k, p.czynnosc_id)
            wpis = usluga_zapisy.oswiadczenie(
                k, RODZAJ_DEKLARACJI, str(czynnosc.id), Okres(czynnosc.dzien, czynnosc.dzien)
            )
            pole = "czynnosc_id"
        elif p.czynnosc_id is None and p.miesiac is not None:
            okres = _miesiac(p.miesiac.od)
            wpis = usluga_zapisy.oswiadczenie(k, RODZAJ_DEKLARACJI, kod_deklaracji_miesiaca(okres), okres)
            pole = "miesiac"
        else:
            raise _deklaracja_jedno_pole()
        if wpis is None:
            raise Odmowa(
                "pcc.brak_deklaracji",
                "Nie oznaczono tej deklaracji jako złożonej.",
                "Nic nie trzeba cofać.",
                pole=pole,
            )
        usluga_zapisy.cofnij_oswiadczenie(k, wpis.id, p.powod)
    return WynikZapisuPcc("Cofnięto oznaczenie deklaracji.")


def termin_platnosci(k: Kontekst, podatek: PodatekPrzedawnienia, okres: Okres) -> date | None:
    """Najpóźniejszy termin zapłaty czynności PCC dokonanych w okresie, z terminem zbiorczym, gdy jest wybrany."""
    if podatek is not PodatekPrzedawnienia.PCC:
        return None
    terminy: list[date] = []
    for czynnosc in usluga.czynnosci(k):
        if not okres.od <= czynnosc.dzien <= okres.do:
            continue
        termin = _termin(k, czynnosc)
        if termin is not None:
            terminy.append(termin.dzien)
    return max(terminy, default=None)


def _wplaty_czynne(k: Kontekst, czynnosc_id: int, dzien: date) -> tuple[Wplata, ...]:
    # Wpłaty idą pod rodzajem czynności i rokiem czynności, a w spółce cywilnej także pod każdym wspólnikiem.
    rodzaj = _rodzaj_wplaty(czynnosc_id)
    rok = dzien.year
    wplaty = list(usluga_zapisy.wplaty(k, rodzaj, rok))
    if k.firma.na_dzien(dzien).forma is Forma.SPOLKA_CYWILNA:
        for wspolnik in usluga_osoby.wspolnicy(k, dzien):
            if wspolnik.osoba_id is not None:
                wplaty.extend(usluga_zapisy.wplaty(k, rodzaj, rok, wspolnik.osoba_id))
    return tuple(wplata for wplata in wplaty if _czynna(k, wplata))


def _czynna(k: Kontekst, wplata: Wplata) -> bool:
    # Storno nie jest zapłatą, a wpłata, którą storno zdjęło, nie jest już czynna.
    return wplata.rodzaj_zapisu is not RodzajZapisu.STORNO and usluga_zapisy.wplata(k, wplata.id) is not None


def _dzien_splaty(k: Kontekst, po_ratach: Decimal, termin: date, dlug: tuple[WplataNaDlug, ...]) -> date | None:
    for dzien in sorted({wplata.dzien for wplata in dlug}):
        if usluga_zaliczenie.stan_dlugu(k, po_ratach, termin, dlug, dzien).pozostalo == 0:
            return dzien
    return None


def _termin(k: Kontekst, czynnosc: Czynnosc) -> Termin | None:
    # Zbiorcza deklaracja przenosi termin czynności na termin za miesiąc, więc ten termin wygrywa.
    zbiorczy = usluga.termin_zbiorczej(k, czynnosc)
    return czynnosc.termin if zbiorczy is None else zbiorczy


def _deklaracja(k: Kontekst, czynnosc: Czynnosc) -> date | None:
    miesiac = _miesiac(czynnosc.dzien)
    if usluga.zbiorcza_obejmuje(k, czynnosc):
        wpis = usluga_zapisy.oswiadczenie(k, RODZAJ_DEKLARACJI, kod_deklaracji_miesiaca(miesiac), miesiac)
    else:
        wpis = usluga_zapisy.oswiadczenie(
            k, RODZAJ_DEKLARACJI, str(czynnosc.id), Okres(czynnosc.dzien, czynnosc.dzien)
        )
    return None if wpis is None else wpis.data_oswiadczenia


def _czynnosc_do_zaplaty(k: Kontekst, numer: int, czesc: CzescZaplaty, data: date) -> Czynnosc:
    pole = f"czesci.{numer}.czynnosc_id"
    czynnosc = usluga.czynnosc_po_numerze(k, czesc.czynnosc_id)
    if czynnosc is None:
        raise _nieznana_czynnosc(pole)
    if czynnosc.podatek is None or czynnosc.podatek == 0 or czynnosc.termin is None:
        # Zero, brak podatku i pobór przez notariusza znaczą to samo: firma nie ma czego zapłacić w terminie.
        raise Odmowa(
            "pcc.brak_podatku_do_zaplaty",
            "Od tej czynności firma nie płaci podatku.",
            "Wybierz inną czynność.",
            pole=pole,
        )
    if data < czynnosc.dzien:
        raise Odmowa("pcc.zaplata_przed_czynnoscia", "Zapłata jest wcześniejsza niż czynność.", "Popraw datę.", pole="data")
    return czynnosc


def _sprawdz_kwoty(czesci: tuple[CzescZaplaty, ...]) -> None:
    for numer, czesc in enumerate(czesci):
        if czesc.kwota <= 0 or czesc.kwota != czesc.kwota.quantize(_GROSZ):
            raise Odmowa(
                "pcc.kwota_zaplaty",
                "Kwota musi być większa od zera i mieć pełne grosze.",
                "Popraw kwotę.",
                pole=f"czesci.{numer}.kwota",
            )


def _sprawdz_powtorzenia(czesci: tuple[CzescZaplaty, ...]) -> None:
    widziane: set[int] = set()
    for numer, czesc in enumerate(czesci):
        if czesc.czynnosc_id in widziane:
            raise Odmowa(
                "pcc.czynnosc_powtorzona",
                "Ta czynność jest podana dwa razy.",
                "Zostaw jedną pozycję.",
                pole=f"czesci.{numer}.czynnosc_id",
            )
        widziane.add(czesc.czynnosc_id)


def _osoba_zaplaty(k: Kontekst, p: ZapiszZaplatePcc, czynnosci: tuple[Czynnosc, ...]) -> int | None:
    wymagany = any(_platnik_wspolnicy(czynnosc) for czynnosc in czynnosci)
    if wymagany and p.wspolnik_id is None:
        raise Odmowa(
            "pcc.brak_wspolnika_zaplaty",
            "Ten podatek płacą wspólnicy.",
            "Wybierz wspólnika, który zapłacił.",
            pole="wspolnik_id",
        )
    if not wymagany and p.wspolnik_id is not None:
        raise Odmowa("pcc.pole_nie_dotyczy", "To pole nie dotyczy wybranej czynności.", "Wyczyść pole.", pole="wspolnik_id")
    return usluga_osoby.osoba_wspolnika(k, p.wspolnik_id)


def _platnik_wspolnicy(czynnosc: Czynnosc) -> bool:
    obliczenie = czynnosc.obliczenie
    return obliczenie is not None and any(
        ustalenie.klucz == "platnik" and ustalenie.wartosc == PLATNIK_WSPOLNICY for ustalenie in obliczenie.ustalenia
    )


def _limit_zaplaty(k: Kontekst, rozliczenie: Rozliczenie, dzien: date) -> Decimal:
    # Nadpłata to więcej niż należność bez odsetek na dzień zapłaty, czyli ta sama kwota, którą pokazuje `stan` jako resztę.
    termin = rozliczenie.stan.termin
    po_ratach = rozliczenie.podatek_po_ratach
    if termin is None or po_ratach is None:
        raise ValueError(
            f"Czynność {rozliczenie.stan.czynnosc_id} bez terminu albo podziału rat przy zapłacie to błąd programu."
        )
    return usluga_zaliczenie.stan_dlugu(k, po_ratach, termin.dzien, rozliczenie.wplaty, dzien).pozostalo


def _czynnosc_deklaracji(k: Kontekst, czynnosc_id: int) -> Czynnosc:
    czynnosc = usluga.czynnosc_po_numerze(k, czynnosc_id)
    if czynnosc is None:
        raise _nieznana_czynnosc("czynnosc_id")
    return czynnosc


def _deklaracja_jedno_pole() -> Odmowa:
    return Odmowa(
        "pcc.deklaracja_jedno_pole",
        "Wybierz czynność albo miesiąc.",
        "Wypełnij jedno z tych pól.",
        pole="czynnosc_id",
    )


def _nieznana_czynnosc(pole: str) -> Odmowa:
    return Odmowa("pcc.nieznana_czynnosc", "Nie ma czynności o tym numerze.", "Wybierz czynność z listy.", pole=pole)


def _z_opisu(opis: OpisOdmowy) -> Odmowa:
    return Odmowa(
        kod=opis.kod,
        komunikat=opis.komunikat,
        co_dalej=opis.co_dalej,
        pole=opis.pole,
        przepisy=opis.przepisy,
    )


def _miesiac(dzien: date) -> Okres:
    return Okres.miesiac(dzien.year, dzien.month)


def _klucz_miesiaca(dzien: date) -> str:
    return f"{dzien.year:04d}-{dzien.month:02d}"


def _rodzaj_wplaty(czynnosc_id: int) -> str:
    return f"pcc:{czynnosc_id}"
