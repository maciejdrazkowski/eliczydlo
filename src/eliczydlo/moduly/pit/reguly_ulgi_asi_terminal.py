"""Reguły ulg na ASI i terminal płatniczy: odliczenie z art. 26hc i 26hd, doliczenie po zbyciu udziałów ASI."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_ulgi_firmy import (
    CelAsi,
    DaneAsi,
    DaneTerminal,
    DaneZbyciaAsi,
    NabycieAsi,
    RozliczenieVat,
    TytulTerminala,
)
from eliczydlo.moduly.pit.podstawy import (
    PIT_26HC_1,
    PIT_26HC_1_2_A,
    PIT_26HC_1_2_B,
    PIT_26HC_2_1,
    PIT_26HC_2_2,
    PIT_26HC_2_3,
    PIT_26HC_2_4,
    PIT_26HC_3,
    PIT_26HC_4,
    PIT_26HD_1,
    PIT_26HD_1_1,
    PIT_26HD_1_2,
    PIT_26HD_2,
    PIT_26HD_3,
    PIT_26HD_6,
    PIT_26HD_7,
    PIT_26HD_13,
    RYCZALT_11_3A,
)
from eliczydlo.moduly.pit.reguly_ulgi_wspolne import doliczenia_roku, rozlicz, zestaw_a, zestaw_b
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.okres import dzien_po
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

# Stan prawny z tekstu DU/2026/592 działa od 1.04.2026, tak jak w pozostałych ulgach firmy.
OD = date(2026, 4, 1)

# Ustawa nie mówi, w którym zeznaniu ryczałtowiec wykazuje doliczenie, więc to pytanie idzie do doradcy.
UWAGA_RYCZALT = "Ustawa nie mówi, w którym zeznaniu ryczałtowiec wykazuje tę kwotę. Zapytaj doradcę."


def ulga_asi(r: Rachunek, d: DaneAsi) -> Obliczenie:
    stawka = r.przepis("pit.asi_stawka")
    limit = r.przepis("pit.asi_limit")
    prog = r.przepis("pit.asi_udzial")
    dni = r.przepis("pit.asi_dni")
    objete: list[Kwota] = []
    for i, pozycja in enumerate(d.pozycje):
        wydatki = r.dana(f"wydatki.{i}", "Wydatki na udziały", pozycja.wydatki, Jednostka.ZL)
        warunki = _warunki(r, i, pozycja)
        spelnia_prog = _prog(r, i, pozycja, prog, dni)
        wchodzi = warunki and spelnia_prog
        r.ustal(
            f"wchodzi.{i}", "Pozycja wchodzi do ulgi", wchodzi,
            "Wchodzi, gdy spełnione są trzy warunki i próg udziałów.", (PIT_26HC_1,),
        )
        if wchodzi:
            objete.append(wydatki)
    suma = r.suma("wydatki_objete", "Wydatki objęte ulgą", *objete, przepisy=(PIT_26HC_1,))
    polowa = r.iloczyn("polowa", "Połowa wydatków objętych ulgą", suma, stawka, przepisy=(PIT_26HC_1,))
    kwota_surowa = r.mniejsza("kwota_surowa", "Kwota ulgi przed zaokrągleniem", polowa, limit, przepisy=(PIT_26HC_1,))
    kwota_roku = r.zaokraglij(
        "kwota_roku.0", "Kwota ulgi z roku", kwota_surowa, Zaokraglenie.GROSZ_OD_POLOWY, (PIT_26HC_1,)
    )
    dochod = r.dana("dochod_dostepny", "Dochód dostępny do odliczenia", d.dochod_dostepny, Jednostka.ZL)
    odliczenie = r.mniejsza("odliczenie", "Odliczenie w roku", kwota_roku, dochod, przepisy=(PIT_26HC_1,))
    zapis = r.suma("do_zapisu.0", "Kwota ulgi zapisana w zeznaniu", odliczenie, przepisy=(PIT_26HC_3,))
    return r.wynik(odliczenie, zapis)


def _warunki(r: Rachunek, i: int, pozycja: NabycieAsi) -> bool:
    # Ust. 2 pkt 1 do 3: środki europejskie wspólnika ASI, umowa inwestycyjna i brak powiązań w ciągu 2 lat.
    # Każdy warunek idzie do śladu, także gdy poprzedni już nie pozwala na odliczenie.
    r.ustal(
        f"srodki_europejskie.{i}", "Wspólnik ASI z środkami europejskimi", pozycja.srodki_europejskie,
        "Środki na inwestycje venture capital, ust. 2 pkt 1.", (PIT_26HC_2_1,),
    )
    r.ustal(
        f"umowa_inwestycyjna.{i}", "Umowa inwestycyjna z ASI", pozycja.umowa_inwestycyjna,
        "Umowa regulująca prawa i obowiązki, ust. 2 pkt 2.", (PIT_26HC_2_2,),
    )
    r.ustal(
        f"bez_powiazan.{i}", "Brak powiązań w ciągu 2 lat", pozycja.bez_powiazan_2_lata,
        "Brak powiązania w rozumieniu art. 23m ust. 1 pkt 4, ust. 2 pkt 3.", (PIT_26HC_2_3,),
    )
    return pozycja.srodki_europejskie and pozycja.umowa_inwestycyjna and pozycja.bez_powiazan_2_lata


def _prog(r: Rachunek, i: int, pozycja: NabycieAsi, prog: Kwota, dni: Kwota) -> bool:
    # Próg dotyczy tylko spółki kapitałowej. Alternatywna spółka inwestycyjna nie ma progu udziałów.
    if pozycja.cel is CelAsi.SPOLKA_ASI:
        return True
    if pozycja.udzial_asi is None:
        raise ValueError("Spółka kapitałowa bez udziału ASI; usługa odmawia wcześniej.")
    udzial = r.dana(f"udzial_asi.{i}", "Udział ASI w spółce", pozycja.udzial_asi, Jednostka.ULAMEK)
    if r.porownaj(
        f"prog_udzialu.{i}", "Udział ASI co najmniej 5 %", udzial, Relacja.NIE_MNIEJSZE, prog, (PIT_26HC_1_2_A,)
    ):
        spelnia = True
    else:
        spelnia = _prog_w_90_dniach(r, i, pozycja, dni)
    r.ustal(
        f"prog.{i}", "Próg 5 % udziałów osiągnięty", spelnia,
        "Udział na dzień nabycia albo osiągnięcie progu do 90 dni od nabycia.",
        (PIT_26HC_1_2_A, PIT_26HC_1_2_B),
    )
    return spelnia


def _prog_w_90_dniach(r: Rachunek, i: int, pozycja: NabycieAsi, dni: Kwota) -> bool:
    if pozycja.dzien_osiagniecia_progu is None:
        r.ustal(
            f"w_90_dni.{i}", "Próg nie został osiągnięty", False,
            "Dzień osiągnięcia progu nie był wpisany.", (PIT_26HC_1_2_B,),
        )
        return False
    koniec = r.przesun(f"koniec_90_dni.{i}", "Dzień 90 dni od nabycia", pozycja.dzien_nabycia, dni, (PIT_26HC_1_2_B,))
    return r.porownaj_dni(
        f"w_90_dni.{i}", "Próg osiągnięty do 90 dni od nabycia", pozycja.dzien_osiagniecia_progu,
        Relacja.NIE_WIEKSZE, koniec, (PIT_26HC_1_2_B,),
    )


ULGA_ASI = Wybor[DaneAsi](
    klucz="pit.ulga_asi",
    od=OD,
    wiersze=zestaw_a(OD, ulga_asi),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)


def doliczenie_asi(r: Rachunek, d: DaneZbyciaAsi) -> Obliczenie:
    miesiace = r.przepis("pit.asi_miesiace")
    doliczone: list[Kwota] = []
    for i, pozycja in enumerate(d.pozycje):
        koniec = r.przesun(
            f"koniec_24_miesiecy.{i}", "Koniec 24 miesięcy od nabycia", pozycja.dzien_nabycia, miesiace,
            (PIT_26HC_2_4,),
        )
        # Zbycie w dniu końca 24 miesięcy jeszcze nie spełnia warunku: to ostrożniejsze czytanie ust. 2 pkt 4.
        po_okresie = r.porownaj_dni(
            f"po_24_miesiacach.{i}", "Zbycie po upływie 24 miesięcy", pozycja.dzien_zbycia, Relacja.WIEKSZE, koniec,
            (PIT_26HC_2_4,),
        )
        r.ustal(
            f"rok_odliczenia.{i}", "Rok odliczenia, czyli rok nabycia", str(pozycja.dzien_nabycia.year),
            "Odliczenie przypada na rok nabycia.", (PIT_26HC_4,),
        )
        odliczono = r.dana(
            f"odliczono_na_zbyte.{i}", "Odliczono na zbyte udziały", pozycja.odliczono_na_zbyte, Jednostka.ZL
        )
        if po_okresie:
            doliczone.append(
                r.zero(f"do_doliczenia.{i}", "Nic nie dolicza się", "Udziały trzymano co najmniej 24 miesiące.",
                       (PIT_26HC_2_4,))
            )
        else:
            doliczone.append(r.suma(f"do_doliczenia.{i}", "Kwota do doliczenia", odliczono, przepisy=(PIT_26HC_4,)))
    doliczenie = r.suma("doliczenie", "Doliczenie do dochodu", *doliczone, przepisy=(PIT_26HC_4,))
    if r.cechy.opodatkowanie is Opodatkowanie.RYCZALT:
        r.ustal("uwaga_ryczalt", "Uwaga dla ryczałtowca", UWAGA_RYCZALT, "Doliczenie przy ryczałcie.", (PIT_26HC_4,))
    # Odliczenie przypada na rok nabycia, więc każda pozycja trafia do roku swojego nabycia.
    roku: dict[int, list[Kwota]] = {}
    for pozycja, kwota in zip(d.pozycje, doliczone, strict=True):
        roku.setdefault(pozycja.dzien_nabycia.year, []).append(kwota)
    return r.wynik(doliczenie, *doliczenia_roku(r, roku, "zwrot", (PIT_26HC_4,)))


DOLICZENIE_ASI = Wybor[DaneZbyciaAsi](
    klucz="pit.doliczenie_asi",
    od=OD,
    wiersze=zestaw_b(OD, doliczenie_asi),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)


def ulga_terminal(r: Rachunek, d: DaneTerminal) -> Obliczenie:
    licznik = r.dana("udzial_licznik", "Licznik udziału w spółce", Decimal(d.udzial_licznik), Jednostka.SZTUKI)
    mianownik = r.dana("udzial_mianownik", "Mianownik udziału w spółce", Decimal(d.udzial_mianownik), Jednostka.SZTUKI)
    wydatki = r.dana("wydatki", "Wydatki na terminal", d.wydatki, Jednostka.ZL)
    podatnika = r.proporcja(
        "wydatki_podatnika", "Wydatki przypadające podatnikowi", wydatki, licznik, mianownik, (PIT_26HD_1,)
    )
    if d.tytul is TytulTerminala.ZWROT_VAT:
        kwota_surowa = _zwrot_vat(r, d, podatnika)
    else:
        kwota_surowa = _program(r, d, podatnika)
    kwota_roku = r.zaokraglij(
        "kwota_roku.0", "Kwota ulgi z roku", kwota_surowa, Zaokraglenie.GROSZ_OD_POLOWY, (PIT_26HD_1,)
    )
    dochod_z = r.dana("dochod_z_dzialalnosci", "Dochód z działalności", d.dochod_z_dzialalnosci, Jednostka.ZL)
    dochod = r.dana("dochod_dostepny", "Dochód dostępny do odliczenia", d.dochod_dostepny, Jednostka.ZL)
    limit = r.mniejsza(
        "limit", "Limit ulgi w roku", dochod_z, dochod, przepisy=_podstawy_ryczalt(r, (PIT_26HD_3,))
    )
    lata = r.przepis("pit.terminal_lata")
    odliczenie = rozlicz(r, d.reszty, (kwota_roku,), limit, lata, (PIT_26HD_13,))
    zapis = r.suma("do_zapisu.0", "Kwota ulgi zapisana w zeznaniu", kwota_roku, przepisy=(PIT_26HD_13,))
    return r.wynik(odliczenie, zapis)


def _program(r: Rachunek, d: DaneTerminal, podatnika: Kwota) -> Kwota:
    # Ust. 1: odliczenie w roku rozpoczęcia i w roku następnym. Po programie (ust. 6) liczy się tak samo,
    # od dnia zakończenia programu.
    if d.dzien_poczatku is None:
        raise ValueError("Brak dnia rozpoczęcia albo końca programu; usługa odmawia wcześniej.")
    podstawy = (PIT_26HD_6,) if d.tytul is TytulTerminala.PO_PROGRAMIE else (PIT_26HD_1,)
    koniec_pierwszego = r.koniec_roku(
        "koniec_pierwszego", "Koniec pierwszego roku programu", d.dzien_poczatku, podstawy
    )
    koniec_drugiego = r.koniec_roku(
        "koniec_drugiego", "Koniec drugiego roku programu", dzien_po(koniec_pierwszego), podstawy
    )
    w_terminie = r.porownaj_dni(
        "w_terminie", "Rok mieści się w dwóch latach programu", r.dzien, Relacja.NIE_WIEKSZE, koniec_drugiego,
        podstawy,
    )
    if not w_terminie:
        return r.zero("kwota_surowa", "Kwota ulgi przed zaokrągleniem", "Drugi rok programu już minął.", podstawy)
    if d.tytul is TytulTerminala.ROZPOCZECIE:
        r.ustal(
            "terminal_w_12_miesiacach", "Terminal przyjmował płatności w ciągu 12 miesięcy", d.terminal_w_12_miesiacach,
            "Ust. 7 wyłącza odliczenie przy ponownym rozpoczęciu.", (PIT_26HD_7,),
        )
        if d.terminal_w_12_miesiacach:
            return r.zero(
                "kwota_surowa", "Kwota ulgi przed zaokrągleniem",
                "Terminal był w użyciu w ciągu 12 miesięcy przed ponownym rozpoczęciem.", (PIT_26HD_7,),
            )
    if d.zwolniony_z_kasy:
        limit = r.przepis("pit.terminal_limit_bez_kasy")
        podstawa_limitu = PIT_26HD_1_1
    else:
        limit = r.przepis("pit.terminal_limit")
        podstawa_limitu = PIT_26HD_1_2
    return r.mniejsza("kwota_surowa", "Kwota ulgi przed zaokrągleniem", podatnika, limit, przepisy=(podstawa_limitu,))


def _zwrot_vat(r: Rachunek, d: DaneTerminal, podatnika: Kwota) -> Kwota:
    # Ust. 2: mały podatnik, któremu przysługuje zwrot VAT przez 7 miesięcy albo 2 kwartały. Ust. 6 i 7 tu nie działają.
    podstawy = (PIT_26HD_2,)
    r.ustal(
        "maly_podatnik", "Mały podatnik z prawem do zwrotu VAT", d.maly_podatnik,
        "Ust. 2 wymaga małego podatnika.", podstawy,
    )
    if d.rozliczenie_vat is None or d.okresy_zwrotu is None:
        raise ValueError("Zwrot VAT bez rozliczenia albo liczby okresów; usługa odmawia wcześniej.")
    if d.rozliczenie_vat is RozliczenieVat.MIESIECZNE:
        okresy = r.dana("okresy_zwrotu", "Miesiące ze zwrotem VAT", Decimal(d.okresy_zwrotu), Jednostka.MIESIACE)
        prog = r.przepis("pit.terminal_miesiace_zwrotu")
    else:
        okresy = r.dana("okresy_zwrotu", "Kwartały ze zwrotem VAT", Decimal(d.okresy_zwrotu), Jednostka.SZTUKI)
        prog = r.przepis("pit.terminal_kwartaly_zwrotu")
    dosc = r.porownaj(
        "okresy_zwrotu_dosc", "Zwrot VAT przez wymagany okres", okresy, Relacja.NIE_MNIEJSZE, prog, podstawy
    )
    if not (d.maly_podatnik and dosc):
        return r.zero(
            "kwota_surowa", "Kwota ulgi przed zaokrągleniem", "Brak małego podatnika albo za krótki zwrot VAT.",
            podstawy,
        )
    mnoznik = r.przepis("pit.terminal_mnoznik")
    dwukrotnie = r.iloczyn("wydatki_razy_mnoznik", "Wydatki razy 200 %", podatnika, mnoznik, przepisy=podstawy)
    limit = r.przepis("pit.terminal_limit_zwrot")
    return r.mniejsza("kwota_surowa", "Kwota ulgi przed zaokrągleniem", dwukrotnie, limit, przepisy=podstawy)


def _podstawy_ryczalt(r: Rachunek, bazowe: tuple[Podstawa, ...]) -> tuple[Podstawa, ...]:
    # Na ryczałcie odliczenie od przychodu idzie z art. 11 ust. 3a ustawy o ryczałcie, a nie z PIT.
    if r.cechy.opodatkowanie is Opodatkowanie.RYCZALT:
        return (*bazowe, RYCZALT_11_3A)
    return bazowe


ULGA_TERMINAL = Wybor[DaneTerminal](
    klucz="pit.ulga_terminal",
    od=OD,
    wiersze=zestaw_b(OD, ulga_terminal),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneAsi] | Wybor[DaneZbyciaAsi] | Wybor[DaneTerminal], ...] = (
    ULGA_ASI,
    DOLICZENIE_ASI,
    ULGA_TERMINAL,
)
