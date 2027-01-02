"""Reguły sprzedaży wysyłkowej do UE: miejsce dostawy WSTO (art. 22a) i dostępność IOSS (art. 138a i 138b).

Progi 42 000 zł i 150 euro są w `przepisy/dane/vat.toml`. Tutaj są tylko porównania i wybór wiersza tabeli.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.vat.dane_procedury import DaneIoss, DaneWsto
from eliczydlo.moduly.vat.podstawy import OD, VAT_22A_1, VAT_22A_1_PKT_2, VAT_22A_1_PKT_3, VAT_22A_3A, VAT_22A_5
from eliczydlo.moduly.vat.podstawy import VAT_138A_PKT_2, VAT_138B_1, VAT_138B_1A
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("vat.ioss_zwolniony",)

KLUCZ_MIEJSCA_WSTO = "vat.miejsce_wsto"
KLUCZ_IOSS = "vat.ioss_dostepna"
KLUCZ_PROGU_WSTO = "vat.wsto_prog"
KLUCZ_PRZESYLKI_IOSS = "vat.ioss_przesylka"
KLUCZ_LAT_WYBORU = "vat.wsto_wybor_lata"
KLUCZ_ZAWIADOMIENIA_WSTO = "vat.wsto_zawiadomienie"

POLSKA = "POLSKA"
PANSTWO_KONSUMPCJI = "PANSTWO_KONSUMPCJI"

# Ostatni dzień brzmienia z 2026 r. i pierwszy dzień brzmienia z 2027 r. (DU/2026/1263, DU/2026/1509).
KONIEC_2026 = date(2026, 12, 31)
OD_2027 = date(2027, 1, 1)


def _warunek(r: Rachunek, klucz: str, nazwa: str, spelniony: bool, przepis: Podstawa) -> bool:
    # Każdy warunek idzie do śladu, także gdy nie jest spełniony, żeby wynik dało się wyjaśnić.
    opis = "Warunek jest spełniony." if spelniony else "Warunek nie jest spełniony."
    r.ustal(klucz, nazwa, spelniony, opis, (przepis,))
    return spelniony


def _prog_wsto(r: Rachunek, d: DaneWsto) -> bool:
    # Przekroczenie w poprzednim roku wyłącza wyjątek w każdej dostawie tego roku (art. 22a ust. 1 pkt 3).
    # Przekroczenie w bieżącym roku działa od dostawy, która je spowodowała (ust. 2), bo sumuje się do tej dostawy.
    prog = r.przepis(KLUCZ_PROGU_WSTO)
    poprzedni = r.dana("wsto.poprzedni_rok", "Sprzedaż w poprzednim roku", d.poprzedni_rok, Jednostka.ZL)
    przed = r.dana("wsto.biezacy_przed", "Sprzedaż w tym roku przed dostawą", d.biezacy_przed, Jednostka.ZL)
    ta = r.dana("wsto.ta_dostawa", "Ta dostawa", d.ta_dostawa, Jednostka.ZL)
    razem = r.suma("wsto.biezacy_z_dostawa", "Sprzedaż w tym roku razem z tą dostawą", przed, ta, jednostka=Jednostka.ZL)
    w_poprzednim = r.porownaj(
        "wsto.prog_poprzedni", "Sprzedaż w poprzednim roku nie przekracza progu", poprzedni, Relacja.NIE_WIEKSZE, prog,
        (VAT_22A_1_PKT_3,),
    )
    w_biezacym = r.porownaj(
        "wsto.prog_biezacy", "Sprzedaż w tym roku razem z dostawą nie przekracza progu", razem, Relacja.NIE_WIEKSZE,
        prog, (VAT_22A_1_PKT_3,),
    )
    return w_poprzednim and w_biezacym


def _miejsce(r: Rachunek, d: DaneWsto, wyjatek: bool, oss_jak_wybor: bool) -> Obliczenie:
    # Wybór działa, gdy jest złożony przed dniem dostawy. Od 2027 r. czynna procedura OSS też go zastępuje (ust. 3a).
    wybor_zlozony = d.wybor_konsumpcji is not None and d.wybor_konsumpcji <= r.dzien
    if d.wybor_konsumpcji is not None:
        r.termin(KLUCZ_ZAWIADOMIENIA_WSTO, d.wybor_konsumpcji)
    oss_wybor = _warunek(r, "wsto.oss_wybor", "Procedura OSS uznaje wybór", oss_jak_wybor and d.oss, VAT_22A_3A)
    wybor = wybor_zlozony or oss_wybor
    if wybor:
        r.przesun("vat.wsto_wybor_wiaze_do", "Wybór wiąże do", r.dzien, r.przepis(KLUCZ_LAT_WYBORU), (VAT_22A_5,))
    miejsce = POLSKA if wyjatek and not wybor else PANSTWO_KONSUMPCJI
    r.ustal("miejsce", "Miejsce dostawy", miejsce, "Miejsce dostawy według art. 22a.", (VAT_22A_1,))
    return r.wynik()


def miejsce_do_2026(r: Rachunek, d: DaneWsto) -> Obliczenie:
    siedziba = _warunek(r, "wsto.siedziba_tylko_pl", "Siedziba tylko w Polsce", d.siedziba_tylko_pl, VAT_22A_1)
    wysylka = _warunek(r, "wsto.wysylka", "Wysyłka do innego państwa UE", d.wysylka_z_pl, VAT_22A_1_PKT_2)
    prog = _prog_wsto(r, d)
    return _miejsce(r, d, wyjatek=siedziba and wysylka and prog, oss_jak_wybor=False)


def miejsce_od_2027(r: Rachunek, d: DaneWsto) -> Obliczenie:
    brak_stalego = _warunek(
        r, "wsto.brak_stalego_miejsca", "Brak stałego miejsca prowadzenia działalności w UE", not d.stale_miejsce_ue,
        VAT_22A_1,
    )
    wysylka = _warunek(r, "wsto.wysylka", "Wysyłka do innego państwa UE", d.wysylka_z_pl, VAT_22A_1_PKT_2)
    prog = _prog_wsto(r, d)
    return _miejsce(r, d, wyjatek=brak_stalego and wysylka and prog, oss_jak_wybor=True)


def ioss_regula(r: Rachunek, d: DaneIoss) -> Obliczenie:
    # DaneIoss nie rozróżnia wyrobów akcyzowych, które art. 138a pkt 2 wyklucza; ta sprawa zostaje po stronie użytkownika.
    z_trzeciego = _warunek(r, "ioss.z_panstwa_trzeciego", "Towar z państwa trzeciego", d.z_panstwa_trzeciego, VAT_138A_PKT_2)
    wartosc = r.dana("ioss.wartosc_przesylki", "Wartość przesyłki w euro", d.wartosc_przesylki, Jednostka.EUR)
    limit = r.przepis(KLUCZ_PRZESYLKI_IOSS)
    do_limitu = r.porownaj(
        "ioss.przesylka_do_limitu", "Przesyłka nie przekracza limitu", wartosc, Relacja.NIE_WIEKSZE, limit,
        (VAT_138A_PKT_2,),
    )
    r.ustal(
        "ioss", "Sprzedaż może iść procedurą IOSS", z_trzeciego and do_limitu,
        "Wymaga towaru z państwa trzeciego i przesyłki do limitu.", (VAT_138B_1,),
    )
    return r.wynik()


WYBOR_MIEJSCA_WSTO: Wybor[DaneWsto] = Wybor(
    klucz=KLUCZ_MIEJSCA_WSTO,
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(), regula=miejsce_do_2026, okno=Okno(OD, KONIEC_2026)),
        Wiersz(gdy=Gdy(), regula=miejsce_od_2027, okno=Okno(OD_2027, None)),
    ),
)

WYBOR_IOSS_DOSTEPNA: Wybor[DaneIoss] = Wybor(
    klucz=KLUCZ_IOSS,
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(), regula=ioss_regula, okno=Okno(OD, KONIEC_2026)),
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=ioss_regula, okno=Okno(OD_2027, None)),
        Brak(
            gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
            stan=Stan.NIE_DOTYCZY,
            kod="vat.ioss_zwolniony",
            komunikat="Od 2027 r. firma zwolniona z VAT nie korzysta z IOSS.",
            co_dalej="Zakończ IOSS i sprzedawaj bez tej procedury.",
            okno=Okno(OD_2027, None),
            przepisy=(VAT_138B_1A,),
        ),
    ),
)

WYBORY: tuple[Wybor[DaneWsto] | Wybor[DaneIoss], ...] = (WYBOR_MIEJSCA_WSTO, WYBOR_IOSS_DOSTEPNA)
