"""Reguła daniny solidarnościowej, art. 30h PIT: podstawa po odliczeniach, stawka 4 % i zaokrąglenie do pełnych złotych."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja.podstawy import OP_63_1
from eliczydlo.moduly.pit.dane_danina import DaneDaniny, DochodDaniny
from eliczydlo.moduly.pit.podstawy import PIT_30H_1, PIT_30H_2, PIT_30H_2A, PIT_30H_2_NOWY, PIT_30I_1, Z1585_4
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_spolka
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "pit.danina_pomniejszenie_ponad_dochod",
    "pit.danina_kwota_ujemna",
    "pit.danina_rok_nieobslugiwany",
)

# Program zna daninę od 1.04.2026 r. Najstarszy rok to 2026, bo termin jego zapłaty wypada 30.04.2027 r.
OD = date(2026, 4, 1)
# Wersja z 2027 r. stosuje się do daniny, której termin zapłaty upływa 2.05.2028 r. (art. 4 ust. 1 pkt 4 DU/2026/1585).
OD_2027 = date(2028, 5, 2)
OKNO_2026 = Okno(OD, date(2028, 5, 1))
OKNO_2027 = Okno(OD_2027, None)

KLUCZ_TERMINU = "pit.danina_termin"


def danina_do_2026(r: Rachunek, d: DaneDaniny) -> Obliczenie:
    # Do końca 2026 r. art. 30h ust. 2 nie wymienia strat ani art. 30ca, więc strata i IP Box nie pomniejszają podstawy.
    r.ustal(
        "strata_odejmowana",
        "Strata z lat ubiegłych pomniejsza dochód",
        False,
        "Do końca 2026 r. art. 30h ust. 2 nie wymienia strat z art. 9, więc strata nie zmniejsza podstawy.",
        (PIT_30H_2,),
    )
    r.ustal(
        "ip_box_w_podstawie",
        "Dochód z IP Box w podstawie daniny",
        False,
        "Do końca 2026 r. art. 30h ust. 2 nie wymienia art. 30ca ust. 3, więc dochód z IP Box poza wyliczeniem.",
        (PIT_30H_2,),
    )
    skala = _zrodlo(r, "skala", "Skala", d.skala, strata=False)
    liniowy = _zrodlo(r, "liniowy", "Liniowy", d.liniowy, strata=False)
    kapitaly, _straty = _kapitaly(r, d, (PIT_30H_2,))
    kapitaly_1a = r.dana("kapitaly_1a", "Kapitały z art. 30b ust. 1a", d.kapitaly_1a, Jednostka.ZL)
    suma = r.suma(
        "suma_dochodow",
        "Suma dochodów daniny",
        skala,
        liniowy,
        kapitaly,
        kapitaly_1a,
        _cfc(r, d, (PIT_30H_2,)),
        przepisy=(PIT_30H_2,),
    )
    return _wynik(r, d, suma)


def danina_od_2027(r: Rachunek, d: DaneDaniny) -> Obliczenie:
    # Od 2027 r. art. 30h ust. 2 wymienia straty i art. 30ca ust. 3, a ust. 2a wyklucza inne pomniejszenia.
    r.ustal(
        "strata_odejmowana",
        "Strata z lat ubiegłych pomniejsza dochód",
        True,
        "Od 2027 r. art. 30h ust. 2 wymienia straty z art. 9 przy dochodach skali, liniowego i kapitałów.",
        (PIT_30H_2_NOWY, Z1585_4),
    )
    r.ustal(
        "ip_box_w_podstawie",
        "Dochód z IP Box w podstawie daniny",
        True,
        "Od 2027 r. art. 30h ust. 2 pkt 4 wymienia art. 30ca ust. 3, więc cały dochód z IP Box wchodzi do podstawy.",
        (PIT_30H_2_NOWY, Z1585_4),
    )
    skala = _zrodlo(r, "skala", "Skala", d.skala, strata=True)
    liniowy = _zrodlo(r, "liniowy", "Liniowy", d.liniowy, strata=True)
    kapitaly, straty = _kapitaly(r, d, (PIT_30H_2_NOWY,))
    kapitaly_po_stracie = r.roznica(
        "kapitaly_po_stracie", "Kapitały po stracie z lat", kapitaly, straty, przepisy=(PIT_30H_2_NOWY,)
    )
    ip_box = r.dana("ip_box", "Dochód z IP Box", d.ip_box, Jednostka.ZL)
    kapitaly_1a = r.dana("kapitaly_1a", "Kapitały z art. 30b ust. 1a", d.kapitaly_1a, Jednostka.ZL)
    suma = r.suma(
        "suma_dochodow",
        "Suma dochodów daniny",
        skala,
        liniowy,
        kapitaly_po_stracie,
        kapitaly_1a,
        ip_box,
        _cfc(r, d, (PIT_30H_2_NOWY,)),
        przepisy=(PIT_30H_2_NOWY, PIT_30H_2A),
    )
    return _wynik(r, d, suma)


def _zrodlo(r: Rachunek, klucz: str, nazwa: str, z: DochodDaniny, *, strata: bool) -> Kwota:
    # Odliczenia z dochodu źródła nie mogą być wyższe niż ten dochód, bo zeznanie nie ma czego pomniejszyć.
    dochod = r.dana(f"{klucz}.dochod", f"{nazwa}, dochód", z.dochod, Jednostka.ZL)
    odliczenia: list[Kwota] = []
    if strata:
        odliczenia.append(r.dana(f"{klucz}.straty", f"{nazwa}, strata z lat", z.straty, Jednostka.ZL))
    odliczenia.append(r.dana(f"{klucz}.spoleczne", f"{nazwa}, składki społeczne", z.spoleczne, Jednostka.ZL))
    odliczenia.append(r.dana(f"{klucz}.zdrowotna", f"{nazwa}, składka zdrowotna", z.zdrowotna, Jednostka.ZL))
    razem = r.suma(f"{klucz}.odliczenia", f"{nazwa}, odliczenia razem", *odliczenia)
    _sprawdz_pomniejszenie(
        r,
        f"{klucz}.odliczenia_ponad_dochod",
        razem,
        dochod,
        f"{klucz}.dochod",
        (PIT_30H_2,),
    )
    return r.roznica(f"{klucz}.po_odliczeniach", f"{nazwa}, dochód po odliczeniach", dochod, *odliczenia)


def _kapitaly(r: Rachunek, d: DaneDaniny, przepisy: tuple[Podstawa, ...]) -> tuple[Kwota, Kwota]:
    # Strata z lat od kapitałów nie może być wyższa niż dochód z kapitałów, także w 2026 r.,
    # gdy strata jeszcze nie pomniejsza podstawy.
    kapitaly = r.dana("kapitaly", "Kapitały po kosztach", d.kapitaly, Jednostka.ZL)
    straty = r.dana("kapitaly_straty", "Strata z lat od kapitałów", d.kapitaly_straty, Jednostka.ZL)
    _sprawdz_pomniejszenie(r, "kapitaly_straty_ponad_dochod", straty, kapitaly, "kapitaly_straty", przepisy)
    return kapitaly, straty


def _cfc(r: Rachunek, d: DaneDaniny, przepisy: tuple[Podstawa, ...]) -> Kwota:
    cfc = r.dana("cfc", "Dochód z CFC", d.cfc, Jednostka.ZL)
    pomniejszenie = r.dana("cfc_pomniejszenie", "Pomniejszenie z art. 30f ust. 5", d.cfc_pomniejszenie, Jednostka.ZL)
    _sprawdz_pomniejszenie(r, "cfc_pomniejszenie_ponad_dochod", pomniejszenie, cfc, "cfc_pomniejszenie", przepisy)
    return r.roznica("cfc_po_pomniejszeniu", "Dochód z CFC po pomniejszeniu", cfc, pomniejszenie, przepisy=przepisy)


def _sprawdz_pomniejszenie(
    r: Rachunek,
    klucz: str,
    pomniejszenie: Kwota,
    dochod: Kwota,
    pole: str,
    przepisy: tuple[Podstawa, ...],
) -> None:
    # Równa kwota przechodzi, a dopiero wyższa to odmowa, bo odlicza się tylko tyle, ile jest dochodu.
    if r.porownaj(
        klucz, "Odliczenia ponad dochód źródła", pomniejszenie, Relacja.WIEKSZE, dochod, przepisy=przepisy
    ):
        raise Odmowa(
            "pit.danina_pomniejszenie_ponad_dochod",
            "Odliczenia są wyższe niż dochód z tego źródła.",
            "Wpisz tylko kwoty odliczone w zeznaniu.",
            pole=pole,
            przepisy=przepisy,
        )


def _wynik(r: Rachunek, d: DaneDaniny, suma: Kwota) -> Obliczenie:
    prog = r.przepis("pit.danina_prog")
    zero = r.zero("zero_nadwyzki", "Zero", "Dochód nie przekracza progu, więc nadwyżki nie ma.", (PIT_30H_2,))
    nadwyzka_surowa = r.roznica("nadwyzka_surowa", "Suma dochodów minus próg", suma, prog, przepisy=(PIT_30H_2,))
    nadwyzka = r.wieksza("nadwyzka", "Nadwyżka ponad próg", nadwyzka_surowa, zero, przepisy=(PIT_30H_2,))
    podstawa = r.zaokraglij("podstawa", "Podstawa daniny", nadwyzka, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1, PIT_30I_1))
    stawka = r.przepis("pit.danina_stawka")
    surowa = r.iloczyn("danina_surowa", "Danina przed zaokrągleniem", podstawa, stawka, przepisy=(PIT_30H_1,))
    danina = r.zaokraglij("danina", "Danina solidarnościowa", surowa, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1, PIT_30I_1))
    r.termin(KLUCZ_TERMINU, date(d.rok, 12, 31), jako="termin")
    return r.wynik(podstawa, danina)


# Układ wierszy: każda forma liczy tym samym wzorem, a okno wybiera wersję po terminie zapłaty, nie po roku.
DANINA: Wybor[DaneDaniny] = Wybor[DaneDaniny](
    klucz="pit.danina",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), danina_do_2026, OKNO_2026),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), danina_od_2027, OKNO_2027),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)), danina_do_2026, OKNO_2026),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)), danina_od_2027, OKNO_2027),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)), danina_do_2026, OKNO_2026),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)), danina_od_2027, OKNO_2027),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneDaniny], ...] = (DANINA,)
