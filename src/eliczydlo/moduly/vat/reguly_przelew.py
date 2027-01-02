"""Przelew na rachunek spoza wykazu VAT i dzień sprawdzenia wykazu (art. 117ba Ordynacji, art. 96b ust. 2 VAT)."""

from __future__ import annotations

from eliczydlo.moduly.vat.dane_przelew import DaneDniaWykazu, DaneRachunku, WynikWykazu
from eliczydlo.moduly.vat.podstawy import (
    OD_T,
    OP_117BA_1,
    OP_117BA_3_1,
    OP_117BA_3_2,
    OP_117BA_3_3,
    OP_117BA_3_4,
    OP_117BA_3_5,
    VAT_96B_2,
)
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "vat.wykaz_nieznany",
    "vat.wykaz_za_dawno",
)

_NAZWA_RYZYKA = "Możesz odpowiadać za VAT dostawcy"
_PODSTAWY_RYZYKA = (OP_117BA_1, OP_117BA_3_1, OP_117BA_3_2, OP_117BA_3_3, OP_117BA_3_4, OP_117BA_3_5)


def rachunek_spoza_wykazu(r: Rachunek, d: DaneRachunku) -> Obliczenie:
    ryzyko = _ryzyko(r, d)
    opis = (
        "Żadne wyłączenie nie zachodzi, więc odpowiada się za VAT dostawcy."
        if ryzyko
        else "Odpowiedzialności nie ma."
    )
    r.ustal("ryzyko", _NAZWA_RYZYKA, ryzyko, opis, _PODSTAWY_RYZYKA)
    return r.wynik()


def _ryzyko(r: Rachunek, d: DaneRachunku) -> bool:
    # Kolejność jak w opisie kroku: pierwsze wyłączenie kończy ocenę, a wykaz sprawdza się dopiero na końcu.
    if _wylaczenie(
        r, "dostawca_nieczynny", "Dostawca nie jest czynnym podatnikiem VAT", not d.dostawca_czynny, OP_117BA_1,
    ):
        return False
    # Art. 117ba § 3 pkt 1 wyłącza transakcje spoza art. 19 Prawa przedsiębiorców, czyli do 15 000 zł włącznie.
    prog = r.przepis("pit.platnosc_prog_rachunku")
    wartosc = r.dana("wartosc_transakcji", "Wartość transakcji brutto", d.wartosc_transakcji, Jednostka.ZL)
    if r.porownaj(
        "do_progu", "Transakcja nie przekracza progu", wartosc, Relacja.NIE_WIEKSZE, prog, (OP_117BA_3_1,),
    ):
        return False
    if _wylaczenie(
        r, "kontrahent_nieprzedsiebiorca", "Kontrahent nie jest przedsiębiorcą", not d.kontrahent_przedsiebiorca,
        OP_117BA_3_1,
    ):
        return False
    if _wylaczenie(r, "mpp", "Zapłata z mechanizmem podzielonej płatności", d.mpp, OP_117BA_3_4):
        return False
    if _wylaczenie(r, "nabywca_rozlicza", "Podatek rozlicza nabywca", d.rozlicza_nabywca, OP_117BA_3_5):
        return False
    if _wylaczenie(
        r, "rachunek_z_informacja", "Bank albo SKOK podał, że to rachunek z informacją", d.rachunek_banku_z_informacja,
        OP_117BA_3_3,
    ):
        return False
    if _wylaczenie(
        r, "w_wykazie", "Rachunek jest w wykazie na dzień zlecenia", d.wykaz is WynikWykazu.JEST, OP_117BA_1,
    ):
        return False
    if d.wykaz is WynikWykazu.NIE_SPRAWDZONO:
        raise Odmowa(
            kod="vat.wykaz_nieznany",
            komunikat="Nie udało się sprawdzić rachunku w wykazie podatników VAT.",
            co_dalej="Sprawdź go ponownie w dniu przelewu.",
            pole="wykaz",
            przepisy=(OP_117BA_1,),
        )
    # Tu zostaje tylko „nie ma w wykazie”: zawiadomienie ZAW-NR w terminie od pierwszej zapłaty wyłącza ryzyko.
    termin = r.termin("rdzen.termin_zawiadomienia_o_rachunku", d.pierwsza_zaplata, wersja_na=r.dzien, jako="termin")
    w_terminie = d.zawiadomienie is not None and r.porownaj_dni(
        "zawiadomienie_w_terminie", "Zawiadomienie w terminie", d.zawiadomienie, Relacja.NIE_WIEKSZE, termin.dzien,
        (OP_117BA_3_2,),
    )
    return not w_terminie


def _wylaczenie(r: Rachunek, klucz: str, nazwa: str, wylacza: bool, podstawa: Podstawa) -> bool:
    # Każdy warunek zostaje w śladzie, także ten, który wyłącza ryzyko, żeby było widać, co zadecydowało.
    opis = "Warunek wyłącza ryzyko." if wylacza else "Warunek nie wyłącza ryzyka."
    r.ustal(klucz, nazwa, wylacza, opis, (podstawa,))
    return wylacza


def wykaz_dzien(r: Rachunek, d: DaneDniaWykazu) -> Obliczenie:
    najwczesniej = r.termin("vat.wykaz_najwczesniej", d.zapytanie, wersja_na=r.dzien).dzien
    dozwolony = r.porownaj_dni(
        "dzien_od_najwczesniej", "Dzień nie wcześniejszy niż najwcześniejszy dzień wykazu", d.dzien,
        Relacja.NIE_MNIEJSZE, najwczesniej, (VAT_96B_2,),
    )
    opis = "Dzień mieści się w zakresie wykazu." if dozwolony else "Dzień jest wcześniejszy niż zakres wykazu."
    r.ustal("dozwolony", "Sprawdzenie wykazu na ten dzień jest dozwolone", dozwolony, opis, (VAT_96B_2,))
    if not dozwolony:
        raise Odmowa(
            kod="vat.wykaz_za_dawno",
            komunikat="Wykaz nie pokazuje tak dawnych dni.",
            co_dalej=f"Wybierz dzień od {najwczesniej.strftime('%d.%m.%Y')}.",
            pole="dzien",
            przepisy=(VAT_96B_2,),
        )
    return r.wynik()


WYBOR_PRZELEW: Wybor[DaneRachunku] = Wybor[DaneRachunku](
    klucz="vat.rachunek_spoza_wykazu",
    od=OD_T,
    wiersze=(Wiersz(gdy=Gdy(), regula=rachunek_spoza_wykazu, okno=Okno(OD_T, None)),),
)

WYBOR_WYKAZ_DZIEN: Wybor[DaneDniaWykazu] = Wybor[DaneDniaWykazu](
    klucz="vat.wykaz_dzien",
    od=OD_T,
    wiersze=(Wiersz(gdy=Gdy(), regula=wykaz_dzien, okno=Okno(OD_T, None)),),
)

WYBORY: tuple[Wybor[DaneRachunku] | Wybor[DaneDniaWykazu], ...] = (WYBOR_PRZELEW, WYBOR_WYKAZ_DZIEN)
