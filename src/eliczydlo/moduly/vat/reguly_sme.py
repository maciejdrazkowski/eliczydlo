"""Reguły procedury SME (art. 113b ustawy o VAT): limit obrotu w UE i informacja kwartalna.

Obroty w walucie innej niż euro przelicza się na euro kursem EBC z tego samego roku. Kwota w euro kursu nie potrzebuje.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.vat.dane_sme import DaneInformacji, DaneSme, KursEbc, Obrot, RodzajObrotu
from eliczydlo.moduly.vat.podstawy import OD, VAT_113A_1_PKT1, VAT_113B_1, VAT_113B_2, VAT_113B_14, VAT_113B_18
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("vat.brak_kursu_ebc_sme",)

KLUCZ_LIMITU = "vat.sme_limit_obrotu_ue"
KLUCZ_TERMINU_PO_PRZEKROCZENIU = "vat.sme_dni_informacji_po_przekroczeniu"
KLUCZ_TERMINU_KWARTALNEJ = "vat.sme_informacja_kwartalna"
_EUR = "EUR"
_PLN = "PLN"


def _jednostka(waluta: str) -> Jednostka:
    if waluta == _PLN:
        return Jednostka.ZL
    if waluta == _EUR:
        return Jednostka.EUR
    return Jednostka.WALUTA


def _jednostka_kursu(waluta: str) -> Jednostka:
    if waluta == _PLN:
        return Jednostka.ZL_ZA_EUR
    return Jednostka.WALUTA_ZA_EUR


def _kurs(d: DaneSme, rok: int, waluta: str) -> KursEbc:
    # Brak kursu zatrzymuje liczenie przed jakimkolwiek wynikiem, bo kwota w euro byłaby zgadywana.
    for kurs in d.kursy:
        if kurs.rok == rok and kurs.waluta == waluta:
            return kurs
    raise Odmowa(
        kod="vat.brak_kursu_ebc_sme",
        komunikat="Brakuje kursu euro z początku roku dla jednej z walut.",
        co_dalej="Wpisz kurs Europejskiego Banku Centralnego z pierwszego dnia roku, w którym go ogłoszono.",
        pole="kursy",
        przepisy=(VAT_113B_1,),
    )


def _waluty(obroty: tuple[Obrot, ...]) -> tuple[str, ...]:
    return tuple(sorted({obrot.waluta for obrot in obroty if obrot.waluta != _EUR}))


def _w_ue(obroty: tuple[Obrot, ...]) -> tuple[Obrot, ...]:
    # Sprzedaż poza UE nie wchodzi do obrotu, bo jej miejsce opodatkowania jest poza UE.
    return tuple(obrot for obrot in obroty if obrot.rodzaj is not RodzajObrotu.POZA_UE)


def sme_obrot(r: Rachunek, d: DaneSme) -> Obliczenie:
    rok = r.dzien.year
    poprzednie = _w_ue(d.poprzedni_rok)
    biezace = tuple(sorted(_w_ue(d.obroty), key=lambda obrot: (obrot.dzien, obrot.id)))
    # Kursy sprawdza się przed liczeniem, żeby brak kursu nie dał wyniku z częścią walut.
    for waluta in _waluty(poprzednie):
        _kurs(d, rok - 1, waluta)
    for waluta in _waluty(biezace):
        _kurs(d, rok, waluta)

    limit = r.przepis(KLUCZ_LIMITU, date(rok, 1, 1))
    eur_poprzednie: list[Kwota] = []
    for waluta in sorted({obrot.waluta for obrot in poprzednie}):
        suma = sum((obrot.wartosc for obrot in poprzednie if obrot.waluta == waluta), Decimal(0))
        kwota = r.dana(f"poprzedni.{waluta}", f"Obrót poprzedniego roku w walucie {waluta}", suma, _jednostka(waluta))
        if waluta == _EUR:
            eur_poprzednie.append(kwota)
            continue
        kurs = _kurs(d, rok - 1, waluta)
        kurs_kwota = r.dana(f"kurs.poprzedni.{waluta}", f"Kurs {waluta} z poprzedniego roku", kurs.kurs, _jednostka_kursu(waluta))
        eur_poprzednie.append(r.na_euro(f"poprzedni_eur.{waluta}", f"Obrót poprzedniego roku w euro ({waluta})", kwota, kurs_kwota))
    obrot_poprzedni = r.suma("obrot_poprzedni_eur", "Obrót w UE w poprzednim roku", *eur_poprzednie, jednostka=Jednostka.EUR)

    if r.porownaj("poprzedni_ponad_limit", "Obrót w UE w poprzednim roku przekracza limit", obrot_poprzedni, Relacja.WIEKSZE, limit, (VAT_113A_1_PKT1, VAT_113B_1)):
        # Przekroczenie w poprzednim roku odbiera zwolnienie także w tym roku, więc bieżącego roku nie liczy się.
        r.ustal("prawo", "Obrót mieści się w limicie", False, "Poprzedni rok przekroczył limit, więc zwolnienia nie ma.", (VAT_113B_1,))
        r.ustal("moze_stosowac", "Można stosować zwolnienie", False, "Bez prawa do zwolnienia nie można go stosować.", (VAT_113B_1,))
        return r.wynik(obrot_poprzedni)

    eur_biezace: list[Kwota] = []
    w_walucie: dict[str, list[Kwota]] = {}
    przekroczono = False
    for obrot in biezace:
        kwota = r.dana(f"kwota.{obrot.id}", f"Czynność {obrot.id} w walucie {obrot.waluta}", obrot.wartosc, _jednostka(obrot.waluta))
        if obrot.waluta == _EUR:
            eur_czynnosc = kwota
        else:
            kurs = _kurs(d, rok, obrot.waluta)
            kurs_kwota = r.dana(f"kurs.{obrot.id}", f"Kurs {obrot.waluta} z bieżącego roku", kurs.kurs, _jednostka_kursu(obrot.waluta))
            eur_czynnosc = r.na_euro(f"eur.{obrot.id}", f"Czynność {obrot.id} w euro", kwota, kurs_kwota)
        kwoty_waluty = w_walucie.setdefault(obrot.waluta, [])
        kwoty_waluty.append(kwota)
        r.suma(f"suma.{obrot.id}", f"Suma w walucie {obrot.waluta} po czynności", *kwoty_waluty, jednostka=_jednostka(obrot.waluta))
        eur_biezace.append(eur_czynnosc)
        suma_eur = r.suma(f"suma_eur.{obrot.id}", "Obrót w UE po czynności", *eur_biezace, jednostka=Jednostka.EUR)
        if r.porownaj(f"przekracza.{obrot.id}", "Obrót przekracza limit", suma_eur, Relacja.WIEKSZE, limit, (VAT_113A_1_PKT1, VAT_113B_1)):
            przekroczono = True
            break

    obrot_biezacy = r.suma("obrot_biezacy_eur", "Obrót w UE w bieżącym roku", *eur_biezace, jednostka=Jednostka.EUR)
    if przekroczono:
        # Dzień przekroczenia to dzień czynności, która wyczerpała limit; od niego biegnie termin informacji.
        przekraczajaca = biezace[len(eur_biezace) - 1]
        r.ustal("prawo", "Obrót mieści się w limicie", False, "Obrót przekroczył limit w tym dniu.", (VAT_113B_1,))
        r.ustal("dzien_przekroczenia", "Dzień przekroczenia limitu", przekraczajaca.dzien, "Dzień czynności, która przekroczyła limit.", (VAT_113B_1,))
        r.termin(KLUCZ_TERMINU_PO_PRZEKROCZENIU, przekraczajaca.dzien)
        prawo = False
    else:
        r.ustal("prawo", "Obrót mieści się w limicie", True, "Obrót w UE nie przekracza limitu.", (VAT_113B_1,))
        prawo = True

    numer = d.numer_ex is not None
    r.ustal("moze_stosowac", "Można stosować zwolnienie", prawo and numer, "Potrzebne jest prawo i numer EX.", (VAT_113B_2,))
    if prawo and not numer:
        if d.zarejestrowany:
            r.ustal(
                "nastepny_krok", "Co zrobić", "Złóż uprzednie powiadomienie w e-Urzędzie Skarbowym",
                "Numeru EX jeszcze nie ma.", (VAT_113B_2, VAT_113B_18),
            )
        else:
            r.ustal(
                "nastepny_krok", "Co zrobić", "Złóż VAT-R, a potem uprzednie powiadomienie",
                "Numeru EX jeszcze nie ma.", (VAT_113B_2,),
            )
    return r.wynik(obrot_poprzedni, obrot_biezacy)


def sme_informacja(r: Rachunek, d: DaneInformacji) -> Obliczenie:
    termin = r.termin(KLUCZ_TERMINU_KWARTALNEJ, d.koniec_kwartalu)
    ostatni = r.koniec_miesiaca("ostatni_dzien_miesiaca", "Ostatni dzień miesiąca terminu", termin.dzien, (VAT_113B_14,))
    # Termin przed ostatnim dniem miesiąca może być podany o dzień później, więc trzeba go wskazać.
    r.porownaj_dni("termin_sporny", "Termin bywa podawany dzień później", termin.dzien, Relacja.MNIEJSZE, ostatni, (VAT_113B_14,))
    return r.wynik()


WYBOR_SME_OBROT: Wybor[DaneSme] = Wybor(
    klucz="vat.sme_obrot",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=sme_obrot, okno=Okno(OD, None)),),
)

WYBOR_SME_INFORMACJA: Wybor[DaneInformacji] = Wybor(
    klucz="vat.sme_informacja",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=sme_informacja, okno=Okno(OD, None)),),
)

WYBORY: tuple[Wybor[DaneSme] | Wybor[DaneInformacji], ...] = (WYBOR_SME_OBROT, WYBOR_SME_INFORMACJA)
