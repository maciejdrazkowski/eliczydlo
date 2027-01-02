"""Stawka przychodu ryczałtu: wybór reguły, stawka punktu art. 12 ust. 1, limit punktu 4 i stawka najmu prywatnego.

Najem prywatny liczy się tymi samymi krokami co działalność.
Różni go tylko odmowa przychodu z działalności przy skali i liniowym.
"""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_stawki import DaneStawki
from eliczydlo.moduly.ryczalt.podstawy import SPOLKA_ZOO, U_12_1_1B, U_12_1_4, U_WSPOLNIKA
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Najstarszy tekst ryczałtu, który program zna, obowiązuje od 11.04.2024 r.
OD = date(2024, 4, 11)

# Punkty, których dotyczy klasyfikacja PKWiU 2015. Punkt 1 i 1b są poza nią.
_PUNKTY_PKWIU = (Punkt.P2, Punkt.P2A, Punkt.P2B, Punkt.P3, Punkt.P4, Punkt.P5, Punkt.P7)


def stawka_przychodu(r: Rachunek, d: DaneStawki) -> Obliczenie:
    return _stawka(r, d)


def stawka_najmu(r: Rachunek, d: DaneStawki) -> Obliczenie:
    # Przy skali i liniowym ryczałt obejmuje tylko najem prywatny, a przychód z działalności idzie do księgi firmy.
    if d.zrodlo is ZrodloPrzychodu.DZIALALNOSC:
        raise Odmowa(
            kod="ryczalt.tylko_najem",
            komunikat="Przy skali i podatku liniowym ryczałtem rozlicza się tylko najem prywatny.",
            co_dalej="Przychód z działalności zapisz w księdze firmy.",
            pole="zrodlo",
        )
    return _stawka(r, d)


def _stawka(r: Rachunek, d: DaneStawki) -> Obliczenie:
    przychod = r.dana("przychod", "Przychód", d.przychod, Jednostka.ZL)
    zero = r.zero("zero", "Zero", "Próg dodatniego przychodu", ())
    # Zerowy przychód nie ma czego opodatkować, a zwrot zapisuje się jako zmniejszenie.
    if not r.porownaj("dodatni", "Przychód jest dodatni", przychod, Relacja.WIEKSZE, zero):
        raise Odmowa(
            kod="ryczalt.kwota_niedodatnia",
            komunikat="Kwota musi być większa od zera.",
            co_dalej="Popraw kwotę. Zwrot lub rabat zapisz jako zmniejszenie przychodu.",
            pole="przychod",
        )
    najem = d.zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY
    if najem and d.punkt not in (Punkt.P4, Punkt.P1B):
        raise Odmowa(
            kod="ryczalt.najem_zly_punkt",
            komunikat="Najem prywatny rozlicza się tylko w punkcie 4 albo 1b.",
            co_dalej="Zmień punkt albo źródło przychodu.",
            pole="punkt",
        )
    # Limit małżonków to limit najmu prywatnego, więc przy działalności oświadczenie nie ma skutku.
    if not najem and d.limit_malzonkow:
        raise Odmowa(
            kod="ryczalt.limit_malzonkow_nie_dotyczy",
            komunikat="Limit 200 000 zł dotyczy tylko najmu prywatnego małżonków.",
            co_dalej="Odznacz oświadczenie małżonków.",
            pole="limit_malzonkow",
        )
    if d.zrodlo is ZrodloPrzychodu.DZIALALNOSC and d.punkt in _PUNKTY_PKWIU:
        if not r.obowiazuje("ryczalt.pkwiu_2015"):
            raise Odmowa(
                kod="ryczalt.pkwiu_wygasla",
                komunikat="Klasyfikacja PKWiU 2015 obowiązuje dla ryczałtu do 31.12.2028.",
                co_dalej="Zaktualizuj program albo sprawdź przepis o nowej klasyfikacji.",
                pole="punkt",
            )
    if d.punkt is not Punkt.P4:
        podstawowa = r.dana("przychod_podstawowy", "Przychód do limitu", d.przychod, Jednostka.ZL)
        nadwyzka = r.zero("przychod_nadwyzka", "Przychód ponad limit", "Poza punktem 4 nie ma limitu", ())
        stawka = r.przepis(_klucz_stawki(d.punkt), jako="stawka")
        return r.wynik(podstawowa, nadwyzka, stawka)
    return _stawka_punkt4(r, d, przychod)


def _stawka_punkt4(r: Rachunek, d: DaneStawki, przychod: Kwota) -> Obliczenie:
    # Od 2027 r. najem prywatny od podmiotu powiązanego należy do punktu 1 lit. b (17 %, bez limitu), a nie do punktu 4.
    # W punkcie 4 dawałby 8,5 % albo 15 % i zużyłby limit 100 000 zł, więc reguła odmawia i wskazuje punkt 1b.
    # Okres powiązania czyta się tu raz i przekazuje dalej, żeby drugi odczyt nie powtarzał tego samego klucza.
    powiazanie: bool | None = None
    if d.zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY and d.powiazany is True:
        powiazanie = r.obowiazuje("ryczalt.punkt4_powiazany")
        if powiazanie:
            raise Odmowa(
                kod="ryczalt.najem_powiazany_punkt_1b",
                komunikat="Najem prywatny od podmiotu powiązanego od 2027 r. rozlicza się w punkcie 1b, a nie w punkcie 4.",
                co_dalej="Zmień punkt na 1b (17 %, bez limitu 100 000 zł).",
                pole="punkt",
                przepisy=(U_12_1_1B,),
            )
    if d.wczesniej_punkt4 is None:
        raise Odmowa(
            kod="ryczalt.brak_sumy_punktu4",
            komunikat="Brakuje sumy wcześniejszych przychodów z punktu 4 w tym roku.",
            co_dalej="Podaj sumę, także gdy wynosi zero.",
            pole="wczesniej_punkt4",
        )
    wczesniej = r.dana("wczesniej", "Wcześniejszy przychód z punktu 4", d.wczesniej_punkt4, Jednostka.ZL)
    limit = r.przepis(
        "ryczalt.punkt4_limit_malzonkow" if d.limit_malzonkow else "ryczalt.punkt4_limit", jako="limit"
    )
    if r.porownaj(
        "limit_wyczerpany", "Limit był już wykorzystany", wczesniej, Relacja.NIE_MNIEJSZE, limit, (U_12_1_4,)
    ):
        podstawowa = r.zero("przychod_podstawowy", "Przychód do limitu", "Limit był już wykorzystany", (U_12_1_4,))
        nadwyzka = r.dana("przychod_nadwyzka", "Przychód ponad limit", d.przychod, Jednostka.ZL)
    else:
        narastajaco = r.suma("narastajaco", "Przychód od początku roku", wczesniej, przychod)
        if r.porownaj(
            "limit_przekroczony", "Ten przychód przekracza limit", narastajaco, Relacja.WIEKSZE, limit, (U_12_1_4,)
        ):
            podstawowa = r.roznica("przychod_podstawowy", "Przychód do limitu", limit, wczesniej)
            nadwyzka = r.roznica("przychod_nadwyzka", "Przychód ponad limit", narastajaco, limit)
        else:
            podstawowa = r.dana("przychod_podstawowy", "Przychód do limitu", d.przychod, Jednostka.ZL)
            nadwyzka = r.zero(
                "przychod_nadwyzka", "Przychód ponad limit", "Przychód mieści się w limicie", (U_12_1_4,)
            )
    kwoty: list[Kwota] = [podstawowa, nadwyzka]
    if podstawowa.wartosc > 0:
        kwoty.append(r.przepis("ryczalt.punkt4_stawka", jako="stawka"))
    if nadwyzka.wartosc > 0:
        kwoty.append(_stawka_nadwyzki(r, d, powiazanie))
    return r.wynik(*kwoty)


def _stawka_nadwyzki(r: Rachunek, d: DaneStawki, powiazanie: bool | None) -> Kwota:
    # Od 2027 r. nadwyżka od podmiotu powiązanego ma własną stawkę. Wcześniej wpis o powiązaniu nie zmienia wyniku.
    # Gdy okres już przeczytano przy najmie, wartość przychodzi z góry, a nie z drugiego odczytu.
    if powiazanie is None:
        powiazanie = r.obowiazuje("ryczalt.punkt4_powiazany")
    if powiazanie:
        if d.powiazany is None:
            raise Odmowa(
                kod="ryczalt.brak_powiazania",
                komunikat="Od 2027 r. stawka zależy od tego, czy płaci podmiot powiązany.",
                co_dalej="Odpowiedz, czy to podmiot powiązany.",
                pole="powiazany",
            )
        if d.powiazany:
            return r.przepis("ryczalt.punkt4_stawka_powiazany", jako="stawka_nadwyzki")
    return r.przepis("ryczalt.punkt4_stawka_nadwyzki", jako="stawka_nadwyzki")


def _klucz_stawki(punkt: Punkt) -> str:
    match punkt:
        case Punkt.P1:
            return "ryczalt.stawka_1"
        case Punkt.P1B:
            return "ryczalt.stawka_1b"
        case Punkt.P2:
            return "ryczalt.stawka_2"
        case Punkt.P2A:
            return "ryczalt.stawka_2a"
        case Punkt.P2B:
            return "ryczalt.stawka_2b"
        case Punkt.P3:
            return "ryczalt.stawka_3"
        case Punkt.P5:
            return "ryczalt.stawka_5"
        case Punkt.P6:
            return "ryczalt.stawka_6"
        case Punkt.P7:
            return "ryczalt.stawka_7"
        case Punkt.P8:
            return "ryczalt.stawka_8"
        case Punkt.ZBYCIE_PRAW:
            return "ryczalt.stawka_zbycia_praw"
        case Punkt.P4:
            # Punkt 4 ma limit i dwie stawki, więc wybiera je `_stawka_punkt4`, a nie jeden klucz.
            raise ValueError("Punkt 4 nie ma jednego klucza stawki.")
        case _:
            assert_never(punkt)


STAWKA_PRZYCHODU = Wybor(
    klucz="ryczalt.stawka_przychodu",
    od=OD,
    wiersze=(
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)),
            regula=stawka_przychodu,
            okno=Okno(OD, None),
        ),
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            regula=stawka_najmu,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            stan=Stan.NIE_DOTYCZY,
            kod=U_WSPOLNIKA.kod,
            komunikat=U_WSPOLNIKA.komunikat,
            co_dalej=U_WSPOLNIKA.co_dalej,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            stan=Stan.NIE_DOTYCZY,
            kod=SPOLKA_ZOO.kod,
            komunikat=SPOLKA_ZOO.komunikat,
            co_dalej=SPOLKA_ZOO.co_dalej,
            okno=Okno(OD, None),
        ),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)
