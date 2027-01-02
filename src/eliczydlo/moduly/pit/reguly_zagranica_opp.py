"""Reguły ulgi abolicyjnej (art. 27g PIT) i przekazania 1,5 % podatku na OPP (art. 45c PIT)."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane_zagranica_opp import DaneAbolicji, DaneOpp
from eliczydlo.moduly.pit.podstawy import (
    PIT_27G_1,
    PIT_27G_2,
    PIT_27G_3,
    PIT_27G_4,
    PIT_27G_5,
    PIT_45C_1,
    PIT_45C_3,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_spolka
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Stan prawny DU/2026/592, od którego obowiązują oba przepisy; wcześniejsze dni zostają bez reguły.
OD = date(2026, 4, 1)

KOD_BRAK_KRAJU = "pit.abolicja_brak_kraju"
KOD_OPP_BRAK_KRS = "pit.opp_brak_krs"
# Kod `pit.kwota_ujemna` jest już w regule wydatków, więc tu się go nie powtarza.
KODY_ODMOW: tuple[str, ...] = (KOD_BRAK_KRAJU, KOD_OPP_BRAK_KRS)


def ulga_skala(r: Rachunek, d: DaneAbolicji) -> Obliczenie:
    return _ulga(r, d, (PIT_27G_2,))


def ulga_liniowy(r: Rachunek, d: DaneAbolicji) -> Obliczenie:
    # Podatek liniowy liczy się według art. 30c, a art. 27g ust. 4 każe stosować ust. 1 do 3 odpowiednio.
    return _ulga(r, d, (PIT_27G_2, PIT_27G_4))


def _ulga(r: Rachunek, d: DaneAbolicji, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    if not d.zrodlo_objete:
        # Dochód ze źródła spoza art. 27g ust. 1 nie daje odliczenia.
        zero_zrodla = r.zero("odliczenie", "Ulga abolicyjna", "Dochód ze źródła nieobjętego ulgą.", (PIT_27G_1,))
        return r.wynik(zero_zrodla)
    if d.kraj_wylaczony is None:
        # Bez odpowiedzi o kraju nie wolno przyjąć ani zera, ani odliczenia.
        raise Odmowa(
            KOD_BRAK_KRAJU,
            "Nie wiadomo, czy kraj jest na liście wyłączonych.",
            "Sprawdź rozporządzenie z art. 23v ust. 2.",
            pole="kraj_wylaczony",
            przepisy=(PIT_27G_3,),
        )
    if d.kraj_wylaczony:
        return r.wynik(r.zero("odliczenie", "Ulga abolicyjna", "Kraj jest na liście wyłączonych.", (PIT_27G_3,)))
    podatek = r.dana("podatek_proporcjonalny", "Podatek proporcjonalny", d.podatek_proporcjonalny, Jednostka.ZL)
    wylaczenie = r.dana("podatek_z_wylaczeniem", "Podatek z wyłączeniem", d.podatek_z_wylaczeniem, Jednostka.ZL)
    roznica = r.roznica("roznica_podatkow", "Różnica podatków", podatek, wylaczenie, przepisy=przepisy)
    zero = r.zero("zero", "Zero", "Różnica podatków nie jest dodatnia.", przepisy)
    dodatnia = r.wieksza("roznica_dodatnia", "Różnica nie mniej niż zero", roznica, zero, przepisy=przepisy)
    if d.praca_poza_ladem:
        # Etat, zlecenie od firmy i kontrakt menedżerski poza lądem nie mają limitu (art. 27g ust. 5), więc dodatnia różnica idzie w całości.
        # Działalność i prawa autorskie limit mają, więc przy takich dochodach pytanie trzeba odpowiedzieć przecząco.
        r.ustal(
            "praca_poza_ladem",
            "Etat, zlecenie albo kontrakt poza lądem państw",
            True,
            "Dla tych dochódów limit ulgi nie działa.",
            (PIT_27G_5,),
        )
        ograniczona = dodatnia
    else:
        limit = r.przepis("pit.ulga_abolicyjna_limit")
        ograniczona = r.mniejsza(
            "odliczenie_z_limitem", "Ulga nie więcej niż limit", dodatnia, limit, przepisy=przepisy
        )
    # Art. 27g ust. 2 nie każe zaokrąglać odliczenia, więc kwota zostaje dokładna.
    odliczenie = r.suma("odliczenie", "Ulga abolicyjna", ograniczona, przepisy=(PIT_27G_2,))
    return r.wynik(odliczenie)


def przekazanie_opp(r: Rachunek, d: DaneOpp) -> Obliczenie:
    if d.krs is None or not d.krs.strip():
        raise Odmowa(
            KOD_OPP_BRAK_KRS,
            "Brak numeru KRS organizacji.",
            "Podaj numer KRS.",
            pole="krs",
            przepisy=(PIT_45C_1,),
        )
    if d.wskazana_kwota is not None and d.wskazana_kwota < 0:
        raise Odmowa(
            "pit.kwota_ujemna",
            "Kwota nie może być ujemna.",
            "Wpisz kwotę bez minusa.",
            pole="wskazana_kwota",
        )
    if d.podatek_nalezny < 0:
        # 1,5 % liczy się od podatku, a z ujemnego podatku nie ma czego odliczyć na OPP.
        raise Odmowa(
            "pit.kwota_ujemna",
            "Podatek należny jest ujemny, więc 1,5 % nie ma od czego liczyć.",
            "Sprawdź podatek należny w zeznaniu.",
            pole="podatek_nalezny",
            przepisy=(PIT_45C_1,),
        )
    podatek = r.dana("podatek_nalezny", "Podatek należny", d.podatek_nalezny, Jednostka.ZL)
    stawka = r.przepis("pit.opp_stawka")
    surowa = r.iloczyn("najwyzsza_surowa", "1,5 % podatku przed zaokrągleniem", podatek, stawka, przepisy=(PIT_45C_1,))
    najwyzsza = r.zaokraglij(
        "najwyzsza", "Najwyższa kwota dla OPP", surowa, Zaokraglenie.DZIESIEC_GROSZY_W_DOL, (PIT_45C_1,)
    )
    if d.wskazana_kwota is None:
        return r.wynik(r.suma("kwota", "Kwota dla OPP", najwyzsza, przepisy=(PIT_45C_1,)))
    wskazana = r.dana("wskazana_kwota", "Kwota wskazana w zeznaniu", d.wskazana_kwota, Jednostka.ZL)
    nie_wiecej = r.mniejsza(
        "wskazana_z_limitem", "Kwota nie więcej niż 1,5 % podatku", wskazana, najwyzsza, przepisy=(PIT_45C_3,)
    )
    kwota = r.zaokraglij("kwota", "Kwota dla OPP", nie_wiecej, Zaokraglenie.DZIESIEC_GROSZY_W_DOL, (PIT_45C_1,))
    return r.wynik(kwota)


# Podział według podatnika: firma i wspólnik, każdy według swojej formy opodatkowania.
ULGA_ABOLICYJNA = Wybor[DaneAbolicji](
    klucz="pit.ulga_abolicyjna",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), ulga_skala, Okno(OD, None)),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)), ulga_liniowy, Okno(OD, None)),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)),
            stan=Stan.NIEOBSLUGIWANE,
            kod="pit.abolicja_ryczalt",
            komunikat="Program nie liczy tej ulgi przy ryczałcie.",
            co_dalej="Ustal ją z doradcą.",
            okno=Okno(OD, None),
        ),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

PRZEKAZANIE_OPP = Wybor[DaneOpp](
    klucz="pit.przekazanie_opp",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), przekazanie_opp, Okno(OD, None)),
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)), przekazanie_opp, Okno(OD, None)),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)),
            stan=Stan.NIE_DOTYCZY,
            kod="pit.opp_ryczalt",
            komunikat="Kwotę dla OPP przy ryczałcie liczy PIT-28.",
            co_dalej="Wpisz ją w PIT-28.",
            okno=Okno(OD, None),
        ),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneAbolicji] | Wybor[DaneOpp], ...] = (ULGA_ABOLICYJNA, PRZEKAZANIE_OPP)
