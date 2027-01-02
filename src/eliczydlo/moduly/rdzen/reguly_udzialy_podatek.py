"""Reguły aportu i udziałów po przekształceniu: dochód z wniesienia wkładu, wyrównanie zawyżonego wkładu i zbycie udziałów."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen.dane_udzialy_podatek import DaneAportu, DaneWyrownania, DaneZbycia, PrzedmiotAportu
from eliczydlo.moduly.rdzen.podstawy import (
    KSH_175_1,
    PIT_17_1_9,
    PIT_21_1_109,
    PIT_22_1E_1,
    PIT_22_1E_3,
    PIT_22_1E_6,
    PIT_22_1L,
    PIT_24_19,
    PIT_24_20,
    PIT_24_23,
    PIT_30B_2_5,
    PIT_30B_2_6,
    PIT_30B_6,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu: PIT od 1.04.2026 (DU/1991/350 t.j. 2026 poz. 592), KSH od 5.12.2023 (DU/2000/1037 t.j. 2024 poz. 18).
OD_APORT = date(2026, 4, 1)
OD_WYROWNANIE = date(2023, 12, 5)

_TYLKO_ZOO = Gdy(forma=(Forma.SPOLKA_ZOO,))
_OSOBY = Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA))

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.aport_nieobslugiwany",
    "rdzen.aport_odpisy_za_duze",
    "rdzen.aport_brak_uzasadnienia",
    "rdzen.aport_tylko_spolka",
    "rdzen.aport_odpisy_przy_innym",
    "rdzen.zbycie_za_duzo",
)


def aport_dochod(r: Rachunek, d: DaneAportu) -> Obliczenie:
    przychod = _przychod(r, d)
    koszt = _koszt(r, d, przychod)
    if _zwolnienie(r, d):
        # Zwolniony wkład nie daje dochodu, więc zeznanie nie jest potrzebne.
        dochod = r.zero("dochod", "Dochód z wkładu", "zwolnienie z art. 21 ust. 1 pkt 109", (PIT_21_1_109,), (przychod, koszt))
        zeznanie = "brak"
        opis = "Zwolniony z PIT wkład nie wchodzi do zeznania."
    else:
        dochod = r.roznica("dochod", "Dochód z wkładu", przychod, koszt, przepisy=(PIT_30B_2_5,))
        zeznanie = "PIT-38"
        opis = "Dochód z wkładu wykazuje się w PIT-38."
    r.ustal("zeznanie", "Zeznanie, w którym wykazuje się dochód", zeznanie, opis, (PIT_30B_6,))
    return r.wynik(dochod)


def aport_wyrownanie(r: Rachunek, d: DaneWyrownania) -> Obliczenie:
    wklad = r.dana("wartosc_wkladu", "Wartość wkładu niepieniężnego", d.wartosc_wkladu, Jednostka.ZL)
    zbywcza = r.dana("wartosc_zbywcza", "Wartość zbywcza wkładu w dniu umowy", d.wartosc_zbywcza, Jednostka.ZL)
    zawyzony = r.porownaj(
        "zawyzony", "Wkład jest wyższy od wartości zbywczej", wklad, Relacja.WIEKSZE, zbywcza, (KSH_175_1,)
    )
    if zawyzony:
        brakuje = r.roznica("brakuje", "Brakująca wartość", wklad, zbywcza, przepisy=(KSH_175_1,))
    else:
        brakuje = r.zero("brakuje", "Brakująca wartość", "wkład nie jest zawyżony", (KSH_175_1,), (wklad, zbywcza))
    return r.wynik(brakuje)


def zbycie_po_przeksztalceniu(r: Rachunek, d: DaneZbycia) -> Obliczenie:
    przychod = r.dana("przychod", "Przychód ze zbycia udziałów", d.przychod, Jednostka.ZL)
    majatek = r.dana(
        "wartosc_podatkowa_majatku", "Wartość podatkowa majątku z wykazu", d.wartosc_podatkowa_majatku, Jednostka.ZL
    )
    objecie = r.dana(
        "wartosc_z_objecia", "Wartość składników z dnia objęcia udziałów", d.wartosc_z_objecia, Jednostka.ZL
    )
    zbywane = r.dana("udzialy_zbywane", "Liczba zbywanych udziałów", Decimal(d.udzialy_zbywane), Jednostka.SZTUKI)
    razem = r.dana("udzialy_razem", "Liczba udziałów objętych", Decimal(d.udzialy_razem), Jednostka.SZTUKI)
    if not r.porownaj(
        "udzialy_w_zakresie", "Zbywane udziały nie przekraczają liczby objętych", zbywane, Relacja.NIE_WIEKSZE, razem, (PIT_30B_2_6,)
    ):
        raise Odmowa(
            "rdzen.zbycie_za_duzo",
            "Sprzedano więcej udziałów, niż było.",
            "Popraw liczbę udziałów.",
            pole="udzialy_zbywane",
            przepisy=(PIT_30B_2_6,),
        )
    limit = r.mniejsza("limit", "Limit kosztu, mniejsza z wartości podatkowej i z dnia objęcia", majatek, objecie, przepisy=(PIT_22_1L,))
    # Koszt dzieli się według liczby udziałów, bo przepis mówi tylko o całości. Wynik nie jest zaokrąglany.
    koszt = r.proporcja("koszt", "Koszt zbywanych udziałów", limit, zbywane, razem, przepisy=(PIT_22_1L,))
    dochod = r.roznica("dochod", "Dochód ze zbycia", przychod, koszt, przepisy=(PIT_30B_2_6,))
    r.ustal("zeznanie", "Zeznanie, w którym wykazuje się dochód", "PIT-38", "Dochód ze zbycia wykazuje się w PIT-38.", (PIT_30B_6,))
    return r.wynik(dochod)


def _nieobslugiwany() -> Odmowa:
    return Odmowa(
        "rdzen.aport_nieobslugiwany",
        "Wkładu z wierzytelności albo udziałów program nie liczy.",
        "Ustal koszt z doradcą.",
        pole="przedmiot",
        przepisy=(PIT_17_1_9,),
    )


def _przychod(r: Rachunek, d: DaneAportu) -> Kwota:
    rynkowa = r.dana("wartosc_rynkowa", "Wartość rynkowa na dzień przeniesienia", d.wartosc_rynkowa, Jednostka.ZL)
    # Bez wartości w umowie przychodem jest wartość rynkowa. Z umową liczy się wyższą z obu, art. 17 ust. 1 pkt 9.
    if d.wartosc_z_umowy is None:
        return r.suma("przychod", "Przychód z wkładu", rynkowa, przepisy=(PIT_17_1_9,))
    umowna = r.dana("wartosc_umowna", "Wartość wkładu z umowy", d.wartosc_z_umowy, Jednostka.ZL)
    return r.wieksza("przychod", "Przychód z wkładu", umowna, rynkowa, przepisy=(PIT_17_1_9,))


def _koszt(r: Rachunek, d: DaneAportu, przychod: Kwota) -> Kwota:
    podstawa = r.dana(
        "podstawa_kosztu", "Wartość początkowa, wydatki albo wartość z ksiąg", d.podstawa_kosztu, Jednostka.ZL
    )
    match d.przedmiot:
        case PrzedmiotAportu.SRODEK_TRWALY:
            odpisy = r.dana("odpisy", "Odpisy amortyzacyjne", d.odpisy, Jednostka.ZL)
            if not r.porownaj(
                "odpisy_w_podstawie", "Odpisy nie są większe od wartości początkowej", odpisy, Relacja.NIE_WIEKSZE, podstawa, (PIT_22_1E_1,)
            ):
                raise Odmowa(
                    "rdzen.aport_odpisy_za_duze",
                    "Odpisy są większe niż wartość początkowa.",
                    "Sprawdź obie kwoty.",
                    pole="odpisy",
                    przepisy=(PIT_22_1E_1,),
                )
            return r.roznica("koszt", "Koszt środka trwałego", podstawa, odpisy, przepisy=(PIT_22_1E_1,))
        case PrzedmiotAportu.INNY_SKLADNIK:
            # Pkt 3 nie zna odpisów, więc odpisy przy innym składniku to błąd w wejściu, a nie kwota do pominięcia.
            if d.odpisy > 0:
                raise Odmowa(
                    "rdzen.aport_odpisy_przy_innym",
                    "Odpisy są tylko przy środku trwałym albo wartości niematerialnej i prawnej.",
                    "Wpisz 0 albo wybierz środek trwały albo wartość niematerialną i prawną.",
                    pole="odpisy",
                    przepisy=(PIT_22_1E_1, PIT_22_1E_3),
                )
            return r.suma("koszt", "Koszt składnika majątku", podstawa, przepisy=(PIT_22_1E_3,))
        case PrzedmiotAportu.PRZEDSIEBIORSTWO:
            # Koszt przedsiębiorstwa nie przekracza przychodu, bo przepis mówi „niewyższej”.
            return r.mniejsza("koszt", "Koszt przedsiębiorstwa", podstawa, przychod, przepisy=(PIT_22_1E_6,))
        case PrzedmiotAportu.WIERZYTELNOSC_ALBO_UDZIALY:
            raise _nieobslugiwany()


def _zwolnienie(r: Rachunek, d: DaneAportu) -> bool:
    # Zwolnienie z art. 21 ust. 1 pkt 109 dotyczy tylko przedsiębiorstwa, więc przy innych przedmiotach odpowiedź o uzasadnienie nic nie zmienia.
    if d.przedmiot is not PrzedmiotAportu.PRZEDSIEBIORSTWO:
        zwolniony = False
        opis = "Zwolnienie z art. 21 ust. 1 pkt 109 dotyczy tylko przedsiębiorstwa."
    elif not (d.przejete_wartosci_z_ksiag and d.spolka_opodatkowana_w_ue):
        zwolniony = False
        opis = "Brak przejęcia wartości z ksiąg albo spółka nie jest opodatkowana w UE lub EOG."
    else:
        # Brak odpowiedzi o uzasadnienie to odmowa, a nie „nie”, bo od niej zależy zwolnienie.
        if d.uzasadnienie_ekonomiczne is None:
            raise Odmowa(
                "rdzen.aport_brak_uzasadnienia",
                "Nie wiadomo, czy wkład ma uzasadnienie gospodarcze.",
                "Zaznacz tak, gdy głównym celem nie jest niższy podatek.",
                pole="uzasadnienie_ekonomiczne",
                przepisy=(PIT_24_19, PIT_24_20),
            )
        zwolniony = d.uzasadnienie_ekonomiczne
        opis = (
            "Wkład ma uzasadnienie gospodarcze, zwolnienie przysługuje."
            if zwolniony
            else "Brak uzasadnienia gospodarczego domniemywa uniknięcie opodatkowania, zwolnienie nie przysługuje."
        )
    r.ustal(
        "zwolnienie",
        "Zwolnienie z art. 21 ust. 1 pkt 109",
        zwolniony,
        opis,
        (PIT_21_1_109, PIT_24_19, PIT_24_20, PIT_24_23),
    )
    return zwolniony


_TYLKO_SPOLKA_BRAK = Brak(
    gdy=_OSOBY,
    stan=Stan.NIE_DOTYCZY,
    kod="rdzen.aport_tylko_spolka",
    komunikat="Ten obowiązek dotyczy wkładu do spółki z o.o.",
    co_dalej="Nic nie trzeba robić.",
    okno=Okno(OD_WYROWNANIE, None),
    przepisy=(KSH_175_1,),
)

APORT_DOCHOD = Wybor(
    klucz="rdzen.aport_dochod",
    od=OD_APORT,
    wiersze=(Wiersz(gdy=Gdy(), regula=aport_dochod, okno=Okno(OD_APORT, None)),),
)

APORT_WYROWNANIE = Wybor(
    klucz="rdzen.aport_wyrownanie",
    od=OD_WYROWNANIE,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=aport_wyrownanie, okno=Okno(OD_WYROWNANIE, None)),
        _TYLKO_SPOLKA_BRAK,
    ),
)

ZBYCIE_PO_PRZEKSZTALCENIU = Wybor(
    klucz="rdzen.zbycie_po_przeksztalceniu",
    od=OD_APORT,
    wiersze=(Wiersz(gdy=Gdy(), regula=zbycie_po_przeksztalceniu, okno=Okno(OD_APORT, None)),),
)
