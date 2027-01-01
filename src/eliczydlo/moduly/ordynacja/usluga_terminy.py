"""Usługa listy terminów: obowiązki firmy za okres, ich stan i oznaczenie wykonania.

Lista niczego nie liczy sama. Obowiązki dają źródła modułów, a oznaczenie zapisuje się jako oświadczenie,
więc zamknięcie wpłatą albo złożeniem idzie swoją drogą i nie zmienia oznaczenia.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_terminy import (
    CofnijTermin,
    NieSprawdzono,
    PokazTerminy,
    StanTerminu,
    TerminNaLiscie,
    WynikTerminow,
    ZalatwTermin,
)
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_usluga_zapisy
from eliczydlo.silnik.kontekst import Kontekst, ZrodloZobowiazan
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres, dzien_po
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.modul_blad",
    "ordynacja.termin_nieznany",
    "ordynacja.termin_niejednoznaczny",
    "ordynacja.termin_juz_zalatwiony",
    "ordynacja.termin_nie_zalatwiony",
    "ordynacja.termin_zamkniety_zapisem",
    "ordynacja.termin_przyszly_dzien",
)

RODZAJ_ZALATWIONY = "ordynacja.termin_zalatwiony"
# Próg pilności to ustawienie programu, a nie termin z przepisu.
DNI_PILNE = 7
# Program zna przepisy od tego miesiąca, więc starsze zaległości nie wchodzą na listę.
NAJSTARSZY_MIESIAC = date(2025, 1, 1)
# Oznaczenie szuka się z zapasem, bo dzień ustawowy i dzień po przesunięciu mogą leżeć w innych miesiącach.
ZAPAS_DNI = 14

# Każdy moduł ze spisu źródeł musi mieć tu wpis, bo uwaga o braku składa się z nazwy działu.
NAZWY_DZIALOW: tuple[tuple[str, str], ...] = (
    ("rdzen", "Dane firmy"),
    ("pit", "PIT"),
    ("ryczalt", "Ryczałt"),
    ("kpir", "Księga przychodów"),
    ("vat", "VAT"),
    ("faktury", "Faktury i KSeF"),
    ("bank", "Bank"),
    ("place", "Płace"),
    ("zus", "ZUS"),
    ("ksiegi", "Księgi rachunkowe"),
    ("cit", "CIT"),
    ("pcc", "PCC"),
    ("ordynacja", "Urząd"),
    ("doradca", "Doradca"),
)

_KODY_SPRZED_PRZEPISOW = ("przepisy.brak_reguly", "przepisy.brak_wartosci")
_MIESIACE_DOPELNIACZ = (
    "stycznia",
    "lutego",
    "marca",
    "kwietnia",
    "maja",
    "czerwca",
    "lipca",
    "sierpnia",
    "września",
    "października",
    "listopada",
    "grudnia",
)
_LOG = logging.getLogger(__name__)


def terminy(k: Kontekst, p: PokazTerminy) -> WynikTerminow:
    zakres = _zakres(k, p)
    if zakres is None:
        return WynikTerminow(wiersze=(), niesprawdzone=(), uwagi=())
    obowiazki: list[Zobowiazanie] = []
    sprzed: list[tuple[str, Okres]] = []
    braki: list[tuple[str, Okres, OpisOdmowy]] = []
    for zrodlo in k.zrodla_zobowiazan:
        try:
            obowiazki.extend(_zobowiazania_zrodla(k, zrodlo, zakres))
        except Odmowa:
            # Po odmowie każdy miesiąc idzie osobno, żeby odmowa jednego nie zabrała wierszy pozostałych.
            for miesiac in zakres.miesiace():
                try:
                    obowiazki.extend(_zobowiazania_zrodla(k, zrodlo, miesiac))
                except Odmowa as blad:
                    if miesiac.do < p.okres.od and blad.kod in _KODY_SPRZED_PRZEPISOW:
                        sprzed.append((zrodlo.modul, miesiac))
                    else:
                        braki.append((zrodlo.modul, miesiac, blad.opis()))
    niesprawdzone = _scal_braki(braki)
    okres_oznaczen = Okres(zakres.od - timedelta(days=ZAPAS_DNI), p.okres.do + timedelta(days=ZAPAS_DNI))
    return WynikTerminow(
        wiersze=_wiersze(k, p, obowiazki, _zalatwienia(k, okres_oznaczen)),
        niesprawdzone=niesprawdzone,
        uwagi=_uwagi_sprzed(sprzed) + _uwagi_niesprawdzone(niesprawdzone),
    )


def zalatw_termin(k: Kontekst, p: ZalatwTermin) -> None:
    with transakcja(k.conn):
        zalatw_termin_w_transakcji(k, p)


def zalatw_termin_w_transakcji(k: Kontekst, p: ZalatwTermin) -> None:
    # Blok otwiera wołający, żeby oznaczenie szło razem z jego zapisami w jednym zatwierdzeniu.
    wymagaj_aktywnej(k.conn, "ordynacja.termin_zalatw")
    if p.wykonano > k.zegar.dzis():
        raise Odmowa(
            kod="ordynacja.termin_przyszly_dzien",
            komunikat="Dzień wykonania jeszcze nie nadszedł.",
            co_dalej="Wpisz dzień, w którym to zrobiono.",
            pole="wykonano",
        )
    zobowiazanie = _jeden(k, p.wskazanie)
    if zobowiazanie.zalatwiono is not None:
        raise _zamkniety()
    if _oznaczenie(k, zobowiazanie) is not None:
        raise Odmowa(
            kod="ordynacja.termin_juz_zalatwiony",
            komunikat="Ten termin jest już oznaczony jako wykonany.",
            co_dalej="Jeśli to pomyłka, cofnij oznaczenie.",
            pole="wskazanie",
        )
    dzien = zobowiazanie.termin.dzien_ustawowy
    rdzen_usluga_zapisy.zapisz_oswiadczenie(
        k, RODZAJ_ZALATWIONY, _kod(zobowiazanie), Okres(dzien, dzien), "zalatwiony", p.wykonano
    )


def cofnij_termin(k: Kontekst, p: CofnijTermin) -> None:
    with transakcja(k.conn):
        cofnij_termin_w_transakcji(k, p)


def cofnij_termin_w_transakcji(k: Kontekst, p: CofnijTermin) -> None:
    wymagaj_aktywnej(k.conn, "ordynacja.termin_cofnij")
    zobowiazanie = _jeden(k, p.wskazanie)
    if zobowiazanie.zalatwiono is not None:
        raise _zamkniety()
    oznaczenie = _oznaczenie(k, zobowiazanie)
    if oznaczenie is None:
        raise Odmowa(
            kod="ordynacja.termin_nie_zalatwiony",
            komunikat="Ten termin nie jest oznaczony jako wykonany.",
            co_dalej="Nic nie trzeba cofać.",
            pole="wskazanie",
        )
    rdzen_usluga_zapisy.cofnij_oswiadczenie(k, oznaczenie, p.powod)


def _zakres(k: Kontekst, p: PokazTerminy) -> Okres | None:
    # Firma nie ma wpisów ani odmów przed swoim początkiem, więc zakres zaczyna się nie wcześniej niż on.
    poczatek_firmy = k.firma.okresy[0].okno.od.replace(day=1)
    if p.zalegle:
        od = max(NAJSTARSZY_MIESIAC, poczatek_firmy)
    else:
        od = max(p.okres.od, poczatek_firmy)
    if od > p.okres.do:
        return None
    return Okres(od, p.okres.do)


def _zobowiazania_zrodla(k: Kontekst, zrodlo: ZrodloZobowiazan, okres: Okres) -> tuple[Zobowiazanie, ...]:
    try:
        return zrodlo.zobowiazania(k, okres)
    except Odmowa:
        raise
    except Exception as blad:
        # Treść wyjątku idzie tylko do logu, bo użytkownik widzi wynik bez wnętrza programu.
        _LOG.exception("Źródło %s nie dało terminów za %s.", zrodlo.modul, okres)
        raise Odmowa(
            kod="ordynacja.modul_blad",
            komunikat="Program nie sprawdził tych terminów.",
            co_dalej="Spróbuj ponownie. Jeśli błąd wraca, zgłoś go.",
        ) from blad


def _scal_braki(braki: list[tuple[str, Okres, OpisOdmowy]]) -> tuple[NieSprawdzono, ...]:
    # Kolejne miesiące tego samego modułu z tą samą odmową są jednym brakiem za cały ich przedział.
    scalone: list[tuple[str, Okres, OpisOdmowy]] = []
    for modul, okres, powod in braki:
        if scalone:
            poprzedni_modul, poprzedni_okres, poprzedni_powod = scalone[-1]
            if poprzedni_modul == modul and poprzedni_powod == powod and dzien_po(poprzedni_okres.do) == okres.od:
                scalone[-1] = (modul, Okres(poprzedni_okres.od, okres.do), powod)
                continue
        scalone.append((modul, okres, powod))
    return tuple(
        NieSprawdzono(id=numer, modul=modul, okres=okres, powod=powod)
        for numer, (modul, okres, powod) in enumerate(scalone, start=1)
    )


def _uwagi_sprzed(sprzed: list[tuple[str, Okres]]) -> tuple[str, ...]:
    # Jedna uwaga na moduł, a podaje najnowszy miesiąc, za który program przepisów nie zna.
    ostatnie: dict[str, Okres] = {}
    for modul, miesiac in sprzed:
        if modul not in ostatnie or miesiac.do > ostatnie[modul].do:
            ostatnie[modul] = miesiac
    return tuple(
        f"{_nazwa_dzialu(modul)}: zaległości sprzed {_miesiac_tekst(dzien_po(miesiac.do))} "
        "program nie sprawdza, bo nie zna ówczesnych przepisów."
        for modul, miesiac in ostatnie.items()
    )


def _uwagi_niesprawdzone(niesprawdzone: tuple[NieSprawdzono, ...]) -> tuple[str, ...]:
    if not niesprawdzone:
        return ()
    return (
        "Lista może być niepełna.",
        *(
            f"{_nazwa_dzialu(brak.modul)}, {_okres_tekst(brak.okres)}: {brak.powod.komunikat} {brak.powod.co_dalej}"
            for brak in niesprawdzone
        ),
    )


def _zalatwienia(k: Kontekst, okres: Okres) -> dict[tuple[str, date], tuple[int, date | None]]:
    return {
        (wpis.kod, wpis.od): (wpis.id, wpis.data_oswiadczenia)
        for wpis in rdzen_usluga_zapisy.oswiadczenia(k, RODZAJ_ZALATWIONY, okres)
    }


def _oznaczenie(k: Kontekst, zobowiazanie: Zobowiazanie) -> int | None:
    dzien = zobowiazanie.termin.dzien_ustawowy
    wpis = _zalatwienia(k, Okres(dzien, dzien)).get((_kod(zobowiazanie), dzien))
    return None if wpis is None else wpis[0]


def _wiersze(
    k: Kontekst,
    p: PokazTerminy,
    obowiazki: list[Zobowiazanie],
    zalatwienia: dict[tuple[str, date], tuple[int, date | None]],
) -> tuple[TerminNaLiscie, ...]:
    dzis = k.zegar.dzis()
    wybrane: list[tuple[Zobowiazanie, StanTerminu, date | None, int | None]] = []
    for zobowiazanie in obowiazki:
        dzien = zobowiazanie.termin.dzien
        wpis = zalatwienia.get((_kod(zobowiazanie), zobowiazanie.termin.dzien_ustawowy))
        stan = _stan(dzien, zobowiazanie.zalatwiono is not None or wpis is not None, dzis)
        w_okresie = p.okres.od <= dzien <= p.okres.do
        # Zaległość ma wiersz tylko, dopóki nie została wykonana.
        zaleglosc = p.zalegle and dzien < p.okres.od and stan is StanTerminu.PO_TERMINIE
        if not (w_okresie or zaleglosc):
            continue
        wykonano = zobowiazanie.zalatwiono
        if wykonano is None and wpis is not None:
            wykonano = wpis[1]
        wybrane.append((zobowiazanie, stan, wykonano, None if wpis is None else wpis[0]))
    wybrane.sort(key=lambda w: (w[0].termin.dzien, w[0].klucz, w[0].encja, w[0].encja_id, w[0].nazwa))
    liczniki = Counter(_wskazanie(zobowiazanie) for zobowiazanie, _, _, _ in wybrane)
    return tuple(
        TerminNaLiscie(
            id=numer,
            nazwa=zobowiazanie.nazwa,
            dzien=zobowiazanie.termin.dzien,
            kwota=_kwota(zobowiazanie),
            opis_kwoty=_opis_kwoty(zobowiazanie),
            stan=stan,
            wykonano=wykonano,
            wskazanie=_wskazanie(zobowiazanie),
            powtorzone=liczniki[_wskazanie(zobowiazanie)] > 1,
            oswiadczenie_id=osw_id,
            powod_braku_kwoty=zobowiazanie.powod_braku_kwoty,
            zobowiazanie=zobowiazanie,
        )
        for numer, (zobowiazanie, stan, wykonano, osw_id) in enumerate(wybrane, start=1)
    )


def _znajdz(k: Kontekst, wskazanie: str) -> tuple[Zobowiazanie, ...]:
    klucz, dzien = _rozbij_wskazanie(wskazanie)
    modul = klucz.split(".", 1)[0]
    miesiac = _miesiac_dnia(dzien)
    okresy = (
        _miesiac_dnia(miesiac.od - timedelta(days=1)),
        miesiac,
        _miesiac_dnia(miesiac.do + timedelta(days=1)),
    )
    znalezione: list[Zobowiazanie] = []
    pierwsza: Odmowa | None = None
    for zrodlo in k.zrodla_zobowiazan:
        if zrodlo.modul != modul:
            continue
        for okres in okresy:
            try:
                obowiazki = _zobowiazania_zrodla(k, zrodlo, okres)
            except Odmowa as blad:
                if pierwsza is None:
                    pierwsza = blad
                continue
            znalezione.extend(zobowiazanie for zobowiazanie in obowiazki if _wskazanie(zobowiazanie) == wskazanie)
    if znalezione:
        return tuple(znalezione)
    # Odmowa modułu wygrywa z „nie ma terminu”, bo brak wpisu mógł wziąć się z odmowy.
    if pierwsza is not None:
        raise pierwsza
    raise _nieznany()


def _jeden(k: Kontekst, wskazanie: str) -> Zobowiazanie:
    obowiazki = _znajdz(k, wskazanie)
    if len(obowiazki) > 1:
        raise Odmowa(
            kod="ordynacja.termin_niejednoznaczny",
            komunikat="Program nie odróżnia dwóch takich terminów.",
            co_dalej="Zapisz wpłatę albo złożenie przy właściwym rozliczeniu.",
            pole="wskazanie",
        )
    return obowiazki[0]


def _rozbij_wskazanie(wskazanie: str) -> tuple[str, date]:
    czesci = wskazanie.split("|")
    if len(czesci) != 4:
        raise _nieznany()
    try:
        dzien = date.fromisoformat(czesci[3])
    except ValueError:
        raise _nieznany() from None
    return czesci[0], dzien


def _nieznany() -> Odmowa:
    return Odmowa(
        kod="ordynacja.termin_nieznany",
        komunikat="Nie ma już takiego terminu.",
        co_dalej="Odśwież listę terminów.",
        pole="wskazanie",
    )


def _zamkniety() -> Odmowa:
    return Odmowa(
        kod="ordynacja.termin_zamkniety_zapisem",
        komunikat="Ten termin zamknęła zapisana wpłata albo złożenie.",
        co_dalej="Cofnij tę wpłatę albo to złożenie.",
        pole="wskazanie",
    )


def _kod(zobowiazanie: Zobowiazanie) -> str:
    # Znak | rozdziela części wskazania, więc w polu byłby błąd programu, a nie zły wpis użytkownika.
    for czesc in (zobowiazanie.klucz, zobowiazanie.encja, zobowiazanie.encja_id):
        if "|" in czesc:
            raise ValueError(f"Pole obowiązku {zobowiazanie.klucz} ma znak |, a to błąd programu.")
    return f"{zobowiazanie.klucz}|{zobowiazanie.encja}|{zobowiazanie.encja_id}"


def _wskazanie(zobowiazanie: Zobowiazanie) -> str:
    return f"{_kod(zobowiazanie)}|{zobowiazanie.termin.dzien_ustawowy.isoformat()}"


def _stan(dzien: date, zrobione: bool, dzis: date) -> StanTerminu:
    if zrobione:
        return StanTerminu.ZROBIONE
    if dzien < dzis:
        return StanTerminu.PO_TERMINIE
    if (dzien - dzis).days <= DNI_PILNE:
        return StanTerminu.PILNE
    return StanTerminu.CZEKA


def _kwota(zobowiazanie: Zobowiazanie) -> Decimal | None:
    return zobowiazanie.kwota if zobowiazanie.zostalo is None else zobowiazanie.zostalo


def _opis_kwoty(zobowiazanie: Zobowiazanie) -> str:
    if zobowiazanie.kwota is None:
        return "kwota nieznana" if zobowiazanie.powod_braku_kwoty is not None else "bez zapłaty"
    if zobowiazanie.zostalo is None:
        return "wpłat nie sprawdzono"
    if zobowiazanie.zostalo == 0:
        return "zapłacone"
    return "do zapłaty"


def _nazwa_dzialu(modul: str) -> str:
    for klucz, nazwa in NAZWY_DZIALOW:
        if klucz == modul:
            return nazwa
    raise ValueError(f"Moduł {modul} nie ma nazwy działu na liście terminów.")


def _miesiac_dnia(dzien: date) -> Okres:
    return Okres.miesiac(dzien.year, dzien.month)


def _miesiac_tekst(dzien: date) -> str:
    return f"{_MIESIACE_DOPELNIACZ[dzien.month - 1]} {dzien.year}"


def _okres_tekst(okres: Okres) -> str:
    return f"{okres.od:%d.%m.%Y} do {okres.do:%d.%m.%Y}"
